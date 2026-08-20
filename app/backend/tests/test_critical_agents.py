from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from gastromas_api.agent.critical import CriticalAgentError
from gastromas_api.agent.critical_contract import (
    CriticalAgentCase,
    FollowUpPrompt,
    MissingDimension,
    SufficiencyVerdict,
)
from gastromas_api.agent.critical_stub import (
    LLM_AGENT_VERSION,
    LlmCriticalAgent,
    RulesCriticalAgent,
)
from gastromas_api.agent.provider import JsonLlmClient, ProviderError
from gastromas_api.agent.runtime import StrictAgentModel
from gastromas_api.config import Settings
from gastromas_api.patient_intake import PatientMedicalRecord
from gastromas_api.runtime_factory import build_critical_agent


def critical_case(
    complaint: str,
    *,
    present_illness: str = "",
) -> CriticalAgentCase:
    case_id = str(uuid4())
    return CriticalAgentCase(
        case_id=case_id,
        medical_record=PatientMedicalRecord(
            case_id=case_id,
            patient_name="测试患者",
            age=36,
            sex="女",
            chief_complaint=complaint,
            present_illness=present_illness,
            updated_at=datetime.now(UTC),
            revision=1,
        ),
    )


def test_rules_accepts_documented_complete_pain_example() -> None:
    verdict = RulesCriticalAgent().assess(
        critical_case("上腹钝痛 3 天，餐后加重")
    )

    assert verdict.sufficient is True
    assert verdict.missing_dimensions == []
    assert verdict.follow_up_prompts == []


def test_rules_rejects_short_pain_example_with_patient_followups() -> None:
    verdict = RulesCriticalAgent().assess(critical_case("肚子疼"))

    assert verdict.sufficient is False
    assert {item.dimension for item in verdict.missing_dimensions} >= {
        "location",
        "quality",
        "duration",
    }
    assert all(prompt.prompt_text.endswith(("。", "？")) for prompt in verdict.follow_up_prompts)


def test_rules_do_not_force_pain_location_or_quality_onto_non_pain_symptoms() -> None:
    verdict = RulesCriticalAgent().assess(critical_case("恶心呕吐三天"))

    missing = {item.dimension for item in verdict.missing_dimensions}
    assert "location" not in missing
    assert "quality" not in missing
    assert missing


def test_rules_factory_consumes_minimum_complaint_length() -> None:
    agent = build_critical_agent(
        Settings(
            critical_agent_mode="rules",
            critical_agent_min_complaint_chars=30,
        )
    )

    assert isinstance(agent, RulesCriticalAgent)
    verdict = agent.assess(critical_case("上腹钝痛 3 天，餐后加重"))
    assert verdict.sufficient is False
    assert "other" in {
        dimension.dimension for dimension in verdict.missing_dimensions
    }


class CapturingTypedProvider:
    def __init__(self, result: object) -> None:
        self.result = result
        self.calls: list[dict[str, object]] = []

    def complete_typed(self, **kwargs: object) -> object:
        self.calls.append(kwargs)
        response_model = kwargs["response_model"]
        return response_model.model_validate(self.result)  # type: ignore[union-attr]


def test_llm_agent_uses_redacted_typed_payload_and_trusted_metadata() -> None:
    provider = CapturingTypedProvider(
        {
            "sufficient": True,
            "missing_dimensions": [],
            "follow_up_prompts": [],
            "confidence": 0.87,
        }
    )
    case = critical_case("姓名: 李雷，上腹钝痛 3 天，餐后加重")

    verdict = LlmCriticalAgent(provider).assess(case)  # type: ignore[arg-type]

    assert verdict.case_id == case.case_id
    assert verdict.agent_version == LLM_AGENT_VERSION
    assert verdict.sufficient is True
    assert provider.calls[0]["timeout_seconds"] == 8.0
    payload = provider.calls[0]["payload"]
    assert "李雷" not in repr(payload)
    assert "测试患者" not in repr(payload)
    assert case.case_id not in repr(payload)


