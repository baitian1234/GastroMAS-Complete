from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

import gastromas_api.repository as repository_module
from gastromas_api.repository import Repository, RepositoryStateError
from gastromas_api.service import CaseService
from test_case_service import analysis_fixture


VALID_ANSWERS = {
    "chief_complaint": "合成腹痛",
    "duration": "d1_3",
    "red_flags": ["none"],
    "medication": "none",
    "age": 42,
    "sex": "unknown",
}


def submitted(service: CaseService, suffix: str = "001"):
    case = service.create_case("web", f"create-lease-{suffix}")
    saved = service.save_answers(case.id, VALID_ANSWERS, case.revision)
    return service.submit(
        case.id,
        f"submit-lease-{suffix}",
        expected_revision=saved.revision,
    )


def test_claim_creates_uuid_token_lease_and_current_job(tmp_path: Path) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    result = submitted(service)

    claimed = service.repository.claim_next_job("worker-a", lease_seconds=30)

    assert claimed is not None
    assert UUID(claimed.claim_token or "").version == 4
    assert claimed.lease_expires_at is not None
    assert claimed.lease_expires_at > datetime.now(UTC)
    assert service.get_case(result.case.id).current_job_id == claimed.id


def test_progress_requires_matching_worker_and_claim_token(tmp_path: Path) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    submitted(service)
    claimed = service.repository.claim_next_job("worker-a", lease_seconds=30)
    assert claimed is not None and claimed.claim_token is not None

    for worker_id, token in (
        ("worker-b", claimed.claim_token),
        ("worker-a", "00000000-0000-4000-8000-000000000000"),
    ):
        with pytest.raises(RepositoryStateError, match="WORKER_LEASE_INVALID") as exc_info:
            service.repository.update_job_progress(
                claimed.id,
                "retrieving",
                10,
                worker_id=worker_id,
                claim_token=token,
            )
        assert exc_info.value.__cause__ is None
        assert exc_info.value.__context__ is None


def test_renew_and_finish_require_live_owner_and_finalizing_stage(tmp_path: Path) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    result = submitted(service)
    claimed = service.repository.claim_next_job("worker-a", lease_seconds=30)
    assert claimed is not None and claimed.claim_token is not None
    renewed = service.repository.renew_job_lease(
        claimed.id,
        worker_id="worker-a",
        claim_token=claimed.claim_token,
        lease_seconds=60,
    )
    assert renewed.lease_expires_at > claimed.lease_expires_at

    with pytest.raises(RepositoryStateError, match="INVALID_STATE_TRANSITION"):
        service.repository.finish_job(
            claimed.id,
            analysis_fixture(result.case.id),
            worker_id="worker-a",
            claim_token=claimed.claim_token,
        )

    service.repository.update_job_progress(
        claimed.id,
        "finalizing",
        95,
        worker_id="worker-a",
        claim_token=claimed.claim_token,
    )
    completed = service.repository.finish_job(
        claimed.id,
        analysis_fixture(result.case.id),
        worker_id="worker-a",
        claim_token=claimed.claim_token,
    )
    assert completed.status == "waiting"


def test_recovery_waits_for_expiry_and_old_attempt_token_never_revives(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    result = submitted(service)
    clock = [result.case.updated_at + timedelta(seconds=1)]
    monkeypatch.setattr(repository_module, "_now", lambda: clock[0])
    first = service.repository.claim_next_job("worker-a", lease_seconds=10)
    assert first is not None and first.claim_token is not None

    clock[0] += timedelta(seconds=9)
    assert service.repository.recover_running_jobs(max_attempts=3) == 0
    clock[0] += timedelta(seconds=2)
    with pytest.raises(RepositoryStateError, match="WORKER_LEASE_EXPIRED"):
        service.repository.update_job_progress(
            first.id,
            "retrieving",
            10,
            worker_id="worker-a",
            claim_token=first.claim_token,
        )
    assert service.repository.recover_running_jobs(max_attempts=3) == 1
    second = service.repository.claim_next_job("worker-b", lease_seconds=10)
    assert second is not None and second.claim_token != first.claim_token

    with pytest.raises(RepositoryStateError, match="WORKER_LEASE_INVALID"):
        service.repository.update_job_progress(
            first.id,
            "retrieving",
            10,
            worker_id="worker-a",
            claim_token=first.claim_token,
        )


def test_expired_final_attempt_fails_only_current_job(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    result = submitted(service)
    with service.repository.transaction() as connection:
        connection.execute(
            "UPDATE analysis_jobs SET max_attempts = 1 WHERE id = ?",
            (result.job.id,),
        )
    clock = [result.case.updated_at + timedelta(seconds=1)]
    monkeypatch.setattr(repository_module, "_now", lambda: clock[0])
    claimed = service.repository.claim_next_job("worker-a", lease_seconds=10)
    assert claimed is not None
    clock[0] += timedelta(seconds=11)

    assert service.repository.recover_running_jobs(max_attempts=3) == 1
    assert service.repository.get_job(claimed.id).status == "failed"
    case = service.get_case(result.case.id)
    assert case.status == "analysis_failed"
    assert case.current_job_id == claimed.id


def test_claim_defensively_skips_queued_job_at_attempt_limit(tmp_path: Path) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    result = submitted(service)
    with service.repository.transaction() as connection:
        connection.execute(
            """UPDATE analysis_jobs SET attempt_count = max_attempts
               WHERE id = ?""",
            (result.job.id,),
        )

    assert service.repository.claim_next_job("worker-a", lease_seconds=30) is None


def test_fail_and_retry_replace_current_job_and_reject_old_token(tmp_path: Path) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    result = submitted(service)
    first = service.repository.claim_next_job("worker-a", lease_seconds=30)
    assert first is not None and first.claim_token is not None
    failed = service.repository.fail_job(
        first.id,
        "MODEL_PROVIDER_UNAVAILABLE",
        worker_id="worker-a",
        claim_token=first.claim_token,
    )
    retried = service.retry_analysis(
        failed.id,
        "retry-lease-001",
        expected_revision=failed.revision,
    )
    assert retried.case.current_job_id == retried.job.id
    assert retried.job.id != first.id

    with pytest.raises(RepositoryStateError, match="WORKER_LEASE_INVALID"):
        service.repository.fail_job(
            first.id,
            "ANALYSIS_FAILED",
            worker_id="worker-a",
            claim_token=first.claim_token,
        )
    assert service.get_case(result.case.id).current_job_id == retried.job.id


def test_case_mutations_emit_revision_and_state_cas_predicates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = Repository(tmp_path / "db.sqlite3")
    traces: list[str] = []
    original_connect = repository.connect

    def traced_connect():
        connection = original_connect()
        connection.set_trace_callback(traces.append)
        return connection

    monkeypatch.setattr(repository, "connect", traced_connect)
    service = CaseService(repository)
    case = service.create_case("web", "create-cas-0001")
    service.save_answers(case.id, VALID_ANSWERS, case.revision)

    updates = [" ".join(sql.lower().split()) for sql in traces if sql.lstrip().lower().startswith("update cases")]
    assert any("revision = 0" in sql and "status = 'draft'" in sql for sql in updates)


def test_consultation_write_uses_doctor_version_and_uncompleted_cas(
    tmp_path: Path,
) -> None:
    source = Path(__file__).parents[1] / "gastromas_api" / "service.py"
    text = source.read_text(encoding="utf-8")
    normalized = " ".join(text.lower().split())

    assert "completed_at is null" in normalized
    assert "version = ?" in normalized
    assert "doctor_id = ?" in normalized
