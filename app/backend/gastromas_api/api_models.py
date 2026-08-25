"""Strict camelCase HTTP contracts for the authenticated ``/api/v1`` API."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from .contracts import (
    Answer,
    AnswerValue,
    DoctorCaseView,
    DoctorQueueItem,
    PatientAnalysisJobView,
    PatientCaseView,
    to_camel,
)
from .agent.critical_contract import MAX_FOLLOW_UP_PROMPTS
from .questionnaire import (
    ANSWER_SCHEMA_VERSION,
    QUESTIONNAIRE,
    QuestionKind,
)
from .repository import FeedbackCategory, FeedbackTarget
from .repository import (
    MAX_CONSULTATION_FIELD_CHARS,
    MAX_CONSULTATION_JSON_BYTES,
    MAX_TRANSCRIPT_ITEMS,
    MAX_TRANSCRIPT_ITEM_CHARS,
    MAX_TRANSCRIPT_TOTAL_CHARS,
)


StrictText = Annotated[str, StringConstraints(strip_whitespace=True)]
OpaqueAccessToken = Annotated[str, StringConstraints(min_length=32, max_length=512)]
Username = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=64)]
Password = Annotated[str, StringConstraints(min_length=10, max_length=128)]


class ApiResponseContract(BaseModel):
    """Strict response model built internally and serialized as camelCase."""

    model_config = ConfigDict(
        extra="forbid",
        alias_generator=to_camel,
        validate_by_alias=True,
        validate_by_name=True,
    )


class ApiRequestContract(BaseModel):
    """Strict request model accepting only camelCase JSON field names."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        alias_generator=to_camel,
        validate_by_alias=True,
        validate_by_name=False,
    )


class QuestionnaireOptionView(ApiResponseContract):
    code: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    label: str = Field(min_length=1, max_length=80)
    exclusive: bool
    emergency: bool


class QuestionnaireQuestionView(ApiResponseContract):
    id: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    title: str = Field(min_length=1, max_length=120)
    label: str = Field(min_length=1, max_length=80)
    type: QuestionKind
    required: bool
    options: list[QuestionnaireOptionView] = Field(default_factory=list, max_length=32)
    placeholder: str | None = Field(default=None, max_length=160)


class QuestionnaireView(ApiResponseContract):
    schema_version: str = Field(min_length=1, max_length=80)
    questions: list[QuestionnaireQuestionView] = Field(min_length=1, max_length=32)

    @classmethod
    def from_authority(cls) -> Self:
        """Build public metadata without exposing aliases or clinical render labels."""

        return cls(
            schema_version=ANSWER_SCHEMA_VERSION,
            questions=[
                QuestionnaireQuestionView(
                    id=item.id,
                    title=item.title,
                    label=item.label,
                    type=item.type,
                    required=item.required,
                    options=[
                        QuestionnaireOptionView(
                            code=option.code,
                            label=option.label,
                            exclusive=option.exclusive,
                            emergency=option.emergency,
                        )
                        for option in item.options
                    ],
                    placeholder=item.placeholder,
                )
                for item in QUESTIONNAIRE
            ],
        )


class RuntimeVersionView(ApiResponseContract):
    agent_version: str = Field(min_length=1, max_length=160)
    kg_version: str = Field(min_length=1, max_length=160)
    index_version: str = Field(min_length=1, max_length=160)
    embedder_version: str = Field(min_length=1, max_length=160)


class MetaView(ApiResponseContract):
    api_version: Literal["v1"] = "v1"
    agent_mode: Literal["agents", "kg_only"]
    questionnaire: QuestionnaireView
    runtime: RuntimeVersionView | None = None


class LiveHealthView(ApiResponseContract):
    status: Literal["alive"] = "alive"


class KgHealthView(ApiResponseContract):
    version: str = Field(min_length=1, max_length=160)
    nodes: int = Field(strict=True, ge=1)
    edges: int = Field(strict=True, ge=1)
    documents: int = Field(strict=True, ge=1)


