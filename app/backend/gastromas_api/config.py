"""Validated backend settings loaded explicitly from process environment."""

from __future__ import annotations

import ipaddress
import math
import os
from pathlib import Path
import re
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)


DEFAULT_LLM_HOST = "api.deepseek.com"
DEFAULT_DASHSCOPE_HOST = "dashscope.aliyuncs.com"
DEFAULT_DASHSCOPE_BASE_URL = (
    "https://dashscope.aliyuncs.com/compatible-mode/v1"
)
DEFAULT_DASHSCOPE_MODEL = "qwen3-asr-flash-2026-02-10"
DASHSCOPE_ASR_MODEL_PATTERN = r"^(?:qwen3-asr-flash(?:-[0-9]{4}-[0-9]{2}-[0-9]{2})?|qwen-audio-3\.0-asr-flash)$"
BACKEND_ROOT = Path(__file__).resolve().parent.parent
_INTEGER_TEXT = re.compile(r"[+-]?\d+")
_COOKIE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
_PLACEHOLDER_SECRETS = frozenset(
    {"change-me", "changeme", "replace-me", "placeholder", "secret"}
)
_PLACEHOLDER_FRAGMENTS = ("change-me", "changeme", "replace-me", "placeholder")
_DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")


def normalize_allowed_hosts(value: object) -> tuple[str, ...]:
    """Normalize an explicit provider-host allowlist without DNS resolution."""

    if isinstance(value, str):
        raw_hosts = value.split(",")
    elif isinstance(value, (tuple, list)):
        raw_hosts = list(value)
    else:
        raise ValueError("allowed hosts must be a comma-separated string or sequence")
    hosts: list[str] = []
    for raw_host in raw_hosts:
        if not isinstance(raw_host, str):
            raise ValueError("allowed host must be a string")
        host = _canonical_host(raw_host)
        if host not in hosts:
            hosts.append(host)
    if not hosts or len(hosts) > 20:
        raise ValueError("allowed hosts must contain between 1 and 20 entries")
    return tuple(hosts)


