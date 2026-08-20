"""Non-leaking OpenAI-compatible JSON provider for strict Agent stages."""

from __future__ import annotations

import json
import logging
import math
import re
import time
from copy import deepcopy
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import TypeVar, cast

import httpx
from pydantic import BaseModel, SecretStr, ValidationError

from ..config import DEFAULT_LLM_HOST, validate_llm_endpoint
from .prompts import SECURITY_PREAMBLE, StageName
from .runtime import (
    CriticActions,
    CriticFlag,
    CriticStageOutput,
    DiagnosisStageOutput,
    EvidenceNode,
    EvidenceStageOutput,
    FORBIDDEN_AUDIT_KEYS,
    MechanismItem,
    MechanismStageOutput,
    ReasoningPath,
    STAGE_MODELS,
    StageOutput,
)


MODEL_PROVIDER_NOT_CONFIGURED = "MODEL_PROVIDER_NOT_CONFIGURED"
MODEL_REQUEST_REJECTED = "MODEL_REQUEST_REJECTED"
MODEL_PROVIDER_UNAVAILABLE = "MODEL_PROVIDER_UNAVAILABLE"
MODEL_RESPONSE_INVALID = "MODEL_RESPONSE_INVALID"
PROVIDER_ERROR_CODES = frozenset(
    {
        MODEL_PROVIDER_NOT_CONFIGURED,
        MODEL_REQUEST_REJECTED,
        MODEL_PROVIDER_UNAVAILABLE,
        MODEL_RESPONSE_INVALID,
    }
)
UNTRUSTED_DATA_OPEN = "<UNTRUSTED_CLINICAL_DATA_JSON>"
UNTRUSTED_DATA_CLOSE = "</UNTRUSTED_CLINICAL_DATA_JSON>"
_MODEL_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}")
_LOGGER = logging.getLogger(__name__)


class ProviderError(RuntimeError):
    """Stable provider failure without response, request, or credential details."""

    def __init__(self, code: str) -> None:
        self.code = code if code in PROVIDER_ERROR_CODES else MODEL_PROVIDER_UNAVAILABLE
        super().__init__(self.code)


class _InvalidResponse(Exception):
    pass


class _DeadlineExceeded(Exception):
    pass


@dataclass(frozen=True)
class _AttemptOutcome:
    result: BaseModel | None = None
    code: str | None = None
    reason: str | None = None
    retryable: bool = False
    retry_after: str | None = None


ResponseModelT = TypeVar("ResponseModelT", bound=BaseModel)


