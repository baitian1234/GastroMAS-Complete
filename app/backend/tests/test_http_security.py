from uuid import UUID, uuid4

import anyio
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from gastromas_api.http_security import (
    ApiBoundaryMiddleware,
    derive_transport_channel,
    normalize_request_id,
    require_idempotency_key,
    strong_case_etag,
    validate_if_match,
)
from gastromas_api.problems import ProblemException


CASE_ID = "9fd9fdfd-43db-4977-891b-54dc459d8cf7"


def test_request_id_keeps_only_canonical_uuid4() -> None:
    valid = str(uuid4())

    assert normalize_request_id(valid) == valid
    for unsafe in (
        None,
        "",
        "request-1",
        "Bearer_opaque_patient_token",
        "患者呕血",
        valid.upper(),
        "00000000-0000-1000-8000-000000000000",
    ):
        normalized = normalize_request_id(unsafe)
        assert normalized != unsafe
        assert UUID(normalized).version == 4


def test_strong_etag_and_if_match_reject_weak_wildcard_multi_and_mismatch() -> None:
    etag = strong_case_etag(CASE_ID, 7)
    assert etag == f'"case-{CASE_ID}-r7"'
    assert validate_if_match(etag, case_id=CASE_ID, expected_revision=7) == etag

    with pytest.raises(ProblemException, match="PRECONDITION_REQUIRED"):
        validate_if_match(None, case_id=CASE_ID, expected_revision=7)
    for invalid in (
        f"W/{etag}",
        "*",
        f"{etag}, {etag}",
        strong_case_etag(CASE_ID, 6),
        '"case-other-r7"',
        "not-an-etag",
        '"病例-r7"',
    ):
        with pytest.raises(ProblemException, match="PRECONDITION_FAILED"):
            validate_if_match(invalid, case_id=CASE_ID, expected_revision=7)


def test_idempotency_key_requires_high_entropy_shape() -> None:
    key = "Create_7JmQ2vL9xP4sT8wK5cR1dF6gH3bN0zY"
    assert require_idempotency_key(key) == key

    for invalid in (None, "short-key", "contains space" * 4, "x" * 129, "中文" * 20):
        with pytest.raises(ProblemException, match="IDEMPOTENCY_KEY_REQUIRED"):
            require_idempotency_key(invalid)


def test_transport_channel_uses_origin_and_mini_transport_marker_not_body() -> None:
    origins = ("https://clinic.example",)

    assert derive_transport_channel(
        origin="https://clinic.example",
        client_marker=None,
        allowed_origins=origins,
    ) == "web"
    assert derive_transport_channel(
        origin=None,
        client_marker="wechat-mini-program",
        allowed_origins=origins,
    ) == "mini"

    for origin, marker in (
        ("https://evil.example", None),
        (None, None),
        (None, "web"),
        ("https://clinic.example", "wechat-mini-program"),
    ):
        with pytest.raises(ProblemException, match="BAD_REQUEST"):
            derive_transport_channel(
                origin=origin,
                client_marker=marker,
                allowed_origins=origins,
            )


def make_boundary_app(max_body_bytes: int = 128) -> FastAPI:
    app = FastAPI()
    app.add_middleware(ApiBoundaryMiddleware, max_body_bytes=max_body_bytes)

    @app.post("/api/v1/echo")
    async def echo(request: Request) -> dict[str, object]:
        return {
            "body": await request.json(),
            "requestId": request.state.request_id,
        }

    @app.get("/outside")
    async def outside() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/api/v10/echo")
    async def future_api() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/api/v1/unhandled")
    async def unhandled() -> None:
        raise RuntimeError("Bearer_secret_patient_case_text")

    return app


SECURITY_HEADERS = {
    "cache-control": "no-store",
    "pragma": "no-cache",
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
}


def test_api_boundary_adds_no_store_headers_and_safe_request_id() -> None:
    supplied = str(uuid4())
    with TestClient(make_boundary_app()) as client:
        response = client.post(
            "/api/v1/echo",
            json={"value": "腹痛"},
            headers={"X-Request-Id": supplied},
        )

    assert response.status_code == 200
    assert response.json()["requestId"] == supplied
    assert response.headers["x-request-id"] == supplied
    for name, value in SECURITY_HEADERS.items():
        assert response.headers[name] == value


def test_api_boundary_replaces_unsafe_request_id_and_rejects_large_body() -> None:
    secret = "Bearer_opaque_patient_token_never_echo"
    with TestClient(make_boundary_app(max_body_bytes=64)) as client:
        response = client.post(
            "/api/v1/echo",
            content=b'{"value":"' + b"x" * 80 + b'"}',
            headers={
                "Content-Type": "application/json",
                "X-Request-Id": secret,
            },
        )

    assert response.status_code == 413
    payload = response.json()
    assert payload["error"]["code"] == "PAYLOAD_TOO_LARGE"
    assert secret not in response.text
    assert response.headers["x-request-id"] != secret
    assert UUID(response.headers["x-request-id"]).version == 4
    for name, value in SECURITY_HEADERS.items():
        assert response.headers[name] == value


def test_boundary_does_not_add_api_cache_policy_outside_api_prefix() -> None:
    with TestClient(make_boundary_app()) as client:
        response = client.get("/outside")

    assert response.status_code == 200
    assert "x-request-id" not in response.headers
    assert response.headers.get("cache-control") != "no-store"

    with TestClient(make_boundary_app()) as client:
        future = client.get("/api/v10/echo")
    assert future.status_code == 200
    assert "x-request-id" not in future.headers
    assert future.headers.get("cache-control") != "no-store"


