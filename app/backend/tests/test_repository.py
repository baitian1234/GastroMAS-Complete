from __future__ import annotations

import json
import os
import sqlite3
import stat
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from gastromas_api.repository import JobRecord, Repository, RepositoryDataError


EXPECTED_TABLES = {
    "schema_migrations",
    "cases",
    "answers",
    "analysis_jobs",
    "analyses",
    "consultations",
    "revisions",
    "feedback",
    "idempotency_records",
    "audit_events",
    "patient_sessions",
    "doctor_sessions",
    "accounts",
    "patient_profiles",
    "doctor_profiles",
    "account_sessions",
    "case_ownership",
    "case_assignments",
    "case_present_illness",
    "critical_assessments",
    "clarification_exchanges",
    "patient_appointments",
}


def test_repository_initializes_secure_wal_database_and_idempotent_schema(
    tmp_path: Path,
) -> None:
    database = tmp_path / "gastromas.sqlite3"
    repository = Repository(database)
    Repository(database)

    with repository.connect() as connection:
        journal_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
        foreign_keys = connection.execute("PRAGMA foreign_keys").fetchone()[0]
        busy_timeout = connection.execute("PRAGMA busy_timeout").fetchone()[0]
        user_version = connection.execute("PRAGMA user_version").fetchone()[0]
        table_names = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        migrations = connection.execute(
            "SELECT version FROM schema_migrations ORDER BY version"
        ).fetchall()

    assert repository.path == database
    assert journal_mode.lower() == "wal"
    assert foreign_keys == 1
    assert busy_timeout >= 1000
    assert user_version == 6
    assert EXPECTED_TABLES <= table_names
    assert [row[0] for row in migrations] == [1, 2, 3, 4, 5, 6]
    assert stat.S_IMODE(database.stat().st_mode) == 0o600


def test_each_connect_returns_an_independent_configured_connection(
    tmp_path: Path,
) -> None:
    repository = Repository(tmp_path / "gastromas.sqlite3")
    first = repository.connect()
    second = repository.connect()
    try:
        assert first is not second
        assert first.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert second.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    finally:
        first.close()
        second.close()


def test_transaction_rolls_back_every_write_on_exception(tmp_path: Path) -> None:
    repository = Repository(tmp_path / "gastromas.sqlite3")

    with pytest.raises(RuntimeError, match="synthetic failure"):
        with repository.transaction() as connection:
            connection.execute(
                "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                (99, "2026-07-12T00:00:00+00:00"),
            )
            raise RuntimeError("synthetic failure")

    with repository.connect() as connection:
        row = connection.execute(
            "SELECT version FROM schema_migrations WHERE version = ?", (99,)
        ).fetchone()
    assert row is None


def test_database_symlink_is_rejected(tmp_path: Path) -> None:
    target = tmp_path / "target.sqlite3"
    sqlite3.connect(target).close()
    symlink = tmp_path / "database.sqlite3"
    symlink.symlink_to(target)

    with pytest.raises(RepositoryDataError, match="DATABASE_PATH_UNSAFE"):
        Repository(symlink)


