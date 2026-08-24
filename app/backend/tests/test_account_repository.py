from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from gastromas_api.repository import Repository


def _patient(repository: Repository, *, suffix: str = "a"):
    return repository.create_patient_account(
        username=f"patient_{suffix}",
        username_normalized=f"patient_{suffix}",
        password_hash=f"scrypt$patient-{suffix}",
        display_name=f"患者{suffix}",
        phone=f"1380000000{suffix}",
        birth_date="1990-01-02",
        sex="女",
        emergency_contact_name="家属",
        emergency_contact_phone="13900000000",
    )


def _doctor(repository: Repository, *, suffix: str = "a"):
    return repository.create_doctor_account(
        username=f"doctor_{suffix}",
        username_normalized=f"doctor_{suffix}",
        password_hash=f"scrypt$doctor-{suffix}",
        display_name=f"医生{suffix}",
        phone=f"1370000000{suffix}",
        license_number=f"LIC-{suffix}",
        department_code="gastroenterology",
        title="主治医师",
        specialties=("腹痛", "消化道出血"),
        bio="消化系统疾病门诊",
        verification_status="approved",
        accepting_cases=True,
        max_active_cases=8,
    )


def test_v6_schema_contains_formal_identity_and_assignment_tables(tmp_path: Path) -> None:
    repository = Repository(tmp_path / "gastromas.sqlite3")

    with repository.connect() as connection:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        migrations = connection.execute(
            "SELECT version FROM schema_migrations ORDER BY version"
        ).fetchall()

    assert version == 6
    assert {
        "accounts",
        "patient_profiles",
        "doctor_profiles",
        "account_sessions",
        "case_ownership",
        "case_assignments",
    } <= tables
    assert [row[0] for row in migrations] == [1, 2, 3, 4, 5, 6]


def test_patient_registration_is_atomic_and_queryable_by_normalized_username(
    tmp_path: Path,
) -> None:
    repository = Repository(tmp_path / "gastromas.sqlite3")

    account, profile = _patient(repository)

    assert account.role == "patient"
    assert account.username == "patient_a"
    assert account.username_normalized == "patient_a"
    assert account.password_hash == "scrypt$patient-a"
    assert account.status == "active"
    assert profile.account_id == account.id
    assert profile.display_name == "患者a"
    assert profile.phone == "1380000000a"
    assert profile.birth_date == "1990-01-02"
    assert profile.sex == "女"
    assert repository.find_account_by_username("patient_a") == account
    assert repository.get_patient_profile(account.id) == profile


def test_doctor_registration_preserves_professional_profile(tmp_path: Path) -> None:
    repository = Repository(tmp_path / "gastromas.sqlite3")

    account, profile = _doctor(repository)

    assert account.role == "doctor"
    assert profile.account_id == account.id
    assert profile.department_code == "gastroenterology"
    assert profile.title == "主治医师"
    assert profile.specialties == ("腹痛", "消化道出血")
    assert profile.verification_status == "approved"
    assert profile.accepting_cases is True
    assert profile.max_active_cases == 8
    assert repository.get_doctor_profile(account.id) == profile


def test_hospital_review_can_approve_or_reject_registered_doctor(tmp_path: Path) -> None:
    repository = Repository(tmp_path / "gastromas.sqlite3")
    account, _profile = repository.create_doctor_account(
        username="doctor_pending", username_normalized="doctor_pending",
        password_hash="scrypt$pending", display_name="待审核医生",
        phone="13700009999", license_number="LIC-PENDING",
        department_code="gastroenterology", title="医师", specialties=(), bio="",
        verification_status="pending", accepting_cases=False, max_active_cases=8,
    )

    approved = repository.review_doctor_account(
        account.id, verification_status="approved",
    )
    assert approved.verification_status == "approved"
    assert approved.accepting_cases is False

    repository.update_doctor_profile(
        account.id, display_name=approved.display_name, phone=approved.phone,
        title=approved.title, specialties=approved.specialties, bio=approved.bio,
        accepting_cases=True, max_active_cases=approved.max_active_cases,
    )
    rejected = repository.review_doctor_account(
        account.id, verification_status="rejected",
    )
    assert rejected.verification_status == "rejected"
    assert rejected.accepting_cases is False


def test_account_username_phone_and_license_are_unique(tmp_path: Path) -> None:
    repository = Repository(tmp_path / "gastromas.sqlite3")
    _patient(repository)
    _doctor(repository)

    with pytest.raises(sqlite3.IntegrityError):
        repository.create_patient_account(
            username="Patient_A",
            username_normalized="patient_a",
            password_hash="scrypt$duplicate",
            display_name="重复患者",
            phone="13800000009",
            birth_date=None,
            sex="未知",
            emergency_contact_name=None,
            emergency_contact_phone=None,
        )
    with pytest.raises(sqlite3.IntegrityError):
        repository.create_doctor_account(
            username="doctor_b",
            username_normalized="doctor_b",
            password_hash="scrypt$duplicate",
            display_name="重复医生",
            phone="1370000000b",
            license_number="LIC-a",
            department_code="gastroenterology",
            title="医师",
            specialties=(),
            bio="",
            verification_status="pending",
            accepting_cases=False,
            max_active_cases=5,
        )


