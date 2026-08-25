from __future__ import annotations

import os
import sqlite3
import stat
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import ValidationError

from gastromas_api.repository import (
    Repository,
    RepositoryDataError,
    _SCHEMA_V1_SQL,
    _SCHEMA_V2,
    _SCHEMA_V3,
    _SCHEMA_V4,
    _SCHEMA_V5,
)


STAMP = "2026-08-25T00:00:00+00:00"
LEGACY_CASE_ID = "00000000-0000-4000-8000-000000000001"


def _create_exact_legacy_database(path: Path, version: int) -> None:
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    if version == 1:
        connection.executescript(_SCHEMA_V1_SQL)
    else:
        connection.execute(
            "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        schema = {2: _SCHEMA_V2, 3: _SCHEMA_V3, 4: _SCHEMA_V4, 5: _SCHEMA_V5}[version]
        for statement in schema:
            connection.execute(statement)
    case_columns = (
        "id, source, status, analysis_status, base_urgency, age, sex, "
        "chief_complaint, raw_case_text, redacted_case_text, redaction_count, "
        "claimed_by, revision, created_at, updated_at"
    )
    connection.execute(
        f"INSERT INTO cases({case_columns}) VALUES (?, 'web', 'draft', "
        "'not_started', 'routine', NULL, '未知', '迁移保留主诉', '', '', 0, "
        "NULL, 0, ?, ?)",
        (LEGACY_CASE_ID, STAMP, STAMP),
    )
    connection.executemany(
        "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
        tuple((item, STAMP) for item in range(1, version + 1)),
    )
    connection.execute(f"PRAGMA user_version = {version}")
    connection.commit()
    connection.close()
    os.chmod(path, 0o666)


@pytest.mark.parametrize("source_version", [1, 2, 3, 4, 5])
def test_v1_through_v5_migrate_to_v6_without_losing_existing_case(
    source_version: int,
    tmp_path: Path,
) -> None:
    database = tmp_path / f"legacy-v{source_version}.sqlite3"
    _create_exact_legacy_database(database, source_version)

    repository = Repository(database)

    assert repository.get_case(LEGACY_CASE_ID) is not None
    with repository.connect() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 6
        assert [
            row[0]
            for row in connection.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            )
        ] == [1, 2, 3, 4, 5, 6]
        assert connection.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert connection.execute("PRAGMA foreign_key_check").fetchone() is None
        assert connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'patient_appointments'"
        ).fetchone() is not None
    assert stat.S_IMODE(database.stat().st_mode) == 0o600


def test_v6_patient_appointments_has_exact_columns_foreign_keys_and_uniques(
    tmp_path: Path,
) -> None:
    repository = Repository(tmp_path / "schema.sqlite3")

    with repository.connect() as connection:
        columns = tuple(
            (row[1], row[2].upper(), row[3], row[4], row[5])
            for row in connection.execute("PRAGMA table_info(patient_appointments)")
        )
        foreign_keys = {
            (row[3], row[2], row[4], row[6])
            for row in connection.execute("PRAGMA foreign_key_list(patient_appointments)")
        }
        unique_columns = {
            tuple(
                info[2]
                for info in connection.execute(f"PRAGMA index_info({row[1]})")
            )
            for row in connection.execute("PRAGMA index_list(patient_appointments)")
            if row[2]
        }

    assert columns == (
        ("id", "TEXT", 0, None, 1),
        ("case_id", "TEXT", 1, None, 0),
        ("patient_account_id", "TEXT", 1, None, 0),
        ("doctor_code", "TEXT", 1, None, 0),
        ("doctor_name_snapshot", "TEXT", 1, None, 0),
        ("department_code", "TEXT", 1, None, 0),
        ("department_name_snapshot", "TEXT", 1, None, 0),
        ("starts_at", "TEXT", 1, None, 0),
        ("ends_at", "TEXT", 1, None, 0),
        ("created_at", "TEXT", 1, None, 0),
    )
    assert foreign_keys == {
        ("case_id", "cases", "id", "CASCADE"),
        ("patient_account_id", "accounts", "id", "RESTRICT"),
    }
    assert ("case_id",) in unique_columns
    assert ("doctor_code", "starts_at") in unique_columns


