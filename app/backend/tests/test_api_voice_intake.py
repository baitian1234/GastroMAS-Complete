from __future__ import annotations

import hashlib
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from pydantic import SecretStr

from gastromas_api.agent.kg_only import KgOnlyRuntime
from gastromas_api.config import Settings
from gastromas_api.http_security import strong_case_etag
from gastromas_api.main import create_app
from gastromas_api.runtime_factory import RuntimeBundle
from gastromas_api.speech import (
    SPEECH_TRANSCRIPTION_FAILED,
    FakeSpeechToTextProvider,
    TranscriptionResult,
)
ORIGIN = "https://clinic.example"
MINI_HEADERS = {"X-GastroMAS-Client": "wechat-mini-program"}
WAV_AUDIO = b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00"


class _FakeGraph:
    version = "voice-api-test-graph-v1"
    nodes = (None,) * 348
    edges = (None,) * 1_599
    document_count = 2_591

    @staticmethod
    def score_paths(_text: str) -> dict[str, list[object]]:
        return {
            "evidence_hits": [object()],
            "mechanisms": [object()],
            "decisions": [object()],
        }


class _FakeIndex:
    manifest = SimpleNamespace(
        version="voice-api-test-index-v1",
        embedder="voice-api-test-embedder-v1",
        counts={"text_units": 2_591, "entities": 348, "communities": 37},
    )

    @staticmethod
    def search(_text: str, _limits: object) -> dict[str, list[object]]:
        return {
            "text_units": [object()],
            "entities": [object()],
            "communities": [object()],
        }


def fake_runtime() -> RuntimeBundle:
    graph = _FakeGraph()
    index = _FakeIndex()
    return RuntimeBundle(  # type: ignore[arg-type]
        graph=graph,
        index=index,
        runtime=KgOnlyRuntime(graph=graph, index=index),
    )


def make_settings(tmp_path: Path) -> Settings:
    return Settings(
        agent_mode="kg_only",
        database_path=tmp_path / "gastromas.sqlite3",
        kg_dir=tmp_path / "unused-kg",
        index_dir=tmp_path / "unused-index",
        session_hmac_secret=SecretStr("s" * 64),
        doctor_access_code=SecretStr("doctor-access-code-strong"),
        doctor_registration_code=SecretStr("hospital-invite-2026"),
        allowed_origins=(ORIGIN,),
        analysis_workers=1,
        analysis_poll_interval_seconds=0.02,
        analysis_lease_seconds=10,
        analysis_heartbeat_seconds=1.0,
        analysis_reaper_interval_seconds=1.0,
        speech_provider="disabled",
    )


