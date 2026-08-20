"""HTTP boundary utilities with bounded bodies and non-cacheable API responses."""

from __future__ import annotations

import hmac
import re
from collections.abc import Collection
from typing import Literal
from uuid import UUID, uuid4

import anyio
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .problems import ProblemException, build_problem


TransportChannel = Literal["web", "mini"]
_IDEMPOTENCY_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{31,127}\Z")
_CONTENT_LENGTH = re.compile(r"(?:0|[1-9][0-9]*)\Z")
_API_PREFIX = "/api/v1"
_SPEECH_TRANSCRIPTION_PATH = re.compile(
    r"/api/v1/patient/cases/[^/]+/speech/transcriptions\Z"
)
_SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"cache-control", b"no-store"),
    (b"pragma", b"no-cache"),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
)


def normalize_request_id(value: object) -> str:
    """Retain only a canonical UUIDv4; generate a safe opaque id otherwise."""

    if isinstance(value, str):
        try:
            parsed = UUID(value)
        except ValueError:
            parsed = None
        if parsed is not None and parsed.version == 4 and str(parsed) == value:
            return value
    return str(uuid4())


def strong_case_etag(case_id: str, revision: int) -> str:
    """Return the sole accepted strong ETag format for a revisioned case."""

    try:
        parsed = UUID(case_id)
    except (AttributeError, ValueError):
        parsed = None
    if (
        parsed is None
        or parsed.version != 4
        or str(parsed) != case_id
        or type(revision) is not int
        or revision < 0
    ):
        raise ValueError("case ETag input is invalid")
    return f'"case-{case_id}-r{revision}"'


def validate_if_match(
    value: object,
    *,
    case_id: str,
    expected_revision: int,
) -> str:
    """Require exactly one strong tag matching the request body's revision."""

    if value is None:
        raise ProblemException("PRECONDITION_REQUIRED")
    if not isinstance(value, str):
        raise ProblemException("PRECONDITION_FAILED")
    try:
        expected = strong_case_etag(case_id, expected_revision)
    except ValueError:
        raise ProblemException("PRECONDITION_FAILED") from None
    if not value.isascii() or not hmac.compare_digest(value, expected):
        raise ProblemException("PRECONDITION_FAILED")
    return expected


def require_idempotency_key(value: object) -> str:
    """Require a high-entropy-shaped caller credential for mutation replay."""

    if not isinstance(value, str) or _IDEMPOTENCY_KEY.fullmatch(value) is None:
        raise ProblemException("IDEMPOTENCY_KEY_REQUIRED")
    return value


def derive_transport_channel(
    *,
    origin: object,
    client_marker: object,
    allowed_origins: Collection[str],
) -> TransportChannel:
    """Separate browser cookie delivery from Mini bearer delivery at transport."""

    if isinstance(origin, str):
        if client_marker is not None or origin not in allowed_origins:
            raise ProblemException("BAD_REQUEST")
        return "web"
    if origin is None and client_marker == "wechat-mini-program":
        return "mini"
    raise ProblemException("BAD_REQUEST")