def test_v5_to_v6_failure_rolls_back_table_and_migration_metadata(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database = tmp_path / "rollback.sqlite3"
    _create_exact_legacy_database(database, 5)

    def fail_after_schema_change(connection: sqlite3.Connection) -> None:
        connection.execute("CREATE TABLE patient_appointments(sentinel TEXT)")
        raise RepositoryDataError("SYNTHETIC_MIGRATION_FAILURE")

    monkeypatch.setattr(
        Repository,
        "_migrate_v5_to_v6",
        staticmethod(fail_after_schema_change),
        raising=False,
    )

    with pytest.raises(RepositoryDataError, match="DATABASE_CORRUPT"):
        Repository(database)

    connection = sqlite3.connect(database)
    try:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 5
        assert [
            row[0]
            for row in connection.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            )
        ] == [1, 2, 3, 4, 5]
        assert connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'patient_appointments'"
        ).fetchone() is None
    finally:
        connection.close()


def _create_patient_case(repository: Repository, suffix: str = "one") -> tuple[str, str]:
    account, _ = repository.create_patient_account(
        username=f"patient-{suffix}",
        username_normalized=f"patient-{suffix}",
        password_hash="test-password-hash",
        display_name=f"患者{suffix}",
        phone=f"1380000{len(suffix):04d}",
        birth_date="2020-01-01",
        sex="男",
        emergency_contact_name=None,
        emergency_contact_phone=None,
    )
    case = repository.create_case_for_patient(patient_id=account.id, source="web")
    return account.id, case.id


def _appointment_values(
    *,
    patient_account_id: str,
    case_id: str,
    doctor_code: str = "fjfy-pedsurg-huang-wenhua",
    starts_at: datetime | None = None,
) -> dict[str, object]:
    start = starts_at or datetime(2026, 8, 26, 1, 20, tzinfo=UTC)
    return {
        "case_id": case_id,
        "patient_account_id": patient_account_id,
        "doctor_code": doctor_code,
        "doctor_name_snapshot": "黄文华",
        "department_code": "pediatric_surgery",
        "department_name_snapshot": "小儿外科",
        "starts_at": start,
        "ends_at": start + timedelta(minutes=20),
        "created_at": datetime(2026, 8, 25, 0, 0, tzinfo=UTC),
    }


def test_insert_reads_by_id_and_case_and_lists_occupied_utc_slots(
    tmp_path: Path,
) -> None:
    repository = Repository(tmp_path / "appointments.sqlite3")
    patient_id, case_id = _create_patient_case(repository)
    shanghai = timezone(timedelta(hours=8))
    starts_at = datetime(2026, 8, 26, 9, 20, tzinfo=shanghai)

    result = repository.insert_patient_appointment(
        **_appointment_values(
            patient_account_id=patient_id,
            case_id=case_id,
            starts_at=starts_at,
        )
    )

    assert result.outcome == "created"
    appointment = result.appointment
    assert UUID(appointment.id).version == 4
    assert appointment.starts_at == datetime(2026, 8, 26, 1, 20, tzinfo=UTC)
    assert appointment.ends_at == datetime(2026, 8, 26, 1, 40, tzinfo=UTC)
    assert repository.get_patient_appointment(appointment.id) == appointment
    assert repository.get_patient_appointment_by_case(case_id) == appointment
    assert repository.list_occupied_appointment_slots(
        starts_at=datetime(2026, 8, 26, 0, 0, tzinfo=UTC),
        ends_at=datetime(2026, 8, 27, 0, 0, tzinfo=UTC),
    ) == frozenset({(appointment.doctor_code, appointment.starts_at)})
    assert repository.list_audit_events(appointment.id)[0].model_dump(
        include={"actor", "action", "resource_type", "resource_id", "revision"}
    ) == {
        "actor": patient_id,
        "action": "appointment_created",
        "resource_type": "patient_appointment",
        "resource_id": appointment.id,
        "revision": 0,
    }


