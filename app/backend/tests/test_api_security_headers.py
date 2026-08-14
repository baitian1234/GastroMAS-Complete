from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from gastromas_api.agent.retrieval import KnowledgeIndex
from gastromas_api.config import Settings
from gastromas_api.main import create_app


BACKEND_ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "https://clinic.example"
SECURITY_HEADERS = {
    "cache-control": "no-store",
    "pragma": "no-cache",
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
}
CREATE_KEY = "SecurityCreate_0AbC5dE2fG7hJ1kL8mN4pQ9rS6tU3vW"


@pytest.fixture(scope="module")
def real_index_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    destination = tmp_path_factory.mktemp("security-real-index") / "knowledge-index"
    KnowledgeIndex.build(BACKEND_ROOT / "data/kg", destination)
    return destination


def settings(tmp_path: Path, real_index_dir: Path) -> Settings:
    return Settings(
        agent_mode="kg_only",
        database_path=tmp_path / "gastromas.sqlite3",
        kg_dir=BACKEND_ROOT / "data/kg",
        index_dir=real_index_dir,
        session_hmac_secret=SecretStr("s" * 64),
        doctor_access_code=SecretStr("doctor-access-code-strong"),
        allowed_origins=(ORIGIN,),
        analysis_workers=1,
        analysis_poll_interval_seconds=0.05,
        analysis_lease_seconds=10,
        analysis_heartbeat_seconds=1.0,
        analysis_reaper_interval_seconds=1.0,
    )


def assert_boundary_headers(response: object) -> None:
    for name, value in SECURITY_HEADERS.items():
        assert response.headers[name] == value  # type: ignore[attr-defined]
    request_id = response.headers["x-request-id"]  # type: ignore[attr-defined]
    assert UUID(request_id).version == 4


def test_allowed_and_disallowed_preflight_keep_outer_boundary_and_exact_cors(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    with TestClient(create_app(settings(tmp_path, real_index_dir))) as client:
        allowed = client.options(
            "/api/v1/patient/cases",
            headers={
                "Origin": ORIGIN,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": (
                    "Content-Type,Idempotency-Key,X-CSRF-Token"
                ),
            },
        )
        disallowed = client.options(
            "/api/v1/patient/cases",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "POST",
            },
        )
        actual = client.get("/api/v1/meta", headers={"Origin": ORIGIN})

    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == ORIGIN
    assert allowed.headers["access-control-allow-credentials"] == "true"
    assert "POST" in allowed.headers["access-control-allow-methods"]
    assert "Idempotency-Key" in allowed.headers["access-control-allow-headers"]
    assert_boundary_headers(allowed)
    assert actual.status_code == 200
    assert actual.headers["access-control-allow-origin"] == ORIGIN
    assert actual.headers["access-control-allow-credentials"] == "true"
    exposed = actual.headers["access-control-expose-headers"]
    for header in ("ETag", "Location", "Retry-After", "X-Request-Id"):
        assert header in exposed
    assert_boundary_headers(actual)
    assert disallowed.status_code == 400
    assert disallowed.json()["error"]["code"] == "CORS_ORIGIN_DENIED"
    assert "access-control-allow-origin" not in disallowed.headers
    assert_boundary_headers(disallowed)


