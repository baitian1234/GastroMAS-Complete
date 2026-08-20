from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from gastromas_api.agent.kg_only import KgOnlyRuntime
from gastromas_api.agent.retrieval import KnowledgeIndex
from gastromas_api.agent.runtime import AgentRunError
from gastromas_api.config import Settings
from gastromas_api.http_security import strong_case_etag
from gastromas_api.main import create_app
from gastromas_api.runtime_factory import build_runtime


BACKEND_ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "https://clinic.example"
MINI_HEADERS = {"X-GastroMAS-Client": "wechat-mini-program"}
KEY_CREATE_A = "Create_A_7JmQ2vL9xP4sT8wK5cR1dF6gH3bN0zY"
KEY_CREATE_B = "Create_B_8KnR3wM0yQ5tU9xL6dS2fG7hJ4cP1aZ"
KEY_SAVE = "SaveAnswers_9LpS4xN1zR6uV0yM7eT3gH8jK5dQ2bA"
KEY_SUBMIT = "Submit_0MqT5yP2aS7vW1zN8fU4hJ9kL6eR3cB"
KEY_RETRY = "Retry_1NrU6zQ3bT8wX2aP9gV5jK0mL7fS4dC"


@pytest.fixture(scope="module")
def real_index_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    destination = tmp_path_factory.mktemp("patient-real-index") / "knowledge-index"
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
        doctor_registration_code=SecretStr("hospital-invite-2026"),
        allowed_origins=(ORIGIN,),
        analysis_workers=1,
        analysis_poll_interval_seconds=0.02,
        analysis_lease_seconds=10,
        analysis_heartbeat_seconds=1.0,
        analysis_reaper_interval_seconds=1.0,
    )


def create_mini_case(
    client: TestClient,
    key: str = KEY_CREATE_A,
) -> tuple[dict[str, object], str]:
    response = client.post(
        "/api/v1/patient/cases",
        json={},
        headers={**MINI_HEADERS, "Idempotency-Key": key},
    )
    assert response.status_code == 201, response.text
    payload = response.json()
    return payload, str(payload["accessToken"])


def bearer(token: str, *, mutation: bool = False) -> dict[str, str]:
    headers = {**MINI_HEADERS, "Authorization": f"Bearer {token}"}
    if mutation:
        headers["Idempotency-Key"] = KEY_SAVE
    return headers


def answers() -> list[dict[str, object]]:
    return [
        {"questionId": "age", "value": 58},
        {"questionId": "sex", "value": "male"},
        {"questionId": "chief_complaint", "value": "呕血伴黑便、头晕"},
        {"questionId": "duration", "value": "d1_3"},
        {"questionId": "red_flags", "value": ["hematemesis", "syncope"]},
        {"questionId": "medical_history", "value": "既往消化性溃疡"},
        {"questionId": "medication", "value": "none"},
    ]


