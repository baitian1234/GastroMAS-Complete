"""Strict camelCase HTTP contracts for the authenticated ``/api/v1`` API."""

from __future__ import annotations

import json
from datetime import UTC, datetime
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


class RevisionMutationRequest(ApiRequestContract):
    expected_revision: int = Field(strict=True, ge=0)


class SubmitCaseRequest(RevisionMutationRequest):
    pass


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


class DoctorCaseDetailView(ApiResponseContract):
    case: DoctorCaseView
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
