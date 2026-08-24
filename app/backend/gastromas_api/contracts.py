"""Strict Pydantic data-transfer contracts shared by API boundaries."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal, Self, TypeAlias
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


CaseStatus: TypeAlias = Literal[
    "draft",
    "submitted",
    "analyzing",
    "waiting",
    "analysis_failed",
    "needs_clinician_review",
    "in_consultation",
    "completed",
]
AnalysisStatus: TypeAlias = Literal[
    "not_started",
    "queued",
    "running",
    "succeeded",
    "failed",
    "cancelled",
]
Urgency: TypeAlias = Literal["routine", "priority", "emergency"]
QuestionType: TypeAlias = Literal["text", "integer", "single", "multi", "duration"]
AnswerValue: TypeAlias = str | int | float | list[str]
PatientAdviceText: TypeAlias = Annotated[
    str,
    Field(min_length=1, max_length=300),
]
JobStatus: TypeAlias = Literal["queued", "running", "succeeded", "failed", "cancelled"]
AnalysisStage: TypeAlias = Literal[
    "queued",
    "redacting",
    "retrieving",
    "evidence",
    "mechanism",
    "diagnosis",
    "critic",
    "finalizing",
    "succeeded",
    "failed",
    "cancelled",
]
AnalysisErrorCode: TypeAlias = Literal[
    "RAG_UNAVAILABLE",
    "MODEL_PROVIDER_UNAVAILABLE",
    "MODEL_PROVIDER_NOT_CONFIGURED",
    "MODEL_REQUEST_REJECTED",
    "MODEL_RESPONSE_INVALID",
    "ANALYSIS_FAILED",
    "ANALYSIS_CANCELLED",
]
PatientAnalysisStage: TypeAlias = Literal[
    "queued",
    "analyzing",
    "finalizing",
    "succeeded",
    "failed",
    "cancelled",
]
PatientAnalysisErrorCode: TypeAlias = Literal[
    "ANALYSIS_UNAVAILABLE",
    "ANALYSIS_FAILED",
    "ANALYSIS_CANCELLED",
]
EvidenceKind: TypeAlias = Literal["positive", "negative", "risk"]
EvidenceSource: TypeAlias = Literal[
    "patient",
    "triage",
    "doctor",
    "doctor_revision",
    "knowledge",
]


def to_camel(value: str) -> str:
    """Convert internal snake_case names to stable lower camelCase wire names."""

    first, *rest = value.split("_")
    return first + "".join(part.capitalize() for part in rest)


class StrictContract(BaseModel):
    """Reject fields that are not part of the frozen API contract."""

    model_config = ConfigDict(
        extra="forbid",
        alias_generator=to_camel,
        validate_by_alias=True,
        validate_by_name=True,
    )


class Question(StrictContract):
    """One versioned patient questionnaire item."""

    id: str
    title: str
    label: str
    type: QuestionType
    required: bool
    options: list[str] = Field(default_factory=list)
    placeholder: str | None = None


class Answer(StrictContract):
    """A patient answer submitted for one question."""

    question_id: str
    value: AnswerValue


class CitationView(StrictContract):
    """Minimal source reference; provider payloads and full text are excluded."""

    id: str
    title: str
    source: str
    snippet: str = Field(max_length=260)


class KnowledgeCitationView(StrictContract):
    """Compact verified retrieval citation exposed only to authorized doctors."""

    id: str
    title: str
    source: str
    snippet: str = Field(max_length=260)
    kind: Literal["text_unit", "entity", "mechanism_community"]
    score: float = Field(ge=-1, le=1)


class AnalysisProvenanceView(StrictContract):
    """Version-only provenance without provider payloads or hidden reasoning."""

    agent_version: str
    prompt_version: str
    provider: str
    provider_model: str
    provider_api_version: str
    kg_version: str
    index_version: str
    embedder_version: str
    retrieval_used: bool


class EvidenceView(StrictContract):
    """Doctor-visible evidence with only stable source references."""

    id: str
    label: str
    kind: EvidenceKind
    source: EvidenceSource
    citations: list[CitationView] = Field(default_factory=list)


class MechanismView(StrictContract):
    """Auditable mechanism statement linked only by public evidence ids."""

    id: str
    label: str
    explanation: str
    evidence_ids: list[str] = Field(default_factory=list)


class DecisionView(StrictContract):
    """Doctor-facing decision statement linked only by public mechanism ids."""

    id: str
    label: str
    detail: str
    mechanism_ids: list[str] = Field(default_factory=list)


class ConsultationView(StrictContract):
    """Whitelisted clinical consultation fields without agent audit internals."""

    transcript: list[str] = Field(default_factory=list)
    doctor_notes: str = ""
    assessment: str = ""
    plan: str = ""
    saved_at: datetime | None = None
    completed_at: datetime | None = None


class _JobIdentityView(StrictContract):
    """Shared opaque identity and monotonic UTC timestamps for job views."""

    model_config = ConfigDict(extra="forbid", revalidate_instances="always")

    id: str
    created_at: datetime
    updated_at: datetime

    @field_validator("id")
    @classmethod
    def require_canonical_uuid4(cls, value: str) -> str:
        try:
            parsed = UUID(value)
        except ValueError as exc:
            raise ValueError("job id must be a canonical UUIDv4") from exc
        if parsed.version != 4 or str(parsed) != value:
            raise ValueError("job id must be a canonical UUIDv4")
        return value

    @field_validator("created_at", "updated_at")
    @classmethod
    def require_aware_utc_timestamp(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("job timestamp must be timezone-aware")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def require_monotonic_timestamps(self) -> Self:
        if self.updated_at < self.created_at:
            raise ValueError("job updated_at must not precede created_at")
        return self


_RUNNING_ANALYSIS_STAGES = frozenset(
    {
        "redacting",
        "retrieving",
        "evidence",
        "mechanism",
        "diagnosis",
        "critic",
        "finalizing",
    }
)


class AnalysisJobView(_JobIdentityView):
    """Doctor/internal job view with exact worker-state invariants."""

    status: JobStatus
    stage: AnalysisStage
    progress: int = Field(ge=0, le=100)
    error: AnalysisErrorCode | None = None

    @model_validator(mode="after")
    def validate_internal_state(self) -> Self:
        if self.status == "queued":
            valid = self.stage == "queued" and self.progress == 0 and self.error is None
        elif self.status == "running":
            valid = (
                self.stage in _RUNNING_ANALYSIS_STAGES
                and 1 <= self.progress <= 99
                and self.error is None
            )
        elif self.status == "succeeded":
            valid = (
                self.stage == "succeeded"
                and self.progress == 100
                and self.error is None
            )
        elif self.status == "failed":
            valid = (
                self.stage == "failed"
                and self.error is not None
                and self.error != "ANALYSIS_CANCELLED"
            )
        else:
            valid = (
                self.stage == "cancelled"
                and self.error == "ANALYSIS_CANCELLED"
            )
        if not valid:
            raise ValueError("analysis job state is inconsistent")
        return self


class PatientAnalysisJobView(_JobIdentityView):
    """Coarse patient job view with no internal architecture vocabulary."""

    status: JobStatus
    stage: PatientAnalysisStage
    progress: int = Field(ge=0, le=100)
    error: PatientAnalysisErrorCode | None = None

    @model_validator(mode="after")
    def validate_patient_state(self) -> Self:
        if self.status == "queued":
            valid = self.stage == "queued" and self.progress == 0 and self.error is None
        elif self.status == "running":
            valid = (
                self.stage in {"analyzing", "finalizing"}
                and 1 <= self.progress <= 99
                and self.error is None
            )
        elif self.status == "succeeded":
            valid = (
                self.stage == "succeeded"
                and self.progress == 100
                and self.error is None
            )
        elif self.status == "failed":
            valid = (
                self.stage == "failed"
                and self.error in {"ANALYSIS_UNAVAILABLE", "ANALYSIS_FAILED"}
            )
        else:
            valid = (
                self.stage == "cancelled"
                and self.error == "ANALYSIS_CANCELLED"
            )
        if not valid:
            raise ValueError("patient analysis job state is inconsistent")
        return self


class PatientCaseView(StrictContract):
    """Patient-safe projection with bounded advice and no clinical reasoning."""

    id: str
    status: CaseStatus
    analysis_status: AnalysisStatus
    urgency: Urgency
    department: str | None
    department_code: str | None
    action: str | None
    possible_directions: list[PatientAdviceText] = Field(max_length=10)
    recommended_exams: list[PatientAdviceText] = Field(max_length=10)
    management: list[PatientAdviceText] = Field(max_length=10)
    preparation: list[str]
    safety_notice: str
    job: PatientAnalysisJobView | None
    updated_at: datetime
    revision: int = Field(ge=0)


class DoctorQueueItem(StrictContract):
    """Minimal doctor-facing projection used by the waiting queue."""

    id: str
    status: CaseStatus
    analysis_status: AnalysisStatus
    urgency: Urgency
    display_name: str
    age: int | None = Field(default=None, ge=0, le=150)
    sex: Literal["男", "女", "未知"]
    chief_complaint: str
    updated_at: datetime
    revision: int = Field(ge=0)


class DoctorCaseView(DoctorQueueItem):
    """Full doctor projection, including auditable analysis and consultation data."""

    department: str | None
    action: str | None
    preparation: list[str]
    safety_notice: str
    answers: list[Answer] = Field(default_factory=list)
    patient_story: list[str] = Field(default_factory=list)
    evidence: list[EvidenceView] = Field(default_factory=list)
    mechanisms: list[MechanismView] = Field(default_factory=list)
    decisions: list[DecisionView] = Field(default_factory=list)
    candidate_directions: list[str] = Field(default_factory=list)
    critic_gaps: list[str] = Field(default_factory=list)
    priority_questions: list[str] = Field(default_factory=list)
    review_recommendations: list[str] = Field(default_factory=list)
    provenance: AnalysisProvenanceView | None = None
    knowledge_citations: list[KnowledgeCitationView] = Field(default_factory=list)
    generated_at: datetime | None = None
    consultation: ConsultationView = Field(default_factory=ConsultationView)
    job: AnalysisJobView | None = None

    @field_validator("generated_at")
    @classmethod
    def require_aware_generated_at(
        cls,
        value: datetime | None,
    ) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("generated_at must be timezone-aware")
        return value.astimezone(UTC)
