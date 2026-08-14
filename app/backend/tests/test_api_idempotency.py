from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gastromas_api.agent.kg_only import KgOnlyRuntime
from gastromas_api.agent.retrieval import KnowledgeIndex
from gastromas_api.agent.runtime import AgentRunError
from gastromas_api.http_security import strong_case_etag
from gastromas_api.main import create_app
from gastromas_api.runtime_factory import build_runtime
from test_api_doctor import (
    MINI,
    auth as doctor_auth,
    create_completed_analysis_case,
    login_mini,
    settings as doctor_settings,
)
from test_api_patient import (
    KEY_CREATE_A,
    KEY_SAVE,
    KEY_SUBMIT,
    MINI_HEADERS,
    answers,
    bearer,
    create_mini_case,
    settings as patient_settings,
    wait_for_job,
)


BACKEND_ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "https://clinic.example"


@pytest.fixture(scope="module")
def real_index_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    destination = tmp_path_factory.mktemp("idempotency-index") / "knowledge-index"
    KnowledgeIndex.build(BACKEND_ROOT / "data/kg", destination)
    return destination


def test_anonymous_create_and_submit_replay_resource_identity_and_conflicts(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    with TestClient(create_app(patient_settings(tmp_path, real_index_dir))) as client:
        first, first_token = create_mini_case(client, KEY_CREATE_A)
        second, second_token = create_mini_case(client, KEY_CREATE_A)
        case = first["case"]
        assert second["case"]["id"] == case["id"]
        assert second_token != first_token
        assert client.get(
            f"/api/v1/patient/cases/{case['id']}", headers=bearer(first_token)
        ).status_code == 200
        assert client.get(
            f"/api/v1/patient/cases/{case['id']}", headers=bearer(second_token)
        ).status_code == 200

        cross_channel = client.post(
            "/api/v1/patient/cases",
            json={},
            headers={"Origin": ORIGIN, "Idempotency-Key": KEY_CREATE_A},
        )
        assert cross_channel.status_code == 409
        assert cross_channel.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"

        saved = client.put(
            f"/api/v1/patient/cases/{case['id']}/answers",
            json={"answers": answers(), "expectedRevision": case["revision"]},
            headers={
                **bearer(first_token),
                "Idempotency-Key": KEY_SAVE,
                "If-Match": strong_case_etag(case["id"], case["revision"]),
            },
        ).json()
        submit_headers = {
            **bearer(first_token),
            "Idempotency-Key": KEY_SUBMIT,
            "If-Match": strong_case_etag(case["id"], saved["revision"]),
        }
        body = {"expectedRevision": saved["revision"]}
        submitted = client.post(
            f"/api/v1/patient/cases/{case['id']}/submit",
            json=body,
            headers=submit_headers,
        )
        replayed = client.post(
            f"/api/v1/patient/cases/{case['id']}/submit",
            json=body,
            headers=submit_headers,
        )
        assert submitted.status_code == replayed.status_code == 202
        assert submitted.json()["job"]["id"] == replayed.json()["job"]["id"]

        current_revision = replayed.json()["case"]["revision"]
        conflict = client.post(
            f"/api/v1/patient/cases/{case['id']}/submit",
            json={"expectedRevision": current_revision},
            headers={
                **bearer(first_token),
                "Idempotency-Key": KEY_SUBMIT,
                "If-Match": strong_case_etag(case["id"], current_revision),
            },
        )

    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"


def test_retry_replay_returns_same_new_job_and_changed_payload_conflicts(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    config = patient_settings(tmp_path, real_index_dir)
    bundle = build_runtime(config)

    class FailingKgRuntime(KgOnlyRuntime):
        def run(self, *_args: object, **_kwargs: object) -> object:
            raise AgentRunError("RAG_UNAVAILABLE")

    bundle.runtime = FailingKgRuntime(graph=bundle.graph, index=bundle.index)
    app = create_app(config, runtime=bundle)
    with TestClient(app) as client:
        created, token = create_mini_case(client)
        case = created["case"]
        saved = client.put(
            f"/api/v1/patient/cases/{case['id']}/answers",
            json={"answers": answers(), "expectedRevision": case["revision"]},
            headers={
                **bearer(token),
                "Idempotency-Key": KEY_SAVE,
                "If-Match": strong_case_etag(case["id"], case["revision"]),
            },
        ).json()
        submitted = client.post(
            f"/api/v1/patient/cases/{case['id']}/submit",
            json={"expectedRevision": saved["revision"]},
            headers={
                **bearer(token),
                "Idempotency-Key": KEY_SUBMIT,
                "If-Match": strong_case_etag(case["id"], saved["revision"]),
            },
        ).json()
        failed = wait_for_job(client, token, submitted["job"]["id"])
        assert failed["status"] == "failed"
        current = client.get(
            f"/api/v1/patient/cases/{case['id']}", headers=bearer(token)
        ).json()
        retry_key = "RetryReplay_1BcD6eF3gH8jK2mN9pQ5rS0tU7vW4xY"
        retry_headers = {
            **bearer(token),
            "Idempotency-Key": retry_key,
            "If-Match": strong_case_etag(case["id"], current["revision"]),
        }
        retry_body = {"expectedRevision": current["revision"]}
        first = client.post(
            f"/api/v1/patient/analysis-jobs/{submitted['job']['id']}/retry",
            json=retry_body,
            headers=retry_headers,
        )
        replay = client.post(
            f"/api/v1/patient/analysis-jobs/{submitted['job']['id']}/retry",
            json=retry_body,
            headers=retry_headers,
        )
        assert first.status_code == replay.status_code == 202
        assert first.json()["job"]["id"] == replay.json()["job"]["id"]
        next_revision = replay.json()["case"]["revision"]
        conflict = client.post(
            f"/api/v1/patient/analysis-jobs/{submitted['job']['id']}/retry",
            json={"expectedRevision": next_revision},
            headers={
                **bearer(token),
                "Idempotency-Key": retry_key,
                "If-Match": strong_case_etag(case["id"], next_revision),
            },
        )
        wait_for_job(client, token, first.json()["job"]["id"])
        latest = client.get(
            f"/api/v1/patient/cases/{case['id']}", headers=bearer(token)
        ).json()
        jobs_before = app.state.context.repository.count_jobs(case["id"])
        wrong_job = client.post(
            f"/api/v1/patient/analysis-jobs/{submitted['job']['id']}/retry",
            json={"expectedRevision": latest["revision"]},
            headers={
                **bearer(token),
                "Idempotency-Key": "RetryWrongJob_0AbC5dE2fG7hJ1kL8mN4pQ9rS6tU3vW",
                "If-Match": strong_case_etag(case["id"], latest["revision"]),
            },
        )
        jobs_after = app.state.context.repository.count_jobs(case["id"])

    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert wrong_job.status_code == 409
    assert wrong_job.json()["error"]["code"] == "INVALID_STATE_TRANSITION"
    assert jobs_after == jobs_before


def test_doctor_start_complete_revision_and_feedback_replay_and_conflict(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    with TestClient(create_app(doctor_settings(tmp_path, real_index_dir))) as client:
        case = create_completed_analysis_case(client)
        _identity, token = login_mini(client)
        case_id = case["id"]
        start_key = "StartReplay_2CdE7fG4hJ9kL3mN0pQ6rS1tU8vW5xY"
        start_headers = {
            **doctor_auth(token),
            "Idempotency-Key": start_key,
            "If-Match": strong_case_etag(case_id, case["revision"]),
        }
        start_body = {"expectedRevision": case["revision"]}
        first_start = client.post(
            f"/api/v1/doctor/cases/{case_id}/start",
            json=start_body,
            headers=start_headers,
        )
        replay_start = client.post(
            f"/api/v1/doctor/cases/{case_id}/start",
            json=start_body,
            headers=start_headers,
        )
        assert first_start.status_code == replay_start.status_code == 200
        assert first_start.json() == replay_start.json()
        start_revision = replay_start.json()["case"]["revision"]
        start_conflict = client.post(
            f"/api/v1/doctor/cases/{case_id}/start",
            json={"expectedRevision": start_revision},
            headers={
                **doctor_auth(token),
                "Idempotency-Key": start_key,
                "If-Match": strong_case_etag(case_id, start_revision),
            },
        )
        assert start_conflict.status_code == 409
        assert start_conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"

        draft = {
            "transcript": [],
            "doctorNotes": "记录",
            "assessment": "初步判断",
            "plan": "复查计划",
        }
        complete_key = "CompleteReplay_3DeF8gH5jK0mN4pQ1rS7tU2vW9xY6zA"
        complete_body = {"expectedRevision": start_revision, "finalDraft": draft}
        complete_headers = {
            **doctor_auth(token),
            "Idempotency-Key": complete_key,
            "If-Match": strong_case_etag(case_id, start_revision),
        }
        first_complete = client.post(
            f"/api/v1/doctor/cases/{case_id}/complete",
            json=complete_body,
            headers=complete_headers,
        )
        replay_complete = client.post(
            f"/api/v1/doctor/cases/{case_id}/complete",
            json=complete_body,
            headers=complete_headers,
        )
        assert first_complete.status_code == replay_complete.status_code == 200
        assert first_complete.json() == replay_complete.json()
        complete_revision = replay_complete.json()["case"]["revision"]
        changed_draft = {**draft, "plan": "不同计划"}
        complete_conflict = client.post(
            f"/api/v1/doctor/cases/{case_id}/complete",
            json={
                "expectedRevision": start_revision,
                "finalDraft": changed_draft,
            },
            headers=complete_headers,
        )
        assert complete_conflict.status_code == 409
        assert complete_conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"

        revision_key = "RevisionReplay_4EfG9hJ6kL1nP5qR2sT8uV3wX0yZ7aB"
        revision_body = {
            "field": "assessment",
            "nextValue": "复核判断",
            "reason": "补充证据",
            "expectedRevision": complete_revision,
        }
        revision_headers = {
            **doctor_auth(token),
            "Idempotency-Key": revision_key,
            "If-Match": strong_case_etag(case_id, complete_revision),
        }
        first_revision = client.post(
            f"/api/v1/doctor/cases/{case_id}/revisions",
            json=revision_body,
            headers=revision_headers,
        )
        replay_revision = client.post(
            f"/api/v1/doctor/cases/{case_id}/revisions",
            json=revision_body,
            headers=revision_headers,
        )
        assert first_revision.status_code == replay_revision.status_code == 201
        assert first_revision.json() == replay_revision.json()
        changed_revision = {
            **revision_body,
            "nextValue": "冲突判断",
        }
        revision_conflict = client.post(
            f"/api/v1/doctor/cases/{case_id}/revisions",
            json=changed_revision,
            headers=revision_headers,
        )
        assert revision_conflict.status_code == 409
        assert revision_conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"

        current = client.get(
            f"/api/v1/doctor/cases/{case_id}", headers=doctor_auth(token)
        ).json()["case"]
        feedback_key = "FeedbackReplay_5FgH0jK7mN2pQ6rS3tU9vW4xY1zA8bC"
        feedback_body = {
            "category": "helpful",
            "target": "analysis",
            "comment": "有帮助",
            "expectedRevision": current["revision"],
        }
        feedback_headers = {
            **doctor_auth(token),
            "Idempotency-Key": feedback_key,
            "If-Match": strong_case_etag(case_id, current["revision"]),
        }
        first_feedback = client.post(
            f"/api/v1/doctor/cases/{case_id}/feedback",
            json=feedback_body,
            headers=feedback_headers,
        )
        replay_feedback = client.post(
            f"/api/v1/doctor/cases/{case_id}/feedback",
            json=feedback_body,
            headers=feedback_headers,
        )
        assert first_feedback.status_code == replay_feedback.status_code == 201
        assert first_feedback.json() == replay_feedback.json()
        feedback_conflict = client.post(
            f"/api/v1/doctor/cases/{case_id}/feedback",
            json={**feedback_body, "comment": "不同内容"},
            headers=feedback_headers,
        )

    assert feedback_conflict.status_code == 409
    assert feedback_conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"


def test_doctor_start_and_complete_races_have_one_winner_and_atomic_state(
    tmp_path: Path,
    real_index_dir: Path,
) -> None:
    app = create_app(doctor_settings(tmp_path, real_index_dir))
    with TestClient(app) as client:
        case = create_completed_analysis_case(client)
        _first_identity, first_token = login_mini(client)
        _second_identity, second_token = login_mini(client)
        case_id = case["id"]

        def start(token: str, key: str):
            return client.post(
                f"/api/v1/doctor/cases/{case_id}/start",
                json={"expectedRevision": case["revision"]},
                headers={
                    **doctor_auth(token),
                    "Idempotency-Key": key,
                    "If-Match": strong_case_etag(case_id, case["revision"]),
                },
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            starts = list(
                pool.map(
                    lambda args: start(*args),
                    [
                        (first_token, "StartRace_A_6GhJ1kL8mN3pQ7rS4tU0vW5xY2zA9bC"),
                        (second_token, "StartRace_B_7HjK2mN9pQ4rS8tU5vW1xY6zA3bC0dE"),
                    ],
                )
            )
        assert sorted(response.status_code for response in starts) == [200, 409]
        current = client.get(
            f"/api/v1/doctor/cases/{case_id}", headers=doctor_auth(first_token)
        ).json()["case"]
        assert current["status"] == "in_consultation"

        def complete(token: str, key: str, assessment: str):
            return client.post(
                f"/api/v1/doctor/cases/{case_id}/complete",
                json={
                    "expectedRevision": current["revision"],
                    "finalDraft": {
                        "transcript": [],
                        "doctorNotes": "记录",
                        "assessment": assessment,
                        "plan": "计划",
                    },
                },
                headers={
                    **doctor_auth(token),
                    "Idempotency-Key": key,
                    "If-Match": strong_case_etag(case_id, current["revision"]),
                },
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            completions = list(
                pool.map(
                    lambda args: complete(*args),
                    [
                        (first_token, "CompleteRace_A_8JkL3mN0pQ5rS9tU6vW2xY7zA4bC1dE", "判断A"),
                        (second_token, "CompleteRace_B_9KmN4pQ1rS6tU0vW7xY3zA8bC5dE2fG", "判断B"),
                    ],
                )
            )
        assert sorted(response.status_code for response in completions) == [200, 409]
        winning = next(response.json()["case"] for response in completions if response.status_code == 200)
        persisted_case = app.state.context.repository.get_case(case_id)
        persisted_consultation = app.state.context.repository.get_consultation(case_id)

    assert persisted_case is not None and persisted_case.status == "completed"
    assert persisted_consultation is not None
    assert persisted_consultation.completed_at is not None
    assert persisted_consultation.assessment == winning["consultation"]["assessment"]
