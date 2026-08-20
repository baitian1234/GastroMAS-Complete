from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from gastromas_api.agent.retrieval import KnowledgeIndex
from gastromas_api.config import Settings
from gastromas_api.http_security import strong_case_etag
from gastromas_api.main import create_app


BACKEND_ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "https://clinic.example"
MINI = {"X-GastroMAS-Client": "wechat-mini-program"}
PATIENT_CREATE = "PatientCreate_2OsV7aR4cU9xY3bQ0hW6kL1nM8gT5eD"
PATIENT_SAVE = "PatientSave_3PtW8bS5dV0yZ4cR1jX7mN2pQ9hU6fE"
PATIENT_SUBMIT = "PatientSubmit_4QuX9cT6eW1zA5dS2kY8nP3qR0jV7gF"
DOCTOR_START = "DoctorStart_5RvY0dU7fX2aB6eT3mZ9pQ4rS1kW8hG"
DOCTOR_SAVE = "DoctorSave_6SwZ1eV8gY3bC7fU4nA0qR5sT2mX9jH"
DOCTOR_COMPLETE = "DoctorComplete_7TxA2fW9hZ4cD8gV5pB1rS6tU3nY0kJ"
DOCTOR_REVISE = "DoctorRevise_8UyB3gX0jA5dE9hW6qC2sT7uV4pZ1mK"
DOCTOR_FEEDBACK = "DoctorFeedback_9VzC4hY1kB6eF0jX7rD3tU8vW5qA2nL"


@pytest.fixture(scope="module")
def real_index_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    destination = tmp_path_factory.mktemp("doctor-real-index") / "knowledge-index"
    KnowledgeIndex.build(BACKEND_ROOT / "data/kg", destination)
    return destination


def settings(tmp_path: Path, real_index_dir: Path) -> Settings:
    return Settings(
        agent_mode="kg_only",
        questionnaire_required=True,
        database_path=tmp_path / "gastromas.sqlite3",
        kg_dir=BACKEND_ROOT / "data/kg",
        index_dir=real_index_dir,
        session_hmac_secret=SecretStr("s" * 64),
        doctor_access_code=SecretStr("doctor-access-code-strong"),
        doctor_id="doctor-primary",
        doctor_display_name="张医生",
        allowed_origins=(ORIGIN,),
        analysis_workers=1,
        analysis_poll_interval_seconds=0.02,
        analysis_lease_seconds=10,
        analysis_heartbeat_seconds=1.0,
        analysis_reaper_interval_seconds=1.0,
    )


def auth(token: str) -> dict[str, str]:
    return {**MINI, "Authorization": f"Bearer {token}"}


