from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from gastromas_api.repository import (
    SCHEMA_VERSION,
    DoctorSessionRecord,
    PatientSessionRecord,
    Repository,
    RepositoryDataError,
    _SCHEMA_V1_SQL,
    _SCHEMA_V2,
)


STAMP = "2026-07-12T00:00:00+00:00"
TOKEN_A = "a" * 64
TOKEN_B = "b" * 64
CSRF_A = "c" * 64
CSRF_B = "d" * 64


def create_exact_v2_database(path: Path) -> None:
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute(
        """CREATE TABLE schema_migrations (
            version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL
        )"""
    )
    for statement in _SCHEMA_V2:
        connection.execute(statement)
    connection.executemany(
        "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
        ((1, STAMP), (2, STAMP)),
    )
    connection.execute("PRAGMA user_version = 2")
    connection.commit()
    connection.close()


def create_exact_v1_database(path: Path) -> None:
    connection = sqlite3.connect(path)
    connection.executescript(_SCHEMA_V1_SQL)
    connection.execute(
        "INSERT INTO schema_migrations(version, applied_at) VALUES (1, ?)",
        (STAMP,),
    )
    connection.execute("PRAGMA user_version = 1")
    connection.commit()
    connection.close()


def database_snapshot(path: Path) -> tuple[tuple[str, ...], int]:
    connection = sqlite3.connect(path)
    try:
        return (
            tuple(connection.iterdump()),
            connection.execute("PRAGMA user_version").fetchone()[0],
        )
    finally:
        connection.close()


def schema_signature(path: Path) -> tuple[object, ...]:
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        contract = Repository._schema_contract(connection)
        indexes = tuple(
            sorted(
                (
                    str(row[0]),
                    str(row[1]),
                    str(row[2] or ""),
                )
                for row in connection.execute(
                    """SELECT name, tbl_name, sql FROM sqlite_master
                       WHERE type = 'index' AND sql IS NOT NULL"""
                )
            )
        )
        return contract, indexes
    finally:
        connection.close()


def table_columns(connection: sqlite3.Connection, table: str) -> tuple[str, ...]:
    return tuple(row[1] for row in connection.execute(f"PRAGMA table_info({table})"))


def table_contract(
    connection: sqlite3.Connection,
    table: str,
) -> tuple[tuple[object, ...], ...]:
    return tuple(
        (row[1], row[2].upper(), row[3], row[4], row[5])
        for row in connection.execute(f"PRAGMA table_info({table})")
    )


def explicit_indexes(
    connection: sqlite3.Connection,
    table: str,
) -> dict[str, tuple[bool, tuple[str, ...]]]:
    result: dict[str, tuple[bool, tuple[str, ...]]] = {}
    for row in connection.execute(f"PRAGMA index_list({table})"):
        if row[3] != "c":
            continue
        result[row[1]] = (
            bool(row[2]),
            tuple(
                info[2]
                for info in connection.execute(f"PRAGMA index_info({row[1]})")
            ),
        )
    return result