def test_appointment_record_rejects_naive_or_reversed_times_before_sql(
    tmp_path: Path,
) -> None:
    repository = Repository(tmp_path / "invalid-times.sqlite3")
    patient_id, case_id = _create_patient_case(repository)
    values = _appointment_values(patient_account_id=patient_id, case_id=case_id)

    with pytest.raises((ValueError, ValidationError), match="timezone-aware"):
        repository.insert_patient_appointment(
            **{
                **values,
                "starts_at": datetime(2026, 8, 26, 1, 20),
            }
        )

    with pytest.raises((ValueError, ValidationError), match="follow"):
        repository.insert_patient_appointment(
            **{
                **values,
                "ends_at": datetime(2026, 8, 26, 1, 0, tzinfo=UTC),
            }
        )

    assert repository.get_patient_appointment_by_case(case_id) is None


def test_unique_conflicts_are_classified_from_persisted_facts(
    tmp_path: Path,
) -> None:
    repository = Repository(tmp_path / "conflicts.sqlite3")
    first_patient, first_case = _create_patient_case(repository, "first")
    second_patient, second_case = _create_patient_case(repository, "second")
    first_values = _appointment_values(
        patient_account_id=first_patient,
        case_id=first_case,
    )
    created = repository.insert_patient_appointment(**first_values)

    same = repository.insert_patient_appointment(**first_values)
    case_conflict = repository.insert_patient_appointment(
        **{
            **first_values,
            "doctor_code": "fjfy-pedsurg-shen-yong",
            "doctor_name_snapshot": "沈勇",
            "starts_at": datetime(2026, 8, 26, 2, 20, tzinfo=UTC),
            "ends_at": datetime(2026, 8, 26, 2, 40, tzinfo=UTC),
        }
    )
    slot_conflict = repository.insert_patient_appointment(
        **_appointment_values(
            patient_account_id=second_patient,
            case_id=second_case,
        )
    )

    assert same.outcome == "same_intent"
    assert same.appointment == created.appointment
    assert case_conflict.outcome == "case_conflict"
    assert case_conflict.appointment == created.appointment
    assert slot_conflict.outcome == "slot_conflict"
    assert slot_conflict.appointment == created.appointment
    assert len(repository.list_audit_events(created.appointment.id)) == 1


def test_case_delete_cascades_and_patient_account_delete_is_restricted(
    tmp_path: Path,
) -> None:
    repository = Repository(tmp_path / "foreign-keys.sqlite3")
    patient_id, case_id = _create_patient_case(repository)
    appointment = repository.insert_patient_appointment(
        **_appointment_values(patient_account_id=patient_id, case_id=case_id)
    ).appointment

    with repository.transaction() as connection:
        connection.execute("DELETE FROM case_ownership WHERE case_id = ?", (case_id,))

    with pytest.raises(sqlite3.IntegrityError):
        with repository.transaction() as connection:
            connection.execute("DELETE FROM accounts WHERE id = ?", (patient_id,))

    with repository.transaction() as connection:
        connection.execute("DELETE FROM cases WHERE id = ?", (case_id,))

    assert repository.get_patient_appointment(appointment.id) is None