def test_framework_404_405_422_and_unhandled_use_one_problem_envelope(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    app = create_app(settings(tmp_path, real_index_dir))

    @app.get("/api/v1/test-unhandled")
    async def unhandled() -> None:
        raise RuntimeError("Bearer_secret 呕血 病例内容")

    with TestClient(app, raise_server_exceptions=False) as client:
        responses = [
            (
                client.get("/api/v1/does-not-exist"),
                404,
                "RESOURCE_NOT_FOUND",
            ),
            (client.patch("/api/v1/meta"), 405, "METHOD_NOT_ALLOWED"),
            (
                client.post(
                    "/api/v1/doctor/sessions",
                    json={"accessCode": 123},
                    headers={"X-GastroMAS-Client": "wechat-mini-program"},
                ),
                422,
                "VALIDATION_ERROR",
            ),
            (client.get("/api/v1/test-unhandled"), 500, "INTERNAL_ERROR"),
        ]

    for response, expected_status, expected_code in responses:
        assert response.status_code == expected_status
        payload = response.json()
        assert set(payload) == {"error"}
        assert payload["error"]["code"] == expected_code
        assert set(payload["error"]) == {
            "code",
            "message",
            "retryable",
            "requestId",
            "details",
        }
        assert "Bearer_secret" not in response.text
        assert "呕血" not in response.text
        assert_boundary_headers(response)


def test_web_mutation_requires_exact_origin_and_double_submit_csrf(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    config = settings(tmp_path, real_index_dir)
    with TestClient(create_app(config)) as client:
        created = client.post(
            "/api/v1/patient/cases",
            json={},
            headers={"Origin": ORIGIN, "Idempotency-Key": CREATE_KEY},
        )
        assert created.status_code == 201
        case = created.json()["case"]
        etag = created.headers["etag"]
        mutation_headers = {
            "Origin": ORIGIN,
            "Idempotency-Key": "SecuritySave_1BcD6eF3gH8jK2mN9pQ5rS0tU7vW4xY",
            "If-Match": etag,
        }
        body = {"answers": [], "expectedRevision": case["revision"]}
        missing = client.put(
            f"/api/v1/patient/cases/{case['id']}/answers",
            json=body,
            headers=mutation_headers,
        )
        csrf = client.cookies.get(config.patient_csrf_cookie)
        valid = client.put(
            f"/api/v1/patient/cases/{case['id']}/answers",
            json=body,
            headers={**mutation_headers, "X-CSRF-Token": csrf},
        )

    assert missing.status_code == 403
    assert missing.json()["error"]["code"] == "CSRF_VALIDATION_FAILED"
    assert valid.status_code == 200, valid.text


def test_credentialed_non_preflight_request_with_illegal_origin_is_rejected(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    config = settings(tmp_path, real_index_dir)
    with TestClient(create_app(config)) as client:
        created = client.post(
            "/api/v1/patient/cases",
            json={},
            headers={"Origin": ORIGIN, "Idempotency-Key": CREATE_KEY},
        )
        case_id = created.json()["case"]["id"]
        denied = client.get(
            f"/api/v1/patient/cases/{case_id}",
            headers={"Origin": "https://evil.example"},
        )

    assert denied.status_code == 400
    assert denied.json()["error"]["code"] == "CORS_ORIGIN_DENIED"
    assert "access-control-allow-origin" not in denied.headers
    assert_boundary_headers(denied)


def test_openapi_and_runtime_logs_exclude_persistence_and_model_internals(
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    app = create_app(settings(tmp_path, real_index_dir))
    schema = json.dumps(app.openapi(), ensure_ascii=False).lower()
    forbidden = {
        "raw_case_text",
        "redacted_case_text",
        "token_hash",
        "csrf_hash",
        "reasoning_content",
        "raw_response",
        "analysisresult",
        "repositorydataerror",
        "session_hmac_secret",
        "llm_api_key",
    }
    assert all(item not in schema for item in forbidden)
    assert "/api/v1/patient/cases/{case_id}/submit" in schema
    assert "/api/v1/doctor/cases/{case_id}/complete" in schema

    secret = "Bearer_opaque_token_never_log"
    with TestClient(app) as client:
        response = client.get(
            "/api/v1/doctor/cases",
            headers={
                "Authorization": secret,
                "X-GastroMAS-Client": "wechat-mini-program",
                "X-Request-Id": str(uuid4()),
            },
        )
    assert response.status_code == 401
    logs = caplog.text
    assert secret not in logs
    assert "病例内容" not in logs