def test_fresh_v6_has_exact_session_tables_indexes_and_versions(tmp_path: Path) -> None:
    repository = Repository(tmp_path / "fresh.sqlite3")

    with repository.connect() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 6
        assert [
            row[0]
            for row in connection.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            )
        ] == [1, 2, 3, 4, 5, 6]
        assert table_columns(connection, "patient_sessions") == (
            "id",
            "case_id",
            "token_hash",
            "csrf_hash",
            "channel",
            "expires_at",
            "revoked_at",
            "created_at",
            "last_seen_at",
        )
        assert table_columns(connection, "doctor_sessions") == (
            "id",
            "doctor_id",
            "display_name",
            "token_hash",
            "csrf_hash",
            "channel",
            "expires_at",
            "revoked_at",
            "created_at",
            "last_seen_at",
        )
        assert table_contract(connection, "patient_sessions") == (
            ("id", "TEXT", 0, None, 1),
            ("case_id", "TEXT", 1, None, 0),
            ("token_hash", "TEXT", 1, None, 0),
            ("csrf_hash", "TEXT", 0, None, 0),
            ("channel", "TEXT", 1, None, 0),
            ("expires_at", "TEXT", 1, None, 0),
            ("revoked_at", "TEXT", 0, None, 0),
            ("created_at", "TEXT", 1, None, 0),
            ("last_seen_at", "TEXT", 1, None, 0),
        )
        assert table_contract(connection, "doctor_sessions") == (
            ("id", "TEXT", 0, None, 1),
            ("doctor_id", "TEXT", 1, None, 0),
            ("display_name", "TEXT", 1, None, 0),
            ("token_hash", "TEXT", 1, None, 0),
            ("csrf_hash", "TEXT", 0, None, 0),
            ("channel", "TEXT", 1, None, 0),
            ("expires_at", "TEXT", 1, None, 0),
            ("revoked_at", "TEXT", 0, None, 0),
            ("created_at", "TEXT", 1, None, 0),
            ("last_seen_at", "TEXT", 1, None, 0),
        )
        assert explicit_indexes(connection, "patient_sessions") == {
            "idx_patient_sessions_token_hash": (True, ("token_hash",)),
            "idx_patient_sessions_case": (False, ("case_id", "expires_at")),
            "idx_patient_sessions_lifecycle": (
                False,
                ("expires_at", "revoked_at"),
            ),
        }
        assert explicit_indexes(connection, "doctor_sessions") == {
            "idx_doctor_sessions_token_hash": (True, ("token_hash",)),
            "idx_doctor_sessions_doctor": (False, ("doctor_id", "expires_at")),
            "idx_doctor_sessions_lifecycle": (
                False,
                ("expires_at", "revoked_at"),
            ),
        }
        foreign_keys = connection.execute(
            "PRAGMA foreign_key_list(patient_sessions)"
        ).fetchall()
        assert [tuple(row[2:7]) for row in foreign_keys] == [
            ("cases", "case_id", "id", "NO ACTION", "CASCADE")
        ]

    assert SCHEMA_VERSION == 6


def test_exact_v2_migration_matches_fresh_v6_schema(tmp_path: Path) -> None:
    fresh_path = tmp_path / "fresh.sqlite3"
    migrated_path = tmp_path / "migrated.sqlite3"
    Repository(fresh_path)
    create_exact_v2_database(migrated_path)

    Repository(migrated_path)

    assert schema_signature(migrated_path) == schema_signature(fresh_path)


@pytest.mark.parametrize("source_version", [1, 2])
def test_migrated_metadata_is_exact_and_reopen_is_idempotent(
    tmp_path: Path,
    source_version: int,
) -> None:
    path = tmp_path / f"reopen-v{source_version}.sqlite3"
    if source_version == 1:
        create_exact_v1_database(path)
    else:
        create_exact_v2_database(path)

    repository = Repository(path)
    with repository.connect() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 6
        assert [
            row[0]
            for row in connection.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            )
        ] == [1, 2, 3, 4, 5, 6]
    migrated_snapshot = database_snapshot(path)

    Repository(path)

    assert database_snapshot(path) == migrated_snapshot


def test_v2_to_v3_failure_rolls_back_every_session_schema_change(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "rollback.sqlite3"
    create_exact_v2_database(path)

    def failing_migration(connection: sqlite3.Connection) -> None:
        connection.execute("CREATE TABLE patient_sessions(sentinel TEXT)")
        raise RepositoryDataError("SYNTHETIC_MIGRATION_FAILURE")

    monkeypatch.setattr(
        Repository,
        "_migrate_v2_to_v3",
        staticmethod(failing_migration),
        raising=False,
    )

    with pytest.raises(RepositoryDataError, match="DATABASE_CORRUPT"):
        Repository(path)

    connection = sqlite3.connect(path)
    try:
        assert [
            row[0]
            for row in connection.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            )
        ] == [1, 2]
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2
        assert connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'patient_sessions'"
        ).fetchone() is None
    finally:
        connection.close()