class ApiBoundaryMiddleware:
    """Buffer a bounded API body and add mandatory headers to every API response."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        max_body_bytes: int,
        max_speech_body_bytes: int | None = None,
        max_speech_concurrency: int = 4,
        speech_body_timeout_seconds: float = 30.0,
    ) -> None:
        if type(max_body_bytes) is not int or not 1 <= max_body_bytes <= 10_485_760:
            raise ValueError("max_body_bytes is invalid")
        if max_speech_body_bytes is None:
            max_speech_body_bytes = max_body_bytes
        if (
            type(max_speech_body_bytes) is not int
            or not max_body_bytes <= max_speech_body_bytes <= 10_485_760
        ):
            raise ValueError("max_speech_body_bytes is invalid")
        if type(max_speech_concurrency) is not int or not (
            1 <= max_speech_concurrency <= 32
        ):
            raise ValueError("max_speech_concurrency is invalid")
        if (
            isinstance(speech_body_timeout_seconds, bool)
            or not isinstance(speech_body_timeout_seconds, (int, float))
            or not 0 < speech_body_timeout_seconds <= 120
        ):
            raise ValueError("speech_body_timeout_seconds is invalid")
        self.app = app
        self.max_body_bytes = max_body_bytes
        self.max_speech_body_bytes = max_speech_body_bytes
        self.max_speech_concurrency = max_speech_concurrency
        self.speech_body_timeout_seconds = float(speech_body_timeout_seconds)
        self._active_speech_requests = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = str(scope.get("path", ""))
        is_speech_request = (
            scope.get("type") == "http"
            and str(scope.get("method", "GET")).upper() == "POST"
            and _SPEECH_TRANSCRIPTION_PATH.fullmatch(path) is not None
        )
        if not is_speech_request:
            await self._handle_api(scope, receive, send)
            return

        # This middleware is the outer API boundary, so this gate executes
        # before the multipart body is buffered or parsed.  In one event loop,
        # check-and-increment contains no await and is therefore atomic.
        if self._active_speech_requests >= self.max_speech_concurrency:
            request_id = normalize_request_id(_single_header(scope, b"x-request-id"))
            state = scope.setdefault("state", {})
            if isinstance(state, dict):
                state["request_id"] = request_id

            async def secure_send(message: Message) -> None:
                if message["type"] == "http.response.start":
                    original = list(message.get("headers", []))
                    protected = {name for name, _value in _SECURITY_HEADERS}
                    protected.add(b"x-request-id")
                    headers = [
                        (name, value)
                        for name, value in original
                        if name.lower() not in protected
                    ]
                    headers.extend(_SECURITY_HEADERS)
                    headers.append((b"x-request-id", request_id.encode("ascii")))
                    message = {**message, "headers": headers}
                await send(message)

            await _send_problem(
                secure_send,
                ProblemException("SPEECH_UNAVAILABLE"),
                request_id,
            )
            return

        self._active_speech_requests += 1
        try:
            await self._handle_api(scope, receive, send)
        finally:
            self._active_speech_requests -= 1

    async def _handle_api(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        path = str(scope.get("path", ""))
        if scope["type"] != "http" or not (
            path == _API_PREFIX or path.startswith(f"{_API_PREFIX}/")
        ):
            await self.app(scope, receive, send)
            return

        request_id = normalize_request_id(_single_header(scope, b"x-request-id"))
        state = scope.setdefault("state", {})
        if isinstance(state, dict):
            state["request_id"] = request_id

        response_started = False

        async def secure_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                if response_started:
                    raise RuntimeError("duplicate response start")
                response_started = True
                original = list(message.get("headers", []))
                protected = {name for name, _value in _SECURITY_HEADERS}
                protected.add(b"x-request-id")
                headers = [
                    (name, value)
                    for name, value in original
                    if name.lower() not in protected
                ]
                headers.extend(_SECURITY_HEADERS)
                headers.append((b"x-request-id", request_id.encode("ascii")))
                message = {**message, "headers": headers}
            await send(message)

        method = str(scope.get("method", "GET")).upper()
        is_speech_request = (
            method == "POST"
            and _SPEECH_TRANSCRIPTION_PATH.fullmatch(path) is not None
        )
        bounded_methods = {"POST", "PUT", "PATCH", "DELETE"}
        replay_receive = receive
        if method in bounded_methods:
            body_limit = (
                self.max_speech_body_bytes
                if is_speech_request
                else self.max_body_bytes
            )
            content_lengths = _header_values(scope, b"content-length")
            transfer_encodings = _header_values(scope, b"transfer-encoding")
            declared: int | None = None
            if len(content_lengths) > 1 or (
                content_lengths and transfer_encodings
            ):
                await _send_problem(
                    secure_send,
                    ProblemException("BAD_REQUEST"),
                    request_id,
                )
                return
            if content_lengths:
                if _CONTENT_LENGTH.fullmatch(content_lengths[0]) is None:
                    await _send_problem(
                        secure_send,
                        ProblemException("BAD_REQUEST"),
                        request_id,
                    )
                    return
                limit_text = str(body_limit)
                if len(content_lengths[0]) > len(limit_text) or (
                    len(content_lengths[0]) == len(limit_text)
                    and content_lengths[0] > limit_text
                ):
                    await _send_problem(
                        secure_send,
                        ProblemException("PAYLOAD_TOO_LARGE"),
                        request_id,
                    )
                    return
                declared = int(content_lengths[0])
            try:
                if is_speech_request:
                    with anyio.fail_after(self.speech_body_timeout_seconds):
                        body, error = await _read_bounded_body(receive, body_limit)
                else:
                    body, error = await _read_bounded_body(receive, body_limit)
            except TimeoutError:
                await _send_problem(
                    secure_send,
                    ProblemException("REQUEST_TIMEOUT"),
                    request_id,
                )
                return
            if error is not None:
                await _send_problem(secure_send, ProblemException(error), request_id)
                return
            if declared is not None and len(body) != declared:
                await _send_problem(
                    secure_send,
                    ProblemException("BAD_REQUEST"),
                    request_id,
                )
                return
            replay_receive = _replay_body(body, receive)

        try:
            await self.app(scope, replay_receive, secure_send)
        except ProblemException as exc:
            if response_started:
                raise
            await _send_problem(secure_send, exc, request_id)
        except Exception:
            if response_started:
                raise
            await _send_problem(
                secure_send,
                ProblemException("INTERNAL_ERROR"),
                request_id,
            )


def _header_values(scope: Scope, name: bytes) -> list[str]:
    values: list[str] = []
    for raw_name, raw_value in scope.get("headers", []):
        if raw_name.lower() != name:
            continue
        try:
            values.append(raw_value.decode("latin-1"))
        except UnicodeError:
            values.append("")
    return values


def _single_header(scope: Scope, name: bytes) -> str | None:
    values = _header_values(scope, name)
    return values[0] if len(values) == 1 else None


async def _read_bounded_body(
    receive: Receive,
    limit: int,
) -> tuple[bytes, str | None]:
    body = bytearray()
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            return b"", "BAD_REQUEST"
        if message["type"] != "http.request":
            return b"", "BAD_REQUEST"
        chunk = message.get("body", b"")
        if not isinstance(chunk, bytes):
            return b"", "BAD_REQUEST"
        if len(chunk) > limit - len(body):
            body.clear()
            return b"", "PAYLOAD_TOO_LARGE"
        body.extend(chunk)
        if not message.get("more_body", False):
            return bytes(body), None


def _replay_body(body: bytes, original_receive: Receive) -> Receive:
    delivered = False

    async def receive() -> Message:
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await original_receive()

    return receive


async def _send_problem(
    send: Send,
    exception: ProblemException,
    request_id: str,
) -> None:
    body = build_problem(exception, request_id=request_id).model_dump_json(
        by_alias=True
    ).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": exception.status_code,
            "headers": [
                (b"content-type", b"application/json; charset=utf-8"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body, "more_body": False})
