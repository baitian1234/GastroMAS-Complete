"""Transactional case workflow over the strict SQLite repository."""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import uuid4

from pydantic import ValidationError

from .agent.runtime import AgentCase
from .contracts import Answer, AnswerValue
from .problems import ProblemException
from .questionnaire import (
    ANSWER_SCHEMA_VERSION,
    CORE_QUESTIONS,
    DURATION_TEXT,
    MEDICATION_TEXT,
    QUESTION_ALIASES,
    QUESTION_LABELS,
    RED_FLAG_TEXT,
    SEX_TEXT,
)
from .repository import (
    CaseRecord,
    ConsultationDraft,
    ConsultationRecord,
    DoctorQueueRecord,
    FeedbackCategory,
    FeedbackRecord,
    FeedbackTarget,
    JobRecord,
    Repository,
    RevisionRecord,
    SubmitResult,
    _iso,
    _is_audit_token,
    _now,
)
from .security import EMERGENCY_FLAGS, SafetyResult, evaluate_red_flags, redact_clinical_text


IdempotencyReplay = tuple[str, str, int | None]
MAX_ANSWER_JSON_BYTES = 32_768
MAX_ANSWER_STRING = 2_000
MAX_ANSWER_LIST = 50
MAX_IDEMPOTENCY_KEY = 200
IDEMPOTENCY_TTL = timedelta(hours=24)
IDEMPOTENCY_KEY_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{7,127}\Z")


def _fail(code: str) -> None:
    raise ProblemException(code)


def _canonical_hash(value: object) -> str:
    encoded: bytes | None = None
    failed = False
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError):
        failed = True
    value = None
    if failed or encoded is None:
        raise ProblemException("VALIDATION_ERROR")
    return hashlib.sha256(encoded).hexdigest()