def register_mini_patient(
    client: TestClient,
    *,
    username: str,
    complete_profile: bool = True,
) -> tuple[str, str]:
    payload: dict[str, object] = {
        "username": username,
        "password": "PatientVoice2026!",
        "displayName": f"Patient {username}",
        "phone": (
            f"138{int(hashlib.sha256(username.encode()).hexdigest()[:8], 16) % 10**8:08d}"
        ),
    }
    if complete_profile:
        payload.update({"birthDate": "1990-01-01", "sex": "\u5973"})
    response = client.post(
        "/api/v1/auth/patients/register",
        json=payload,
        headers=MINI_HEADERS,
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return str(body["accessToken"]), str(body["accountId"])


def register_web_patient(client: TestClient, *, username: str) -> str:
    response = client.post(
        "/api/v1/auth/patients/register",
        json={
            "username": username,
            "password": "PatientVoice2026!",
            "displayName": "\u738b\u5c0f\u660e",
            "phone": "13800009999",
            "birthDate": "1990-01-02",
            "sex": "\u7537",
        },
        headers={"Origin": ORIGIN},
    )
    assert response.status_code == 201, response.text
    csrf = client.cookies.get("gastromas_patient_csrf")
    assert csrf is not None
    return csrf


def mini_auth(token: str) -> dict[str, str]:
    return {**MINI_HEADERS, "Authorization": f"Bearer {token}"}


def create_owned_case(
    client: TestClient,
    headers: dict[str, str],
    *,
    key: str,
) -> dict[str, object]:
    response = client.post(
        "/api/v1/patient/me/cases",
        json={},
        headers={**headers, "Idempotency-Key": key},
    )
    assert response.status_code == 201, response.text
    return response.json()


def expected_age(birth_date: date, created: date) -> int:
    return created.year - birth_date.year - (
        (created.month, created.day) < (birth_date.month, birth_date.day)
    )


def assert_problem(response: Response, status: int, code: str) -> None:
    assert response.status_code == status
    body = response.json()
    assert body["error"]["code"] == code


def test_voice_intake_success_persists_record_and_replays_idempotently(
    tmp_path: Path,
) -> None:
    transcript = "\u53f3\u4e0a\u8179\u80c0\u75db\u4e09\u5929\uff0c\u996d\u540e\u52a0\u91cd"
    provider = FakeSpeechToTextProvider(
        TranscriptionResult(
            text=transcript,
            language="zh",
            duration_seconds=3.25,
            provider="fake",
            model="deterministic-v1",
        )
    )
    config = make_settings(tmp_path)
    with TestClient(
        create_app(config, runtime=fake_runtime(), speech_provider=provider)
    ) as client:
        token, _patient_id = register_mini_patient(
            client,
            username="voice_success",
        )
        headers = mini_auth(token)
        case = create_owned_case(
            client,
            headers,
            key="CreateVoiceSuccess_7JmQ2vL9xP4sT8wK5cR1dF6gH3bN0zY",
        )
        case_id = str(case["id"])
        initial_revision = int(case["revision"])

        speech = client.post(
            f"/api/v1/patient/cases/{case_id}/speech/transcriptions",
            data={"language": "zh-CN", "durationMs": "3250"},
            files={"audio": ("complaint.wav", WAV_AUDIO, "audio/wav")},
            headers={
                **headers,
                "Idempotency-Key": (
                    "TranscribeVoiceSuccess_8KnR3wM0yQ5tU9xL6dS2fG7hJ4cP1aZ"
                ),
            },
        )
        assert speech.status_code == 200, speech.text
        transcription = speech.json()
        assert transcription["text"] == transcript
        assert transcription["language"] == "zh"
        assert transcription["durationMs"] == 3_250
        assert transcription["status"] == "completed"
        assert len(provider.calls) == 1
        assert provider.calls[0].audio_bytes == len(WAV_AUDIO)
        assert provider.calls[0].duration_seconds == 3.25

        intake_payload = {
            "chiefComplaint": transcript,
            "expectedRevision": initial_revision,
            "source": "voice",
            "transcriptionId": transcription["transcriptionId"],
        }
        intake_headers = {
            **headers,
            "If-Match": strong_case_etag(case_id, initial_revision),
            "Idempotency-Key": (
                "SaveVoiceSuccess_9LpS4xN1zR6uV0yM7eT3gH8jK5dQ2bA"
            ),
        }
        saved = client.put(
            f"/api/v1/patient/cases/{case_id}/intake",
            json=intake_payload,
            headers=intake_headers,
        )
        assert saved.status_code == 200, saved.text
        record = saved.json()
        assert record == {
            "caseId": case_id,
            "patientName": "Patient voice_success",
            "age": expected_age(date(1990, 1, 1), datetime.now(UTC).date()),
            "sex": "\u5973",
            "chiefComplaint": transcript,
            "presentIllness": "",
            "revision": initial_revision + 1,
            "updatedAt": record["updatedAt"],
        }
        assert saved.headers["etag"] == strong_case_etag(
            case_id,
            initial_revision + 1,
        )

        replay = client.put(
            f"/api/v1/patient/cases/{case_id}/intake",
            json=intake_payload,
            headers=intake_headers,
        )
        assert replay.status_code == 200, replay.text
        assert replay.json() == record
        assert replay.headers["etag"] == saved.headers["etag"]

        fetched = client.get(
            f"/api/v1/patient/cases/{case_id}/medical-record",
            headers=headers,
        )
        assert fetched.status_code == 200, fetched.text
        assert fetched.json() == record
        assert fetched.headers["etag"] == saved.headers["etag"]

        answers = client.get(
            f"/api/v1/patient/cases/{case_id}/answers",
            headers=headers,
        )
        assert answers.status_code == 200, answers.text
        answer_map = {
            item["questionId"]: item["value"]
            for item in answers.json()["answers"]
        }
        assert answer_map == {
            "age": record["age"],
            "sex": "female",
            "chief_complaint": transcript,
        }
        assert answers.json()["revision"] == record["revision"]


def test_intake_rejects_incomplete_profile(
    tmp_path: Path,
) -> None:
    config = make_settings(tmp_path)
    provider = FakeSpeechToTextProvider()
    with TestClient(
        create_app(config, runtime=fake_runtime(), speech_provider=provider)
    ) as client:
        token, _patient_id = register_mini_patient(
            client,
            username="voice_incomplete",
            complete_profile=False,
        )
        headers = mini_auth(token)
        case = create_owned_case(
            client,
            headers,
            key="CreateIncomplete_0MqT5yP2aS7vW1zN8fU4hJ9kL6eR3cB",
        )
        case_id = str(case["id"])
        revision = int(case["revision"])
        response = client.put(
            f"/api/v1/patient/cases/{case_id}/intake",
            json={
                "chiefComplaint": "\u8179\u75db\u4e00\u5929",
                "expectedRevision": revision,
                "source": "text",
            },
            headers={
                **headers,
                "If-Match": strong_case_etag(case_id, revision),
                "Idempotency-Key": (
                    "SaveIncomplete_1NrU6zQ3bT8wX2aP9gV5jK0mL7fS4dC"
                ),
            },
        )

    assert_problem(response, 422, "PROFILE_INCOMPLETE")


def test_non_owner_receives_not_found_for_all_voice_intake_routes(
    tmp_path: Path,
) -> None:
    config = make_settings(tmp_path)
    provider = FakeSpeechToTextProvider()
    with TestClient(
        create_app(config, runtime=fake_runtime(), speech_provider=provider)
    ) as client:
        owner_token, _owner_id = register_mini_patient(
            client,
            username="voice_owner",
        )
        foreign_token, _foreign_id = register_mini_patient(
            client,
            username="voice_foreign",
        )
        case = create_owned_case(
            client,
            mini_auth(owner_token),
            key="CreateOwner_2OsV7aR4cU9xY3bQ0hW6kL1nM8gT5eD",
        )
        case_id = str(case["id"])
        revision = int(case["revision"])
        headers = mini_auth(foreign_token)

        speech = client.post(
            f"/api/v1/patient/cases/{case_id}/speech/transcriptions",
            data={"durationMs": "1000"},
            files={"audio": ("complaint.wav", WAV_AUDIO, "audio/wav")},
            headers={
                **headers,
                "Idempotency-Key": (
                    "TranscribeForeign_3PtW8bS5dV0yZ4cR1jX7mN2pL9hU6fE"
                ),
            },
        )
        intake = client.put(
            f"/api/v1/patient/cases/{case_id}/intake",
            json={
                "chiefComplaint": "\u8179\u75db",
                "expectedRevision": revision,
                "source": "text",
            },
            headers={
                **headers,
                "If-Match": strong_case_etag(case_id, revision),
                "Idempotency-Key": (
                    "SaveForeign_4QuX9cT6eW1zA5dS2kY8nM3qL0jV7gF"
                ),
            },
        )
        fetched = client.get(
            f"/api/v1/patient/cases/{case_id}/medical-record",
            headers=headers,
        )

    for response in (speech, intake, fetched):
        assert_problem(response, 404, "RESOURCE_NOT_FOUND")
    assert provider.calls == []


@pytest.mark.parametrize(
    ("provider", "audio", "mime_type", "duration_ms", "status", "code"),
    [
        (
            FakeSpeechToTextProvider(),
            b"not-an-audio-container",
            "audio/mpeg",
            1_000,
            415,
            "UNSUPPORTED_AUDIO",
        ),
        (
            FakeSpeechToTextProvider(error_code=SPEECH_TRANSCRIPTION_FAILED),
            WAV_AUDIO,
            "audio/wav",
            1_000,
            503,
            "SPEECH_UNAVAILABLE",
        ),
        (
            FakeSpeechToTextProvider(max_duration_seconds=60),
            WAV_AUDIO,
            "audio/wav",
            60_001,
            422,
            "AUDIO_TOO_LONG",
        ),
    ],
    ids=("unsupported-audio", "provider-failure", "audio-too-long"),
)
def test_speech_failures_have_stable_public_problems(
    tmp_path: Path,
    provider: FakeSpeechToTextProvider,
    audio: bytes,
    mime_type: str,
    duration_ms: int,
    status: int,
    code: str,
) -> None:
    config = make_settings(tmp_path)
    with TestClient(
        create_app(config, runtime=fake_runtime(), speech_provider=provider)
    ) as client:
        token, _patient_id = register_mini_patient(
            client,
            username=f"voice_{code.lower()}",
        )
        headers = mini_auth(token)
        case = create_owned_case(
            client,
            headers,
            key=f"CreateFailure_{status}_5RvY0dU7fX2aB6eT3mZ9pN4rK1wQ8hG",
        )
        response = client.post(
            f"/api/v1/patient/cases/{case['id']}/speech/transcriptions",
            data={"durationMs": str(duration_ms)},
            files={"audio": ("complaint.bin", audio, mime_type)},
            headers={
                **headers,
                "Idempotency-Key": (
                    f"TranscribeFailure_{status}_6SwZ1eV8gY3bC7fU4nA0qM5sL2xR9jH"
                ),
            },
        )

    assert_problem(response, status, code)


def test_web_mutations_require_csrf_idempotency_and_if_match(
    tmp_path: Path,
) -> None:
    config = make_settings(tmp_path)
    provider = FakeSpeechToTextProvider()
    with TestClient(
        create_app(config, runtime=fake_runtime(), speech_provider=provider)
    ) as client:
        csrf = register_web_patient(client, username="voice_web_contracts")
        web_headers = {"Origin": ORIGIN, "X-CSRF-Token": csrf}
        case = create_owned_case(
            client,
            web_headers,
            key="CreateWebContracts_7TxA2fW9hZ4cD8gV5pB1rN6tM3yS0kJ",
        )
        case_id = str(case["id"])
        revision = int(case["revision"])

        missing_csrf = client.post(
            f"/api/v1/patient/cases/{case_id}/speech/transcriptions",
            data={"durationMs": "1000"},
            files={"audio": ("complaint.wav", WAV_AUDIO, "audio/wav")},
            headers={
                "Origin": ORIGIN,
                "Idempotency-Key": (
                    "MissingCsrf_8UyB3gX0jA5dE9hW6qC2sP7uN4zT1mK"
                ),
            },
        )
        missing_idempotency = client.post(
            f"/api/v1/patient/cases/{case_id}/speech/transcriptions",
            data={"durationMs": "1000"},
            files={"audio": ("complaint.wav", WAV_AUDIO, "audio/wav")},
            headers=web_headers,
        )
        unsupported_language = client.post(
            f"/api/v1/patient/cases/{case_id}/speech/transcriptions",
            data={"language": "en-US", "durationMs": "1000"},
            files={"audio": ("complaint.wav", WAV_AUDIO, "audio/wav")},
            headers={
                **web_headers,
                "Idempotency-Key": (
                    "UnsupportedLanguage_0WaD5iZ2lC7fG1kY8sE4uR9vQ6bT3nM"
                ),
            },
        )
        missing_if_match = client.put(
            f"/api/v1/patient/cases/{case_id}/intake",
            json={
                "chiefComplaint": "\u8179\u75db",
                "expectedRevision": revision,
                "source": "text",
            },
            headers={
                **web_headers,
                "Idempotency-Key": (
                    "MissingIfMatch_9VzC4hY1kB6eF0jX7rD3tQ8vP5aU2nL"
                ),
            },
        )

    assert_problem(missing_csrf, 403, "CSRF_VALIDATION_FAILED")
    assert_problem(missing_idempotency, 400, "IDEMPOTENCY_KEY_REQUIRED")
    assert unsupported_language.status_code == 422
    assert_problem(missing_if_match, 428, "PRECONDITION_REQUIRED")
    assert provider.calls == []
