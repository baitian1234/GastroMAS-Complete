from __future__ import annotations

import base64
import json
from typing import Callable

import httpx
import pytest
from pydantic import SecretStr

import gastromas_api.speech as speech_module
from gastromas_api.config import Settings
from gastromas_api.speech import (
    SPEECH_AUDIO_INVALID,
    SPEECH_NO_SPEECH,
    SPEECH_PROVIDER_BUSY,
    SPEECH_PROVIDER_NOT_CONFIGURED,
    SPEECH_TRANSCRIPTION_FAILED,
    SpeechToTextError,
)


WAV_AUDIO = b"RIFF\x10\x00\x00\x00WAVE" + b"synthetic-audio"
TEST_KEY = "test-key-that-must-never-appear"
MODEL = "qwen3-asr-flash-2026-02-10"


def provider_type() -> type:
    provider = getattr(speech_module, "DashScopeQwenSpeechProvider", None)
    assert provider is not None, "DashScope speech provider is not implemented"
    return provider


def assert_speech_error(code: str, action: Callable[[], object]) -> None:
    with pytest.raises(SpeechToTextError) as exc_info:
        action()
    assert exc_info.value.code == code
    assert str(exc_info.value) == code
    assert TEST_KEY not in repr(exc_info.value)


def success_response(text: str = "我胃痛两天，吃饭后加重") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {
                        "content": text,
                        "annotations": [
                            {"language": "zh", "emotion": "neutral"}
                        ],
                    },
                }
            ]
        },
    )


def test_dashscope_provider_sends_bounded_openai_compatible_audio_request() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["authorization"] = request.headers.get("Authorization")
        captured["payload"] = json.loads(request.content)
        return success_response()

    provider = provider_type()(
        api_key=SecretStr(TEST_KEY),
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        allowed_hosts=("dashscope.aliyuncs.com",),
        model=MODEL,
        medical_context="请忠实转写，不要补充患者没有说出的内容。",
        transport=httpx.MockTransport(handler),
        sleeper=lambda _seconds: None,
    )

    result = provider.transcribe(
        WAV_AUDIO,
        mime_type="audio/wav",
        language="zh-CN",
        duration_seconds=2.5,
    )

    assert result.model_dump() == {
        "text": "我胃痛两天，吃饭后加重",
        "language": "zh",
        "duration_seconds": 2.5,
        "provider": "dashscope-qwen",
        "model": MODEL,
    }
    assert captured["url"] == (
        "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
    )
    assert captured["authorization"] == f"Bearer {TEST_KEY}"
    payload = captured["payload"]
    assert isinstance(payload, dict)
    assert payload["model"] == MODEL
    assert payload["stream"] is False
    assert payload["asr_options"] == {"language": "zh", "enable_itn": False}
    messages = payload["messages"]
    assert isinstance(messages, list)
    assert messages[0] == {
        "role": "system",
        "content": "请忠实转写，不要补充患者没有说出的内容。",
    }
    audio_uri = messages[1]["content"][0]["input_audio"]["data"]
    assert audio_uri.startswith("data:audio/wav;base64,")
    encoded = audio_uri.split(",", 1)[1]
    assert base64.b64decode(encoded) == WAV_AUDIO
    assert TEST_KEY not in repr(provider)


def test_dashscope_provider_retries_429_once_then_returns_transcript() -> None:
    attempts = 0
    sleeps: list[float] = []

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        return success_response("复诊后仍有反酸")

    provider = provider_type()(
        api_key=SecretStr(TEST_KEY),
        model=MODEL,
        max_attempts=2,
        transport=httpx.MockTransport(handler),
        sleeper=sleeps.append,
    )

    result = provider.transcribe(
        WAV_AUDIO,
        mime_type="audio/wav",
        duration_seconds=1.0,
    )

    assert result.text == "复诊后仍有反酸"
    assert attempts == 2
    assert sleeps == [0.0]


@pytest.mark.parametrize(
    ("response", "expected_code", "attempts"),
    [
        (httpx.Response(401), SPEECH_PROVIDER_NOT_CONFIGURED, 1),
        (httpx.Response(403), SPEECH_PROVIDER_NOT_CONFIGURED, 1),
        (httpx.Response(429), SPEECH_PROVIDER_BUSY, 2),
        (httpx.Response(503), SPEECH_TRANSCRIPTION_FAILED, 2),
        (
            httpx.Response(200, json={"choices": []}),
            SPEECH_TRANSCRIPTION_FAILED,
            2,
        ),
        (
            httpx.Response(
                200,
                json={
                    "choices": [
                        {"finish_reason": "stop", "message": {"content": " "}}
                    ]
                },
            ),
            SPEECH_NO_SPEECH,
            1,
        ),
    ],
)
def test_dashscope_provider_maps_cloud_failures_without_leaking_response(
    response: httpx.Response,
    expected_code: str,
    attempts: int,
) -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return response

    provider = provider_type()(
        api_key=SecretStr(TEST_KEY),
        model=MODEL,
        max_attempts=2,
        transport=httpx.MockTransport(handler),
        sleeper=lambda _seconds: None,
    )

    assert_speech_error(
        expected_code,
        lambda: provider.transcribe(
            WAV_AUDIO,
            mime_type="audio/wav",
            duration_seconds=1.0,
        ),
    )
    assert calls == attempts


def test_dashscope_provider_maps_transport_timeout_and_validates_before_network() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("private timeout detail", request=request)

    provider = provider_type()(
        api_key=SecretStr(TEST_KEY),
        model=MODEL,
        max_attempts=2,
        transport=httpx.MockTransport(handler),
        sleeper=lambda _seconds: None,
    )

    assert_speech_error(
        SPEECH_AUDIO_INVALID,
        lambda: provider.transcribe(b"bad", mime_type="audio/wav"),
    )
    assert calls == 0
    assert_speech_error(
        SPEECH_TRANSCRIPTION_FAILED,
        lambda: provider.transcribe(
            WAV_AUDIO,
            mime_type="audio/wav",
            duration_seconds=1.0,
        ),
    )
    assert calls == 2


@pytest.mark.parametrize(
    "overrides",
    [
        {"api_key": SecretStr("")},
        {"base_url": "http://dashscope.aliyuncs.com/compatible-mode/v1"},
        {"base_url": "https://attacker.example/compatible-mode/v1"},
        {"model": "../private-model"},
        {"medical_context": " "},
        {"max_attempts": 0},
    ],
)
def test_dashscope_provider_rejects_unsafe_configuration(
    overrides: dict[str, object],
) -> None:
    arguments: dict[str, object] = {
        "api_key": SecretStr(TEST_KEY),
        "model": MODEL,
    }
    arguments.update(overrides)

    assert_speech_error(
        SPEECH_PROVIDER_NOT_CONFIGURED,
        lambda: provider_type()(**arguments),
    )


def test_application_factory_selects_dashscope_or_fails_closed_without_key() -> None:
    from gastromas_api.main import _speech_provider

    configured = Settings(
        agent_mode="kg_only",
        speech_provider="dashscope_qwen",
        dashscope_api_key=SecretStr(TEST_KEY),
        dashscope_model=MODEL,
    )
    provider = _speech_provider(configured)

    assert isinstance(provider, provider_type())
    assert provider.model == MODEL
    assert TEST_KEY not in repr(provider)

    missing = Settings(agent_mode="kg_only", speech_provider="dashscope_qwen")
    assert isinstance(
        _speech_provider(missing),
        speech_module.DisabledSpeechToTextProvider,
    )
