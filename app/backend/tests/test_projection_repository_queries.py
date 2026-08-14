from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from gastromas_api.repository import Repository, RepositoryDataError


NOW = datetime(2026, 7, 12, 9, 0, tzinfo=UTC)


@pytest.fixture
def repository(tmp_path: Path) -> Repository:
    return Repository(tmp_path / "gastromas.sqlite3")


def _queued_job(repository: Repository, case_id: str) -> str:
    job_id = str(uuid4())
    with repository.transaction() as connection:
        connection.execute(
            """INSERT INTO analysis_jobs(
                   id, case_id, status, stage, progress, attempt_count,
                   max_attempts, claimed_by, claim_token, lease_expires_at,
                   error, created_at, updated_at
               ) VALUES (?, ?, 'queued', 'queued', 0, 0, 3, NULL, NULL,
                         NULL, NULL, ?, ?)""",
            (job_id, case_id, NOW.isoformat(), NOW.isoformat()),
        )
    return job_id


def _set_case_queue_state(
    repository: Repository,
    case_id: str,
    *,
    status: str,
    urgency: str,
    claimed_by: str | None = None,
    complaint: str = "腹痛",
    updated_at: datetime = NOW,
) -> None:
    with repository.transaction() as connection:
        job_id = str(uuid4())
        connection.execute(
            """INSERT INTO analysis_jobs(
                   id, case_id, status, stage, progress, attempt_count,
                   max_attempts, claimed_by, claim_token, lease_expires_at,
                   error, created_at, updated_at
               ) VALUES (?, ?, 'succeeded', 'succeeded', 100, 1, 3,
                         'worker-001', NULL, NULL, NULL, ?, ?)""",
            (job_id, case_id, NOW.isoformat(), NOW.isoformat()),
        )
        connection.execute(
            """UPDATE cases
               SET status = ?, analysis_status = 'succeeded', base_urgency = ?,
                   claimed_by = ?, chief_complaint = ?, current_job_id = ?,
                   updated_at = ?
               WHERE id = ?""",
            (
                status,
                urgency,
                claimed_by,
                complaint,
                job_id,
                updated_at.isoformat(),
                case_id,
            ),
        )
        connection.execute(
            """INSERT INTO analyses(case_id, job_id, result_json, created_at)
               VALUES (?, ?, '{}', ?)""",
            (case_id, job_id, NOW.isoformat()),
        )


def test_case_scoped_job_query_never_returns_another_cases_job(
    repository: Repository,
) -> None:
    first = repository.create_case(source="web")
    second = repository.create_case(source="mini")
    job_id = _queued_job(repository, first.id)

    assert repository.get_job_for_case(job_id, first.id) is not None
    assert repository.get_job_for_case(job_id, second.id) is None


def test_analysis_query_requires_both_case_and_job_scope(
    repository: Repository,
) -> None:
    first = repository.create_case(source="web")
    second = repository.create_case(source="web")
    first_job = _queued_job(repository, first.id)
    second_job = _queued_job(repository, second.id)

    with repository.transaction() as connection:
        connection.execute(
            """INSERT INTO analyses(case_id, job_id, result_json, created_at)
               VALUES (?, ?, ?, ?)""",
            (
                first.id,
                first_job,
                json.dumps({"not": "a valid analysis"}),
                NOW.isoformat(),
            ),
        )

    assert repository.get_analysis_for_job(first.id, second_job) is None
    assert repository.get_analysis_for_job(second.id, first_job) is None
    with pytest.raises(RepositoryDataError, match="CORRUPT_RECORD"):
        repository.get_analysis_for_job(first.id, first_job)


def test_filtered_doctor_queue_is_authorized_minimal_ordered_and_bounded(
    repository: Repository,
) -> None:
    doctor_id = "doctor-001"
    emergency = repository.create_case(source="web")
    priority = repository.create_case(source="web")
    mine = repository.create_case(source="web")
    other = repository.create_case(source="web")
    hidden_draft = repository.create_case(source="web")
    _set_case_queue_state(
        repository,
        emergency.id,
        status="waiting",
        urgency="emergency",
        complaint="呕血" + "甲" * 294 + "13800138000" + "乙" * 40,
        updated_at=NOW + timedelta(minutes=2),
    )
    _set_case_queue_state(
        repository,
        priority.id,
        status="needs_clinician_review",
        urgency="priority",
        updated_at=NOW,
    )
    _set_case_queue_state(
        repository,
        mine.id,
        status="completed",
        urgency="routine",
        claimed_by=doctor_id,
        updated_at=NOW + timedelta(minutes=3),
    )
    _set_case_queue_state(
        repository,
        other.id,
        status="completed",
        urgency="emergency",
        claimed_by="doctor-else",
    )

    all_rows = repository.list_case_projections_for_doctor(doctor_id, limit=2)
    priority_rows = repository.list_case_projections_for_doctor(
        doctor_id,
        status="needs_clinician_review",
        urgency="priority",
        limit=20,
    )

    assert [item.id for item in all_rows] == [emergency.id, priority.id]
    assert len(all_rows[0].chief_complaint) > 300
    assert "13800138000" in all_rows[0].chief_complaint
    assert [item.id for item in priority_rows] == [priority.id]
    assert all(
        item.id not in {other.id, hidden_draft.id}
        for item in all_rows + priority_rows
    )
    assert set(all_rows[0].model_dump()) == {
        "id",
        "status",
        "analysis_status",
        "base_urgency",
        "age",
        "sex",
        "chief_complaint",
        "claimed_by",
        "current_job_id",
        "current_job_status",
        "analysis_job_id",
        "revision",
        "updated_at",
    }

    public_rows = repository.list_cases_for_doctor(doctor_id, limit=2)
    assert [item.id for item in public_rows] == [emergency.id, priority.id]
    assert len(public_rows[0].chief_complaint) <= 300
    assert "13800138000" not in public_rows[0].chief_complaint
    assert "[手机号已隐藏]" in public_rows[0].chief_complaint
    assert set(public_rows[0].model_dump()) == {
        "id",
        "status",
        "analysis_status",
        "base_urgency",
        "age",
        "sex",
        "chief_complaint",
        "claimed_by",
        "revision",
        "updated_at",
    }