class JsonLlmClient:
    """Synchronous bounded DeepSeek/OpenAI-compatible chat-completions client."""

    provider_name = "openai-compatible"
    api_version = "chat-completions-v1"

    def __init__(
        self,
        *,
        api_key: SecretStr,
        base_url: str = "https://api.deepseek.com",
        allowed_hosts: Sequence[str] | None = None,
        model: str = "deepseek-v4-flash",
        thinking: str = "enabled",
        reasoning_effort: str = "high",
        send_thinking: bool = False,
        send_reasoning_effort: bool = False,
        send_response_format: bool = True,
        strict_json_schema: bool = False,
        require_parameters: bool = False,
        max_tokens: int = 32768,
        temperature: float = 0.1,
        timeout_seconds: float = 120.0,
        max_attempts: int = 3,
        retry_base_seconds: float = 1.0,
        max_backoff_seconds: float = 8.0,
        max_retry_after_seconds: float = 30.0,
        max_response_bytes: int = 1_048_576,
        transport: httpx.BaseTransport | None = None,
        sleeper: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        configured = (
            isinstance(api_key, SecretStr)
            and bool(api_key.get_secret_value())
            and isinstance(model, str)
            and _MODEL_PATTERN.fullmatch(model) is not None
            and thinking in {"enabled", "disabled"}
            and reasoning_effort in {"low", "medium", "high"}
            and type(send_thinking) is bool
            and type(send_reasoning_effort) is bool
            and type(send_response_format) is bool
            and type(strict_json_schema) is bool
            and type(require_parameters) is bool
            and (not strict_json_schema or send_response_format)
            and _valid_real(temperature, 0.0, 2.0)
            and _valid_int(max_tokens, 1, 32768)
            and _valid_real(timeout_seconds, 0.0, 300.0, lower_inclusive=False)
            and _valid_int(max_attempts, 1, 5)
            and _valid_real(retry_base_seconds, 0.0, 30.0)
            and _valid_real(max_backoff_seconds, 0.0, 60.0)
            and _valid_real(max_retry_after_seconds, 0.0, 300.0)
            and _valid_int(max_response_bytes, 64, 4_194_304)
            and callable(sleeper)
            and callable(monotonic)
        )
        if not configured:
            raise ProviderError(MODEL_PROVIDER_NOT_CONFIGURED)

        endpoint_invalid = False
        normalized_url = ""
        safe_host = ""
        try:
            normalized_url, safe_host = validate_llm_endpoint(
                base_url,
                tuple(allowed_hosts) if allowed_hosts is not None else (DEFAULT_LLM_HOST,),
            )
        except (TypeError, ValueError):
            endpoint_invalid = True
        if endpoint_invalid:
            raise ProviderError(MODEL_PROVIDER_NOT_CONFIGURED)

        client_invalid = False
        client: httpx.Client | None = None
        try:
            client = httpx.Client(
                timeout=httpx.Timeout(float(timeout_seconds)),
                transport=transport,
                trust_env=False,
                follow_redirects=False,
            )
        except Exception:
            client_invalid = True
        if client_invalid or client is None:
            raise ProviderError(MODEL_PROVIDER_NOT_CONFIGURED)

        self._api_key = api_key
        self._client = client
        self._endpoint_url = f"{normalized_url}/chat/completions"
        self._safe_host = safe_host
        self.model = model
        self.thinking = thinking
        self.reasoning_effort = reasoning_effort
        self.send_thinking = send_thinking
        self.send_reasoning_effort = send_reasoning_effort
        self.send_response_format = send_response_format
        self.strict_json_schema = strict_json_schema
        self.require_parameters = require_parameters
        self.max_tokens = max_tokens
        self.temperature = float(temperature)
        self.timeout_seconds = float(timeout_seconds)
        self.max_attempts = max_attempts
        self.retry_base_seconds = float(retry_base_seconds)
        self.max_backoff_seconds = float(max_backoff_seconds)
        self.max_retry_after_seconds = float(max_retry_after_seconds)
        self.max_response_bytes = max_response_bytes
        self._sleeper = sleeper
        self._monotonic = monotonic

    def __repr__(self) -> str:
        return (
            "JsonLlmClient("
            f"host={self._safe_host!r}, model={self.model!r}, "
            f"max_attempts={self.max_attempts!r})"
        )

    def __enter__(self) -> "JsonLlmClient":
        return self

    def __exit__(self, _exc_type: object, _exc: object, _traceback: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def complete(
        self,
        stage: StageName,
        system_prompt: str,
        payload: dict[str, object],
    ) -> StageOutput:
        model_type = STAGE_MODELS.get(stage)
        if model_type is None:
            raise ProviderError(MODEL_RESPONSE_INVALID)

        return cast(
            StageOutput,
            self.complete_typed(
                system_prompt=system_prompt,
                payload=payload,
                response_model=model_type,
            ),
        )

    def complete_typed(
        self,
        *,
        system_prompt: str,
        payload: dict[str, object],
        response_model: type[ResponseModelT],
        timeout_seconds: float | None = None,
    ) -> ResponseModelT:
        """Complete one bounded JSON request and validate it into ``response_model``.

        This is the reusable typed-JSON seam for non-four-stage callers such as
        the synchronous Critical Agent. It preserves the same untrusted-data
        envelope, response-size bound, retry policy, and non-leaking errors as
        ``complete`` while allowing a stricter per-call deadline.
        """

        model_is_valid = False
        try:
            model_is_valid = issubclass(response_model, BaseModel)
        except TypeError:
            model_is_valid = False
        effective_timeout = (
            self.timeout_seconds if timeout_seconds is None else timeout_seconds
        )
        if (
            not model_is_valid
            or not isinstance(system_prompt, str)
            or not system_prompt.strip()
            or len(system_prompt) > 20_000
            or not isinstance(payload, dict)
            or _contains_forbidden_key(payload)
            or not _valid_real(
                effective_timeout,
                0.0,
                300.0,
                lower_inclusive=False,
            )
        ):
            raise ProviderError(MODEL_RESPONSE_INVALID)

        user_content = _encode_untrusted_payload(payload)
        if user_content is None:
            raise ProviderError(MODEL_REQUEST_REJECTED)
        effective_system_prompt = (
            system_prompt
            if SECURITY_PREAMBLE in system_prompt
            else f"{SECURITY_PREAMBLE}\n\n{system_prompt}"
        )
        request_payload: dict[str, object] = {
            "model": self.model,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "messages": [
                {"role": "system", "content": effective_system_prompt},
                {"role": "user", "content": user_content},
            ],
        }
        if self.send_response_format:
            request_payload["response_format"] = (
                _strict_response_format(response_model)
                if self.strict_json_schema
                else {"type": "json_object"}
            )
        if self.require_parameters:
            request_payload["provider"] = {"require_parameters": True}
        if self.send_thinking:
            request_payload["thinking"] = {"type": self.thinking}
        if self.send_reasoning_effort:
            request_payload["reasoning_effort"] = self.reasoning_effort
        headers = {
            "Authorization": f"Bearer {self._api_key.get_secret_value()}",
            "Content-Type": "application/json",
        }
        deadline = self._new_deadline(float(effective_timeout))
        if deadline is None:
            raise ProviderError(MODEL_PROVIDER_UNAVAILABLE)

        final_code = MODEL_PROVIDER_UNAVAILABLE
        final_reason = "deadline"
        attempts_used = 0
        for attempt in range(self.max_attempts):
            attempts_used = attempt + 1
            remaining = self._remaining(deadline)
            if remaining <= 0:
                final_code = MODEL_PROVIDER_UNAVAILABLE
                break
            outcome = self._attempt(
                model_type=response_model,
                request_payload=request_payload,
                headers=headers,
                deadline=deadline,
                timeout_seconds=remaining,
            )
            if outcome.result is not None:
                return cast(ResponseModelT, outcome.result)
            final_code = outcome.code or MODEL_PROVIDER_UNAVAILABLE
            final_reason = outcome.reason or "unspecified"
            if not outcome.retryable or attempt >= self.max_attempts - 1:
                break
            if not self._sleep_before_retry(attempt, outcome.retry_after, deadline):
                final_code = MODEL_PROVIDER_UNAVAILABLE
                break

        payload = {}
        request_payload = {}
        headers = {}
        _LOGGER.warning(
            "llm_provider_request_failed response_model=%s code=%s reason=%s attempts=%d",
            response_model.__name__,
            final_code,
            final_reason,
            attempts_used,
        )
        raise ProviderError(final_code)

    def _attempt(
        self,
        *,
        model_type: type[BaseModel],
        request_payload: dict[str, object],
        headers: dict[str, str],
        deadline: float,
        timeout_seconds: float,
    ) -> _AttemptOutcome:
        try:
            with self._client.stream(
                "POST",
                self._endpoint_url,
                json=request_payload,
                headers=headers,
                timeout=httpx.Timeout(timeout_seconds),
            ) as response:
                if self._remaining(deadline) <= 0:
                    raise _DeadlineExceeded
                status_code = response.status_code
                if status_code < 200 or status_code >= 300:
                    return _status_outcome(
                        status_code,
                        response.headers.get("Retry-After"),
                    )
                body = self._read_limited_body(response, deadline)
                if self._remaining(deadline) <= 0:
                    raise _DeadlineExceeded
                wire = json.loads(body.decode("utf-8"))
                if self._remaining(deadline) <= 0:
                    raise _DeadlineExceeded
                content = _extract_content(wire)
                parsed = _parse_json_object(content)
                if self._remaining(deadline) <= 0:
                    raise _DeadlineExceeded
                result = model_type.model_validate(parsed)
                if self._remaining(deadline) <= 0:
                    raise _DeadlineExceeded
                return _AttemptOutcome(result=result)
        except _DeadlineExceeded:
            return _AttemptOutcome(
                code=MODEL_PROVIDER_UNAVAILABLE,
                reason="deadline",
                retryable=False,
            )
        except httpx.DecodingError:
            return _AttemptOutcome(
                code=MODEL_RESPONSE_INVALID,
                reason="wire_decoding",
                retryable=True,
            )
        except (httpx.TimeoutException, httpx.TransportError):
            return _AttemptOutcome(
                code=MODEL_PROVIDER_UNAVAILABLE,
                reason="transport",
                retryable=True,
            )
        except UnicodeError:
            return _AttemptOutcome(
                code=MODEL_RESPONSE_INVALID,
                reason="wire_encoding",
                retryable=True,
            )
        except json.JSONDecodeError:
            return _AttemptOutcome(
                code=MODEL_RESPONSE_INVALID,
                reason="json_decode",
                retryable=True,
            )
        except ValidationError:
            return _AttemptOutcome(
                code=MODEL_RESPONSE_INVALID,
                reason="schema_validation",
                retryable=True,
            )
        except _InvalidResponse:
            return _AttemptOutcome(
                code=MODEL_RESPONSE_INVALID,
                reason="response_envelope",
                retryable=True,
            )
        except (TypeError, ValueError, OverflowError):
            return _AttemptOutcome(
                code=MODEL_REQUEST_REJECTED,
                reason="request_encoding",
                retryable=False,
            )
        except Exception:
            return _AttemptOutcome(
                code=MODEL_PROVIDER_UNAVAILABLE,
                reason="provider_internal",
                retryable=False,
            )

    def _read_limited_body(self, response: httpx.Response, deadline: float) -> bytes:
        content_length = response.headers.get("Content-Length")
        invalid_length = False
        parsed_length = 0
        if content_length is not None:
            try:
                parsed_length = int(content_length)
            except ValueError:
                invalid_length = True
            if parsed_length < 0 or parsed_length > self.max_response_bytes:
                invalid_length = True
        if invalid_length:
            raise _InvalidResponse

        body = bytearray()
        for chunk in response.iter_bytes():
            if self._remaining(deadline) <= 0:
                raise _DeadlineExceeded
            body.extend(chunk)
            if len(body) > self.max_response_bytes:
                raise _InvalidResponse
            if self._remaining(deadline) <= 0:
                raise _DeadlineExceeded
        if not body:
            raise _InvalidResponse
        return bytes(body)

    def _new_deadline(self, timeout_seconds: float | None = None) -> float | None:
        now: float | None = None
        try:
            candidate = float(self._monotonic())
            if math.isfinite(candidate):
                now = candidate
        except Exception:
            now = None
        timeout = self.timeout_seconds if timeout_seconds is None else timeout_seconds
        return None if now is None else now + timeout

    def _remaining(self, deadline: float) -> float:
        now: float | None = None
        try:
            candidate = float(self._monotonic())
            if math.isfinite(candidate):
                now = candidate
        except Exception:
            now = None
        if now is None:
            return 0.0
        return max(0.0, deadline - now)

    def _sleep_before_retry(
        self,
        attempt: int,
        retry_after: str | None,
        deadline: float,
    ) -> bool:
        delay = _retry_after_seconds(retry_after)
        if delay is None:
            delay = min(
                self.retry_base_seconds * (2**attempt),
                self.max_backoff_seconds,
            )
        else:
            delay = min(delay, self.max_retry_after_seconds)
        remaining = self._remaining(deadline)
        if remaining <= 0:
            return False
        bounded_delay = min(delay, remaining)
        sleep_failed = False
        if bounded_delay > 0:
            try:
                self._sleeper(bounded_delay)
            except Exception:
                sleep_failed = True
        return not sleep_failed and self._remaining(deadline) > 0


def _strict_response_format(model_type: type[BaseModel]) -> dict[str, object]:
    """Build an OpenAI-compatible strict JSON Schema response contract.

    Pydantic omits defaulted fields from ``required``. Strict structured-output
    providers require every property to be required, with nullable fields
    represented by their schema type rather than by omission. The transform is
    performed on a private copy and never mutates the model's cached schema.
    """

    raw_schema = deepcopy(model_type.model_json_schema())
    schema = cast(dict[str, object], _make_schema_strict(raw_schema))
    schema_name = re.sub(r"[^A-Za-z0-9_-]", "_", model_type.__name__)[:64]
    if not schema_name:
        schema_name = "response"
    return {
        "type": "json_schema",
        "json_schema": {
            "name": schema_name,
            "strict": True,
            "schema": schema,
        },
    }


def _make_schema_strict(value: object) -> object:
    if isinstance(value, list):
        return [_make_schema_strict(item) for item in value]
    if not isinstance(value, dict):
        return value

    transformed = {
        key: _make_schema_strict(item)
        for key, item in value.items()
        if key != "default"
    }
    properties = transformed.get("properties")
    if isinstance(properties, dict):
        transformed["additionalProperties"] = False
        transformed["required"] = list(properties)
    return transformed


def _valid_int(value: object, lower: int, upper: int) -> bool:
    return type(value) is int and lower <= value <= upper


def _valid_real(
    value: object,
    lower: float,
    upper: float,
    *,
    lower_inclusive: bool = True,
) -> bool:
    if type(value) not in {int, float}:
        return False
    numeric = float(value)
    if not math.isfinite(numeric):
        return False
    lower_ok = numeric >= lower if lower_inclusive else numeric > lower
    return lower_ok and numeric <= upper


def _status_outcome(status_code: int, retry_after: str | None) -> _AttemptOutcome:
    if status_code in {408, 429} or 500 <= status_code <= 599:
        return _AttemptOutcome(
            code=MODEL_PROVIDER_UNAVAILABLE,
            reason="provider_retryable_status",
            retryable=True,
            retry_after=retry_after,
        )
    if status_code in {401, 403, 404}:
        return _AttemptOutcome(
            code=MODEL_PROVIDER_NOT_CONFIGURED,
            reason="provider_configuration_status",
        )
    return _AttemptOutcome(
        code=MODEL_REQUEST_REJECTED,
        reason="provider_rejected_status",
    )


def _retry_after_seconds(value: str | None) -> float | None:
    if not value:
        return None
    try:
        parsed = float(value.strip())
        return max(0.0, parsed) if math.isfinite(parsed) else None
    except ValueError:
        parsed = None
    try:
        target = parsedate_to_datetime(value)
        if target.tzinfo is None:
            target = target.replace(tzinfo=UTC)
        return max(0.0, (target - datetime.now(UTC)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return None


def _extract_content(wire: object) -> str:
    if not isinstance(wire, dict):
        raise _InvalidResponse
    choices = wire.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise _InvalidResponse
    choice = choices[0]
    if "finish_reason" in choice and choice.get("finish_reason") != "stop":
        raise _InvalidResponse
    message = choice.get("message")
    if not isinstance(message, dict):
        raise _InvalidResponse
    if "refusal" in message and message.get("refusal") is not None:
        raise _InvalidResponse
    content = message.get("content")
    if not isinstance(content, str) or not content.strip():
        raise _InvalidResponse
    return content


def _parse_json_object(content: str) -> dict[str, object]:
    stripped = content.strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```(?:json)?\s*", "", stripped, flags=re.IGNORECASE)
        stripped = re.sub(r"\s*```$", "", stripped)
    parsed = json.loads(stripped)
    if not isinstance(parsed, dict):
        raise _InvalidResponse
    return parsed


def _encode_untrusted_payload(payload: dict[str, object]) -> str | None:
    encoded: str | None = None
    try:
        encoded = json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError, OverflowError):
        encoded = None
    if encoded is None:
        return None
    escaped = (
        encoded.replace("&", r"\u0026")
        .replace("<", r"\u003c")
        .replace(">", r"\u003e")
    )
    return f"{UNTRUSTED_DATA_OPEN}\n{escaped}\n{UNTRUSTED_DATA_CLOSE}"


def _contains_forbidden_key(value: object) -> bool:
    if isinstance(value, dict):
        return any(
            str(key).lstrip("_") in FORBIDDEN_AUDIT_KEYS
            or _contains_forbidden_key(item)
            for key, item in value.items()
        )
    if isinstance(value, list):
        return any(_contains_forbidden_key(item) for item in value)
    return False


__all__ = [
    "CriticActions",
    "CriticFlag",
    "CriticStageOutput",
    "DiagnosisStageOutput",
    "EvidenceNode",
    "EvidenceStageOutput",
    "JsonLlmClient",
    "MechanismItem",
    "MechanismStageOutput",
    "ProviderError",
    "ReasoningPath",
]