def test_unhandled_api_failure_still_has_fixed_problem_and_security_headers() -> None:
    with TestClient(make_boundary_app(), raise_server_exceptions=False) as client:
        response = client.get("/api/v1/unhandled")

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "INTERNAL_ERROR"
    assert "Bearer_secret_patient_case_text" not in response.text
    assert UUID(response.headers["x-request-id"]).version == 4
    for name, value in SECURITY_HEADERS.items():
        assert response.headers[name] == value


def run_raw_boundary(
    *,
    path: str = "/api/v1/raw",
    headers: list[tuple[bytes, bytes]] | None = None,
    inbound: list[dict[str, object]],
    app=None,
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    sent: list[dict[str, object]] = []
    received_by_app: list[dict[str, object]] = []
    queue = list(inbound)

    async def receive() -> dict[str, object]:
        if queue:
            return queue.pop(0)
        return {"type": "http.disconnect"}

    async def default_app(_scope, inner_receive, send) -> None:
        received_by_app.append(await inner_receive())
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def invoke() -> None:
        middleware = ApiBoundaryMiddleware(app or default_app, max_body_bytes=64)
        await middleware(
            {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": "POST",
                "scheme": "http",
                "path": path,
                "raw_path": path.encode("ascii"),
                "query_string": b"",
                "root_path": "",
                "headers": headers or [],
                "client": ("127.0.0.1", 1234),
                "server": ("test", 80),
                "state": {},
            },
            receive,
            lambda message: _capture(sent, message),
        )

    anyio.run(invoke)
    return sent, received_by_app


async def _capture(target: list[dict[str, object]], message) -> None:
    target.append(dict(message))


@pytest.mark.parametrize("declared", [b"+3", b"-0", b" 3", b"03", b"3 "])
def test_boundary_rejects_noncanonical_content_length(declared: bytes) -> None:
    sent, received = run_raw_boundary(
        headers=[(b"content-length", declared)],
        inbound=[{"type": "http.request", "body": b"abc", "more_body": False}],
    )

    assert sent[0]["status"] == 400
    assert received == []


def test_boundary_rejects_declared_actual_mismatch_and_chunked_overflow() -> None:
    mismatch, received = run_raw_boundary(
        headers=[(b"content-length", b"4")],
        inbound=[{"type": "http.request", "body": b"abc", "more_body": False}],
    )
    overflow, overflow_received = run_raw_boundary(
        inbound=[
            {"type": "http.request", "body": b"x" * 65, "more_body": False}
        ],
    )

    assert mismatch[0]["status"] == 400
    assert received == []
    assert overflow[0]["status"] == 413
    assert overflow_received == []


def test_boundary_rejects_oversized_numeric_length_without_integer_conversion() -> None:
    sent, received = run_raw_boundary(
        headers=[(b"content-length", b"9" * 5_000)],
        inbound=[{"type": "http.request", "body": b"", "more_body": False}],
    )

    assert sent[0]["status"] == 413
    assert received == []


def test_boundary_rejects_transfer_encoding_content_length_ambiguity() -> None:
    sent, received = run_raw_boundary(
        headers=[
            (b"transfer-encoding", b"chunked"),
            (b"content-length", b"3"),
        ],
        inbound=[{"type": "http.request", "body": b"abc", "more_body": False}],
    )

    assert sent[0]["status"] == 400
    assert received == []


def test_boundary_rejects_duplicate_lengths_both_mismatch_directions() -> None:
    duplicate, duplicate_received = run_raw_boundary(
        headers=[(b"content-length", b"3"), (b"content-length", b"3")],
        inbound=[{"type": "http.request", "body": b"abc", "more_body": False}],
    )
    too_short, too_short_received = run_raw_boundary(
        headers=[(b"content-length", b"3")],
        inbound=[{"type": "http.request", "body": b"ab", "more_body": False}],
    )
    too_long, too_long_received = run_raw_boundary(
        headers=[(b"content-length", b"2")],
        inbound=[{"type": "http.request", "body": b"abc", "more_body": False}],
    )

    assert duplicate[0]["status"] == 400
    assert duplicate_received == []
    assert too_short[0]["status"] == 400
    assert too_short_received == []
    assert too_long[0]["status"] == 400
    assert too_long_received == []


def test_boundary_accepts_exact_limit_and_rejects_invalid_chunk_or_disconnect() -> None:
    exact, exact_received = run_raw_boundary(
        headers=[(b"content-length", b"64")],
        inbound=[
            {"type": "http.request", "body": b"a" * 32, "more_body": True},
            {"type": "http.request", "body": b"b" * 32, "more_body": False},
        ],
    )
    invalid, invalid_received = run_raw_boundary(
        inbound=[{"type": "http.request", "body": "not-bytes", "more_body": False}],
    )
    disconnected, disconnected_received = run_raw_boundary(
        inbound=[{"type": "http.disconnect"}],
    )

    assert exact[0]["status"] == 204
    assert exact_received == [
        {"type": "http.request", "body": b"a" * 32 + b"b" * 32, "more_body": False}
    ]
    assert invalid[0]["status"] == 400
    assert invalid_received == []
    assert disconnected[0]["status"] == 400
    assert disconnected_received == []


def test_replayed_body_delegates_subsequent_receive_to_original_disconnect() -> None:
    observed: list[dict[str, object]] = []

    async def read_twice(_scope, receive, send) -> None:
        observed.append(await receive())
        observed.append(await receive())
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    sent, _received = run_raw_boundary(
        headers=[(b"content-length", b"3")],
        inbound=[
            {"type": "http.request", "body": b"abc", "more_body": False},
            {"type": "http.disconnect"},
        ],
        app=read_twice,
    )

    assert sent[0]["status"] == 204
    assert observed == [
        {"type": "http.request", "body": b"abc", "more_body": False},
        {"type": "http.disconnect"},
    ]
