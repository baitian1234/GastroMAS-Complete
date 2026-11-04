from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from gastromas_api.agent.retrieval import KnowledgeIndex
from gastromas_api.config import Settings
from gastromas_api.main import create_app


BACKEND_ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "https://clinic.example"


def test_web_application_ready_with_real_chestmas_snapshot(tmp_path: Path) -> None:
    kg_dir=BACKEND_ROOT / "data/chestmas"
    index_dir=tmp_path / "chest-index"
    KnowledgeIndex.build(kg_dir,index_dir)
    settings=Settings(agent_mode="kg_only",critical_agent_mode="disabled",speech_provider="disabled",
        kg_dir=kg_dir,index_dir=index_dir,database_path=tmp_path/"chest.sqlite3",
        session_hmac_secret=SecretStr("s"*64),doctor_access_code=SecretStr("doctor-access-code-strong"))
    with TestClient(create_app(settings)) as client:
        response=client.get("/api/v1/health/ready")
        assert response.status_code==200,response.text
        assert response.json()['kg']['nodes']==195
        assert response.json()['kg']['edges']==388
        assert response.json()['kg']['documents']==2667
        assert response.json()['index']['communities']==12
        client.app.state.context.runtime_bundle.index.manifest.counts['entities']-=1
        mismatch=client.get("/api/v1/health/ready")
        assert mismatch.status_code==503
        assert mismatch.json()['error']['code']=='RAG_UNAVAILABLE'


@pytest.fixture(scope="module")
def real_index_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    destination = tmp_path_factory.mktemp("api-real-index") / "knowledge-index"
    KnowledgeIndex.build(BACKEND_ROOT / "data/kg", destination)
    return destination


def app_settings(tmp_path: Path, real_index_dir: Path, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "agent_mode": "kg_only",
        "database_path": tmp_path / "gastromas.sqlite3",
        "kg_dir": BACKEND_ROOT / "data/kg",
        "index_dir": real_index_dir,
        "session_hmac_secret": SecretStr("s" * 64),
        "doctor_access_code": SecretStr("doctor-access-code-strong"),
        "allowed_origins": (ORIGIN,),
        "analysis_workers": 1,
        "analysis_poll_interval_seconds": 0.05,
        "analysis_lease_seconds": 10,
        "analysis_heartbeat_seconds": 1.0,
        "analysis_reaper_interval_seconds": 1.0,
    }
    values.update(overrides)
    return Settings.model_validate(values)