def wait_for_job(client: TestClient, token: str, job_id: str) -> dict[str, object]:
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        response = client.get(
            f"/api/v1/patient/analysis-jobs/{job_id}",
            headers=bearer(token),
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        if payload["status"] in {"succeeded", "failed", "cancelled"}:
            return payload
        time.sleep(0.03)
    raise AssertionError("analysis job did not reach a terminal state")


def test_account_patient_case_is_automatically_assigned_to_registered_doctor(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    app = create_app(settings(tmp_path, real_index_dir))
    with TestClient(app) as client:
        doctor_registration = client.post(
            "/api/v1/auth/doctors/register",
            json={
                "username": "doctor_demo",
                "password": "DoctorDemo2026!",
                "displayName": "林医生",
                "phone": "13700000000",
                "licenseNumber": "DOC-2026-001",
                "departmentCode": "gastroenterology",
                "title": "主治医师",
                "specialties": ["腹痛", "消化道出血"],
                "bio": "消化内科",
                "registrationCode": "hospital-invite-2026",
            },
            headers=MINI_HEADERS,
        )
        assert doctor_registration.status_code == 201, doctor_registration.text
        doctor_payload = doctor_registration.json()
        doctor_token = doctor_payload["accessToken"]
        doctor_id = doctor_payload["accountId"]
        repository = app.state.context.repository
        assert repository is not None
        with repository.transaction() as connection:
            connection.execute(
                """UPDATE doctor_profiles SET verification_status = 'approved',
                   accepting_cases = 1 WHERE account_id = ?""",
                (doctor_id,),
            )

        patient_registration = client.post(
            "/api/v1/auth/patients/register",
            json={
                "username": "patient_demo",
                "password": "PatientDemo2026!",
                "displayName": "测试患者",
                "phone": "13800000000",
                "birthDate": "1990-01-02",
                "sex": "女",
            },
            headers=MINI_HEADERS,
        )
        assert patient_registration.status_code == 201, patient_registration.text
        patient_token = patient_registration.json()["accessToken"]
        patient_headers = {
            **MINI_HEADERS,
            "Authorization": f"Bearer {patient_token}",
        }
        created_response = client.post(
            "/api/v1/patient/me/cases",
            json={},
            headers={**patient_headers, "Idempotency-Key": KEY_CREATE_A},
        )
        assert created_response.status_code == 201, created_response.text
        case = created_response.json()
        case_id = case["id"]
        save_response = client.put(
            f"/api/v1/patient/cases/{case_id}/answers",
            json={"answers": answers(), "expectedRevision": case["revision"]},
            headers={
                **patient_headers,
                "If-Match": strong_case_etag(case_id, case["revision"]),
                "Idempotency-Key": KEY_SAVE,
            },
        )
        assert save_response.status_code == 200, save_response.text
        saved = save_response.json()
        submit_response = client.post(
            f"/api/v1/patient/cases/{case_id}/submit",
            json={"expectedRevision": saved["revision"]},
            headers={
                **patient_headers,
                "If-Match": strong_case_etag(case_id, saved["revision"]),
                "Idempotency-Key": KEY_SUBMIT,
            },
        )
        assert submit_response.status_code == 202, submit_response.text
        job = wait_for_job(
            client, patient_token, submit_response.json()["job"]["id"],
        )
        assert job["status"] == "succeeded"

        assignment_response = client.get(
            f"/api/v1/patient/cases/{case_id}/assignment",
            headers=patient_headers,
        )
        assert assignment_response.status_code == 200
        assert assignment_response.json()["doctorId"] == doctor_id
        doctor_queue = client.get(
            "/api/v1/doctor/cases",
            headers={
                **MINI_HEADERS,
                "Authorization": f"Bearer {doctor_token}",
            },
        )
        assert doctor_queue.status_code == 200, doctor_queue.text
        assert [item["id"] for item in doctor_queue.json()["items"]] == [case_id]

        patient_history = client.get(
            "/api/v1/patient/me/cases", headers=patient_headers,
        )
        assert patient_history.status_code == 200
        assert [item["id"] for item in patient_history.json()["items"]] == [case_id]


def test_account_patient_can_retry_their_failed_analysis_job(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    config = settings(tmp_path, real_index_dir)
    bundle = build_runtime(config)

    class FailingKgRuntime(KgOnlyRuntime):
        def run(self, *_args: object, **_kwargs: object) -> object:
            raise AgentRunError("RAG_UNAVAILABLE")

    bundle.runtime = FailingKgRuntime(graph=bundle.graph, index=bundle.index)
    with TestClient(create_app(config, runtime=bundle)) as client:
        registration = client.post(
            "/api/v1/auth/patients/register",
            json={
                "username": "patient_retry",
                "password": "PatientRetry2026!",
                "displayName": "重试测试患者",
                "phone": "13800000001",
            },
            headers=MINI_HEADERS,
        )
        assert registration.status_code == 201, registration.text
        token = registration.json()["accessToken"]
        headers = {**MINI_HEADERS, "Authorization": f"Bearer {token}"}
        created = client.post(
            "/api/v1/patient/me/cases",
            json={},
            headers={**headers, "Idempotency-Key": KEY_CREATE_A},
        ).json()
        case_id = created["id"]
        saved = client.put(
            f"/api/v1/patient/cases/{case_id}/answers",
            json={"answers": answers(), "expectedRevision": created["revision"]},
            headers={
                **headers,
                "Idempotency-Key": KEY_SAVE,
                "If-Match": strong_case_etag(case_id, created["revision"]),
            },
        ).json()
        submitted = client.post(
            f"/api/v1/patient/cases/{case_id}/submit",
            json={"expectedRevision": saved["revision"]},
            headers={
                **headers,
                "Idempotency-Key": KEY_SUBMIT,
                "If-Match": strong_case_etag(case_id, saved["revision"]),
            },
        ).json()
        failed = wait_for_job(client, token, submitted["job"]["id"])
        assert failed["status"] == "failed"
        current = client.get(
            f"/api/v1/patient/cases/{case_id}", headers=headers,
        ).json()

        retried = client.post(
            f"/api/v1/patient/analysis-jobs/{submitted['job']['id']}/retry",
            json={"expectedRevision": current["revision"]},
            headers={
                **headers,
                "Idempotency-Key": KEY_RETRY,
                "If-Match": strong_case_etag(case_id, current["revision"]),
            },
        )

    assert retried.status_code == 202, retried.text
    assert retried.json()["job"]["id"] != submitted["job"]["id"]


def test_web_create_sets_role_cookie_and_readable_csrf_without_token_body(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    config = settings(tmp_path, real_index_dir)
    with TestClient(create_app(config)) as client:
        response = client.post(
            "/api/v1/patient/cases",
            json={},
            headers={"Origin": ORIGIN, "Idempotency-Key": KEY_CREATE_A},
        )

        assert response.status_code == 201
        payload = response.json()
        assert set(payload) == {"case", "expiresAt", "questionnaire"}
        assert "accessToken" not in payload
        assert response.headers["location"].endswith(payload["case"]["id"])
        assert response.headers["etag"] == strong_case_etag(
            payload["case"]["id"], payload["case"]["revision"]
        )
        cookies = response.headers.get_list("set-cookie")
        auth_cookie = next(item for item in cookies if config.patient_auth_cookie in item)
        csrf_cookie = next(item for item in cookies if config.patient_csrf_cookie in item)
        assert "HttpOnly" in auth_cookie
        assert "HttpOnly" not in csrf_cookie
        assert "SameSite=lax" in auth_cookie
        assert "Path=/" in auth_cookie
        assert f"Max-Age={config.patient_session_ttl_seconds}" in auth_cookie


def test_mini_create_delivers_bearer_once_and_sets_no_session_cookie(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    with TestClient(create_app(settings(tmp_path, real_index_dir))) as client:
        response = client.post(
            "/api/v1/patient/cases",
            json={},
            headers={**MINI_HEADERS, "Idempotency-Key": KEY_CREATE_A},
        )
        assert response.status_code == 201
        payload = response.json()
        token = str(payload["accessToken"])

    assert len(token) >= 32
    assert set(payload) == {"case", "expiresAt", "questionnaire", "accessToken"}
    assert payload["questionnaire"]["schemaVersion"] == "gastromas-questionnaire-v1"
    assert "set-cookie" not in response.headers


def test_real_kg_only_patient_flow_persists_answers_runs_worker_and_logs_out(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    app = create_app(settings(tmp_path, real_index_dir))
    with TestClient(app) as client:
        created, token = create_mini_case(client)
        case = created["case"]
        case_id = case["id"]
        revision = case["revision"]

        saved = client.put(
            f"/api/v1/patient/cases/{case_id}/answers",
            json={"answers": answers(), "expectedRevision": revision},
            headers={
                **bearer(token),
                "Idempotency-Key": KEY_SAVE,
                "If-Match": strong_case_etag(case_id, revision),
            },
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["revision"] == revision + 1
        assert saved.headers["etag"] == strong_case_etag(case_id, revision + 1)

        fetched = client.get(
            f"/api/v1/patient/cases/{case_id}/answers",
            headers=bearer(token),
        )
        assert fetched.status_code == 200
        assert fetched.json()["answers"] == answers()
        assert fetched.headers["etag"] == strong_case_etag(
            case_id, fetched.json()["revision"]
        )

        submitted = client.post(
            f"/api/v1/patient/cases/{case_id}/submit",
            json={"expectedRevision": revision + 1},
            headers={
                **bearer(token),
                "Idempotency-Key": KEY_SUBMIT,
                "If-Match": strong_case_etag(case_id, revision + 1),
            },
        )
        assert submitted.status_code == 202, submitted.text
        accepted = submitted.json()
        job_id = accepted["job"]["id"]
        assert submitted.headers["location"].endswith(job_id)
        assert submitted.headers["retry-after"] == "1"

        terminal = wait_for_job(client, token, job_id)
        assert terminal["status"] == "succeeded"
        assert terminal["stage"] == "succeeded"

        patient_case = client.get(
            f"/api/v1/patient/cases/{case_id}", headers=bearer(token)
        )
        assert patient_case.status_code == 200
        patient_payload = patient_case.json()
        assert patient_case.headers["etag"] == strong_case_etag(
            case_id, patient_payload["revision"]
        )
        assert patient_payload["analysisStatus"] == "succeeded"
        assert all(
            isinstance(patient_payload[field], list)
            for field in ("possibleDirections", "recommendedExams", "management")
        )
        forbidden = {
            "diagnoses",
            "mechanisms",
            "evidence",
            "consultation",
            "reasoningContent",
            "rawResponse",
        }
        assert forbidden.isdisjoint(patient_payload)
        serialized = str(patient_payload)
        assert "reasoning_paths" not in serialized
        assert "reasoningContent" not in serialized
        assert "provenance" not in serialized

        logout = client.delete(
            "/api/v1/patient/sessions/current", headers=bearer(token)
        )
        assert logout.status_code == 204
        assert client.get(
            f"/api/v1/patient/cases/{case_id}", headers=bearer(token)
        ).status_code == 401


def test_patient_auth_runs_before_identifier_validation_and_is_case_scoped(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    with TestClient(create_app(settings(tmp_path, real_index_dir))) as client:
        first, first_token = create_mini_case(client, KEY_CREATE_A)
        second, _second_token = create_mini_case(client, KEY_CREATE_B)

        unauthenticated = client.get("/api/v1/patient/cases/not-a-uuid")
        malformed = client.get(
            "/api/v1/patient/cases/not-a-uuid", headers=bearer(first_token)
        )
        foreign = client.get(
            f"/api/v1/patient/cases/{second['case']['id']}",
            headers=bearer(first_token),
        )
        own = client.get(
            f"/api/v1/patient/cases/{first['case']['id']}",
            headers=bearer(first_token),
        )

    assert unauthenticated.status_code == 401
    assert malformed.status_code == 404
    assert foreign.status_code == 404
    assert own.status_code == 200


def test_patient_analysis_job_is_isolated_between_case_sessions(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    with TestClient(create_app(settings(tmp_path, real_index_dir))) as client:
        first, first_token = create_mini_case(client, KEY_CREATE_A)
        _second, second_token = create_mini_case(client, KEY_CREATE_B)
        case = first["case"]
        saved = client.put(
            f"/api/v1/patient/cases/{case['id']}/answers",
            json={"answers": answers(), "expectedRevision": case["revision"]},
            headers={
                **bearer(first_token),
                "Idempotency-Key": KEY_SAVE,
                "If-Match": strong_case_etag(case["id"], case["revision"]),
            },
        ).json()
        submitted = client.post(
            f"/api/v1/patient/cases/{case['id']}/submit",
            json={"expectedRevision": saved["revision"]},
            headers={
                **bearer(first_token),
                "Idempotency-Key": KEY_SUBMIT,
                "If-Match": strong_case_etag(case["id"], saved["revision"]),
            },
        ).json()
        job_id = submitted["job"]["id"]
        unauthenticated = client.get(
            "/api/v1/patient/analysis-jobs/not-a-uuid"
        )
        malformed = client.get(
            "/api/v1/patient/analysis-jobs/not-a-uuid",
            headers=bearer(second_token),
        )
        foreign = client.get(
            f"/api/v1/patient/analysis-jobs/{job_id}",
            headers=bearer(second_token),
        )

    assert unauthenticated.status_code == 401
    assert malformed.status_code == 404
    assert foreign.status_code == 404


def test_patient_mutations_require_matching_etag_revision_and_idempotency(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    with TestClient(create_app(settings(tmp_path, real_index_dir))) as client:
        created, token = create_mini_case(client)
        case = created["case"]
        path = f"/api/v1/patient/cases/{case['id']}/answers"
        body = {"answers": answers(), "expectedRevision": case["revision"]}

        missing_key = client.put(
            path,
            json=body,
            headers={
                **bearer(token),
                "If-Match": strong_case_etag(case["id"], case["revision"]),
            },
        )
        stale = client.put(
            path,
            json=body,
            headers={
                **bearer(token),
                "Idempotency-Key": KEY_SAVE,
                "If-Match": strong_case_etag(case["id"], case["revision"] + 1),
            },
        )

    assert missing_key.status_code == 400
    assert missing_key.json()["error"]["code"] == "IDEMPOTENCY_KEY_REQUIRED"
    assert stale.status_code == 412
    assert stale.json()["error"]["code"] == "PRECONDITION_FAILED"


def test_stale_revision_returns_current_etag_and_only_safe_revision_details(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    with TestClient(create_app(settings(tmp_path, real_index_dir))) as client:
        created, token = create_mini_case(client)
        case = created["case"]
        old_revision = case["revision"]
        path = f"/api/v1/patient/cases/{case['id']}/answers"
        first = client.put(
            path,
            json={"answers": answers(), "expectedRevision": old_revision},
            headers={
                **bearer(token),
                "Idempotency-Key": KEY_SAVE,
                "If-Match": strong_case_etag(case["id"], old_revision),
            },
        )
        assert first.status_code == 200
        current_revision = first.json()["revision"]
        conflict = client.put(
            path,
            json={"answers": answers(), "expectedRevision": old_revision},
            headers={
                **bearer(token),
                "Idempotency-Key": "ConflictSave_2OsV7aR4cU9xY3bQ0hW6kL1nM8gT5eD",
                "If-Match": strong_case_etag(case["id"], old_revision),
            },
        )

    assert conflict.status_code == 409
    assert conflict.headers["etag"] == strong_case_etag(
        case["id"], current_revision
    )
    assert conflict.json()["error"]["details"] == {
        "field": "revision",
        "reason": "stale",
        "expected": current_revision,
        "actual": old_revision,
    }


@pytest.mark.parametrize(
    ("if_match", "status_code", "code"),
    [
        (None, 428, "PRECONDITION_REQUIRED"),
        ("*", 412, "PRECONDITION_FAILED"),
        ('W/"weak"', 412, "PRECONDITION_FAILED"),
        ('"one", "two"', 412, "PRECONDITION_FAILED"),
        ('"malformed"', 412, "PRECONDITION_FAILED"),
    ],
)
def test_api_rejects_missing_weak_wildcard_multi_and_malformed_if_match(
    if_match: str | None,
    status_code: int,
    code: str,
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    with TestClient(create_app(settings(tmp_path, real_index_dir))) as client:
        created, token = create_mini_case(client)
        case = created["case"]
        headers = {
            **bearer(token),
            "Idempotency-Key": KEY_SAVE,
        }
        if if_match is not None:
            headers["If-Match"] = if_match
        response = client.put(
            f"/api/v1/patient/cases/{case['id']}/answers",
            json={"answers": answers(), "expectedRevision": case["revision"]},
            headers=headers,
        )

    assert response.status_code == status_code
    assert response.json()["error"]["code"] == code


def test_failed_real_job_can_only_retry_through_its_current_case_revision(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    config = settings(tmp_path, real_index_dir)
    bundle = build_runtime(config)

    class FailingKgRuntime(KgOnlyRuntime):
        def run(self, *_args: object, **_kwargs: object) -> object:
            raise AgentRunError("RAG_UNAVAILABLE")

    bundle.runtime = FailingKgRuntime(graph=bundle.graph, index=bundle.index)
    with TestClient(create_app(config, runtime=bundle)) as client:
        created, token = create_mini_case(client)
        case_id = created["case"]["id"]
        revision = created["case"]["revision"]
        saved = client.put(
            f"/api/v1/patient/cases/{case_id}/answers",
            json={"answers": answers(), "expectedRevision": revision},
            headers={
                **bearer(token),
                "Idempotency-Key": KEY_SAVE,
                "If-Match": strong_case_etag(case_id, revision),
            },
        ).json()
        submitted = client.post(
            f"/api/v1/patient/cases/{case_id}/submit",
            json={"expectedRevision": saved["revision"]},
            headers={
                **bearer(token),
                "Idempotency-Key": KEY_SUBMIT,
                "If-Match": strong_case_etag(case_id, saved["revision"]),
            },
        ).json()
        failed = wait_for_job(client, token, submitted["job"]["id"])
        assert failed["status"] == "failed"
        current = client.get(
            f"/api/v1/patient/cases/{case_id}", headers=bearer(token)
        ).json()

        retried = client.post(
            f"/api/v1/patient/analysis-jobs/{submitted['job']['id']}/retry",
            json={"expectedRevision": current["revision"]},
            headers={
                **bearer(token),
                "Idempotency-Key": KEY_RETRY,
                "If-Match": strong_case_etag(case_id, current["revision"]),
            },
        )

    assert retried.status_code == 202, retried.text
    assert retried.json()["job"]["id"] != submitted["job"]["id"]
