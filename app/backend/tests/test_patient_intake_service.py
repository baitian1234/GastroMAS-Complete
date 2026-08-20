from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from gastromas_api.patient_intake import PatientIntakeError, PatientMedicalRecord
from gastromas_api.problems import ProblemException
from gastromas_api.repository import Repository
from gastromas_api.service import CaseService


@pytest.fixture
def repository(tmp_path: Path) -> Repository:
    return Repository(tmp_path / "gastromas.sqlite3")


@pytest.fixture
def service(repository: Repository) -> CaseService:
    return CaseService(repository)


def _patient(
    repository: Repository,
    *,
    suffix: str = "a",
    birth_date: str | None = "2000-06-16",
    sex: str = "女",
):
    return repository.create_patient_account(
        username=f"intake_patient_{suffix}",
        username_normalized=f"intake_patient_{suffix}",
        password_hash=f"scrypt$intake-{suffix}",
        display_name=f"患者{suffix}",
        phone=f"1360000000{suffix}",
        birth_date=birth_date,
        sex=sex,
        emergency_contact_name=None,
        emergency_contact_phone=None,
    )[0]


def _owned_case(
    repository: Repository,
    *,
    suffix: str = "a",
    birth_date: str | None = "2000-06-16",
    sex: str = "女",
):
    patient = _patient(
        repository,
        suffix=suffix,
        birth_date=birth_date,
        sex=sex,
    )
    case = repository.create_case_for_patient(
        patient_id=patient.id,
        source="web",
    )
    return patient, case


def _problem_code(exception: pytest.ExceptionInfo[ProblemException]) -> str:
    return exception.value.code


def test_patient_intake_uses_profile_demographics_and_preserves_other_answers(
    repository: Repository,
    service: CaseService,
) -> None:
    patient, case = _owned_case(repository)
    created_at = datetime(2020, 6, 15, 12, tzinfo=UTC)
    with repository.transaction() as connection:
        connection.execute(
            "UPDATE cases SET created_at = ?, updated_at = ? WHERE id = ?",
            (created_at.isoformat(), created_at.isoformat(), case.id),
        )
        connection.execute(
            """INSERT INTO answers(case_id, question_id, value_json, updated_at)
               VALUES (?, 'medical_history', ?, ?)""",
            (case.id, json.dumps("既往史保留", ensure_ascii=False), created_at.isoformat()),
        )

    complaint = "右下腹疼痛两天，伴恶心"
    record = service.save_patient_intake(
        case.id,
        patient.id,
        complaint,
        0,
        idempotency_key="intake-save-001",
        source="voice",
        transcription_id=str(uuid4()),
        request_id="request-intake-001",
    )

    assert record == PatientMedicalRecord(
        case_id=case.id,
        patient_name="患者a",
        age=19,
        sex="女",
        chief_complaint=complaint,
        updated_at=record.updated_at,
        revision=1,
    )
    persisted = repository.get_case(case.id)
    assert persisted is not None
    assert (persisted.age, persisted.sex, persisted.chief_complaint) == (
        19,
        "女",
        complaint,
    )
    assert persisted.revision == 1
    assert repository.get_answers(case.id) == {
        "age": 19,
        "chief_complaint": complaint,
        "medical_history": "既往史保留",
        "sex": "female",
    }
    assert service.get_patient_medical_record(case.id, patient.id) == record

    with repository.connect() as connection:
        audit = connection.execute(
            """SELECT actor, action, resource_type, resource_id, revision, request_id
               FROM audit_events WHERE action = 'patient_intake_saved'"""
        ).fetchall()
    assert [tuple(row) for row in audit] == [
        (
            patient.id,
            "patient_intake_saved",
            "case",
            case.id,
            1,
            "request-intake-001",
        )
    ]
    audit_text = json.dumps([tuple(row) for row in audit], ensure_ascii=False)
    assert complaint not in audit_text
    assert "患者a" not in audit_text


