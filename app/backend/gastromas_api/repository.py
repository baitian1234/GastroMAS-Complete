"""SQLite persistence with strict records and fail-closed worker transitions."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sqlite3
import stat
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal, Self, TypeAlias
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from .agent.runtime import AnalysisResult
from .contracts import AnalysisErrorCode, AnalysisStage, AnalysisStatus, AnswerValue, CaseStatus, JobStatus, Urgency
from .departments import resolve_department
from .security import SafetyResult, safe_queue_complaint


SCHEMA_VERSION = 6
BUSY_TIMEOUT_MS = 5_000
Sex: TypeAlias = Literal["男", "女", "未知"]
SessionChannel: TypeAlias = Literal["web", "mini"]
AccountRole: TypeAlias = Literal["patient", "doctor"]
AccountStatus: TypeAlias = Literal["active", "disabled", "locked"]
DoctorVerificationStatus: TypeAlias = Literal["pending", "approved", "rejected"]
AssignmentStatus: TypeAlias = Literal[
    "assigned", "accepted", "declined", "completed", "superseded"
]
PatientAppointmentInsertOutcome: TypeAlias = Literal[
    "created", "same_intent", "case_conflict", "slot_conflict"
]
FeedbackCategory: TypeAlias = Literal[
    "helpful", "incorrect", "unsafe", "missing_information", "other"
]
FeedbackTarget: TypeAlias = Literal["analysis", "triage", "consultation"]
DoctorQueueStatus: TypeAlias = Literal[
    "analyzing",
    "waiting",
    "needs_clinician_review",
    "in_consultation",
    "completed",
]
DOCTOR_QUEUE_STATUSES = frozenset(
    {
        "analyzing",
        "waiting",
        "needs_clinician_review",
        "in_consultation",
        "completed",
    }
)
DOCTOR_QUEUE_URGENCIES = frozenset({"routine", "priority", "emergency"})
DOCTOR_QUEUE_MAX_LIMIT = 500
DOCTOR_QUEUE_DEFAULT_LIMIT = 200
REVISION_HISTORY_MAX_LIMIT = 500
MAX_TRANSCRIPT_ITEMS = 200
MAX_TRANSCRIPT_ITEM_CHARS = 2_000
MAX_TRANSCRIPT_TOTAL_CHARS = 20_000
MAX_CONSULTATION_JSON_BYTES = 40_000
MAX_CONSULTATION_FIELD_CHARS = 8_000


class RepositoryDataError(RuntimeError):
    """Stable storage error which never embeds persisted values."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class RepositoryStateError(RuntimeError):
    """Stable invalid-transition error for worker-side operations."""

    def __init__(self, code: str = "INVALID_STATE_TRANSITION") -> None:
        self.code = code
        super().__init__(code)


def _assignment_department_code(
    analysis: AnalysisResult,
    *,
    emergency: bool,
) -> str:
    """Resolve internal assignment without leaking its fallback to patients."""

    resolved = resolve_department(
        analysis.decisions.triage_departments,
        urgency="emergency" if emergency else "routine",
    )
    return resolved.code or "general_medicine"


class StrictRecord(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        str_strip_whitespace=True,
        revalidate_instances="always",
    )


class PersistedTextRecord(StrictRecord):
    """Strict persisted data without destructive whitespace normalization."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        str_strip_whitespace=False,
        revalidate_instances="always",
    )


def _canonical_uuid4(value: str) -> str:
    invalid = False
    try:
        parsed = UUID(value)
    except (ValueError, AttributeError):
        parsed = None
        invalid = True
    if invalid or parsed is None or parsed.version != 4 or str(parsed) != value:
        raise ValueError("identifier must be a canonical UUIDv4")
    return value


def _aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    return value.astimezone(UTC)


class PatientSessionRecord(StrictRecord):
    """Persisted patient session metadata; raw credentials are never stored."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        str_strip_whitespace=False,
        revalidate_instances="always",
    )

    id: str
    case_id: str
    token_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    csrf_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    channel: SessionChannel
    expires_at: datetime
    revoked_at: datetime | None = None
    created_at: datetime
    last_seen_at: datetime

    _validate_id = field_validator("id", "case_id")(_canonical_uuid4)
    _validate_expires = field_validator("expires_at")(_aware_utc)
    _validate_revoked = field_validator("revoked_at")(
        lambda value: None if value is None else _aware_utc(value)
    )
    _validate_created = field_validator("created_at")(_aware_utc)
    _validate_last_seen = field_validator("last_seen_at")(_aware_utc)

    @model_validator(mode="after")
    def validate_session_state(self) -> Self:
        if self.expires_at <= self.created_at:
            raise ValueError("session expiry must follow creation")
        if not self.created_at <= self.last_seen_at < self.expires_at:
            raise ValueError("session last_seen_at is outside its lifetime")
        if self.revoked_at is not None and self.revoked_at < self.last_seen_at:
            raise ValueError("session revocation precedes last use")
        if (self.channel == "web") != (self.csrf_hash is not None):
            raise ValueError("session CSRF metadata does not match channel")
        return self


