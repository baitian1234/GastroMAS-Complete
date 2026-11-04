from pathlib import Path

import pytest
from pydantic import ValidationError

from gastromas_api.config import Settings
from gastromas_api.worker import AnalysisWorker


def test_agents_mode_requires_explicit_external_llm_enablement(tmp_path: Path) -> None:
    settings = Settings(
        agent_mode="agents",
        external_llm_enabled=False,
        kg_dir=tmp_path,
    )

    assert "EXTERNAL_LLM_DISABLED" in settings.readiness_errors()


def test_agents_mode_requires_a_model_provider_key(tmp_path: Path) -> None:
    settings = Settings(
        agent_mode="agents",
        external_llm_enabled=True,
        kg_dir=tmp_path,
    )

    assert settings.readiness_errors() == ["MODEL_PROVIDER_NOT_CONFIGURED"]


def test_kg_only_mode_does_not_require_external_llm_configuration(
    tmp_path: Path,
) -> None:
    settings = Settings(agent_mode="kg_only", kg_dir=tmp_path)

    assert settings.readiness_errors() == []


def test_kg_only_with_llm_critical_requires_explicit_external_llm() -> None:
    settings = Settings(
        agent_mode="kg_only",
        critical_agent_mode="llm",
        external_llm_enabled=False,
        llm_api_key="test-key",
    )

    assert settings.readiness_errors() == ["EXTERNAL_LLM_DISABLED"]


def test_kg_only_with_llm_critical_requires_provider_key() -> None:
    settings = Settings(
        agent_mode="kg_only",
        critical_agent_mode="llm",
        external_llm_enabled=True,
    )

    assert settings.readiness_errors() == ["MODEL_PROVIDER_NOT_CONFIGURED"]


def test_critical_rounds_default_to_three_and_reject_unbounded_values() -> None:
    assert Settings().critical_agent_max_clarification_rounds == 3
    for invalid in (0, 4, 50):
        with pytest.raises(ValidationError):
            Settings(critical_agent_max_clarification_rounds=invalid)


def test_critical_timeout_defaults_to_sixty_and_is_bounded() -> None:
    assert Settings().critical_agent_timeout_seconds == 60.0
    with pytest.raises(ValidationError):
        Settings(critical_agent_timeout_seconds=60.1)