@pytest.mark.parametrize(
    ("schema_version", "metadata_version"),
    [
        (1, 2),
        (2, 1),
        (2, 3),
        (3, 2),
    ],
)
def test_schema_and_user_version_mismatch_fails_closed_without_mutation(
    tmp_path: Path,
    schema_version: int,
    metadata_version: int,
) -> None:
    path = tmp_path / f"mismatch-{schema_version}-{metadata_version}.sqlite3"
    if schema_version == 1:
        create_exact_v1_database(path)
    elif schema_version == 2:
        create_exact_v2_database(path)
    else:
        Repository(path)
    connection = sqlite3.connect(path)
    connection.execute(f"PRAGMA user_version = {metadata_version}")
    connection.commit()
    connection.close()
    before = database_snapshot(path)

    with pytest.raises(RepositoryDataError, match="DATABASE_CORRUPT"):
        Repository(path)

    assert database_snapshot(path) == before


def test_future_user_version_is_not_silently_downgraded_or_mutated(
    tmp_path: Path,
) -> None:
    path = tmp_path / "future-user-version.sqlite3"
    create_exact_v2_database(path)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA user_version = 99")
    connection.commit()
    connection.close()
    before = database_snapshot(path)

    with pytest.raises(
        RepositoryDataError,
        match="DATABASE_SCHEMA_UNSUPPORTED",
    ):
        Repository(path)

    assert database_snapshot(path) == before


def test_future_migration_version_is_not_downgraded_or_mutated(
    tmp_path: Path,
) -> None:
    path = tmp_path / "future-migration-version.sqlite3"
    Repository(path)
    connection = sqlite3.connect(path)
    connection.execute(
        "INSERT INTO schema_migrations(version, applied_at) VALUES (7, ?)",
        (STAMP,),
    )
    connection.execute("PRAGMA user_version = 7")
    connection.commit()
    connection.close()
    before = database_snapshot(path)

    with pytest.raises(
        RepositoryDataError,
        match="DATABASE_SCHEMA_UNSUPPORTED",
    ):
        Repository(path)

    assert database_snapshot(path) == before


def test_session_records_are_strict_and_enforce_channel_time_invariants() -> None:
    created = datetime(2026, 7, 12, tzinfo=UTC)
    base = {
        "id": "11111111-1111-4111-8111-111111111111",
        "case_id": "22222222-2222-4222-8222-222222222222",
        "token_hash": TOKEN_A,
        "csrf_hash": CSRF_A,
        "channel": "web",
        "expires_at": created + timedelta(hours=1),
        "revoked_at": None,
        "created_at": created,
        "last_seen_at": created,
    }
    assert PatientSessionRecord.model_validate(base).channel == "web"

    with pytest.raises(ValidationError):
        PatientSessionRecord.model_validate({**base, "raw_token": "secret"})
    with pytest.raises(ValidationError):
        PatientSessionRecord.model_validate(
            {**base, "token_hash": f" {TOKEN_A} "}
        )
    with pytest.raises(ValidationError):
        PatientSessionRecord.model_validate(
            {**base, "csrf_hash": f"{CSRF_A}0"}
        )
    with pytest.raises(ValidationError):
        PatientSessionRecord.model_validate(
            {**base, "channel": "mini", "csrf_hash": CSRF_A}
        )
    with pytest.raises(ValidationError):
        PatientSessionRecord.model_validate(
            {**base, "expires_at": created - timedelta(seconds=1)}
        )

    doctor = DoctorSessionRecord.model_validate(
        {
            key: value
            for key, value in base.items()
            if key != "case_id"
        }
        | {"doctor_id": "doctor-primary", "display_name": "接诊医生"}
    )
    assert doctor.doctor_id == "doctor-primary"


