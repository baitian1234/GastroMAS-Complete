from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from pydantic import SecretStr

from gastromas_api.agent.kg_only import KgOnlyRuntime
from gastromas_api.config import Settings
from gastromas_api.http_security import strong_case_etag
from gastromas_api.main import create_app
from gastromas_api.runtime_factory import RuntimeBundle

ORIGIN = "https://clinic.example"
MINI_HEADERS = {"X-GastroMAS-Client": "wechat-mini-program"}
INSUFFICIENT_COMPLAINT = "腹痛"  # 腹痛 — no location/duration/quality hints
SUFFICIENT_COMPLAINT = "上腹钝痛持续三天"  # 上腹钝痛持续三天


class _FakeGraph:
    version = "critical-http-graph-v1"
    nodes = (None,) * 348
    edges = (None,) * 1_599
    document_count = 2_591

    @staticmethod
    def score_paths(_text: str) -> dict[str, list[object]]:
        return {
            "evidence_hits": [object()],
            "mechanisms": [object()],
            "decisions": [object()],
        }


class _FakeIndex:
    manifest = SimpleNamespace(
        version="critical-http-index-v1",
        embedder="critical-http-embedder-v1",
        counts={"text_units": 2_591, "entities": 348, "communities": 37},
    )

    @staticmethod
    def search(_text: str, _limits: object) -> dict[str, list[object]]:
        return {
            "text_units": [object()],
            "entities": [object()],
            "communities": [object()],
        }


def fake_runtime() -> RuntimeBundle:
    graph = _FakeGraph()
    index = _FakeIndex()
    return RuntimeBundle(  # type: ignore[arg-type]
        graph=graph,
        index=index,
        runtime=KgOnlyRuntime(graph=graph, index=index),
    )


def make_settings(
    tmp_path: Path, *, critical_mode: str = "stub", max_rounds: int = 3,
) -> Settings:
    return Settings(
        agent_mode="kg_only",
        database_path=tmp_path / "gastromas.sqlite3",
        kg_dir=tmp_path / "unused-kg",
        index_dir=tmp_path / "unused-index",
        session_hmac_secret=SecretStr("s" * 64),
        doctor_access_code=SecretStr("doctor-access-code-strong"),
        doctor_registration_code=SecretStr("hospital-invite-2026"),
        allowed_origins=(ORIGIN,),
        analysis_workers=1,
        analysis_poll_interval_seconds=0.02,
        analysis_lease_seconds=10,
        analysis_heartbeat_seconds=1.0,
        analysis_reaper_interval_seconds=1.0,
        speech_provider="disabled",
        critical_agent_mode=critical_mode,  # type: ignore[arg-type]
        critical_agent_max_clarification_rounds=max_rounds,
    )


def register_mini_patient(client: TestClient, *, username: str) -> str:
    response = client.post(
        "/api/v1/auth/patients/register",
        json={
            "username": username,
            "password": "PatientVoice2026!",
            "displayName": f"Patient {username}",
            "phone": (
                f"138{int(hashlib.sha256(username.encode()).hexdigest()[:8], 16) % 10**8:08d}"
            ),
            "birthDate": "1990-01-01",
            "sex": "女",
        },
        headers=MINI_HEADERS,
    )
    assert response.status_code == 201, response.text
    return str(response.json()["accessToken"])


def mini_auth(token: str) -> dict[str, str]:
    return {**MINI_HEADERS, "Authorization": f"Bearer {token}"}


def create_owned_case(
    client: TestClient, headers: dict[str, str], *, key: str
) -> dict[str, object]:
    response = client.post(
        "/api/v1/patient/me/cases",
        json={},
        headers={**headers, "Idempotency-Key": key},
    )
    assert response.status_code == 201, response.text
    return response.json()


