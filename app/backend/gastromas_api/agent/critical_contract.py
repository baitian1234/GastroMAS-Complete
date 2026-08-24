"""Strict DTOs for the pre-diagnosis Critical Agent sufficiency gate.

These are the interface contracts the framework reserves for the Critical
Agent. Agent implementers consume ``CriticalAgentCase`` and produce
``SufficiencyVerdict``; the framework owns persistence, the patient loop, and
the HTTP surface. See ``app/docs/Criticle-Agent交接文档.md``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal, Self

from pydantic import Field, field_validator, model_validator

from ..patient_intake import PatientMedicalRecord
from .runtime import StrictAgentModel

#: Dimension taxonomy for missing-information reporting. Decision point G
#: removed the structured questionnaire, so dimensions like ``duration`` and
#: ``associated`` are now filled by Critical follow-ups rather than the form.
MissingDimensionName = Literal[
    "location",
    "quality",
    "duration",
    "severity",
    "onset",
    "aggravating",
    "associated",
    "context",
    "other",
]

FollowUpExpect = Literal["free_text", "single", "multi"]
MAX_FOLLOW_UP_PROMPTS = 3
MAX_FOLLOW_UP_OPTIONS = 12

#: Framework-level Critical Agent operating mode (mirrors ``Settings``).
CriticalAgentMode = Literal["stub", "rules", "llm", "disabled"]


class MissingDimension(StrictAgentModel):
    """One structured missing-information dimension for the patient-facing UI."""

    dimension: MissingDimensionName
    reason: str = Field(min_length=1, max_length=300)


class FollowUpPrompt(StrictAgentModel):
    """A patient-facing clarifying question. ``id`` is stable across rounds."""

    id: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    dimension: MissingDimensionName
    prompt_text: str = Field(min_length=1, max_length=500)
    expects: FollowUpExpect = "free_text"
    options: list[str] = Field(
        default_factory=list,
        max_length=MAX_FOLLOW_UP_OPTIONS,
    )

    @model_validator(mode="after")
    def validate_options_for_expectation(self) -> Self:
        normalized = [option.strip() for option in self.options]
        if any(not option for option in normalized):
            raise ValueError("follow-up options must be non-empty")
        if len(normalized) != len(set(normalized)):
            raise ValueError("follow-up options must be unique")
        if self.expects == "free_text" and normalized:
            raise ValueError("free_text follow-ups must not carry options")
        if self.expects in {"single", "multi"} and not normalized:
            raise ValueError("choice follow-ups must carry options")
        self.options = normalized
        return self


class SufficiencyVerdict(StrictAgentModel):
    """The Critical Agent's per-round, stateless assessment output.

    Implementers return only structured conclusions here: never raw model
    responses, internal reasoning, or audit fields. ``sufficient=true`` must
    carry no follow-ups; ``sufficient=false`` must carry at least one.
    """

    case_id: str = Field(min_length=1, max_length=128)
    sufficient: bool
    missing_dimensions: list[MissingDimension] = Field(
        default_factory=list, max_length=MAX_FOLLOW_UP_PROMPTS
    )
    follow_up_prompts: list[FollowUpPrompt] = Field(
        default_factory=list, max_length=MAX_FOLLOW_UP_PROMPTS
    )
    confidence: float = Field(ge=0, le=1)
    agent_version: str = Field(min_length=1, max_length=100)
    assessed_at: datetime

    @field_validator("assessed_at")
    @classmethod
    def require_aware_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("assessed_at must be timezone-aware")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def validate_prompt_consistency(self) -> Self:
        if self.sufficient and (
            self.missing_dimensions or self.follow_up_prompts
        ):
            raise ValueError(
                "sufficient verdicts must not carry missing dimensions or prompts"
            )
        if not self.sufficient and (
            not self.missing_dimensions or not self.follow_up_prompts
        ):
            raise ValueError(
                "insufficient verdicts must carry missing dimensions and prompts"
            )
        prompt_ids = [prompt.id for prompt in self.follow_up_prompts]
        if len(prompt_ids) != len(set(prompt_ids)):
            raise ValueError("follow_up_prompt ids must be unique")
        missing_names = {
            dimension.dimension for dimension in self.missing_dimensions
        }
        prompt_names = {prompt.dimension for prompt in self.follow_up_prompts}
        if missing_names != prompt_names:
            raise ValueError(
                "follow_up_prompt dimensions must match missing dimensions"
            )
        return self


class CriticalAgentCase(StrictAgentModel):
    """Per-round Critical Agent input: the full EMR with accumulated illness.

    ``medical_record.present_illness`` accumulates the patient's clarifying
    answers across rounds (decision point B); assess the whole record, not
    only ``chief_complaint``. No questionnaire fields are present (decision G).
    """

    case_id: str = Field(min_length=1, max_length=128)
    medical_record: PatientMedicalRecord


class ClarificationAnswer(StrictAgentModel):
    """One patient answer, keyed to the triggering ``FollowUpPrompt.id``."""

    prompt_id: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    value: str = Field(min_length=1, max_length=2_000)


class ClarificationExchange(StrictAgentModel):
    """One persisted clarification round, for history and round counting."""

    id: str = Field(min_length=1, max_length=128)
    case_id: str = Field(min_length=1, max_length=128)
    round: int = Field(ge=1)
    prompts: list[FollowUpPrompt] = Field(max_length=MAX_FOLLOW_UP_PROMPTS)
    answers: list[ClarificationAnswer] = Field(max_length=MAX_FOLLOW_UP_PROMPTS)
    appended_present_illness: str = Field(default="", max_length=8_000)
    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def require_aware_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("created_at must be timezone-aware")
        return value.astimezone(UTC)


class CriticalAssessment(StrictAgentModel):
    """Framework-level assessment result surfaced to the patient UI/submit gate.

    Wraps the agent's ``SufficiencyVerdict`` with framework concerns: the
    operating ``mode``, the current ``round`` versus ``max_rounds`` (decision E,
    0 = unlimited), and an optional patient-facing ``notice`` (e.g. the
    disabled-mode or round-limit warning, decision C/E).
    """

    case_id: str = Field(min_length=1, max_length=128)
    mode: CriticalAgentMode
    sufficient: bool
    missing_dimensions: list[MissingDimension] = Field(
        default_factory=list, max_length=MAX_FOLLOW_UP_PROMPTS
    )
    follow_up_prompts: list[FollowUpPrompt] = Field(
        default_factory=list, max_length=MAX_FOLLOW_UP_PROMPTS
    )
    confidence: float = Field(ge=0, le=1)
    agent_version: str = Field(min_length=1, max_length=100)
    assessed_at: datetime
    round: int = Field(ge=0)
    max_rounds: int = Field(ge=0)
    notice: str | None = Field(default=None, max_length=500)

    @field_validator("assessed_at")
    @classmethod
    def require_aware_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("assessed_at must be timezone-aware")
        return value.astimezone(UTC)


__all__ = [
    "CriticalAgentCase",
    "CriticalAgentMode",
    "CriticalAssessment",
    "ClarificationAnswer",
    "ClarificationExchange",
    "FollowUpExpect",
    "FollowUpPrompt",
    "MAX_FOLLOW_UP_OPTIONS",
    "MAX_FOLLOW_UP_PROMPTS",
    "MissingDimension",
    "MissingDimensionName",
    "SufficiencyVerdict",
]