def test_from_env_resolves_runtime_paths_from_backend_root_not_process_cwd(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GASTROMAS_ENVIRONMENT", "production")
    monkeypatch.setenv("GASTROMAS_AGENT_MODE", "agents")
    monkeypatch.setenv("GASTROMAS_EXTERNAL_LLM_ENABLED", "true")
    monkeypatch.setenv("GASTROMAS_LLM_API_KEY", "provider-secret")
    monkeypatch.setenv("GASTROMAS_DOCTOR_ACCESS_CODE", "doctor-access-code-strong")
    monkeypatch.setenv(
        "GASTROMAS_SESSION_HMAC_SECRET",
        "session-hmac-secret-with-at-least-thirty-two-characters",
    )
    monkeypatch.setenv("GASTROMAS_COOKIE_SECURE", "true")
    monkeypatch.setenv("GASTROMAS_ALLOWED_ORIGINS", "https://clinic.example")
    monkeypatch.setenv("GASTROMAS_DATABASE_PATH", "runtime/gastromas.sqlite3")
    monkeypatch.setenv("GASTROMAS_KG_DIR", "runtime/kg")
    monkeypatch.setenv("GASTROMAS_INDEX_DIR", "runtime/index")

    settings = Settings.from_env()

    assert settings.environment == "production"
    assert settings.external_llm_enabled is True
    backend_root = Path(__file__).resolve().parents[1]
    assert settings.database_path == backend_root / "runtime/gastromas.sqlite3"
    assert settings.kg_dir == backend_root / "runtime/kg"
    assert settings.index_dir == backend_root / "runtime/index"
    assert settings.llm_api_key is not None
    assert settings.llm_api_key.get_secret_value() == "provider-secret"
    assert settings.doctor_access_code is not None
    assert settings.doctor_access_code.get_secret_value() == "doctor-access-code-strong"


def test_default_runtime_paths_point_to_bundled_and_generated_backend_assets() -> None:
    backend_root = Path(__file__).resolve().parents[1]

    settings = Settings()

    assert settings.database_path == backend_root / "var/gastromas.sqlite3"
    assert settings.kg_dir == backend_root / "data/chestmas"
    assert settings.index_dir == backend_root / "var/chestmas-index"
    assert settings.speech_provider == "qwen3_asr"
    assert settings.speech_model == "Qwen/Qwen3-ASR-1.7B"
    assert settings.speech_model_revision is None
    assert settings.speech_device == "auto"
    assert settings.speech_compute_type == "default"
    assert "头晕" in settings.speech_context
    assert "恶心" in settings.speech_context


def test_blank_secret_environment_values_are_treated_as_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LLM_API_KEY", "   ")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setenv("DOCTOR_ACCESS_CODE", "")
    monkeypatch.setenv("GASTROMAS_DASHSCOPE_API_KEY", "  ")

    settings = Settings.from_env()

    assert settings.llm_api_key is None
    assert settings.doctor_access_code is None
    assert settings.dashscope_api_key is None


def test_from_env_reuses_deepseek_api_key_for_critical_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GASTROMAS_LLM_API_KEY", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "shared-deepseek-test-key")

    settings = Settings.from_env()

    assert settings.llm_api_key is not None
    assert settings.llm_api_key.get_secret_value() == "shared-deepseek-test-key"


def test_app_specific_llm_key_overrides_shared_deepseek_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GASTROMAS_LLM_API_KEY", "app-specific-test-key")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "shared-deepseek-test-key")

    settings = Settings.from_env()

    assert settings.llm_api_key is not None
    assert settings.llm_api_key.get_secret_value() == "app-specific-test-key"


def test_dashscope_speech_configuration_is_region_bound_and_secret_safe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GASTROMAS_AGENT_MODE", "kg_only")
    monkeypatch.setenv("GASTROMAS_SPEECH_PROVIDER", "dashscope_qwen")
    monkeypatch.setenv("GASTROMAS_DASHSCOPE_API_KEY", "test-dashscope-secret")
    monkeypatch.setenv(
        "GASTROMAS_DASHSCOPE_BASE_URL",
        "https://dashscope.aliyuncs.com/compatible-mode/v1",
    )
    monkeypatch.setenv(
        "GASTROMAS_DASHSCOPE_ALLOWED_HOSTS",
        "dashscope.aliyuncs.com",
    )
    monkeypatch.setenv(
        "GASTROMAS_DASHSCOPE_MODEL",
        "qwen3-asr-flash-2026-02-10",
    )

    settings = Settings.from_env()

    assert settings.speech_provider == "dashscope_qwen"
    assert settings.dashscope_api_key is not None
    assert settings.dashscope_api_key.get_secret_value() == "test-dashscope-secret"
    assert settings.dashscope_base_url == (
        "https://dashscope.aliyuncs.com/compatible-mode/v1"
    )
    assert settings.dashscope_allowed_hosts == ("dashscope.aliyuncs.com",)
    assert settings.dashscope_model == "qwen3-asr-flash-2026-02-10"
    assert "test-dashscope-secret" not in repr(settings)
    assert settings.readiness_errors() == []


def test_dashscope_speech_requires_key_and_rejects_untrusted_endpoint() -> None:
    missing = Settings(agent_mode="kg_only", speech_provider="dashscope_qwen")
    assert missing.readiness_errors() == ["SPEECH_PROVIDER_NOT_CONFIGURED"]

    with pytest.raises(ValidationError):
        Settings(
            speech_provider="dashscope_qwen",
            dashscope_api_key="test-dashscope-secret",
            dashscope_base_url="https://attacker.example/compatible-mode/v1",
        )


def test_settings_forbid_unknown_configuration_keys() -> None:
    with pytest.raises(ValidationError, match="extra_forbidden"):
        Settings(unknown_setting="unsafe")


def test_settings_parse_explicit_llm_allowed_hosts_from_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LLM_BASE_URL", "https://gateway.example/v1")
    monkeypatch.setenv("LLM_ALLOWED_HOSTS", "gateway.example, backup.example")
    monkeypatch.setenv("GASTROMAS_LLM_SEND_THINKING", "true")
    monkeypatch.setenv("GASTROMAS_LLM_SEND_REASONING_EFFORT", "true")
    monkeypatch.setenv("GASTROMAS_LLM_SEND_RESPONSE_FORMAT", "false")
    monkeypatch.setenv("GASTROMAS_LLM_REQUIRE_PARAMETERS", "true")

    settings = Settings.from_env()

    assert settings.llm_allowed_hosts == ("gateway.example", "backup.example")
    assert settings.llm_send_thinking is True
    assert settings.llm_send_reasoning_effort is True
    assert settings.llm_send_response_format is False
    assert settings.llm_require_parameters is True


def test_generic_provider_capability_defaults_omit_vendor_extensions() -> None:
    settings = Settings()

    assert settings.llm_send_thinking is False
    assert settings.llm_send_reasoning_effort is False
    assert settings.llm_send_response_format is True
    assert settings.llm_strict_json_schema is False
    assert settings.llm_require_parameters is False


def test_strict_json_schema_requires_response_format() -> None:
    with pytest.raises(ValidationError, match="strict JSON schema requires response_format"):
        Settings(llm_strict_json_schema=True, llm_send_response_format=False)


@pytest.mark.parametrize(
    "overrides",
    [
        {"llm_base_url": "http://api.deepseek.com"},
        {"llm_base_url": "https://user:secret@api.deepseek.com"},
        {"llm_base_url": "https://attacker.example"},
        {
            "llm_base_url": "https://127.0.0.1",
            "llm_allowed_hosts": ("127.0.0.1",),
        },
        {"llm_temperature": True},
        {"llm_temperature": float("nan")},
        {"llm_timeout_seconds": float("inf")},
        {"llm_max_attempts": True},
        {"llm_max_response_bytes": 4_194_305},
    ],
)
def test_settings_reject_unsafe_endpoint_and_numeric_controls(
    overrides: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        Settings(**overrides)


def test_analysis_workers_defaults_to_two_and_parses_current_env_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert Settings().analysis_workers == 2

    monkeypatch.setenv("ANALYSIS_WORKERS", "4")

    assert Settings.from_env().analysis_workers == 4


def test_prefixed_environment_value_wins_over_legacy_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ANALYSIS_WORKERS", "3")
    monkeypatch.setenv("GASTROMAS_ANALYSIS_WORKERS", "5")

    assert Settings.from_env().analysis_workers == 5


def test_legacy_environment_name_remains_a_compatibility_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ANALYSIS_WORKERS", "4")

    assert Settings.from_env().analysis_workers == 4


def test_design_environment_name_enables_production_guards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GASTROMAS_ENV", "production")

    with pytest.raises(ValidationError):
        Settings.from_env()


def test_allowed_origins_are_explicit_normalized_and_deduplicated() -> None:
    settings = Settings(
        allowed_origins=(
            "https://Clinic.Example/",
            "https://clinic.example",
            "http://127.0.0.1:5173",
        )
    )

    assert settings.allowed_origins == (
        "https://clinic.example",
        "http://127.0.0.1:5173",
    )


@pytest.mark.parametrize(
    "origin",
    [
        "*",
        "https://*.example.com",
        "https://user:pass@clinic.example",
        "https://clinic.example/path",
        "https://clinic.example?token=secret",
        "file:///tmp/app",
        "https://clinic.example\\path",
        "https://bad_host.example",
        "https://bad%host.example",
    ],
)
def test_allowed_origins_reject_wildcards_credentials_and_non_origins(
    origin: str,
) -> None:
    with pytest.raises(ValidationError):
        Settings(allowed_origins=(origin,))


def test_production_requires_secure_cookie_secrets_access_code_and_https_origin() -> None:
    base = {
        "environment": "production",
        "session_hmac_secret": "session-hmac-secret-with-at-least-thirty-two-characters",
        "doctor_access_code": "doctor-access-code-strong",
        "cookie_secure": True,
        "allowed_origins": ("https://clinic.example",),
    }

    Settings(**base)

    for field, value in (
        ("session_hmac_secret", None),
        ("session_hmac_secret", "change-me"),
        ("doctor_access_code", None),
        ("doctor_access_code", "doctor"),
        ("cookie_secure", False),
        ("allowed_origins", ("http://clinic.example",)),
        ("allowed_origins", ("https://localhost:5173",)),
        ("session_hmac_secret", "a" * 32),
        ("session_hmac_secret", "change-me" * 4),
        ("doctor_access_code", "b" * 12),
    ):
        with pytest.raises(ValidationError):
            Settings(**{**base, field: value})


def test_cookie_names_are_distinct_and_worker_http_limits_are_bounded() -> None:
    settings = Settings()

    assert len(
        {
            settings.patient_auth_cookie,
            settings.patient_csrf_cookie,
            settings.doctor_auth_cookie,
            settings.doctor_csrf_cookie,
        }
    ) == 4
    assert settings.analysis_heartbeat_seconds <= settings.analysis_lease_seconds / 3

    worker = AnalysisWorker(
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        concurrency=settings.analysis_workers,
        lease_seconds=settings.analysis_lease_seconds,
        heartbeat_seconds=settings.analysis_heartbeat_seconds,
        poll_seconds=settings.analysis_poll_interval_seconds,
        recovery_seconds=settings.analysis_reaper_interval_seconds,
        max_recovery_attempts=settings.worker_max_recovery_attempts,
    )
    assert worker.lease_seconds == settings.analysis_lease_seconds

    with pytest.raises(ValidationError):
        Settings(patient_auth_cookie="same", patient_csrf_cookie="same")
    with pytest.raises(ValidationError):
        Settings(analysis_heartbeat_seconds=30.0, analysis_lease_seconds=30.0)
    with pytest.raises(ValidationError):
        Settings(analysis_heartbeat_seconds=21.0, analysis_lease_seconds=60)
    with pytest.raises(ValidationError):
        Settings(max_request_body_bytes=1_024)
    with pytest.raises(ValidationError):
        Settings(login_rate_limit_attempts=0)


@pytest.mark.parametrize("value", [True, 0, 9, "1.5"])
def test_analysis_workers_is_a_strict_bounded_integer(value: object) -> None:
    with pytest.raises(ValidationError):
        Settings(analysis_workers=value)