def save_intake(
    client: TestClient,
    headers: dict[str, str],
    *,
    case_id: str,
    complaint: str,
    revision: int,
    key: str,
) -> dict[str, object]:
    response = client.put(
        f"/api/v1/patient/cases/{case_id}/intake",
        json={
            "chiefComplaint": complaint,
            "expectedRevision": revision,
            "source": "text",
        },
        headers={
            **headers,
            "If-Match": strong_case_etag(case_id, revision),
            "Idempotency-Key": key,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def assert_problem(response: Response, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code


def _setup_case(
    client: TestClient, *, username: str, complaint: str
) -> tuple[dict[str, str], str, int]:
    token = register_mini_patient(client, username=username)
    headers = mini_auth(token)
    case = create_owned_case(
        client, headers, key=f"Create_{username}_0AbC2dE3fG4hI5jK6lM7nO8pQ9rS",
    )
    case_id = str(case["id"])
    record = save_intake(
        client, headers, case_id=case_id, complaint=complaint,
        revision=int(case["revision"]),
        key=f"Intake_{username}_1BcD3eF4gH5iJ6kL0mN2oP4qR7sT9uV1wX2yZ4",
    )
    return headers, case_id, int(record["revision"])


# --- critical-assessment endpoints -----------------------------------------


def test_assess_critical_endpoint_returns_insufficient_camel_case_view(
    tmp_path: Path,
) -> None:
    with TestClient(create_app(make_settings(tmp_path), runtime=fake_runtime())) as client:
        headers, case_id, _rev = _setup_case(
            client, username="crit_insufficient", complaint=INSUFFICIENT_COMPLAINT,
        )
        response = client.post(
            f"/api/v1/patient/cases/{case_id}/critical-assessment",
            headers={**headers, "Idempotency-Key": "AssessInsufficient_2CdE4fG5hI7jK9lM1nO3pQ6"},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["mode"] == "stub"
        assert body["sufficient"] is False
        assert body["round"] == 0
        assert body["maxRounds"] == 3
        assert body["notice"] is None
        assert {d["dimension"] for d in body["missingDimensions"]} == {
            "location", "duration", "quality",
        }
        assert {p["id"] for p in body["followUpPrompts"]} == {
            "clarify_location", "clarify_duration", "clarify_quality",
        }
        # Exact field set, camelCase, no clinical leakage beyond the contract.
        assert set(body) == {
            "caseId", "mode", "sufficient", "missingDimensions",
            "followUpPrompts", "confidence", "agentVersion", "assessedAt",
            "round", "maxRounds", "notice",
        }
        assert set(body["followUpPrompts"][0]) == {
            "id", "dimension", "promptText", "expects", "options",
        }


def test_assess_critical_endpoint_idempotent_replay(tmp_path: Path) -> None:
    with TestClient(create_app(make_settings(tmp_path), runtime=fake_runtime())) as client:
        headers, case_id, _rev = _setup_case(
            client, username="crit_replay", complaint=INSUFFICIENT_COMPLAINT,
        )
        first = client.post(
            f"/api/v1/patient/cases/{case_id}/critical-assessment",
            headers={**headers, "Idempotency-Key": "AssessReplay_3DeF5gH6iJ8kL0mN2oP4qR7sT"},
        )
        replay = client.post(
            f"/api/v1/patient/cases/{case_id}/critical-assessment",
            headers={**headers, "Idempotency-Key": "AssessReplay_3DeF5gH6iJ8kL0mN2oP4qR7sT"},
        )
        assert first.status_code == 200
        assert replay.status_code == 200
        assert replay.json() == first.json()


def test_assess_critical_endpoint_requires_idempotency_key(tmp_path: Path) -> None:
    with TestClient(create_app(make_settings(tmp_path), runtime=fake_runtime())) as client:
        headers, case_id, _rev = _setup_case(
            client, username="crit_no_key", complaint=INSUFFICIENT_COMPLAINT,
        )
        assert_problem(
            client.post(
                f"/api/v1/patient/cases/{case_id}/critical-assessment",
                headers=headers,
            ),
            400,
            "IDEMPOTENCY_KEY_REQUIRED",
        )


def test_get_latest_critical_assessment_returns_newest_then_404_for_foreign(
    tmp_path: Path,
) -> None:
    with TestClient(create_app(make_settings(tmp_path), runtime=fake_runtime())) as client:
        headers, case_id, _rev = _setup_case(
            client, username="crit_latest", complaint=INSUFFICIENT_COMPLAINT,
        )
        # No assessment yet -> 404.
        assert_problem(
            client.get(
                f"/api/v1/patient/cases/{case_id}/critical-assessment",
                headers=headers,
            ),
            404, "RESOURCE_NOT_FOUND",
        )
        first = client.post(
            f"/api/v1/patient/cases/{case_id}/critical-assessment",
            headers={**headers, "Idempotency-Key": "LatestOne_4EfG6hI7jK9lM1nO3pQ6rS8tU0"},
        ).json()
        second = client.post(
            f"/api/v1/patient/cases/{case_id}/critical-assessment",
            headers={**headers, "Idempotency-Key": "LatestTwo_5FgH7iJ8kL0mN2oP4qR7sT9uV1"},
        ).json()
        latest = client.get(
            f"/api/v1/patient/cases/{case_id}/critical-assessment",
            headers=headers,
        )
        assert latest.status_code == 200
        assert latest.json()["assessedAt"] == second["assessedAt"]
        assert latest.json()["assessedAt"] >= first["assessedAt"]

        # A second patient cannot read this case's assessment.
        foreign_token = register_mini_patient(client, username="crit_foreign")
        assert_problem(
            client.get(
                f"/api/v1/patient/cases/{case_id}/critical-assessment",
                headers=mini_auth(foreign_token),
            ),
            404, "RESOURCE_NOT_FOUND",
        )


def test_disabled_mode_assess_returns_sufficient_with_notice(tmp_path: Path) -> None:
    with TestClient(
        create_app(make_settings(tmp_path, critical_mode="disabled"), runtime=fake_runtime())
    ) as client:
        headers, case_id, _rev = _setup_case(
            client, username="crit_disabled", complaint=INSUFFICIENT_COMPLAINT,
        )
        response = client.post(
            f"/api/v1/patient/cases/{case_id}/critical-assessment",
            headers={**headers, "Idempotency-Key": "AssessDisabled_6GhI8jK9lM1nO3pQ6rS8tU0"},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["mode"] == "disabled"
        assert body["sufficient"] is True
        assert body["followUpPrompts"] == []
        assert body["notice"] is not None
        assert "未启用信息充分性核查" in body["notice"]

        # GET synthesises the same disabled verdict even before any POST.
        get_before = client.get(
            f"/api/v1/patient/cases/{case_id}/critical-assessment",
            headers=headers,
        )
        assert get_before.status_code == 200
        assert get_before.json()["mode"] == "disabled"


# --- clarification endpoint -------------------------------------------------


def test_clarification_endpoint_appends_exchange_and_emits_etag(
    tmp_path: Path,
) -> None:
    with TestClient(create_app(make_settings(tmp_path), runtime=fake_runtime())) as client:
        headers, case_id, revision = _setup_case(
            client, username="clar_ok", complaint=INSUFFICIENT_COMPLAINT,
        )
        assess = client.post(
            f"/api/v1/patient/cases/{case_id}/critical-assessment",
            headers={**headers, "Idempotency-Key": "ClarAssess_7HiJ9kL0mN2oP4qR7sT9uV1wX"},
        )
        assert assess.status_code == 200
        prompt_ids = [p["id"] for p in assess.json()["followUpPrompts"]]

        response = client.put(
            f"/api/v1/patient/cases/{case_id}/clarification",
            json={
                "expectedRevision": revision,
                "answers": [
                    {"promptId": "clarify_location", "value": "上腹正中"},
                    {"promptId": "clarify_duration", "value": "三天"},
                    {"promptId": "clarify_quality", "value": "钝痛"},
                ],
            },
            headers={
                **headers,
                "If-Match": strong_case_etag(case_id, revision),
                "Idempotency-Key": "ClarSave_8IjK0lM1mN2oP4qR7sT9uV1wX2yZ4",
            },
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert set(body) == {
            "id", "caseId", "round", "prompts", "answers",
            "appendedPresentIllness", "createdAt",
        }
        assert body["round"] == 1
        assert [a["promptId"] for a in body["answers"]] == prompt_ids
        assert "上腹正中" in body["appendedPresentIllness"]
        assert response.headers["etag"] == strong_case_etag(case_id, revision + 1)

        # The accumulated present illness is now visible on the medical record.
        record = client.get(
            f"/api/v1/patient/cases/{case_id}/medical-record", headers=headers,
        )
        assert record.status_code == 200
        assert "上腹正中" in record.json()["presentIllness"]


def test_clarification_endpoint_rejects_unknown_prompt_id(tmp_path: Path) -> None:
    with TestClient(create_app(make_settings(tmp_path), runtime=fake_runtime())) as client:
        headers, case_id, revision = _setup_case(
            client, username="clar_bad", complaint=INSUFFICIENT_COMPLAINT,
        )
        client.post(
            f"/api/v1/patient/cases/{case_id}/critical-assessment",
            headers={**headers, "Idempotency-Key": "ClarBadAssess_9JkL1mN2oP4qR7sT9uV1wX"},
        )
        assert_problem(
            client.put(
                f"/api/v1/patient/cases/{case_id}/clarification",
                json={
                    "expectedRevision": revision,
                    "answers": [
                        {"promptId": "clarify_severity", "value": "剧烘"},
                    ],
                },
                headers={
                    **headers,
                    "If-Match": strong_case_etag(case_id, revision),
                    "Idempotency-Key": "ClarBadSave_0KlM2nO3pQ6rS8tU0vW2xY4",
                },
            ),
            422, "VALIDATION_ERROR",
        )


def test_clarification_endpoint_requires_if_match_and_idempotency(
    tmp_path: Path,
) -> None:
    with TestClient(create_app(make_settings(tmp_path), runtime=fake_runtime())) as client:
        headers, case_id, revision = _setup_case(
            client, username="clar_headers", complaint=INSUFFICIENT_COMPLAINT,
        )
        client.post(
            f"/api/v1/patient/cases/{case_id}/critical-assessment",
            headers={**headers, "Idempotency-Key": "ClarHdrAssess_1LmN3oP4qR7sT9uV1wX2yZ"},
        )
        body = {
            "expectedRevision": revision,
            "answers": [{"promptId": "clarify_location", "value": "上腹"}],
        }
        assert_problem(
            client.put(
                f"/api/v1/patient/cases/{case_id}/clarification",
                json=body,
                headers={**headers, "Idempotency-Key": "ClarNoIfMatch_2MnO4pQ5rS8tU0vW2xY4zA"},
            ),
            428, "PRECONDITION_REQUIRED",
        )
        assert_problem(
            client.put(
                f"/api/v1/patient/cases/{case_id}/clarification",
                json=body,
                headers={
                    **headers,
                    "If-Match": strong_case_etag(case_id, revision),
                },
            ),
            400, "IDEMPOTENCY_KEY_REQUIRED",
        )


def test_clarification_endpoint_stale_revision_conflicts(tmp_path: Path) -> None:
    with TestClient(create_app(make_settings(tmp_path), runtime=fake_runtime())) as client:
        headers, case_id, revision = _setup_case(
            client, username="clar_stale", complaint=INSUFFICIENT_COMPLAINT,
        )
        client.post(
            f"/api/v1/patient/cases/{case_id}/critical-assessment",
            headers={**headers, "Idempotency-Key": "ClarStaleAssess_3NoP5qR6sT9uV1wX2yZ4"},
        )
        assert_problem(
            client.put(
                f"/api/v1/patient/cases/{case_id}/clarification",
                json={
                    "expectedRevision": revision - 1,
                    "answers": [{"promptId": "clarify_location", "value": "上腹"}],
                },
                headers={
                    **headers,
                    "If-Match": strong_case_etag(case_id, revision - 1),
                    "Idempotency-Key": "ClarStaleSave_4OpQ6rS7tU0vW2xY4zA6bC",
                },
            ),
            409, "VERSION_CONFLICT",
        )


# --- submit sufficiency gate over HTTP -------------------------------------


def test_submit_blocked_by_sufficiency_gate_until_sufficient(tmp_path: Path) -> None:
    with TestClient(create_app(make_settings(tmp_path), runtime=fake_runtime())) as client:
        headers, case_id, revision = _setup_case(
            client, username="submit_gate", complaint=INSUFFICIENT_COMPLAINT,
        )
        # No assessment -> gate blocks submit.
        assert_problem(
            client.post(
                f"/api/v1/patient/cases/{case_id}/submit",
                json={"expectedRevision": revision},
                headers={
                    **headers,
                    "If-Match": strong_case_etag(case_id, revision),
                    "Idempotency-Key": "SubmitNoAssess_5PqR7sT8uV1wX2yZ4bA6cD",
                },
            ),
            409, "CRITICAL_ASSESSMENT_REQUIRED",
        )
        # Insufficient assessment -> still blocked.
        client.post(
            f"/api/v1/patient/cases/{case_id}/critical-assessment",
            headers={**headers, "Idempotency-Key": "SubmitAssess_6QrS8tU9vW2xY4zA6bC8dE0"},
        )
        assert_problem(
            client.post(
                f"/api/v1/patient/cases/{case_id}/submit",
                json={"expectedRevision": revision},
                headers={
                    **headers,
                    "If-Match": strong_case_etag(case_id, revision),
                    "Idempotency-Key": "SubmitInsufficient_7RsT9uV0wX2yZ4bA6cD8",
                },
            ),
            409, "CRITICAL_ASSESSMENT_REQUIRED",
        )


def test_emr_only_submit_does_not_require_legacy_questionnaire(tmp_path: Path) -> None:
    with TestClient(create_app(make_settings(tmp_path), runtime=fake_runtime())) as client:
        headers, case_id, revision = _setup_case(
            client, username="submit_emr_only", complaint=SUFFICIENT_COMPLAINT,
        )
        assessment = client.post(
            f"/api/v1/patient/cases/{case_id}/critical-assessment",
            headers={
                **headers,
                "Idempotency-Key": "AssessEmrOnly_8StU0vW1xY3zA5bC7dE9fG1",
            },
        )
        assert assessment.status_code == 200, assessment.text
        assert assessment.json()["sufficient"] is True

        submitted = client.post(
            f"/api/v1/patient/cases/{case_id}/submit",
            json={"expectedRevision": revision},
            headers={
                **headers,
                "If-Match": strong_case_etag(case_id, revision),
                "Idempotency-Key": "SubmitEmrOnly_9TuV1wX2yZ4aB6cD8eF0gH2",
            },
        )

        assert submitted.status_code == 202, submitted.text
        body = submitted.json()
        assert body["case"]["id"] == case_id
        assert body["job"]["id"]