def create_completed_analysis_case(client: TestClient) -> dict[str, object]:
    created_response = client.post(
        "/api/v1/patient/cases",
        json={},
        headers={**MINI, "Idempotency-Key": PATIENT_CREATE},
    )
    assert created_response.status_code == 201, created_response.text
    created = created_response.json()
    token = created["accessToken"]
    case = created["case"]
    answers = [
        {"questionId": "age", "value": 58},
        {"questionId": "sex", "value": "male"},
        {"questionId": "chief_complaint", "value": "呕血伴黑便、晕厥"},
        {"questionId": "duration", "value": "d1_3"},
        {"questionId": "red_flags", "value": ["hematemesis", "syncope"]},
        {"questionId": "medication", "value": "none"},
    ]
    saved_response = client.put(
        f"/api/v1/patient/cases/{case['id']}/answers",
        json={"answers": answers, "expectedRevision": case["revision"]},
        headers={
            **auth(token),
            "Idempotency-Key": PATIENT_SAVE,
            "If-Match": strong_case_etag(case["id"], case["revision"]),
        },
    )
    assert saved_response.status_code == 200, saved_response.text
    saved = saved_response.json()
    submitted_response = client.post(
        f"/api/v1/patient/cases/{case['id']}/submit",
        json={"expectedRevision": saved["revision"]},
        headers={
            **auth(token),
            "Idempotency-Key": PATIENT_SUBMIT,
            "If-Match": strong_case_etag(case["id"], saved["revision"]),
        },
    )
    assert submitted_response.status_code == 202, submitted_response.text
    submitted = submitted_response.json()
    job_id = submitted["job"]["id"]
    context = client.app.state.context
    worker = context.worker
    repository = context.repository
    assert worker is not None and worker.worker_count == 1
    assert repository is not None

    # Drive the actual background runner and observe the exact persisted job,
    # instead of relying on a fixed sleep window and an indirect case status.
    # The bound follows the configured lease/recovery contract, so a timeout
    # includes enough state to distinguish an idle worker from a failed job.
    wait_budget = (
        context.settings.analysis_lease_seconds
        + context.settings.analysis_reaper_interval_seconds
        + context.settings.analysis_heartbeat_seconds
    )
    deadline = time.monotonic() + wait_budget
    persisted = repository.get_job(job_id)
    while persisted is not None and persisted.status not in {
        "succeeded",
        "failed",
        "cancelled",
    }:
        if not worker.is_healthy:
            raise AssertionError(
                "analysis worker became unhealthy: "
                f"status={persisted.status}, stage={persisted.stage}, "
                f"progress={persisted.progress}, "
                f"workerError={worker.health_error}"
            )
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AssertionError(
                "analysis job did not reach a terminal state: "
                f"status={persisted.status}, stage={persisted.stage}, "
                f"progress={persisted.progress}, "
                f"workerHealthy={worker.is_healthy}, "
                f"workerError={worker.health_error}"
            )
        worker.wake()
        time.sleep(
            min(
                max(context.settings.analysis_poll_interval_seconds, 0.005),
                0.05,
                remaining,
            )
        )
        persisted = repository.get_job(job_id)
    assert persisted is not None

    job_response = client.get(
        f"/api/v1/patient/analysis-jobs/{job_id}", headers=auth(token)
    )
    assert job_response.status_code == 200, job_response.text
    job = job_response.json()
    if job["status"] != "succeeded":
        raise AssertionError(
            "analysis job did not succeed: "
            f"status={persisted.status}, stage={persisted.stage}, "
            f"progress={persisted.progress}, "
            f"workerHealthy={worker.is_healthy}, "
            f"workerError={worker.health_error}"
        )

    current = client.get(
        f"/api/v1/patient/cases/{case['id']}", headers=auth(token)
    )
    assert current.status_code == 200, current.text
    payload = current.json()
    assert payload["analysisStatus"] == "succeeded"
    assert payload["status"] == "needs_clinician_review"
    return payload


def login_mini(client: TestClient) -> tuple[dict[str, object], str]:
    response = client.post(
        "/api/v1/doctor/sessions",
        json={"accessCode": "doctor-access-code-strong"},
        headers=MINI,
    )
    assert response.status_code == 201, response.text
    payload = response.json()
    return payload, str(payload["accessToken"])


