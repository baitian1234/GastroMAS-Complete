#!/usr/bin/env python3
"""Seed deterministic local-only accounts without any clinical records."""

from __future__ import annotations

import argparse
from pathlib import Path

from gastromas_api.auth import hash_password
from gastromas_api.repository import Repository


PATIENT_USERNAME = "patient_demo"
PATIENT_PASSWORD = "PatientDemo2026!"
DOCTOR_USERNAME = "doctor_demo"
DOCTOR_PASSWORD = "DoctorDemo2026!"


def seed(database: Path) -> tuple[str, str]:
    repository = Repository(database)
    patient = repository.find_account_by_username(PATIENT_USERNAME)
    if patient is None:
        patient, _ = repository.create_patient_account(
            username=PATIENT_USERNAME, username_normalized=PATIENT_USERNAME,
            password_hash=hash_password(PATIENT_PASSWORD),
            display_name="测试患者", phone="13800002026", birth_date="1990-01-01",
            sex="未知", emergency_contact_name=None,
            emergency_contact_phone=None,
        )
    else:
        repository.update_account_password(
            patient.id, password_hash=hash_password(PATIENT_PASSWORD),
        )

    doctor = repository.find_account_by_username(DOCTOR_USERNAME)
    if doctor is None:
        doctor, _ = repository.create_doctor_account(
            username=DOCTOR_USERNAME, username_normalized=DOCTOR_USERNAME,
            password_hash=hash_password(DOCTOR_PASSWORD), display_name="林医生",
            phone="13700002026", license_number="LOCAL-DOC-2026-001",
            department_code="gastroenterology", title="主治医师",
            specialties=("腹痛", "消化道出血", "胃肠疾病"),
            bio="本地联调专用医生账号", verification_status="approved",
            accepting_cases=True, max_active_cases=8,
        )
    else:
        repository.update_account_password(
            doctor.id, password_hash=hash_password(DOCTOR_PASSWORD),
        )
        with repository.transaction() as connection:
            connection.execute(
                """UPDATE doctor_profiles SET verification_status = 'approved',
                   accepting_cases = 1, max_active_cases = 8 WHERE account_id = ?""",
                (doctor.id,),
            )
    repository.rebalance_waiting_cases()
    return patient.id, doctor.id


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", type=Path, required=True)
    args = parser.parse_args()
    patient_id, doctor_id = seed(args.database.expanduser().resolve())
    print(f"seeded patient={patient_id} doctor={doctor_id}")


if __name__ == "__main__":
    main()