def test_patient_and_doctor_session_repository_lifecycle(tmp_path: Path) -> None:
    repository = Repository(tmp_path / "sessions.sqlite3")
    case = repository.create_case(source="web")
    created = datetime(2026, 7, 12, tzinfo=UTC)
    expires = created + timedelta(hours=1)

    patient = repository.create_patient_session(
        case_id=case.id,
        token_hash=TOKEN_A,
        csrf_hash=CSRF_A,
        channel="web",
        expires_at=expires,
        created_at=created,
    )
    doctor = repository.create_doctor_session(
        doctor_id="doctor-primary",
        display_name="接诊医生",
        token_hash=TOKEN_B,
        csrf_hash=None,
        channel="mini",
        expires_at=expires,
        created_at=created,
    )

    assert repository.get_patient_session(patient.id) == patient
    assert repository.find_patient_session_by_token_hash(TOKEN_A) == patient
    assert repository.get_doctor_session(doctor.id) == doctor
    assert repository.find_doctor_session_by_token_hash(TOKEN_B) == doctor

    seen = created + timedelta(minutes=5)
    patient = repository.touch_patient_session(patient.id, seen_at=seen)
    doctor = repository.touch_doctor_session(doctor.id, seen_at=seen)
    assert patient is not None and patient.last_seen_at == seen
    assert doctor is not None and doctor.last_seen_at == seen

    revoked = created + timedelta(minutes=10)
    patient = repository.revoke_patient_session(patient.id, revoked_at=revoked)
    doctor = repository.revoke_doctor_session(doctor.id, revoked_at=revoked)
    assert patient is not None and patient.revoked_at == revoked
    assert doctor is not None and doctor.revoked_at == revoked
    assert repository.touch_patient_session(patient.id, seen_at=revoked) is None
    assert repository.touch_doctor_session(doctor.id, seen_at=revoked) is None

    assert repository.purge_sessions(as_of=revoked) == 2
    assert repository.get_patient_session(patient.id) is None
    assert repository.get_doctor_session(doctor.id) is None


def test_session_creation_participates_in_caller_transaction_rollback(
    tmp_path: Path,
) -> None:
    repository = Repository(tmp_path / "session-rollback.sqlite3")
    case = repository.create_case(source="web")
    created = datetime(2026, 7, 12, tzinfo=UTC)

    with pytest.raises(RuntimeError, match="synthetic rollback"):
        with repository.transaction() as connection:
            repository.create_patient_session(
                case_id=case.id,
                token_hash=TOKEN_A,
                csrf_hash=CSRF_A,
                channel="web",
                expires_at=created + timedelta(hours=1),
                created_at=created,
                connection=connection,
            )
            raise RuntimeError("synthetic rollback")

    assert repository.find_patient_session_by_token_hash(TOKEN_A) is None


def test_purge_keeps_live_unrevoked_sessions_and_removes_expired_ones(
    tmp_path: Path,
) -> None:
    repository = Repository(tmp_path / "purge.sqlite3")
    case = repository.create_case(source="mini")
    created = datetime(2026, 7, 12, tzinfo=UTC)
    expired = repository.create_patient_session(
        case_id=case.id,
        token_hash=TOKEN_A,
        csrf_hash=None,
        channel="mini",
        expires_at=created + timedelta(minutes=1),
        created_at=created,
    )
    live = repository.create_patient_session(
        case_id=case.id,
        token_hash=TOKEN_B,
        csrf_hash=None,
        channel="mini",
        expires_at=created + timedelta(hours=2),
        created_at=created,
    )

    assert repository.purge_sessions(as_of=created + timedelta(hours=1)) == 1
    assert repository.get_patient_session(expired.id) is None
    assert repository.get_patient_session(live.id) == live


@pytest.mark.parametrize("corrupt_hash", ["raw-secret", f" {TOKEN_A} "])
def test_corrupt_persisted_session_fails_closed(
    tmp_path: Path,
    corrupt_hash: str,
) -> None:
    repository = Repository(tmp_path / "corrupt.sqlite3")
    case = repository.create_case(source="web")
    created = datetime(2026, 7, 12, tzinfo=UTC)
    session = repository.create_patient_session(
        case_id=case.id,
        token_hash=TOKEN_A,
        csrf_hash=CSRF_A,
        channel="web",
        expires_at=created + timedelta(hours=1),
        created_at=created,
    )
    with repository.transaction() as connection:
        connection.execute(
            "UPDATE patient_sessions SET token_hash = ? WHERE id = ?",
            (corrupt_hash, session.id),
        )

    with pytest.raises(RepositoryDataError, match="CORRUPT_RECORD"):
        repository.get_patient_session(session.id)
