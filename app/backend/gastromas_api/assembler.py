"""Authorized persistence-to-HTTP projection assembly.

This is the only layer allowed to join persistence records into patient and
doctor response objects. It deliberately keeps authorization queries ahead of
all clinical-detail reads and returns strict public DTOs only.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Mapping
from typing import TypeAlias
from uuid import UUID

from pydantic import ValidationError

from .agent.critical_contract import ClarificationAnswer, FollowUpPrompt
from .agent.runtime import AnalysisResult
from .api_models import (
    AnswersView,
    DoctorCaseDetailView,
    DoctorClarificationHistoryView,
    DoctorClarificationPromptAnswerView,
    DoctorQueueView,
    RevisionView,
)
from .auth import AuthError, PatientPrincipal, authorize_patient_case
from .contracts import (
    AnalysisJobView,
    Answer,
    AnswerValue,
    PatientAnalysisJobView,
    PatientCaseView,
    Urgency,
)
from .projections import (
    CaseProjectionSource,
    ConsultationProjectionSource,
    PreparationCode,
    ProjectionError,
    to_doctor_case_view,
    to_doctor_queue_item,
    to_patient_job_view,
    to_patient_view,
)
from .questionnaire import CORE_QUESTIONS, QUESTIONNAIRE, QUESTION_BY_ID
from .repository import (
    DOCTOR_QUEUE_DEFAULT_LIMIT,
    DOCTOR_QUEUE_STATUSES,
    DOCTOR_QUEUE_URGENCIES,
    MAX_CONSULTATION_JSON_BYTES,
    MAX_TRANSCRIPT_ITEM_CHARS,
    MAX_TRANSCRIPT_ITEMS,
    MAX_TRANSCRIPT_TOTAL_CHARS,
    CaseRecord,
    ClarificationExchangeRecord,
    ConsultationRecord,
    DoctorQueueProjectionRecord,
    DoctorQueueStatus,
    JobRecord,
    Repository,
    RevisionRecord,
)
from .security import SafetyResult, evaluate_red_flags, redact_clinical_text


DoctorQueueUrgency: TypeAlias = Urgency

_EXPECTED_JOB_STATUS = {
    "queued": "queued",
    "running": "running",
    "succeeded": "succeeded",
    "failed": "failed",
    "cancelled": "cancelled",
}
_TEXT_LIMITS = {
    "chief_complaint": 500,
    "medical_history": 2_000,
    "medication_details": 1_000,
    "additional_information": 2_000,
}
_DOCTOR_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@-]{0,199}\Z")
_FASTING_EXAM_MARKERS = ("胃镜", "肠镜", "内镜", "超声")


class ProjectionAssembler:
    """Build authorized, allowlisted API projections from SQLite snapshots."""

    def __init__(
        self,
        repository: Repository,
        *,
        questionnaire_required: bool = True,
    ) -> None:
        if not isinstance(repository, Repository):
            raise TypeError("repository must be a Repository")
        if type(questionnaire_required) is not bool:
            raise TypeError("questionnaire_required must be a boolean")
        self.repository = repository
        self._questionnaire_required = questionnaire_required

    def build_patient_case(
        self,
        case_id: str,
        principal: PatientPrincipal,
    ) -> PatientCaseView:
        """Build the fixed patient case view after exact case authorization."""

        with self.repository.read_snapshot() as connection:
            return self.build_patient_case_in_snapshot(
                case_id, principal, connection=connection,
            )

    def build_patient_case_in_snapshot(
        self,
        case_id: str,
        principal: PatientPrincipal,
        *,
        connection: sqlite3.Connection,
    ) -> PatientCaseView:
        """Build the same patient-safe view inside the caller's DB snapshot."""

        self._authorize_patient_case(
            principal, case_id, connection=connection,
        )
        case = self.repository.get_case(case_id, connection=connection)
        if case is None:
            raise AuthError("RESOURCE_NOT_FOUND")
        source, analysis, safety = self._case_source(case, connection)
        return to_patient_view(source, analysis, safety)

    def build_patient_job(
        self,
        job_id: str,
        principal: PatientPrincipal,
    ) -> PatientAnalysisJobView:
        """Build one coarse job view through the principal's case scope."""

        if not isinstance(principal, PatientPrincipal):
            raise AuthError("RESOURCE_NOT_FOUND")
        _require_resource_id(job_id)
        with self.repository.read_snapshot() as connection:
            if principal.account_id is not None:
                job = self.repository.get_job(job_id, connection=connection)
                if job is not None and not self.repository.patient_owns_case(
                    principal.account_id, job.case_id, connection=connection,
                ):
                    job = None
            else:
                assert principal.case_id is not None
                job = self.repository.get_job_for_case(
                    job_id, principal.case_id, connection=connection,
                )
            if job is None:
                raise AuthError("RESOURCE_NOT_FOUND")
            view = to_patient_job_view(_job_view(job))
            if view is None:
                raise ProjectionError()
            return view

    def resolve_patient_job_case_id(
        self,
        job_id: str,
        principal: PatientPrincipal,
    ) -> str:
        """Resolve a job to its authorized case without relying on legacy scope."""

        if not isinstance(principal, PatientPrincipal):
            raise AuthError("RESOURCE_NOT_FOUND")
        _require_resource_id(job_id)
        with self.repository.read_snapshot() as connection:
            job = self.repository.get_job(job_id, connection=connection)
            if job is None:
                raise AuthError("RESOURCE_NOT_FOUND")
            if principal.account_id is not None:
                if not self.repository.patient_owns_case(
                    principal.account_id, job.case_id, connection=connection,
                ):
                    raise AuthError("RESOURCE_NOT_FOUND")
            else:
                assert principal.case_id is not None
                if job.case_id != principal.case_id:
                    raise AuthError("RESOURCE_NOT_FOUND")
            return job.case_id

    def build_patient_answers(
        self,
        case_id: str,
        principal: PatientPrincipal,
    ) -> AnswersView:
        """Return answers, revision and timestamp from one authorized snapshot."""

        self._authorize_patient_case(principal, case_id)
        with self.repository.read_snapshot() as connection:
            case = self.repository.get_case(case_id, connection=connection)
            if case is None:
                raise AuthError("RESOURCE_NOT_FOUND")
            persisted = self.repository.get_answers(
                case_id,
                connection=connection,
            )
            answers, _safe_values = _safe_answers(persisted)
            return AnswersView(
                answers=answers,
                revision=case.revision,
                updated_at=case.updated_at,
            )

    def _authorize_patient_case(
        self,
        principal: PatientPrincipal,
        case_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> None:
        if not isinstance(principal, PatientPrincipal):
            raise AuthError("RESOURCE_NOT_FOUND")
        if principal.account_id is None:
            authorize_patient_case(principal, case_id)
            return
        if not self.repository.patient_owns_case(
            principal.account_id, case_id, connection=connection,
        ):
            raise AuthError("RESOURCE_NOT_FOUND")

    def build_doctor_queue(
        self,
        doctor_id: str,
        status: DoctorQueueStatus | None = None,
        urgency: DoctorQueueUrgency | None = None,
    ) -> DoctorQueueView:
        """Build the bounded minimal queue without loading answers or analysis."""

        _require_doctor_id(doctor_id)
        _require_queue_filters(status, urgency)
        rows = self.repository.list_case_projections_for_doctor(
            doctor_id,
            status=status,
            urgency=urgency,
            limit=DOCTOR_QUEUE_DEFAULT_LIMIT,
        )
        items = []
        for row in rows:
            _validate_queue_row(row, doctor_id)
            items.append(
                to_doctor_queue_item(
                    CaseProjectionSource(
                        id=row.id,
                        status=row.status,
                        analysis_status=row.analysis_status,
                        base_urgency=row.base_urgency,
                        age=row.age,
                        sex=row.sex,
                        chief_complaint=row.chief_complaint,
                        updated_at=row.updated_at,
                        revision=row.revision,
                    ),
                    SafetyResult.routine(),
                )
            )
        return DoctorQueueView(items=items)

    def build_doctor_case(
        self,
        case_id: str,
        doctor_id: str,
    ) -> DoctorCaseDetailView:
        """Build one authorized doctor detail with safe revision history."""

        _require_resource_id(case_id)
        _require_doctor_id(doctor_id)
        with self.repository.read_snapshot() as connection:
            case = self.repository.get_case_for_doctor(
                case_id,
                doctor_id,
                connection=connection,
            )
            if case is None:
                raise AuthError("RESOURCE_NOT_FOUND")
            source, analysis, safety = self._case_source(case, connection)
            consultation_record = self.repository.get_consultation(
                case.id,
                connection=connection,
            )
            consultation = _consultation_source(
                case,
                doctor_id,
                consultation_record,
            )
            revision_records = self.repository.list_revisions(
                case.id,
                connection=connection,
            )
            revisions = _revision_views(
                case,
                doctor_id,
                consultation_record,
                revision_records,
            )
            doctor_case = to_doctor_case_view(
                source,
                analysis,
                safety,
                consultation,
            )
            patient_name = self._authorized_patient_name(
                case.id,
                doctor_id,
                connection=connection,
            )
            present_illness = _redact_text(
                self.repository.get_present_illness(
                    case.id,
                    connection=connection,
                )
            )
            clarification_history = _doctor_clarification_history(
                self.repository.list_clarification_exchanges(
                    case.id,
                    connection=connection,
                )
            )
            return DoctorCaseDetailView(
                case=doctor_case,
                patient_name=patient_name,
                present_illness=present_illness,
                clarification_history=clarification_history,
                revisions=revisions,
            )

    def _authorized_patient_name(
        self,
        case_id: str,
        doctor_id: str,
        *,
        connection: sqlite3.Connection,
    ) -> str | None:
        account = self.repository.get_account(doctor_id, connection=connection)
        profile = self.repository.get_doctor_profile(
            doctor_id,
            connection=connection,
        )
        if (
            account is None
            or account.role != "doctor"
            or account.status != "active"
            or profile is None
            or profile.verification_status != "approved"
        ):
            return None
        patient_profile = self.repository.get_case_owner_profile(
            case_id,
            connection=connection,
        )
        return None if patient_profile is None else patient_profile.display_name

    def _case_source(
        self,
        case: CaseRecord,
        connection: sqlite3.Connection,
    ) -> tuple[CaseProjectionSource, AnalysisResult | None, SafetyResult]:
        raw_answers = self.repository.get_answers(
            case.id,
            connection=connection,
        )
        job_count = self.repository.count_jobs(
            case.id,
            connection=connection,
        )
        answers, safe_values = _safe_answers(raw_answers)
        _validate_case_answers(
            case,
            raw_answers,
            has_job=job_count > 0,
            questionnaire_required=self._questionnaire_required,
        )
        safety = _safety_from_answers(safe_values)
        job, analysis = self._current_job_and_analysis(
            case,
            connection,
            job_count=job_count,
        )
        source = CaseProjectionSource(
            id=case.id,
            status=case.status,
            analysis_status=case.analysis_status,
            base_urgency=case.base_urgency,
            age=case.age,
            sex=case.sex,
            chief_complaint=_safe_case_complaint(case, safe_values),
            answers=answers,
            patient_story=_patient_story(safe_values),
            preparation_codes=_preparation_codes(
                case,
                safe_values,
                safety,
                analysis,
            ),
            job=None if job is None else _job_view(job),
            updated_at=case.updated_at,
            revision=case.revision,
        )
        return source, analysis, safety

    def _current_job_and_analysis(
        self,
        case: CaseRecord,
        connection: sqlite3.Connection,
        *,
        job_count: int,
    ) -> tuple[JobRecord | None, AnalysisResult | None]:
        analysis_job_id = self.repository.get_analysis_job_id(
            case.id,
            connection=connection,
        )
        if case.current_job_id is None:
            if (
                case.status != "draft"
                or case.analysis_status != "not_started"
                or case.claimed_by is not None
                or analysis_job_id is not None
                or job_count != 0
            ):
                raise ProjectionError()
            return None, None
        expected_status = _EXPECTED_JOB_STATUS.get(case.analysis_status)
        if expected_status is None or not _case_job_state_matches(case):
            raise ProjectionError()
        job = self.repository.get_job_for_case(
            case.current_job_id,
            case.id,
            connection=connection,
        )
        if job is None or job.status != expected_status:
            raise ProjectionError()
        if job.status != "succeeded":
            if analysis_job_id is not None:
                raise ProjectionError()
            return job, None
        if analysis_job_id != job.id:
            raise ProjectionError()
        analysis = self.repository.get_analysis_for_job(
            case.id,
            job.id,
            connection=connection,
        )
        if analysis is None:
            raise ProjectionError()
        if case.claimed_by is None and (
            (case.status == "waiting" and analysis.needs_clinician_review)
            or (
                case.status == "needs_clinician_review"
                and not analysis.needs_clinician_review
            )
        ):
            raise ProjectionError()
        return job, analysis


def _case_job_state_matches(case: CaseRecord) -> bool:
    if case.analysis_status in {"queued", "running"}:
        return case.status == "analyzing" and case.claimed_by is None
    if case.analysis_status in {"failed", "cancelled"}:
        return case.status == "analysis_failed" and case.claimed_by is None
    if case.analysis_status != "succeeded":
        return False
    if case.status in {"waiting", "needs_clinician_review"}:
        return case.claimed_by is None
    if case.status in {"in_consultation", "completed"}:
        return (
            case.claimed_by is not None
            and _DOCTOR_ID.fullmatch(case.claimed_by) is not None
        )
    return False


def _validate_case_answers(
    case: CaseRecord,
    persisted: Mapping[str, AnswerValue],
    *,
    has_job: bool,
    questionnaire_required: bool,
) -> None:
    if (
        questionnaire_required
        and (case.status != "draft" or has_job)
        and not CORE_QUESTIONS.issubset(persisted)
    ):
        raise ProjectionError()

    age = persisted.get("age")
    expected_age = age if type(age) is int else None
    sex = persisted.get("sex")
    expected_sex = (
        _option_label("sex", sex)
        if type(sex) is str
        else "未知"
    )
    complaint = persisted.get("chief_complaint")
    expected_complaint = complaint.strip() if type(complaint) is str else ""
    if (
        case.age != expected_age
        or case.sex != expected_sex
        or case.chief_complaint != expected_complaint
    ):
        raise ProjectionError()


def _require_resource_id(value: object) -> str:
    if type(value) is not str:
        raise AuthError("RESOURCE_NOT_FOUND")
    try:
        parsed = UUID(value)
    except ValueError:
        raise AuthError("RESOURCE_NOT_FOUND") from None
    if parsed.version != 4 or str(parsed) != value:
        raise AuthError("RESOURCE_NOT_FOUND")
    return value


def _require_doctor_id(value: object) -> str:
    if type(value) is not str or _DOCTOR_ID.fullmatch(value) is None:
        raise AuthError("RESOURCE_NOT_FOUND")
    return value


def _require_queue_filters(status: object, urgency: object) -> None:
    status_valid = status is None or (
        type(status) is str and status in DOCTOR_QUEUE_STATUSES
    )
    urgency_valid = urgency is None or (
        type(urgency) is str and urgency in DOCTOR_QUEUE_URGENCIES
    )
    if not status_valid or not urgency_valid:
        raise ProjectionError("PROJECTION_FILTER_INVALID")


def _job_view(job: JobRecord) -> AnalysisJobView:
    return AnalysisJobView(
        id=job.id,
        status=job.status,
        stage=job.stage,
        progress=job.progress,
        error=job.error,
        created_at=job.created_at,
        updated_at=job.updated_at,
    )


def _validate_queue_row(row: object, doctor_id: str) -> None:
    if not isinstance(row, DoctorQueueProjectionRecord):
        raise ProjectionError()
    if row.status == "analyzing":
        valid = (
            row.claimed_by is None
            and row.base_urgency == "emergency"
            and row.analysis_status in {"queued", "running"}
            and row.current_job_status == row.analysis_status
            and row.analysis_job_id is None
        )
    elif row.status in {"waiting", "needs_clinician_review"}:
        valid = (
            row.claimed_by is None
            and row.analysis_status == "succeeded"
            and row.current_job_status == "succeeded"
            and row.analysis_job_id == row.current_job_id
        )
    elif row.status in {"in_consultation", "completed"}:
        valid = (
            row.claimed_by == doctor_id
            and row.analysis_status == "succeeded"
            and row.current_job_status == "succeeded"
            and row.analysis_job_id == row.current_job_id
        )
    else:
        valid = False
    if not valid:
        raise ProjectionError()


def _safe_answers(
    persisted: Mapping[str, AnswerValue],
) -> tuple[list[Answer], dict[str, AnswerValue]]:
    if any(question_id not in QUESTION_BY_ID for question_id in persisted):
        raise ProjectionError()
    safe_values: dict[str, AnswerValue] = {}
    answers: list[Answer] = []
    for question in QUESTIONNAIRE:
        if question.id not in persisted:
            continue
        value = persisted[question.id]
        safe_value = _safe_answer_value(question.id, value)
        safe_values[question.id] = safe_value
        answers.append(Answer(question_id=question.id, value=safe_value))
    return answers, safe_values


def _safe_answer_value(question_id: str, value: AnswerValue) -> AnswerValue:
    question = QUESTION_BY_ID[question_id]
    if question.type == "integer":
        if type(value) is not int or not 0 <= value <= 150:
            raise ProjectionError()
        return value
    if question.type == "text":
        limit = _TEXT_LIMITS[question_id]
        if type(value) is not str or len(value) > limit:
            raise ProjectionError()
        stripped = value.strip()
        if question.required and not stripped:
            raise ProjectionError()
        return _redact_text(stripped)
    codes = {option.code for option in question.options}
    if question.type == "multi":
        if (
            type(value) is not list
            or not value
            or any(type(item) is not str or item not in codes for item in value)
            or len(value) != len(set(value))
        ):
            raise ProjectionError()
        exclusive = {
            option.code for option in question.options if option.exclusive
        }
        if exclusive.intersection(value) and len(value) != 1:
            raise ProjectionError()
        return list(value)
    if type(value) is not str or value not in codes:
        raise ProjectionError()
    return value


def _redact_text(value: str) -> str:
    try:
        redacted, _ = redact_clinical_text(value)
    except (TypeError, ValueError):
        raise ProjectionError() from None
    return redacted


def _safe_case_complaint(
    case: CaseRecord,
    answers: Mapping[str, AnswerValue],
) -> str:
    value = answers.get("chief_complaint", case.chief_complaint)
    if type(value) is not str:
        raise ProjectionError()
    return _redact_text(value)[:500]


def _safety_from_answers(answers: Mapping[str, AnswerValue]) -> SafetyResult:
    value = answers.get("red_flags")
    if value is None:
        return SafetyResult.routine()
    if type(value) is not list:
        raise ProjectionError()
    emergency_codes = {
        option.code
        for option in QUESTION_BY_ID["red_flags"].options
        if option.emergency
    }
    return evaluate_red_flags(
        item for item in value if item in emergency_codes
    )


def _option_label(question_id: str, code: str) -> str:
    for option in QUESTION_BY_ID[question_id].options:
        if option.code == code:
            return option.clinical_label or option.label
    raise ProjectionError()


def _patient_story(answers: Mapping[str, AnswerValue]) -> list[str]:
    story: list[str] = []
    complaint = answers.get("chief_complaint")
    duration = answers.get("duration")
    if type(complaint) is str and complaint:
        duration_text = (
            _option_label("duration", duration)
            if type(duration) is str
            else ""
        )
        suffix = f"，患者回答症状已持续{duration_text}" if duration_text else ""
        story.append(f"{complaint}{suffix}。")

    red_flags = answers.get("red_flags")
    if type(red_flags) is list:
        active = [item for item in red_flags if item != "none"]
        if active:
            rendered = "、".join(
                _option_label("red_flags", item) for item in active
            )
            story.append(f"患者回答中提到：{rendered}。")
        else:
            story.append("患者回答暂未出现导诊所列危险信号。")

    history = answers.get("medical_history")
    if type(history) is str and history:
        story.append(f"相关既往史：{history}。")

    medication = answers.get("medication")
    medication_details = answers.get("medication_details")
    if type(medication) is str:
        rendered = _option_label("medication", medication)
        detail = (
            f"，{medication_details}"
            if type(medication_details) is str and medication_details
            else ""
        )
        story.append(f"长期用药情况：{rendered}{detail}。")

    additional = answers.get("additional_information")
    if type(additional) is str and additional:
        story.append(f"患者补充：{additional}。")
    return story


def _preparation_codes(
    case: CaseRecord,
    answers: Mapping[str, AnswerValue],
    safety: SafetyResult,
    analysis: AnalysisResult | None,
) -> list[PreparationCode]:
    codes: list[PreparationCode] = []
    history = answers.get("medical_history")
    additional = answers.get("additional_information")
    if case.status != "draft" or (
        (type(history) is str and bool(history))
        or (type(additional) is str and bool(additional))
    ):
        codes.append("bring_prior_records")

    medication = answers.get("medication")
    details = answers.get("medication_details")
    if medication in {"long_term", "unsure"} or (
        type(details) is str and bool(details)
    ):
        codes.append("bring_medication_list")

    if analysis is not None and any(
        marker in exam
        for exam in analysis.decisions.recommended_exams
        for marker in _FASTING_EXAM_MARKERS
    ):
        codes.append("follow_fasting_instructions")

    age = answers.get("age", case.age)
    if safety.urgency == "emergency" or (
        type(age) is int and (age < 18 or age >= 65)
    ):
        codes.append("arrange_companion")
    return codes


def _consultation_source(
    case: CaseRecord,
    doctor_id: str,
    record: ConsultationRecord | None,
) -> ConsultationProjectionSource | None:
    if record is None:
        if case.status in {"in_consultation", "completed"}:
            raise ProjectionError()
        return None
    if (
        record.case_id != case.id
        or record.doctor_id != doctor_id
        or case.claimed_by != doctor_id
        or case.status not in {"in_consultation", "completed"}
    ):
        raise ProjectionError()
    if (
        (case.status == "in_consultation" and record.completed_at is not None)
        or (
            case.status == "completed"
            and (
                record.completed_at is None
                or record.completed_at > record.saved_at
            )
        )
    ):
        raise ProjectionError()
    _validate_transcript_budget(record.transcript)
    return ConsultationProjectionSource(
        transcript=list(record.transcript),
        doctor_notes=record.doctor_notes,
        assessment=record.assessment,
        plan=record.plan,
        saved_at=record.saved_at,
        completed_at=record.completed_at,
    )


def _revision_views(
    case: CaseRecord,
    doctor_id: str,
    consultation: ConsultationRecord | None,
    records: list[RevisionRecord],
) -> list[RevisionView]:
    if records and (
        case.status != "completed"
        or consultation is None
        or consultation.doctor_id != doctor_id
        or consultation.completed_at is None
    ):
        raise ProjectionError()
    views: list[RevisionView] = []
    previous_by_field: dict[str, str] = {}
    assert consultation is not None or not records
    for record in records:
        if (
            consultation is None
            or consultation.completed_at is None
            or record.case_id != case.id
            or record.actor != doctor_id
            or record.created_at <= consultation.completed_at
            or record.created_at > consultation.saved_at
            or record.previous_value == record.next_value
            or (
                record.field in previous_by_field
                and record.previous_value != previous_by_field[record.field]
            )
        ):
            raise ProjectionError()
        previous_by_field[record.field] = record.next_value
        views.append(
            RevisionView(
                id=record.id,
                field=record.field,
                previous_value=record.previous_value,
                next_value=record.next_value,
                reason=record.reason,
                created_at=record.created_at,
            )
        )
    if consultation is not None and any(
        getattr(consultation, field) != value
        for field, value in previous_by_field.items()
    ):
        raise ProjectionError()
    return views


def _doctor_clarification_history(
    records: list[ClarificationExchangeRecord],
) -> list[DoctorClarificationHistoryView]:
    history: list[DoctorClarificationHistoryView] = []
    for record in records:
        try:
            raw_prompts = json.loads(record.prompts_json)
            raw_answers = json.loads(record.answers_json)
            if not isinstance(raw_prompts, list) or not isinstance(raw_answers, list):
                raise ValueError
            prompts = [FollowUpPrompt.model_validate(item) for item in raw_prompts]
            answers = [
                ClarificationAnswer.model_validate(item) for item in raw_answers
            ]
            prompt_ids = [prompt.id for prompt in prompts]
            answer_ids = [answer.prompt_id for answer in answers]
            if (
                len(prompt_ids) != len(set(prompt_ids))
                or len(answer_ids) != len(set(answer_ids))
                or not set(answer_ids).issubset(prompt_ids)
            ):
                raise ValueError
            answer_by_id = {answer.prompt_id: answer.value for answer in answers}
            history.append(
                DoctorClarificationHistoryView(
                    round=record.round,
                    prompt_answers=[
                        DoctorClarificationPromptAnswerView(
                            prompt_id=prompt.id,
                            prompt_text=prompt.prompt_text,
                            answer_text=(
                                _redact_text(answer_by_id[prompt.id])
                                if prompt.id in answer_by_id
                                else None
                            ),
                        )
                        for prompt in prompts
                    ],
                )
            )
        except (TypeError, ValueError, ValidationError, json.JSONDecodeError):
            raise ProjectionError() from None
    return history


def _validate_transcript_budget(transcript: list[str]) -> None:
    if (
        len(transcript) > MAX_TRANSCRIPT_ITEMS
        or any(len(item) > MAX_TRANSCRIPT_ITEM_CHARS for item in transcript)
        or sum(len(item) for item in transcript) > MAX_TRANSCRIPT_TOTAL_CHARS
    ):
        raise ProjectionError()
    try:
        encoded = json.dumps(
            transcript,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError):
        raise ProjectionError() from None
    if len(encoded) > MAX_CONSULTATION_JSON_BYTES:
        raise ProjectionError()