def test_doctor_web_login_sets_role_cookie_and_readable_csrf(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    config = settings(tmp_path, real_index_dir)
    with TestClient(create_app(config)) as client:
        response = client.post(
            "/api/v1/doctor/sessions",
            json={"accessCode": "doctor-access-code-strong"},
            headers={"Origin": ORIGIN},
        )

    assert response.status_code == 201
    assert set(response.json()) == {"doctorId", "displayName", "expiresAt"}
    cookies = response.headers.get_list("set-cookie")
    auth_cookie = next(item for item in cookies if config.doctor_auth_cookie in item)
    csrf_cookie = next(item for item in cookies if config.doctor_csrf_cookie in item)
    assert "HttpOnly" in auth_cookie
    assert "HttpOnly" not in csrf_cookie
    assert "SameSite=lax" in auth_cookie
    assert "Path=/" in auth_cookie
    assert f"Max-Age={config.doctor_session_ttl_seconds}" in auth_cookie


def test_doctor_full_needs_review_consultation_completion_revision_and_feedback(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    with TestClient(create_app(settings(tmp_path, real_index_dir))) as client:
        patient_case = create_completed_analysis_case(client)
        identity, token = login_mini(client)
        assert identity["doctorId"] == "doctor-primary"

        queue = client.get(
            "/api/v1/doctor/cases?status=needs_clinician_review&urgency=emergency",
            headers=auth(token),
        )
        assert queue.status_code == 200, queue.text
        assert [item["id"] for item in queue.json()["items"]] == [patient_case["id"]]
        assert "answers" not in queue.text

        detail = client.get(
            f"/api/v1/doctor/cases/{patient_case['id']}", headers=auth(token)
        )
        assert detail.status_code == 200, detail.text
        detail_payload = detail.json()
        assert detail.headers["etag"] == strong_case_etag(
            patient_case["id"], detail_payload["case"]["revision"]
        )
        assert detail_payload["case"]["status"] == "needs_clinician_review"
        for doctor_field, patient_field in (
            ("department", "department"),
            ("action", "action"),
            ("preparation", "preparation"),
            ("safetyNotice", "safetyNotice"),
        ):
            assert detail_payload["case"][doctor_field] == patient_case[patient_field]
        assert detail_payload["case"]["provenance"]["provider"] == "local-knowledge-graph"
        assert "rawResponse" not in detail.text
        assert "reasoningContent" not in detail.text

        revision = detail_payload["case"]["revision"]
        started = client.post(
            f"/api/v1/doctor/cases/{patient_case['id']}/start",
            json={"expectedRevision": revision},
            headers={
                **auth(token),
                "Idempotency-Key": DOCTOR_START,
                "If-Match": strong_case_etag(patient_case["id"], revision),
            },
        )
        assert started.status_code == 200, started.text
        assert started.json()["case"]["status"] == "in_consultation"

        revision = started.json()["case"]["revision"]
        draft = {
            "transcript": ["患者：呕血伴黑便。", "医生：已了解。"],
            "doctorNotes": "生命体征需持续监测。",
            "assessment": "上消化道出血待查。",
            "plan": "完善血常规并安排急诊评估。",
        }
        saved = client.put(
            f"/api/v1/doctor/cases/{patient_case['id']}/consultation",
            json={"expectedRevision": revision, "draft": draft},
            headers={
                **auth(token),
                "Idempotency-Key": DOCTOR_SAVE,
                "If-Match": strong_case_etag(patient_case["id"], revision),
            },
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["case"]["consultation"]["assessment"] == draft["assessment"]

        revision = saved.json()["case"]["revision"]
        completed = client.post(
            f"/api/v1/doctor/cases/{patient_case['id']}/complete",
            json={"expectedRevision": revision, "finalDraft": draft},
            headers={
                **auth(token),
                "Idempotency-Key": DOCTOR_COMPLETE,
                "If-Match": strong_case_etag(patient_case["id"], revision),
            },
        )
        assert completed.status_code == 200, completed.text
        assert completed.json()["case"]["status"] == "completed"
        assert completed.json()["case"]["consultation"]["completedAt"] is not None

        revision = completed.json()["case"]["revision"]
        revised = client.post(
            f"/api/v1/doctor/cases/{patient_case['id']}/revisions",
            json={
                "field": "assessment",
                "nextValue": "上消化道出血，需结合检查复核。",
                "reason": "补充审慎表述",
                "expectedRevision": revision,
            },
            headers={
                **auth(token),
                "Idempotency-Key": DOCTOR_REVISE,
                "If-Match": strong_case_etag(patient_case["id"], revision),
            },
        )
        assert revised.status_code == 201, revised.text
        assert revised.json()["field"] == "assessment"

        current = client.get(
            f"/api/v1/doctor/cases/{patient_case['id']}", headers=auth(token)
        ).json()
        assert current["case"]["status"] == "completed"
        assert len(current["revisions"]) == 1
        revision = current["case"]["revision"]
        feedback = client.post(
            f"/api/v1/doctor/cases/{patient_case['id']}/feedback",
            json={
                "category": "helpful",
                "target": "analysis",
                "comment": "图谱证据有助于快速复核。",
                "expectedRevision": revision,
            },
            headers={
                **auth(token),
                "Idempotency-Key": DOCTOR_FEEDBACK,
                "If-Match": strong_case_etag(patient_case["id"], revision),
            },
        )
        assert feedback.status_code == 201, feedback.text
        assert feedback.json()["revision"] == revision + 1


def test_doctor_auth_precedes_id_validation_and_foreign_claim_is_hidden(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    app = create_app(settings(tmp_path, real_index_dir))
    with TestClient(app) as client:
        case = create_completed_analysis_case(client)
        _identity, token = login_mini(client)
        unauthenticated = client.get("/api/v1/doctor/cases/not-a-uuid")
        malformed = client.get(
            "/api/v1/doctor/cases/not-a-uuid", headers=auth(token)
        )
        app.state.context.case_service.start_consultation(
            case["id"],
            "other-doctor",
            "OtherDoctorStart_0WaD5jZ2mC7fG1kY8sE4uV9wX6rB3pM",
            expected_revision=case["revision"],
        )
        foreign = client.get(
            f"/api/v1/doctor/cases/{case['id']}", headers=auth(token)
        )

    assert unauthenticated.status_code == 401
    assert malformed.status_code == 404
    assert foreign.status_code == 404


def test_doctor_bearer_cookie_ambiguity_etag_and_logout_are_fail_closed(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    config = settings(tmp_path, real_index_dir)
    with TestClient(create_app(config)) as client:
        case = create_completed_analysis_case(client)
        _identity, token = login_mini(client)
        client.cookies.set(config.doctor_auth_cookie, "x" * 43, path="/")
        ambiguous = client.get("/api/v1/doctor/cases", headers=auth(token))
        client.cookies.delete(config.doctor_auth_cookie, path="/")

        stale = client.post(
            f"/api/v1/doctor/cases/{case['id']}/start",
            json={"expectedRevision": case["revision"]},
            headers={
                **auth(token),
                "Idempotency-Key": DOCTOR_START,
                "If-Match": strong_case_etag(case["id"], case["revision"] + 1),
            },
        )
        logout = client.delete(
            "/api/v1/doctor/sessions/current", headers=auth(token)
        )
        after = client.get("/api/v1/doctor/cases", headers=auth(token))

    assert ambiguous.status_code == 401
    assert stale.status_code == 412
    assert logout.status_code == 204
    assert after.status_code == 401


def test_doctor_web_logout_requires_csrf_and_clears_matching_cookie_scope(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    config = settings(tmp_path, real_index_dir)
    with TestClient(create_app(config)) as client:
        login = client.post(
            "/api/v1/doctor/sessions",
            json={"accessCode": "doctor-access-code-strong"},
            headers={"Origin": ORIGIN},
        )
        assert login.status_code == 201
        missing = client.delete(
            "/api/v1/doctor/sessions/current",
            headers={"Origin": ORIGIN},
        )
        csrf = client.cookies.get(config.doctor_csrf_cookie)
        valid = client.delete(
            "/api/v1/doctor/sessions/current",
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        after = client.get("/api/v1/doctor/cases")

    assert missing.status_code == 403
    assert missing.json()["error"]["code"] == "CSRF_VALIDATION_FAILED"
    assert valid.status_code == 204
    cleared = valid.headers.get_list("set-cookie")
    assert any(
        config.doctor_auth_cookie in item
        and "Max-Age=0" in item
        and "Path=/" in item
        and "SameSite=lax" in item
        and "HttpOnly" in item
        for item in cleared
    )
    assert any(
        config.doctor_csrf_cookie in item
        and "Max-Age=0" in item
        and "Path=/" in item
        and "SameSite=lax" in item
        and "HttpOnly" not in item
        for item in cleared
    )
    assert after.status_code == 401


def test_doctor_login_rate_limit_returns_bounded_retry_after_without_echo(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    base = settings(tmp_path, real_index_dir)
    config = Settings.model_validate(
        {
            **base.model_dump(),
            "login_rate_limit_attempts": 2,
            "login_rate_limit_window_seconds": 10,
        }
    )
    with TestClient(create_app(config)) as client:
        first = client.post(
            "/api/v1/doctor/sessions",
            json={"accessCode": "wrong-secret-one"},
            headers=MINI,
        )
        second = client.post(
            "/api/v1/doctor/sessions",
            json={"accessCode": "wrong-secret-two"},
            headers=MINI,
        )
        limited = client.post(
            "/api/v1/doctor/sessions",
            json={"accessCode": "wrong-secret-three"},
            headers=MINI,
        )

    assert first.status_code == second.status_code == 401
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "RATE_LIMITED"
    assert 1 <= int(limited.headers["retry-after"]) <= 10
    assert "wrong-secret" not in limited.text


@pytest.mark.parametrize(("assessment", "plan"), [("", "检查计划"), ("判断", "  ")])
def test_complete_requires_nonempty_assessment_and_plan_without_partial_writes(
    assessment: str,
    plan: str,
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    app = create_app(settings(tmp_path, real_index_dir))
    with TestClient(app) as client:
        case = create_completed_analysis_case(client)
        _identity, token = login_mini(client)
        started = client.post(
            f"/api/v1/doctor/cases/{case['id']}/start",
            json={"expectedRevision": case["revision"]},
            headers={
                **auth(token),
                "Idempotency-Key": DOCTOR_START,
                "If-Match": strong_case_etag(case["id"], case["revision"]),
            },
        ).json()["case"]
        repository = app.state.context.repository
        before_case = repository.get_case(case["id"])
        before_consultation = repository.get_consultation(case["id"])
        invalid = client.post(
            f"/api/v1/doctor/cases/{case['id']}/complete",
            json={
                "expectedRevision": started["revision"],
                "finalDraft": {
                    "transcript": [],
                    "doctorNotes": "记录",
                    "assessment": assessment,
                    "plan": plan,
                },
            },
            headers={
                **auth(token),
                "Idempotency-Key": DOCTOR_COMPLETE,
                "If-Match": strong_case_etag(case["id"], started["revision"]),
            },
        )
        after_case = repository.get_case(case["id"])
        after_consultation = repository.get_consultation(case["id"])

    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "VALIDATION_ERROR"
    assert after_case == before_case
    assert after_consultation == before_consultation
