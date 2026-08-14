from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import SecretStr

from gastromas_api.auth import AuthError, AuthService
from gastromas_api.repository import Repository


def _auth(tmp_path: Path) -> tuple[Repository, AuthService]:
    repository = Repository(tmp_path / "auth.sqlite3")
    auth = AuthService(
        repository,
        session_secret=SecretStr("session-" + "s" * 64),
        patient_session_ttl=timedelta(hours=8),
        doctor_session_ttl=timedelta(hours=4),
        doctor_id="legacy-doctor",
        doctor_display_name="旧版医生",
        doctor_access_code=SecretStr("legacy-access-code"),
        doctor_registration_code=SecretStr("hospital-invite-2026"),
        allowed_origins=("http://127.0.0.1:5173",),
        clock=lambda: datetime(2026, 7, 12, 8, tzinfo=UTC),
    )
    return repository, auth


def test_patient_registration_hashes_password_and_issues_account_session(
    tmp_path: Path,
) -> None:
    repository, auth = _auth(tmp_path)

    grant = auth.register_patient(
        username="Patient_Demo",
        password="PatientDemo2026!",
        display_name="测试患者",
        phone="13800000000",
        birth_date="1992-03-04",
        sex="女",
        emergency_contact_name=None,
        emergency_contact_phone=None,
        channel="mini",
    )

    account = repository.find_account_by_username("patient_demo")
    assert account is not None
    assert account.password_hash != "PatientDemo2026!"
    assert "PatientDemo2026!" not in account.password_hash
    assert grant.principal.account_id == account.id
    assert grant.principal.case_id is None
    assert grant.principal.role == "patient"
    authenticated = auth.authenticate_patient(
        bearer_token=grant.access_token.get_secret_value(),
    )
    assert authenticated.account_id == account.id


def test_registered_account_can_login_and_wrong_password_is_generic(tmp_path: Path) -> None:
    _repository, auth = _auth(tmp_path)
    auth.register_patient(
        username="patient_demo",
        password="PatientDemo2026!",
        display_name="测试患者",
        phone="13800000000",
        birth_date=None,
        sex="未知",
        emergency_contact_name=None,
        emergency_contact_phone=None,
        channel="mini",
    )

    with pytest.raises(AuthError, match="AUTHENTICATION_FAILED"):
        auth.login_account(
            username="patient_demo",
            password="wrong-password-2026",
            expected_role="patient",
            channel="mini",
            rate_limit_key="patient:127.0.0.1",
        )

    grant = auth.login_account(
        username="PATIENT_DEMO",
        password="PatientDemo2026!",
        expected_role="patient",
        channel="web",
        rate_limit_key="patient:127.0.0.2",
    )
    assert grant.principal.role == "patient"
    assert grant.csrf_token is not None


def test_doctor_registration_requires_invite_and_starts_pending(tmp_path: Path) -> None:
    repository, auth = _auth(tmp_path)

    with pytest.raises(AuthError, match="DOCTOR_INVITE_INVALID"):
        auth.register_doctor(
            username="doctor_demo",
            password="DoctorDemo2026!",
            display_name="林医生",
            phone="13700000000",
            license_number="DOC-2026-001",
            department_code="gastroenterology",
            title="主治医师",
            specialties=("腹痛",),
            bio="消化内科",
            registration_code="bad-invite",
            channel="mini",
        )

    grant = auth.register_doctor(
        username="doctor_demo",
        password="DoctorDemo2026!",
        display_name="林医生",
        phone="13700000000",
        license_number="DOC-2026-001",
        department_code="gastroenterology",
        title="主治医师",
        specialties=("腹痛",),
        bio="消化内科",
        registration_code="hospital-invite-2026",
        channel="mini",
    )

    account = repository.find_account_by_username("doctor_demo")
    assert account is not None
    profile = repository.get_doctor_profile(account.id)
    assert profile is not None
    assert profile.verification_status == "pending"
    assert profile.accepting_cases is False
    assert grant.principal.doctor_id == account.id


def test_login_never_allows_cross_role_credentials(tmp_path: Path) -> None:
    _repository, auth = _auth(tmp_path)
    auth.register_patient(
        username="patient_demo",
        password="PatientDemo2026!",
        display_name="测试患者",
        phone="13800000000",
        birth_date=None,
        sex="未知",
        emergency_contact_name=None,
        emergency_contact_phone=None,
        channel="mini",
    )

    with pytest.raises(AuthError, match="AUTHENTICATION_FAILED"):
        auth.login_account(
            username="patient_demo",
            password="PatientDemo2026!",
            expected_role="doctor",
            channel="mini",
            rate_limit_key="doctor:127.0.0.1",
        )


def test_account_password_change_requires_current_password(tmp_path: Path) -> None:
    repository, auth = _auth(tmp_path)
    grant = auth.register_patient(
        username="patient_demo", password="PatientDemo2026!",
        display_name="测试患者", phone="13800000000", birth_date=None,
        sex="未知", emergency_contact_name=None,
        emergency_contact_phone=None, channel="mini",
    )
    account_id = grant.principal.account_id
    assert account_id is not None

    with pytest.raises(AuthError, match="AUTHENTICATION_FAILED"):
        auth.change_password(
            account_id=account_id,
            current_password="WrongPassword2026!",
            new_password="PatientNew2026!",
        )
    auth.change_password(
        account_id=account_id,
        current_password="PatientDemo2026!",
        new_password="PatientNew2026!",
    )

    account = repository.get_account(account_id)
    assert account is not None
    assert account.password_hash != "PatientDemo2026!"
    login = auth.login_account(
        username="patient_demo", password="PatientNew2026!",
        expected_role="patient", channel="mini",
        rate_limit_key="patient:127.0.0.3",
    )
    assert login.principal.account_id == account_id