class CaseService:
    """Validate state and revision before every transactional mutation."""

    def __init__(self, repository: Repository) -> None:
        self.repository = repository

    def create_case(
        self,
        source: Literal["web", "mini"],
        idempotency_key: str,
        *,
        request_id: str | None = None,
    ) -> CaseRecord:
        self._validate_key(idempotency_key)
        payload_hash = _canonical_hash({"source": source})
        with self.repository.transaction() as connection:
            replay = self._idempotency_replay(
                connection, actor="patient", operation="create_case",
                resource_id="new", key=idempotency_key, payload_hash=payload_hash,
            )
            if replay is not None:
                record = self.repository.get_case(replay[1], connection=connection)
                if record is None:
                    _fail("RESOURCE_NOT_FOUND")
                return record
            record: CaseRecord | None = None
            validation_failed = False
            try:
                record = self.repository.create_case(source=source, connection=connection)
            except (ValidationError, ValueError):
                validation_failed = True
            if validation_failed or record is None:
                raise ProblemException("VALIDATION_ERROR")
            self._store_idempotency(
                connection, actor="patient", operation="create_case",
                resource_id="new", key=idempotency_key, payload_hash=payload_hash,
                response_type="case", response_ref=record.id,
                response_revision=record.revision,
            )
            self.repository._insert_audit(
                connection, actor="patient", action="case_created",
                resource_type="case", resource_id=record.id,
                revision=record.revision, request_id=request_id,
            )
            return record

    def create_case_for_patient(
        self,
        patient_id: str,
        source: Literal["web", "mini"],
        idempotency_key: str,
        *,
        request_id: str | None = None,
    ) -> CaseRecord:
        self._validate_actor(patient_id)
        self._validate_key(idempotency_key)
        payload_hash = _canonical_hash({"source": source, "patient_id": patient_id})
        with self.repository.transaction() as connection:
            replay = self._idempotency_replay(
                connection, actor=patient_id, operation="create_case",
                resource_id="new", key=idempotency_key, payload_hash=payload_hash,
            )
            if replay is not None:
                record = self.repository.get_case(replay[1], connection=connection)
                if record is None or not self.repository.patient_owns_case(
                    patient_id, record.id, connection=connection,
                ):
                    _fail("RESOURCE_NOT_FOUND")
                return record
            record = self.repository.create_case_for_patient(
                patient_id=patient_id, source=source, connection=connection,
            )
            self._store_idempotency(
                connection, actor=patient_id, operation="create_case",
                resource_id="new", key=idempotency_key, payload_hash=payload_hash,
                response_type="case", response_ref=record.id,
                response_revision=record.revision,
            )
            self.repository._insert_audit(
                connection, actor=patient_id, action="case_created",
                resource_type="case", resource_id=record.id,
                revision=record.revision, request_id=request_id,
            )
            return record

    def save_answers(
        self,
        case_id: str,
        answers: Mapping[str, object] | Sequence[Answer],
        expected_revision: int,
        *,
        idempotency_key: str | None = None,
        request_id: str | None = None,
    ) -> CaseRecord:
        self._validate_revision(expected_revision)
        normalized = self._normalize_answers(answers)
        payload_hash = _canonical_hash(
            {"answers": normalized, "expected_revision": expected_revision}
        )
        if idempotency_key is not None:
            self._validate_key(idempotency_key)
        with self.repository.transaction() as connection:
            if idempotency_key is not None:
                replay = self._idempotency_replay(
                    connection, actor="patient", operation="save_answers",
                    resource_id=case_id, key=idempotency_key,
                    payload_hash=payload_hash,
                )
                if replay is not None:
                    return self._required_case(case_id, connection)
            case = self._required_case(case_id, connection)
            if case.status != "draft":
                _fail("INVALID_STATE_TRANSITION")
            self._require_revision(case, expected_revision)
            timestamp = _iso(_now())
            connection.execute("DELETE FROM answers WHERE case_id = ?", (case_id,))
            connection.executemany(
                """INSERT INTO answers(case_id, question_id, value_json, updated_at)
                   VALUES (?, ?, ?, ?)""",
                [
                    (
                        case_id, question_id,
                        json.dumps(value, ensure_ascii=False, separators=(",", ":")),
                        timestamp,
                    )
                    for question_id, value in sorted(normalized.items())
                ],
            )
            age = normalized.get("age")
            sex = normalized.get("sex", "unknown")
            complaint = normalized.get("chief_complaint", "")
            changed = connection.execute(
                """UPDATE cases SET age = ?, sex = ?, chief_complaint = ?,
                   revision = revision + 1, updated_at = ?
                   WHERE id = ? AND revision = ? AND status = 'draft'
                     AND analysis_status = 'not_started'""",
                (
                    age if isinstance(age, int) and not isinstance(age, bool) else None,
                    SEX_TEXT.get(sex, "未知") if isinstance(sex, str) else "未知",
                    complaint if isinstance(complaint, str) else "",
                    timestamp, case_id, expected_revision,
                ),
            ).rowcount
            if changed != 1:
                self._raise_case_cas_failure(
                    connection, case_id, expected_revision, {"draft"}
                )
            updated = self._required_case(case_id, connection)
            if idempotency_key is not None:
                self._store_idempotency(
                    connection, actor="patient", operation="save_answers",
                    resource_id=case_id, key=idempotency_key,
                    payload_hash=payload_hash, response_type="case",
                    response_ref=case_id, response_revision=updated.revision,
                )
            self.repository._insert_audit(
                connection, actor="patient", action="answers_saved",
                resource_type="case", resource_id=case_id,
                revision=updated.revision, request_id=request_id,
            )
            return updated

    def submit(
        self,
        case_id: str,
        idempotency_key: str,
        *,
        expected_revision: int,
        request_id: str | None = None,
    ) -> SubmitResult:
        self._validate_key(idempotency_key)
        self._validate_revision(expected_revision)
        payload_hash = _canonical_hash(
            {"case_id": case_id, "expected_revision": expected_revision}
        )
        with self.repository.transaction() as connection:
            replay = self._idempotency_replay(
                connection, actor="patient", operation="submit",
                resource_id=case_id, key=idempotency_key, payload_hash=payload_hash,
            )
            if replay is not None:
                job = self.repository.get_job(replay[1], connection=connection)
                if job is None:
                    _fail("RESOURCE_NOT_FOUND")
                case = self._required_case(case_id, connection)
                return SubmitResult(
                    case=case, job=job,
                    safety=evaluate_red_flags(self._red_flags(case_id, connection)),
                )
            case = self._required_case(case_id, connection)
            if case.status != "draft":
                _fail("INVALID_STATE_TRANSITION")
            self._require_revision(case, expected_revision)
            answers = self.repository.get_answers(case_id, connection=connection)
            missing = CORE_QUESTIONS.difference(answers)
            if missing:
                _fail("VALIDATION_ERROR")
            raw_text = self._build_case_text(answers)
            redacted_text: str | None = None
            count: int | None = None
            redaction_failed = False
            try:
                redacted_text, count = redact_clinical_text(raw_text)
            except (TypeError, ValueError):
                redaction_failed = True
            if (
                redaction_failed or redacted_text is None or count is None
                or len(redacted_text) > 8_000
            ):
                raw_text = ""
                redacted_text = None
                raise ProblemException("VALIDATION_ERROR")
            flags = self._validated_red_flags(answers.get("red_flags"))
            safety = evaluate_red_flags(flags)
            timestamp = _now()
            job = self._insert_job(connection, case_id, timestamp)
            changed = connection.execute(
                """UPDATE cases SET status = 'analyzing', analysis_status = 'queued',
                   base_urgency = ?, raw_case_text = ?, redacted_case_text = ?,
                   redaction_count = ?, current_job_id = ?,
                   revision = revision + 1, updated_at = ?
                   WHERE id = ? AND revision = ? AND status = 'draft'
                     AND analysis_status = 'not_started'""",
                (
                    safety.urgency, raw_text, redacted_text, count,
                    job.id, _iso(timestamp), case_id, expected_revision,
                ),
            ).rowcount
            if changed != 1:
                self._raise_case_cas_failure(
                    connection, case_id, expected_revision, {"draft"}
                )
            updated = self._required_case(case_id, connection)
            self._store_idempotency(
                connection, actor="patient", operation="submit",
                resource_id=case_id, key=idempotency_key,
                payload_hash=payload_hash, response_type="job",
                response_ref=job.id, response_revision=updated.revision,
            )
            self.repository._insert_audit(
                connection, actor="patient", action="case_submitted",
                resource_type="case", resource_id=case_id,
                revision=updated.revision, request_id=request_id,
            )
            return SubmitResult(case=updated, job=job, safety=safety)

    def retry_analysis(
        self,
        case_id: str,
        idempotency_key: str,
        *,
        expected_revision: int,
        expected_job_id: str | None = None,
        request_id: str | None = None,
    ) -> SubmitResult:
        self._validate_key(idempotency_key)
        self._validate_revision(expected_revision)
        retry_payload: dict[str, object] = {
            "case_id": case_id,
            "expected_revision": expected_revision,
        }
        if expected_job_id is not None:
            retry_payload["expected_job_id"] = expected_job_id
        payload_hash = _canonical_hash(retry_payload)
        with self.repository.transaction() as connection:
            replay = self._idempotency_replay(
                connection, actor="patient", operation="retry_analysis",
                resource_id=case_id, key=idempotency_key, payload_hash=payload_hash,
            )
            if replay is not None:
                job = self.repository.get_job(replay[1], connection=connection)
                if job is None:
                    _fail("RESOURCE_NOT_FOUND")
                case = self._required_case(case_id, connection)
                return SubmitResult(
                    case=case, job=job,
                    safety=evaluate_red_flags(self._red_flags(case_id, connection)),
                )
            case = self._required_case(case_id, connection)
            if (
                expected_job_id is not None
                and case.current_job_id != expected_job_id
            ):
                _fail("INVALID_STATE_TRANSITION")
            if case.status != "analysis_failed" or case.analysis_status != "failed":
                _fail("INVALID_STATE_TRANSITION")
            self._require_revision(case, expected_revision)
            timestamp = _now()
            job = self._insert_job(connection, case_id, timestamp)
            changed = connection.execute(
                """UPDATE cases SET status = 'analyzing', analysis_status = 'queued',
                   current_job_id = ?, revision = revision + 1, updated_at = ?
                   WHERE id = ? AND revision = ? AND status = 'analysis_failed'
                     AND analysis_status = 'failed'""",
                (job.id, _iso(timestamp), case_id, expected_revision),
            ).rowcount
            if changed != 1:
                self._raise_case_cas_failure(
                    connection, case_id, expected_revision, {"analysis_failed"}
                )
            updated = self._required_case(case_id, connection)
            self._store_idempotency(
                connection, actor="patient", operation="retry_analysis",
                resource_id=case_id, key=idempotency_key,
                payload_hash=payload_hash, response_type="job",
                response_ref=job.id, response_revision=updated.revision,
            )
            self.repository._insert_audit(
                connection, actor="patient", action="analysis_retried",
                resource_type="case", resource_id=case_id,
                revision=updated.revision, request_id=request_id,
            )
            return SubmitResult(
                case=updated, job=job,
                safety=evaluate_red_flags(self._red_flags(case_id, connection)),
            )

    def get_case(self, case_id: str) -> CaseRecord:
        record = self.repository.get_case(case_id)
        if record is None:
            _fail("RESOURCE_NOT_FOUND")
        return record

    get = get_case

    def agent_case(self, case_id: str) -> AgentCase:
        case = self.get_case(case_id)
        if not case.redacted_case_text:
            _fail("INVALID_STATE_TRANSITION")
        return AgentCase(case_id=case.id, case_text=case.redacted_case_text)

    def list_doctor_cases(self, doctor_id: str) -> list[DoctorQueueRecord]:
        self._validate_actor(doctor_id)
        return self.repository.list_cases_for_doctor(doctor_id)

    list_cases = list_doctor_cases
    list = list_doctor_cases

    def get_case_for_doctor(self, case_id: str, doctor_id: str) -> CaseRecord:
        self._validate_actor(doctor_id)
        record = self.repository.get_case_for_doctor(case_id, doctor_id)
        if record is None:
            _fail("RESOURCE_NOT_FOUND")
        return record

    def start_consultation(
        self,
        case_id: str,
        doctor_id: str,
        idempotency_key: str,
        *,
        expected_revision: int,
        request_id: str | None = None,
    ) -> CaseRecord:
        self._validate_actor(doctor_id)
        self._validate_key(idempotency_key)
        self._validate_revision(expected_revision)
        payload_hash = _canonical_hash(
            {"doctor_id": doctor_id, "expected_revision": expected_revision}
        )
        with self.repository.transaction() as connection:
            replay = self._idempotency_replay(
                connection, actor=doctor_id, operation="start_consultation",
                resource_id=case_id, key=idempotency_key, payload_hash=payload_hash,
            )
            if replay is not None:
                return self._required_case(case_id, connection)
            case = self._required_case(case_id, connection)
            account = self.repository.get_account(doctor_id, connection=connection)
            if account is not None and account.role == "doctor":
                assignment = self.repository.get_active_assignment(
                    case_id, connection=connection,
                )
                if assignment is None or assignment.doctor_id != doctor_id:
                    _fail("RESOURCE_NOT_FOUND")
            if case.status == "in_consultation" and case.claimed_by != doctor_id:
                _fail("CASE_ALREADY_CLAIMED")
            if case.status not in {"waiting", "needs_clinician_review"}:
                _fail("INVALID_STATE_TRANSITION")
            self._require_revision(case, expected_revision)
            timestamp = _now()
            connection.execute(
                """INSERT INTO consultations(
                    case_id, doctor_id, transcript_json, doctor_notes,
                    assessment, plan, version, saved_at, completed_at
                ) VALUES (?, ?, '[]', '', '', '', 0, ?, NULL)""",
                (case_id, doctor_id, _iso(timestamp)),
            )
            changed = connection.execute(
                """UPDATE cases SET status = 'in_consultation', claimed_by = ?,
                   revision = revision + 1, updated_at = ?
                   WHERE id = ? AND revision = ? AND claimed_by IS NULL
                     AND status IN ('waiting', 'needs_clinician_review')
                     AND analysis_status = 'succeeded'""",
                (doctor_id, _iso(timestamp), case_id, expected_revision),
            ).rowcount
            if changed != 1:
                self._raise_case_cas_failure(
                    connection,
                    case_id,
                    expected_revision,
                    {"waiting", "needs_clinician_review"},
                    doctor_id=doctor_id,
                )
            if account is not None and account.role == "doctor":
                self.repository.update_assignment_status(
                    case_id, doctor_id, "accepted", connection=connection,
                )
            updated = self._required_case(case_id, connection)
            self._store_idempotency(
                connection, actor=doctor_id, operation="start_consultation",
                resource_id=case_id, key=idempotency_key,
                payload_hash=payload_hash, response_type="case",
                response_ref=case_id, response_revision=updated.revision,
            )
            self.repository._insert_audit(
                connection, actor=doctor_id, action="consultation_started",
                resource_type="case", resource_id=case_id,
                revision=updated.revision, request_id=request_id,
            )
            return updated

    start = start_consultation

    def save_consultation(
        self,
        case_id: str,
        draft: ConsultationDraft | Mapping[str, object],
        expected_revision: int,
        *,
        idempotency_key: str | None = None,
        request_id: str | None = None,
    ) -> CaseRecord:
        self._validate_revision(expected_revision)
        validated = self._consultation_draft(draft)
        if idempotency_key is not None:
            self._validate_key(idempotency_key)
        payload_hash = _canonical_hash(
            {
                "draft": validated.model_dump(mode="json"),
                "expected_revision": expected_revision,
            }
        )
        with self.repository.transaction() as connection:
            if idempotency_key is not None:
                replay = self._idempotency_replay(
                    connection, actor=validated.doctor_id,
                    operation="save_consultation", resource_id=case_id,
                    key=idempotency_key, payload_hash=payload_hash,
                )
                if replay is not None:
                    return self._required_case(case_id, connection)
            case = self._required_case(case_id, connection)
            self._require_current_doctor(case, validated.doctor_id)
            self._require_revision(case, expected_revision)
            consultation = self.repository.get_consultation(
                case_id, connection=connection
            )
            if consultation is None:
                _fail("INVALID_STATE_TRANSITION")
            timestamp = _now()
            consultation_changed = connection.execute(
                """UPDATE consultations SET transcript_json = ?, doctor_notes = ?,
                   assessment = ?, plan = ?, version = version + 1, saved_at = ?
                   WHERE case_id = ? AND doctor_id = ? AND version = ?
                     AND completed_at IS NULL""",
                (
                    json.dumps(
                        validated.transcript,
                        ensure_ascii=False,
                        allow_nan=False,
                        separators=(",", ":"),
                    ),
                    validated.doctor_notes, validated.assessment, validated.plan,
                    _iso(timestamp), case_id, validated.doctor_id,
                    consultation.version,
                ),
            ).rowcount
            if consultation_changed != 1:
                _fail("VERSION_CONFLICT")
            case_changed = connection.execute(
                """UPDATE cases SET revision = revision + 1, updated_at = ?
                   WHERE id = ? AND revision = ? AND status = 'in_consultation'
                     AND claimed_by = ? AND analysis_status = 'succeeded'""",
                (
                    _iso(timestamp), case_id, expected_revision,
                    validated.doctor_id,
                ),
            ).rowcount
            if case_changed != 1:
                self._raise_case_cas_failure(
                    connection,
                    case_id,
                    expected_revision,
                    {"in_consultation"},
                    doctor_id=validated.doctor_id,
                )
            updated = self._required_case(case_id, connection)
            if idempotency_key is not None:
                self._store_idempotency(
                    connection, actor=validated.doctor_id,
                    operation="save_consultation", resource_id=case_id,
                    key=idempotency_key, payload_hash=payload_hash,
                    response_type="case", response_ref=case_id,
                    response_revision=updated.revision,
                )
            self.repository._insert_audit(
                connection, actor=validated.doctor_id,
                action="consultation_saved", resource_type="case",
                resource_id=case_id, revision=updated.revision,
                request_id=request_id,
            )
            return updated

    def complete(
        self,
        case_id: str,
        final_draft: ConsultationDraft | Mapping[str, object],
        expected_revision: int,
        idempotency_key: str,
        *,
        request_id: str | None = None,
    ) -> CaseRecord:
        self._validate_revision(expected_revision)
        validated = self._consultation_draft(final_draft)
        if not validated.assessment.strip() or not validated.plan.strip():
            _fail("VALIDATION_ERROR")
        self._validate_key(idempotency_key)
        payload_hash = _canonical_hash(
            {
                "draft": validated.model_dump(mode="json"),
                "expected_revision": expected_revision,
            }
        )
        with self.repository.transaction() as connection:
            replay = self._idempotency_replay(
                connection, actor=validated.doctor_id,
                operation="complete_consultation", resource_id=case_id,
                key=idempotency_key, payload_hash=payload_hash,
            )
            if replay is not None:
                return self._required_case(case_id, connection)
            case = self._required_case(case_id, connection)
            self._require_current_doctor(case, validated.doctor_id)
            self._require_revision(case, expected_revision)
            consultation = self.repository.get_consultation(
                case_id, connection=connection
            )
            if consultation is None:
                _fail("INVALID_STATE_TRANSITION")
            timestamp = _now()
            consultation_changed = connection.execute(
                """UPDATE consultations SET transcript_json = ?, doctor_notes = ?,
                   assessment = ?, plan = ?, version = version + 1,
                   saved_at = ?, completed_at = ?
                   WHERE case_id = ? AND doctor_id = ? AND version = ?
                     AND completed_at IS NULL""",
                (
                    json.dumps(
                        validated.transcript,
                        ensure_ascii=False,
                        allow_nan=False,
                        separators=(",", ":"),
                    ),
                    validated.doctor_notes, validated.assessment, validated.plan,
                    _iso(timestamp), _iso(timestamp), case_id, validated.doctor_id,
                    consultation.version,
                ),
            ).rowcount
            if consultation_changed != 1:
                _fail("VERSION_CONFLICT")
            case_changed = connection.execute(
                """UPDATE cases SET status = 'completed',
                   revision = revision + 1, updated_at = ?
                   WHERE id = ? AND revision = ? AND status = 'in_consultation'
                     AND claimed_by = ? AND analysis_status = 'succeeded'""",
                (
                    _iso(timestamp), case_id, expected_revision,
                    validated.doctor_id,
                ),
            ).rowcount
            if case_changed != 1:
                self._raise_case_cas_failure(
                    connection,
                    case_id,
                    expected_revision,
                    {"in_consultation"},
                    doctor_id=validated.doctor_id,
                )
            account = self.repository.get_account(
                validated.doctor_id, connection=connection,
            )
            if account is not None and account.role == "doctor":
                self.repository.update_assignment_status(
                    case_id, validated.doctor_id, "completed", connection=connection,
                )
            updated = self._required_case(case_id, connection)
            self._store_idempotency(
                connection, actor=validated.doctor_id,
                operation="complete_consultation", resource_id=case_id,
                key=idempotency_key, payload_hash=payload_hash,
                response_type="case", response_ref=case_id,
                response_revision=updated.revision,
            )
            self.repository._insert_audit(
                connection, actor=validated.doctor_id,
                action="consultation_completed", resource_type="case",
                resource_id=case_id, revision=updated.revision,
                request_id=request_id,
            )
            return updated

    def revise(
        self,
        case_id: str,
        *,
        field: Literal["doctor_notes", "assessment", "plan"],
        next_value: str,
        reason: str,
        actor: str,
        expected_revision: int,
        idempotency_key: str,
        request_id: str | None = None,
    ) -> RevisionRecord:
        self._validate_actor(actor)
        self._validate_key(idempotency_key)
        self._validate_revision(expected_revision)
        if field not in {"doctor_notes", "assessment", "plan"}:
            _fail("VALIDATION_ERROR")
        if not isinstance(next_value, str) or len(next_value) > 8_000:
            _fail("VALIDATION_ERROR")
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 1_000:
            _fail("VALIDATION_ERROR")
        reason = reason.strip()
        payload_hash = _canonical_hash(
            {
                "field": field, "next_value": next_value, "reason": reason,
                "expected_revision": expected_revision,
            }
        )
        with self.repository.transaction() as connection:
            replay = self._idempotency_replay(
                connection, actor=actor, operation="revise",
                resource_id=case_id, key=idempotency_key, payload_hash=payload_hash,
            )
            if replay is not None:
                record = self.repository.get_revision(
                    replay[1], connection=connection
                )
                if record is None:
                    _fail("RESOURCE_NOT_FOUND")
                return record
            case = self._required_case(case_id, connection)
            if case.status != "completed":
                _fail("INVALID_STATE_TRANSITION")
            if case.claimed_by != actor:
                _fail("CASE_ALREADY_CLAIMED")
            self._require_revision(case, expected_revision)
            consultation = self.repository.get_consultation(
                case_id, connection=connection
            )
            if consultation is None:
                _fail("INVALID_STATE_TRANSITION")
            previous_value = getattr(consultation, field)
            if next_value == previous_value:
                _fail("VALIDATION_ERROR")
            revision_id = str(uuid4())
            timestamp = _now()
            update_sql = {
                "doctor_notes": """UPDATE consultations SET doctor_notes = ?,
                    version = version + 1, saved_at = ?
                    WHERE case_id = ? AND doctor_id = ? AND version = ?
                      AND completed_at IS NOT NULL""",
                "assessment": """UPDATE consultations SET assessment = ?,
                    version = version + 1, saved_at = ?
                    WHERE case_id = ? AND doctor_id = ? AND version = ?
                      AND completed_at IS NOT NULL""",
                "plan": """UPDATE consultations SET plan = ?,
                    version = version + 1, saved_at = ?
                    WHERE case_id = ? AND doctor_id = ? AND version = ?
                      AND completed_at IS NOT NULL""",
            }[field]
            consultation_changed = connection.execute(
                update_sql,
                (
                    next_value, _iso(timestamp), case_id, actor,
                    consultation.version,
                ),
            ).rowcount
            if consultation_changed != 1:
                _fail("VERSION_CONFLICT")
            case_changed = connection.execute(
                """UPDATE cases SET revision = revision + 1, updated_at = ?
                   WHERE id = ? AND revision = ? AND status = 'completed'
                     AND claimed_by = ? AND analysis_status = 'succeeded'""",
                (_iso(timestamp), case_id, expected_revision, actor),
            ).rowcount
            if case_changed != 1:
                self._raise_case_cas_failure(
                    connection,
                    case_id,
                    expected_revision,
                    {"completed"},
                    doctor_id=actor,
                )
            connection.execute(
                """INSERT INTO revisions(
                    id, case_id, field, previous_json, next_json,
                    reason, actor, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    revision_id, case_id, field,
                    json.dumps(previous_value, ensure_ascii=False),
                    json.dumps(next_value, ensure_ascii=False),
                    reason, actor, _iso(timestamp),
                ),
            )
            updated = self._required_case(case_id, connection)
            self._store_idempotency(
                connection, actor=actor, operation="revise",
                resource_id=case_id, key=idempotency_key,
                payload_hash=payload_hash, response_type="revision",
                response_ref=revision_id, response_revision=updated.revision,
            )
            self.repository._insert_audit(
                connection, actor=actor, action="consultation_revised",
                resource_type="case", resource_id=case_id,
                revision=updated.revision, request_id=request_id,
            )
            record = self.repository.get_revision(
                revision_id, connection=connection
            )
            assert record is not None
            return record

    def feedback(
        self,
        case_id: str,
        *,
        category: FeedbackCategory,
        target: FeedbackTarget,
        comment: str,
        doctor_id: str,
        expected_revision: int,
        idempotency_key: str,
        request_id: str | None = None,
    ) -> FeedbackRecord:
        self._validate_actor(doctor_id)
        self._validate_key(idempotency_key)
        self._validate_revision(expected_revision)
        if category not in {
            "helpful", "incorrect", "unsafe", "missing_information", "other"
        }:
            _fail("VALIDATION_ERROR")
        if target not in {"analysis", "triage", "consultation"}:
            _fail("VALIDATION_ERROR")
        if not isinstance(comment, str):
            _fail("VALIDATION_ERROR")
        comment = comment.strip()
        if not comment or len(comment) > 1_000:
            _fail("VALIDATION_ERROR")
        content_hash = hashlib.sha256(comment.encode("utf-8")).hexdigest()
        payload_hash = _canonical_hash(
            {
                "category": category, "target": target, "comment": comment,
                "expected_revision": expected_revision,
            }
        )
        with self.repository.transaction() as connection:
            replay = self._idempotency_replay(
                connection, actor=doctor_id, operation="feedback",
                resource_id=case_id, key=idempotency_key,
                payload_hash=payload_hash,
            )
            if replay is not None:
                record = self.repository.get_feedback(
                    replay[1], connection=connection
                )
                if record is None:
                    _fail("RESOURCE_NOT_FOUND")
                return record
            case = self.repository.get_case_for_doctor(
                case_id, doctor_id, connection=connection
            )
            if case is None:
                _fail("RESOURCE_NOT_FOUND")
            self._require_revision(case, expected_revision)
            authorization_cas = connection.execute(
                """UPDATE cases SET revision = revision
                   WHERE id = ? AND revision = ? AND (
                       (claimed_by IS NULL AND status IN (
                           'waiting', 'needs_clinician_review'
                       ))
                       OR (claimed_by = ? AND status IN (
                           'in_consultation', 'completed'
                       ))
                   )""",
                (case_id, expected_revision, doctor_id),
            ).rowcount
            if authorization_cas != 1:
                current = self.repository.get_case_for_doctor(
                    case_id, doctor_id, connection=connection
                )
                if current is None:
                    _fail("RESOURCE_NOT_FOUND")
                if current.revision != expected_revision:
                    _fail("VERSION_CONFLICT")
                _fail("INVALID_STATE_TRANSITION")
            duplicate = connection.execute(
                """SELECT * FROM feedback
                   WHERE case_id = ? AND actor = ? AND category = ?
                     AND target = ? AND content_hash = ?""",
                (case_id, doctor_id, category, target, content_hash),
            ).fetchone()
            if duplicate is not None:
                record = self.repository._feedback_record(duplicate)
                self._store_idempotency(
                    connection, actor=doctor_id, operation="feedback",
                    resource_id=case_id, key=idempotency_key,
                    payload_hash=payload_hash, response_type="feedback",
                    response_ref=record.id, response_revision=case.revision,
                )
                return record
            feedback_id = str(uuid4())
            timestamp = _now()
            case_changed = connection.execute(
                """UPDATE cases SET revision = revision + 1, updated_at = ?
                   WHERE id = ? AND revision = ? AND (
                       (claimed_by IS NULL AND status IN (
                           'waiting', 'needs_clinician_review'
                       ))
                       OR (claimed_by = ? AND status IN (
                           'in_consultation', 'completed'
                       ))
                   )""",
                (_iso(timestamp), case_id, expected_revision, doctor_id),
            ).rowcount
            if case_changed != 1:
                current = self.repository.get_case_for_doctor(
                    case_id, doctor_id, connection=connection
                )
                if current is None:
                    _fail("RESOURCE_NOT_FOUND")
                if current.revision != expected_revision:
                    _fail("VERSION_CONFLICT")
                _fail("INVALID_STATE_TRANSITION")
            connection.execute(
                """INSERT INTO feedback(
                    id, case_id, category, target, comment,
                    actor, content_hash, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    feedback_id, case_id, category, target, comment,
                    doctor_id, content_hash, _iso(timestamp),
                ),
            )
            updated = self._required_case(case_id, connection)
            self._store_idempotency(
                connection, actor=doctor_id, operation="feedback",
                resource_id=case_id, key=idempotency_key,
                payload_hash=payload_hash, response_type="feedback",
                response_ref=feedback_id, response_revision=updated.revision,
            )
            self.repository._insert_audit(
                connection, actor=doctor_id, action="feedback_created",
                resource_type="case", resource_id=case_id,
                revision=updated.revision, request_id=request_id,
            )
            record = self.repository.get_feedback(
                feedback_id, connection=connection
            )
            assert record is not None
            return record

    def _required_case(
        self,
        case_id: str,
        connection: sqlite3.Connection,
    ) -> CaseRecord:
        case = self.repository.get_case(case_id, connection=connection)
        if case is None:
            _fail("RESOURCE_NOT_FOUND")
        return case

    def _raise_case_cas_failure(
        self,
        connection: sqlite3.Connection,
        case_id: str,
        expected_revision: int,
        allowed_statuses: set[str],
        *,
        doctor_id: str | None = None,
    ) -> None:
        current = self.repository.get_case(case_id, connection=connection)
        if current is None:
            _fail("RESOURCE_NOT_FOUND")
        if doctor_id is not None and current.claimed_by not in {None, doctor_id}:
            _fail("CASE_ALREADY_CLAIMED")
        if current.status not in allowed_statuses:
            _fail("INVALID_STATE_TRANSITION")
        if current.revision != expected_revision:
            _fail("VERSION_CONFLICT")
        _fail("INVALID_STATE_TRANSITION")

    @staticmethod
    def _require_revision(case: CaseRecord, expected_revision: int) -> None:
        if case.revision != expected_revision:
            _fail("VERSION_CONFLICT")

    @staticmethod
    def _validate_revision(value: object) -> None:
        if type(value) is not int or value < 0:
            _fail("VALIDATION_ERROR")

    @staticmethod
    def _validate_key(key: str) -> None:
        if not isinstance(key, str) or IDEMPOTENCY_KEY_PATTERN.fullmatch(key) is None:
            _fail("VALIDATION_ERROR")

    @staticmethod
    def _validate_actor(actor: str) -> None:
        if not _is_audit_token(actor):
            _fail("VALIDATION_ERROR")

    @staticmethod
    def _consultation_draft(
        value: ConsultationDraft | Mapping[str, object],
    ) -> ConsultationDraft:
        validated: ConsultationDraft | None = None
        failed = False
        try:
            validated = ConsultationDraft.model_validate(value)
        except ValidationError:
            failed = True
        value = {}
        if failed or validated is None:
            raise ProblemException("VALIDATION_ERROR")
        return validated

    @staticmethod
    def _require_current_doctor(case: CaseRecord, doctor_id: str) -> None:
        if case.status != "in_consultation":
            _fail("INVALID_STATE_TRANSITION")
        if case.claimed_by != doctor_id:
            _fail("CASE_ALREADY_CLAIMED")

    def _normalize_answers(
        self,
        answers: Mapping[str, object] | Sequence[Answer],
    ) -> dict[str, AnswerValue]:
        if isinstance(answers, Mapping):
            items = list(answers.items())
        elif isinstance(answers, Sequence) and not isinstance(answers, (str, bytes)):
            items = []
            for item in answers:
                answer: Answer | None = None
                failed = False
                try:
                    answer = Answer.model_validate(item)
                except ValidationError:
                    failed = True
                item = None
                if failed or answer is None:
                    raise ProblemException("VALIDATION_ERROR")
                items.append((answer.question_id, answer.value))
        else:
            _fail("VALIDATION_ERROR")
        if len(items) > 100:
            _fail("VALIDATION_ERROR")
        normalized: dict[str, AnswerValue] = {}
        for raw_question_id, value in items:
            if not isinstance(raw_question_id, str):
                _fail("VALIDATION_ERROR")
            question_id = QUESTION_ALIASES.get(raw_question_id, raw_question_id)
            if question_id not in QUESTION_LABELS or question_id in normalized:
                _fail("VALIDATION_ERROR")
            if question_id == "chief_complaint":
                if not isinstance(value, str) or not value.strip() or len(value) > 500:
                    _fail("VALIDATION_ERROR")
                value = value.strip()
            elif question_id == "duration":
                if type(value) is not str or value not in DURATION_TEXT:
                    _fail("VALIDATION_ERROR")
            elif question_id == "red_flags":
                if type(value) is not list or not value:
                    _fail("VALIDATION_ERROR")
                if any(type(item) is not str for item in value):
                    _fail("VALIDATION_ERROR")
                if len(value) != len(set(value)):
                    _fail("VALIDATION_ERROR")
                if any(item not in RED_FLAG_TEXT for item in value):
                    _fail("VALIDATION_ERROR")
                if "none" in value and len(value) != 1:
                    _fail("VALIDATION_ERROR")
            elif question_id == "medication":
                if type(value) is not str or value not in MEDICATION_TEXT:
                    _fail("VALIDATION_ERROR")
            elif question_id == "age":
                if type(value) is not int or not 0 <= value <= 150:
                    _fail("VALIDATION_ERROR")
            elif question_id == "sex":
                if type(value) is not str or value not in SEX_TEXT:
                    _fail("VALIDATION_ERROR")
            elif question_id in {
                "medical_history", "additional_information", "medication_details"
            }:
                limit = 1_000 if question_id == "medication_details" else 2_000
                if type(value) is not str or len(value) > limit:
                    _fail("VALIDATION_ERROR")
                value = value.strip()
            else:
                _fail("VALIDATION_ERROR")
            if isinstance(value, float) and not math.isfinite(value):
                _fail("VALIDATION_ERROR")
            normalized[question_id] = value  # type: ignore[assignment]
        encoded: bytes | None = None
        failed = False
        try:
            encoded = json.dumps(
                normalized,
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":"),
            ).encode("utf-8")
        except (TypeError, ValueError):
            failed = True
        if failed or encoded is None or len(encoded) > MAX_ANSWER_JSON_BYTES:
            _fail("VALIDATION_ERROR")
        return normalized

    @staticmethod
    def _validated_red_flags(value: AnswerValue | None) -> list[str]:
        if type(value) is not list or not value:
            _fail("VALIDATION_ERROR")
        if any(type(item) is not str for item in value):
            _fail("VALIDATION_ERROR")
        if len(value) != len(set(value)) or any(item not in RED_FLAG_TEXT for item in value):
            _fail("VALIDATION_ERROR")
        if "none" in value and len(value) != 1:
            _fail("VALIDATION_ERROR")
        return [item for item in value if item in EMERGENCY_FLAGS]

    def _red_flags(
        self,
        case_id: str,
        connection: sqlite3.Connection,
    ) -> list[str]:
        answers = self.repository.get_answers(case_id, connection=connection)
        return self._validated_red_flags(answers.get("red_flags"))

    @staticmethod
    def _build_case_text(answers: Mapping[str, AnswerValue]) -> str:
        lines: list[str] = []
        for question_id in QUESTION_LABELS:
            if question_id not in answers:
                continue
            value = answers[question_id]
            if question_id == "duration":
                rendered = DURATION_TEXT[str(value)]
            elif question_id == "red_flags":
                rendered = "、".join(RED_FLAG_TEXT[str(item)] for item in value)  # type: ignore[union-attr]
            elif question_id == "medication":
                rendered = MEDICATION_TEXT[str(value)]
            elif question_id == "sex":
                rendered = SEX_TEXT[str(value)]
            elif isinstance(value, list):
                rendered = "、".join(value)
            else:
                rendered = str(value)
            lines.append(f"{QUESTION_LABELS[question_id]}：{rendered}")
        text = "\n".join(lines)
        if not text or len(text) > 8_000:
            _fail("VALIDATION_ERROR")
        return text

    def _insert_job(
        self,
        connection: sqlite3.Connection,
        case_id: str,
        timestamp: datetime,
    ) -> JobRecord:
        job_id = str(uuid4())
        stamp = _iso(timestamp)
        connection.execute(
            """INSERT INTO analysis_jobs(
                id, case_id, status, stage, progress, attempt_count,
                max_attempts, claimed_by, error, created_at, updated_at
            ) VALUES (?, ?, 'queued', 'queued', 0, 0, 3, NULL, NULL, ?, ?)""",
            (job_id, case_id, stamp, stamp),
        )
        job = self.repository.get_job(job_id, connection=connection)
        assert job is not None
        return job

    def _idempotency_replay(
        self,
        connection: sqlite3.Connection,
        *,
        actor: str,
        operation: str,
        resource_id: str,
        key: str,
        payload_hash: str,
    ) -> IdempotencyReplay | None:
        row = connection.execute(
            """SELECT payload_hash, response_type, response_ref,
                      response_revision, expires_at
               FROM idempotency_records
               WHERE actor = ? AND operation = ? AND resource_id = ?
                 AND idempotency_key = ?""",
            (actor, operation, resource_id, key),
        ).fetchone()
        if row is None:
            return None
        expires: datetime | None = None
        parse_failed = False
        try:
            expires = datetime.fromisoformat(str(row["expires_at"])).astimezone(UTC)
        except ValueError:
            parse_failed = True
        if parse_failed or expires is None:
            row = None
            raise ProblemException("RESOURCE_NOT_FOUND")
        if expires < datetime.now(UTC):
            connection.execute(
                """DELETE FROM idempotency_records
                   WHERE actor = ? AND operation = ? AND resource_id = ?
                     AND idempotency_key = ?""",
                (actor, operation, resource_id, key),
            )
            return None
        if row["payload_hash"] != payload_hash:
            _fail("IDEMPOTENCY_CONFLICT")
        return (
            str(row["response_type"]),
            str(row["response_ref"]),
            None if row["response_revision"] is None else int(row["response_revision"]),
        )

    @staticmethod
    def _store_idempotency(
        connection: sqlite3.Connection,
        *,
        actor: str,
        operation: str,
        resource_id: str,
        key: str,
        payload_hash: str,
        response_type: str,
        response_ref: str,
        response_revision: int | None,
    ) -> None:
        timestamp = _now()
        connection.execute(
            """INSERT INTO idempotency_records(
                actor, operation, resource_id, idempotency_key, payload_hash,
                response_type, response_ref, response_revision, created_at, expires_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                actor, operation, resource_id, key, payload_hash,
                response_type, response_ref, response_revision,
                _iso(timestamp), _iso(timestamp + IDEMPOTENCY_TTL),
            ),
        )