class DoctorSessionRecord(StrictRecord):
    """Persisted doctor identity and session metadata without raw credentials."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        str_strip_whitespace=False,
        revalidate_instances="always",
    )

    id: str
    doctor_id: str = Field(min_length=1, max_length=200)
    display_name: str = Field(min_length=1, max_length=120)
    token_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    csrf_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    channel: SessionChannel
    expires_at: datetime
    revoked_at: datetime | None = None
    created_at: datetime
    last_seen_at: datetime

    _validate_id = field_validator("id")(_canonical_uuid4)
    _validate_expires = field_validator("expires_at")(_aware_utc)
    _validate_revoked = field_validator("revoked_at")(
        lambda value: None if value is None else _aware_utc(value)
    )
    _validate_created = field_validator("created_at")(_aware_utc)
    _validate_last_seen = field_validator("last_seen_at")(_aware_utc)

    @model_validator(mode="after")
    def validate_session_state(self) -> Self:
        if self.expires_at <= self.created_at:
            raise ValueError("session expiry must follow creation")
        if not self.created_at <= self.last_seen_at < self.expires_at:
            raise ValueError("session last_seen_at is outside its lifetime")
        if self.revoked_at is not None and self.revoked_at < self.last_seen_at:
            raise ValueError("session revocation precedes last use")
        if (self.channel == "web") != (self.csrf_hash is not None):
            raise ValueError("session CSRF metadata does not match channel")
        return self


class AccountRecord(PersistedTextRecord):
    id: str
    role: AccountRole
    username: str = Field(min_length=3, max_length=64)
    username_normalized: str = Field(min_length=3, max_length=64)
    password_hash: str = Field(min_length=8, max_length=512)
    status: AccountStatus
    failed_login_count: int = Field(ge=0)
    locked_until: datetime | None = None
    created_at: datetime
    updated_at: datetime
    password_changed_at: datetime

    _validate_id = field_validator("id")(_canonical_uuid4)
    _validate_locked = field_validator("locked_until")(
        lambda value: None if value is None else _aware_utc(value)
    )
    _validate_created = field_validator("created_at")(_aware_utc)
    _validate_updated = field_validator("updated_at")(_aware_utc)
    _validate_password_changed = field_validator("password_changed_at")(_aware_utc)


class PatientProfileRecord(PersistedTextRecord):
    account_id: str
    display_name: str = Field(min_length=1, max_length=120)
    phone: str = Field(min_length=6, max_length=32)
    birth_date: str | None = Field(default=None, max_length=10)
    sex: Sex
    emergency_contact_name: str | None = Field(default=None, max_length=120)
    emergency_contact_phone: str | None = Field(default=None, max_length=32)
    created_at: datetime
    updated_at: datetime

    _validate_id = field_validator("account_id")(_canonical_uuid4)
    _validate_created = field_validator("created_at")(_aware_utc)
    _validate_updated = field_validator("updated_at")(_aware_utc)


class DoctorProfileRecord(PersistedTextRecord):
    account_id: str
    display_name: str = Field(min_length=1, max_length=120)
    phone: str = Field(min_length=6, max_length=32)
    license_number: str = Field(min_length=2, max_length=80)
    department_code: str = Field(min_length=2, max_length=80)
    title: str = Field(min_length=1, max_length=80)
    specialties: tuple[str, ...]
    bio: str = Field(default="", max_length=2_000)
    verification_status: DoctorVerificationStatus
    accepting_cases: bool
    max_active_cases: int = Field(ge=1, le=100)
    last_assigned_at: datetime | None = None
    created_at: datetime
    updated_at: datetime

    _validate_id = field_validator("account_id")(_canonical_uuid4)
    _validate_last_assigned = field_validator("last_assigned_at")(
        lambda value: None if value is None else _aware_utc(value)
    )
    _validate_created = field_validator("created_at")(_aware_utc)
    _validate_updated = field_validator("updated_at")(_aware_utc)

    @field_validator("specialties")
    @classmethod
    def validate_specialties(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(value) > 20 or any(not item or len(item) > 80 for item in value):
            raise ValueError("invalid specialties")
        return value


class PatientAppointmentRecord(PersistedTextRecord):
    """Immutable public-doctor booking snapshot stored independently of assignment."""

    id: str
    case_id: str
    patient_account_id: str
    doctor_code: str = Field(min_length=1, max_length=200)
    doctor_name_snapshot: str = Field(min_length=1, max_length=120)
    department_code: str = Field(min_length=1, max_length=120)
    department_name_snapshot: str = Field(min_length=1, max_length=120)
    starts_at: datetime
    ends_at: datetime
    created_at: datetime

    _validate_ids = field_validator("id", "case_id", "patient_account_id")(
        _canonical_uuid4
    )
    _validate_starts = field_validator("starts_at")(_aware_utc)
    _validate_ends = field_validator("ends_at")(_aware_utc)
    _validate_created = field_validator("created_at")(_aware_utc)

    @model_validator(mode="after")
    def validate_interval(self) -> Self:
        if self.ends_at <= self.starts_at:
            raise ValueError("appointment end must follow start")
        return self


class PatientAppointmentInsertResult(StrictRecord):
    outcome: PatientAppointmentInsertOutcome
    appointment: PatientAppointmentRecord


class PatientAppointmentIdempotencyRecord(PersistedTextRecord):
    patient_account_id: str
    case_id: str
    idempotency_key: str = Field(
        min_length=8,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$",
    )
    payload_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    response_type: Literal[
        "patient_appointment_created",
        "patient_appointment_existing",
    ]
    appointment_id: str
    response_revision: Literal[0]
    created_at: datetime
    expires_at: datetime

    _validate_ids = field_validator(
        "patient_account_id", "case_id", "appointment_id"
    )(_canonical_uuid4)
    _validate_created = field_validator("created_at")(_aware_utc)
    _validate_expires = field_validator("expires_at")(_aware_utc)

    @model_validator(mode="after")
    def validate_lifetime(self) -> Self:
        if self.expires_at <= self.created_at:
            raise ValueError("idempotency expiry must follow creation")
        return self


class AccountSessionRecord(PersistedTextRecord):
    id: str
    account_id: str
    role: AccountRole
    token_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    csrf_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    channel: SessionChannel
    expires_at: datetime
    revoked_at: datetime | None = None
    created_at: datetime
    last_seen_at: datetime

    _validate_id = field_validator("id", "account_id")(_canonical_uuid4)
    _validate_expires = field_validator("expires_at")(_aware_utc)
    _validate_revoked = field_validator("revoked_at")(
        lambda value: None if value is None else _aware_utc(value)
    )
    _validate_created = field_validator("created_at")(_aware_utc)
    _validate_last_seen = field_validator("last_seen_at")(_aware_utc)

    @model_validator(mode="after")
    def validate_session_state(self) -> Self:
        if self.expires_at <= self.created_at:
            raise ValueError("session expiry must follow creation")
        if not self.created_at <= self.last_seen_at < self.expires_at:
            raise ValueError("session last_seen_at is outside its lifetime")
        if self.revoked_at is not None and self.revoked_at < self.last_seen_at:
            raise ValueError("session revocation precedes last use")
        if (self.channel == "web") != (self.csrf_hash is not None):
            raise ValueError("session CSRF metadata does not match channel")
        return self


class CaseAssignmentRecord(PersistedTextRecord):
    id: str
    case_id: str
    doctor_id: str
    status: AssignmentStatus
    department_code: str = Field(min_length=2, max_length=80)
    reason: str = Field(min_length=1, max_length=1_000)
    assigned_at: datetime
    responded_at: datetime | None = None

    _validate_ids = field_validator("id", "case_id", "doctor_id")(_canonical_uuid4)
    _validate_assigned = field_validator("assigned_at")(_aware_utc)
    _validate_responded = field_validator("responded_at")(
        lambda value: None if value is None else _aware_utc(value)
    )


class CaseRecord(StrictRecord):
    id: str
    source: Literal["web", "mini"]
    status: CaseStatus
    analysis_status: AnalysisStatus
    base_urgency: Urgency
    age: int | None = Field(default=None, ge=0, le=150)
    sex: Sex = "未知"
    chief_complaint: str = Field(default="", max_length=2_000)
    raw_case_text: str = Field(default="", max_length=8_000)
    redacted_case_text: str = Field(default="", max_length=8_000)
    redaction_count: int = Field(default=0, ge=0)
    claimed_by: str | None = Field(default=None, max_length=200)
    current_job_id: str | None = None
    revision: int = Field(ge=0)
    created_at: datetime
    updated_at: datetime

    _validate_id = field_validator("id")(_canonical_uuid4)
    _validate_current_job = field_validator("current_job_id")(
        lambda value: None if value is None else _canonical_uuid4(value)
    )
    _validate_created = field_validator("created_at")(_aware_utc)
    _validate_updated = field_validator("updated_at")(_aware_utc)

    @model_validator(mode="after")
    def timestamps_are_monotonic(self) -> Self:
        if self.updated_at < self.created_at:
            raise ValueError("updated_at precedes created_at")
        return self


class JobRecord(StrictRecord):
    id: str
    case_id: str
    status: JobStatus
    stage: AnalysisStage
    progress: int = Field(ge=0, le=100)
    attempt_count: int = Field(ge=0)
    max_attempts: int = Field(ge=1, le=20)
    claimed_by: str | None = Field(default=None, max_length=200)
    claim_token: str | None = None
    lease_expires_at: datetime | None = None
    error: AnalysisErrorCode | None = None
    created_at: datetime
    updated_at: datetime

    _validate_id = field_validator("id", "case_id")(_canonical_uuid4)
    _validate_created = field_validator("created_at")(_aware_utc)
    _validate_updated = field_validator("updated_at")(_aware_utc)
    _validate_token = field_validator("claim_token")(
        lambda value: None if value is None else _canonical_uuid4(value)
    )
    _validate_lease = field_validator("lease_expires_at")(
        lambda value: None if value is None else _aware_utc(value)
    )

    @model_validator(mode="after")
    def validate_state(self) -> Self:
        if self.updated_at < self.created_at:
            raise ValueError("updated_at precedes created_at")
        if self.attempt_count > self.max_attempts:
            raise ValueError("attempt_count exceeds max_attempts")
        if self.status == "queued":
            valid = (
                self.stage == "queued" and self.progress == 0
                and self.error is None and self.claimed_by is None
                and self.claim_token is None and self.lease_expires_at is None
            )
        elif self.status == "running":
            valid = (
                self.stage in {
                    "redacting", "retrieving", "evidence", "mechanism",
                    "diagnosis", "critic", "finalizing",
                }
                and 1 <= self.progress <= 99
                and self.error is None
                and self.claimed_by is not None
                and self.claim_token is not None
                and self.lease_expires_at is not None
                and self.attempt_count >= 1
            )
        elif self.status == "succeeded":
            valid = (
                self.stage == "succeeded" and self.progress == 100
                and self.error is None and self.claim_token is None
                and self.lease_expires_at is None
            )
        elif self.status == "failed":
            valid = (
                self.stage == "failed" and self.error not in {None, "ANALYSIS_CANCELLED"}
                and self.claim_token is None and self.lease_expires_at is None
            )
        else:
            valid = (
                self.stage == "cancelled" and self.error == "ANALYSIS_CANCELLED"
                and self.claim_token is None and self.lease_expires_at is None
            )
        if not valid:
            raise ValueError("job state is inconsistent")
        return self


class _LegacyJobRecord(StrictRecord):
    """Exact v1 job shape, plus the retry bound required by v2."""

    id: str
    case_id: str
    status: JobStatus
    stage: AnalysisStage
    progress: int = Field(ge=0, le=100)
    attempt_count: int = Field(ge=0)
    max_attempts: int = Field(ge=1, le=20)
    claimed_by: str | None = Field(default=None, max_length=200)
    error: AnalysisErrorCode | None = None
    created_at: datetime
    updated_at: datetime

    _validate_id = field_validator("id", "case_id")(_canonical_uuid4)
    _validate_created = field_validator("created_at")(_aware_utc)
    _validate_updated = field_validator("updated_at")(_aware_utc)

    @model_validator(mode="after")
    def validate_state(self) -> Self:
        if self.updated_at < self.created_at:
            raise ValueError("updated_at precedes created_at")
        if self.attempt_count > self.max_attempts:
            raise ValueError("attempt_count exceeds max_attempts")
        if self.status == "queued":
            valid = (
                self.stage == "queued" and self.progress == 0
                and self.error is None and self.claimed_by is None
            )
        elif self.status == "running":
            valid = (
                self.stage in {
                    "redacting", "retrieving", "evidence", "mechanism",
                    "diagnosis", "critic", "finalizing",
                }
                and 1 <= self.progress <= 99
                and self.error is None
                and self.claimed_by is not None
                and self.attempt_count >= 1
            )
        elif self.status == "succeeded":
            valid = (
                self.stage == "succeeded" and self.progress == 100
                and self.error is None
            )
        elif self.status == "failed":
            valid = (
                self.stage == "failed"
                and self.error not in {None, "ANALYSIS_CANCELLED"}
            )
        else:
            valid = (
                self.stage == "cancelled"
                and self.error == "ANALYSIS_CANCELLED"
            )
        if not valid:
            raise ValueError("legacy job state is inconsistent")
        return self


class DoctorQueueRecord(StrictRecord):
    """Minimal authorized queue row; raw and redacted case bodies are excluded."""

    id: str
    status: CaseStatus
    analysis_status: AnalysisStatus
    base_urgency: Urgency
    age: int | None = Field(default=None, ge=0, le=150)
    sex: Sex
    chief_complaint: str = Field(max_length=300)
    claimed_by: str | None = Field(default=None, max_length=200)
    revision: int = Field(ge=0)
    updated_at: datetime

    _validate_id = field_validator("id")(_canonical_uuid4)
    _validate_updated = field_validator("updated_at")(_aware_utc)


class DoctorQueueProjectionRecord(StrictRecord):
    """Internal queue state needed for fail-closed projection assembly."""

    id: str
    status: CaseStatus
    analysis_status: AnalysisStatus
    base_urgency: Urgency
    age: int | None = Field(default=None, ge=0, le=150)
    sex: Sex
    chief_complaint: str = Field(max_length=500)
    claimed_by: str | None = Field(default=None, max_length=200)
    current_job_id: str
    current_job_status: JobStatus
    analysis_job_id: str | None = None
    revision: int = Field(ge=0)
    updated_at: datetime

    _validate_id = field_validator("id")(_canonical_uuid4)
    _validate_current_job = field_validator("current_job_id")(_canonical_uuid4)
    _validate_analysis_job = field_validator("analysis_job_id")(
        lambda value: None if value is None else _canonical_uuid4(value)
    )
    _validate_updated = field_validator("updated_at")(_aware_utc)


class ConsultationDraft(StrictRecord):
    doctor_id: str = Field(min_length=1, max_length=200)
    transcript: list[str] = Field(default_factory=list, max_length=MAX_TRANSCRIPT_ITEMS)
    doctor_notes: str = Field(default="", max_length=MAX_CONSULTATION_FIELD_CHARS)
    assessment: str = Field(default="", max_length=MAX_CONSULTATION_FIELD_CHARS)
    plan: str = Field(default="", max_length=MAX_CONSULTATION_FIELD_CHARS)

    @model_validator(mode="after")
    def validate_text_budget(self) -> Self:
        if any(len(item) > MAX_TRANSCRIPT_ITEM_CHARS for item in self.transcript):
            raise ValueError("transcript item exceeds limit")
        if sum(len(item) for item in self.transcript) > MAX_TRANSCRIPT_TOTAL_CHARS:
            raise ValueError("transcript exceeds total limit")
        encoded = json.dumps(
            self.transcript,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
        if len(encoded) > MAX_CONSULTATION_JSON_BYTES:
            raise ValueError("transcript JSON exceeds limit")
        return self


class ConsultationRecord(PersistedTextRecord):
    """Persisted consultation history; new writes use narrower ConsultationDraft."""

    id: str
    case_id: str
    doctor_id: str = Field(min_length=1, max_length=200)
    transcript: list[str] = Field(default_factory=list, max_length=200)
    doctor_notes: str = Field(default="", max_length=10_000)
    assessment: str = Field(default="", max_length=10_000)
    plan: str = Field(default="", max_length=10_000)
    version: int = Field(ge=0)
    saved_at: datetime
    completed_at: datetime | None = None

    _validate_id = field_validator("id", "case_id")(_canonical_uuid4)
    _validate_saved = field_validator("saved_at")(_aware_utc)
    _validate_completed = field_validator("completed_at")(
        lambda value: None if value is None else _aware_utc(value)
    )


class _LegacyConsultationRecord(StrictRecord):
    """The exact persistent consultation limits used by schema v1."""

    id: str
    case_id: str
    doctor_id: str = Field(min_length=1, max_length=200)
    transcript: list[str] = Field(default_factory=list, max_length=200)
    doctor_notes: str = Field(default="", max_length=10_000)
    assessment: str = Field(default="", max_length=10_000)
    plan: str = Field(default="", max_length=10_000)
    version: int = Field(ge=0)
    saved_at: datetime
    completed_at: datetime | None = None

    _validate_id = field_validator("id", "case_id")(_canonical_uuid4)
    _validate_saved = field_validator("saved_at")(_aware_utc)
    _validate_completed = field_validator("completed_at")(
        lambda value: None if value is None else _aware_utc(value)
    )


class RevisionRecord(PersistedTextRecord):
    id: str
    case_id: str
    field: Literal["doctor_notes", "assessment", "plan"]
    previous_value: str = Field(max_length=10_000)
    next_value: str = Field(max_length=10_000)
    reason: str = Field(min_length=1, max_length=2_000)
    actor: str = Field(min_length=1, max_length=200)
    created_at: datetime

    _validate_id = field_validator("id", "case_id")(_canonical_uuid4)
    _validate_created = field_validator("created_at")(_aware_utc)


class _LegacyRevisionRecord(StrictRecord):
    """The exact persistent revision limits used by schema v1."""

    id: str
    case_id: str
    field: Literal["doctor_notes", "assessment", "plan"]
    previous_value: str = Field(max_length=10_000)
    next_value: str = Field(max_length=10_000)
    reason: str = Field(min_length=1, max_length=2_000)
    actor: str = Field(min_length=1, max_length=200)
    created_at: datetime

    _validate_id = field_validator("id", "case_id")(_canonical_uuid4)
    _validate_created = field_validator("created_at")(_aware_utc)


class FeedbackRecord(PersistedTextRecord):
    id: str
    case_id: str
    category: FeedbackCategory
    target: FeedbackTarget
    comment: str = Field(default="", max_length=2_000)
    actor: str = Field(min_length=1, max_length=200)
    content_hash: str = Field(pattern=r"[0-9a-f]{64}")
    created_at: datetime

    _validate_id = field_validator("id", "case_id")(_canonical_uuid4)
    _validate_created = field_validator("created_at")(_aware_utc)


class _LegacyFeedbackRecord(StrictRecord):
    id: str
    case_id: str
    feedback_type: str = Field(min_length=1, max_length=100)
    comment: str = Field(default="", max_length=2_000)
    actor: str = Field(min_length=1, max_length=200)
    created_at: datetime

    _validate_id = field_validator("id", "case_id")(_canonical_uuid4)
    _validate_created = field_validator("created_at")(_aware_utc)


class AuditEventRecord(StrictRecord):
    id: str
    actor: str = Field(min_length=1, max_length=200)
    action: str = Field(min_length=1, max_length=100)
    resource_type: str = Field(min_length=1, max_length=100)
    resource_id: str
    revision: int = Field(ge=0)
    request_id: str | None = Field(default=None, max_length=200)
    created_at: datetime

    _validate_id = field_validator("id", "resource_id")(_canonical_uuid4)
    _validate_created = field_validator("created_at")(_aware_utc)


class CriticalAssessmentRecord(StrictRecord):
    """Append-only Critical Agent assessment row; JSON blobs are parsed upstream."""

    id: str
    case_id: str
    mode: Literal["stub", "rules", "llm", "disabled"]
    sufficient: bool
    missing_dimensions_json: str = Field(min_length=2, max_length=10_000)
    follow_up_prompts_json: str = Field(min_length=2, max_length=10_000)
    confidence: float = Field(ge=0, le=1)
    agent_version: str = Field(min_length=1, max_length=100)
    round: int = Field(ge=0)
    max_rounds: int = Field(ge=0)
    notice: str | None = Field(default=None, max_length=500)
    assessed_at: datetime

    _validate_ids = field_validator("id", "case_id")(_canonical_uuid4)
    _validate_assessed = field_validator("assessed_at")(_aware_utc)


class ClarificationExchangeRecord(StrictRecord):
    """One persisted clarification round, used for history and round counting."""

    id: str
    case_id: str
    round: int = Field(ge=1)
    prompts_json: str = Field(min_length=2, max_length=10_000)
    answers_json: str = Field(min_length=2, max_length=10_000)
    appended_present_illness: str = Field(default="", max_length=8_000)
    created_at: datetime

    _validate_ids = field_validator("id", "case_id")(_canonical_uuid4)
    _validate_created = field_validator("created_at")(_aware_utc)


class SubmitResult(StrictRecord):
    case: CaseRecord
    job: JobRecord
    safety: SafetyResult


@dataclass(frozen=True)
class _MigrationV1State:
    cases: dict[str, CaseRecord]
    jobs: dict[str, _LegacyJobRecord]
    analyses: dict[str, tuple[str, AnalysisResult, datetime]]
    consultations: dict[str, ConsultationRecord]
    revisions: tuple[RevisionRecord, ...]
    feedback: dict[str, _LegacyFeedbackRecord]
    feedback_payload: dict[str, tuple[str, str, str, str]]


_SCHEMA_V1_SQL = """
CREATE TABLE schema_migrations (
    version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL
);
CREATE TABLE cases (
    id TEXT PRIMARY KEY, source TEXT NOT NULL, status TEXT NOT NULL,
    analysis_status TEXT NOT NULL, base_urgency TEXT NOT NULL,
    age INTEGER, sex TEXT NOT NULL, chief_complaint TEXT NOT NULL,
    raw_case_text TEXT NOT NULL, redacted_case_text TEXT NOT NULL,
    redaction_count INTEGER NOT NULL, claimed_by TEXT, revision INTEGER NOT NULL,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE answers (
    case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    question_id TEXT NOT NULL, value_json TEXT NOT NULL, updated_at TEXT NOT NULL,
    PRIMARY KEY(case_id, question_id)
);
CREATE TABLE analysis_jobs (
    id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    status TEXT NOT NULL, stage TEXT NOT NULL, progress INTEGER NOT NULL,
    attempt_count INTEGER NOT NULL, max_attempts INTEGER NOT NULL,
    claimed_by TEXT, error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE analyses (
    case_id TEXT PRIMARY KEY REFERENCES cases(id) ON DELETE CASCADE,
    job_id TEXT NOT NULL UNIQUE REFERENCES analysis_jobs(id) ON DELETE CASCADE,
    result_json TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE consultations (
    case_id TEXT PRIMARY KEY REFERENCES cases(id) ON DELETE CASCADE,
    doctor_id TEXT NOT NULL, transcript_json TEXT NOT NULL,
    doctor_notes TEXT NOT NULL, assessment TEXT NOT NULL, plan TEXT NOT NULL,
    version INTEGER NOT NULL, saved_at TEXT NOT NULL, completed_at TEXT
);
CREATE TABLE revisions (
    id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    field TEXT NOT NULL, previous_json TEXT NOT NULL, next_json TEXT NOT NULL,
    reason TEXT NOT NULL, actor TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE feedback (
    id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    feedback_type TEXT NOT NULL, comment TEXT NOT NULL, actor TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE idempotency_records (
    actor TEXT NOT NULL, operation TEXT NOT NULL, resource_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL, payload_hash TEXT NOT NULL,
    response_type TEXT NOT NULL, response_ref TEXT NOT NULL,
    response_revision INTEGER, created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
    PRIMARY KEY(actor, operation, resource_id, idempotency_key)
);
CREATE TABLE audit_events (
    id TEXT PRIMARY KEY, actor TEXT NOT NULL, action TEXT NOT NULL,
    resource_type TEXT NOT NULL, resource_id TEXT NOT NULL,
    revision INTEGER NOT NULL, request_id TEXT, created_at TEXT NOT NULL
);
CREATE INDEX idx_jobs_claim ON analysis_jobs(status, created_at, id);
CREATE INDEX idx_cases_queue ON cases(status, base_urgency, created_at);
"""


_SCHEMA_V2 = (
    """CREATE TABLE IF NOT EXISTS cases (
        id TEXT PRIMARY KEY, source TEXT NOT NULL, status TEXT NOT NULL,
        analysis_status TEXT NOT NULL, base_urgency TEXT NOT NULL,
        age INTEGER, sex TEXT NOT NULL, chief_complaint TEXT NOT NULL,
        raw_case_text TEXT NOT NULL, redacted_case_text TEXT NOT NULL,
        redaction_count INTEGER NOT NULL, claimed_by TEXT, current_job_id TEXT,
        revision INTEGER NOT NULL,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS answers (
        case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
        question_id TEXT NOT NULL, value_json TEXT NOT NULL, updated_at TEXT NOT NULL,
        PRIMARY KEY(case_id, question_id)
    )""",
    """CREATE TABLE IF NOT EXISTS analysis_jobs (
        id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
        status TEXT NOT NULL, stage TEXT NOT NULL, progress INTEGER NOT NULL,
        attempt_count INTEGER NOT NULL, max_attempts INTEGER NOT NULL,
        claimed_by TEXT, claim_token TEXT, lease_expires_at TEXT, error TEXT,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS analyses (
        case_id TEXT PRIMARY KEY REFERENCES cases(id) ON DELETE CASCADE,
        job_id TEXT NOT NULL UNIQUE REFERENCES analysis_jobs(id) ON DELETE CASCADE,
        result_json TEXT NOT NULL, created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS consultations (
        case_id TEXT PRIMARY KEY REFERENCES cases(id) ON DELETE CASCADE,
        doctor_id TEXT NOT NULL, transcript_json TEXT NOT NULL,
        doctor_notes TEXT NOT NULL, assessment TEXT NOT NULL, plan TEXT NOT NULL,
        version INTEGER NOT NULL, saved_at TEXT NOT NULL, completed_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS revisions (
        id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
        field TEXT NOT NULL, previous_json TEXT NOT NULL, next_json TEXT NOT NULL,
        reason TEXT NOT NULL, actor TEXT NOT NULL, created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS feedback (
        id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
        category TEXT NOT NULL, target TEXT NOT NULL, comment TEXT NOT NULL,
        actor TEXT NOT NULL, content_hash TEXT NOT NULL, created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS idempotency_records (
        actor TEXT NOT NULL, operation TEXT NOT NULL, resource_id TEXT NOT NULL,
        idempotency_key TEXT NOT NULL, payload_hash TEXT NOT NULL,
        response_type TEXT NOT NULL, response_ref TEXT NOT NULL,
        response_revision INTEGER, created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
        PRIMARY KEY(actor, operation, resource_id, idempotency_key)
    )""",
    """CREATE TABLE IF NOT EXISTS audit_events (
        id TEXT PRIMARY KEY, actor TEXT NOT NULL, action TEXT NOT NULL,
        resource_type TEXT NOT NULL, resource_id TEXT NOT NULL,
        revision INTEGER NOT NULL, request_id TEXT, created_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_jobs_claim ON analysis_jobs(status, lease_expires_at, created_at, id)",
    "CREATE INDEX IF NOT EXISTS idx_cases_queue ON cases(status, base_urgency, created_at)",
    """CREATE UNIQUE INDEX IF NOT EXISTS idx_feedback_content_unique
       ON feedback(case_id, actor, category, target, content_hash)""",
)

_SCHEMA_V3_SESSIONS = (
    """CREATE TABLE IF NOT EXISTS patient_sessions (
        id TEXT PRIMARY KEY,
        case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
        token_hash TEXT NOT NULL,
        csrf_hash TEXT,
        channel TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        revoked_at TEXT,
        created_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS doctor_sessions (
        id TEXT PRIMARY KEY,
        doctor_id TEXT NOT NULL,
        display_name TEXT NOT NULL,
        token_hash TEXT NOT NULL,
        csrf_hash TEXT,
        channel TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        revoked_at TEXT,
        created_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL
    )""",
    """CREATE UNIQUE INDEX IF NOT EXISTS idx_patient_sessions_token_hash
       ON patient_sessions(token_hash)""",
    """CREATE INDEX IF NOT EXISTS idx_patient_sessions_case
       ON patient_sessions(case_id, expires_at)""",
    """CREATE INDEX IF NOT EXISTS idx_patient_sessions_lifecycle
       ON patient_sessions(expires_at, revoked_at)""",
    """CREATE UNIQUE INDEX IF NOT EXISTS idx_doctor_sessions_token_hash
       ON doctor_sessions(token_hash)""",
    """CREATE INDEX IF NOT EXISTS idx_doctor_sessions_doctor
       ON doctor_sessions(doctor_id, expires_at)""",
    """CREATE INDEX IF NOT EXISTS idx_doctor_sessions_lifecycle
       ON doctor_sessions(expires_at, revoked_at)""",
)

_SCHEMA_V3 = (*_SCHEMA_V2, *_SCHEMA_V3_SESSIONS)

_SCHEMA_V4_IDENTITY = (
    """CREATE TABLE IF NOT EXISTS accounts (
        id TEXT PRIMARY KEY,
        role TEXT NOT NULL,
        username TEXT NOT NULL,
        username_normalized TEXT NOT NULL UNIQUE,
        password_hash TEXT NOT NULL,
        status TEXT NOT NULL,
        failed_login_count INTEGER NOT NULL,
        locked_until TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        password_changed_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS patient_profiles (
        account_id TEXT PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
        display_name TEXT NOT NULL,
        phone TEXT NOT NULL UNIQUE,
        birth_date TEXT,
        sex TEXT NOT NULL,
        emergency_contact_name TEXT,
        emergency_contact_phone TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS doctor_profiles (
        account_id TEXT PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
        display_name TEXT NOT NULL,
        phone TEXT NOT NULL UNIQUE,
        license_number TEXT NOT NULL UNIQUE,
        department_code TEXT NOT NULL,
        title TEXT NOT NULL,
        specialties_json TEXT NOT NULL,
        bio TEXT NOT NULL,
        verification_status TEXT NOT NULL,
        accepting_cases INTEGER NOT NULL,
        max_active_cases INTEGER NOT NULL,
        last_assigned_at TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS account_sessions (
        id TEXT PRIMARY KEY,
        account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
        role TEXT NOT NULL,
        token_hash TEXT NOT NULL UNIQUE,
        csrf_hash TEXT,
        channel TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        revoked_at TEXT,
        created_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS case_ownership (
        case_id TEXT PRIMARY KEY REFERENCES cases(id) ON DELETE CASCADE,
        patient_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS case_assignments (
        id TEXT PRIMARY KEY,
        case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
        doctor_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
        status TEXT NOT NULL,
        department_code TEXT NOT NULL,
        reason TEXT NOT NULL,
        assigned_at TEXT NOT NULL,
        responded_at TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_accounts_role_status ON accounts(role, status)",
    """CREATE INDEX IF NOT EXISTS idx_doctor_profiles_availability
       ON doctor_profiles(verification_status, accepting_cases, department_code)""",
    "CREATE INDEX IF NOT EXISTS idx_account_sessions_account ON account_sessions(account_id, expires_at)",
    "CREATE INDEX IF NOT EXISTS idx_account_sessions_lifecycle ON account_sessions(expires_at, revoked_at)",
    "CREATE INDEX IF NOT EXISTS idx_case_ownership_patient ON case_ownership(patient_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_case_assignments_case ON case_assignments(case_id, assigned_at)",
    "CREATE INDEX IF NOT EXISTS idx_case_assignments_doctor ON case_assignments(doctor_id, status, assigned_at)",
)

_SCHEMA_V4 = (*_SCHEMA_V3, *_SCHEMA_V4_IDENTITY)

_SCHEMA_V5_CRITICAL = (
    """CREATE TABLE IF NOT EXISTS case_present_illness (
        case_id TEXT PRIMARY KEY REFERENCES cases(id) ON DELETE CASCADE,
        present_illness TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS critical_assessments (
        id TEXT PRIMARY KEY,
        case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
        mode TEXT NOT NULL,
        sufficient INTEGER NOT NULL,
        missing_dimensions_json TEXT NOT NULL,
        follow_up_prompts_json TEXT NOT NULL,
        confidence REAL NOT NULL,
        agent_version TEXT NOT NULL,
        round INTEGER NOT NULL,
        max_rounds INTEGER NOT NULL,
        notice TEXT,
        assessed_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS clarification_exchanges (
        id TEXT PRIMARY KEY,
        case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
        round INTEGER NOT NULL,
        prompts_json TEXT NOT NULL,
        answers_json TEXT NOT NULL,
        appended_present_illness TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_critical_assessments_case "
    "ON critical_assessments(case_id, assessed_at, id)",
    "CREATE INDEX IF NOT EXISTS idx_clarification_exchanges_case "
    "ON clarification_exchanges(case_id, round, created_at)",
)

_SCHEMA_V5 = (*_SCHEMA_V4, *_SCHEMA_V5_CRITICAL)

_SCHEMA_V6_APPOINTMENTS = (
    """CREATE TABLE IF NOT EXISTS patient_appointments (
        id TEXT PRIMARY KEY,
        case_id TEXT NOT NULL UNIQUE REFERENCES cases(id) ON DELETE CASCADE,
        patient_account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
        doctor_code TEXT NOT NULL,
        doctor_name_snapshot TEXT NOT NULL,
        department_code TEXT NOT NULL,
        department_name_snapshot TEXT NOT NULL,
        starts_at TEXT NOT NULL,
        ends_at TEXT NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE(doctor_code, starts_at)
    )""",
)

_SCHEMA_V6 = (*_SCHEMA_V5, *_SCHEMA_V6_APPOINTMENTS)

_V1_REQUIRED_INDEX_DEFINITIONS = {
    "idx_jobs_claim": (
        "analysis_jobs", False, ("status", "created_at", "id"),
    ),
    "idx_cases_queue": (
        "cases", False, ("status", "base_urgency", "created_at"),
    ),
}
_V2_REQUIRED_INDEX_DEFINITIONS = {
    "idx_jobs_claim": (
        "analysis_jobs", False,
        ("status", "lease_expires_at", "created_at", "id"),
    ),
    "idx_cases_queue": (
        "cases", False, ("status", "base_urgency", "created_at"),
    ),
    "idx_feedback_content_unique": (
        "feedback", True,
        ("case_id", "actor", "category", "target", "content_hash"),
    ),
}
_V3_REQUIRED_INDEX_DEFINITIONS = {
    **_V2_REQUIRED_INDEX_DEFINITIONS,
    "idx_patient_sessions_token_hash": (
        "patient_sessions", True, ("token_hash",),
    ),
    "idx_patient_sessions_case": (
        "patient_sessions", False, ("case_id", "expires_at"),
    ),
    "idx_patient_sessions_lifecycle": (
        "patient_sessions", False, ("expires_at", "revoked_at"),
    ),
    "idx_doctor_sessions_token_hash": (
        "doctor_sessions", True, ("token_hash",),
    ),
    "idx_doctor_sessions_doctor": (
        "doctor_sessions", False, ("doctor_id", "expires_at"),
    ),
    "idx_doctor_sessions_lifecycle": (
        "doctor_sessions", False, ("expires_at", "revoked_at"),
    ),
}
_REQUIRED_INDEX_DEFINITIONS = {
    **_V3_REQUIRED_INDEX_DEFINITIONS,
    "idx_accounts_role_status": (
        "accounts", False, ("role", "status"),
    ),
    "idx_doctor_profiles_availability": (
        "doctor_profiles", False,
        ("verification_status", "accepting_cases", "department_code"),
    ),
    "idx_account_sessions_account": (
        "account_sessions", False, ("account_id", "expires_at"),
    ),
    "idx_account_sessions_lifecycle": (
        "account_sessions", False, ("expires_at", "revoked_at"),
    ),
    "idx_case_ownership_patient": (
        "case_ownership", False, ("patient_id", "created_at"),
    ),
    "idx_case_assignments_case": (
        "case_assignments", False, ("case_id", "assigned_at"),
    ),
    "idx_case_assignments_doctor": (
        "case_assignments", False, ("doctor_id", "status", "assigned_at"),
    ),
}

_V5_REQUIRED_INDEX_DEFINITIONS = {
    **_REQUIRED_INDEX_DEFINITIONS,
    "idx_critical_assessments_case": (
        "critical_assessments", False, ("case_id", "assessed_at", "id"),
    ),
    "idx_clarification_exchanges_case": (
        "clarification_exchanges", False, ("case_id", "round", "created_at"),
    ),
}

_V6_REQUIRED_INDEX_DEFINITIONS = dict(_V5_REQUIRED_INDEX_DEFINITIONS)


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime) -> str:
    return _aware_utc(value).isoformat()


def _parse_time(value: object) -> datetime:
    failed = False
    parsed: datetime | None = None
    try:
        parsed = datetime.fromisoformat(str(value))
        parsed = _aware_utc(parsed)
    except (TypeError, ValueError):
        failed = True
    value = None
    if failed or parsed is None:
        raise RepositoryDataError("CORRUPT_RECORD")
    return parsed


_SESSION_DIGEST = re.compile(r"[0-9a-f]{64}\Z")


def _validate_session_digest(value: object) -> str:
    if type(value) is not str or _SESSION_DIGEST.fullmatch(value) is None:
        raise RepositoryDataError("SESSION_DIGEST_INVALID")
    return value


_AUDIT_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@-]{0,199}\Z")


def _is_audit_token(value: object) -> bool:
    return isinstance(value, str) and _AUDIT_TOKEN.fullmatch(value) is not None


class Repository:
    """File-backed SQLite repository; every operation gets its own connection."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._assert_safe_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._assert_safe_path()
        self._migrate()
        self._secure_file_modes()

    def _assert_safe_path(self) -> None:
        # Reject the database itself and its caller-selected containing directory.
        # Do not reject platform-owned ancestor aliases such as macOS ``/var``.
        if self.path.is_symlink() or self.path.parent.is_symlink():
            raise RepositoryDataError("DATABASE_PATH_UNSAFE")

    def _secure_file_modes(self) -> None:
        nofollow = getattr(os, "O_NOFOLLOW", 0)
        if not nofollow:
            raise RepositoryDataError("DATABASE_PATH_UNSAFE")
        flags = os.O_RDONLY | nofollow | getattr(os, "O_CLOEXEC", 0)
        for candidate, required in (
            (self.path, True),
            (Path(f"{self.path}-wal"), False),
            (Path(f"{self.path}-shm"), False),
        ):
            try:
                descriptor = os.open(candidate, flags)
            except FileNotFoundError:
                if required:
                    raise RepositoryDataError("DATABASE_PATH_UNSAFE") from None
                continue
            except OSError:
                raise RepositoryDataError("DATABASE_PATH_UNSAFE") from None
            try:
                if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                    raise RepositoryDataError("DATABASE_PATH_UNSAFE")
                os.fchmod(descriptor, 0o600)
            except RepositoryDataError:
                raise
            except OSError:
                raise RepositoryDataError("DATABASE_PATH_UNSAFE") from None
            finally:
                os.close(descriptor)

    def connect(self) -> sqlite3.Connection:
        self._assert_safe_path()
        connection = sqlite3.connect(
            self.path,
            timeout=BUSY_TIMEOUT_MS / 1000,
            isolation_level=None,
        )
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
            self._secure_file_modes()
        except BaseException:
            try:
                connection.close()
            except Exception:
                pass
            raise
        return connection

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        connection = self.connect()
        began = False
        try:
            connection.execute("BEGIN IMMEDIATE")
            began = True
            yield connection
            connection.commit()
        except BaseException:
            if began:
                connection.rollback()
            raise
        finally:
            connection.close()

    @contextmanager
    def appointment_mutation(self) -> Iterator[sqlite3.Connection]:
        """Yield the single BEGIN IMMEDIATE boundary for one booking mutation."""

        with self.transaction() as connection:
            yield connection

    @contextmanager
    def read_snapshot(self) -> Iterator[sqlite3.Connection]:
        """Yield one query-only SQLite snapshot and always close it."""

        connection = self.connect()
        began = False
        try:
            connection.execute("PRAGMA query_only = ON")
            connection.execute("BEGIN")
            began = True
            yield connection
        finally:
            if began and connection.in_transaction:
                connection.rollback()
            connection.close()

    def _migrate(self) -> None:
        connection = self.connect()
        failure_code: str | None = None
        began = False
        try:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("BEGIN IMMEDIATE")
            began = True
            connection.execute(
                """CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL
                )"""
            )
            versions = {
                row[0]
                for row in connection.execute(
                    "SELECT version FROM schema_migrations"
                ).fetchall()
            }
            user_version = int(
                connection.execute("PRAGMA user_version").fetchone()[0]
            )
            expected_metadata = {
                frozenset(): 0,
                frozenset({1}): 1,
                frozenset({1, 2}): 2,
                frozenset({1, 2, 3}): 3,
                frozenset({1, 2, 3, 4}): 4,
                frozenset({1, 2, 3, 4, 5}): 5,
                frozenset({1, 2, 3, 4, 5, 6}): 6,
            }
            version_key = frozenset(versions)
            if any(version > SCHEMA_VERSION for version in versions) or (
                user_version > SCHEMA_VERSION
            ):
                failure_code = "DATABASE_SCHEMA_UNSUPPORTED"
            elif (
                version_key not in expected_metadata
                or user_version != expected_metadata[version_key]
            ):
                failure_code = "DATABASE_CORRUPT"
            if failure_code is None:
                if not versions:
                    for statement in _SCHEMA_V6:
                        connection.execute(statement)
                    stamp = _iso(_now())
                    connection.executemany(
                        """INSERT INTO schema_migrations(version, applied_at)
                           VALUES (?, ?)""",
                        (
                            (1, stamp), (2, stamp), (3, stamp),
                            (4, stamp), (5, stamp), (6, stamp),
                        ),
                    )
                elif versions == {1}:
                    self._migrate_v1_to_v2(connection)
                    connection.execute(
                        """INSERT INTO schema_migrations(version, applied_at)
                           VALUES (2, ?)""",
                        (_iso(_now()),),
                    )
                    self._migrate_v2_to_v3(connection)
                    connection.execute(
                        """INSERT INTO schema_migrations(version, applied_at)
                           VALUES (3, ?)""",
                        (_iso(_now()),),
                    )
                    self._migrate_v3_to_v4(connection)
                    connection.execute(
                        """INSERT INTO schema_migrations(version, applied_at)
                           VALUES (4, ?)""",
                        (_iso(_now()),),
                    )
                    self._migrate_v4_to_v5(connection)
                    connection.execute(
                        """INSERT INTO schema_migrations(version, applied_at)
                           VALUES (5, ?)""",
                        (_iso(_now()),),
                    )
                elif versions == {1, 2}:
                    self._migrate_v2_to_v3(connection)
                    connection.execute(
                        """INSERT INTO schema_migrations(version, applied_at)
                           VALUES (3, ?)""",
                        (_iso(_now()),),
                    )
                    self._migrate_v3_to_v4(connection)
                    connection.execute(
                        """INSERT INTO schema_migrations(version, applied_at)
                           VALUES (4, ?)""",
                        (_iso(_now()),),
                    )
                    self._migrate_v4_to_v5(connection)
                    connection.execute(
                        """INSERT INTO schema_migrations(version, applied_at)
                           VALUES (5, ?)""",
                        (_iso(_now()),),
                    )
                elif versions == {1, 2, 3}:
                    self._migrate_v3_to_v4(connection)
                    connection.execute(
                        """INSERT INTO schema_migrations(version, applied_at)
                           VALUES (4, ?)""",
                        (_iso(_now()),),
                    )
                    self._migrate_v4_to_v5(connection)
                    connection.execute(
                        """INSERT INTO schema_migrations(version, applied_at)
                           VALUES (5, ?)""",
                        (_iso(_now()),),
                    )
                elif versions == {1, 2, 3, 4}:
                    self._migrate_v4_to_v5(connection)
                    connection.execute(
                        """INSERT INTO schema_migrations(version, applied_at)
                           VALUES (5, ?)""",
                        (_iso(_now()),),
                    )
                elif versions not in (
                    {1, 2, 3, 4, 5},
                    {1, 2, 3, 4, 5, 6},
                ):
                    failure_code = "DATABASE_CORRUPT"
            if failure_code is None and versions and 6 not in versions:
                self._migrate_v5_to_v6(connection)
                connection.execute(
                    """INSERT INTO schema_migrations(version, applied_at)
                       VALUES (6, ?)""",
                    (_iso(_now()),),
                )
            if failure_code is None:
                connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
                if not self._schema_is_valid(connection):
                    failure_code = "DATABASE_CORRUPT"
            if failure_code is None:
                connection.commit()
                began = False
            else:
                connection.rollback()
                began = False
        except (
            sqlite3.Error, RepositoryDataError, IndexError, TypeError, ValueError,
        ):
            failure_code = failure_code or "DATABASE_CORRUPT"
            if began:
                connection.rollback()
                began = False
        finally:
            connection.close()
        if failure_code is not None:
            raise RepositoryDataError(failure_code)
        self._secure_file_modes()

    @staticmethod
    def _schema_contract(connection: sqlite3.Connection) -> tuple[object, ...]:
        tables = tuple(
            sorted(
                str(row[0])
                for row in connection.execute(
                    """SELECT name FROM sqlite_master
                       WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"""
                ).fetchall()
            )
        )
        table_contracts: list[tuple[object, ...]] = []
        for table in tables:
            columns = tuple(
                sorted(
                    (
                        str(row["name"]), str(row["type"]).upper(),
                        int(row["notnull"]), row["dflt_value"], int(row["pk"]),
                    )
                    for row in connection.execute(
                        f"PRAGMA table_info({table})"
                    ).fetchall()
                )
            )
            foreign_keys = tuple(
                sorted(
                    (
                        str(row["table"]), str(row["from"]), str(row["to"]),
                        str(row["on_update"]), str(row["on_delete"]),
                        str(row["match"]),
                    )
                    for row in connection.execute(
                        f"PRAGMA foreign_key_list({table})"
                    ).fetchall()
                )
            )
            constraint_indexes: list[tuple[object, ...]] = []
            for row in connection.execute(f"PRAGMA index_list({table})").fetchall():
                if row["origin"] not in {"pk", "u"}:
                    continue
                index_columns = tuple(
                    str(item["name"])
                    for item in connection.execute(
                        f"PRAGMA index_info({row['name']})"
                    ).fetchall()
                )
                constraint_indexes.append(
                    (
                        bool(row["unique"]), str(row["origin"]),
                        int(row["partial"]), index_columns,
                    )
                )
            table_contracts.append(
                (
                    table, columns, foreign_keys,
                    tuple(sorted(constraint_indexes, key=repr)),
                )
            )
        return tables, tuple(table_contracts)

    @staticmethod
    def _expected_schema_contract(version: int) -> tuple[object, ...]:
        expected = sqlite3.connect(":memory:")
        expected.row_factory = sqlite3.Row
        try:
            expected.execute("PRAGMA foreign_keys = ON")
            if version == 1:
                expected.executescript(_SCHEMA_V1_SQL)
            else:
                expected.execute(
                    """CREATE TABLE schema_migrations (
                        version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL
                    )"""
                )
                schema = (
                    _SCHEMA_V2 if version == 2
                    else _SCHEMA_V3 if version == 3
                    else _SCHEMA_V5 if version == 5
                    else _SCHEMA_V6 if version == 6
                    else _SCHEMA_V4
                )
                for statement in schema:
                    expected.execute(statement)
            return Repository._schema_contract(expected)
        finally:
            expected.close()

    @staticmethod
    def _indexes_match(
        connection: sqlite3.Connection,
        definitions: Mapping[str, tuple[str, bool, tuple[str, ...]]],
    ) -> bool:
        for name, (table, unique, expected_columns) in definitions.items():
            index_row = next(
                (
                    row for row in connection.execute(
                        f"PRAGMA index_list({table})"
                    ).fetchall()
                    if row["name"] == name
                ),
                None,
            )
            if (
                index_row is None
                or bool(index_row["unique"]) is not unique
                or int(index_row["partial"]) != 0
            ):
                return False
            actual_columns = tuple(
                str(row["name"])
                for row in connection.execute(
                    f"PRAGMA index_info({name})"
                ).fetchall()
            )
            if actual_columns != expected_columns:
                return False
        return True

    @staticmethod
    def _v1_schema_is_valid(connection: sqlite3.Connection) -> bool:
        quick = connection.execute("PRAGMA quick_check").fetchone()
        return (
            quick is not None
            and str(quick[0]).lower() == "ok"
            and connection.execute("PRAGMA foreign_key_check").fetchone() is None
            and Repository._schema_contract(connection)
            == Repository._expected_schema_contract(1)
            and Repository._indexes_match(
                connection,
                _V1_REQUIRED_INDEX_DEFINITIONS,
            )
        )

    @staticmethod
    def _migrate_v2_to_v3(connection: sqlite3.Connection) -> None:
        if not Repository._schema_is_valid(connection, version=2):
            raise RepositoryDataError("DATABASE_CORRUPT")
        for statement in _SCHEMA_V3_SESSIONS:
            connection.execute(statement)

    @staticmethod
    def _migrate_v3_to_v4(connection: sqlite3.Connection) -> None:
        if not Repository._schema_is_valid(connection, version=3):
            raise RepositoryDataError("DATABASE_CORRUPT")
        for statement in _SCHEMA_V4_IDENTITY:
            connection.execute(statement)

    @staticmethod
    def _migrate_v4_to_v5(connection: sqlite3.Connection) -> None:
        # Add-tables-only: present_illness lives in its own table so the
        # elaborate ``cases`` schema contract is untouched (matches the v3/v4
        # pattern of appending tables rather than altering existing ones).
        if not Repository._schema_is_valid(connection, version=4):
            raise RepositoryDataError("DATABASE_CORRUPT")
        for statement in _SCHEMA_V5_CRITICAL:
            connection.execute(statement)

    @staticmethod
    def _migrate_v5_to_v6(connection: sqlite3.Connection) -> None:
        if not Repository._schema_is_valid(connection, version=5):
            raise RepositoryDataError("DATABASE_CORRUPT")
        for statement in _SCHEMA_V6_APPOINTMENTS:
            connection.execute(statement)

    @staticmethod
    def _migrate_v1_to_v2(connection: sqlite3.Connection) -> None:
        if not Repository._v1_schema_is_valid(connection):
            raise RepositoryDataError("DATABASE_CORRUPT")
        migration_time = _now()
        legacy = Repository._load_and_validate_v1(connection, migration_time)
        columns = {
            table: {
                str(row["name"])
                for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
            }
            for table in ("cases", "analysis_jobs", "feedback")
        }
        additions = (
            ("cases", "current_job_id", "TEXT"),
            ("analysis_jobs", "claim_token", "TEXT"),
            ("analysis_jobs", "lease_expires_at", "TEXT"),
        )
        for table, column, declaration in additions:
            if column not in columns[table]:
                connection.execute(
                    f"ALTER TABLE {table} ADD COLUMN {column} {declaration}"
                )
        mutation_time = max([
            migration_time,
            *(record.updated_at for record in legacy.cases.values()),
            *(record.updated_at for record in legacy.jobs.values()),
        ])
        migration_stamp = _iso(mutation_time)

        # A process restart invalidates every v1 in-memory worker claim. Queue
        # those jobs deterministically before selecting one current attempt.
        connection.execute(
            """UPDATE analysis_jobs SET status = 'failed', stage = 'failed',
               progress = 0, claimed_by = NULL, claim_token = NULL,
               lease_expires_at = NULL, error = 'ANALYSIS_FAILED', updated_at = ?
               WHERE status IN ('running', 'queued')
                 AND attempt_count >= max_attempts""",
            (migration_stamp,),
        )
        connection.execute(
            """UPDATE analysis_jobs SET status = 'queued', stage = 'queued',
               progress = 0, claimed_by = NULL, claim_token = NULL,
               lease_expires_at = NULL, error = NULL, updated_at = ?
               WHERE status = 'running' AND attempt_count < max_attempts""",
            (migration_stamp,),
        )
        succeeded_case_statuses = {
            "waiting", "needs_clinician_review", "in_consultation", "completed"
        }
        for case_id in sorted(legacy.cases):
            legacy_case = legacy.cases[case_id]
            case_status = legacy_case.status
            analysis_status = legacy_case.analysis_status
            active = connection.execute(
                """SELECT id FROM analysis_jobs
                   WHERE case_id = ? AND status = 'queued'
                     AND attempt_count < max_attempts
                   ORDER BY created_at DESC, id DESC""",
                (case_id,),
            ).fetchall()
            selected_id: str | None = None
            if case_status == "analyzing" and active:
                selected_id = str(active[0]["id"])
                analysis_status = "queued"
            elif case_status == "analyzing":
                exhausted = connection.execute(
                    """SELECT id FROM analysis_jobs
                       WHERE case_id = ? AND status = 'failed'
                         AND error = 'ANALYSIS_FAILED'
                         AND attempt_count >= max_attempts
                       ORDER BY created_at DESC, id DESC LIMIT 1""",
                    (case_id,),
                ).fetchone()
                if exhausted is not None:
                    selected_id = str(exhausted["id"])
                    case_status = "analysis_failed"
                    analysis_status = "failed"
            elif case_status in succeeded_case_statuses:
                selected_id = legacy.analyses[case_id][0]
                analysis_status = "succeeded"
            elif case_status == "analysis_failed":
                expected_job_status = (
                    "cancelled" if analysis_status == "cancelled" else "failed"
                )
                terminal = connection.execute(
                    """SELECT id FROM analysis_jobs
                       WHERE case_id = ? AND status = ?
                       ORDER BY created_at DESC, id DESC LIMIT 1""",
                    (case_id, expected_job_status),
                ).fetchone()
                if terminal is not None:
                    selected_id = str(terminal["id"])
            connection.execute(
                """UPDATE analysis_jobs SET status = 'failed', stage = 'failed',
                   progress = 0, claimed_by = NULL, claim_token = NULL,
                   lease_expires_at = NULL, error = 'ANALYSIS_FAILED',
                   updated_at = ?
                   WHERE case_id = ? AND status = 'queued' AND id <> ?""",
                (migration_stamp, case_id, selected_id or ""),
            )
            if selected_id is not None or (
                case_status != legacy_case.status
                or analysis_status != legacy_case.analysis_status
            ):
                connection.execute(
                    """UPDATE cases SET current_job_id = ?, status = ?,
                       analysis_status = ?, revision = revision + 1, updated_at = ?
                       WHERE id = ?""",
                    (
                        selected_id, case_status, analysis_status,
                        migration_stamp, case_id,
                    ),
                )

        # Normalize legacy feedback, hash the canonical comment, and retain the
        # earliest row for each v2 uniqueness key before creating the index.
        allowed_categories = {
            "helpful", "incorrect", "unsafe", "missing_information", "other"
        }
        seen_feedback: dict[tuple[str, str, str, str, str], str] = {}
        feedback_redirects: dict[str, str] = {}
        feedback_v2_payload: dict[str, tuple[str, str, str, str, str]] = {}
        feedback_v1_payload: dict[str, tuple[str, str]] = {}
        connection.execute(
            """CREATE TABLE feedback_v2_migration (
                id TEXT PRIMARY KEY,
                case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
                category TEXT NOT NULL,
                target TEXT NOT NULL,
                comment TEXT NOT NULL,
                actor TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            )"""
        )
        feedback_rows = connection.execute(
            """SELECT id, case_id, feedback_type, comment, actor, created_at
               FROM feedback ORDER BY created_at, id"""
        ).fetchall()
        for row in feedback_rows:
            feedback_id = str(row["id"])
            legacy_type, original_comment, raw_actor, raw_case_id = (
                legacy.feedback_payload[feedback_id]
            )
            canonical_comment = original_comment.strip()
            category = legacy_type if legacy_type in allowed_categories else "other"
            target = "analysis"
            content_hash = hashlib.sha256(
                canonical_comment.encode("utf-8")
            ).hexdigest()
            uniqueness = (
                raw_case_id, raw_actor, category, target,
                content_hash,
            )
            if uniqueness in seen_feedback:
                feedback_redirects[feedback_id] = seen_feedback[uniqueness]
                feedback_v2_payload[feedback_id] = (
                    raw_case_id, raw_actor, category, target, canonical_comment,
                )
                feedback_v1_payload[feedback_id] = (
                    legacy_type,
                    original_comment,
                )
                continue
            seen_feedback[uniqueness] = feedback_id
            feedback_redirects[feedback_id] = feedback_id
            feedback_v2_payload[feedback_id] = (
                raw_case_id, raw_actor, category, target, canonical_comment,
            )
            feedback_v1_payload[feedback_id] = (
                legacy_type,
                original_comment,
            )
            connection.execute(
                """INSERT INTO feedback_v2_migration(
                    id, case_id, category, target, comment,
                    actor, content_hash, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    feedback_id, raw_case_id, category, target,
                    original_comment, raw_actor, content_hash, row["created_at"],
                ),
            )

        legacy_idempotency = connection.execute(
            """SELECT actor, operation, resource_id, idempotency_key,
                      payload_hash, response_ref, response_revision
               FROM idempotency_records
               WHERE operation = 'feedback' AND response_type = 'feedback'
               ORDER BY actor, resource_id, idempotency_key"""
        ).fetchall()
        for record in legacy_idempotency:
            old_ref = str(record["response_ref"])
            if (
                old_ref not in feedback_redirects
                or old_ref not in feedback_v2_payload
                or old_ref not in feedback_v1_payload
            ):
                raise RepositoryDataError("DATABASE_CORRUPT")
            case_id, feedback_actor, category, target, comment = feedback_v2_payload[
                old_ref
            ]
            response_revision = record["response_revision"]
            case_revision_row = connection.execute(
                "SELECT revision FROM cases WHERE id = ?",
                (case_id,),
            ).fetchone()
            if (
                str(record["actor"]) != feedback_actor
                or str(record["resource_id"]) != case_id
                or type(response_revision) is not int
                or response_revision < 1
                or case_revision_row is None
                or type(case_revision_row["revision"]) is not int
                or response_revision > case_revision_row["revision"]
            ):
                raise RepositoryDataError("DATABASE_CORRUPT")
            expected_revision = response_revision - 1
            legacy_type, original_comment = feedback_v1_payload[old_ref]
            legacy_canonical = json.dumps(
                {
                    "feedback_type": legacy_type,
                    "comment": original_comment,
                    "expected_revision": expected_revision,
                },
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
            expected_legacy_hash = hashlib.sha256(legacy_canonical).hexdigest()
            stored_hash = record["payload_hash"]
            if (
                type(stored_hash) is not str
                or not hmac.compare_digest(stored_hash, expected_legacy_hash)
            ):
                raise RepositoryDataError("DATABASE_CORRUPT")
            canonical = json.dumps(
                {
                    "category": category,
                    "target": target,
                    "comment": comment,
                    "expected_revision": expected_revision,
                },
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
            payload_hash = hashlib.sha256(canonical).hexdigest()
            connection.execute(
                """UPDATE idempotency_records
                   SET response_ref = ?, payload_hash = ?
                   WHERE actor = ? AND operation = 'feedback'
                     AND resource_id = ? AND idempotency_key = ?
                     AND response_type = 'feedback'""",
                (
                    feedback_redirects[old_ref], payload_hash,
                    record["actor"], record["resource_id"],
                    record["idempotency_key"],
                ),
            )
        connection.execute("DROP TABLE feedback")
        connection.execute(
            "ALTER TABLE feedback_v2_migration RENAME TO feedback"
        )
        connection.execute("DROP INDEX IF EXISTS idx_jobs_claim")
        connection.execute(
            """CREATE INDEX idx_jobs_claim
               ON analysis_jobs(status, lease_expires_at, created_at, id)"""
        )
        connection.execute("DROP INDEX IF EXISTS idx_feedback_content_unique")
        connection.execute(
            """CREATE UNIQUE INDEX idx_feedback_content_unique
               ON feedback(case_id, actor, category, target, content_hash)"""
        )
        if not Repository._migration_records_are_valid(connection):
            raise RepositoryDataError("DATABASE_CORRUPT")

    @staticmethod
    def _load_and_validate_v1(
        connection: sqlite3.Connection,
        migration_time: datetime,
    ) -> _MigrationV1State:
        try:
            cases = {}
            for row in connection.execute("SELECT * FROM cases ORDER BY id").fetchall():
                record = CaseRecord(
                    id=row["id"], source=row["source"], status=row["status"],
                    analysis_status=row["analysis_status"],
                    base_urgency=row["base_urgency"], age=row["age"],
                    sex=row["sex"], chief_complaint=row["chief_complaint"],
                    raw_case_text=row["raw_case_text"],
                    redacted_case_text=row["redacted_case_text"],
                    redaction_count=row["redaction_count"],
                    claimed_by=row["claimed_by"], current_job_id=None,
                    revision=row["revision"],
                    created_at=_parse_time(row["created_at"]),
                    updated_at=_parse_time(row["updated_at"]),
                )
                if record.id != row["id"]:
                    raise RepositoryDataError("DATABASE_CORRUPT")
                cases[record.id] = record
            jobs = {}
            for row in connection.execute(
                "SELECT * FROM analysis_jobs ORDER BY id"
            ).fetchall():
                record = _LegacyJobRecord(
                    id=row["id"], case_id=row["case_id"],
                    status=row["status"], stage=row["stage"],
                    progress=row["progress"],
                    attempt_count=row["attempt_count"],
                    max_attempts=row["max_attempts"],
                    claimed_by=row["claimed_by"], error=row["error"],
                    created_at=_parse_time(row["created_at"]),
                    updated_at=_parse_time(row["updated_at"]),
                )
                if record.id != row["id"] or record.case_id != row["case_id"]:
                    raise RepositoryDataError("DATABASE_CORRUPT")
                jobs[record.id] = record
            feedback: dict[str, _LegacyFeedbackRecord] = {}
            feedback_payload: dict[str, tuple[str, str, str, str]] = {}
            for row in connection.execute("SELECT * FROM feedback ORDER BY id").fetchall():
                if (
                    type(row["feedback_type"]) is not str
                    or not row["feedback_type"]
                    or len(row["feedback_type"]) > 100
                    or type(row["comment"]) is not str
                    or len(row["comment"]) > 2_000
                    or type(row["actor"]) is not str
                    or not _is_audit_token(row["actor"])
                ):
                    raise RepositoryDataError("DATABASE_CORRUPT")
                record = _LegacyFeedbackRecord(
                    id=row["id"], case_id=row["case_id"],
                    feedback_type=row["feedback_type"], comment=row["comment"],
                    actor=row["actor"], created_at=_parse_time(row["created_at"]),
                )
                if record.id != row["id"] or record.case_id != row["case_id"]:
                    raise RepositoryDataError("DATABASE_CORRUPT")
                feedback[record.id] = record
                feedback_payload[record.id] = (
                    row["feedback_type"], row["comment"], row["actor"], row["case_id"],
                )
            analyses: dict[str, tuple[str, AnalysisResult, datetime]] = {}
            for row in connection.execute("SELECT * FROM analyses ORDER BY case_id").fetchall():
                result = AnalysisResult.model_validate_json(row["result_json"])
                case_id = row["case_id"]
                job_id = row["job_id"]
                if type(case_id) is not str or type(job_id) is not str:
                    raise RepositoryDataError("DATABASE_CORRUPT")
                analyses[case_id] = (
                    job_id,
                    result,
                    _parse_time(row["created_at"]),
                )
            consultations = {}
            for row in connection.execute(
                "SELECT * FROM consultations ORDER BY case_id"
            ).fetchall():
                record = Repository._legacy_consultation_record(row)
                if record.case_id != row["case_id"]:
                    raise RepositoryDataError("DATABASE_CORRUPT")
                consultations[record.case_id] = record
            revision_rows = connection.execute(
                "SELECT * FROM revisions ORDER BY created_at, id"
            ).fetchall()
            revisions = tuple(
                Repository._legacy_revision_record(row) for row in revision_rows
            )
            if any(
                record.id != row["id"] or record.case_id != row["case_id"]
                for record, row in zip(revisions, revision_rows, strict=True)
            ):
                raise RepositoryDataError("DATABASE_CORRUPT")
        except (
            KeyError, IndexError, TypeError, ValidationError, RepositoryDataError,
        ):
            raise RepositoryDataError("DATABASE_CORRUPT")
        state = _MigrationV1State(
            cases=cases,
            jobs=jobs,
            analyses=analyses,
            consultations=consultations,
            revisions=revisions,
            feedback=feedback,
            feedback_payload=feedback_payload,
        )
        if not Repository._v1_relationships_are_valid(state):
            raise RepositoryDataError("DATABASE_CORRUPT")
        Repository._validate_and_purge_v1_idempotency(
            connection,
            state,
            migration_time,
        )
        return state

    @staticmethod
    def _v1_relationships_are_valid(state: _MigrationV1State) -> bool:
        jobs_by_case: dict[str, list[_LegacyJobRecord]] = {
            case_id: [] for case_id in state.cases
        }
        for job in state.jobs.values():
            if job.case_id not in jobs_by_case:
                return False
            jobs_by_case[job.case_id].append(job)
        for record in state.feedback.values():
            if record.case_id not in state.cases:
                return False
        for case_id, (job_id, result, _) in state.analyses.items():
            job = state.jobs.get(job_id)
            if (
                case_id not in state.cases
                or result.case_id != case_id
                or job is None
                or job.case_id != case_id
                or job.status != "succeeded"
            ):
                return False
        for consultation in state.consultations.values():
            if consultation.case_id not in state.cases:
                return False
            if (
                not _is_audit_token(consultation.doctor_id)
                or consultation.completed_at is not None
                and consultation.completed_at > consultation.saved_at
            ):
                return False
        succeeded_statuses = {
            "waiting", "needs_clinician_review", "in_consultation", "completed"
        }
        for case_id, case in state.cases.items():
            if case.claimed_by is not None and not _is_audit_token(case.claimed_by):
                return False
            jobs = jobs_by_case[case_id]
            active = [job for job in jobs if job.status in {"queued", "running"}]
            analysis = state.analyses.get(case_id)
            consultation = state.consultations.get(case_id)
            if case.status == "draft" and case.analysis_status == "not_started":
                valid = (
                    not jobs and analysis is None and consultation is None
                    and case.claimed_by is None
                )
            elif case.status == "analyzing" and case.analysis_status in {
                "queued", "running"
            }:
                expected_active = (
                    "running" if case.analysis_status == "running" else "queued"
                )
                valid = (
                    any(job.status == expected_active for job in active)
                    and (
                        case.analysis_status == "running"
                        or all(job.status == "queued" for job in active)
                    )
                    and analysis is None and consultation is None
                    and case.claimed_by is None
                )
            elif case.status == "analysis_failed" and case.analysis_status in {
                "failed", "cancelled"
            }:
                terminal_status = (
                    "cancelled" if case.analysis_status == "cancelled" else "failed"
                )
                valid = (
                    any(job.status == terminal_status for job in jobs)
                    and not active and analysis is None and consultation is None
                    and case.claimed_by is None
                )
            elif (
                case.status in succeeded_statuses
                and case.analysis_status == "succeeded"
            ):
                valid = analysis is not None and not active
                if case.status in {"waiting", "needs_clinician_review"}:
                    valid = (
                        valid and consultation is None and case.claimed_by is None
                    )
                elif case.status == "in_consultation":
                    valid = (
                        valid and consultation is not None
                        and consultation.doctor_id == case.claimed_by
                        and consultation.completed_at is None
                    )
                else:
                    valid = (
                        valid and consultation is not None
                        and consultation.doctor_id == case.claimed_by
                        and consultation.completed_at is not None
                    )
            else:
                valid = False
            if not valid:
                return False
        for revision in state.revisions:
            case = state.cases.get(revision.case_id)
            consultation = state.consultations.get(revision.case_id)
            if (
                case is None
                or case.status != "completed"
                or consultation is None
                or consultation.completed_at is None
                or not _is_audit_token(revision.actor)
                or revision.actor != consultation.doctor_id
                or revision.actor != case.claimed_by
                or revision.created_at < consultation.completed_at
                or revision.created_at > consultation.saved_at
            ):
                return False
        return True

    @staticmethod
    def _validate_and_purge_v1_idempotency(
        connection: sqlite3.Connection,
        state: _MigrationV1State,
        migration_time: datetime,
    ) -> None:
        operation_types = {
            "create_case": "case",
            "save_answers": "case",
            "submit": "job",
            "retry_analysis": "job",
            "start_consultation": "case",
            "save_consultation": "case",
            "complete_consultation": "case",
            "revise": "revision",
            "feedback": "feedback",
        }
        patient_operations = {
            "create_case", "save_answers", "submit", "retry_analysis"
        }
        revisions_by_id = {record.id: record for record in state.revisions}
        rows = connection.execute(
            """SELECT actor, operation, resource_id, idempotency_key,
                      payload_hash, response_type, response_ref,
                      response_revision, created_at, expires_at
               FROM idempotency_records
               ORDER BY actor, operation, resource_id, idempotency_key"""
        ).fetchall()
        for row in rows:
            try:
                created_at = _parse_time(row["created_at"])
                expires_at = _parse_time(row["expires_at"])
            except RepositoryDataError:
                raise RepositoryDataError("DATABASE_CORRUPT")
            if expires_at < migration_time:
                connection.execute(
                    """DELETE FROM idempotency_records
                       WHERE actor = ? AND operation = ? AND resource_id = ?
                         AND idempotency_key = ?""",
                    (
                        row["actor"], row["operation"], row["resource_id"],
                        row["idempotency_key"],
                    ),
                )
                continue
            if (
                not created_at <= migration_time <= expires_at
                or expires_at - created_at != timedelta(hours=24)
            ):
                raise RepositoryDataError("DATABASE_CORRUPT")
            actor = row["actor"]
            operation = row["operation"]
            resource_id = row["resource_id"]
            key = row["idempotency_key"]
            payload_hash = row["payload_hash"]
            response_type = row["response_type"]
            response_ref = row["response_ref"]
            response_revision = row["response_revision"]
            if (
                type(actor) is not str
                or not _is_audit_token(actor)
                or type(operation) is not str
                or operation not in operation_types
                or type(resource_id) is not str
                or type(key) is not str
                or not key
                or len(key) > 200
                or type(payload_hash) is not str
                or re.fullmatch(r"[0-9a-f]{64}", payload_hash) is None
                or response_type != operation_types[operation]
                or type(response_ref) is not str
                or type(response_revision) is not int
                or response_revision < 0
            ):
                raise RepositoryDataError("DATABASE_CORRUPT")
            if operation == "create_case":
                if actor != "patient" or resource_id != "new":
                    raise RepositoryDataError("DATABASE_CORRUPT")
                case = state.cases.get(response_ref)
            else:
                case = state.cases.get(resource_id)
                if case is None:
                    raise RepositoryDataError("DATABASE_CORRUPT")
                if operation in patient_operations and actor != "patient":
                    raise RepositoryDataError("DATABASE_CORRUPT")
                if operation in {
                    "save_answers", "start_consultation",
                    "save_consultation", "complete_consultation",
                } and response_ref != resource_id:
                    raise RepositoryDataError("DATABASE_CORRUPT")
                if operation in {"submit", "retry_analysis"}:
                    job = state.jobs.get(response_ref)
                    if job is None or job.case_id != resource_id:
                        raise RepositoryDataError("DATABASE_CORRUPT")
                elif operation in {
                    "start_consultation", "save_consultation",
                    "complete_consultation",
                }:
                    consultation = state.consultations.get(resource_id)
                    if consultation is None or consultation.doctor_id != actor:
                        raise RepositoryDataError("DATABASE_CORRUPT")
                elif operation == "revise":
                    revision = revisions_by_id.get(response_ref)
                    if (
                        revision is None
                        or revision.case_id != resource_id
                        or revision.actor != actor
                    ):
                        raise RepositoryDataError("DATABASE_CORRUPT")
                elif operation == "feedback":
                    feedback = state.feedback.get(response_ref)
                    if (
                        feedback is None
                        or feedback.case_id != resource_id
                        or feedback.actor != actor
                        or response_revision < 1
                    ):
                        raise RepositoryDataError("DATABASE_CORRUPT")
                    legacy_type, comment, _, _ = state.feedback_payload[response_ref]
                    canonical = json.dumps(
                        {
                            "feedback_type": legacy_type,
                            "comment": comment,
                            "expected_revision": response_revision - 1,
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                        allow_nan=False,
                    ).encode("utf-8")
                    expected_hash = hashlib.sha256(canonical).hexdigest()
                    if not hmac.compare_digest(payload_hash, expected_hash):
                        raise RepositoryDataError("DATABASE_CORRUPT")
            if case is None or response_revision > case.revision:
                raise RepositoryDataError("DATABASE_CORRUPT")

    @staticmethod
    def _migration_records_are_valid(connection: sqlite3.Connection) -> bool:
        try:
            jobs = {
                record.id: record
                for record in (
                    Repository._job_record(row)
                    for row in connection.execute(
                        "SELECT * FROM analysis_jobs ORDER BY id"
                    ).fetchall()
                )
            }
            cases = {
                record.id: record
                for record in (
                    Repository._case_record(row)
                    for row in connection.execute(
                        "SELECT * FROM cases ORDER BY id"
                    ).fetchall()
                )
            }
            feedback = [
                Repository._feedback_record(row)
                for row in connection.execute(
                    "SELECT * FROM feedback ORDER BY id"
                ).fetchall()
            ]
            analyses: dict[str, tuple[str, AnalysisResult, datetime]] = {}
            for row in connection.execute(
                "SELECT * FROM analyses ORDER BY case_id"
            ).fetchall():
                result = AnalysisResult.model_validate_json(row["result_json"])
                case_id = row["case_id"]
                job_id = row["job_id"]
                if type(case_id) is not str or type(job_id) is not str:
                    return False
                analyses[case_id] = (
                    job_id,
                    result,
                    _parse_time(row["created_at"]),
                )
            consultations = {}
            for row in connection.execute(
                "SELECT * FROM consultations ORDER BY case_id"
            ).fetchall():
                record = Repository._consultation_record(row)
                consultations[record.case_id] = record
            revisions = [
                Repository._revision_record(row)
                for row in connection.execute(
                    "SELECT * FROM revisions ORDER BY created_at, id"
                ).fetchall()
            ]
        except (
            KeyError, TypeError, ValidationError, RepositoryDataError,
        ):
            return False
        jobs_by_case: dict[str, list[JobRecord]] = {
            case_id: [] for case_id in cases
        }
        for job in jobs.values():
            if job.case_id not in jobs_by_case:
                return False
            jobs_by_case[job.case_id].append(job)
        if any(
            record.case_id not in cases
            or record.content_hash
            != hashlib.sha256(record.comment.strip().encode("utf-8")).hexdigest()
            for record in feedback
        ):
            return False
        for case_id, (job_id, result, _) in analyses.items():
            job = jobs.get(job_id)
            if (
                case_id not in cases
                or result.case_id != case_id
                or job is None
                or job.case_id != case_id
                or job.status != "succeeded"
            ):
                return False
        for consultation in consultations.values():
            if consultation.case_id not in cases:
                return False
            if (
                consultation.completed_at is not None
                and consultation.completed_at > consultation.saved_at
            ):
                return False
        succeeded_case_statuses = {
            "waiting", "needs_clinician_review", "in_consultation", "completed"
        }
        for case_id, case in cases.items():
            case_jobs = jobs_by_case[case_id]
            analysis = analyses.get(case_id)
            consultation = consultations.get(case_id)
            if case.status == "draft" and case.analysis_status == "not_started":
                if (
                    case.current_job_id is not None
                    or case_jobs
                    or analysis is not None
                    or consultation is not None
                    or case.claimed_by is not None
                ):
                    return False
                continue
            if case.current_job_id is None:
                return False
            current = jobs.get(case.current_job_id)
            if current is None or current.case_id != case.id:
                return False
            if case.status == "analyzing" and case.analysis_status == "queued":
                if (
                    current.status != "queued"
                    or analysis is not None
                    or consultation is not None
                    or case.claimed_by is not None
                ):
                    return False
            elif case.status == "analysis_failed" and case.analysis_status == "failed":
                if (
                    current.status != "failed"
                    or analysis is not None
                    or consultation is not None
                    or case.claimed_by is not None
                ):
                    return False
            elif (
                case.status == "analysis_failed"
                and case.analysis_status == "cancelled"
            ):
                if (
                    current.status != "cancelled"
                    or analysis is not None
                    or consultation is not None
                    or case.claimed_by is not None
                ):
                    return False
            elif (
                case.status in succeeded_case_statuses
                and case.analysis_status == "succeeded"
            ):
                if (
                    current.status != "succeeded"
                    or analysis is None
                    or analysis[0] != current.id
                    or analysis[1].case_id != case.id
                ):
                    return False
                if case.status in {"waiting", "needs_clinician_review"}:
                    if consultation is not None or case.claimed_by is not None:
                        return False
                elif case.status == "in_consultation":
                    if (
                        consultation is None
                        or consultation.doctor_id != case.claimed_by
                        or consultation.completed_at is not None
                    ):
                        return False
                elif (
                    consultation is None
                    or consultation.doctor_id != case.claimed_by
                    or consultation.completed_at is None
                ):
                    return False
            else:
                return False
            if any(
                job.status in {"queued", "running"} and job.id != current.id
                for job in case_jobs
            ):
                return False
        for revision in revisions:
            case = cases.get(revision.case_id)
            consultation = consultations.get(revision.case_id)
            if (
                case is None
                or case.status != "completed"
                or consultation is None
                or consultation.completed_at is None
                or revision.actor != consultation.doctor_id
                or revision.actor != case.claimed_by
                or revision.created_at < consultation.completed_at
                or revision.created_at > consultation.saved_at
            ):
                return False
        return True

    @staticmethod
    def _schema_is_valid(
        connection: sqlite3.Connection,
        *,
        version: int = SCHEMA_VERSION,
    ) -> bool:
        definitions = (
            _V2_REQUIRED_INDEX_DEFINITIONS
            if version == 2
            else _V3_REQUIRED_INDEX_DEFINITIONS
            if version == 3
            else _V5_REQUIRED_INDEX_DEFINITIONS
            if version == 5
            else _V6_REQUIRED_INDEX_DEFINITIONS
            if version == 6
            else _REQUIRED_INDEX_DEFINITIONS
        )
        quick = connection.execute("PRAGMA quick_check").fetchone()
        return (
            quick is not None
            and str(quick[0]).lower() == "ok"
            and connection.execute("PRAGMA foreign_key_check").fetchone() is None
            and Repository._schema_contract(connection)
            == Repository._expected_schema_contract(version)
            and Repository._indexes_match(
                connection,
                definitions,
            )
        )

    def create_patient_account(
        self,
        *,
        username: str,
        username_normalized: str,
        password_hash: str,
        display_name: str,
        phone: str,
        birth_date: str | None,
        sex: Sex,
        emergency_contact_name: str | None,
        emergency_contact_phone: str | None,
        connection: sqlite3.Connection | None = None,
    ) -> tuple[AccountRecord, PatientProfileRecord]:
        if connection is None:
            with self.transaction() as owned:
                return self.create_patient_account(
                    username=username,
                    username_normalized=username_normalized,
                    password_hash=password_hash,
                    display_name=display_name,
                    phone=phone,
                    birth_date=birth_date,
                    sex=sex,
                    emergency_contact_name=emergency_contact_name,
                    emergency_contact_phone=emergency_contact_phone,
                    connection=owned,
                )
        timestamp = _now()
        account = AccountRecord(
            id=str(uuid4()), role="patient", username=username,
            username_normalized=username_normalized, password_hash=password_hash,
            status="active", failed_login_count=0, locked_until=None,
            created_at=timestamp, updated_at=timestamp,
            password_changed_at=timestamp,
        )
        profile = PatientProfileRecord(
            account_id=account.id, display_name=display_name, phone=phone,
            birth_date=birth_date, sex=sex,
            emergency_contact_name=emergency_contact_name,
            emergency_contact_phone=emergency_contact_phone,
            created_at=timestamp, updated_at=timestamp,
        )
        self._insert_account(connection, account)
        connection.execute(
            """INSERT INTO patient_profiles(
                account_id, display_name, phone, birth_date, sex,
                emergency_contact_name, emergency_contact_phone,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                profile.account_id, profile.display_name, profile.phone,
                profile.birth_date, profile.sex, profile.emergency_contact_name,
                profile.emergency_contact_phone, _iso(profile.created_at),
                _iso(profile.updated_at),
            ),
        )
        return account, profile

    def create_doctor_account(
        self,
        *,
        username: str,
        username_normalized: str,
        password_hash: str,
        display_name: str,
        phone: str,
        license_number: str,
        department_code: str,
        title: str,
        specialties: tuple[str, ...],
        bio: str,
        verification_status: DoctorVerificationStatus = "pending",
        accepting_cases: bool = False,
        max_active_cases: int = 8,
        connection: sqlite3.Connection | None = None,
    ) -> tuple[AccountRecord, DoctorProfileRecord]:
        if connection is None:
            with self.transaction() as owned:
                return self.create_doctor_account(
                    username=username,
                    username_normalized=username_normalized,
                    password_hash=password_hash,
                    display_name=display_name,
                    phone=phone,
                    license_number=license_number,
                    department_code=department_code,
                    title=title,
                    specialties=specialties,
                    bio=bio,
                    verification_status=verification_status,
                    accepting_cases=accepting_cases,
                    max_active_cases=max_active_cases,
                    connection=owned,
                )
        timestamp = _now()
        account = AccountRecord(
            id=str(uuid4()), role="doctor", username=username,
            username_normalized=username_normalized, password_hash=password_hash,
            status="active", failed_login_count=0, locked_until=None,
            created_at=timestamp, updated_at=timestamp,
            password_changed_at=timestamp,
        )
        profile = DoctorProfileRecord(
            account_id=account.id, display_name=display_name, phone=phone,
            license_number=license_number, department_code=department_code,
            title=title, specialties=specialties, bio=bio,
            verification_status=verification_status,
            accepting_cases=accepting_cases,
            max_active_cases=max_active_cases, last_assigned_at=None,
            created_at=timestamp, updated_at=timestamp,
        )
        self._insert_account(connection, account)
        connection.execute(
            """INSERT INTO doctor_profiles(
                account_id, display_name, phone, license_number, department_code,
                title, specialties_json, bio, verification_status,
                accepting_cases, max_active_cases, last_assigned_at,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                profile.account_id, profile.display_name, profile.phone,
                profile.license_number, profile.department_code, profile.title,
                json.dumps(profile.specialties, ensure_ascii=False), profile.bio,
                profile.verification_status, int(profile.accepting_cases),
                profile.max_active_cases, None, _iso(profile.created_at),
                _iso(profile.updated_at),
            ),
        )
        return account, profile

    @staticmethod
    def _insert_account(
        connection: sqlite3.Connection,
        account: AccountRecord,
    ) -> None:
        connection.execute(
            """INSERT INTO accounts(
                id, role, username, username_normalized, password_hash, status,
                failed_login_count, locked_until, created_at, updated_at,
                password_changed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                account.id, account.role, account.username,
                account.username_normalized, account.password_hash,
                account.status, account.failed_login_count, None,
                _iso(account.created_at), _iso(account.updated_at),
                _iso(account.password_changed_at),
            ),
        )

    def get_account(
        self,
        account_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> AccountRecord | None:
        if connection is None:
            with self.connect() as owned:
                return self.get_account(account_id, connection=owned)
        row = connection.execute(
            "SELECT * FROM accounts WHERE id = ?", (account_id,),
        ).fetchone()
        return None if row is None else self._account_record(row)

    def find_account_by_username(
        self,
        username_normalized: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> AccountRecord | None:
        if connection is None:
            with self.connect() as owned:
                return self.find_account_by_username(
                    username_normalized, connection=owned,
                )
        row = connection.execute(
            "SELECT * FROM accounts WHERE username_normalized = ?",
            (username_normalized,),
        ).fetchone()
        return None if row is None else self._account_record(row)

    def get_patient_profile(
        self,
        account_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> PatientProfileRecord | None:
        if connection is None:
            with self.connect() as owned:
                return self.get_patient_profile(account_id, connection=owned)
        row = connection.execute(
            "SELECT * FROM patient_profiles WHERE account_id = ?", (account_id,),
        ).fetchone()
        return None if row is None else self._patient_profile_record(row)

    def get_case_owner_profile(
        self,
        case_id: str,
        *,
        connection: sqlite3.Connection,
    ) -> PatientProfileRecord | None:
        """Return only the formal patient profile joined to one owned case."""

        row = connection.execute(
            """SELECT profile.* FROM case_ownership AS ownership
               JOIN patient_profiles AS profile
                 ON profile.account_id = ownership.patient_id
               WHERE ownership.case_id = ?""",
            (case_id,),
        ).fetchone()
        return None if row is None else self._patient_profile_record(row)

    def get_doctor_profile(
        self,
        account_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> DoctorProfileRecord | None:
        if connection is None:
            with self.connect() as owned:
                return self.get_doctor_profile(account_id, connection=owned)
        row = connection.execute(
            "SELECT * FROM doctor_profiles WHERE account_id = ?", (account_id,),
        ).fetchone()
        return None if row is None else self._doctor_profile_record(row)

    def update_patient_profile(
        self,
        account_id: str,
        *,
        display_name: str,
        phone: str,
        birth_date: str | None,
        sex: Sex,
        emergency_contact_name: str | None,
        emergency_contact_phone: str | None,
        connection: sqlite3.Connection | None = None,
    ) -> PatientProfileRecord:
        if connection is None:
            with self.transaction() as owned:
                return self.update_patient_profile(
                    account_id, display_name=display_name, phone=phone,
                    birth_date=birth_date, sex=sex,
                    emergency_contact_name=emergency_contact_name,
                    emergency_contact_phone=emergency_contact_phone,
                    connection=owned,
                )
        timestamp = _now()
        changed = connection.execute(
            """UPDATE patient_profiles SET display_name = ?, phone = ?,
               birth_date = ?, sex = ?, emergency_contact_name = ?,
               emergency_contact_phone = ?, updated_at = ? WHERE account_id = ?""",
            (
                display_name, phone, birth_date, sex, emergency_contact_name,
                emergency_contact_phone, _iso(timestamp), account_id,
            ),
        ).rowcount
        if changed != 1:
            raise RepositoryStateError("PATIENT_ACCOUNT_INVALID")
        profile = self.get_patient_profile(account_id, connection=connection)
        assert profile is not None
        return profile

    def update_doctor_profile(
        self,
        account_id: str,
        *,
        display_name: str,
        phone: str,
        title: str,
        specialties: tuple[str, ...],
        bio: str,
        accepting_cases: bool,
        max_active_cases: int,
        connection: sqlite3.Connection | None = None,
    ) -> DoctorProfileRecord:
        if connection is None:
            with self.transaction() as owned:
                return self.update_doctor_profile(
                    account_id, display_name=display_name, phone=phone,
                    title=title, specialties=specialties, bio=bio,
                    accepting_cases=accepting_cases,
                    max_active_cases=max_active_cases, connection=owned,
                )
        # Validate the complete next state before persisting it.
        current = self.get_doctor_profile(account_id, connection=connection)
        if current is None:
            raise RepositoryStateError("DOCTOR_ACCOUNT_INVALID")
        timestamp = _now()
        validated = DoctorProfileRecord(
            **current.model_dump(exclude={
                "display_name", "phone", "title", "specialties", "bio",
                "accepting_cases", "max_active_cases", "updated_at",
            }),
            display_name=display_name, phone=phone, title=title,
            specialties=specialties, bio=bio, accepting_cases=accepting_cases,
            max_active_cases=max_active_cases, updated_at=timestamp,
        )
        connection.execute(
            """UPDATE doctor_profiles SET display_name = ?, phone = ?, title = ?,
               specialties_json = ?, bio = ?, accepting_cases = ?,
               max_active_cases = ?, updated_at = ? WHERE account_id = ?""",
            (
                validated.display_name, validated.phone, validated.title,
                json.dumps(validated.specialties, ensure_ascii=False), validated.bio,
                int(validated.accepting_cases), validated.max_active_cases,
                _iso(validated.updated_at), account_id,
            ),
        )
        return validated

    def review_doctor_account(
        self,
        account_id: str,
        *,
        verification_status: DoctorVerificationStatus,
        connection: sqlite3.Connection | None = None,
    ) -> DoctorProfileRecord:
        """Apply a hospital-side doctor review decision and disable rejected access."""

        if connection is None:
            with self.transaction() as owned:
                return self.review_doctor_account(
                    account_id, verification_status=verification_status,
                    connection=owned,
                )
        if verification_status not in {"pending", "approved", "rejected"}:
            raise ValueError("invalid doctor verification status")
        current = self.get_doctor_profile(account_id, connection=connection)
        if current is None:
            raise RepositoryStateError("DOCTOR_ACCOUNT_INVALID")
        timestamp = _now()
        accepting_cases = (
            current.accepting_cases if verification_status == "approved" else False
        )
        connection.execute(
            """UPDATE doctor_profiles SET verification_status = ?,
               accepting_cases = ?, updated_at = ? WHERE account_id = ?""",
            (
                verification_status, int(accepting_cases), _iso(timestamp),
                account_id,
            ),
        )
        reviewed = self.get_doctor_profile(account_id, connection=connection)
        assert reviewed is not None
        self._insert_audit(
            connection, actor="hospital-admin", action="doctor_reviewed",
            resource_type="doctor_account", resource_id=account_id, revision=0,
        )
        return reviewed

    def update_account_password(
        self,
        account_id: str,
        *,
        password_hash: str,
        connection: sqlite3.Connection | None = None,
    ) -> AccountRecord:
        if connection is None:
            with self.transaction() as owned:
                return self.update_account_password(
                    account_id, password_hash=password_hash, connection=owned,
                )
        timestamp = _now()
        changed = connection.execute(
            """UPDATE accounts SET password_hash = ?, password_changed_at = ?,
               updated_at = ?, failed_login_count = 0, locked_until = NULL
               WHERE id = ?""",
            (password_hash, _iso(timestamp), _iso(timestamp), account_id),
        ).rowcount
        if changed != 1:
            raise RepositoryStateError("ACCOUNT_NOT_FOUND")
        account = self.get_account(account_id, connection=connection)
        assert account is not None
        return account

    def create_account_session(
        self,
        *,
        account_id: str,
        role: AccountRole,
        token_hash: str,
        csrf_hash: str | None,
        channel: SessionChannel,
        expires_at: datetime,
        created_at: datetime | None = None,
        connection: sqlite3.Connection | None = None,
    ) -> AccountSessionRecord:
        if connection is None:
            with self.transaction() as owned:
                return self.create_account_session(
                    account_id=account_id, role=role, token_hash=token_hash,
                    csrf_hash=csrf_hash, channel=channel, expires_at=expires_at,
                    created_at=created_at, connection=owned,
                )
        account = self.get_account(account_id, connection=connection)
        if account is None or account.role != role:
            raise RepositoryStateError("ACCOUNT_ROLE_MISMATCH")
        timestamp = _now() if created_at is None else _aware_utc(created_at)
        record = AccountSessionRecord(
            id=str(uuid4()), account_id=account_id, role=role,
            token_hash=_validate_session_digest(token_hash),
            csrf_hash=None if csrf_hash is None else _validate_session_digest(csrf_hash),
            channel=channel, expires_at=expires_at, revoked_at=None,
            created_at=timestamp, last_seen_at=timestamp,
        )
        connection.execute(
            """INSERT INTO account_sessions(
                id, account_id, role, token_hash, csrf_hash, channel, expires_at,
                revoked_at, created_at, last_seen_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                record.id, record.account_id, record.role, record.token_hash,
                record.csrf_hash, record.channel, _iso(record.expires_at), None,
                _iso(record.created_at), _iso(record.last_seen_at),
            ),
        )
        return record

    def get_account_session(
        self,
        session_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> AccountSessionRecord | None:
        if connection is None:
            with self.connect() as owned:
                return self.get_account_session(session_id, connection=owned)
        row = connection.execute(
            "SELECT * FROM account_sessions WHERE id = ?", (session_id,),
        ).fetchone()
        return None if row is None else self._account_session_record(row)

    def find_account_session_by_token_hash(
        self,
        token_hash: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> AccountSessionRecord | None:
        digest = _validate_session_digest(token_hash)
        if connection is None:
            with self.connect() as owned:
                return self.find_account_session_by_token_hash(digest, connection=owned)
        row = connection.execute(
            "SELECT * FROM account_sessions WHERE token_hash = ?", (digest,),
        ).fetchone()
        return None if row is None else self._account_session_record(row)

    def revoke_account_session(
        self,
        session_id: str,
        *,
        revoked_at: datetime | None = None,
        connection: sqlite3.Connection | None = None,
    ) -> AccountSessionRecord | None:
        if connection is None:
            with self.transaction() as owned:
                return self.revoke_account_session(
                    session_id, revoked_at=revoked_at, connection=owned,
                )
        record = self.get_account_session(session_id, connection=connection)
        if record is None or record.revoked_at is not None:
            return record
        timestamp = max(
            _now() if revoked_at is None else _aware_utc(revoked_at),
            record.last_seen_at,
        )
        connection.execute(
            "UPDATE account_sessions SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
            (_iso(timestamp), session_id),
        )
        return self.get_account_session(session_id, connection=connection)

    def touch_account_session(
        self,
        session_id: str,
        *,
        seen_at: datetime | None = None,
        connection: sqlite3.Connection | None = None,
    ) -> AccountSessionRecord | None:
        if connection is None:
            with self.transaction() as owned:
                return self.touch_account_session(
                    session_id, seen_at=seen_at, connection=owned,
                )
        record = self.get_account_session(session_id, connection=connection)
        timestamp = _now() if seen_at is None else _aware_utc(seen_at)
        if record is None or record.revoked_at is not None or record.expires_at <= timestamp:
            return None
        effective = max(timestamp, record.last_seen_at)
        changed = connection.execute(
            """UPDATE account_sessions SET last_seen_at = ?
               WHERE id = ? AND revoked_at IS NULL AND expires_at > ?""",
            (_iso(effective), session_id, _iso(timestamp)),
        ).rowcount
        return None if changed != 1 else self.get_account_session(
            session_id, connection=connection,
        )

    def create_case_for_patient(
        self,
        *,
        patient_id: str,
        source: Literal["web", "mini"],
        connection: sqlite3.Connection | None = None,
    ) -> CaseRecord:
        if connection is None:
            with self.transaction() as owned:
                return self.create_case_for_patient(
                    patient_id=patient_id, source=source, connection=owned,
                )
        account = self.get_account(patient_id, connection=connection)
        if account is None or account.role != "patient" or account.status != "active":
            raise RepositoryStateError("PATIENT_ACCOUNT_INVALID")
        case = self.create_case(source=source, connection=connection)
        connection.execute(
            "INSERT INTO case_ownership(case_id, patient_id, created_at) VALUES (?, ?, ?)",
            (case.id, patient_id, _iso(case.created_at)),
        )
        return case

    def patient_owns_case(
        self,
        patient_id: str,
        case_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> bool:
        if connection is None:
            with self.connect() as owned:
                return self.patient_owns_case(patient_id, case_id, connection=owned)
        return connection.execute(
            "SELECT 1 FROM case_ownership WHERE patient_id = ? AND case_id = ?",
            (patient_id, case_id),
        ).fetchone() is not None

    def list_cases_for_patient(
        self,
        patient_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> tuple[CaseRecord, ...]:
        if connection is None:
            with self.connect() as owned:
                return self.list_cases_for_patient(patient_id, connection=owned)
        rows = connection.execute(
            """SELECT c.* FROM cases AS c
               JOIN case_ownership AS o ON o.case_id = c.id
               WHERE o.patient_id = ?
               ORDER BY c.created_at DESC, c.id DESC""",
            (patient_id,),
        ).fetchall()
        return tuple(self._case_record(row) for row in rows)

    def insert_patient_appointment(
        self,
        *,
        case_id: str,
        patient_account_id: str,
        doctor_code: str,
        doctor_name_snapshot: str,
        department_code: str,
        department_name_snapshot: str,
        starts_at: datetime,
        ends_at: datetime,
        created_at: datetime,
        connection: sqlite3.Connection | None = None,
    ) -> PatientAppointmentInsertResult:
        """Insert one public booking and classify uniqueness using stored facts."""

        if connection is None:
            with self.appointment_mutation() as owned:
                return self.insert_patient_appointment(
                    case_id=case_id,
                    patient_account_id=patient_account_id,
                    doctor_code=doctor_code,
                    doctor_name_snapshot=doctor_name_snapshot,
                    department_code=department_code,
                    department_name_snapshot=department_name_snapshot,
                    starts_at=starts_at,
                    ends_at=ends_at,
                    created_at=created_at,
                    connection=owned,
                )
        record = PatientAppointmentRecord(
            id=str(uuid4()),
            case_id=case_id,
            patient_account_id=patient_account_id,
            doctor_code=doctor_code,
            doctor_name_snapshot=doctor_name_snapshot,
            department_code=department_code,
            department_name_snapshot=department_name_snapshot,
            starts_at=starts_at,
            ends_at=ends_at,
            created_at=created_at,
        )
        try:
            connection.execute(
                """INSERT INTO patient_appointments(
                    id, case_id, patient_account_id, doctor_code,
                    doctor_name_snapshot, department_code,
                    department_name_snapshot, starts_at, ends_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    record.id,
                    record.case_id,
                    record.patient_account_id,
                    record.doctor_code,
                    record.doctor_name_snapshot,
                    record.department_code,
                    record.department_name_snapshot,
                    _iso(record.starts_at),
                    _iso(record.ends_at),
                    _iso(record.created_at),
                ),
            )
        except sqlite3.IntegrityError:
            existing_case = self.get_patient_appointment_by_case(
                case_id,
                connection=connection,
            )
            if existing_case is not None:
                outcome: PatientAppointmentInsertOutcome = (
                    "same_intent"
                    if existing_case.doctor_code == record.doctor_code
                    and existing_case.starts_at == record.starts_at
                    else "case_conflict"
                )
                return PatientAppointmentInsertResult(
                    outcome=outcome,
                    appointment=existing_case,
                )
            existing_slot = self.get_patient_appointment_by_slot(
                doctor_code=record.doctor_code,
                starts_at=record.starts_at,
                connection=connection,
            )
            if existing_slot is not None:
                return PatientAppointmentInsertResult(
                    outcome="slot_conflict",
                    appointment=existing_slot,
                )
            raise RepositoryDataError("APPOINTMENT_INTEGRITY_ERROR") from None
        self._insert_audit(
            connection,
            actor=record.patient_account_id,
            action="appointment_created",
            resource_type="patient_appointment",
            resource_id=record.id,
            revision=0,
        )
        return PatientAppointmentInsertResult(
            outcome="created",
            appointment=record,
        )

    def get_patient_appointment(
        self,
        appointment_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> PatientAppointmentRecord | None:
        if connection is None:
            with self.connect() as owned:
                return self.get_patient_appointment(
                    appointment_id,
                    connection=owned,
                )
        row = connection.execute(
            "SELECT * FROM patient_appointments WHERE id = ?",
            (appointment_id,),
        ).fetchone()
        return None if row is None else self._patient_appointment_record(row)

    def get_patient_appointment_by_case(
        self,
        case_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> PatientAppointmentRecord | None:
        if connection is None:
            with self.connect() as owned:
                return self.get_patient_appointment_by_case(
                    case_id,
                    connection=owned,
                )
        row = connection.execute(
            "SELECT * FROM patient_appointments WHERE case_id = ?",
            (case_id,),
        ).fetchone()
        return None if row is None else self._patient_appointment_record(row)

    def get_patient_appointment_by_slot(
        self,
        *,
        doctor_code: str,
        starts_at: datetime,
        connection: sqlite3.Connection | None = None,
    ) -> PatientAppointmentRecord | None:
        if connection is None:
            with self.connect() as owned:
                return self.get_patient_appointment_by_slot(
                    doctor_code=doctor_code,
                    starts_at=starts_at,
                    connection=owned,
                )
        row = connection.execute(
            """SELECT * FROM patient_appointments
               WHERE doctor_code = ? AND starts_at = ?""",
            (doctor_code, _iso(_aware_utc(starts_at))),
        ).fetchone()
        return None if row is None else self._patient_appointment_record(row)

    def list_occupied_appointment_slots(
        self,
        *,
        starts_at: datetime,
        ends_at: datetime,
        connection: sqlite3.Connection | None = None,
    ) -> frozenset[tuple[str, datetime]]:
        start = _aware_utc(starts_at)
        end = _aware_utc(ends_at)
        if end <= start:
            raise ValueError("occupied-slot range end must follow start")
        if connection is None:
            with self.connect() as owned:
                return self.list_occupied_appointment_slots(
                    starts_at=start,
                    ends_at=end,
                    connection=owned,
                )
        rows = connection.execute(
            """SELECT doctor_code, starts_at FROM patient_appointments
               WHERE starts_at >= ? AND starts_at < ?
               ORDER BY doctor_code, starts_at""",
            (_iso(start), _iso(end)),
        ).fetchall()
        try:
            return frozenset(
                (str(row["doctor_code"]), _parse_time(row["starts_at"]))
                for row in rows
            )
        except (KeyError, TypeError, RepositoryDataError):
            raise RepositoryDataError("CORRUPT_RECORD") from None

    def get_patient_appointment_idempotency(
        self,
        *,
        patient_account_id: str,
        case_id: str,
        idempotency_key: str,
        as_of: datetime,
        connection: sqlite3.Connection,
    ) -> PatientAppointmentIdempotencyRecord | None:
        instant = _aware_utc(as_of)
        row = connection.execute(
            """SELECT actor, resource_id, idempotency_key, payload_hash,
                      response_type, response_ref, response_revision,
                      created_at, expires_at
               FROM idempotency_records
               WHERE actor = ? AND operation = 'create_appointment'
                 AND resource_id = ? AND idempotency_key = ?""",
            (patient_account_id, case_id, idempotency_key),
        ).fetchone()
        if row is None:
            return None
        record = self._patient_appointment_idempotency_record(row)
        if record.expires_at <= instant:
            connection.execute(
                """DELETE FROM idempotency_records
                   WHERE actor = ? AND operation = 'create_appointment'
                     AND resource_id = ? AND idempotency_key = ?""",
                (patient_account_id, case_id, idempotency_key),
            )
            return None
        return record

    def store_patient_appointment_idempotency(
        self,
        *,
        patient_account_id: str,
        case_id: str,
        idempotency_key: str,
        payload_hash: str,
        appointment_id: str,
        response_type: Literal[
            "patient_appointment_created",
            "patient_appointment_existing",
        ],
        created_at: datetime,
        expires_at: datetime,
        connection: sqlite3.Connection,
    ) -> PatientAppointmentIdempotencyRecord:
        record = PatientAppointmentIdempotencyRecord(
            patient_account_id=patient_account_id,
            case_id=case_id,
            idempotency_key=idempotency_key,
            payload_hash=payload_hash,
            response_type=response_type,
            appointment_id=appointment_id,
            response_revision=0,
            created_at=created_at,
            expires_at=expires_at,
        )
        appointment = self.get_patient_appointment(
            record.appointment_id,
            connection=connection,
        )
        if (
            appointment is None
            or appointment.case_id != record.case_id
            or appointment.patient_account_id != record.patient_account_id
        ):
            raise RepositoryStateError("APPOINTMENT_IDEMPOTENCY_INVALID")
        connection.execute(
            """INSERT INTO idempotency_records(
                actor, operation, resource_id, idempotency_key, payload_hash,
                response_type, response_ref, response_revision,
                created_at, expires_at
            ) VALUES (?, 'create_appointment', ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                record.patient_account_id,
                record.case_id,
                record.idempotency_key,
                record.payload_hash,
                record.response_type,
                record.appointment_id,
                record.response_revision,
                _iso(record.created_at),
                _iso(record.expires_at),
            ),
        )
        return record

    def get_active_assignment(
        self,
        case_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> CaseAssignmentRecord | None:
        if connection is None:
            with self.connect() as owned:
                return self.get_active_assignment(case_id, connection=owned)
        row = connection.execute(
            """SELECT * FROM case_assignments
               WHERE case_id = ? AND status IN ('assigned', 'accepted')
               ORDER BY assigned_at DESC, id DESC LIMIT 1""",
            (case_id,),
        ).fetchone()
        return None if row is None else self._case_assignment_record(row)

    def list_assignments(
        self,
        case_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> tuple[CaseAssignmentRecord, ...]:
        if connection is None:
            with self.connect() as owned:
                return self.list_assignments(case_id, connection=owned)
        rows = connection.execute(
            "SELECT * FROM case_assignments WHERE case_id = ? ORDER BY assigned_at, id",
            (case_id,),
        ).fetchall()
        return tuple(self._case_assignment_record(row) for row in rows)

    def assign_case(
        self,
        case_id: str,
        *,
        department_code: str,
        reason: str,
        connection: sqlite3.Connection | None = None,
    ) -> CaseAssignmentRecord | None:
        if connection is None:
            with self.transaction() as owned:
                return self.assign_case(
                    case_id, department_code=department_code, reason=reason,
                    connection=owned,
                )
        active = self.get_active_assignment(case_id, connection=connection)
        if active is not None:
            return active
        case = self.get_case(case_id, connection=connection)
        if case is None or case.status not in {"waiting", "needs_clinician_review"}:
            return None
        candidates = connection.execute(
            """SELECT d.account_id, d.department_code, d.max_active_cases,
                      d.last_assigned_at,
                      COUNT(active_assignment.id) AS active_load
               FROM doctor_profiles AS d
               JOIN accounts AS account ON account.id = d.account_id
               LEFT JOIN case_assignments AS active_assignment
                 ON active_assignment.doctor_id = d.account_id
                AND active_assignment.status IN ('assigned', 'accepted')
               WHERE account.status = 'active'
                 AND d.verification_status = 'approved'
                 AND d.accepting_cases = 1
                 AND d.account_id NOT IN (
                    SELECT doctor_id FROM case_assignments
                    WHERE case_id = ? AND status = 'declined'
                 )
               GROUP BY d.account_id
               HAVING active_load < d.max_active_cases
               ORDER BY
                 CASE
                   WHEN d.department_code = ? THEN 0
                   WHEN d.department_code = 'general_medicine' THEN 1
                   WHEN ? = 'emergency' THEN 2
                   ELSE 3
                 END,
                 CAST(active_load AS REAL) / d.max_active_cases,
                 active_load,
                 CASE WHEN d.last_assigned_at IS NULL THEN 0 ELSE 1 END,
                 d.last_assigned_at,
                 d.account_id""",
            (case_id, department_code, department_code),
        ).fetchall()
        candidate = next(
            (
                row for row in candidates
                if row["department_code"] in {department_code, "general_medicine"}
                or department_code == "emergency"
            ),
            None,
        )
        if candidate is None:
            return None
        timestamp = _now()
        record = CaseAssignmentRecord(
            id=str(uuid4()), case_id=case_id, doctor_id=candidate["account_id"],
            status="assigned", department_code=department_code, reason=reason,
            assigned_at=timestamp, responded_at=None,
        )
        connection.execute(
            """INSERT INTO case_assignments(
                id, case_id, doctor_id, status, department_code, reason,
                assigned_at, responded_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL)""",
            (
                record.id, record.case_id, record.doctor_id, record.status,
                record.department_code, record.reason, _iso(record.assigned_at),
            ),
        )
        connection.execute(
            "UPDATE doctor_profiles SET last_assigned_at = ?, updated_at = ? WHERE account_id = ?",
            (_iso(timestamp), _iso(timestamp), record.doctor_id),
        )
        self._insert_audit(
            connection, actor="assignment-engine", action="case_assigned",
            resource_type="case", resource_id=case.id, revision=case.revision,
        )
        return record

    def decline_assignment(
        self,
        case_id: str,
        *,
        doctor_id: str,
        reason: str,
        connection: sqlite3.Connection | None = None,
    ) -> CaseAssignmentRecord | None:
        if connection is None:
            with self.transaction() as owned:
                return self.decline_assignment(
                    case_id, doctor_id=doctor_id, reason=reason, connection=owned,
                )
        active = self.get_active_assignment(case_id, connection=connection)
        if active is None or active.doctor_id != doctor_id or active.status != "assigned":
            raise RepositoryStateError("ASSIGNMENT_NOT_AVAILABLE")
        timestamp = _now()
        connection.execute(
            """UPDATE case_assignments SET status = 'declined', reason = ?, responded_at = ?
               WHERE id = ? AND status = 'assigned'""",
            (reason, _iso(timestamp), active.id),
        )
        return self.assign_case(
            case_id, department_code=active.department_code,
            reason="拒诊后自动改派", connection=connection,
        )

    def update_assignment_status(
        self,
        case_id: str,
        doctor_id: str,
        status: Literal["accepted", "completed"],
        *,
        connection: sqlite3.Connection,
    ) -> CaseAssignmentRecord:
        active = self.get_active_assignment(case_id, connection=connection)
        if active is None or active.doctor_id != doctor_id:
            raise RepositoryStateError("ASSIGNMENT_NOT_AVAILABLE")
        if status == "accepted" and active.status not in {"assigned", "accepted"}:
            raise RepositoryStateError("ASSIGNMENT_NOT_AVAILABLE")
        timestamp = _now()
        connection.execute(
            """UPDATE case_assignments SET status = ?, responded_at = ?
               WHERE id = ? AND status IN ('assigned', 'accepted')""",
            (status, _iso(timestamp), active.id),
        )
        row = connection.execute(
            "SELECT * FROM case_assignments WHERE id = ?", (active.id,),
        ).fetchone()
        assert row is not None
        return self._case_assignment_record(row)

    def rebalance_waiting_cases(
        self,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> int:
        if connection is None:
            with self.transaction() as owned:
                return self.rebalance_waiting_cases(connection=owned)
        rows = connection.execute(
            """SELECT c.id, c.base_urgency FROM cases AS c
               WHERE c.status IN ('waiting', 'needs_clinician_review')
                 AND c.analysis_status = 'succeeded'
                 AND NOT EXISTS (
                    SELECT 1 FROM case_assignments a
                    WHERE a.case_id = c.id AND a.status IN ('assigned', 'accepted')
                 )
               ORDER BY CASE c.base_urgency
                 WHEN 'emergency' THEN 0 WHEN 'priority' THEN 1 ELSE 2 END,
                 c.updated_at, c.id"""
        ).fetchall()
        assigned = 0
        for row in rows:
            analysis = self.get_analysis(str(row["id"]), connection=connection)
            if analysis is None:
                continue
            department = _assignment_department_code(
                analysis,
                emergency=row["base_urgency"] == "emergency",
            )
            if self.assign_case(
                str(row["id"]), department_code=department,
                reason="医生接诊状态更新后自动分配", connection=connection,
            ) is not None:
                assigned += 1
        return assigned

    def create_case(
        self,
        *,
        source: Literal["web", "mini"],
        connection: sqlite3.Connection | None = None,
    ) -> CaseRecord:
        if connection is None:
            with self.transaction() as owned:
                return self.create_case(source=source, connection=owned)
        timestamp = _now()
        record = CaseRecord(
            id=str(uuid4()), source=source, status="draft",
            analysis_status="not_started", base_urgency="routine",
            age=None, sex="未知", chief_complaint="", raw_case_text="",
            redacted_case_text="", redaction_count=0, claimed_by=None,
            revision=0, created_at=timestamp, updated_at=timestamp,
        )
        connection.execute(
            """INSERT INTO cases(
                id, source, status, analysis_status, base_urgency, age, sex,
                chief_complaint, raw_case_text, redacted_case_text,
                redaction_count, claimed_by, revision, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                record.id, record.source, record.status, record.analysis_status,
                record.base_urgency, record.age, record.sex, record.chief_complaint,
                record.raw_case_text, record.redacted_case_text,
                record.redaction_count, record.claimed_by, record.revision,
                _iso(record.created_at), _iso(record.updated_at),
            ),
        )
        return record

    def get_case(
        self,
        case_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> CaseRecord | None:
        if connection is None:
            with self.connect() as owned:
                return self.get_case(case_id, connection=owned)
        row = connection.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
        return None if row is None else self._case_record(row)

    def get_present_illness(
        self,
        case_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> str:
        """Return the accumulated present-illness text, or '' when none is stored."""

        if connection is None:
            with self.connect() as owned:
                return self.get_present_illness(case_id, connection=owned)
        row = connection.execute(
            "SELECT present_illness FROM case_present_illness WHERE case_id = ?",
            (case_id,),
        ).fetchone()
        if row is None:
            return ""
        value = row["present_illness"]
        return value if isinstance(value, str) else ""

    def upsert_present_illness(
        self,
        case_id: str,
        present_illness: str,
        *,
        updated_at: datetime,
        connection: sqlite3.Connection,
    ) -> None:
        """Idempotently store the full present-illness body for one case."""

        connection.execute(
            """INSERT INTO case_present_illness(case_id, present_illness, updated_at)
               VALUES (?, ?, ?)
               ON CONFLICT(case_id) DO UPDATE SET
                   present_illness = excluded.present_illness,
                   updated_at = excluded.updated_at""",
            (case_id, present_illness, _iso(_aware_utc(updated_at))),
        )

    def insert_critical_assessment(
        self,
        *,
        case_id: str,
        mode: str,
        sufficient: bool,
        missing_dimensions_json: str,
        follow_up_prompts_json: str,
        confidence: float,
        agent_version: str,
        round: int,
        max_rounds: int,
        notice: str | None,
        assessed_at: datetime,
        connection: sqlite3.Connection,
    ) -> str:
        """Append one assessment row and return its id (latest = max assessed_at, id)."""

        assessment_id = str(uuid4())
        connection.execute(
            """INSERT INTO critical_assessments(
                id, case_id, mode, sufficient, missing_dimensions_json,
                follow_up_prompts_json, confidence, agent_version,
                round, max_rounds, notice, assessed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                assessment_id, case_id, mode, int(sufficient),
                missing_dimensions_json, follow_up_prompts_json,
                float(confidence), agent_version, int(round), int(max_rounds),
                notice, _iso(_aware_utc(assessed_at)),
            ),
        )
        return assessment_id

    def get_latest_critical_assessment(
        self,
        case_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> CriticalAssessmentRecord | None:
        if connection is None:
            with self.connect() as owned:
                return self.get_latest_critical_assessment(
                    case_id, connection=owned
                )
        row = connection.execute(
            """SELECT * FROM critical_assessments WHERE case_id = ?
               ORDER BY assessed_at DESC, id DESC LIMIT 1""",
            (case_id,),
        ).fetchone()
        return None if row is None else self._critical_assessment_record(row)

    def count_clarification_exchanges(
        self,
        case_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> int:
        if connection is None:
            with self.connect() as owned:
                return self.count_clarification_exchanges(case_id, connection=owned)
        row = connection.execute(
            "SELECT COUNT(*) FROM clarification_exchanges WHERE case_id = ?",
            (case_id,),
        ).fetchone()
        assert row is not None
        return int(row[0])

    def insert_clarification_exchange(
        self,
        *,
        case_id: str,
        round: int,
        prompts_json: str,
        answers_json: str,
        appended_present_illness: str,
        created_at: datetime,
        connection: sqlite3.Connection,
    ) -> str:
        exchange_id = str(uuid4())
        connection.execute(
            """INSERT INTO clarification_exchanges(
                id, case_id, round, prompts_json, answers_json,
                appended_present_illness, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                exchange_id, case_id, round, prompts_json, answers_json,
                appended_present_illness, _iso(_aware_utc(created_at)),
            ),
        )
        return exchange_id

    def list_clarification_exchanges(
        self,
        case_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> list[ClarificationExchangeRecord]:
        if connection is None:
            with self.connect() as owned:
                return self.list_clarification_exchanges(case_id, connection=owned)
        rows = connection.execute(
            """SELECT * FROM clarification_exchanges WHERE case_id = ?
               ORDER BY round, created_at, id""",
            (case_id,),
        ).fetchall()
        return [self._clarification_exchange_record(row) for row in rows]

    def create_patient_session(
        self,
        *,
        case_id: str,
        token_hash: str,
        csrf_hash: str | None,
        channel: SessionChannel,
        expires_at: datetime,
        created_at: datetime | None = None,
        connection: sqlite3.Connection | None = None,
    ) -> PatientSessionRecord:
        if connection is None:
            with self.transaction() as owned:
                return self.create_patient_session(
                    case_id=case_id,
                    token_hash=token_hash,
                    csrf_hash=csrf_hash,
                    channel=channel,
                    expires_at=expires_at,
                    created_at=created_at,
                    connection=owned,
                )
        timestamp = _now() if created_at is None else _aware_utc(created_at)
        record = PatientSessionRecord(
            id=str(uuid4()),
            case_id=case_id,
            token_hash=_validate_session_digest(token_hash),
            csrf_hash=(
                None if csrf_hash is None else _validate_session_digest(csrf_hash)
            ),
            channel=channel,
            expires_at=expires_at,
            revoked_at=None,
            created_at=timestamp,
            last_seen_at=timestamp,
        )
        connection.execute(
            """INSERT INTO patient_sessions(
                id, case_id, token_hash, csrf_hash, channel, expires_at,
                revoked_at, created_at, last_seen_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                record.id,
                record.case_id,
                record.token_hash,
                record.csrf_hash,
                record.channel,
                _iso(record.expires_at),
                None,
                _iso(record.created_at),
                _iso(record.last_seen_at),
            ),
        )
        return record

    def anonymous_create_replay_matches(
        self,
        *,
        case_id: str,
        idempotency_key: str,
        source: Literal["web", "mini"],
        as_of: datetime,
        connection: sqlite3.Connection | None = None,
    ) -> bool:
        """Verify a live create-case idempotency outcome without exposing it."""

        if type(idempotency_key) is not str or type(case_id) is not str:
            return False
        if source not in ("web", "mini"):
            return False
        if connection is None:
            with self.connect() as owned:
                return self.anonymous_create_replay_matches(
                    case_id=case_id,
                    idempotency_key=idempotency_key,
                    source=source,
                    as_of=as_of,
                    connection=owned,
                )
        instant = _aware_utc(as_of)
        expected_payload_hash = hashlib.sha256(
            json.dumps(
                {"source": source},
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
        ).hexdigest()
        rows = connection.execute(
            """SELECT idempotency_key, payload_hash, expires_at
               FROM idempotency_records
               WHERE actor = 'patient' AND operation = 'create_case'
                 AND resource_id = 'new' AND response_type = 'case'
                 AND response_ref = ?""",
            (case_id,),
        ).fetchall()
        for row in rows:
            try:
                stored_key = row["idempotency_key"]
                stored_hash = row["payload_hash"]
                expires_at = _parse_time(row["expires_at"])
                if type(stored_key) is not str or type(stored_hash) is not str:
                    continue
                key_matches = hmac.compare_digest(
                    stored_key.encode("utf-8"),
                    idempotency_key.encode("utf-8"),
                )
                payload_matches = hmac.compare_digest(
                    stored_hash,
                    expected_payload_hash,
                )
            except (KeyError, TypeError, ValueError, RepositoryDataError):
                continue
            if key_matches and payload_matches and expires_at > instant:
                return True
        return False

    def create_doctor_session(
        self,
        *,
        doctor_id: str,
        display_name: str,
        token_hash: str,
        csrf_hash: str | None,
        channel: SessionChannel,
        expires_at: datetime,
        created_at: datetime | None = None,
        connection: sqlite3.Connection | None = None,
    ) -> DoctorSessionRecord:
        if connection is None:
            with self.transaction() as owned:
                return self.create_doctor_session(
                    doctor_id=doctor_id,
                    display_name=display_name,
                    token_hash=token_hash,
                    csrf_hash=csrf_hash,
                    channel=channel,
                    expires_at=expires_at,
                    created_at=created_at,
                    connection=owned,
                )
        timestamp = _now() if created_at is None else _aware_utc(created_at)
        record = DoctorSessionRecord(
            id=str(uuid4()),
            doctor_id=doctor_id,
            display_name=display_name,
            token_hash=_validate_session_digest(token_hash),
            csrf_hash=(
                None if csrf_hash is None else _validate_session_digest(csrf_hash)
            ),
            channel=channel,
            expires_at=expires_at,
            revoked_at=None,
            created_at=timestamp,
            last_seen_at=timestamp,
        )
        connection.execute(
            """INSERT INTO doctor_sessions(
                id, doctor_id, display_name, token_hash, csrf_hash, channel,
                expires_at, revoked_at, created_at, last_seen_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                record.id,
                record.doctor_id,
                record.display_name,
                record.token_hash,
                record.csrf_hash,
                record.channel,
                _iso(record.expires_at),
                None,
                _iso(record.created_at),
                _iso(record.last_seen_at),
            ),
        )
        return record

    def get_patient_session(
        self,
        session_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> PatientSessionRecord | None:
        if connection is None:
            with self.connect() as owned:
                return self.get_patient_session(session_id, connection=owned)
        row = connection.execute(
            "SELECT * FROM patient_sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        return None if row is None else self._patient_session_record(row)

    def find_patient_session_by_token_hash(
        self,
        token_hash: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> PatientSessionRecord | None:
        digest = _validate_session_digest(token_hash)
        if connection is None:
            with self.connect() as owned:
                return self.find_patient_session_by_token_hash(
                    digest,
                    connection=owned,
                )
        row = connection.execute(
            "SELECT * FROM patient_sessions WHERE token_hash = ?",
            (digest,),
        ).fetchone()
        return None if row is None else self._patient_session_record(row)

    def get_doctor_session(
        self,
        session_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> DoctorSessionRecord | None:
        if connection is None:
            with self.connect() as owned:
                return self.get_doctor_session(session_id, connection=owned)
        row = connection.execute(
            "SELECT * FROM doctor_sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        return None if row is None else self._doctor_session_record(row)

    def find_doctor_session_by_token_hash(
        self,
        token_hash: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> DoctorSessionRecord | None:
        digest = _validate_session_digest(token_hash)
        if connection is None:
            with self.connect() as owned:
                return self.find_doctor_session_by_token_hash(
                    digest,
                    connection=owned,
                )
        row = connection.execute(
            "SELECT * FROM doctor_sessions WHERE token_hash = ?",
            (digest,),
        ).fetchone()
        return None if row is None else self._doctor_session_record(row)

    def touch_patient_session(
        self,
        session_id: str,
        *,
        seen_at: datetime | None = None,
        connection: sqlite3.Connection | None = None,
    ) -> PatientSessionRecord | None:
        if connection is None:
            with self.transaction() as owned:
                return self.touch_patient_session(
                    session_id,
                    seen_at=seen_at,
                    connection=owned,
                )
        timestamp = _now() if seen_at is None else _aware_utc(seen_at)
        record = self.get_patient_session(session_id, connection=connection)
        if (
            record is None
            or record.revoked_at is not None
            or record.expires_at <= timestamp
        ):
            return None
        effective_seen_at = max(timestamp, record.last_seen_at)
        encoded = _iso(effective_seen_at)
        expiry_threshold = _iso(timestamp)
        changed = connection.execute(
            """UPDATE patient_sessions SET last_seen_at = ?
               WHERE id = ? AND revoked_at IS NULL AND expires_at > ?
            """,
            (encoded, session_id, expiry_threshold),
        ).rowcount
        if changed != 1:
            return None
        return self.get_patient_session(session_id, connection=connection)

    def touch_doctor_session(
        self,
        session_id: str,
        *,
        seen_at: datetime | None = None,
        connection: sqlite3.Connection | None = None,
    ) -> DoctorSessionRecord | None:
        if connection is None:
            with self.transaction() as owned:
                return self.touch_doctor_session(
                    session_id,
                    seen_at=seen_at,
                    connection=owned,
                )
        timestamp = _now() if seen_at is None else _aware_utc(seen_at)
        record = self.get_doctor_session(session_id, connection=connection)
        if (
            record is None
            or record.revoked_at is not None
            or record.expires_at <= timestamp
        ):
            return None
        effective_seen_at = max(timestamp, record.last_seen_at)
        encoded = _iso(effective_seen_at)
        expiry_threshold = _iso(timestamp)
        changed = connection.execute(
            """UPDATE doctor_sessions SET last_seen_at = ?
               WHERE id = ? AND revoked_at IS NULL AND expires_at > ?
            """,
            (encoded, session_id, expiry_threshold),
        ).rowcount
        if changed != 1:
            return None
        return self.get_doctor_session(session_id, connection=connection)

    def revoke_patient_session(
        self,
        session_id: str,
        *,
        revoked_at: datetime | None = None,
        connection: sqlite3.Connection | None = None,
    ) -> PatientSessionRecord | None:
        if connection is None:
            with self.transaction() as owned:
                return self.revoke_patient_session(
                    session_id,
                    revoked_at=revoked_at,
                    connection=owned,
                )
        record = self.get_patient_session(session_id, connection=connection)
        if record is None or record.revoked_at is not None:
            return record
        timestamp = _now() if revoked_at is None else _aware_utc(revoked_at)
        timestamp = max(timestamp, record.last_seen_at)
        connection.execute(
            "UPDATE patient_sessions SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
            (_iso(timestamp), session_id),
        )
        return self.get_patient_session(session_id, connection=connection)

    def revoke_doctor_session(
        self,
        session_id: str,
        *,
        revoked_at: datetime | None = None,
        connection: sqlite3.Connection | None = None,
    ) -> DoctorSessionRecord | None:
        if connection is None:
            with self.transaction() as owned:
                return self.revoke_doctor_session(
                    session_id,
                    revoked_at=revoked_at,
                    connection=owned,
                )
        record = self.get_doctor_session(session_id, connection=connection)
        if record is None or record.revoked_at is not None:
            return record
        timestamp = _now() if revoked_at is None else _aware_utc(revoked_at)
        timestamp = max(timestamp, record.last_seen_at)
        connection.execute(
            "UPDATE doctor_sessions SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
            (_iso(timestamp), session_id),
        )
        return self.get_doctor_session(session_id, connection=connection)

    def purge_sessions(
        self,
        *,
        as_of: datetime | None = None,
        connection: sqlite3.Connection | None = None,
    ) -> int:
        if connection is None:
            with self.transaction() as owned:
                return self.purge_sessions(as_of=as_of, connection=owned)
        timestamp = _iso(_now() if as_of is None else _aware_utc(as_of))
        patient_count = connection.execute(
            """DELETE FROM patient_sessions
               WHERE expires_at <= ? OR revoked_at IS NOT NULL""",
            (timestamp,),
        ).rowcount
        doctor_count = connection.execute(
            """DELETE FROM doctor_sessions
               WHERE expires_at <= ? OR revoked_at IS NOT NULL""",
            (timestamp,),
        ).rowcount
        return patient_count + doctor_count

    def get_answers(
        self,
        case_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> dict[str, AnswerValue]:
        if connection is None:
            with self.connect() as owned:
                return self.get_answers(case_id, connection=owned)
        rows = connection.execute(
            "SELECT question_id, value_json FROM answers WHERE case_id = ? ORDER BY question_id",
            (case_id,),
        ).fetchall()
        answers: dict[str, AnswerValue] = {}
        failed = False
        value: object = None
        row: Mapping[str, object] | None = None
        try:
            for row in rows:
                value = json.loads(row["value_json"])
                if isinstance(value, bool) or not isinstance(value, (str, int, float, list)):
                    raise ValueError
                if isinstance(value, list) and any(not isinstance(item, str) for item in value):
                    raise ValueError
                answers[str(row["question_id"])] = value
        except (json.JSONDecodeError, TypeError, ValueError):
            failed = True
        rows = []
        row = None
        value = None
        if failed:
            answers = {}
            raise RepositoryDataError("CORRUPT_RECORD")
        return answers

    def count_jobs(
        self,
        case_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> int:
        if connection is None:
            with self.connect() as owned:
                return self.count_jobs(case_id, connection=owned)
        row = connection.execute(
            "SELECT COUNT(*) FROM analysis_jobs WHERE case_id = ?",
            (case_id,),
        ).fetchone()
        assert row is not None
        return int(row[0])

    def get_job(
        self,
        job_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> JobRecord | None:
        if connection is None:
            with self.connect() as owned:
                return self.get_job(job_id, connection=owned)
        row = connection.execute(
            "SELECT * FROM analysis_jobs WHERE id = ?", (job_id,)
        ).fetchone()
        return None if row is None else self._job_record(row)

    def get_job_for_case(
        self,
        job_id: str,
        case_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> JobRecord | None:
        """Load a job only through its owning case scope."""

        if connection is None:
            with self.connect() as owned:
                return self.get_job_for_case(
                    job_id,
                    case_id,
                    connection=owned,
                )
        row = connection.execute(
            "SELECT * FROM analysis_jobs WHERE id = ? AND case_id = ?",
            (job_id, case_id),
        ).fetchone()
        return None if row is None else self._job_record(row)

    def get_analysis(
        self,
        case_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> AnalysisResult | None:
        if connection is None:
            with self.connect() as owned:
                return self.get_analysis(case_id, connection=owned)
        row = connection.execute(
            "SELECT result_json FROM analyses WHERE case_id = ?", (case_id,)
        ).fetchone()
        if row is None:
            return None
        result: AnalysisResult | None = None
        failed = False
        try:
            result = AnalysisResult.model_validate_json(row["result_json"])
        except (TypeError, ValidationError):
            failed = True
        row = None
        if failed or result is None:
            result = None
            raise RepositoryDataError("CORRUPT_RECORD")
        return result

    def get_analysis_job_id(
        self,
        case_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> str | None:
        """Read only non-clinical analysis ownership metadata."""

        if connection is None:
            with self.connect() as owned:
                return self.get_analysis_job_id(case_id, connection=owned)
        row = connection.execute(
            "SELECT job_id FROM analyses WHERE case_id = ?",
            (case_id,),
        ).fetchone()
        if row is None:
            return None
        try:
            return _canonical_uuid4(row["job_id"])
        except (TypeError, ValueError):
            raise RepositoryDataError("CORRUPT_RECORD") from None

    def get_analysis_for_job(
        self,
        case_id: str,
        job_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> AnalysisResult | None:
        """Load analysis only when both the case and producing job match."""

        if connection is None:
            with self.connect() as owned:
                return self.get_analysis_for_job(
                    case_id,
                    job_id,
                    connection=owned,
                )
        row = connection.execute(
            """SELECT result_json FROM analyses
               WHERE case_id = ? AND job_id = ?""",
            (case_id, job_id),
        ).fetchone()
        if row is None:
            return None
        result: AnalysisResult | None = None
        failed = False
        try:
            result = AnalysisResult.model_validate_json(row["result_json"])
        except (TypeError, ValidationError):
            failed = True
        row = None
        if failed or result is None:
            result = None
            raise RepositoryDataError("CORRUPT_RECORD")
        return result

    def get_consultation(
        self,
        case_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> ConsultationRecord | None:
        if connection is None:
            with self.connect() as owned:
                return self.get_consultation(case_id, connection=owned)
        row = connection.execute(
            "SELECT * FROM consultations WHERE case_id = ?", (case_id,)
        ).fetchone()
        return None if row is None else self._consultation_record(row)

    def get_revision(
        self,
        revision_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> RevisionRecord | None:
        if connection is None:
            with self.connect() as owned:
                return self.get_revision(revision_id, connection=owned)
        row = connection.execute(
            "SELECT * FROM revisions WHERE id = ?", (revision_id,)
        ).fetchone()
        return None if row is None else self._revision_record(row)

    def list_revisions(
        self,
        case_id: str,
        *,
        limit: int = REVISION_HISTORY_MAX_LIMIT,
        connection: sqlite3.Connection | None = None,
    ) -> list[RevisionRecord]:
        """Return a bounded recent history, presented chronologically."""

        if type(limit) is not int or not 1 <= limit <= REVISION_HISTORY_MAX_LIMIT:
            raise RepositoryDataError("QUERY_FILTER_INVALID")
        if connection is None:
            with self.connect() as owned:
                return self.list_revisions(
                    case_id,
                    limit=limit,
                    connection=owned,
                )
        rows = connection.execute(
            """SELECT * FROM (
                   SELECT * FROM revisions
                   WHERE case_id = ?
                   ORDER BY created_at DESC, id DESC
                   LIMIT ?
               ) AS recent
               ORDER BY created_at, id""",
            (case_id, limit),
        ).fetchall()
        return [self._revision_record(row) for row in rows]

    def get_feedback(
        self,
        feedback_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> FeedbackRecord | None:
        if connection is None:
            with self.connect() as owned:
                return self.get_feedback(feedback_id, connection=owned)
        row = connection.execute(
            "SELECT * FROM feedback WHERE id = ?", (feedback_id,)
        ).fetchone()
        return None if row is None else self._feedback_record(row)

    def list_feedback(self, case_id: str) -> list[FeedbackRecord]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM feedback WHERE case_id = ? ORDER BY created_at, id",
                (case_id,),
            ).fetchall()
        return [self._feedback_record(row) for row in rows]

    def list_audit_events(self, resource_id: str) -> list[AuditEventRecord]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM audit_events WHERE resource_id = ? ORDER BY created_at, id",
                (resource_id,),
            ).fetchall()
        return [self._audit_record(row) for row in rows]

    def list_cases_for_doctor(
        self,
        doctor_id: str,
        *,
        status: DoctorQueueStatus | None = None,
        urgency: Urgency | None = None,
        limit: int = DOCTOR_QUEUE_DEFAULT_LIMIT,
        connection: sqlite3.Connection | None = None,
    ) -> list[DoctorQueueRecord]:
        records = self.list_case_projections_for_doctor(
            doctor_id,
            status=status,
            urgency=urgency,
            limit=limit,
            connection=connection,
        )
        return [
            DoctorQueueRecord(
                id=record.id,
                status=record.status,
                analysis_status=record.analysis_status,
                base_urgency=record.base_urgency,
                age=record.age,
                sex=record.sex,
                chief_complaint=safe_queue_complaint(record.chief_complaint),
                claimed_by=record.claimed_by,
                revision=record.revision,
                updated_at=record.updated_at,
            )
            for record in records
        ]

    def list_case_projections_for_doctor(
        self,
        doctor_id: str,
        *,
        status: DoctorQueueStatus | None = None,
        urgency: Urgency | None = None,
        limit: int = DOCTOR_QUEUE_DEFAULT_LIMIT,
        connection: sqlite3.Connection | None = None,
    ) -> list[DoctorQueueProjectionRecord]:
        if (
            not _is_audit_token(doctor_id)
            or (status is not None and (
                type(status) is not str or status not in DOCTOR_QUEUE_STATUSES
            ))
            or (urgency is not None and (
                type(urgency) is not str or urgency not in DOCTOR_QUEUE_URGENCIES
            ))
            or type(limit) is not int
            or not 1 <= limit <= DOCTOR_QUEUE_MAX_LIMIT
        ):
            raise RepositoryDataError("QUERY_FILTER_INVALID")
        if connection is None:
            with self.connect() as owned:
                return self.list_case_projections_for_doctor(
                    doctor_id,
                    status=status,
                    urgency=urgency,
                    limit=limit,
                    connection=owned,
                )
        account = self.get_account(doctor_id, connection=connection)
        if account is not None and account.role == "doctor":
            rows = connection.execute(
                """SELECT c.id, c.status, c.analysis_status, c.base_urgency,
                          c.age, c.sex, c.chief_complaint, c.claimed_by,
                          c.current_job_id, j.status AS current_job_status,
                          a.job_id AS analysis_job_id,
                          c.revision, c.updated_at
                   FROM cases AS c
                   JOIN case_assignments AS assignment ON assignment.case_id = c.id
                   LEFT JOIN analysis_jobs AS j
                     ON j.id = c.current_job_id AND j.case_id = c.id
                   LEFT JOIN analyses AS a ON a.case_id = c.id
                   WHERE assignment.doctor_id = ?
                     AND assignment.status IN ('assigned', 'accepted', 'completed')
                     AND (? IS NULL OR c.status = ?)
                     AND (? IS NULL OR c.base_urgency = ?)
                   ORDER BY CASE c.base_urgency
                     WHEN 'emergency' THEN 0 WHEN 'priority' THEN 1 ELSE 2 END,
                     c.updated_at, c.id
                   LIMIT ?""",
                (doctor_id, status, status, urgency, urgency, limit),
            ).fetchall()
            return [self._doctor_queue_projection_record(row) for row in rows]
        rows = connection.execute(
            """SELECT c.id, c.status, c.analysis_status, c.base_urgency,
                      c.age, c.sex, c.chief_complaint, c.claimed_by,
                      c.current_job_id, j.status AS current_job_status,
                      a.job_id AS analysis_job_id,
                      c.revision, c.updated_at
               FROM cases AS c
               LEFT JOIN analysis_jobs AS j
                 ON j.id = c.current_job_id AND j.case_id = c.id
               LEFT JOIN analyses AS a
                 ON a.case_id = c.id
               WHERE (
                   (c.claimed_by IS NULL AND (
                       c.status IN ('waiting', 'needs_clinician_review')
                       OR (c.status = 'analyzing' AND c.base_urgency = 'emergency')
                   ) AND NOT EXISTS (
                       SELECT 1 FROM case_assignments ca
                       WHERE ca.case_id = c.id AND ca.status IN ('assigned', 'accepted')
                   ))
                   OR (c.claimed_by = ? AND c.status IN (
                       'in_consultation', 'completed'
                   ))
               )
               AND (? IS NULL OR c.status = ?)
               AND (? IS NULL OR c.base_urgency = ?)
               ORDER BY CASE c.base_urgency
                   WHEN 'emergency' THEN 0 WHEN 'priority' THEN 1 ELSE 2 END,
                   c.updated_at, c.id
               LIMIT ?""",
            (
                doctor_id,
                status,
                status,
                urgency,
                urgency,
                limit,
            ),
        ).fetchall()
        return [self._doctor_queue_projection_record(row) for row in rows]

    def get_case_for_doctor(
        self,
        case_id: str,
        doctor_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> CaseRecord | None:
        if connection is None:
            with self.connect() as owned:
                return self.get_case_for_doctor(
                    case_id, doctor_id, connection=owned
                )
        account = self.get_account(doctor_id, connection=connection)
        if account is not None and account.role == "doctor":
            row = connection.execute(
                """SELECT c.* FROM cases AS c
                   JOIN case_assignments AS assignment ON assignment.case_id = c.id
                   WHERE c.id = ? AND assignment.doctor_id = ?
                     AND assignment.status IN ('assigned', 'accepted', 'completed')""",
                (case_id, doctor_id),
            ).fetchone()
            return None if row is None else self._case_record(row)
        row = connection.execute(
            """SELECT * FROM cases WHERE id = ? AND (
                   (claimed_by IS NULL AND (
                       status IN ('waiting', 'needs_clinician_review')
                       OR (status = 'analyzing' AND base_urgency = 'emergency')
                   ) AND NOT EXISTS (
                       SELECT 1 FROM case_assignments ca
                       WHERE ca.case_id = cases.id AND ca.status IN ('assigned', 'accepted')
                   ))
                   OR (claimed_by = ? AND status IN ('in_consultation', 'completed'))
               )""",
            (case_id, doctor_id),
        ).fetchone()
        return None if row is None else self._case_record(row)

    def claim_next_job(
        self,
        worker_id: str,
        *,
        lease_seconds: int,
    ) -> JobRecord | None:
        self._validate_worker_lease_input(worker_id, None, lease_seconds)
        with self.transaction() as connection:
            row = connection.execute(
                """SELECT j.id, j.case_id, c.revision
                   FROM analysis_jobs AS j JOIN cases AS c ON c.id = j.case_id
                   WHERE j.status = 'queued' AND c.current_job_id = j.id
                     AND j.attempt_count < j.max_attempts
                     AND c.status = 'analyzing' AND c.analysis_status = 'queued'
                   ORDER BY CASE c.base_urgency
                       WHEN 'emergency' THEN 0 WHEN 'priority' THEN 1 ELSE 2 END,
                       j.created_at, j.id LIMIT 1"""
            ).fetchone()
            if row is None:
                return None
            timestamp = _now()
            token = str(uuid4())
            expires = timestamp + timedelta(seconds=lease_seconds)
            changed = connection.execute(
                """UPDATE analysis_jobs
                   SET status = 'running', stage = 'redacting', progress = 1,
                       attempt_count = attempt_count + 1, claimed_by = ?,
                       claim_token = ?, lease_expires_at = ?, error = NULL,
                       updated_at = ?
                   WHERE id = ? AND status = 'queued' AND claim_token IS NULL
                     AND lease_expires_at IS NULL
                     AND attempt_count < max_attempts""",
                (
                    worker_id, token, _iso(expires), _iso(timestamp), row["id"],
                ),
            ).rowcount
            if changed != 1:
                raise RepositoryStateError("WORKER_LEASE_INVALID")
            case_changed = connection.execute(
                """UPDATE cases SET analysis_status = 'running',
                   revision = revision + 1, updated_at = ?
                   WHERE id = ? AND revision = ? AND current_job_id = ?
                     AND status = 'analyzing' AND analysis_status = 'queued'""",
                (
                    _iso(timestamp), row["case_id"], row["revision"], row["id"],
                ),
            ).rowcount
            if case_changed != 1:
                raise RepositoryStateError("WORKER_LEASE_INVALID")
            case = self.get_case(str(row["case_id"]), connection=connection)
            assert case is not None
            self._insert_audit(
                connection, actor=worker_id, action="analysis_claimed",
                resource_type="case", resource_id=case.id, revision=case.revision,
            )
            claimed = self.get_job(str(row["id"]), connection=connection)
            assert claimed is not None
            return claimed

    def update_job_progress(
        self,
        job_id: str,
        stage: AnalysisStage,
        progress: int,
        *,
        worker_id: str,
        claim_token: str,
    ) -> JobRecord:
        order = {
            "redacting": 1, "retrieving": 2, "evidence": 3,
            "mechanism": 4, "diagnosis": 5, "critic": 6, "finalizing": 7,
        }
        if stage not in order or not 1 <= progress <= 99:
            raise RepositoryStateError()
        self._validate_worker_lease_input(worker_id, claim_token, None)
        with self.transaction() as connection:
            current = self._require_live_lease(
                connection, job_id, worker_id, claim_token
            )
            if (
                current.stage not in order
                or order[stage] < order[current.stage]
                or progress < current.progress
            ):
                raise RepositoryStateError()
            now = _now()
            changed = connection.execute(
                """UPDATE analysis_jobs SET stage = ?, progress = ?, updated_at = ?
                   WHERE id = ? AND status = 'running' AND claimed_by = ?
                     AND claim_token = ? AND lease_expires_at > ?
                     AND stage = ? AND progress = ?""",
                (
                    stage, progress, _iso(now), job_id, worker_id, claim_token,
                    _iso(now), current.stage, current.progress,
                ),
            ).rowcount
            if changed != 1:
                raise RepositoryStateError("WORKER_LEASE_INVALID")
            updated = self.get_job(job_id, connection=connection)
            assert updated is not None
            return updated

    def renew_job_lease(
        self,
        job_id: str,
        *,
        worker_id: str,
        claim_token: str,
        lease_seconds: int,
    ) -> JobRecord:
        self._validate_worker_lease_input(worker_id, claim_token, lease_seconds)
        with self.transaction() as connection:
            self._require_live_lease(connection, job_id, worker_id, claim_token)
            now = _now()
            changed = connection.execute(
                """UPDATE analysis_jobs SET lease_expires_at = ?, updated_at = ?
                   WHERE id = ? AND status = 'running' AND claimed_by = ?
                     AND claim_token = ? AND lease_expires_at > ?""",
                (
                    _iso(now + timedelta(seconds=lease_seconds)), _iso(now),
                    job_id, worker_id, claim_token, _iso(now),
                ),
            ).rowcount
            if changed != 1:
                raise RepositoryStateError("WORKER_LEASE_INVALID")
            updated = self.get_job(job_id, connection=connection)
            assert updated is not None
            return updated

    def finish_job(
        self,
        job_id: str,
        analysis: AnalysisResult,
        *,
        worker_id: str,
        claim_token: str,
    ) -> CaseRecord:
        self._validate_worker_lease_input(worker_id, claim_token, None)
        validated: AnalysisResult | None = None
        validation_failed = False
        try:
            validated = AnalysisResult.model_validate(analysis)
        except ValidationError:
            validation_failed = True
        analysis = None  # type: ignore[assignment]
        if validation_failed or validated is None:
            raise RepositoryDataError("CORRUPT_RECORD")
        with self.transaction() as connection:
            job = self._require_live_lease(
                connection, job_id, worker_id, claim_token
            )
            if job.case_id != validated.case_id or job.stage != "finalizing":
                raise RepositoryStateError()
            timestamp = _now()
            case = self.get_case(job.case_id, connection=connection)
            if case is None or case.current_job_id != job.id:
                raise RepositoryStateError("WORKER_LEASE_INVALID")
            changed = connection.execute(
                """UPDATE analysis_jobs SET status = 'succeeded', stage = 'succeeded',
                   progress = 100, claim_token = NULL, lease_expires_at = NULL,
                   error = NULL, updated_at = ?
                   WHERE id = ? AND status = 'running' AND stage = 'finalizing'
                     AND claimed_by = ? AND claim_token = ? AND lease_expires_at > ?""",
                (
                    _iso(timestamp), job_id, worker_id, claim_token, _iso(timestamp),
                ),
            ).rowcount
            if changed != 1:
                raise RepositoryStateError("WORKER_LEASE_INVALID")
            status = "needs_clinician_review" if validated.needs_clinician_review else "waiting"
            case_changed = connection.execute(
                """UPDATE cases SET status = ?, analysis_status = 'succeeded',
                   revision = revision + 1, updated_at = ?
                   WHERE id = ? AND revision = ? AND current_job_id = ?
                     AND status = 'analyzing' AND analysis_status = 'running'""",
                (
                    status, _iso(timestamp), job.case_id, case.revision, job.id,
                ),
            ).rowcount
            if case_changed != 1:
                raise RepositoryStateError("WORKER_LEASE_INVALID")
            result_json: str | None = None
            serialization_failed = False
            try:
                result_json = json.dumps(
                    validated.model_dump(mode="json"),
                    ensure_ascii=False,
                    sort_keys=True,
                    allow_nan=False,
                )
            except (TypeError, ValueError):
                serialization_failed = True
            if serialization_failed or result_json is None:
                validated = None
                raise RepositoryDataError("CORRUPT_RECORD")
            connection.execute(
                """INSERT INTO analyses(case_id, job_id, result_json, created_at)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(case_id) DO UPDATE SET job_id = excluded.job_id,
                       result_json = excluded.result_json, created_at = excluded.created_at""",
                (job.case_id, job.id, result_json, _iso(timestamp)),
            )
            department_code = _assignment_department_code(
                validated,
                emergency=case.base_urgency == "emergency",
            )
            self.assign_case(
                case.id,
                department_code=department_code,
                reason="导诊分析完成后自动分配",
                connection=connection,
            )
            case = self.get_case(job.case_id, connection=connection)
            assert case is not None
            self._insert_audit(
                connection, actor=worker_id,
                action="analysis_completed", resource_type="case",
                resource_id=case.id, revision=case.revision,
            )
            return case

    def fail_job(
        self,
        job_id: str,
        error: AnalysisErrorCode,
        *,
        worker_id: str,
        claim_token: str,
    ) -> CaseRecord:
        allowed_errors = {
            "RAG_UNAVAILABLE", "MODEL_PROVIDER_UNAVAILABLE",
            "MODEL_PROVIDER_NOT_CONFIGURED", "MODEL_REQUEST_REJECTED",
            "MODEL_RESPONSE_INVALID", "ANALYSIS_FAILED", "ANALYSIS_CANCELLED",
        }
        if error not in allowed_errors or error == "ANALYSIS_CANCELLED":
            raise RepositoryStateError()
        self._validate_worker_lease_input(worker_id, claim_token, None)
        with self.transaction() as connection:
            job = self._require_live_lease(
                connection, job_id, worker_id, claim_token
            )
            case = self.get_case(job.case_id, connection=connection)
            if case is None or case.current_job_id != job.id:
                raise RepositoryStateError("WORKER_LEASE_INVALID")
            now = _now()
            timestamp = _iso(now)
            changed = connection.execute(
                """UPDATE analysis_jobs SET status = 'failed', stage = 'failed',
                   claim_token = NULL, lease_expires_at = NULL,
                   error = ?, updated_at = ?
                   WHERE id = ? AND status = 'running' AND claimed_by = ?
                     AND claim_token = ? AND lease_expires_at > ?""",
                (error, timestamp, job_id, worker_id, claim_token, timestamp),
            ).rowcount
            if changed != 1:
                raise RepositoryStateError("WORKER_LEASE_INVALID")
            case_changed = connection.execute(
                """UPDATE cases SET status = 'analysis_failed', analysis_status = 'failed',
                   revision = revision + 1, updated_at = ?
                   WHERE id = ? AND revision = ? AND current_job_id = ?
                     AND status = 'analyzing' AND analysis_status = 'running'""",
                (timestamp, job.case_id, case.revision, job.id),
            ).rowcount
            if case_changed != 1:
                raise RepositoryStateError("WORKER_LEASE_INVALID")
            case = self.get_case(job.case_id, connection=connection)
            assert case is not None
            self._insert_audit(
                connection, actor=worker_id,
                action="analysis_failed", resource_type="case",
                resource_id=case.id, revision=case.revision,
            )
            return case

    def recover_running_jobs(self, *, max_attempts: int = 3) -> int:
        if max_attempts < 1:
            raise ValueError("max_attempts must be positive")
        with self.transaction() as connection:
            now = _now()
            timestamp = _iso(now)
            rows = connection.execute(
                """SELECT j.* FROM analysis_jobs AS j
                   JOIN cases AS c ON c.current_job_id = j.id
                   WHERE j.status = 'running' AND j.lease_expires_at <= ?
                   ORDER BY j.created_at, j.id""",
                (timestamp,),
            ).fetchall()
            for row in rows:
                job = self._job_record(row)
                case = self.get_case(job.case_id, connection=connection)
                if case is None or case.current_job_id != job.id:
                    continue
                if job.attempt_count < min(job.max_attempts, max_attempts):
                    changed = connection.execute(
                        """UPDATE analysis_jobs SET status = 'queued', stage = 'queued',
                           progress = 0, claimed_by = NULL, claim_token = NULL,
                           lease_expires_at = NULL, error = NULL, updated_at = ?
                           WHERE id = ? AND status = 'running' AND claim_token = ?
                             AND lease_expires_at <= ?""",
                        (timestamp, job.id, job.claim_token, timestamp),
                    ).rowcount
                    if changed != 1:
                        continue
                    connection.execute(
                        """UPDATE cases SET analysis_status = 'queued',
                           revision = revision + 1, updated_at = ?
                           WHERE id = ? AND revision = ? AND current_job_id = ?
                             AND status = 'analyzing' AND analysis_status = 'running'""",
                        (timestamp, job.case_id, case.revision, job.id),
                    )
                else:
                    changed = connection.execute(
                        """UPDATE analysis_jobs SET status = 'failed', stage = 'failed',
                           claim_token = NULL, lease_expires_at = NULL,
                           error = 'ANALYSIS_FAILED', updated_at = ?
                           WHERE id = ? AND status = 'running' AND claim_token = ?
                             AND lease_expires_at <= ?""",
                        (timestamp, job.id, job.claim_token, timestamp),
                    ).rowcount
                    if changed != 1:
                        continue
                    connection.execute(
                        """UPDATE cases SET status = 'analysis_failed', analysis_status = 'failed',
                           revision = revision + 1, updated_at = ?
                           WHERE id = ? AND revision = ? AND current_job_id = ?
                             AND status = 'analyzing' AND analysis_status = 'running'""",
                        (timestamp, job.case_id, case.revision, job.id),
                    )
            return len(rows)

    @staticmethod
    def _validate_worker_lease_input(
        worker_id: object,
        claim_token: object,
        lease_seconds: object,
    ) -> None:
        if not _is_audit_token(worker_id):
            raise RepositoryStateError("WORKER_LEASE_INVALID")
        if lease_seconds is not None and (
            type(lease_seconds) is not int or not 1 <= lease_seconds <= 3_600
        ):
            raise RepositoryStateError("WORKER_LEASE_INVALID")
        if claim_token is None:
            return
        valid_token = False
        try:
            valid_token = _canonical_uuid4(claim_token) == claim_token
        except ValueError:
            valid_token = False
        if not valid_token:
            raise RepositoryStateError("WORKER_LEASE_INVALID")

    def _require_live_lease(
        self,
        connection: sqlite3.Connection,
        job_id: str,
        worker_id: str,
        claim_token: str,
    ) -> JobRecord:
        job = self.get_job(job_id, connection=connection)
        if (
            job is None or job.status != "running" or job.claimed_by != worker_id
            or job.claim_token != claim_token
        ):
            raise RepositoryStateError("WORKER_LEASE_INVALID")
        case = self.get_case(job.case_id, connection=connection)
        if case is None or case.current_job_id != job.id:
            raise RepositoryStateError("WORKER_LEASE_INVALID")
        if job.lease_expires_at is None or job.lease_expires_at <= _now():
            raise RepositoryStateError("WORKER_LEASE_EXPIRED")
        return job

    @staticmethod
    def _insert_audit(
        connection: sqlite3.Connection,
        *,
        actor: str,
        action: str,
        resource_type: str,
        resource_id: str,
        revision: int,
        request_id: str | None = None,
    ) -> None:
        safe_actor = actor if _is_audit_token(actor) else "system"
        safe_request_id = request_id if _is_audit_token(request_id) else None
        connection.execute(
            """INSERT INTO audit_events(
                id, actor, action, resource_type, resource_id,
                revision, request_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                str(uuid4()), safe_actor, action[:100], resource_type[:100],
                resource_id, revision, safe_request_id,
                _iso(_now()),
            ),
        )

    @staticmethod
    def _doctor_queue_projection_record(
        row: Mapping[str, object],
    ) -> DoctorQueueProjectionRecord:
        record: DoctorQueueProjectionRecord | None = None
        failed = False
        try:
            complaint = row["chief_complaint"]
            if type(complaint) is not str:
                raise TypeError
            record = DoctorQueueProjectionRecord(
                id=row["id"], status=row["status"],
                analysis_status=row["analysis_status"],
                base_urgency=row["base_urgency"], age=row["age"], sex=row["sex"],
                chief_complaint=complaint, claimed_by=row["claimed_by"],
                current_job_id=row["current_job_id"],
                current_job_status=row["current_job_status"],
                analysis_job_id=row["analysis_job_id"],
                revision=row["revision"], updated_at=_parse_time(row["updated_at"]),
            )
        except (KeyError, TypeError, ValueError, ValidationError, RepositoryDataError):
            failed = True
        row = {}
        if failed or record is None:
            record = None
            raise RepositoryDataError("CORRUPT_RECORD")
        return record

    @staticmethod
    def _account_record(row: Mapping[str, object]) -> AccountRecord:
        try:
            return AccountRecord(
                id=row["id"], role=row["role"], username=row["username"],
                username_normalized=row["username_normalized"],
                password_hash=row["password_hash"], status=row["status"],
                failed_login_count=row["failed_login_count"],
                locked_until=None if row["locked_until"] is None else _parse_time(row["locked_until"]),
                created_at=_parse_time(row["created_at"]),
                updated_at=_parse_time(row["updated_at"]),
                password_changed_at=_parse_time(row["password_changed_at"]),
            )
        except (KeyError, TypeError, ValidationError, RepositoryDataError):
            raise RepositoryDataError("CORRUPT_RECORD") from None

    @staticmethod
    def _patient_profile_record(row: Mapping[str, object]) -> PatientProfileRecord:
        try:
            return PatientProfileRecord(
                account_id=row["account_id"], display_name=row["display_name"],
                phone=row["phone"], birth_date=row["birth_date"], sex=row["sex"],
                emergency_contact_name=row["emergency_contact_name"],
                emergency_contact_phone=row["emergency_contact_phone"],
                created_at=_parse_time(row["created_at"]),
                updated_at=_parse_time(row["updated_at"]),
            )
        except (KeyError, TypeError, ValidationError, RepositoryDataError):
            raise RepositoryDataError("CORRUPT_RECORD") from None

    @staticmethod
    def _patient_appointment_record(
        row: Mapping[str, object],
    ) -> PatientAppointmentRecord:
        try:
            return PatientAppointmentRecord(
                id=row["id"],
                case_id=row["case_id"],
                patient_account_id=row["patient_account_id"],
                doctor_code=row["doctor_code"],
                doctor_name_snapshot=row["doctor_name_snapshot"],
                department_code=row["department_code"],
                department_name_snapshot=row["department_name_snapshot"],
                starts_at=_parse_time(row["starts_at"]),
                ends_at=_parse_time(row["ends_at"]),
                created_at=_parse_time(row["created_at"]),
            )
        except (KeyError, TypeError, ValueError, ValidationError, RepositoryDataError):
            raise RepositoryDataError("CORRUPT_RECORD") from None

    @staticmethod
    def _patient_appointment_idempotency_record(
        row: Mapping[str, object],
    ) -> PatientAppointmentIdempotencyRecord:
        try:
            return PatientAppointmentIdempotencyRecord(
                patient_account_id=row["actor"],
                case_id=row["resource_id"],
                idempotency_key=row["idempotency_key"],
                payload_hash=row["payload_hash"],
                response_type=row["response_type"],
                appointment_id=row["response_ref"],
                response_revision=row["response_revision"],
                created_at=_parse_time(row["created_at"]),
                expires_at=_parse_time(row["expires_at"]),
            )
        except (KeyError, TypeError, ValueError, ValidationError, RepositoryDataError):
            raise RepositoryDataError("CORRUPT_RECORD") from None

    @staticmethod
    def _doctor_profile_record(row: Mapping[str, object]) -> DoctorProfileRecord:
        try:
            specialties = json.loads(str(row["specialties_json"]))
            if not isinstance(specialties, list) or any(
                not isinstance(item, str) for item in specialties
            ):
                raise ValueError
            return DoctorProfileRecord(
                account_id=row["account_id"], display_name=row["display_name"],
                phone=row["phone"], license_number=row["license_number"],
                department_code=row["department_code"], title=row["title"],
                specialties=tuple(specialties), bio=row["bio"],
                verification_status=row["verification_status"],
                accepting_cases=bool(row["accepting_cases"]),
                max_active_cases=row["max_active_cases"],
                last_assigned_at=(
                    None if row["last_assigned_at"] is None
                    else _parse_time(row["last_assigned_at"])
                ),
                created_at=_parse_time(row["created_at"]),
                updated_at=_parse_time(row["updated_at"]),
            )
        except (
            KeyError, TypeError, ValueError, json.JSONDecodeError,
            ValidationError, RepositoryDataError,
        ):
            raise RepositoryDataError("CORRUPT_RECORD") from None

    @staticmethod
    def _account_session_record(row: Mapping[str, object]) -> AccountSessionRecord:
        try:
            return AccountSessionRecord(
                id=row["id"], account_id=row["account_id"], role=row["role"],
                token_hash=row["token_hash"], csrf_hash=row["csrf_hash"],
                channel=row["channel"], expires_at=_parse_time(row["expires_at"]),
                revoked_at=None if row["revoked_at"] is None else _parse_time(row["revoked_at"]),
                created_at=_parse_time(row["created_at"]),
                last_seen_at=_parse_time(row["last_seen_at"]),
            )
        except (KeyError, TypeError, ValidationError, RepositoryDataError):
            raise RepositoryDataError("CORRUPT_RECORD") from None

    @staticmethod
    def _case_assignment_record(row: Mapping[str, object]) -> CaseAssignmentRecord:
        try:
            return CaseAssignmentRecord(
                id=row["id"], case_id=row["case_id"], doctor_id=row["doctor_id"],
                status=row["status"], department_code=row["department_code"],
                reason=row["reason"], assigned_at=_parse_time(row["assigned_at"]),
                responded_at=(
                    None if row["responded_at"] is None
                    else _parse_time(row["responded_at"])
                ),
            )
        except (KeyError, TypeError, ValidationError, RepositoryDataError):
            raise RepositoryDataError("CORRUPT_RECORD") from None

    @staticmethod
    def _patient_session_record(
        row: Mapping[str, object],
    ) -> PatientSessionRecord:
        record: PatientSessionRecord | None = None
        failed = False
        try:
            record = PatientSessionRecord(
                id=row["id"],
                case_id=row["case_id"],
                token_hash=row["token_hash"],
                csrf_hash=row["csrf_hash"],
                channel=row["channel"],
                expires_at=_parse_time(row["expires_at"]),
                revoked_at=(
                    None
                    if row["revoked_at"] is None
                    else _parse_time(row["revoked_at"])
                ),
                created_at=_parse_time(row["created_at"]),
                last_seen_at=_parse_time(row["last_seen_at"]),
            )
        except (KeyError, TypeError, ValidationError, RepositoryDataError):
            failed = True
        row = {}
        if failed or record is None:
            record = None
            raise RepositoryDataError("CORRUPT_RECORD")
        return record

    @staticmethod
    def _doctor_session_record(
        row: Mapping[str, object],
    ) -> DoctorSessionRecord:
        record: DoctorSessionRecord | None = None
        failed = False
        try:
            record = DoctorSessionRecord(
                id=row["id"],
                doctor_id=row["doctor_id"],
                display_name=row["display_name"],
                token_hash=row["token_hash"],
                csrf_hash=row["csrf_hash"],
                channel=row["channel"],
                expires_at=_parse_time(row["expires_at"]),
                revoked_at=(
                    None
                    if row["revoked_at"] is None
                    else _parse_time(row["revoked_at"])
                ),
                created_at=_parse_time(row["created_at"]),
                last_seen_at=_parse_time(row["last_seen_at"]),
            )
        except (KeyError, TypeError, ValidationError, RepositoryDataError):
            failed = True
        row = {}
        if failed or record is None:
            record = None
            raise RepositoryDataError("CORRUPT_RECORD")
        return record

    @staticmethod
    def _case_record(row: Mapping[str, object]) -> CaseRecord:
        record: CaseRecord | None = None
        failed = False
        try:
            record = CaseRecord(
                id=row["id"], source=row["source"], status=row["status"],
                analysis_status=row["analysis_status"], base_urgency=row["base_urgency"],
                age=row["age"], sex=row["sex"], chief_complaint=row["chief_complaint"],
                raw_case_text=row["raw_case_text"], redacted_case_text=row["redacted_case_text"],
                redaction_count=row["redaction_count"], claimed_by=row["claimed_by"],
                current_job_id=row["current_job_id"],
                revision=row["revision"], created_at=_parse_time(row["created_at"]),
                updated_at=_parse_time(row["updated_at"]),
            )
        except (KeyError, ValidationError, RepositoryDataError):
            failed = True
        row = {}
        if failed or record is None:
            record = None
            raise RepositoryDataError("CORRUPT_RECORD")
        return record

    @staticmethod
    def _job_record(row: Mapping[str, object]) -> JobRecord:
        record: JobRecord | None = None
        failed = False
        try:
            record = JobRecord(
                id=row["id"], case_id=row["case_id"], status=row["status"],
                stage=row["stage"], progress=row["progress"],
                attempt_count=row["attempt_count"], max_attempts=row["max_attempts"],
                claimed_by=row["claimed_by"], claim_token=row["claim_token"],
                lease_expires_at=(
                    None if row["lease_expires_at"] is None
                    else _parse_time(row["lease_expires_at"])
                ),
                error=row["error"],
                created_at=_parse_time(row["created_at"]),
                updated_at=_parse_time(row["updated_at"]),
            )
        except (KeyError, ValidationError, RepositoryDataError):
            failed = True
        row = {}
        if failed or record is None:
            record = None
            raise RepositoryDataError("CORRUPT_RECORD")
        return record

    @staticmethod
    def _consultation_record(row: Mapping[str, object]) -> ConsultationRecord:
        record: ConsultationRecord | None = None
        transcript: object = None
        failed = False
        try:
            transcript = json.loads(str(row["transcript_json"]))
            if not isinstance(transcript, list) or any(
                not isinstance(item, str) for item in transcript
            ):
                raise ValueError
            record = ConsultationRecord(
                id=row["case_id"], case_id=row["case_id"],
                doctor_id=row["doctor_id"], transcript=transcript,
                doctor_notes=row["doctor_notes"], assessment=row["assessment"],
                plan=row["plan"], version=row["version"],
                saved_at=_parse_time(row["saved_at"]),
                completed_at=(
                    None if row["completed_at"] is None
                    else _parse_time(row["completed_at"])
                ),
            )
        except (
            KeyError, TypeError, ValueError, json.JSONDecodeError,
            ValidationError, RepositoryDataError,
        ):
            failed = True
        row = {}
        transcript = None
        if failed or record is None:
            record = None
            raise RepositoryDataError("CORRUPT_RECORD")
        return record

    @staticmethod
    def _legacy_consultation_record(
        row: Mapping[str, object],
    ) -> _LegacyConsultationRecord:
        record: _LegacyConsultationRecord | None = None
        transcript: object = None
        failed = False
        try:
            transcript = json.loads(str(row["transcript_json"]))
            if not isinstance(transcript, list) or any(
                not isinstance(item, str) for item in transcript
            ):
                raise ValueError
            record = _LegacyConsultationRecord(
                id=row["case_id"], case_id=row["case_id"],
                doctor_id=row["doctor_id"], transcript=transcript,
                doctor_notes=row["doctor_notes"], assessment=row["assessment"],
                plan=row["plan"], version=row["version"],
                saved_at=_parse_time(row["saved_at"]),
                completed_at=(
                    None if row["completed_at"] is None
                    else _parse_time(row["completed_at"])
                ),
            )
        except (
            KeyError, IndexError, TypeError, ValueError, json.JSONDecodeError,
            ValidationError, RepositoryDataError,
        ):
            failed = True
        row = {}
        transcript = None
        if failed or record is None:
            record = None
            raise RepositoryDataError("CORRUPT_RECORD")
        return record

    @staticmethod
    def _revision_record(row: Mapping[str, object]) -> RevisionRecord:
        record: RevisionRecord | None = None
        previous: object = None
        next_value: object = None
        failed = False
        try:
            previous = json.loads(str(row["previous_json"]))
            next_value = json.loads(str(row["next_json"]))
            if not isinstance(previous, str) or not isinstance(next_value, str):
                raise ValueError
            record = RevisionRecord(
                id=row["id"], case_id=row["case_id"], field=row["field"],
                previous_value=previous, next_value=next_value,
                reason=row["reason"], actor=row["actor"],
                created_at=_parse_time(row["created_at"]),
            )
        except (
            KeyError, TypeError, ValueError, json.JSONDecodeError,
            ValidationError, RepositoryDataError,
        ):
            failed = True
        row = {}
        previous = None
        next_value = None
        if failed or record is None:
            record = None
            raise RepositoryDataError("CORRUPT_RECORD")
        return record

    @staticmethod
    def _legacy_revision_record(row: Mapping[str, object]) -> _LegacyRevisionRecord:
        record: _LegacyRevisionRecord | None = None
        previous: object = None
        next_value: object = None
        failed = False
        try:
            previous = json.loads(str(row["previous_json"]))
            next_value = json.loads(str(row["next_json"]))
            if not isinstance(previous, str) or not isinstance(next_value, str):
                raise ValueError
            record = _LegacyRevisionRecord(
                id=row["id"], case_id=row["case_id"], field=row["field"],
                previous_value=previous, next_value=next_value,
                reason=row["reason"], actor=row["actor"],
                created_at=_parse_time(row["created_at"]),
            )
        except (
            KeyError, IndexError, TypeError, ValueError, json.JSONDecodeError,
            ValidationError, RepositoryDataError,
        ):
            failed = True
        row = {}
        previous = None
        next_value = None
        if failed or record is None:
            record = None
            raise RepositoryDataError("CORRUPT_RECORD")
        return record

    @staticmethod
    def _feedback_record(row: Mapping[str, object]) -> FeedbackRecord:
        record: FeedbackRecord | None = None
        failed = False
        try:
            record = FeedbackRecord(
                id=row["id"], case_id=row["case_id"],
                category=row["category"], target=row["target"],
                comment=row["comment"], actor=row["actor"],
                content_hash=row["content_hash"],
                created_at=_parse_time(row["created_at"]),
            )
        except (KeyError, ValidationError, RepositoryDataError):
            failed = True
        row = {}
        if failed or record is None:
            record = None
            raise RepositoryDataError("CORRUPT_RECORD")
        return record

    @staticmethod
    def _audit_record(row: Mapping[str, object]) -> AuditEventRecord:
        record: AuditEventRecord | None = None
        failed = False
        try:
            record = AuditEventRecord(
                id=row["id"], actor=row["actor"], action=row["action"],
                resource_type=row["resource_type"], resource_id=row["resource_id"],
                revision=row["revision"], request_id=row["request_id"],
                created_at=_parse_time(row["created_at"]),
            )
        except (KeyError, ValidationError, RepositoryDataError):
            failed = True
        row = {}
        if failed or record is None:
            record = None
            raise RepositoryDataError("CORRUPT_RECORD")
        return record

    @staticmethod
    def _critical_assessment_record(
        row: Mapping[str, object],
    ) -> CriticalAssessmentRecord:
        record: CriticalAssessmentRecord | None = None
        failed = False
        try:
            record = CriticalAssessmentRecord(
                id=row["id"], case_id=row["case_id"], mode=row["mode"],
                sufficient=bool(row["sufficient"]),
                missing_dimensions_json=row["missing_dimensions_json"],
                follow_up_prompts_json=row["follow_up_prompts_json"],
                confidence=row["confidence"], agent_version=row["agent_version"],
                round=row["round"], max_rounds=row["max_rounds"],
                notice=row["notice"], assessed_at=_parse_time(row["assessed_at"]),
            )
        except (KeyError, ValidationError, RepositoryDataError):
            failed = True
        row = {}
        if failed or record is None:
            record = None
            raise RepositoryDataError("CORRUPT_RECORD")
        return record

    @staticmethod
    def _clarification_exchange_record(
        row: Mapping[str, object],
    ) -> ClarificationExchangeRecord:
        record: ClarificationExchangeRecord | None = None
        failed = False
        try:
            record = ClarificationExchangeRecord(
                id=row["id"], case_id=row["case_id"],
                round=row["round"],
                prompts_json=row["prompts_json"],
                answers_json=row["answers_json"],
                appended_present_illness=row["appended_present_illness"],
                created_at=_parse_time(row["created_at"]),
            )
        except (KeyError, ValidationError, RepositoryDataError):
            failed = True
        row = {}
        if failed or record is None:
            record = None
            raise RepositoryDataError("CORRUPT_RECORD")
        return record
