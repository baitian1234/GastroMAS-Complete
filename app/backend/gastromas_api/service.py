"""Transactional case workflow over the strict SQLite repository."""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

from pydantic import ValidationError

from .agent.critical import CriticalAgent, CriticalAgentError
from .agent.critical_contract import (
    ClarificationAnswer,
    ClarificationExchange,
    CriticalAgentCase,
    CriticalAssessment,
    FollowUpPrompt,
    MAX_FOLLOW_UP_PROMPTS,
    MissingDimension,
    SufficiencyVerdict,
)
from .agent.runtime import AgentCase
from .config import Settings
from .contracts import Answer, AnswerValue
from .patient_intake import (
    PatientIntakeError,
    PatientMedicalRecord,
    age_on_case_creation,
)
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
    CriticalAssessmentRecord,
    ClarificationExchangeRecord,
    DoctorQueueRecord,
    FeedbackCategory,
    FeedbackRecord,
    FeedbackTarget,
    JobRecord,
    PatientProfileRecord,
    Repository,
    RevisionRecord,
    SubmitResult,
    _iso,
    _is_audit_token,
    _now,
)
from .security import (
    EMERGENCY_FLAGS,
    SafetyResult,
    evaluate_red_flags,
    extract_red_flags_from_clinical_text,
    redact_clinical_text,
)


IdempotencyReplay = tuple[str, str, int | None]
MAX_ANSWER_JSON_BYTES = 32_768


@dataclass(frozen=True)
class ClarificationResult:
    """One saved clarification round plus the updated case for ETag derivation."""

    exchange: ClarificationExchange
    case: CaseRecord