def validate_llm_endpoint(base_url: object, allowed_hosts: object) -> tuple[str, str]:
    """Return a normalized HTTPS base URL and host or raise a safe ValueError."""

    if not isinstance(base_url, str) or not base_url:
        raise ValueError("provider URL must be a non-empty string")
    try:
        parsed = urlsplit(base_url)
        host = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise ValueError("provider URL is invalid") from exc
    if (
        parsed.scheme.lower() != "https"
        or not host
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("provider URL must be credential-free HTTPS without query or fragment")
    if port not in {None, 443}:
        raise ValueError("provider URL must use the HTTPS default port")
    canonical_host = _canonical_host(host)
    allowed = normalize_allowed_hosts(allowed_hosts)
    if canonical_host not in allowed:
        raise ValueError("provider host is not explicitly allowed")
    _reject_non_global_endpoint(canonical_host)
    path = parsed.path.rstrip("/")
    normalized = f"https://{canonical_host}{path}"
    return normalized, canonical_host


def normalize_allowed_origins(value: object) -> tuple[str, ...]:
    """Normalize exact HTTP origins without resolving or accepting wildcards."""

    if isinstance(value, str):
        raw_origins = value.split(",")
    elif isinstance(value, (tuple, list)):
        raw_origins = list(value)
    else:
        raise ValueError("allowed origins must be a comma-separated string or sequence")
    normalized: list[str] = []
    for raw_origin in raw_origins:
        if not isinstance(raw_origin, str):
            raise ValueError("allowed origin must be a string")
        origin = raw_origin.strip()
        if (
            not origin
            or "*" in origin
            or "\\" in origin
            or any(char.isspace() for char in origin)
        ):
            raise ValueError("allowed origin must be explicit")
        try:
            parsed = urlsplit(origin)
            host = parsed.hostname
            port = parsed.port
        except ValueError as exc:
            raise ValueError("allowed origin is invalid") from exc
        if (
            parsed.scheme.lower() not in {"http", "https"}
            or host is None
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("allowed origin must be an HTTP origin")
        canonical_host = _canonical_host(host)
        rendered_host = (
            f"[{canonical_host}]" if ":" in canonical_host else canonical_host
        )
        scheme = parsed.scheme.lower()
        default_port = 443 if scheme == "https" else 80
        rendered_port = "" if port in {None, default_port} else f":{port}"
        canonical = f"{scheme}://{rendered_host}{rendered_port}"
        if canonical not in normalized:
            normalized.append(canonical)
    if not normalized or len(normalized) > 20:
        raise ValueError("allowed origins must contain between 1 and 20 entries")
    return tuple(normalized)


def _canonical_host(value: str) -> str:
    host = value.strip().lower().rstrip(".")
    if not host or any(char.isspace() for char in host):
        raise ValueError("provider host is invalid")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if any(token in host for token in ("/", "@", "?", "#", ":")):
            raise ValueError("provider host must not contain URL components")
        try:
            host = host.encode("idna").decode("ascii")
        except UnicodeError as exc:
            raise ValueError("provider host is invalid") from exc
        if len(host) > 253 or any(
            _DNS_LABEL.fullmatch(label) is None for label in host.split(".")
        ):
            raise ValueError("provider host is invalid")
        return host
    return address.compressed


def _reject_non_global_endpoint(host: str) -> None:
    if host == "localhost" or host.endswith(".localhost"):
        raise ValueError("local provider endpoints are forbidden")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return
    if not address.is_global:
        raise ValueError("non-global provider IP literals are forbidden")


class Settings(BaseModel):
    """Runtime configuration with safe, non-secret development defaults."""

    model_config = ConfigDict(extra="forbid")

    environment: Literal["development", "production"] = "development"
    agent_mode: Literal["agents", "kg_only"] = "agents"
    external_llm_enabled: bool = False
    critical_agent_mode: Literal["stub", "rules", "llm", "disabled"] = "stub"
    critical_agent_profile: Literal["auto", "chest", "general", "pediatric_gastro"] = "auto"
    critical_agent_min_complaint_chars: int = Field(
        default=8, strict=True, ge=0, le=500
    )
    critical_agent_max_clarification_rounds: int = Field(
        default=3, strict=True, ge=1, le=3
    )
    critical_agent_timeout_seconds: float = Field(
        default=60.0,
        strict=True,
        gt=0,
        le=60,
        allow_inf_nan=False,
    )
    questionnaire_required: bool = False
    llm_base_url: str = "https://api.deepseek.com"
    llm_allowed_hosts: tuple[str, ...] = (DEFAULT_LLM_HOST,)
    llm_model: str = "deepseek-v4-flash"
    llm_thinking: Literal["enabled", "disabled"] = "enabled"
    llm_reasoning_effort: Literal["low", "medium", "high"] = "high"
    llm_send_thinking: bool = False
    llm_send_reasoning_effort: bool = False
    llm_send_response_format: bool = True
    llm_strict_json_schema: bool = False
    llm_require_parameters: bool = False
    llm_temperature: float = Field(
        default=0.1,
        strict=True,
        ge=0,
        le=2,
        allow_inf_nan=False,
    )
    llm_max_tokens: int = Field(default=32768, strict=True, ge=1, le=32768)
    llm_timeout_seconds: float = Field(
        default=120.0,
        strict=True,
        gt=0,
        le=300,
        allow_inf_nan=False,
    )
    llm_max_attempts: int = Field(default=3, strict=True, ge=1, le=5)
    llm_retry_base_seconds: float = Field(
        default=1.0,
        strict=True,
        ge=0,
        le=30,
        allow_inf_nan=False,
    )
    llm_max_backoff_seconds: float = Field(
        default=8.0,
        strict=True,
        ge=0,
        le=60,
        allow_inf_nan=False,
    )
    llm_max_retry_after_seconds: float = Field(
        default=30.0,
        strict=True,
        ge=0,
        le=300,
        allow_inf_nan=False,
    )
    llm_max_response_bytes: int = Field(
        default=1_048_576,
        strict=True,
        ge=64,
        le=4_194_304,
    )
    analysis_workers: int = Field(default=2, strict=True, ge=1, le=8)
    analysis_poll_interval_seconds: float = Field(
        default=0.25, strict=True, gt=0, le=10, allow_inf_nan=False
    )
    analysis_lease_seconds: int = Field(default=60, strict=True, ge=10, le=600)
    analysis_heartbeat_seconds: float = Field(
        default=15.0, strict=True, ge=1, le=300, allow_inf_nan=False
    )
    analysis_reaper_interval_seconds: float = Field(
        default=15.0, strict=True, ge=1, le=300, allow_inf_nan=False
    )
    worker_shutdown_timeout_seconds: float = Field(
        default=30.0, strict=True, ge=1, le=300, allow_inf_nan=False
    )
    worker_max_recovery_attempts: int = Field(default=3, strict=True, ge=1, le=20)
    llm_api_key: SecretStr | None = None
    doctor_access_code: SecretStr | None = None
    doctor_registration_code: SecretStr | None = None
    session_hmac_secret: SecretStr | None = None
    doctor_id: str = Field(default="doctor-primary", pattern=r"[A-Za-z0-9][A-Za-z0-9._:@-]{0,199}")
    doctor_display_name: str = Field(default="接诊医生", min_length=1, max_length=120)
    patient_session_ttl_seconds: int = Field(
        default=86_400, strict=True, ge=300, le=604_800
    )
    doctor_session_ttl_seconds: int = Field(
        default=28_800, strict=True, ge=300, le=604_800
    )
    patient_auth_cookie: str = "gastromas_patient_session"
    patient_csrf_cookie: str = "gastromas_patient_csrf"
    doctor_auth_cookie: str = "gastromas_doctor_session"
    doctor_csrf_cookie: str = "gastromas_doctor_csrf"
    cookie_secure: bool = False
    allowed_origins: tuple[str, ...] = (
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    )
    max_request_body_bytes: int = Field(
        default=262_144, strict=True, ge=65_536, le=10_485_760
    )
    speech_provider: Literal[
        "disabled", "qwen3_asr", "faster_whisper", "dashscope_qwen"
    ] = "qwen3_asr"
    speech_model: str = Field(
        default="Qwen/Qwen3-ASR-1.7B", min_length=1, max_length=200
    )
    speech_model_revision: str | None = Field(
        default=None,
        pattern=r"[0-9a-f]{40}",
    )
    speech_device: Literal["auto", "cpu", "cuda"] = "auto"
    speech_compute_type: Literal[
        "default", "int8", "int8_float16", "float16", "bfloat16", "float32"
    ] = "default"
    speech_context: str = Field(
        default=(
            "这是患者向医生用带中国地域口音的普通话描述身体不适的录音。"
            "请逐字忠实转写患者原话，不要总结、改写、推测或补充没有说出的信息。"
            "常见症状和医学词汇包括：头晕、头痛、肚子疼、胃痛、腹痛、"
            "上腹痛、下腹痛、右下腹痛、恶心、呕吐、反酸、烧心、腹胀、"
            "腹泻、便秘、便血、黑便、发热、乏力、食欲不振。"
        ),
        min_length=1,
        max_length=4_000,
    )
    speech_max_audio_bytes: int = Field(
        default=5_242_880, strict=True, ge=65_536, le=9_437_184
    )
    speech_max_duration_seconds: int = Field(
        default=60, strict=True, ge=1, le=300
    )
    dashscope_api_key: SecretStr | None = None
    dashscope_base_url: str = DEFAULT_DASHSCOPE_BASE_URL
    dashscope_allowed_hosts: tuple[str, ...] = (DEFAULT_DASHSCOPE_HOST,)
    dashscope_model: str = Field(
        default=DEFAULT_DASHSCOPE_MODEL,
        pattern=DASHSCOPE_ASR_MODEL_PATTERN,
    )
    dashscope_timeout_seconds: float = Field(
        default=30.0,
        strict=True,
        gt=0,
        le=120,
        allow_inf_nan=False,
    )
    dashscope_max_attempts: int = Field(default=2, strict=True, ge=1, le=3)
    login_rate_limit_attempts: int = Field(default=5, strict=True, ge=1, le=100)
    login_rate_limit_window_seconds: int = Field(
        default=300, strict=True, ge=10, le=86_400
    )
    database_path: Path = BACKEND_ROOT / "var/gastromas.sqlite3"
    kg_dir: Path = BACKEND_ROOT / "data/chestmas"
    index_dir: Path = BACKEND_ROOT / "var/chestmas-index"

    @field_validator("database_path", "kg_dir", "index_dir", mode="before")
    @classmethod
    def resolve_backend_path(cls, value: object) -> object:
        """Resolve configured relative paths against the installed backend root."""

        if not isinstance(value, (str, Path)):
            return value
        path = Path(value).expanduser()
        return path if path.is_absolute() else BACKEND_ROOT / path

    @field_validator(
        "llm_api_key", "doctor_access_code", "doctor_registration_code",
        "session_hmac_secret", "speech_model_revision", "dashscope_api_key",
        mode="before"
    )
    @classmethod
    def normalize_blank_secrets(cls, value: object) -> object:
        """Treat empty deployment placeholders as missing credentials."""

        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("speech_context")
    @classmethod
    def normalize_speech_context(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized or "\x00" in normalized:
            raise ValueError("speech context must be non-empty text")
        return normalized

    @field_validator("llm_allowed_hosts", mode="before")
    @classmethod
    def parse_allowed_hosts(cls, value: object) -> tuple[str, ...]:
        return normalize_allowed_hosts(value)

    @field_validator("dashscope_allowed_hosts", mode="before")
    @classmethod
    def parse_dashscope_allowed_hosts(cls, value: object) -> tuple[str, ...]:
        return normalize_allowed_hosts(value)

    @field_validator("allowed_origins", mode="before")
    @classmethod
    def parse_allowed_origins(cls, value: object) -> tuple[str, ...]:
        return normalize_allowed_origins(value)

    @field_validator(
        "patient_auth_cookie",
        "patient_csrf_cookie",
        "doctor_auth_cookie",
        "doctor_csrf_cookie",
    )
    @classmethod
    def validate_cookie_name(cls, value: str) -> str:
        if _COOKIE_NAME.fullmatch(value) is None:
            raise ValueError("cookie name is invalid")
        return value

    @field_validator(
        "llm_max_tokens",
        "llm_max_attempts",
        "llm_max_response_bytes",
        "analysis_workers",
        "analysis_lease_seconds",
        "worker_max_recovery_attempts",
        "patient_session_ttl_seconds",
        "doctor_session_ttl_seconds",
        "max_request_body_bytes",
        "speech_max_audio_bytes",
        "speech_max_duration_seconds",
        "login_rate_limit_attempts",
        "login_rate_limit_window_seconds",
        "critical_agent_min_complaint_chars",
        "critical_agent_max_clarification_rounds",
        "dashscope_max_attempts",
        mode="before",
    )
    @classmethod
    def parse_integer_environment_controls(cls, value: object) -> object:
        if isinstance(value, str) and _INTEGER_TEXT.fullmatch(value.strip()):
            return int(value)
        return value

    @field_validator(
        "llm_temperature",
        "llm_timeout_seconds",
        "llm_retry_base_seconds",
        "llm_max_backoff_seconds",
        "llm_max_retry_after_seconds",
        "critical_agent_timeout_seconds",
        "analysis_poll_interval_seconds",
        "analysis_heartbeat_seconds",
        "analysis_reaper_interval_seconds",
        "worker_shutdown_timeout_seconds",
        "dashscope_timeout_seconds",
        mode="before",
    )
    @classmethod
    def parse_float_environment_controls(cls, value: object) -> object:
        if isinstance(value, str):
            try:
                parsed = float(value)
            except ValueError:
                return value
            if math.isfinite(parsed):
                return parsed
        return value

    @model_validator(mode="after")
    def validate_provider_endpoint(self) -> Self:
        normalized_url, _host = validate_llm_endpoint(
            self.llm_base_url,
            self.llm_allowed_hosts,
        )
        self.llm_base_url = normalized_url
        dashscope_url, _dashscope_host = validate_llm_endpoint(
            self.dashscope_base_url,
            self.dashscope_allowed_hosts,
        )
        self.dashscope_base_url = dashscope_url
        cookie_names = {
            self.patient_auth_cookie,
            self.patient_csrf_cookie,
            self.doctor_auth_cookie,
            self.doctor_csrf_cookie,
        }
        if len(cookie_names) != 4:
            raise ValueError("cookie names must be distinct")
        if self.analysis_heartbeat_seconds > self.analysis_lease_seconds / 3:
            raise ValueError("analysis heartbeat must not exceed one third of the lease")
        if self.analysis_reaper_interval_seconds >= self.analysis_lease_seconds:
            raise ValueError("analysis reaper interval must be shorter than the lease")
        if self.llm_strict_json_schema and not self.llm_send_response_format:
            raise ValueError("strict JSON schema requires response_format")
        if (
            self.speech_provider == "qwen3_asr"
            and self.speech_compute_type not in {
                "default", "float16", "bfloat16", "float32"
            }
        ):
            raise ValueError("Qwen3-ASR requires a floating-point compute type")
        if (
            self.speech_provider == "faster_whisper"
            and self.speech_compute_type == "bfloat16"
        ):
            raise ValueError("faster-whisper does not support bfloat16")
        if self.environment == "production":
            self._validate_production_security()
        return self

    def _validate_production_security(self) -> None:
        session_secret = (
            self.session_hmac_secret.get_secret_value()
            if self.session_hmac_secret is not None
            else ""
        )
        access_code = (
            self.doctor_access_code.get_secret_value()
            if self.doctor_access_code is not None
            else ""
        )
        if not _is_deployment_secret(session_secret, minimum_length=32):
            raise ValueError("production session secret is not configured")
        if not _is_deployment_secret(access_code, minimum_length=12):
            raise ValueError("production doctor access code is not configured")
        if not self.cookie_secure:
            raise ValueError("production cookies must be secure")
        for origin in self.allowed_origins:
            parsed = urlsplit(origin)
            host = parsed.hostname or ""
            if parsed.scheme != "https" or host == "localhost" or host.endswith(".localhost"):
                raise ValueError("production origins must use public HTTPS hosts")
            try:
                address = ipaddress.ip_address(host)
            except ValueError:
                continue
            if not address.is_global:
                raise ValueError("production origins must use public HTTPS hosts")

    @classmethod
    def from_env(cls) -> Self:
        """Build settings from uppercase environment variables for known fields."""

        values: dict[str, str] = {}
        for field_name in cls.model_fields:
            upper = field_name.upper()
            shared_deepseek = (
                os.getenv("DEEPSEEK_API_KEY")
                if field_name == "llm_api_key"
                else None
            )
            if field_name == "environment":
                prefixed = os.getenv("GASTROMAS_ENV")
                if prefixed is None:
                    prefixed = os.getenv("GASTROMAS_ENVIRONMENT")
            else:
                prefixed = os.getenv(f"GASTROMAS_{upper}")
            legacy = os.getenv(upper)
            if prefixed is not None:
                values[field_name] = prefixed
            elif shared_deepseek is not None:
                values[field_name] = shared_deepseek
            elif legacy is not None:
                values[field_name] = legacy
        return cls.model_validate(values)

    def readiness_errors(self) -> list[str]:
        """Return stable machine-readable blockers for the selected agent mode."""

        errors: list[str] = []
        llm_required = (
            self.agent_mode == "agents"
            or self.critical_agent_mode == "llm"
        )
        if llm_required and not self.external_llm_enabled:
            errors.append("EXTERNAL_LLM_DISABLED")
        if llm_required and self.llm_api_key is None:
            errors.append("MODEL_PROVIDER_NOT_CONFIGURED")
        if (
            self.speech_provider == "dashscope_qwen"
            and self.dashscope_api_key is None
        ):
            errors.append("SPEECH_PROVIDER_NOT_CONFIGURED")
        return errors


def _is_deployment_secret(value: str, *, minimum_length: int) -> bool:
    normalized = value.strip()
    lowered = normalized.lower()
    minimum_unique = 8 if minimum_length >= 32 else 6
    return (
        len(normalized) >= minimum_length
        and len(set(normalized)) >= minimum_unique
        and lowered not in _PLACEHOLDER_SECRETS
        and not any(fragment in lowered for fragment in _PLACEHOLDER_FRAGMENTS)
        and not (normalized.startswith("<") and normalized.endswith(">"))
    )
