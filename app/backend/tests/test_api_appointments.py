from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

import gastromas_api.main as main_module
from gastromas_api.appointments import AppointmentService
from gastromas_api.assembler import ProjectionAssembler
from gastromas_api.config import Settings
from gastromas_api.main import ApplicationContext, create_app
from gastromas_api.repository import Repository
from gastromas_api.service import CaseService
from test_appointment_service import NOW, _analysis, _seed_case


ORIGIN = "https://clinic.example"
MINI = {"X-GastroMAS-Client": "wechat-mini-program"}


class _HealthyWorker:
    is_healthy = True

    def stop(self, *, timeout_seconds: float) -> bool:
        del timeout_seconds
        return True


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        database_path=tmp_path / "api-appointments.sqlite3",
        session_hmac_secret=SecretStr("s" * 64),
        doctor_access_code=SecretStr("doctor-access-code-strong"),
        doctor_registration_code=SecretStr("hospital-invite-2026"),
        allowed_origins=(ORIGIN,),
        cookie_secure=False,
    )


def _client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[TestClient, ApplicationContext]:
    settings = _settings(tmp_path)
    repository = Repository(settings.database_path)
    context = ApplicationContext(
        settings=settings,
        repository=repository,
        case_service=CaseService(repository, settings=settings),
        auth_service=main_module._auth_service(repository, settings),
        assembler=ProjectionAssembler(
            repository,
            questionnaire_required=settings.questionnaire_required,
        ),
        appointment_service=AppointmentService(repository, clock=lambda: NOW),
        worker=_HealthyWorker(),  # type: ignore[arg-type]
        accepting_mutations=True,
    )
    monkeypatch.setattr(
        main_module,
        "_startup",
        lambda _settings, _runtime, _speech: context,
    )
    return TestClient(create_app(settings)), context


def _register_mini(client: TestClient, suffix: str) -> tuple[str, str]:
    response = client.post(
        "/api/v1/auth/patients/register",
        headers=MINI,
        json={
            "username": f"patient_{suffix}",
            "password": "PatientTest2026!",
            "displayName": f"患者{suffix}",
            "phone": f"137{int(suffix):08d}",
            "birthDate": "2020-01-01",
            "sex": "男",
            "emergencyContactName": None,
            "emergencyContactPhone": None,
        },
    )
    assert response.status_code == 201, response.text
    payload = response.json()
    return payload["accountId"], payload["accessToken"]


def _mini_auth(token: str) -> dict[str, str]:
    return {**MINI, "Authorization": f"Bearer {token}"}


def _assert_public_only(value: object) -> None:
    forbidden = {
        "accountid",
        "phone",
        "verificationstatus",
        "capacity",
        "load",
        "assignment",
        "claimedby",
        "lastassignedat",
    }
    keys: set[str] = set()

    def collect(item: object) -> None:
        if isinstance(item, dict):
            for key, nested in item.items():
                keys.add(str(key).lower())
                collect(nested)
        elif isinstance(item, list):
            for nested in item:
                collect(nested)

    collect(value)
    assert keys.isdisjoint(forbidden)