def test_doctor_queue_rejects_non_text_complaint_instead_of_coercing_or_slicing(
    repository: Repository,
) -> None:
    case = repository.create_case(source="web")
    _set_case_queue_state(
        repository,
        case.id,
        status="waiting",
        urgency="routine",
    )
    with repository.transaction() as connection:
        connection.execute(
            "UPDATE cases SET chief_complaint = ? WHERE id = ?",
            (sqlite3.Binary(b"not-text"), case.id),
        )

    with pytest.raises(RepositoryDataError, match="CORRUPT_RECORD"):
        repository.list_cases_for_doctor("doctor-001")


def test_doctor_queue_rejects_complaint_beyond_validated_full_length(
    repository: Repository,
) -> None:
    case = repository.create_case(source="web")
    _set_case_queue_state(
        repository,
        case.id,
        status="waiting",
        urgency="routine",
        complaint="甲" * 501,
    )

    with pytest.raises(RepositoryDataError, match="CORRUPT_RECORD"):
        repository.list_cases_for_doctor("doctor-001")


@pytest.mark.parametrize(
    ("status", "urgency", "limit"),
    [
        ("draft", None, 20),
        (None, "critical", 20),
        (None, None, 0),
        (None, None, 501),
        (None, None, True),
    ],
)
def test_doctor_queue_rejects_unbounded_or_non_literal_filters(
    repository: Repository,
    status: object,
    urgency: object,
    limit: object,
) -> None:
    with pytest.raises(RepositoryDataError, match="QUERY_FILTER_INVALID"):
        repository.list_case_projections_for_doctor(
            "doctor-001",
            status=status,  # type: ignore[arg-type]
            urgency=urgency,  # type: ignore[arg-type]
            limit=limit,  # type: ignore[arg-type]
        )


def test_revision_query_returns_only_requested_case_in_chronological_bounded_order(
    repository: Repository,
) -> None:
    case = repository.create_case(source="web")
    other = repository.create_case(source="web")
    with repository.transaction() as connection:
        for index in range(4):
            case_id = other.id if index == 3 else case.id
            connection.execute(
                """INSERT INTO revisions(
                       id, case_id, field, previous_json, next_json,
                       reason, actor, created_at
                   ) VALUES (?, ?, 'assessment', ?, ?, ?, ?, ?)""",
                (
                    str(uuid4()),
                    case_id,
                    json.dumps(f"旧值{index}", ensure_ascii=False),
                    json.dumps(f"新值{index}", ensure_ascii=False),
                    f"原因{index}",
                    "doctor-001",
                    (NOW + timedelta(minutes=index)).isoformat(),
                ),
            )

    revisions = repository.list_revisions(case.id, limit=2)

    assert [item.next_value for item in revisions] == ["新值1", "新值2"]
    assert all(item.case_id == case.id for item in revisions)
    with pytest.raises(RepositoryDataError, match="QUERY_FILTER_INVALID"):
        repository.list_revisions(case.id, limit=0)


def test_read_snapshot_begins_query_only_transaction_and_always_closes(
    repository: Repository,
) -> None:
    captured: sqlite3.Connection | None = None

    with repository.read_snapshot() as connection:
        captured = connection
        assert connection.in_transaction is True
        assert connection.execute("PRAGMA query_only").fetchone()[0] == 1
        with pytest.raises(sqlite3.OperationalError):
            connection.execute(
                "INSERT INTO schema_migrations(version, applied_at) VALUES (99, ?)",
                (NOW.isoformat(),),
            )

    assert captured is not None
    with pytest.raises(sqlite3.ProgrammingError):
        captured.execute("SELECT 1")


def test_read_snapshot_closes_after_exception(repository: Repository) -> None:
    captured: sqlite3.Connection | None = None

    with pytest.raises(RuntimeError, match="stop"):
        with repository.read_snapshot() as connection:
            captured = connection
            raise RuntimeError("stop")

    assert captured is not None
    with pytest.raises(sqlite3.ProgrammingError):
        captured.execute("SELECT 1")
