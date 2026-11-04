"""Framework-provided Critical Agent implementations.

``StubCriticalAgent`` remains a deterministic wiring stub. ``RulesCriticalAgent``
is an explicitly non-clinically-validated engineering heuristic, while
``LlmCriticalAgent`` uses the shared bounded typed-JSON provider seam. None of
these classes writes the database; the framework owns persistence and state.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from threading import Lock
from typing import Protocol, Self

from pydantic import Field, ValidationError, model_validator

from .critical import CriticalAgentError
from .critical_contract import (
    CriticalAgentCase,
    FollowUpPrompt,
    MAX_FOLLOW_UP_PROMPTS,
    MissingDimension,
    SufficiencyVerdict,
)
from .prompts import critical_prompt_for
from .provider import (
    MODEL_REQUEST_REJECTED,
    MODEL_RESPONSE_INVALID,
    ProviderError,
)
from .runtime import StrictAgentModel
from ..security import redact_clinical_text

STUB_AGENT_VERSION = "gastromas-critical-stub-v0"
RULES_AGENT_VERSION = "gastromas-critical-rules-v1"
LLM_AGENT_VERSION = "gastromas-critical-llm-v3-profiled"
DEFAULT_CRITICAL_TIMEOUT_SECONDS = 60.0
RAW_MAX_FOLLOW_UP_PROMPTS = 12

#: Stable follow-up prompts for the three core dimensions the stub requires.
#: Decision G removed the structured questionnaire, so duration/quality/location
#: are recovered through follow-ups rather than the form.
_STUB_PROMPTS: dict[str, FollowUpPrompt] = {
    "clarify_location": FollowUpPrompt(
        id="clarify_location",
        dimension="location",
        prompt_text="请问您是腹部的哪个区域不舒服？例如上腹、下腹、脐周，或指一个具体位置。",
        expects="free_text",
        options=[],
    ),
    "clarify_duration": FollowUpPrompt(
        id="clarify_duration",
        dimension="duration",
        prompt_text="这种不舒服大概持续多久了？例如几小时、几天、几周或几个月。",
        expects="free_text",
        options=[],
    ),
    "clarify_quality": FollowUpPrompt(
        id="clarify_quality",
        dimension="quality",
        prompt_text="请描述不适的性质，例如钝痛、绞痛、胀痛、烧灼感或隐痛。",
        expects="free_text",
        options=[],
    ),
}

_LOCATION_HINTS = (
    "上腹", "下腹", "脐周", "左上", "左下", "右上", "右下", "剑突", "季肋",
    "盆腔", "腹部哪个", "哪里", "哪个位置", "具体位置",
)
_DURATION_HINTS = (
    "天", "周", "月", "年", "小时", "日", "持续", "多久", "半个月", "一周",
)
_QUALITY_HINTS = (
    "钝痛", "绞痛", "胀痛", "烧灼", "隐痛", "刺痛", "阵发", "持续性",
    "窜痛", "拧着痛", "火辣", "发热样",
)

_PAIN_HINTS = (
    "痛", "疼", "绞", "刺痛", "隐痛", "胀痛", "钝痛", "放射痛",
)
_SPECIFIC_LOCATION_HINTS = (
    "上腹", "下腹", "脐周", "左上腹", "左下腹", "右上腹", "右下腹",
    "剑突下", "季肋", "胃部", "肚脐", "盆腔",
)
_NON_PAIN_DETAIL_HINTS = (
    "每天", "每次", "次数", "频繁", "反复", "大量", "少量", "喷射",
    "水样", "稀便", "黏液", "便血", "黑便", "餐后", "空腹", "夜间",
    "发热", "乏力", "体重", "食欲", "进食", "饮水", "加重", "缓解",
)
_DURATION_PATTERN = re.compile(
    r"(?:\d+|[一二三四五六七八九十百半两数几]+)\s*"
    r"(?:分钟|小时|天|日|周|星期|个月|月|年)"
)

_RULE_PROMPTS: dict[str, FollowUpPrompt] = {
    **_STUB_PROMPTS,
    "clarify_other": FollowUpPrompt(
        id="clarify_other",
        dimension="other",
        prompt_text="请再具体描述这种不舒服，例如发生频率、对进食饮水的影响，以及还有没有其他伴随症状。",
        expects="free_text",
        options=[],
    ),
    "clarify_associated": FollowUpPrompt(
        id="clarify_associated",
        dimension="associated",
        prompt_text="除了刚才描述的不适，是否还伴有腹痛、发热、呕吐、便血、黑便或明显乏力？",
        expects="free_text",
        options=[],
    ),
}


def _profile_prompts(profile: str) -> dict[str, FollowUpPrompt]:
    critical_prompt_for(profile)  # Validate the explicit selector.
    if profile == "pediatric_gastro":
        return _RULE_PROMPTS
    replacements = {
        "clarify_location": "请说明不适的具体位置，例如左胸、右胸、胸骨后，或描述实际不适区域。" if profile == "chest" else "请说明不适的具体位置或受影响的身体部位。",
        "clarify_quality": "请描述不适的性质，例如胸闷、刺痛、闷痛，以及是否与呼吸或活动有关。" if profile == "chest" else "请描述不适的性质及其对日常活动的影响。",
        "clarify_other": "请具体描述发生频率、对呼吸和活动的影响，以及伴随症状。" if profile == "chest" else "请具体描述发生频率、对日常活动的影响，以及伴随症状。",
        "clarify_associated": "是否还伴有咳嗽、发热、咳痰、咯血、胸痛或呼吸困难？" if profile == "chest" else "除了当前不适，是否还有其他伴随症状？",
    }
    return {key: prompt.model_copy(update={"prompt_text": replacements.get(key, prompt.prompt_text)}) for key, prompt in _RULE_PROMPTS.items()}


def _profile_locations(profile: str) -> tuple[str, ...]:
    if profile == "pediatric_gastro":
        return _SPECIFIC_LOCATION_HINTS
    chest = ("左胸", "右胸", "胸骨后", "胸前", "胸部", "胸背", "肋间")
    return chest if profile == "chest" else (*chest, *_SPECIFIC_LOCATION_HINTS, "头部", "背部", "四肢")


class _CriticalLlmOutput(StrictAgentModel):
    """Model-produced fields only; framework-owned metadata is injected later."""

    sufficient: bool
    missing_dimensions: list[MissingDimension] = Field(max_length=20)
    follow_up_prompts: list[FollowUpPrompt] = Field(
        max_length=RAW_MAX_FOLLOW_UP_PROMPTS
    )
    confidence: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def validate_raw_consistency(self) -> Self:
        if self.sufficient and (
            self.missing_dimensions or self.follow_up_prompts
        ):
            raise ValueError("sufficient raw output must be empty")
        if not self.sufficient and (
            not self.missing_dimensions or not self.follow_up_prompts
        ):
            raise ValueError("insufficient raw output must carry follow-ups")
        if {item.dimension for item in self.missing_dimensions} != {
            item.dimension for item in self.follow_up_prompts
        }:
            raise ValueError("raw dimensions must match prompts")
        return self


class _TypedJsonProvider(Protocol):
    def complete_typed(
        self,
        *,
        system_prompt: str,
        payload: dict[str, object],
        response_model: type[StrictAgentModel],
        timeout_seconds: float | None = None,
    ) -> object: ...


def _stub_text(case: CriticalAgentCase) -> str:
    record = case.medical_record
    return f"{record.chief_complaint} {record.present_illness}".strip()


def _normalized_followups(
    missing: list[MissingDimension],
    prompts: list[FollowUpPrompt],
) -> tuple[list[MissingDimension], list[FollowUpPrompt]]:
    selected_prompts = list(prompts[:MAX_FOLLOW_UP_PROMPTS])
    selected_dimensions = {item.dimension for item in selected_prompts}
    selected_missing = [
        item for item in missing if item.dimension in selected_dimensions
    ]
    return selected_missing, selected_prompts


class StubCriticalAgent:
    """Deterministic keyword stub. Wiring tests only — not a medical judgment."""

    agent_version = STUB_AGENT_VERSION

    def __init__(self, *, profile: str = "pediatric_gastro") -> None:
        self._profile = profile
        self._prompts = _profile_prompts(profile)

    def close(self) -> None:
        return None

    def assess(self, case: CriticalAgentCase) -> SufficiencyVerdict:
        text = _stub_text(case)
        missing: list[MissingDimension] = []
        prompts: list[FollowUpPrompt] = []
        locations = _LOCATION_HINTS if self._profile == "pediatric_gastro" else _profile_locations(self._profile)
        if not any(hint in text for hint in locations):
            missing.append(
                MissingDimension(dimension="location", reason="未提及不适部位")
            )
            prompts.append(self._prompts["clarify_location"])
        if not any(hint in text for hint in _DURATION_HINTS):
            missing.append(
                MissingDimension(dimension="duration", reason="未提及持续时长")
            )
            prompts.append(self._prompts["clarify_duration"])
        if not any(hint in text for hint in _QUALITY_HINTS):
            missing.append(
                MissingDimension(dimension="quality", reason="未提及疼痛性质")
            )
            prompts.append(self._prompts["clarify_quality"])
        sufficient = not missing
        return SufficiencyVerdict(
            case_id=case.case_id,
            sufficient=sufficient,
            missing_dimensions=missing,
            follow_up_prompts=[] if sufficient else prompts,
            confidence=1.0 if sufficient else 0.3,
            agent_version=self.agent_version,
            assessed_at=datetime.now(UTC),
        )


class RulesCriticalAgent:
    """Deterministic engineering heuristic; not clinically validated judgment."""

    agent_version = RULES_AGENT_VERSION

    def __init__(self, *, min_complaint_chars: int = 8, profile: str = "pediatric_gastro") -> None:
        if (
            type(min_complaint_chars) is not int
            or not 0 <= min_complaint_chars <= 500
        ):
            raise ValueError("min_complaint_chars must be an integer from 0 to 500")
        self._min_complaint_chars = min_complaint_chars
        self._profile = profile
        self._prompts = _profile_prompts(profile)

    def close(self) -> None:
        return None

    def assess(self, case: CriticalAgentCase) -> SufficiencyVerdict:
        text = re.sub(r"\s+", "", _stub_text(case))
        missing: list[MissingDimension] = []
        prompts: list[FollowUpPrompt] = []

        def add(dimension: str, reason: str, prompt_id: str) -> None:
            if any(item.dimension == dimension for item in missing):
                return
            missing.append(MissingDimension(dimension=dimension, reason=reason))  # type: ignore[arg-type]
            prompts.append(self._prompts[prompt_id])

        pain_related = any(hint in text for hint in _PAIN_HINTS)
        has_duration = bool(_DURATION_PATTERN.search(text)) or any(
            hint in text for hint in ("昨天", "昨晚", "今天", "今早", "刚刚", "近期", "持续")
        )
        if pain_related:
            if not any(hint in text for hint in _profile_locations(self._profile)):
                add("location", "疼痛的具体部位尚不明确", "clarify_location")
            if not any(hint in text for hint in _QUALITY_HINTS):
                add("quality", "疼痛性质尚不明确", "clarify_quality")
        elif not any(hint in text for hint in _NON_PAIN_DETAIL_HINTS):
            add("associated", "非疼痛不适缺少频率、影响或伴随症状", "clarify_associated")
        if not has_duration:
            add("duration", "不适持续时间尚不明确", "clarify_duration")
        if len(text) < self._min_complaint_chars:
            add("other", "当前描述过短，缺少可用于判断的具体信息", "clarify_other")

        sufficient = not missing
        missing, prompts = _normalized_followups(missing, prompts)
        return SufficiencyVerdict(
            case_id=case.case_id,
            sufficient=sufficient,
            missing_dimensions=missing,
            follow_up_prompts=[] if sufficient else prompts,
            confidence=0.9 if sufficient else 0.65,
            agent_version=self.agent_version,
            assessed_at=datetime.now(UTC),
        )


class LlmCriticalAgent:
    """Bounded LLM sufficiency evaluator with trusted framework metadata."""

    agent_version = LLM_AGENT_VERSION

    def __init__(
        self,
        provider: _TypedJsonProvider,
        *,
        timeout_seconds: float = DEFAULT_CRITICAL_TIMEOUT_SECONDS,
        close_provider: bool = False,
        profile: str = "pediatric_gastro",
    ) -> None:
        if not isinstance(timeout_seconds, (int, float)) or not 0 < float(
            timeout_seconds
        ) <= 60:
            raise ValueError("timeout_seconds must be between 0 and 60")
        if not callable(getattr(provider, "complete_typed", None)):
            raise ValueError("provider does not expose complete_typed")
        self._provider = provider
        self._system_prompt = critical_prompt_for(profile)
        self._timeout_seconds = float(timeout_seconds)
        self._close_provider = close_provider
        self._closed = False
        self._close_lock = Lock()

    def close(self) -> None:
        if not self._close_provider:
            return
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
        try:
            close = getattr(self._provider, "close")
        except Exception:
            return
        if not callable(close):
            return
        try:
            close()
        except Exception:
            return

    def assess(self, case: CriticalAgentCase) -> SufficiencyVerdict:
        record = case.medical_record
        try:
            complaint, _ = redact_clinical_text(record.chief_complaint)
            present_illness, _ = redact_clinical_text(record.present_illness)
        except (TypeError, ValueError):
            raise CriticalAgentError("CRITICAL_AGENT_RESPONSE_INVALID") from None

        payload: dict[str, object] = {
            "medical_record": {
                "age": record.age,
                "sex": record.sex,
                "chief_complaint": complaint,
                "present_illness": present_illness,
            }
        }
        try:
            raw = self._provider.complete_typed(
                system_prompt=self._system_prompt,
                payload=payload,
                response_model=_CriticalLlmOutput,
                timeout_seconds=self._timeout_seconds,
            )
            model_output = _CriticalLlmOutput.model_validate(raw)
            missing, prompts = _normalized_followups(
                model_output.missing_dimensions,
                model_output.follow_up_prompts,
            )
            verdict = SufficiencyVerdict(
                case_id=case.case_id,
                sufficient=model_output.sufficient,
                missing_dimensions=missing,
                follow_up_prompts=prompts,
                confidence=model_output.confidence,
                agent_version=self.agent_version,
                assessed_at=datetime.now(UTC),
            )
        except ProviderError as error:
            code = (
                "CRITICAL_AGENT_RESPONSE_INVALID"
                if error.code in {MODEL_RESPONSE_INVALID, MODEL_REQUEST_REJECTED}
                else "CRITICAL_AGENT_UNAVAILABLE"
            )
            raise CriticalAgentError(code) from None  # type: ignore[arg-type]
        except ValidationError:
            raise CriticalAgentError("CRITICAL_AGENT_RESPONSE_INVALID") from None
        except CriticalAgentError:
            raise
        except Exception:
            raise CriticalAgentError("CRITICAL_AGENT_UNAVAILABLE") from None
        finally:
            payload = {}
        return verdict


__all__ = [
    "LLM_AGENT_VERSION",
    "LlmCriticalAgent",
    "DEFAULT_CRITICAL_TIMEOUT_SECONDS",
    "RULES_AGENT_VERSION",
    "RulesCriticalAgent",
    "STUB_AGENT_VERSION",
    "StubCriticalAgent",
]