def test_foreign_key_constraints_are_enforced(tmp_path: Path) -> None:
    repository = Repository(tmp_path / "gastromas.sqlite3")

    with pytest.raises(sqlite3.IntegrityError):
        with repository.transaction() as connection:
            connection.execute(
                """
                INSERT INTO answers(case_id, question_id, value_json, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (
                    "00000000-0000-4000-8000-000000000000",
                    "chief_complaint",
                    json.dumps("腹痛", ensure_ascii=False),
                    "2026-07-12T00:00:00+00:00",
                ),
            )


def test_existing_database_permissions_are_restricted_on_reopen(tmp_path: Path) -> None:
    database = tmp_path / "gastromas.sqlite3"
    Repository(database)
    os.chmod(database, 0o666)

    Repository(database)

    assert stat.S_IMODE(database.stat().st_mode) == 0o600


def test_connect_tolerates_a_wal_sidecar_disappearing_during_mode_hardening(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = Repository(tmp_path / "gastromas.sqlite3")
    keeper = repository.connect()
    keeper.execute("BEGIN IMMEDIATE")
    keeper.execute("CREATE TABLE IF NOT EXISTS sidecar_race_probe(value TEXT)")
    wal = Path(f"{repository.path}-wal")
    assert wal.exists()
    original_open = os.open
    simulated_disappearance = False

    def race_open(
        path: os.PathLike[str] | str,
        flags: int,
        mode: int = 0o777,
    ) -> int:
        nonlocal simulated_disappearance
        if Path(path) == wal and not simulated_disappearance:
            simulated_disappearance = True
            raise FileNotFoundError(path)
        return original_open(path, flags, mode)

    monkeypatch.setattr(os, "open", race_open)
    try:
        connection = repository.connect()
        connection.close()
    finally:
        keeper.rollback()
        keeper.close()

    assert simulated_disappearance


@pytest.mark.parametrize("kind", ["symlink", "directory"])
def test_sidecar_permission_hardening_rejects_path_substitution(
    kind: str,
    tmp_path: Path,
) -> None:
    repository = Repository(tmp_path / "gastromas.sqlite3")
    sidecar = Path(f"{repository.path}-wal")
    target = tmp_path / "outside-target"
    if kind == "symlink":
        target.write_text("do not change", encoding="utf-8")
        os.chmod(target, 0o644)
        sidecar.symlink_to(target)
    else:
        sidecar.mkdir()

    with pytest.raises(RepositoryDataError, match="DATABASE_PATH_UNSAFE"):
        repository._secure_file_modes()

    if kind == "symlink":
        assert target.read_text(encoding="utf-8") == "do not change"
        assert stat.S_IMODE(target.stat().st_mode) == 0o644


def test_missing_main_database_fails_closed_during_mode_hardening(
    tmp_path: Path,
) -> None:
    repository = Repository(tmp_path / "gastromas.sqlite3")
    repository.path.unlink()

    with pytest.raises(RepositoryDataError, match="DATABASE_PATH_UNSAFE"):
        repository._secure_file_modes()


def test_connect_closes_new_connection_when_mode_hardening_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = Repository(tmp_path / "gastromas.sqlite3")

    class OpenConnection:
        row_factory: object = None
        closed = False

        def execute(self, _statement: str) -> None:
            return None

        def close(self) -> None:
            self.closed = True

    connection = OpenConnection()
    monkeypatch.setattr(sqlite3, "connect", lambda *_args, **_kwargs: connection)

    def fail_hardening() -> None:
        raise RepositoryDataError("DATABASE_PATH_UNSAFE")

    monkeypatch.setattr(repository, "_secure_file_modes", fail_hardening)

    with pytest.raises(RepositoryDataError, match="DATABASE_PATH_UNSAFE"):
        repository.connect()

    assert connection.closed is True


def test_corrupt_answer_json_fails_closed(tmp_path: Path) -> None:
    repository = Repository(tmp_path / "gastromas.sqlite3")
    case_id = repository.create_case(source="web").id
    with repository.transaction() as connection:
        connection.execute(
            """
            INSERT INTO answers(case_id, question_id, value_json, updated_at)
            VALUES (?, ?, ?, ?)
            """,
            (case_id, "chief_complaint", "{not-json", "2026-07-12T00:00:00+00:00"),
        )

    with pytest.raises(RepositoryDataError, match="CORRUPT_RECORD"):
        repository.get_answers(case_id)


def test_repository_reopen_preserves_strict_case_record(tmp_path: Path) -> None:
    database = tmp_path / "gastromas.sqlite3"
    created = Repository(database).create_case(source="mini")

    reopened = Repository(database).get_case(created.id)

    assert reopened == created
    assert reopened.model_config.get("extra") == "forbid"


def test_corrupt_job_state_fails_closed(tmp_path: Path) -> None:
    repository = Repository(tmp_path / "gastromas.sqlite3")
    case = repository.create_case(source="web")
    now = "2026-07-12T00:00:00+00:00"
    job_id = str(uuid4())
    with repository.transaction() as connection:
        connection.execute(
            """INSERT INTO analysis_jobs(
                id, case_id, status, stage, progress, attempt_count,
                max_attempts, claimed_by, error, created_at, updated_at
            ) VALUES (?, ?, 'queued', 'failed', 0, 0, 3, NULL, NULL, ?, ?)""",
            (job_id, case.id, now, now),
        )

    with pytest.raises(RepositoryDataError, match="CORRUPT_RECORD"):
        repository.get_job(job_id)


def test_job_record_rejects_attempt_count_above_maximum() -> None:
    now = datetime.now(UTC)
    payload = {
        "id": str(uuid4()),
        "case_id": str(uuid4()),
        "status": "failed",
        "stage": "failed",
        "progress": 0,
        "attempt_count": 4,
        "max_attempts": 3,
        "claimed_by": "worker-1",
        "claim_token": None,
        "lease_expires_at": None,
        "error": "ANALYSIS_FAILED",
        "created_at": now,
        "updated_at": now,
    }

    with pytest.raises(Exception):
        JobRecord.model_validate(payload)

    valid_terminal = JobRecord.model_validate({**payload, "attempt_count": 3})
    assert valid_terminal.status == "failed"