def test_llm_agent_rejects_mismatched_missing_and_prompt_dimensions() -> None:
    provider = CapturingTypedProvider(
        {
            "sufficient": False,
            "missing_dimensions": [
                {"dimension": "duration", "reason": "未说明时间"}
            ],
            "follow_up_prompts": [
                {
                    "id": "clarify_location",
                    "dimension": "location",
                    "prompt_text": "具体哪里不舒服？",
                    "expects": "free_text",
                    "options": [],
                }
            ],
            "confidence": 0.5,
        }
    )

    with pytest.raises(CriticalAgentError) as invalid:
        LlmCriticalAgent(provider).assess(critical_case("腹痛"))  # type: ignore[arg-type]

    assert invalid.value.code == "CRITICAL_AGENT_RESPONSE_INVALID"


def test_llm_agent_maps_provider_unavailable_without_exposing_payload() -> None:
    class UnavailableProvider:
        def complete_typed(self, **_kwargs: object) -> object:
            raise ProviderError("MODEL_PROVIDER_UNAVAILABLE")

    with pytest.raises(CriticalAgentError) as unavailable:
        LlmCriticalAgent(UnavailableProvider()).assess(critical_case("腹痛"))  # type: ignore[arg-type]

    assert unavailable.value.code == "CRITICAL_AGENT_UNAVAILABLE"
    assert unavailable.value.__cause__ is None


def test_sufficiency_contract_rejects_duplicate_prompt_ids() -> None:
    missing = [MissingDimension(dimension="duration", reason="未说明时间")]
    prompt = FollowUpPrompt(
        id="clarify_duration",
        dimension="duration",
        prompt_text="持续多久了？",
    )

    with pytest.raises(ValidationError):
        SufficiencyVerdict(
            case_id=str(uuid4()),
            sufficient=False,
            missing_dimensions=missing,
            follow_up_prompts=[prompt, prompt],
            confidence=0.5,
            agent_version="test-v1",
            assessed_at=datetime.now(UTC),
        )


class TypedProbe(StrictAgentModel):
    verdict: Literal["ok"]


def wire_json(content: dict[str, object]) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {
                        "content": json.dumps(content, ensure_ascii=False),
                        "reasoning_content": "private",
                    }
                }
            ]
        },
    )


def test_provider_typed_json_seam_returns_only_validated_model() -> None:
    client = JsonLlmClient(
        api_key=SecretStr("unit-test-secret"),
        transport=httpx.MockTransport(lambda _request: wire_json({"verdict": "ok"})),
        max_attempts=1,
    )

    result = client.complete_typed(
        system_prompt="Return one strict JSON object.",
        payload={"case_text": "腹痛"},
        response_model=TypedProbe,
        timeout_seconds=8.0,
    )

    assert result == TypedProbe(verdict="ok")


def test_provider_typed_json_seam_rejects_extra_raw_fields() -> None:
    client = JsonLlmClient(
        api_key=SecretStr("unit-test-secret"),
        transport=httpx.MockTransport(
            lambda _request: wire_json(
                {"verdict": "ok", "raw_response": "private"}
            )
        ),
        max_attempts=1,
    )

    with pytest.raises(ProviderError) as invalid:
        client.complete_typed(
            system_prompt="Return one strict JSON object.",
            payload={"case_text": "腹痛"},
            response_model=TypedProbe,
            timeout_seconds=8.0,
        )

    assert invalid.value.code == "MODEL_RESPONSE_INVALID"


def test_llm_factory_passes_critical_specific_timeout() -> None:
    provider = CapturingTypedProvider(
        {
            "sufficient": True,
            "missing_dimensions": [],
            "follow_up_prompts": [],
            "confidence": 0.8,
        }
    )
    agent = build_critical_agent(
        Settings(
            critical_agent_mode="llm",
            critical_agent_timeout_seconds=3.5,
        ),
        provider=provider,
    )

    assert isinstance(agent, LlmCriticalAgent)
    agent.assess(critical_case("上腹钝痛三天"))
    assert provider.calls[0]["timeout_seconds"] == 3.5