def test_audit_failure_rolls_back_appointment_insert(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = Repository(tmp_path / "audit-rollback.sqlite3")
    patient_id, case_id = _create_patient_case(repository)

    def fail_audit(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("injected audit failure")

    monkeypatch.setattr(repository, "_insert_audit", fail_audit)

    with pytest.raises(RuntimeError, match="injected audit failure"):
        repository.insert_patient_appointment(
            **_appointment_values(patient_account_id=patient_id, case_id=case_id)
        )

    assert repository.get_patient_appointment_by_case(case_id) is None


def test_appointment_audit_and_idempotency_rollback_in_one_immediate_transaction(
    tmp_path: Path,
) -> None:
    repository = Repository(tmp_path / "atomic.sqlite3")
    patient_id, case_id = _create_patient_case(repository)
    values = _appointment_values(patient_account_id=patient_id, case_id=case_id)
    created_at = values["created_at"]
    assert isinstance(created_at, datetime)

    with pytest.raises(RuntimeError, match="injected final failure"):
        with repository.appointment_mutation() as connection:
            assert connection.in_transaction
            assert repository.get_patient_appointment_idempotency(
                patient_account_id=patient_id,
                case_id=case_id,
                idempotency_key="appointment-key-0001",
                as_of=created_at,
                connection=connection,
            ) is None
            appointment = repository.insert_patient_appointment(
                **values,
                connection=connection,
            ).appointment
            repository.store_patient_appointment_idempotency(
                patient_account_id=patient_id,
                case_id=case_id,
                idempotency_key="appointment-key-0001",
                payload_hash="a" * 64,
                appointment_id=appointment.id,
                response_type="patient_appointment_created",
                created_at=created_at,
                expires_at=created_at + timedelta(hours=24),
                connection=connection,
            )
            raise RuntimeError("injected final failure")

    assert repository.get_patient_appointment_by_case(case_id) is None
    with repository.connect() as connection:
        assert connection.execute(
            "SELECT 1 FROM audit_events WHERE action = 'appointment_created'"
        ).fetchone() is None
        assert connection.execute(
            "SELECT 1 FROM idempotency_records WHERE operation = 'create_appointment'"
        ).fetchone() is None


def test_appointment_idempotency_round_trips_and_expires_without_new_table(
    tmp_path: Path,
) -> None:
    repository = Repository(tmp_path / "idempotency.sqlite3")
    patient_id, case_id = _create_patient_case(repository)
    created_at = datetime(2026, 8, 25, 0, 0, tzinfo=UTC)

    with repository.appointment_mutation() as connection:
        appointment = repository.insert_patient_appointment(
            **_appointment_values(patient_account_id=patient_id, case_id=case_id),
            connection=connection,
        ).appointment
        stored = repository.store_patient_appointment_idempotency(
            patient_account_id=patient_id,
            case_id=case_id,
            idempotency_key="appointment-key-0002",
            payload_hash="b" * 64,
            appointment_id=appointment.id,
            response_type="patient_appointment_created",
            created_at=created_at,
            expires_at=created_at + timedelta(hours=24),
            connection=connection,
        )
        replay = repository.get_patient_appointment_idempotency(
            patient_account_id=patient_id,
            case_id=case_id,
            idempotency_key="appointment-key-0002",
            as_of=created_at,
            connection=connection,
        )

    assert replay == stored
    assert replay.response_type == "patient_appointment_created"
    assert replay.response_revision == 0
    assert replay.appointment_id == appointment.id

    with repository.appointment_mutation() as connection:
        assert repository.get_patient_appointment_idempotency(
            patient_account_id=patient_id,
            case_id=case_id,
            idempotency_key="appointment-key-0002",
            as_of=created_at + timedelta(hours=24),
            connection=connection,
        ) is None
    with repository.connect() as connection:
        assert connection.execute(
            "SELECT 1 FROM idempotency_records WHERE operation = 'create_appointment'"
        ).fetchone() is None


@pytest.mark.parametrize(
    ("column", "polluted_value"),
    [
        ("payload_hash", f" {'c' * 64} "),
        ("response_type", " patient_appointment_created "),
    ],
)
def test_appointment_idempotency_rejects_whitespace_polluted_persisted_tokens(
    column: str,
    polluted_value: str,
    tmp_path: Path,
) -> None:
    repository = Repository(tmp_path / f"polluted-{column}.sqlite3")
    patient_id, case_id = _create_patient_case(repository)
    created_at = datetime(2026, 8, 25, 0, 0, tzinfo=UTC)
    key = "appointment-key-0003"
    with repository.appointment_mutation() as connection:
        appointment = repository.insert_patient_appointment(
            **_appointment_values(patient_account_id=patient_id, case_id=case_id),
            connection=connection,
        ).appointment
        repository.store_patient_appointment_idempotency(
            patient_account_id=patient_id,
            case_id=case_id,
            idempotency_key=key,
            payload_hash="c" * 64,
            appointment_id=appointment.id,
            response_type="patient_appointment_created",
            created_at=created_at,
            expires_at=created_at + timedelta(hours=24),
            connection=connection,
        )
    with repository.transaction() as connection:
        connection.execute(
            f"""UPDATE idempotency_records SET {column} = ?
                WHERE actor = ? AND operation = 'create_appointment'
                  AND resource_id = ? AND idempotency_key = ?""",
            (polluted_value, patient_id, case_id, key),
        )

    with repository.appointment_mutation() as connection:
        with pytest.raises(RepositoryDataError, match="CORRUPT_RECORD"):
            repository.get_patient_appointment_idempotency(
                patient_account_id=patient_id,
                case_id=case_id,
                idempotency_key=key,
                as_of=created_at,
                connection=connection,
            )
