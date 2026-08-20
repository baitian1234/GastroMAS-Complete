"""Strict patient-intake domain values without HTTP or persistence concerns."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .problems import ProblemException

PROFILE_INCOMPLETE = "PROFILE_INCOMPLETE"
_BIRTH_DATE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")


class PatientIntakeError(ProblemException):
    """Stable intake-domain failure that never embeds profile or complaint data."""

    code: Literal["PROFILE_INCOMPLETE"]

    def __init__(self, code: Literal["PROFILE_INCOMPLETE"] = PROFILE_INCOMPLETE) -> None:
        super().__init__(code)


class PatientMedicalRecord(BaseModel):
    """Strict route-ready projection of the minimal patient medical record."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        str_strip_whitespace=False,
        revalidate_instances="always",
    )

    case_id: str
    patient_name: str = Field(min_length=1, max_length=120)
    age: int = Field(ge=0, le=150)
    sex: Literal["男", "女"]
    chief_complaint: str = Field(min_length=1, max_length=500)
    present_illness: str = Field(default="", max_length=8_000)
    updated_at: datetime
    revision: int = Field(ge=0)

    @field_validator("case_id")
    @classmethod
    def require_canonical_case_id(cls, value: str) -> str:
        try:
            parsed = UUID(value)
        except (AttributeError, ValueError):
            raise ValueError("case_id must be a canonical UUIDv4") from None
        if parsed.version != 4 or str(parsed) != value:
            raise ValueError("case_id must be a canonical UUIDv4")
        return value

    @field_validator("updated_at")
    @classmethod
    def require_aware_updated_at(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("updated_at must be timezone-aware")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def require_normalized_text(self) -> Self:
        if (
            not self.patient_name.strip()
            or self.patient_name != self.patient_name.strip()
        ):
            raise ValueError("patient_name must be normalized")
        if (
            not self.chief_complaint.strip()
            or self.chief_complaint != self.chief_complaint.strip()
        ):
            raise ValueError("chief_complaint must be normalized")
        # present_illness may be empty (no clarifications yet); when present it
        # must be stripped so appended fragments never smuggle leading/trailing
        # whitespace into the EMR (decision B: 补问与病历一体化).
        if self.present_illness and self.present_illness != self.present_illness.strip():
            raise ValueError("present_illness must be normalized")
        return self


def age_on_case_creation(birth_date: object, case_created_at: datetime) -> int:
    """Return full years on the UTC case-creation date or fail closed."""

    if (
        type(birth_date) is not str
        or _BIRTH_DATE.fullmatch(birth_date) is None
        or not isinstance(case_created_at, datetime)
        or case_created_at.tzinfo is None
        or case_created_at.utcoffset() is None
    ):
        raise PatientIntakeError()
    try:
        born = date.fromisoformat(birth_date)
    except ValueError:
        raise PatientIntakeError() from None
    created = case_created_at.astimezone(UTC).date()
    if born > created:
        raise PatientIntakeError()
    age = created.year - born.year - (
        (created.month, created.day) < (born.month, born.day)
    )
    if not 0 <= age <= 150:
        raise PatientIntakeError()
    return age


__all__ = [
    "PROFILE_INCOMPLETE",
    "PatientIntakeError",
    "PatientMedicalRecord",
    "age_on_case_creation",
]