def test_live_remains_available_when_agents_runtime_is_not_configured(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    settings = app_settings(
        tmp_path,
        real_index_dir,
        agent_mode="agents",
        external_llm_enabled=True,
        llm_api_key=None,
    )

    with TestClient(create_app(settings)) as client:
        live = client.get("/api/v1/health/live")
        ready = client.get("/api/v1/health/ready")

    assert live.status_code == 200
    assert live.json() == {"status": "alive"}
    assert ready.status_code == 503
    assert ready.json()["error"]["code"] == "MODEL_PROVIDER_NOT_CONFIGURED"
    assert "path" not in ready.text.lower()


def test_kg_only_ready_reports_verified_graph_index_and_worker_counts(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    settings = app_settings(tmp_path, real_index_dir)

    with TestClient(create_app(settings)) as client:
        response = client.get("/api/v1/health/ready")
        meta = client.get("/api/v1/meta")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "mode": "kg_only",
        "kg": {
            "version": "local-pediatric-merged-v1",
            "nodes": 348,
            "edges": 1599,
            "documents": 2591,
        },
        "index": {
            "version": "knowledge-index-v1",
            "embedder": "blake2b-char-ngram-v1",
            "textUnits": 2591,
            "entities": 348,
            "communities": 37,
        },
        "worker": {"status": "healthy", "workers": 1},
    }
    assert meta.status_code == 200
    assert meta.json()["runtime"] == {
        "agentVersion": "gastromas-kg-only-runtime-v1",
        "kgVersion": "local-pediatric-merged-v1",
        "indexVersion": "knowledge-index-v1",
        "embedderVersion": "blake2b-char-ngram-v1",
    }


def test_ready_rechecks_worker_health_instead_of_caching_startup_success(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    app = create_app(app_settings(tmp_path, real_index_dir))

    with TestClient(app) as client:
        assert client.get("/api/v1/health/ready").status_code == 200
        app.state.context.worker.stop()
        response = client.get("/api/v1/health/ready")
        mutation = client.post(
            "/api/v1/patient/cases",
            json={},
            headers={
                "X-GastroMAS-Client": "wechat-mini-program",
                "Idempotency-Key": "WorkerStopped_8JkL3mN0pQ5rS9tU6vW2xY7zA4bC1dE",
            },
        )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "WORKER_UNAVAILABLE"
    assert mutation.status_code == 503
    assert mutation.json()["error"]["code"] == "WORKER_UNAVAILABLE"


def test_owned_draft_creation_does_not_depend_on_analysis_worker(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    config = app_settings(tmp_path, real_index_dir)
    app = create_app(config)

    with TestClient(app) as client:
        registration = client.post(
            "/api/v1/auth/patients/register",
            json={
                "username": "patient_worker_independent",
                "password": "PatientWorkerIndependent2026!",
                "displayName": "测试患者",
                "phone": "13800000009",
                "birthDate": "1990-01-02",
                "sex": "女",
            },
            headers={"Origin": ORIGIN},
        )
        assert registration.status_code == 201, registration.text
        csrf = client.cookies.get(config.patient_csrf_cookie)
        assert csrf is not None

        app.state.context.worker.stop()
        ready = client.get("/api/v1/health/ready")
        created = client.post(
            "/api/v1/patient/me/cases",
            json={},
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf,
                "Idempotency-Key": (
                    "OwnedDraftWithoutWorker_8JkL3mN0pQ5rS9tU6vW2xY7zA4bC1"
                ),
            },
        )

    assert ready.status_code == 503
    assert ready.json()["error"]["code"] == "WORKER_UNAVAILABLE"
    assert created.status_code == 201, created.text
    assert created.json()["status"] == "draft"
    assert created.json()["analysisStatus"] == "not_started"
    assert created.json()["revision"] == 0


def test_worker_fault_still_allows_strict_web_role_session_logout(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    config = app_settings(tmp_path, real_index_dir)
    app = create_app(config)

    with TestClient(app) as client:
        patient = client.post(
            "/api/v1/patient/cases",
            json={},
            headers={
                "Origin": ORIGIN,
                "Idempotency-Key": "FaultLogoutPatient_9KmN4pQ1rS6tU0vW7xY3zA8bC5dE2fG",
            },
        )
        assert patient.status_code == 201
        doctor = client.post(
            "/api/v1/doctor/sessions",
            json={"accessCode": "doctor-access-code-strong"},
            headers={"Origin": ORIGIN},
        )
        assert doctor.status_code == 201
        patient_token = client.cookies.get(config.patient_auth_cookie)
        doctor_token = client.cookies.get(config.doctor_auth_cookie)
        patient_csrf = client.cookies.get(config.patient_csrf_cookie)
        doctor_csrf = client.cookies.get(config.doctor_csrf_cookie)
        auth_service = app.state.context.auth_service
        repository = app.state.context.repository
        app.state.context.worker.stop()

        missing_csrf = client.delete(
            "/api/v1/patient/sessions/current",
            headers={"Origin": ORIGIN},
        )
        wrong_csrf = client.delete(
            "/api/v1/doctor/sessions/current",
            headers={"Origin": ORIGIN, "X-CSRF-Token": "wrong-csrf-token"},
        )
        illegal_origin = client.delete(
            "/api/v1/patient/sessions/current",
            headers={
                "Origin": "https://evil.example",
                "X-CSRF-Token": patient_csrf,
            },
        )
        patient_before = repository.find_patient_session_by_token_hash(
            auth_service.patient_token_hash(patient_token)
        )
        doctor_before = repository.find_doctor_session_by_token_hash(
            auth_service.doctor_token_hash(doctor_token)
        )
        patient_logout = client.delete(
            "/api/v1/patient/sessions/current",
            headers={"Origin": ORIGIN, "X-CSRF-Token": patient_csrf},
        )
        doctor_logout = client.delete(
            "/api/v1/doctor/sessions/current",
            headers={"Origin": ORIGIN, "X-CSRF-Token": doctor_csrf},
        )
        patient_record = repository.find_patient_session_by_token_hash(
            auth_service.patient_token_hash(patient_token)
        )
        doctor_record = repository.find_doctor_session_by_token_hash(
            auth_service.doctor_token_hash(doctor_token)
        )

    assert missing_csrf.status_code == 403
    assert missing_csrf.json()["error"]["code"] == "CSRF_VALIDATION_FAILED"
    assert wrong_csrf.status_code == 403
    assert wrong_csrf.json()["error"]["code"] == "CSRF_VALIDATION_FAILED"
    assert illegal_origin.status_code == 400
    assert illegal_origin.json()["error"]["code"] == "CORS_ORIGIN_DENIED"
    assert patient_before is not None and patient_before.revoked_at is None
    assert doctor_before is not None and doctor_before.revoked_at is None
    assert patient_logout.status_code == doctor_logout.status_code == 204
    assert patient_record is not None and patient_record.revoked_at is not None
    assert doctor_record is not None and doctor_record.revoked_at is not None
    assert any(
        config.patient_auth_cookie in item and "Max-Age=0" in item
        for item in patient_logout.headers.get_list("set-cookie")
    )
    assert any(
        config.doctor_auth_cookie in item and "Max-Age=0" in item
        for item in doctor_logout.headers.get_list("set-cookie")
    )


def test_worker_fault_still_allows_strict_mini_role_session_logout(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    config = app_settings(tmp_path, real_index_dir)
    app = create_app(config)
    mini = {"X-GastroMAS-Client": "wechat-mini-program"}

    with TestClient(app) as client:
        patient = client.post(
            "/api/v1/patient/cases",
            json={},
            headers={
                **mini,
                "Idempotency-Key": (
                    "FaultMiniLogoutPatient_3LmP8qR5sT0uV7wX4yZ1aB6cD9eF2gH"
                ),
            },
        )
        assert patient.status_code == 201
        doctor = client.post(
            "/api/v1/doctor/sessions",
            json={"accessCode": "doctor-access-code-strong"},
            headers=mini,
        )
        assert doctor.status_code == 201
        patient_token = patient.json()["accessToken"]
        doctor_token = doctor.json()["accessToken"]
        patient_headers = {**mini, "Authorization": f"Bearer {patient_token}"}
        doctor_headers = {**mini, "Authorization": f"Bearer {doctor_token}"}
        auth_service = app.state.context.auth_service
        repository = app.state.context.repository
        app.state.context.worker.stop()

        missing_marker = client.delete(
            "/api/v1/patient/sessions/current",
            headers={"Authorization": f"Bearer {patient_token}"},
        )
        wrong_role = client.delete(
            "/api/v1/doctor/sessions/current",
            headers=patient_headers,
        )
        patient_before = repository.find_patient_session_by_token_hash(
            auth_service.patient_token_hash(patient_token)
        )
        doctor_before = repository.find_doctor_session_by_token_hash(
            auth_service.doctor_token_hash(doctor_token)
        )
        patient_logout = client.delete(
            "/api/v1/patient/sessions/current",
            headers=patient_headers,
        )
        doctor_logout = client.delete(
            "/api/v1/doctor/sessions/current",
            headers=doctor_headers,
        )
        patient_record = repository.find_patient_session_by_token_hash(
            auth_service.patient_token_hash(patient_token)
        )
        doctor_record = repository.find_doctor_session_by_token_hash(
            auth_service.doctor_token_hash(doctor_token)
        )

    assert missing_marker.status_code == 401
    assert missing_marker.json()["error"]["code"] == "AUTHENTICATION_FAILED"
    assert wrong_role.status_code == 401
    assert wrong_role.json()["error"]["code"] == "AUTHENTICATION_FAILED"
    assert patient_before is not None and patient_before.revoked_at is None
    assert doctor_before is not None and doctor_before.revoked_at is None
    assert patient_logout.status_code == doctor_logout.status_code == 204
    assert patient_record is not None and patient_record.revoked_at is not None
    assert doctor_record is not None and doctor_record.revoked_at is not None
    assert patient_logout.headers.get_list("set-cookie") == []
    assert doctor_logout.headers.get_list("set-cookie") == []


def test_lifespan_stops_worker_before_closing_runtime_provider(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    from gastromas_api import main
    from gastromas_api.runtime_factory import build_runtime

    settings = app_settings(tmp_path, real_index_dir)
    bundle = build_runtime(settings)
    events: list[str] = []

    class FakeWorker:
        worker_count = 1
        is_running = False
        is_healthy = False
        health_error = None

        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        def start(self) -> None:
            self.is_running = True
            self.is_healthy = True
            events.append("worker-start")

        def stop(self, *, timeout_seconds: float | None = None) -> bool:
            assert timeout_seconds == settings.worker_shutdown_timeout_seconds
            self.is_healthy = False
            self.is_running = False
            events.append("worker-stop")
            return True

        def wake(self) -> None:
            pass

    original_close = bundle.close

    def close() -> None:
        events.append("runtime-close")
        original_close()

    monkeypatch.setattr(main, "AnalysisWorker", FakeWorker)
    monkeypatch.setattr(bundle, "close", close)

    with TestClient(create_app(settings, runtime=bundle)) as client:
        assert client.get("/api/v1/health/live").status_code == 200

    assert events == ["worker-start", "worker-stop", "runtime-close"]


def test_lifespan_closes_prediagnosis_critical_agent_independently(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    from gastromas_api import main
    from gastromas_api.runtime_factory import build_runtime

    settings = app_settings(tmp_path, real_index_dir)
    bundle = build_runtime(settings)

    class CloseProbeCriticalAgent:
        agent_version = "critical-close-probe-v1"

        def __init__(self) -> None:
            self.close_count = 0

        def assess(self, _case: object) -> object:
            raise AssertionError("assessment is not part of this lifecycle test")

        def close(self) -> None:
            self.close_count += 1

    critical = CloseProbeCriticalAgent()

    def build_probe(*_args: object, **_kwargs: object) -> object:
        return critical

    monkeypatch.setattr(main, "build_critical_agent", build_probe)
    app = create_app(settings, runtime=bundle)

    with TestClient(app) as client:
        assert client.get("/api/v1/health/live").status_code == 200
        assert app.state.context.critical_agent is critical

    assert critical.close_count == 1


def test_shutdown_timeout_never_closes_provider_under_live_worker_threads(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    from gastromas_api import main
    from gastromas_api.runtime_factory import build_runtime

    config = app_settings(tmp_path, real_index_dir)
    bundle = build_runtime(config)
    events: list[str] = []

    class TimedOutWorker:
        worker_count = 1
        is_running = False
        is_healthy = False
        health_error = None

        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        def start(self) -> None:
            self.is_running = True
            self.is_healthy = True

        def stop(self, *, timeout_seconds: float | None = None) -> bool:
            assert timeout_seconds == config.worker_shutdown_timeout_seconds
            self.is_healthy = False
            events.append("worker-timeout")
            return False

        def wake(self) -> None:
            pass

    original_close = bundle.close

    def close() -> None:
        events.append("runtime-close")
        original_close()

    monkeypatch.setattr(main, "AnalysisWorker", TimedOutWorker)
    monkeypatch.setattr(bundle, "close", close)
    app = create_app(config, runtime=bundle)

    with TestClient(app) as client:
        assert client.get("/api/v1/health/ready").status_code == 200

    assert events == ["worker-timeout"]
    assert app.state.context.startup_error == "WORKER_UNAVAILABLE"


def test_ready_database_probe_explicitly_closes_its_snapshot_connection(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    app = create_app(app_settings(tmp_path, real_index_dir))

    with TestClient(app) as client:
        repository = app.state.context.repository
        original_connect = repository.connect
        closed: list[bool] = []

        class ConnectionProxy:
            def __init__(self) -> None:
                self.connection = original_connect()
                self.is_snapshot = False

            def execute(self, *args: object, **kwargs: object) -> object:
                if args and args[0] == "PRAGMA query_only = ON":
                    self.is_snapshot = True
                return self.connection.execute(*args, **kwargs)

            def __getattr__(self, name: str) -> object:
                return getattr(self.connection, name)

            @property
            def in_transaction(self) -> bool:
                return self.connection.in_transaction

            def rollback(self) -> None:
                self.connection.rollback()

            def close(self) -> None:
                self.connection.close()
                if self.is_snapshot:
                    closed.append(True)

        monkeypatch.setattr(repository, "connect", ConnectionProxy)
        response = client.get("/api/v1/health/ready")

    assert response.status_code == 200
    assert closed == [True]


def test_corrupt_real_resource_counts_fail_before_auth_or_worker_start(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    from types import SimpleNamespace

    from gastromas_api import main
    from gastromas_api.runtime_factory import build_runtime

    config = app_settings(tmp_path, real_index_dir)
    bundle = build_runtime(config)
    bundle.graph = SimpleNamespace(
        nodes={},
        edges=(),
        document_count=0,
        version="corrupt",
        score_paths=lambda _text: {},
    )
    worker_constructed: list[bool] = []

    class ForbiddenWorker:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            worker_constructed.append(True)

    monkeypatch.setattr(main, "AnalysisWorker", ForbiddenWorker)
    app = create_app(config, runtime=bundle)

    with TestClient(app) as client:
        response = client.get("/api/v1/health/ready")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "KG_UNAVAILABLE"
    assert worker_constructed == []
    assert app.state.context.worker is None


def test_empty_graph_probe_fails_before_worker_even_when_counts_look_correct(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    from types import SimpleNamespace

    from gastromas_api import main
    from gastromas_api.runtime_factory import build_runtime

    config = app_settings(tmp_path, real_index_dir)
    bundle = build_runtime(config)
    bundle.graph = SimpleNamespace(
        nodes={str(index): {} for index in range(348)},
        edges=tuple({} for _index in range(1599)),
        document_count=2591,
        version="count-shaped-corrupt",
        score_paths=lambda _text: {},
    )
    worker_constructed: list[bool] = []

    class ForbiddenWorker:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            worker_constructed.append(True)

    monkeypatch.setattr(main, "AnalysisWorker", ForbiddenWorker)
    app = create_app(config, runtime=bundle)

    with TestClient(app) as client:
        response = client.get("/api/v1/health/ready")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "KG_UNAVAILABLE"
    assert worker_constructed == []


def test_clean_shutdown_stops_mutations_and_clears_process_service_references(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    app = create_app(app_settings(tmp_path, real_index_dir))

    with TestClient(app) as client:
        context = app.state.context
        assert context.accepting_mutations is True
        assert client.get("/api/v1/health/ready").status_code == 200

    assert context.accepting_mutations is False
    assert context.worker is None
    assert context.runtime_bundle is None
    assert context.auth_service is None
    assert context.assembler is None
    assert context.case_service is None
    assert context.repository is None
