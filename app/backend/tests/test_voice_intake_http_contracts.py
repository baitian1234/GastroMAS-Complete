import asyncio
import json
from datetime import UTC, datetime

import pytest
from fastapi import FastAPI, Response
from fastapi.testclient import TestClient
from pydantic import ValidationError

from gastromas_api.api_models import (
    PatientIntakeRequest,
    PatientMedicalRecordView,
    SpeechTranscriptionView,
)
from gastromas_api.config import Settings
from gastromas_api.http_security import ApiBoundaryMiddleware


CASE_ID = "9fd9fdfd-43db-4977-891b-54dc459d8cf7"
TRANSCRIPTION_ID = "e09b6bcc-ffb8-45cc-9ccd-91a54fe6757a"
SPEECH_PATH = f"/api/v1/patient/cases/{CASE_ID}/speech/transcriptions"


def test_patient_intake_request_is_trimmed_strict_and_camel_case_only() -> None:
    request = PatientIntakeRequest.model_validate(
        {
            "chiefComplaint": "  右上腹胀痛三天  ",
            "expectedRevision": 2,
            "source": "voice",
            "transcriptionId": TRANSCRIPTION_ID,
        }
    )

    assert request.chief_complaint == "右上腹胀痛三天"
    assert request.expected_revision == 2
    assert request.model_dump(mode="json", by_alias=True) == {
        "chiefComplaint": "右上腹胀痛三天",
        "expectedRevision": 2,
        "source": "voice",
        "transcriptionId": TRANSCRIPTION_ID,
    }

    invalid_payloads = (
        {
            "chief_complaint": "腹痛",
            "expectedRevision": 2,
            "source": "text",
        },
        {
            "chiefComplaint": "   ",
            "expectedRevision": 2,
            "source": "text",
        },
        {
            "chiefComplaint": "腹痛",
            "expectedRevision": True,
            "source": "text",
        },
        {
            "chiefComplaint": "腹痛",
            "expectedRevision": 2,
            "source": "audio",
        },
        {
            "chiefComplaint": "腹痛",
            "expectedRevision": 2,
            "source": "voice",
            "transcriptionId": "not-a-uuid4",
        },
        {
            "chiefComplaint": "腹痛",
            "expectedRevision": 2,
            "source": "text",
            "patientName": "不应由客户端提交",
        },
    )
    for payload in invalid_payloads:
        with pytest.raises(ValidationError):
            PatientIntakeRequest.model_validate(payload)


def test_voice_intake_response_models_serialize_exact_camel_case_fields() -> None:
    updated_at = datetime(2026, 8, 16, 9, 30, tzinfo=UTC)
    record = PatientMedicalRecordView(
        case_id=CASE_ID,
        patient_name="王小明",
        age=36,
        sex="\u7537",
        chief_complaint="右上腹胀痛三天",
        present_illness="上腹钝痛，餐后加重，已持续三天",
        revision=3,
        updated_at=updated_at,
    )
    transcription = SpeechTranscriptionView(
        transcription_id=TRANSCRIPTION_ID,
        text="右上腹胀痛三天",
        language="zh",
        duration_ms=4_250,
    )

    assert record.model_dump(mode="json", by_alias=True) == {
        "caseId": CASE_ID,
        "patientName": "王小明",
        "age": 36,
        "sex": "\u7537",
        "chiefComplaint": "右上腹胀痛三天",
        "presentIllness": "上腹钝痛，餐后加重，已持续三天",
        "revision": 3,
        "updatedAt": "2026-08-16T09:30:00Z",
    }
    assert transcription.model_dump(mode="json", by_alias=True) == {
        "transcriptionId": TRANSCRIPTION_ID,
        "text": "右上腹胀痛三天",
        "language": "zh",
        "durationMs": 4_250,
        "status": "completed",
    }


def make_voice_boundary_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(
        ApiBoundaryMiddleware,
        max_body_bytes=64,
        max_speech_body_bytes=256,
    )

    @app.post("/api/v1/ordinary")
    async def ordinary() -> Response:
        return Response(status_code=204)

    @app.post(SPEECH_PATH)
    @app.put(SPEECH_PATH)
    @app.post(f"{SPEECH_PATH}/")
    async def speech() -> Response:
        return Response(status_code=204)

    return app


def test_only_exact_speech_transcription_post_receives_the_larger_body_limit() -> None:
    medium_body = b"x" * 128
    with TestClient(make_voice_boundary_app()) as client:
        ordinary = client.post("/api/v1/ordinary", content=medium_body)
        speech = client.post(SPEECH_PATH, content=medium_body)
        speech_put = client.put(SPEECH_PATH, content=medium_body)
        trailing_slash = client.post(f"{SPEECH_PATH}/", content=medium_body)
        oversized_speech = client.post(SPEECH_PATH, content=b"x" * 257)

    assert ordinary.status_code == 413
    assert ordinary.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"
    assert speech.status_code == 204
    assert speech_put.status_code == 413
    assert speech_put.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"
    assert trailing_slash.status_code == 413
    assert trailing_slash.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"
    assert oversized_speech.status_code == 413
    assert oversized_speech.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