def test_patient_intake_is_idempotent_and_revision_guarded(
    repository: Repository,
    service: CaseService,
) -> None:
    patient, case = _owned_case(repository)
    transcription_id = str(uuid4())
    kwargs = {
        "idempotency_key": "intake-replay-001",
        "source": "voice",
        "transcription_id": transcription_id,
    }

    first = service.save_patient_intake(
        case.id,
        patient.id,
        "反复上腹胀满",
        0,
        **kwargs,
    )
    replay = service.save_patient_intake(
        case.id,
        patient.id,
        "反复上腹胀满",
        0,
        **kwargs,
    )

    assert replay == first
    assert repository.get_case(case.id).revision == 1  # type: ignore[union-attr]
    with repository.connect() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM audit_events WHERE action = 'patient_intake_saved'"
        ).fetchone()[0] == 1
        assert connection.execute(
            """SELECT COUNT(*) FROM idempotency_records
               WHERE actor = ? AND operation = 'save_patient_intake'""",
            (patient.id,),
        ).fetchone()[0] == 1

    with pytest.raises(ProblemException) as conflict:
        service.save_patient_intake(
            case.id,
            patient.id,
            "同一幂等键的不同主诉",
            0,
            **kwargs,
        )
    assert _problem_code(conflict) == "IDEMPOTENCY_CONFLICT"

    with pytest.raises(ProblemException) as stale:
        service.save_patient_intake(
            case.id,
            patient.id,
            "新的主诉",
            0,
            idempotency_key="intake-stale-001",
        )
    assert _problem_code(stale) == "VERSION_CONFLICT"


def test_patient_intake_rolls_back_every_write_when_audit_insert_fails(
    repository: Repository,
    service: CaseService,
) -> None:
    patient, case = _owned_case(repository)
    with repository.transaction() as connection:
        connection.execute(
            """CREATE TRIGGER reject_patient_intake_audit
               BEFORE INSERT ON audit_events
               WHEN NEW.action = 'patient_intake_saved'
               BEGIN
                   SELECT RAISE(ABORT, 'blocked');
               END"""
        )

    with pytest.raises(sqlite3.IntegrityError):
        service.save_patient_intake(
            case.id,
            patient.id,
            "腹痛伴恶心",
            0,
            idempotency_key="intake-rollback-001",
        )

    persisted = repository.get_case(case.id)
    assert persisted is not None
    assert (
        persisted.age,
        persisted.sex,
        persisted.chief_complaint,
        persisted.revision,
    ) == (None, "未知", "", 0)
    assert repository.get_answers(case.id) == {}
    with repository.connect() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM idempotency_records WHERE operation = 'save_patient_intake'"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM audit_events WHERE action = 'patient_intake_saved'"
        ).fetchone()[0] == 0


@pytest.mark.parametrize(
    ("birth_date", "sex"),
    [
        (None, "女"),
        ("2020-99-99", "女"),
        ("9999-12-31", "女"),
        ("2000-06-16", "未知"),
    ],
)
def test_patient_intake_fails_closed_for_incomplete_profile(
    repository: Repository,
    service: CaseService,
    birth_date: str | None,
    sex: str,
) -> None:
    patient, case = _owned_case(
        repository,
        birth_date=birth_date,
        sex=sex,
    )

    with pytest.raises(PatientIntakeError) as incomplete:
        service.save_patient_intake(
            case.id,
            patient.id,
            "腹痛",
            0,
            idempotency_key="intake-profile-001",
        )

    assert incomplete.value.code == "PROFILE_INCOMPLETE"
    persisted = repository.get_case(case.id)
    assert persisted is not None
    assert (
        persisted.age,
        persisted.sex,
        persisted.chief_complaint,
        persisted.revision,
    ) == (None, "未知", "", 0)
    assert repository.get_answers(case.id) == {}
    with repository.connect() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM audit_events WHERE action = 'patient_intake_saved'"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM idempotency_records WHERE operation = 'save_patient_intake'"
        ).fetchone()[0] == 0


