from __future__ import annotations

from uuid import UUID

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from pydantic import BaseModel

from gastromas_api.auth import AuthError
from gastromas_api.error_handlers import register_problem_handlers
from gastromas_api.problems import PROBLEM_SPECS, ProblemException
from gastromas_api.projections import ProjectionError
from gastromas_api.repository import RepositoryDataError, RepositoryStateError
from gastromas_api.runtime_factory import RuntimeFactoryError
from gastromas_api.worker import WorkerError


REQUEST_ID = "8d46ec1f-2790-49fc-a4bc-775dd0c9beea"


def _app_raising(error: Exception) -> FastAPI:
    app = FastAPI()
    register_problem_handlers(app)

    @app.get("/api/v1/boom")
    async def boom() -> None:
        raise error

    return app


def _assert_problem(response, *, code: str, status: int) -> None:
    assert response.status_code == status
    assert response.headers["content-type"].startswith("application/json")
    payload = response.json()
    assert set(payload) == {"error"}
    assert payload["error"]["code"] == code
    assert payload["error"]["message"] == PROBLEM_SPECS[code].message
    assert payload["error"]["retryable"] is PROBLEM_SPECS[code].retryable
    assert UUID(payload["error"]["requestId"]).version == 4


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (ProblemException("VERSION_CONFLICT"), "VERSION_CONFLICT"),
        (AuthError("AUTHENTICATION_FAILED"), "AUTHENTICATION_FAILED"),
        (RepositoryDataError("Bearer_db_secret"), "DATABASE_UNAVAILABLE"),
        (RepositoryStateError("WORKER_LEASE_INVALID"), "INVALID_STATE_TRANSITION"),
        (ProjectionError("patient_case_text"), "INTERNAL_ERROR"),
        (WorkerError("worker_thread_secret"), "WORKER_UNAVAILABLE"),
        (RuntimeFactoryError("KG_UNAVAILABLE"), "KG_UNAVAILABLE"),
        (RuntimeFactoryError("/private/secret/path"), "INTERNAL_ERROR"),
        (RuntimeError("Bearer_secret_patient_case_text"), "INTERNAL_ERROR"),
    ],
)
def test_service_failures_use_fixed_problem_envelopes(
    error: Exception,
    code: str,
) -> None:
    with TestClient(_app_raising(error), raise_server_exceptions=False) as client:
        response = client.get(
            "/api/v1/boom",
            headers={"X-Request-Id": "Bearer_header_must_not_be_reflected"},
        )

    _assert_problem(response, code=code, status=PROBLEM_SPECS[code].status_code)
    assert "Bearer" not in response.text
    assert "patient_case_text" not in response.text
    assert "/private/" not in response.text


def test_rate_limit_has_only_bounded_retry_after() -> None:
    with TestClient(
        _app_raising(AuthError("RATE_LIMITED", retry_after_seconds=7)),
        raise_server_exceptions=False,
    ) as client:
        response = client.get("/api/v1/boom")

    _assert_problem(response, code="RATE_LIMITED", status=429)
    assert response.headers["retry-after"] == "7"

    with TestClient(
        _app_raising(AuthError("RATE_LIMITED", retry_after_seconds=-100)),
        raise_server_exceptions=False,
    ) as client:
        invalid = client.get("/api/v1/boom")
    assert "retry-after" not in invalid.headers


class _StrictBody(BaseModel):
    count: int


def test_framework_404_405_and_validation_are_problem_envelopes() -> None:
    app = FastAPI()
    register_problem_handlers(app)

    @app.post("/api/v1/items")
    async def create_item(body: _StrictBody) -> dict[str, int]:
        return {"count": body.count}

    with TestClient(app, raise_server_exceptions=False) as client:
        missing = client.get("/api/v1/missing")
        wrong_method = client.get("/api/v1/items")
        invalid = client.post(
            "/api/v1/items",
            json={"count": "Bearer_validation_secret"},
        )

    _assert_problem(missing, code="RESOURCE_NOT_FOUND", status=404)
    _assert_problem(wrong_method, code="METHOD_NOT_ALLOWED", status=405)
    _assert_problem(invalid, code="VALIDATION_ERROR", status=422)
    assert "Bearer_validation_secret" not in invalid.text


def test_handler_reuses_only_safe_boundary_request_id() -> None:
    app = FastAPI()
    register_problem_handlers(app)

    @app.get("/api/v1/safe-id")
    async def safe_id(request: Request) -> None:
        request.scope.setdefault("state", {})["request_id"] = REQUEST_ID
        raise ProblemException("BAD_REQUEST")

    @app.get("/api/v1/unsafe-id")
    async def unsafe_id(request: Request) -> None:
        request.scope.setdefault("state", {})["request_id"] = "Bearer_token"
        raise ProblemException("BAD_REQUEST")

    with TestClient(app, raise_server_exceptions=False) as client:
        safe = client.get("/api/v1/safe-id")
        unsafe = client.get("/api/v1/unsafe-id")

    assert safe.json()["error"]["requestId"] == REQUEST_ID
    unsafe_id_value = unsafe.json()["error"]["requestId"]
    assert unsafe_id_value != "Bearer_token"
    assert UUID(unsafe_id_value).version == 4