def test_account_session_stores_only_hashes_and_can_be_revoked(tmp_path: Path) -> None:
    repository = Repository(tmp_path / "gastromas.sqlite3")
    account, _ = _patient(repository)
    now = datetime(2026, 7, 12, tzinfo=UTC)

    session = repository.create_account_session(
        account_id=account.id,
        role="patient",
        token_hash="a" * 64,
        csrf_hash="b" * 64,
        channel="web",
        expires_at=now + timedelta(hours=8),
        created_at=now,
    )

    assert repository.find_account_session_by_token_hash("a" * 64) == session
    repository.revoke_account_session(session.id, revoked_at=now + timedelta(minutes=1))
    revoked = repository.get_account_session(session.id)
    assert revoked is not None
    assert revoked.revoked_at == now + timedelta(minutes=1)


def test_patient_can_own_multiple_cases_and_foreign_cases_are_hidden(tmp_path: Path) -> None:
    repository = Repository(tmp_path / "gastromas.sqlite3")
    first, _ = _patient(repository, suffix="a")
    second, _ = _patient(repository, suffix="b")

    first_case = repository.create_case_for_patient(
        patient_id=first.id,
        source="web",
    )
    second_case = repository.create_case_for_patient(
        patient_id=first.id,
        source="mini",
    )

    assert repository.patient_owns_case(first.id, first_case.id) is True
    assert repository.patient_owns_case(second.id, first_case.id) is False
    assert [case.id for case in repository.list_cases_for_patient(first.id)] == [
        second_case.id,
        first_case.id,
    ]
    assert repository.list_cases_for_patient(second.id) == ()


def _waiting_case(repository: Repository, patient_id: str):
    case = repository.create_case_for_patient(patient_id=patient_id, source="web")
    with repository.transaction() as connection:
        connection.execute(
            """UPDATE cases SET status = 'waiting', analysis_status = 'succeeded',
               revision = 1 WHERE id = ?""",
            (case.id,),
        )
    result = repository.get_case(case.id)
    assert result is not None
    return result


def test_assignment_selects_approved_available_least_loaded_specialist(
    tmp_path: Path,
) -> None:
    repository = Repository(tmp_path / "gastromas.sqlite3")
    patient, _ = _patient(repository)
    first, _ = _doctor(repository, suffix="a")
    second, _ = _doctor(repository, suffix="b")
    first_case = _waiting_case(repository, patient.id)
    second_case = _waiting_case(repository, patient.id)

    first_assignment = repository.assign_case(
        first_case.id,
        department_code="gastroenterology",
        reason="导诊建议消化内科",
    )
    second_assignment = repository.assign_case(
        second_case.id,
        department_code="gastroenterology",
        reason="导诊建议消化内科",
    )

    assert first_assignment is not None
    assert second_assignment is not None
    assert first_assignment.doctor_id != second_assignment.doctor_id
    assert repository.get_active_assignment(first_case.id) == first_assignment


def test_assignment_respects_capacity_and_decline_reassigns(tmp_path: Path) -> None:
    repository = Repository(tmp_path / "gastromas.sqlite3")
    patient, _ = _patient(repository)
    first, _ = _doctor(repository, suffix="a")
    second, _ = _doctor(repository, suffix="b")
    with repository.transaction() as connection:
        connection.execute(
            "UPDATE doctor_profiles SET max_active_cases = 1 WHERE account_id IN (?, ?)",
            (first.id, second.id),
        )
    first_case = _waiting_case(repository, patient.id)
    second_case = _waiting_case(repository, patient.id)
    third_case = _waiting_case(repository, patient.id)
    first_assignment = repository.assign_case(
        first_case.id, department_code="gastroenterology", reason="自动分诊",
    )
    second_assignment = repository.assign_case(
        second_case.id, department_code="gastroenterology", reason="自动分诊",
    )

    assert first_assignment is not None and second_assignment is not None
    assert repository.assign_case(
        third_case.id, department_code="gastroenterology", reason="自动分诊",
    ) is None

    replacement = repository.decline_assignment(
        first_case.id,
        doctor_id=first_assignment.doctor_id,
        reason="本次排班无法接诊",
    )
    assert replacement is None
    declined = repository.list_assignments(first_case.id)
    assert declined[-1].status == "declined"

    with repository.transaction() as connection:
        connection.execute(
            "UPDATE doctor_profiles SET max_active_cases = 2 WHERE account_id = ?",
            (second_assignment.doctor_id,),
        )
    replacement = repository.assign_case(
        first_case.id, department_code="gastroenterology", reason="拒诊后改派",
    )
    assert replacement is not None
    assert replacement.doctor_id == second_assignment.doctor_id


def test_profiles_and_password_credentials_can_be_updated_without_role_changes(
    tmp_path: Path,
) -> None:
    repository = Repository(tmp_path / "gastromas.sqlite3")
    patient, _ = _patient(repository)
    doctor, _ = _doctor(repository)

    patient_profile = repository.update_patient_profile(
        patient.id,
        display_name="新姓名",
        phone="13811112222",
        birth_date="1991-02-03",
        sex="男",
        emergency_contact_name="联系人",
        emergency_contact_phone="13911112222",
    )
    doctor_profile = repository.update_doctor_profile(
        doctor.id,
        display_name="林医生",
        phone="13711112222",
        title="副主任医师",
        specialties=("腹痛", "肝胆疾病"),
        bio="新的专业介绍",
        accepting_cases=False,
        max_active_cases=12,
    )
    updated_account = repository.update_account_password(
        patient.id, password_hash="scrypt$new-password-hash",
    )

    assert patient_profile.display_name == "新姓名"
    assert patient_profile.sex == "男"
    assert doctor_profile.title == "副主任医师"
    assert doctor_profile.accepting_cases is False
    assert doctor_profile.max_active_cases == 12
    assert updated_account.role == "patient"
    assert updated_account.password_hash == "scrypt$new-password-hash"