def test_busy_speech_boundary_rejects_before_reading_patient_audio() -> None:
    async def scenario() -> tuple[int, int, list[dict[str, object]]]:
        app_calls = 0
        receive_calls = 0
        messages: list[dict[str, object]] = []

        async def inner_app(_scope: object, _receive: object, _send: object) -> None:
            nonlocal app_calls
            app_calls += 1

        boundary = ApiBoundaryMiddleware(
            inner_app,
            max_body_bytes=64,
            max_speech_body_bytes=256,
            max_speech_concurrency=1,
        )
        boundary._active_speech_requests = 1  # noqa: SLF001

        async def receive() -> dict[str, object]:
            nonlocal receive_calls
            receive_calls += 1
            return {
                "type": "http.request",
                "body": b"private patient audio",
                "more_body": False,
            }

        async def send(message: dict[str, object]) -> None:
            messages.append(message)

        await boundary(
            {
                "type": "http",
                "method": "POST",
                "path": SPEECH_PATH,
                "headers": [],
            },
            receive,  # type: ignore[arg-type]
            send,  # type: ignore[arg-type]
        )
        return app_calls, receive_calls, messages

    app_calls, receive_calls, messages = asyncio.run(scenario())

    assert app_calls == 0
    assert receive_calls == 0
    start = next(
        message for message in messages if message["type"] == "http.response.start"
    )
    body = next(
        message for message in messages if message["type"] == "http.response.body"
    )
    assert start["status"] == 503
    payload = json.loads(body["body"])  # type: ignore[arg-type]
    assert payload["error"]["code"] == "SPEECH_UNAVAILABLE"


def test_speech_boundary_times_out_slow_upload_and_releases_slot() -> None:
    async def scenario() -> tuple[int, int, list[dict[str, object]]]:
        app_calls = 0
        messages: list[dict[str, object]] = []

        async def inner_app(_scope: object, _receive: object, _send: object) -> None:
            nonlocal app_calls
            app_calls += 1

        boundary = ApiBoundaryMiddleware(
            inner_app,
            max_body_bytes=64,
            max_speech_body_bytes=256,
            max_speech_concurrency=4,
            speech_body_timeout_seconds=0.01,
        )
        never_arrives = asyncio.Event()

        async def receive() -> dict[str, object]:
            await never_arrives.wait()
            raise AssertionError("unreachable")

        async def send(message: dict[str, object]) -> None:
            messages.append(message)

        await boundary(
            {
                "type": "http",
                "method": "POST",
                "path": SPEECH_PATH,
                "headers": [],
            },
            receive,  # type: ignore[arg-type]
            send,  # type: ignore[arg-type]
        )
        return app_calls, boundary._active_speech_requests, messages  # noqa: SLF001

    app_calls, active_requests, messages = asyncio.run(scenario())

    assert app_calls == 0
    assert active_requests == 0
    start = next(
        message for message in messages if message["type"] == "http.response.start"
    )
    body = next(
        message for message in messages if message["type"] == "http.response.body"
    )
    assert start["status"] == 408
    payload = json.loads(body["body"])  # type: ignore[arg-type]
    assert payload["error"]["code"] == "REQUEST_TIMEOUT"


def test_speech_settings_parse_prefixed_environment_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GASTROMAS_SPEECH_PROVIDER", "qwen3_asr")
    monkeypatch.setenv("GASTROMAS_SPEECH_MODEL", "Qwen/Qwen3-ASR-1.7B")
    monkeypatch.setenv(
        "GASTROMAS_SPEECH_MODEL_REVISION",
        "7278e1e70fe206f11671096ffdd38061171dd6e5",
    )
    monkeypatch.setenv("GASTROMAS_SPEECH_DEVICE", "cuda")
    monkeypatch.setenv("GASTROMAS_SPEECH_COMPUTE_TYPE", "bfloat16")
    monkeypatch.setenv("GASTROMAS_SPEECH_CONTEXT", "头晕、腹痛、恶心")
    monkeypatch.setenv("GASTROMAS_SPEECH_MAX_AUDIO_BYTES", "1048576")
    monkeypatch.setenv("GASTROMAS_SPEECH_MAX_DURATION_SECONDS", "45")

    settings = Settings.from_env()

    assert settings.speech_provider == "qwen3_asr"
    assert settings.speech_model == "Qwen/Qwen3-ASR-1.7B"
    assert settings.speech_model_revision == (
        "7278e1e70fe206f11671096ffdd38061171dd6e5"
    )
    assert settings.speech_device == "cuda"
    assert settings.speech_compute_type == "bfloat16"
    assert settings.speech_context == "头晕、腹痛、恶心"
    assert settings.speech_max_audio_bytes == 1_048_576
    assert settings.speech_max_duration_seconds == 45


@pytest.mark.parametrize(
    "overrides",
    [
        {"speech_provider": "remote"},
        {"speech_device": "tpu"},
        {"speech_compute_type": "int4"},
        {"speech_provider": "qwen3_asr", "speech_compute_type": "int8"},
        {"speech_provider": "faster_whisper", "speech_compute_type": "bfloat16"},
        {"speech_context": "   "},
        {"speech_max_audio_bytes": 65_535},
        {"speech_max_audio_bytes": 9_437_185},
        {"speech_max_audio_bytes": True},
        {"speech_max_duration_seconds": 0},
        {"speech_max_duration_seconds": 301},
        {"speech_max_duration_seconds": True},
    ],
)
def test_speech_settings_reject_values_outside_the_contract(
    overrides: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        Settings(**overrides)