def test_mini_options_and_creation_have_strict_public_dtos_and_status_semantics(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, context = _client(tmp_path, monkeypatch)
    with client:
        patient_id, token = _register_mini(client, "101")
        assert context.repository is not None
        case_id = _seed_case(
            context.repository, patient_id, analysis=_analysis("ignored-case-id"),
        )
        auth = _mini_auth(token)

        options_response = client.get(
            f"/api/v1/patient/cases/{case_id}/appointment-options",
            headers=auth,
        )
        assert options_response.status_code == 200, options_response.text
        options = options_response.json()
        assert set(options) == {
            "caseId", "date", "timezone", "department", "visitDirection",
            "doctors", "appointment",
        }
        assert options["timezone"] == "Asia/Shanghai"
        assert set(options["department"]) == {"code", "name"}
        assert options["appointment"] is None
        doctor = options["doctors"][0]
        assert set(doctor) == {
            "doctorCode", "displayName", "title", "departmentName", "bio",
            "specialtyTags", "matchReason", "sourceUrl", "slots",
        }
        assert set(doctor["slots"][0]) == {"startsAt", "endsAt", "displayTime"}
        _assert_public_only(options)

        body = {
            "doctorCode": doctor["doctorCode"],
            "startsAt": doctor["slots"][0]["startsAt"],
        }
        first = client.post(
            f"/api/v1/patient/cases/{case_id}/appointment",
            headers={**auth, "Idempotency-Key": "appointment-api-mini-create-00000001"},
            json=body,
        )
        replay = client.post(
            f"/api/v1/patient/cases/{case_id}/appointment",
            headers={**auth, "Idempotency-Key": "appointment-api-mini-create-00000001"},
            json=body,
        )
        same_intent = client.post(
            f"/api/v1/patient/cases/{case_id}/appointment",
            headers={**auth, "Idempotency-Key": "appointment-api-mini-existing-000002"},
            json=body,
        )
        same_intent_replay = client.post(
            f"/api/v1/patient/cases/{case_id}/appointment",
            headers={**auth, "Idempotency-Key": "appointment-api-mini-existing-000002"},
            json=body,
        )

        assert first.status_code == 201, first.text
        assert replay.status_code == 201, replay.text
        assert same_intent.status_code == 200
        assert same_intent_replay.status_code == 200
        assert (
            first.json()
            == replay.json()
            == same_intent.json()
            == same_intent_replay.json()
        )
        assert set(first.json()) == {
            "id", "caseId", "doctorCode", "doctorName", "departmentCode",
            "departmentName", "startsAt", "endsAt", "createdAt", "timezone",
        }
        _assert_public_only(first.json())

        restored = client.get(
            f"/api/v1/patient/cases/{case_id}/appointment-options", headers=auth,
        )
        assert restored.status_code == 200
        assert restored.json()["appointment"] == first.json()
        assert restored.json()["doctors"] == []


def test_appointment_http_auth_csrf_ownership_and_legacy_denial(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, context = _client(tmp_path, monkeypatch)
    with client:
        owner_id, owner_token = _register_mini(client, "201")
        _other_id, other_token = _register_mini(client, "202")
        assert context.repository is not None
        case_id = _seed_case(
            context.repository, owner_id, analysis=_analysis("ignored-case-id"),
        )
        options = client.get(
            f"/api/v1/patient/cases/{case_id}/appointment-options",
            headers=_mini_auth(owner_token),
        ).json()
        body = {
            "doctorCode": options["doctors"][0]["doctorCode"],
            "startsAt": options["doctors"][0]["slots"][0]["startsAt"],
        }

        for method in ("get", "post"):
            call = getattr(client, method)
            suffix = "appointment-options" if method == "get" else "appointment"
            kwargs = {"headers": _mini_auth(other_token)}
            if method == "post":
                kwargs.update(
                    json=body,
                    headers={
                        **_mini_auth(other_token),
                        "Idempotency-Key": "appointment-cross-patient-denied-000001",
                    },
                )
            response = call(f"/api/v1/patient/cases/{case_id}/{suffix}", **kwargs)
            assert response.status_code == 404, response.text
            assert response.json()["error"]["code"] == "RESOURCE_NOT_FOUND"

        legacy = client.post(
            "/api/v1/patient/cases",
            headers={**MINI, "Idempotency-Key": "appointment-legacy-case-create-000001"},
            json={},
        )
        assert legacy.status_code == 201, legacy.text
        legacy_payload = legacy.json()
        legacy_response = client.get(
            f"/api/v1/patient/cases/{legacy_payload['case']['id']}/appointment-options",
            headers=_mini_auth(legacy_payload["accessToken"]),
        )
        legacy_mutation = client.post(
            f"/api/v1/patient/cases/{legacy_payload['case']['id']}/appointment",
            headers={
                **_mini_auth(legacy_payload["accessToken"]),
                "Idempotency-Key": "appointment-legacy-mutation-denied-00001",
            },
            json=body,
        )
        assert legacy_response.status_code == 401
        assert legacy_response.json()["error"]["code"] == "AUTHENTICATION_FAILED"
        assert legacy_mutation.status_code == 401
        assert legacy_mutation.json()["error"]["code"] == "AUTHENTICATION_FAILED"

        missing_key = client.post(
            f"/api/v1/patient/cases/{case_id}/appointment",
            headers=_mini_auth(owner_token),
            json=body,
        )
        malformed = client.post(
            f"/api/v1/patient/cases/{case_id}/appointment",
            headers={
                **_mini_auth(owner_token),
                "Idempotency-Key": "appointment-malformed-body-rejected-0001",
            },
            json={**body, "doctorName": "不可信的客户端字段"},
        )
        assert missing_key.status_code == 400
        assert missing_key.json()["error"]["code"] == "IDEMPOTENCY_KEY_REQUIRED"
        assert malformed.status_code == 422
        assert malformed.json()["error"]["code"] == "VALIDATION_ERROR"

        web_registration = client.post(
            "/api/v1/auth/patients/register",
            headers={"Origin": ORIGIN},
            json={
                "username": "web_patient",
                "password": "PatientTest2026!",
                "displayName": "Web患者",
                "phone": "13600000301",
                "birthDate": "2020-01-01",
                "sex": "女",
                "emergencyContactName": None,
                "emergencyContactPhone": None,
            },
        )
        assert web_registration.status_code == 201, web_registration.text
        web_case = _seed_case(
            context.repository,
            web_registration.json()["accountId"],
            analysis=_analysis("ignored-case-id"),
        )
        web_options = client.get(
            f"/api/v1/patient/cases/{web_case}/appointment-options",
            headers={"Origin": ORIGIN},
        ).json()
        web_body = {
            "doctorCode": web_options["doctors"][0]["doctorCode"],
            "startsAt": web_options["doctors"][0]["slots"][0]["startsAt"],
        }
        missing_csrf = client.post(
            f"/api/v1/patient/cases/{web_case}/appointment",
            headers={
                "Origin": ORIGIN,
                "Idempotency-Key": "appointment-web-missing-csrf-token-0001",
            },
            json=web_body,
        )
        csrf = client.cookies.get(context.settings.patient_csrf_cookie)
        assert csrf is not None
        accepted = client.post(
            f"/api/v1/patient/cases/{web_case}/appointment",
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf,
                "Idempotency-Key": "appointment-web-valid-csrf-token-000001",
            },
            json=web_body,
        )

        assert missing_csrf.status_code == 403
        assert missing_csrf.json()["error"]["code"] == "CSRF_VALIDATION_FAILED"
        assert accepted.status_code == 201, accepted.text


def test_fixed_appointment_problems_do_not_echo_payload_or_database_details(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, context = _client(tmp_path, monkeypatch)
    with client:
        patient_id, token = _register_mini(client, "401")
        assert context.repository is not None
        case_id = context.repository.create_case_for_patient(
            patient_id=patient_id, source="mini",
        ).id
        secret = "database-secret-phone-13800138000"
        response = client.post(
            f"/api/v1/patient/cases/{case_id}/appointment",
            headers={
                **_mini_auth(token),
                "Idempotency-Key": "appointment-safe-problem-response-000001",
            },
            json={
                "doctorCode": secret,
                "startsAt": "2026-08-24T01:00:00Z",
            },
        )

    assert response.status_code == 409, response.text
    assert response.json()["error"] == {
        "code": "APPOINTMENT_NOT_AVAILABLE",
        "message": "当前病例暂不可预约。",
        "retryable": False,
        "requestId": response.json()["error"]["requestId"],
        "details": None,
    }
    assert secret not in response.text