class IndexHealthView(ApiResponseContract):
    version: str = Field(min_length=1, max_length=160)
    embedder: str = Field(min_length=1, max_length=160)
    text_units: int = Field(strict=True, ge=1)
    entities: int = Field(strict=True, ge=1)
    communities: int = Field(strict=True, ge=1)


class WorkerHealthView(ApiResponseContract):
    status: Literal["healthy"] = "healthy"
    workers: int = Field(strict=True, ge=1, le=8)


class ReadyHealthView(ApiResponseContract):
    status: Literal["ready"] = "ready"
    mode: Literal["agents", "kg_only"]
    kg: KgHealthView
    index: IndexHealthView
    worker: WorkerHealthView


class CreatePatientCaseRequest(ApiRequestContract):
    """Empty body; Web versus Mini is derived from trusted transport context."""

    pass


class PatientCaseBootstrapView(ApiResponseContract):
    case: PatientCaseView
    expires_at: datetime
    questionnaire: QuestionnaireView

    @field_validator("expires_at")
    @classmethod
    def normalize_expiry(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("expires_at must be timezone-aware")
        return value.astimezone(UTC)


class WebPatientCaseCreatedView(PatientCaseBootstrapView):
    """Cookie-authenticated Web bootstrap; never contains a bearer token."""


class MiniPatientCaseCreatedView(PatientCaseBootstrapView):
    """Mini Program bootstrap with the required one-time bearer delivery."""

    access_token: OpaqueAccessToken


class AnswerRequest(ApiRequestContract):
    question_id: str = Field(min_length=1, max_length=64)
    value: AnswerValue


class SaveAnswersRequest(ApiRequestContract):
    answers: list[AnswerRequest] = Field(max_length=100)
    expected_revision: int = Field(strict=True, ge=0)


class AnswersView(ApiResponseContract):
    answers: list[Answer] = Field(default_factory=list, max_length=100)
    revision: int = Field(strict=True, ge=0)
    updated_at: datetime


class PatientIntakeRequest(ApiRequestContract):
    chief_complaint: StrictText = Field(min_length=1, max_length=500)
    expected_revision: int = Field(strict=True, ge=0)
    source: Literal["voice", "text"]
    transcription_id: str | None = Field(
        default=None,
        pattern=(
            r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-"
            r"[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
        ),
    )


class PatientMedicalRecordView(ApiResponseContract):
    case_id: str
    patient_name: str = Field(min_length=1, max_length=120)
    age: int = Field(strict=True, ge=0, le=150)
    sex: Literal["男", "女"]
    chief_complaint: str = Field(min_length=1, max_length=500)
    present_illness: str = Field(default="", max_length=8_000)
    revision: int = Field(strict=True, ge=0)
    updated_at: datetime


class MissingDimensionView(ApiResponseContract):
    dimension: str = Field(min_length=1, max_length=64)
    reason: str = Field(min_length=1, max_length=300)


class FollowUpPromptView(ApiResponseContract):
    id: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    dimension: str = Field(min_length=1, max_length=64)
    prompt_text: str = Field(min_length=1, max_length=500)
    expects: Literal["free_text", "single", "multi"] = "free_text"
    options: list[str] = Field(default_factory=list, max_length=12)


class CriticalAssessmentView(ApiResponseContract):
    case_id: str
    mode: Literal["stub", "rules", "llm", "disabled"]
    sufficient: bool
    missing_dimensions: list[MissingDimensionView] = Field(
        default_factory=list, max_length=MAX_FOLLOW_UP_PROMPTS
    )
    follow_up_prompts: list[FollowUpPromptView] = Field(
        default_factory=list, max_length=MAX_FOLLOW_UP_PROMPTS
    )
    confidence: float = Field(ge=0, le=1)
    agent_version: str = Field(min_length=1, max_length=100)
    assessed_at: datetime
    round: int = Field(strict=True, ge=0)
    max_rounds: int = Field(strict=True, ge=0)
    notice: str | None = Field(default=None, max_length=500)


class ClarificationAnswerView(ApiResponseContract):
    prompt_id: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    value: str = Field(min_length=1, max_length=2_000)


class ClarificationExchangeView(ApiResponseContract):
    id: str
    case_id: str
    round: int = Field(strict=True, ge=1)
    prompts: list[FollowUpPromptView] = Field(max_length=MAX_FOLLOW_UP_PROMPTS)
    answers: list[ClarificationAnswerView] = Field(max_length=MAX_FOLLOW_UP_PROMPTS)
    appended_present_illness: str = Field(default="", max_length=8_000)
    created_at: datetime


class ClarificationAnswerRequest(ApiRequestContract):
    prompt_id: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    value: StrictText = Field(min_length=1, max_length=2_000)


class SpeechTranscriptionView(ApiResponseContract):
    transcription_id: str = Field(
        pattern=(
            r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-"
            r"[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
        )
    )
    text: str = Field(min_length=1, max_length=2_000)
    language: str = Field(min_length=2, max_length=16)
    duration_ms: int = Field(strict=True, ge=0, le=300_000)
    status: Literal["completed"] = "completed"


class RevisionMutationRequest(ApiRequestContract):
    expected_revision: int = Field(strict=True, ge=0)


class SubmitCaseRequest(RevisionMutationRequest):
    pass


class SaveClarificationRequest(RevisionMutationRequest):
    answers: list[ClarificationAnswerRequest] = Field(
        min_length=1,
        max_length=MAX_FOLLOW_UP_PROMPTS,
    )


class RetryAnalysisRequest(RevisionMutationRequest):
    pass


class AnalysisAcceptedView(ApiResponseContract):
    case: PatientCaseView
    job: PatientAnalysisJobView


class DoctorLoginRequest(ApiRequestContract):
    access_code: str = Field(min_length=1, max_length=256)


class AccountLoginRequest(ApiRequestContract):
    username: Username
    password: Password


class PatientRegisterRequest(AccountLoginRequest):
    display_name: StrictText = Field(min_length=1, max_length=120)
    phone: StrictText = Field(min_length=6, max_length=32)
    birth_date: str | None = Field(default=None, max_length=10)
    sex: Literal["男", "女", "未知"] = "未知"
    emergency_contact_name: StrictText | None = Field(default=None, max_length=120)
    emergency_contact_phone: StrictText | None = Field(default=None, max_length=32)


class DoctorRegisterRequest(AccountLoginRequest):
    display_name: StrictText = Field(min_length=1, max_length=120)
    phone: StrictText = Field(min_length=6, max_length=32)
    license_number: StrictText = Field(min_length=2, max_length=80)
    department_code: Literal[
        "gastroenterology", "general_surgery", "pediatric_surgery",
        "emergency", "general_medicine",
    ]
    title: StrictText = Field(min_length=1, max_length=80)
    specialties: list[StrictText] = Field(default_factory=list, max_length=20)
    bio: str = Field(default="", max_length=2_000)
    registration_code: str = Field(min_length=8, max_length=512)


class AccountIdentityView(ApiResponseContract):
    account_id: str
    role: Literal["patient", "doctor"]
    display_name: str = Field(min_length=1, max_length=120)
    expires_at: datetime
    access_token: OpaqueAccessToken | None = None


class PatientProfileView(ApiResponseContract):
    account_id: str
    username: str
    display_name: str
    phone: str
    birth_date: str | None
    sex: Literal["男", "女", "未知"]
    emergency_contact_name: str | None
    emergency_contact_phone: str | None


class PatientProfileUpdateRequest(ApiRequestContract):
    display_name: StrictText = Field(min_length=1, max_length=120)
    phone: StrictText = Field(min_length=6, max_length=32)
    birth_date: str | None = Field(default=None, max_length=10)
    sex: Literal["男", "女", "未知"]
    emergency_contact_name: StrictText | None = Field(default=None, max_length=120)
    emergency_contact_phone: StrictText | None = Field(default=None, max_length=32)


class DoctorProfileView(ApiResponseContract):
    account_id: str
    username: str
    display_name: str
    phone: str
    license_number: str
    department_code: str
    title: str
    specialties: list[str]
    bio: str
    verification_status: Literal["pending", "approved", "rejected"]
    accepting_cases: bool
    max_active_cases: int


class DoctorProfileUpdateRequest(ApiRequestContract):
    display_name: StrictText = Field(min_length=1, max_length=120)
    phone: StrictText = Field(min_length=6, max_length=32)
    title: StrictText = Field(min_length=1, max_length=80)
    specialties: list[StrictText] = Field(default_factory=list, max_length=20)
    bio: str = Field(default="", max_length=2_000)
    accepting_cases: bool
    max_active_cases: int = Field(strict=True, ge=1, le=100)


class PasswordChangeRequest(ApiRequestContract):
    current_password: Password
    new_password: Password


class PatientCaseListView(ApiResponseContract):
    items: list[PatientCaseView] = Field(default_factory=list, max_length=500)


class CreateAppointmentRequest(ApiRequestContract):
    doctor_code: str = Field(
        min_length=1,
        max_length=200,
        pattern=r"^[a-z0-9][a-z0-9-]{0,199}$",
    )
    starts_at: datetime

    @field_validator("starts_at", mode="before")
    @classmethod
    def parse_iso_starts_at(cls, value: object) -> object:
        if isinstance(value, datetime):
            return value
        if type(value) is not str:
            raise ValueError("startsAt must be an ISO 8601 string")
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            raise ValueError("startsAt must be an ISO 8601 string") from None

    @field_validator("starts_at")
    @classmethod
    def normalize_starts_at(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("startsAt must be timezone-aware")
        return value.astimezone(UTC)


class AppointmentDepartmentView(ApiResponseContract):
    code: str = Field(min_length=1, max_length=120)
    name: str = Field(min_length=1, max_length=120)


class AppointmentSlotView(ApiResponseContract):
    starts_at: datetime
    ends_at: datetime
    display_time: str = Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")

    @field_validator("starts_at", "ends_at")
    @classmethod
    def normalize_slot_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("appointment slot timestamp must be timezone-aware")
        return value.astimezone(UTC)


class AppointmentDoctorView(ApiResponseContract):
    doctor_code: str = Field(min_length=1, max_length=200)
    display_name: str = Field(min_length=1, max_length=120)
    title: str = Field(min_length=1, max_length=120)
    department_name: str = Field(min_length=1, max_length=120)
    bio: str = Field(min_length=1, max_length=2_000)
    specialty_tags: list[str] = Field(default_factory=list, max_length=3)
    match_reason: str = Field(min_length=1, max_length=500)
    source_url: str = Field(min_length=1, max_length=2_000)
    slots: list[AppointmentSlotView] = Field(min_length=1, max_length=64)


class AppointmentView(ApiResponseContract):
    id: str
    case_id: str
    doctor_code: str = Field(min_length=1, max_length=200)
    doctor_name: str = Field(min_length=1, max_length=120)
    department_code: str = Field(min_length=1, max_length=120)
    department_name: str = Field(min_length=1, max_length=120)
    starts_at: datetime
    ends_at: datetime
    created_at: datetime
    timezone: Literal["Asia/Shanghai"] = "Asia/Shanghai"

    @field_validator("starts_at", "ends_at", "created_at")
    @classmethod
    def normalize_appointment_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("appointment timestamp must be timezone-aware")
        return value.astimezone(UTC)


class AppointmentOptionsView(ApiResponseContract):
    case_id: str
    date: date
    timezone: Literal["Asia/Shanghai"] = "Asia/Shanghai"
    department: AppointmentDepartmentView
    visit_direction: str | None = Field(default=None, max_length=300)
    doctors: list[AppointmentDoctorView] = Field(default_factory=list, max_length=128)
    appointment: AppointmentView | None = None


class CaseAssignmentView(ApiResponseContract):
    case_id: str
    status: Literal["waiting", "assigned", "accepted", "completed"]
    doctor_id: str | None = None
    doctor_name: str | None = None
    department_code: str | None = None
    assigned_at: datetime | None = None


class DeclineAssignmentRequest(ApiRequestContract):
    reason: StrictText = Field(min_length=1, max_length=500)


class DoctorIdentityBaseView(ApiResponseContract):
    doctor_id: str = Field(min_length=1, max_length=200)
    display_name: str = Field(min_length=1, max_length=120)
    expires_at: datetime

    @field_validator("expires_at")
    @classmethod
    def normalize_expiry(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("expires_at must be timezone-aware")
        return value.astimezone(UTC)


class WebDoctorIdentityView(DoctorIdentityBaseView):
    """Cookie-authenticated Web doctor identity without a bearer token."""


class MiniDoctorIdentityView(DoctorIdentityBaseView):
    """Mini Program doctor identity with a required bearer token."""

    access_token: OpaqueAccessToken


class DoctorQueueView(ApiResponseContract):
    items: list[DoctorQueueItem] = Field(default_factory=list, max_length=500)


class StartConsultationRequest(RevisionMutationRequest):
    pass


class ConsultationDraftRequest(ApiRequestContract):
    transcript: list[str] = Field(default_factory=list, max_length=MAX_TRANSCRIPT_ITEMS)
    doctor_notes: str = Field(default="", max_length=MAX_CONSULTATION_FIELD_CHARS)
    assessment: str = Field(default="", max_length=MAX_CONSULTATION_FIELD_CHARS)
    plan: str = Field(default="", max_length=MAX_CONSULTATION_FIELD_CHARS)

    @field_validator("transcript")
    @classmethod
    def validate_transcript(cls, value: list[str]) -> list[str]:
        if any(len(item) > MAX_TRANSCRIPT_ITEM_CHARS for item in value):
            raise ValueError("transcript item exceeds limit")
        if sum(len(item) for item in value) > MAX_TRANSCRIPT_TOTAL_CHARS:
            raise ValueError("transcript exceeds total limit")
        if len(
            json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ) > MAX_CONSULTATION_JSON_BYTES:
            raise ValueError("transcript JSON exceeds limit")
        return value


class SaveConsultationRequest(RevisionMutationRequest):
    draft: ConsultationDraftRequest


class CompleteConsultationRequest(RevisionMutationRequest):
    final_draft: ConsultationDraftRequest


class CreateRevisionRequest(RevisionMutationRequest):
    field: Literal["doctor_notes", "assessment", "plan"]
    next_value: str = Field(max_length=8_000)
    reason: StrictText = Field(min_length=1, max_length=1_000)


class RevisionView(ApiResponseContract):
    id: str
    field: Literal["doctor_notes", "assessment", "plan"]
    previous_value: str = Field(max_length=10_000)
    next_value: str = Field(max_length=10_000)
    reason: str = Field(min_length=1, max_length=2_000)
    created_at: datetime


class DoctorClarificationPromptAnswerView(ApiResponseContract):
    prompt_id: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    prompt_text: str = Field(min_length=1, max_length=500)
    answer_text: str | None = Field(default=None, max_length=2_000)


class DoctorClarificationHistoryView(ApiResponseContract):
    round: int = Field(strict=True, ge=1)
    prompt_answers: list[DoctorClarificationPromptAnswerView] = Field(
        max_length=MAX_FOLLOW_UP_PROMPTS
    )


class DoctorCaseDetailView(ApiResponseContract):
    case: DoctorCaseView
    patient_name: str | None = Field(default=None, max_length=120)
    present_illness: str = Field(default="", max_length=8_000)
    clarification_history: list[DoctorClarificationHistoryView] = Field(
        default_factory=list,
        max_length=100,
    )
    revisions: list[RevisionView] = Field(default_factory=list, max_length=500)


class CreateFeedbackRequest(RevisionMutationRequest):
    category: FeedbackCategory
    target: FeedbackTarget
    comment: StrictText = Field(min_length=1, max_length=1_000)


class FeedbackView(ApiResponseContract):
    id: str
    category: FeedbackCategory
    target: FeedbackTarget
    comment: str = Field(min_length=1, max_length=2_000)
    created_at: datetime
    revision: int = Field(strict=True, ge=0)