def test_patient_intake_and_record_hide_foreign_cases(
    repository: Repository,
    service: CaseService,
) -> None:
    owner, case = _owned_case(repository, suffix="a")
    foreign = _patient(repository, suffix="b")

    with pytest.raises(ProblemException) as save_error:
        service.save_patient_intake(
            case.id,
            foreign.id,
            "腹痛",
            0,
            idempotency_key="intake-foreign-001",
        )
    assert _problem_code(save_error) == "RESOURCE_NOT_FOUND"

    service.save_patient_intake(
        case.id,
        owner.id,
        "腹痛",
        0,
        idempotency_key="intake-owner-001",
    )
    with pytest.raises(ProblemException) as read_error:
        service.get_patient_medical_record(case.id, foreign.id)
    assert _problem_code(read_error) == "RESOURCE_NOT_FOUND"


def test_patient_intake_is_draft_only_but_saved_record_remains_readable(
    repository: Repository,
    service: CaseService,
) -> None:
    patient, case = _owned_case(repository)
    record = service.save_patient_intake(
        case.id,
        patient.id,
        "饭后上腹不适",
        0,
        idempotency_key="intake-state-001",
    )
    with repository.transaction() as connection:
        connection.execute(
            """UPDATE cases SET status = 'waiting', analysis_status = 'succeeded'
               WHERE id = ?""",
            (case.id,),
        )

    with pytest.raises(ProblemException) as state_error:
        service.save_patient_intake(
            case.id,
            patient.id,
            "状态改变后不能覆盖",
            record.revision,
            idempotency_key="intake-state-002",
        )
    assert _problem_code(state_error) == "INVALID_STATE_TRANSITION"
    assert service.get_patient_medical_record(case.id, patient.id).chief_complaint == (
        "饭后上腹不适"
    )


@pytest.mark.parametrize(
    "complaint",
    [None, "", "   ", "症" * 501],
)
def test_patient_intake_rejects_invalid_complaint_and_source_metadata(
    repository: Repository,
    service: CaseService,
    complaint: object,
) -> None:
    patient, case = _owned_case(repository)

    with pytest.raises(ProblemException) as invalid_complaint:
        service.save_patient_intake(
            case.id,
            patient.id,
            complaint,  # type: ignore[arg-type]
            0,
            idempotency_key="intake-invalid-001",
        )
    assert _problem_code(invalid_complaint) == "VALIDATION_ERROR"

    with pytest.raises(ProblemException) as invalid_source:
        service.save_patient_intake(
            case.id,
            patient.id,
            "腹痛",
            0,
            idempotency_key="intake-invalid-002",
            source="audio",  # type: ignore[arg-type]
        )
    assert _problem_code(invalid_source) == "VALIDATION_ERROR"

    with pytest.raises(ProblemException) as invalid_transcription:
        service.save_patient_intake(
            case.id,
            patient.id,
            "腹痛",
            0,
            idempotency_key="intake-invalid-003",
            source="voice",
            transcription_id="not-a-uuid",
        )
    assert _problem_code(invalid_transcription) == "VALIDATION_ERROR"

    with pytest.raises(ProblemException) as missing_voice_transcription:
        service.save_patient_intake(
            case.id,
            patient.id,
            "腹痛",
            0,
            idempotency_key="intake-invalid-004",
            source="voice",
        )
    assert _problem_code(missing_voice_transcription) == "VALIDATION_ERROR"

    with pytest.raises(ProblemException) as text_with_transcription:
        service.save_patient_intake(
            case.id,
            patient.id,
            "腹痛",
            0,
            idempotency_key="intake-invalid-005",
            source="text",
            transcription_id=str(uuid4()),
        )
    assert _problem_code(text_with_transcription) == "VALIDATION_ERROR"
    assert repository.get_case(case.id).revision == 0  # type: ignore[union-attr]


def test_patient_medical_record_requires_saved_intake_and_is_strict(
    repository: Repository,
    service: CaseService,
) -> None:
    patient, case = _owned_case(repository)
    with pytest.raises(ProblemException) as missing:
        service.get_patient_medical_record(case.id, patient.id)
    assert _problem_code(missing) == "RESOURCE_NOT_FOUND"

    saved = service.save_patient_intake(
        case.id,
        patient.id,
        "  腹痛两天  ",
        0,
        idempotency_key="intake-strict-001",
    )
    assert saved.chief_complaint == "腹痛两天"
    with pytest.raises(ValidationError):
        PatientMedicalRecord(
            **saved.model_dump(),
            status="draft",
        )