MAX_ANSWER_STRING = 2_000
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

    def __init__(
        self,
        repository: Repository,
        *,
        critical_agent: CriticalAgent | None = None,
        settings: Settings | None = None,
    ) -> None:
        """Wire the optional Critical Agent and EMR-flow settings.

        ``critical_agent`` and ``settings`` are optional so legacy callers and
        tests that construct ``CaseService(repository)`` keep working: with no
        settings the service falls back to the original questionnaire-gated
        submit path (``questionnaire_required=True``) and a ``disabled``
        Critical Agent, leaving pre-existing behaviour untouched. ``main``
        injects the real ``Settings`` (``questionnaire_required=False``) and the
        configured Critical Agent to enable the EMR + sufficiency-gate flow.
        """

        self.repository = repository
        self._critical_agent = critical_agent
        self._critical_agent_mode = (
            settings.critical_agent_mode if settings is not None else "disabled"
        )
        self._questionnaire_required = (
            settings.questionnaire_required if settings is not None else True
        )
        self._max_clarification_rounds = (
            settings.critical_agent_max_clarification_rounds
            if settings is not None
            else 0
        )

    @property
    def critical_agent(self) -> CriticalAgent | None:
        return self._critical_agent

    @critical_agent.setter
    def critical_agent(self, agent: CriticalAgent | None) -> None:
        """Late-inject the Critical Agent after the runtime bundle is built."""

        self._critical_agent = agent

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

    def save_patient_intake(
        self,
        case_id: str,
        patient_id: str,
        chief_complaint: str,
        expected_revision: int,
        *,
        idempotency_key: str,
        source: Literal["voice", "text"] = "text",
        transcription_id: str | None = None,
        request_id: str | None = None,
    ) -> PatientMedicalRecord:
        """Persist one owned draft intake using authoritative profile demographics."""

        self._validate_actor(patient_id)
        self._validate_revision(expected_revision)
        self._validate_key(idempotency_key)
        complaint = self._normalize_chief_complaint(chief_complaint)
        source, transcription_id = self._normalize_intake_source(
            source,
            transcription_id,
        )
        payload_hash = _canonical_hash(
            {
                "chief_complaint": complaint,
                "expected_revision": expected_revision,
                "source": source,
                "transcription_id": transcription_id,
            }
        )
        with self.repository.transaction() as connection:
            case, profile = self._owned_patient_case_and_profile(
                connection,
                case_id=case_id,
                patient_id=patient_id,
            )
            replay = self._idempotency_replay(
                connection,
                actor=patient_id,
                operation="save_patient_intake",
                resource_id=case_id,
                key=idempotency_key,
                payload_hash=payload_hash,
            )
            if replay is not None:
                if replay[0] != "patient_medical_record" or replay[1] != case_id:
                    _fail("RESOURCE_NOT_FOUND")
                return self._patient_medical_record(
                    case, profile, connection=connection
                )
            if case.status != "draft" or case.analysis_status != "not_started":
                _fail("INVALID_STATE_TRANSITION")
            self._require_revision(case, expected_revision)
            age, sex, sex_code = self._profile_demographics(profile, case.created_at)
            timestamp = _now()
            encoded_answers = (
                ("age", json.dumps(age, separators=(",", ":"))),
                ("sex", json.dumps(sex_code, ensure_ascii=False, separators=(",", ":"))),
                (
                    "chief_complaint",
                    json.dumps(complaint, ensure_ascii=False, separators=(",", ":")),
                ),
            )
            connection.executemany(
                """INSERT INTO answers(case_id, question_id, value_json, updated_at)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(case_id, question_id) DO UPDATE SET
                       value_json = excluded.value_json,
                       updated_at = excluded.updated_at""",
                [
                    (case_id, question_id, value_json, _iso(timestamp))
                    for question_id, value_json in encoded_answers
                ],
            )
            changed = connection.execute(
                """UPDATE cases SET age = ?, sex = ?, chief_complaint = ?,
                   revision = revision + 1, updated_at = ?
                   WHERE id = ? AND revision = ? AND status = 'draft'
                     AND analysis_status = 'not_started'""",
                (
                    age,
                    sex,
                    complaint,
                    _iso(timestamp),
                    case_id,
                    expected_revision,
                ),
            ).rowcount
            if changed != 1:
                self._raise_case_cas_failure(
                    connection,
                    case_id,
                    expected_revision,
                    {"draft"},
                )
            updated = self._required_case(case_id, connection)
            self._store_idempotency(
                connection,
                actor=patient_id,
                operation="save_patient_intake",
                resource_id=case_id,
                key=idempotency_key,
                payload_hash=payload_hash,
                response_type="patient_medical_record",
                response_ref=case_id,
                response_revision=updated.revision,
            )
            self.repository._insert_audit(
                connection,
                actor=patient_id,
                action="patient_intake_saved",
                resource_type="case",
                resource_id=case_id,
                revision=updated.revision,
                request_id=request_id,
            )
            return self._patient_medical_record(
                updated, profile, connection=connection
            )

    def get_patient_medical_record(
        self,
        case_id: str,
        patient_id: str,
    ) -> PatientMedicalRecord:
        """Read one minimal medical record through exact patient ownership."""

        self._validate_actor(patient_id)
        with self.repository.read_snapshot() as connection:
            case, profile = self._owned_patient_case_and_profile(
                connection,
                case_id=case_id,
                patient_id=patient_id,
            )
            return self._patient_medical_record(
                case,
                profile,
                connection=connection,
                missing_code="RESOURCE_NOT_FOUND",
            )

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
                    safety=self._case_safety(case, connection),
                )
            case = self._required_case(case_id, connection)
            if case.status != "draft":
                _fail("INVALID_STATE_TRANSITION")
            self._require_revision(case, expected_revision)
            if self._questionnaire_required:
                # Legacy structured-questionnaire submit path.
                answers = self.repository.get_answers(case_id, connection=connection)
                missing = CORE_QUESTIONS.difference(answers)
                if missing:
                    _fail("VALIDATION_ERROR")
                raw_text = self._build_case_text(answers)
                flags = self._validated_red_flags(answers.get("red_flags"))
            else:
                # EMR-based submit (decision G): 主诉 + 现病史, no questionnaire.
                complaint = case.chief_complaint.strip()
                if not complaint:
                    _fail("VALIDATION_ERROR")
                # Sufficiency gate (decision D): when the Critical Agent is
                # enabled, submission is allowed only after a sufficient
                # assessment. ``disabled`` proceeds directly (decision C).
                if self._critical_agent_mode != "disabled":
                    latest = self.repository.get_latest_critical_assessment(
                        case_id, connection=connection
                    )
                    if (
                        latest is None
                        or not latest.sufficient
                        or latest.assessed_at < case.updated_at
                    ):
                        _fail("CRITICAL_ASSESSMENT_REQUIRED")
                present_illness = self.repository.get_present_illness(
                    case_id, connection=connection
                )
                if (
                    type(case.age) is not int
                    or not 0 <= case.age <= 150
                    or case.sex not in {"男", "女"}
                ):
                    _fail("VALIDATION_ERROR")
                raw_text = self._build_emr_case_text(
                    complaint,
                    present_illness,
                    age=case.age,
                    sex=case.sex,
                )
                flags = extract_red_flags_from_clinical_text(raw_text)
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
                    safety=self._case_safety(case, connection),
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
                safety=self._case_safety(updated, connection),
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

    def assess_critical(
        self,
        case_id: str,
        patient_id: str,
        *,
        idempotency_key: str | None = None,
        request_id: str | None = None,
    ) -> CriticalAssessment:
        """Run one Critical Agent sufficiency round over the current EMR.

        The assessment is append-only and idempotent per key. ``disabled`` mode
        (decision C) never calls the agent: it returns a sufficient verdict with
        a patient-facing notice so the patient can submit immediately. The
        round-limit override (decision E) unlocks submission with a notice once
        ``round >= max_rounds`` (``max_rounds=0`` = unlimited).
        """

        self._validate_actor(patient_id)
        if idempotency_key is not None:
            self._validate_key(idempotency_key)
        mode = self._critical_agent_mode
        max_rounds = self._max_clarification_rounds
        if idempotency_key is not None:
            # Expired idempotency rows may need deletion, so this lookup uses a
            # short write transaction. No Agent/provider call occurs under it.
            with self.repository.transaction() as connection:
                replay_case, _profile = self._owned_patient_case_and_profile(
                    connection, case_id=case_id, patient_id=patient_id,
                )
                payload_hash = _canonical_hash(
                    {
                        "case_id": case_id,
                        "mode": mode,
                        "round": "current",
                        "revision": replay_case.revision,
                    }
                )
                replay = self._idempotency_replay(
                    connection, actor=patient_id, operation="assess_critical",
                    resource_id=case_id, key=idempotency_key,
                    payload_hash=payload_hash,
                )
                if replay is not None:
                    stored = self.repository.get_latest_critical_assessment(
                        case_id, connection=connection
                    )
                    if stored is None:
                        _fail("RESOURCE_NOT_FOUND")
                    return self._critical_assessment_from_record(stored)

        with self.repository.read_snapshot() as connection:
            case, profile = self._owned_patient_case_and_profile(
                connection, case_id=case_id, patient_id=patient_id,
            )
            if case.status != "draft" or case.analysis_status != "not_started":
                _fail("INVALID_STATE_TRANSITION")
            medical_record = self._patient_medical_record(
                case, profile, connection=connection
            )
            snapshot_revision = case.revision
            round_number = self.repository.count_clarification_exchanges(
                case_id, connection=connection
            )

        # A Critical verdict is meaningful only for the exact EMR revision it
        # assessed. Binding the idempotency payload to that revision prevents a
        # reused key from replaying a verdict after the patient edits the case.
        payload_hash = _canonical_hash(
            {
                "case_id": case_id,
                "mode": mode,
                "round": "current",
                "revision": snapshot_revision,
            }
        )

        assessed_at = _now()
        if mode == "disabled":
            assessment = CriticalAssessment(
                case_id=case_id, mode="disabled", sufficient=True,
                missing_dimensions=[], follow_up_prompts=[], confidence=1.0,
                agent_version="gastromas-critical-disabled",
                assessed_at=assessed_at, round=round_number,
                max_rounds=max_rounds,
                notice=(
                    "未启用信息充分性核查，当前信息可能不足以支撑准确诊断，"
                    "建议尽量描述详细。"
                ),
            )
        else:
            agent = self._critical_agent
            if agent is None:
                _fail("CRITICAL_AGENT_UNAVAILABLE")
            agent_case = CriticalAgentCase(
                case_id=case_id, medical_record=medical_record,
            )
            try:
                raw_verdict = agent.assess(agent_case)
                verdict = SufficiencyVerdict.model_validate(raw_verdict)
            except CriticalAgentError:
                raise
            except ValidationError:
                raise CriticalAgentError(
                    "CRITICAL_AGENT_RESPONSE_INVALID"
                ) from None
            except Exception:
                raise CriticalAgentError("CRITICAL_AGENT_UNAVAILABLE") from None
            if (
                verdict.case_id != case_id
                or verdict.agent_version != agent.agent_version
            ):
                raise CriticalAgentError("CRITICAL_AGENT_RESPONSE_INVALID")
            notice: str | None = None
            sufficient = verdict.sufficient
            missing_dimensions = verdict.missing_dimensions
            prompts = verdict.follow_up_prompts
            if (
                round_number >= max_rounds
                and not sufficient
            ):
                # The final valid insufficient verdict releases the patient
                # silently; provider/contract failures never reach this branch.
                sufficient = True
                missing_dimensions = []
                prompts = []
            assessment = CriticalAssessment(
                case_id=case_id, mode=mode, sufficient=sufficient,
                missing_dimensions=missing_dimensions,
                follow_up_prompts=prompts, confidence=verdict.confidence,
                agent_version=agent.agent_version,
                assessed_at=assessed_at,
                round=round_number, max_rounds=max_rounds, notice=notice,
            )

        with self.repository.transaction() as connection:
            current, _profile = self._owned_patient_case_and_profile(
                connection, case_id=case_id, patient_id=patient_id,
            )
            if (
                current.status != "draft"
                or current.analysis_status != "not_started"
            ):
                _fail("INVALID_STATE_TRANSITION")
            if current.revision != snapshot_revision:
                _fail("VERSION_CONFLICT")
            if idempotency_key is not None:
                replay = self._idempotency_replay(
                    connection, actor=patient_id, operation="assess_critical",
                    resource_id=case_id, key=idempotency_key,
                    payload_hash=payload_hash,
                )
                if replay is not None:
                    stored = self.repository.get_latest_critical_assessment(
                        case_id, connection=connection
                    )
                    if stored is None:
                        _fail("RESOURCE_NOT_FOUND")
                    return self._critical_assessment_from_record(stored)
            self.repository.insert_critical_assessment(
                connection=connection, case_id=case_id, mode=assessment.mode,
                sufficient=assessment.sufficient,
                missing_dimensions_json=self._serialize_missing_dimensions(
                    assessment.missing_dimensions
                ),
                follow_up_prompts_json=self._serialize_follow_up_prompts(
                    assessment.follow_up_prompts
                ),
                confidence=assessment.confidence,
                agent_version=assessment.agent_version,
                round=assessment.round, max_rounds=assessment.max_rounds,
                notice=assessment.notice, assessed_at=assessment.assessed_at,
            )
            if idempotency_key is not None:
                self._store_idempotency(
                    connection, actor=patient_id, operation="assess_critical",
                    resource_id=case_id, key=idempotency_key,
                    payload_hash=payload_hash, response_type="critical_assessment",
                    response_ref=case_id, response_revision=current.revision,
                )
            self.repository._insert_audit(
                connection, actor=patient_id, action="critical_assessed",
                resource_type="case", resource_id=case_id,
                revision=current.revision, request_id=request_id,
            )
            return assessment

    def get_latest_critical_assessment(
        self,
        case_id: str,
        patient_id: str,
    ) -> CriticalAssessment | None:
        """Return the newest stored assessment for an owned case, or None."""

        self._validate_actor(patient_id)
        with self.repository.read_snapshot() as connection:
            case, _profile = self._owned_patient_case_and_profile(
                connection, case_id=case_id, patient_id=patient_id,
            )
            record = self.repository.get_latest_critical_assessment(
                case_id, connection=connection
            )
            if record is not None and record.assessed_at < case.updated_at:
                # A changed intake/clarification invalidates the prior verdict.
                # The next patient-page load must assess the current EMR rather
                # than render prompts for an older revision.
                record = None
            if record is None:
                # When the Critical Agent is disabled and no assessment was ever
                # stored, synthesise the disabled-mode verdict so the patient UI
                # can render the decision-C notice without a prior POST.
                if self._critical_agent_mode == "disabled":
                    return CriticalAssessment(
                        case_id=case.id, mode="disabled", sufficient=True,
                        missing_dimensions=[], follow_up_prompts=[],
                        confidence=1.0,
                        agent_version="gastromas-critical-disabled",
                        assessed_at=case.updated_at, round=0,
                        max_rounds=self._max_clarification_rounds,
                        notice=(
                            "未启用信息充分性核查，当前信息可能不足以支撑准确诊断，"
                            "建议尽量描述详细。"
                        ),
                    )
                return None
            return self._critical_assessment_from_record(record)

    def save_clarification(
        self,
        case_id: str,
        patient_id: str,
        answers: Sequence[ClarificationAnswer] | Mapping[str, object],
        expected_revision: int,
        *,
        idempotency_key: str,
        request_id: str | None = None,
    ) -> ClarificationResult:
        """Append one clarification round to the present illness and bump revision.

        Each answer must reference a ``prompt_id`` from the latest assessment's
        follow-up prompts (decision B/D): the patient answers the open prompts,
        the text is folded into ``present_illness`` as one body with the EMR,
        and the case revision advances so the EMR preview page can re-assess.
        """

        self._validate_actor(patient_id)
        self._validate_revision(expected_revision)
        self._validate_key(idempotency_key)
        normalized = self._normalize_clarification_answers(answers)
        payload_hash = _canonical_hash(
            {"answers": [a.model_dump(mode="json") for a in normalized],
             "expected_revision": expected_revision}
        )
        with self.repository.transaction() as connection:
            case, profile = self._owned_patient_case_and_profile(
                connection, case_id=case_id, patient_id=patient_id,
            )
            replay = self._idempotency_replay(
                connection, actor=patient_id, operation="save_clarification",
                resource_id=case_id, key=idempotency_key,
                payload_hash=payload_hash,
            )
            if replay is not None:
                updated = self._required_case(case_id, connection)
                exchanges = self.repository.list_clarification_exchanges(
                    case_id, connection=connection
                )
                if not exchanges:
                    _fail("RESOURCE_NOT_FOUND")
                return ClarificationResult(
                    exchange=self._exchange_from_record(exchanges[-1]),
                    case=updated,
                )
            if case.status != "draft" or case.analysis_status != "not_started":
                _fail("INVALID_STATE_TRANSITION")
            self._require_revision(case, expected_revision)
            latest = self.repository.get_latest_critical_assessment(
                case_id, connection=connection
            )
            if latest is None or latest.sufficient:
                # No open follow-ups to answer — nothing to clarify.
                _fail("INVALID_STATE_TRANSITION")
            prompts = self._parse_follow_up_prompts(latest.follow_up_prompts_json)
            prompt_by_id = {p.id: p for p in prompts}
            for answer in normalized:
                if answer.prompt_id not in prompt_by_id:
                    _fail("VALIDATION_ERROR")
            existing_illness = self.repository.get_present_illness(
                case_id, connection=connection
            )
            appended = self._render_clarification_text(normalized, prompt_by_id)
            new_illness = (
                appended if not existing_illness.strip()
                else f"{existing_illness.strip()}\n{appended}"
            )
            if len(new_illness) > 8_000:
                _fail("VALIDATION_ERROR")
            timestamp = _now()
            self.repository.upsert_present_illness(
                case_id, new_illness, updated_at=timestamp, connection=connection,
            )
            round_number = self.repository.count_clarification_exchanges(
                case_id, connection=connection
            ) + 1
            exchange_id = self.repository.insert_clarification_exchange(
                connection=connection, case_id=case_id, round=round_number,
                prompts_json=self._serialize_follow_up_prompts(prompts),
                answers_json=self._serialize_clarification_answers(normalized),
                appended_present_illness=appended, created_at=timestamp,
            )
            changed = connection.execute(
                """UPDATE cases SET revision = revision + 1, updated_at = ?
                   WHERE id = ? AND revision = ? AND status = 'draft'
                     AND analysis_status = 'not_started'""",
                (_iso(timestamp), case_id, expected_revision),
            ).rowcount
            if changed != 1:
                self._raise_case_cas_failure(
                    connection, case_id, expected_revision, {"draft"}
                )
            updated = self._required_case(case_id, connection)
            self._store_idempotency(
                connection, actor=patient_id, operation="save_clarification",
                resource_id=case_id, key=idempotency_key,
                payload_hash=payload_hash, response_type="clarification_exchange",
                response_ref=exchange_id, response_revision=updated.revision,
            )
            self.repository._insert_audit(
                connection, actor=patient_id, action="clarification_saved",
                resource_type="case", resource_id=case_id,
                revision=updated.revision, request_id=request_id,
            )
            exchanges = self.repository.list_clarification_exchanges(
                case_id, connection=connection
            )
            return ClarificationResult(
                exchange=self._exchange_from_record(exchanges[-1]),
                case=updated,
            )

    def list_clarification_exchanges(
        self,
        case_id: str,
        patient_id: str,
    ) -> list[ClarificationExchange]:
        """Return the full clarification history for an owned case."""

        self._validate_actor(patient_id)
        with self.repository.read_snapshot() as connection:
            self._owned_patient_case_and_profile(
                connection, case_id=case_id, patient_id=patient_id,
            )
            rows = self.repository.list_clarification_exchanges(
                case_id, connection=connection
            )
            return [self._exchange_from_record(row) for row in rows]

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

    def _owned_patient_case_and_profile(
        self,
        connection: sqlite3.Connection,
        *,
        case_id: str,
        patient_id: str,
    ) -> tuple[CaseRecord, PatientProfileRecord]:
        case = self.repository.get_case(case_id, connection=connection)
        if case is None or not self.repository.patient_owns_case(
            patient_id,
            case_id,
            connection=connection,
        ):
            _fail("RESOURCE_NOT_FOUND")
        profile = self.repository.get_patient_profile(
            patient_id,
            connection=connection,
        )
        if profile is None:
            raise PatientIntakeError()
        return case, profile

    @staticmethod
    def _normalize_chief_complaint(value: object) -> str:
        if type(value) is not str:
            _fail("VALIDATION_ERROR")
        normalized = value.strip()
        if not normalized or len(normalized) > 500:
            _fail("VALIDATION_ERROR")
        return normalized

    @staticmethod
    def _normalize_intake_source(
        source: object,
        transcription_id: object,
    ) -> tuple[Literal["voice", "text"], str | None]:
        if type(source) is not str or source not in {"voice", "text"}:
            _fail("VALIDATION_ERROR")
        if transcription_id is None:
            if source == "voice":
                _fail("VALIDATION_ERROR")
            return source, None  # type: ignore[return-value]
        if source == "text":
            _fail("VALIDATION_ERROR")
        valid = False
        if type(transcription_id) is str:
            try:
                parsed = UUID(transcription_id)
                valid = parsed.version == 4 and str(parsed) == transcription_id
            except ValueError:
                valid = False
        if not valid:
            _fail("VALIDATION_ERROR")
        return source, transcription_id  # type: ignore[return-value]

    @staticmethod
    def _profile_demographics(
        profile: PatientProfileRecord,
        case_created_at: datetime,
    ) -> tuple[int, Literal["男", "女"], Literal["male", "female"]]:
        age = age_on_case_creation(profile.birth_date, case_created_at)
        if profile.sex == "男":
            return age, "男", "male"
        if profile.sex == "女":
            return age, "女", "female"
        raise PatientIntakeError()

    def _patient_medical_record(
        self,
        case: CaseRecord,
        profile: PatientProfileRecord,
        *,
        connection: sqlite3.Connection | None = None,
        missing_code: Literal["INVALID_STATE_TRANSITION", "RESOURCE_NOT_FOUND"] = (
            "INVALID_STATE_TRANSITION"
        ),
    ) -> PatientMedicalRecord:
        patient_name = profile.display_name.strip()
        complaint = case.chief_complaint.strip()
        if (
            not patient_name
            or patient_name != profile.display_name
            or not complaint
            or complaint != case.chief_complaint
            or len(complaint) > 500
        ):
            if not patient_name or patient_name != profile.display_name:
                raise PatientIntakeError()
            _fail(missing_code)
        age, sex, _sex_code = self._profile_demographics(
            profile,
            case.created_at,
        )
        present_illness = self.repository.get_present_illness(
            case.id, connection=connection
        )
        return PatientMedicalRecord(
            case_id=case.id,
            patient_name=patient_name,
            age=age,
            sex=sex,
            chief_complaint=complaint,
            present_illness=present_illness,
            updated_at=case.updated_at,
            revision=case.revision,
        )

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

    def _case_safety(
        self,
        case: CaseRecord,
        connection: sqlite3.Connection,
    ) -> SafetyResult:
        if self._questionnaire_required:
            return evaluate_red_flags(self._red_flags(case.id, connection))
        text = case.raw_case_text
        if not text:
            text = self._build_emr_case_text(
                case.chief_complaint,
                self.repository.get_present_illness(
                    case.id, connection=connection
                ),
                age=case.age,
                sex=case.sex,
            )
        return evaluate_red_flags(extract_red_flags_from_clinical_text(text))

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

    @staticmethod
    def _build_emr_case_text(
        chief_complaint: str,
        present_illness: str,
        *,
        age: int | None = None,
        sex: str | None = None,
    ) -> str:
        """Build diagnosis input from authoritative demographics and the EMR.

        Patient name is deliberately excluded because it is unnecessary PHI for
        diagnosis. Age and sex materially affect clinical interpretation and are
        already sourced from the authenticated patient profile.
        """

        lines: list[str] = []
        if age is not None:
            lines.append(f"年龄：{age}岁")
        if sex in {"男", "女", "未知"}:
            lines.append(f"性别：{sex}")
        lines.append(f"主诉：{chief_complaint}")
        illness = present_illness.strip()
        if illness:
            lines.append(f"现病史：{illness}")
        text = "\n".join(lines)
        if not text or len(text) > 8_000:
            _fail("VALIDATION_ERROR")
        return text

    @staticmethod
    def _serialize_missing_dimensions(
        dimensions: Sequence[MissingDimension],
    ) -> str:
        return json.dumps(
            [d.model_dump(mode="json") for d in dimensions],
            ensure_ascii=False, separators=(",", ":"),
        )

    @staticmethod
    def _serialize_follow_up_prompts(prompts: Sequence[FollowUpPrompt]) -> str:
        return json.dumps(
            [p.model_dump(mode="json") for p in prompts],
            ensure_ascii=False, separators=(",", ":"),
        )

    @staticmethod
    def _serialize_clarification_answers(
        answers: Sequence[ClarificationAnswer],
    ) -> str:
        return json.dumps(
            [a.model_dump(mode="json") for a in answers],
            ensure_ascii=False, separators=(",", ":"),
        )

    @staticmethod
    def _parse_missing_dimensions(raw: str) -> list[MissingDimension]:
        try:
            payload = json.loads(raw)
            return [MissingDimension.model_validate(item) for item in payload]
        except (ValidationError, ValueError, TypeError):
            _fail("INTERNAL_ERROR")

    @staticmethod
    def _parse_follow_up_prompts(raw: str) -> list[FollowUpPrompt]:
        try:
            payload = json.loads(raw)
            return [FollowUpPrompt.model_validate(item) for item in payload]
        except (ValidationError, ValueError, TypeError):
            _fail("INTERNAL_ERROR")

    @staticmethod
    def _normalize_clarification_answers(
        answers: Sequence[ClarificationAnswer] | Mapping[str, object],
    ) -> list[ClarificationAnswer]:
        if isinstance(answers, Mapping):
            items = answers.get("answers")
            if not isinstance(items, list):
                _fail("VALIDATION_ERROR")
            raw = items
        else:
            raw = list(answers)
        if not 1 <= len(raw) <= MAX_FOLLOW_UP_PROMPTS:
            _fail("VALIDATION_ERROR")
        normalized: list[ClarificationAnswer] = []
        seen: set[str] = set()
        for item in raw:
            if isinstance(item, ClarificationAnswer):
                normalized.append(item)
            else:
                try:
                    normalized.append(ClarificationAnswer.model_validate(item))
                except (ValidationError, ValueError, TypeError):
                    _fail("VALIDATION_ERROR")
            if normalized[-1].prompt_id in seen:
                _fail("VALIDATION_ERROR")
            seen.add(normalized[-1].prompt_id)
        return normalized

    @staticmethod
    def _render_clarification_text(
        answers: Sequence[ClarificationAnswer],
        prompt_by_id: Mapping[str, FollowUpPrompt],
    ) -> str:
        """Render one round's answers as readable 现病史 fragments (decision B)."""

        lines: list[str] = []
        for answer in answers:
            prompt = prompt_by_id[answer.prompt_id]
            lines.append(f"问：{prompt.prompt_text}")
            lines.append(f"答：{answer.value}")
        return "\n".join(lines)

    def _critical_assessment_from_record(
        self,
        record: CriticalAssessmentRecord,
    ) -> CriticalAssessment:
        return CriticalAssessment(
            case_id=record.case_id, mode=record.mode,
            sufficient=record.sufficient,
            missing_dimensions=self._parse_missing_dimensions(
                record.missing_dimensions_json
            ),
            follow_up_prompts=self._parse_follow_up_prompts(
                record.follow_up_prompts_json
            ),
            confidence=record.confidence, agent_version=record.agent_version,
            assessed_at=record.assessed_at, round=record.round,
            max_rounds=record.max_rounds, notice=record.notice,
        )

    @staticmethod
    def _exchange_from_record(
        record: ClarificationExchangeRecord,
    ) -> ClarificationExchange:
        try:
            prompts = [
                FollowUpPrompt.model_validate(item)
                for item in json.loads(record.prompts_json)
            ]
            answers = [
                ClarificationAnswer.model_validate(item)
                for item in json.loads(record.answers_json)
            ]
        except (ValidationError, ValueError, TypeError):
            _fail("INTERNAL_ERROR")
        return ClarificationExchange(
            id=record.id, case_id=record.case_id, round=record.round,
            prompts=prompts, answers=answers,
            appended_present_illness=record.appended_present_illness,
            created_at=record.created_at,
        )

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
        if expires < _now():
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
