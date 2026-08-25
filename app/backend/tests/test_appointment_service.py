from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from gastromas_api.agent.runtime import (
    AnalysisProvenance,
    AnalysisResult,
    CriticActions,
    CriticStageOutput,
    DiagnosisStageOutput,
    EvidenceStageOutput,
    MechanismStageOutput,
)
from gastromas_api.appointment_catalog import (
    APPOINTMENT_DOCTOR_CATALOG,
    SHANGHAI_TIMEZONE,
    build_catalog_match,
)
from gastromas_api.appointments import AppointmentService
from gastromas_api.auth import PatientPrincipal
from gastromas_api.problems import ProblemException
from gastromas_api.repository import Repository, _iso


SHANGHAI = ZoneInfo(SHANGHAI_TIMEZONE)
NOW = datetime(2026, 8, 24, 0, 1, tzinfo=SHANGHAI)


def _analysis(
    case_id: str,
    *,
    departments: tuple[str, ...] = ("小儿普外科",),
    review: bool = False,
) -> AnalysisResult:
    actions = CriticActions(
        rollback_required=review,
        rewrite_required=review,
    )
    return AnalysisResult(
        case_id=case_id,
        evidence=EvidenceStageOutput(evidence_nodes=[], missing_key_evidence=[]),
        mechanisms=MechanismStageOutput(mechanisms=[], uncertainties=[]),
        decisions=DiagnosisStageOutput(
            diagnoses=["急性阑尾炎（待排除）"],
            differential_diagnoses=["肠套叠"],
            recommended_exams=["腹部超声"],
            management=["请线下评估"],
            triage_departments=list(departments),
            reasoning_paths=[],
        ),
        critic=CriticStageOutput(
            flags=[], missing_info=[], actions=actions, can_conclude=not review,
        ),
        review_recommendations=actions,
        needs_clinician_review=review,
        provenance=AnalysisProvenance(
            agent_version="test-agent",
            prompt_version="test-prompt",
            provider="test-provider",
            provider_model="test-model",
            provider_api_version="test-protocol",
            kg_version="test-kg",
            index_version="test-index",
            embedder_version="test-embedder",
            retrieval_used=True,
        ),
        knowledge_citations=[],
        generated_at=NOW.astimezone(UTC),
    )


def _create_patient(repository: Repository, suffix: str) -> str:
    account, _profile = repository.create_patient_account(
        username=f"patient-{suffix}",
        username_normalized=f"patient-{suffix}",
        password_hash="test-password-hash",
        display_name=f"患者{suffix}",
        phone=f"138{int(suffix):08d}",
        birth_date="2020-01-01",
        sex="男",
        emergency_contact_name=None,
        emergency_contact_phone=None,
    )
    return account.id


def _seed_case(
    repository: Repository,
    patient_id: str,
    *,
    analysis: AnalysisResult | None,
    urgency: str = "routine",
) -> str:
    case = repository.create_case_for_patient(patient_id=patient_id, source="web")
    if analysis is None:
        return case.id
    if analysis.case_id != case.id:
        analysis = analysis.model_copy(update={"case_id": case.id})
    job_id = str(uuid4())
    stamp = max(NOW.astimezone(UTC), case.created_at)
    status = "needs_clinician_review" if analysis.needs_clinician_review else "waiting"
    with repository.transaction() as connection:
        connection.execute(
            """INSERT INTO analysis_jobs(
                id, case_id, status, stage, progress, attempt_count, max_attempts,
                claimed_by, claim_token, lease_expires_at, error, created_at, updated_at
            ) VALUES (?, ?, 'succeeded', 'succeeded', 100, 1, 3,
                      NULL, NULL, NULL, NULL, ?, ?)""",
            (job_id, case.id, _iso(stamp), _iso(stamp)),
        )
        connection.execute(
            "INSERT INTO analyses(case_id, job_id, result_json, created_at) VALUES (?, ?, ?, ?)",
            (
                case.id,
                job_id,
                json.dumps(analysis.model_dump(mode="json"), ensure_ascii=False),
                _iso(stamp),
            ),
        )
        connection.execute(
            """UPDATE cases SET status = ?, analysis_status = 'succeeded',
               base_urgency = ?, current_job_id = ?, revision = revision + 1,
               updated_at = ? WHERE id = ?""",
            (status, urgency, job_id, _iso(stamp), case.id),
        )
    return case.id


def _principal(patient_id: str) -> PatientPrincipal:
    return PatientPrincipal(
        session_id=str(uuid4()),
        account_id=patient_id,
        channel="web",
        expires_at=NOW.astimezone(UTC) + timedelta(hours=1),
    )


def _legacy_principal(case_id: str) -> PatientPrincipal:
    return PatientPrincipal(
        session_id=str(uuid4()),
        case_id=case_id,
        channel="web",
        expires_at=NOW.astimezone(UTC) + timedelta(hours=1),
    )


def _service(repository: Repository) -> AppointmentService:
    return AppointmentService(repository, clock=lambda: NOW)


def _first_option(service: AppointmentService, case_id: str, patient_id: str):
    options = service.get_options(case_id, _principal(patient_id))
    assert options.doctors and options.doctors[0].slots
    return options, options.doctors[0], options.doctors[0].slots[0]


def test_formal_patient_ownership_is_required_before_case_details(tmp_path: Path) -> None:
    repository = Repository(tmp_path / "ownership.sqlite3")
    owner = _create_patient(repository, "1")
    stranger = _create_patient(repository, "2")
    case_id = _seed_case(
        repository, owner, analysis=_analysis(str(uuid4())),
    )
    service = _service(repository)

    with pytest.raises(ProblemException, match="AUTHENTICATION_FAILED"):
        service.get_options(case_id, _legacy_principal(case_id))
    with pytest.raises(ProblemException, match="RESOURCE_NOT_FOUND"):
        service.get_options(case_id, _principal(stranger))
    with pytest.raises(ProblemException, match="RESOURCE_NOT_FOUND"):
        service.get_options(str(uuid4()), _principal(owner))


@pytest.mark.parametrize(
    ("analysis", "urgency"),
    [
        (None, "routine"),
        (_analysis(str(uuid4()), review=True), "routine"),
        (_analysis(str(uuid4())), "emergency"),
        (_analysis(str(uuid4()), departments=("急诊科",)), "routine"),
        (_analysis(str(uuid4()), departments=("重症医学科",)), "routine"),
        (_analysis(str(uuid4()), departments=()), "routine"),
        (_analysis(str(uuid4()), departments=("小儿外科", "小儿科")), "routine"),
    ],
)
def test_new_appointment_gate_rejects_incomplete_review_emergency_or_noncanonical(
    tmp_path: Path,
    analysis: AnalysisResult | None,
    urgency: str,
) -> None:
    repository = Repository(tmp_path / f"gate-{uuid4().hex}.sqlite3")
    patient_id = _create_patient(repository, "3")
    case_id = _seed_case(repository, patient_id, analysis=analysis, urgency=urgency)

    with pytest.raises(ProblemException, match="APPOINTMENT_NOT_AVAILABLE"):
        _service(repository).get_options(case_id, _principal(patient_id))


def test_patient_safe_emergency_projection_closes_appointment_gate(
    tmp_path: Path,
) -> None:
    repository = Repository(tmp_path / "patient-safe-emergency.sqlite3")
    patient_id = _create_patient(repository, "31")
    case_id = _seed_case(
        repository,
        patient_id,
        analysis=_analysis(str(uuid4())),
        urgency="routine",
    )
    with repository.transaction() as connection:
        connection.execute(
            """INSERT INTO answers(case_id, question_id, value_json, updated_at)
               VALUES (?, 'red_flags', ?, ?)""",
            (case_id, json.dumps(["hematemesis"]), _iso(NOW.astimezone(UTC))),
        )

    with pytest.raises(ProblemException, match="APPOINTMENT_NOT_AVAILABLE"):
        _service(repository).get_options(case_id, _principal(patient_id))


def test_support_department_is_not_available_for_initial_visit_booking(
    tmp_path: Path,
) -> None:
    repository = Repository(tmp_path / "empty-catalog.sqlite3")
    patient_id = _create_patient(repository, "4")
    case_id = _seed_case(
        repository,
        patient_id,
        analysis=_analysis(str(uuid4()), departments=("超声科",)),
    )

    with pytest.raises(ProblemException, match="APPOINTMENT_NOT_AVAILABLE"):
        _service(repository).get_options(case_id, _principal(patient_id))


def test_options_only_expose_same_department_public_catalog_and_remaining_slots(
    tmp_path: Path,
) -> None:
    repository = Repository(tmp_path / "catalog.sqlite3")
    patient_id = _create_patient(repository, "5")
    case_id = _seed_case(repository, patient_id, analysis=_analysis(str(uuid4())))

    options = _service(repository).get_options(case_id, _principal(patient_id))
    public_codes = {doctor.doctor_code for doctor in options.doctors}
    expected_codes = {
        doctor.doctor_code
        for doctor in APPOINTMENT_DOCTOR_CATALOG
        if doctor.department_code == "pediatric_general_surgery"
    }

    assert options.date.isoformat() == "2026-08-24"
    assert options.timezone == SHANGHAI_TIMEZONE
    assert options.department.model_dump() == {
        "code": "pediatric_general_surgery", "name": "小儿普外科",
    }
    assert options.visit_direction == "急性阑尾炎（待排除）"
    assert public_codes <= expected_codes
    assert public_codes
    assert all(doctor.department_name == "小儿普外科" for doctor in options.doctors)
    assert all(slot.starts_at > NOW for doctor in options.doctors for slot in doctor.slots)


def test_options_include_and_accept_slots_across_the_next_three_local_days(
    tmp_path: Path,
) -> None:
    repository = Repository(tmp_path / "three-day-slots.sqlite3")
    patient_id = _create_patient(repository, "51")
    case_id = _seed_case(repository, patient_id, analysis=_analysis(str(uuid4())))
    service = _service(repository)
    principal = _principal(patient_id)

    options = service.get_options(case_id, principal)
    local_dates = {
        slot.starts_at.astimezone(SHANGHAI).date()
        for doctor in options.doctors
        for slot in doctor.slots
    }
    later_slot = next(
        (doctor, slot)
        for doctor in options.doctors
        for slot in doctor.slots
        if slot.starts_at.astimezone(SHANGHAI).date() > NOW.date()
    )

    assert local_dates <= {
        NOW.date(),
        NOW.date() + timedelta(days=1),
        NOW.date() + timedelta(days=2),
    }
    assert len(local_dates) >= 2
    doctor, slot = later_slot
    created = service.create_appointment(
        case_id,
        principal,
        doctor_code=doctor.doctor_code,
        starts_at=slot.starts_at,
        idempotency_key="appointment-three-day-slot-0001",
    )
    assert created.appointment.starts_at == slot.starts_at


def test_creation_idempotency_and_existing_intent_status_semantics(tmp_path: Path) -> None:
    repository = Repository(tmp_path / "idempotency.sqlite3")
    patient_id = _create_patient(repository, "6")
    case_id = _seed_case(repository, patient_id, analysis=_analysis(str(uuid4())))
    service = _service(repository)
    _options, doctor, slot = _first_option(service, case_id, patient_id)
    principal = _principal(patient_id)

    created = service.create_appointment(
        case_id,
        principal,
        doctor_code=doctor.doctor_code,
        starts_at=slot.starts_at,
        idempotency_key="appointment-key-0001",
    )
    replay = service.create_appointment(
        case_id,
        principal,
        doctor_code=doctor.doctor_code,
        starts_at=slot.starts_at,
        idempotency_key="appointment-key-0001",
    )
    same_intent = service.create_appointment(
        case_id,
        principal,
        doctor_code=doctor.doctor_code,
        starts_at=slot.starts_at,
        idempotency_key="appointment-key-0002",
    )
    same_intent_replay = service.create_appointment(
        case_id,
        principal,
        doctor_code=doctor.doctor_code,
        starts_at=slot.starts_at,
        idempotency_key="appointment-key-0002",
    )

    assert created.disposition == "created"
    assert replay.disposition == "replayed"
    assert same_intent.disposition == "existing"
    assert same_intent_replay.disposition == "replayed_existing"
    assert created.http_status == replay.http_status == 201
    assert same_intent.http_status == same_intent_replay.http_status == 200
    assert (
        created.appointment
        == replay.appointment
        == same_intent.appointment
        == same_intent_replay.appointment
    )

    with pytest.raises(ProblemException, match="IDEMPOTENCY_CONFLICT"):
        service.create_appointment(
            case_id,
            principal,
            doctor_code=doctor.doctor_code,
            starts_at=slot.starts_at + timedelta(minutes=20),
            idempotency_key="appointment-key-0001",
        )

    with pytest.raises(ProblemException, match="IDEMPOTENCY_CONFLICT"):
        service.create_appointment(
            case_id,
            principal,
            doctor_code=doctor.doctor_code,
            starts_at=slot.starts_at + timedelta(minutes=20),
            idempotency_key="appointment-key-0002",
        )


def test_service_rolls_back_appointment_audit_and_idempotency_on_final_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = Repository(tmp_path / "service-rollback.sqlite3")
    patient_id = _create_patient(repository, "13")
    case_id = _seed_case(repository, patient_id, analysis=_analysis(str(uuid4())))
    service = _service(repository)
    _options, doctor, slot = _first_option(service, case_id, patient_id)

    def fail_idempotency(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("injected idempotency persistence failure")

    monkeypatch.setattr(
        repository,
        "store_patient_appointment_idempotency",
        fail_idempotency,
    )

    with pytest.raises(RuntimeError, match="injected idempotency persistence failure"):
        service.create_appointment(
            case_id,
            _principal(patient_id),
            doctor_code=doctor.doctor_code,
            starts_at=slot.starts_at,
            idempotency_key="appointment-service-rollback-0001",
        )

    with repository.connect() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM patient_appointments WHERE case_id = ?", (case_id,)
        ).fetchone()[0] == 0
        assert connection.execute(
            """SELECT COUNT(*) FROM idempotency_records
               WHERE actor = ? AND operation = 'create_appointment'
                 AND resource_id = ?""",
            (patient_id, case_id),
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM audit_events WHERE action = 'appointment_created'"
        ).fetchone()[0] == 0


def test_existing_snapshot_wins_over_later_gate_changes_and_blocks_rebooking(
    tmp_path: Path,
) -> None:
    repository = Repository(tmp_path / "historical.sqlite3")
    patient_id = _create_patient(repository, "7")
    case_id = _seed_case(repository, patient_id, analysis=_analysis(str(uuid4())))
    service = _service(repository)
    _options, doctor, slot = _first_option(service, case_id, patient_id)
    principal = _principal(patient_id)
    created = service.create_appointment(
        case_id, principal,
        doctor_code=doctor.doctor_code, starts_at=slot.starts_at,
        idempotency_key="appointment-history-0001",
    )
    with repository.transaction() as connection:
        connection.execute(
            "UPDATE cases SET base_urgency = 'emergency' WHERE id = ?", (case_id,)
        )
        analysis = repository.get_analysis(case_id, connection=connection)
        assert analysis is not None
        changed = analysis.model_copy(
            update={
                "decisions": analysis.decisions.model_copy(
                    update={"triage_departments": ["未登记的科室"]}
                ),
                "needs_clinician_review": True,
            }
        )
        connection.execute(
            "UPDATE analyses SET result_json = ? WHERE case_id = ?",
            (json.dumps(changed.model_dump(mode="json"), ensure_ascii=False), case_id),
        )

    recovered = service.get_options(case_id, principal)
    replayed = service.create_appointment(
        case_id, principal,
        doctor_code=doctor.doctor_code, starts_at=slot.starts_at,
        idempotency_key="appointment-history-0002",
    )

    assert recovered.appointment == created.appointment
    assert recovered.doctors == []
    assert recovered.department.code == created.appointment.department_code
    assert recovered.department.name == created.appointment.department_name
    assert recovered.date.isoformat() == "2026-08-24"
    assert replayed.disposition == "existing"

    with pytest.raises(ProblemException, match="APPOINTMENT_ALREADY_CONFIRMED"):
        service.create_appointment(
            case_id, principal,
            doctor_code=doctor.doctor_code,
            starts_at=slot.starts_at + timedelta(hours=1),
            idempotency_key="appointment-history-0003",
        )


def test_creation_rejects_cross_department_unknown_past_non_catalog_and_occupied_slot(
    tmp_path: Path,
) -> None:
    repository = Repository(tmp_path / "invalid-slots.sqlite3")
    first_patient = _create_patient(repository, "8")
    second_patient = _create_patient(repository, "9")
    first_case = _seed_case(repository, first_patient, analysis=_analysis(str(uuid4())))
    second_case = _seed_case(repository, second_patient, analysis=_analysis(str(uuid4())))
    service = _service(repository)
    _options, doctor, slot = _first_option(service, first_case, first_patient)
    pediatrician = next(
        item for item in APPOINTMENT_DOCTOR_CATALOG
        if item.department_code == "pediatrics"
    )

    invalid_attempts = (
        (pediatrician.doctor_code, slot.starts_at),
        ("malicious-doctor", slot.starts_at),
        (doctor.doctor_code, NOW.astimezone(UTC) - timedelta(minutes=1)),
        (doctor.doctor_code, slot.starts_at + timedelta(minutes=1)),
    )
    for index, (doctor_code, starts_at) in enumerate(invalid_attempts):
        with pytest.raises(ProblemException, match="APPOINTMENT_SLOT_UNAVAILABLE"):
            service.create_appointment(
                first_case, _principal(first_patient),
                doctor_code=doctor_code, starts_at=starts_at,
                idempotency_key=f"appointment-invalid-{index:04d}",
            )

    service.create_appointment(
        first_case, _principal(first_patient),
        doctor_code=doctor.doctor_code, starts_at=slot.starts_at,
        idempotency_key="appointment-occupied-0001",
    )
    with pytest.raises(ProblemException, match="APPOINTMENT_SLOT_UNAVAILABLE"):
        service.create_appointment(
            second_case, _principal(second_patient),
            doctor_code=doctor.doctor_code, starts_at=slot.starts_at,
            idempotency_key="appointment-occupied-0002",
        )


def test_concurrent_patients_compete_for_one_slot_without_touching_assignment_state(
    tmp_path: Path,
) -> None:
    database = tmp_path / "slot-race.sqlite3"
    setup_repository = Repository(database)
    patient_a = _create_patient(setup_repository, "10")
    patient_b = _create_patient(setup_repository, "11")
    case_a = _seed_case(setup_repository, patient_a, analysis=_analysis(str(uuid4())))
    case_b = _seed_case(setup_repository, patient_b, analysis=_analysis(str(uuid4())))
    service = _service(setup_repository)
    _options, doctor, slot = _first_option(service, case_a, patient_a)
    setup_repository.create_doctor_account(
        username="internal-doctor",
        username_normalized="internal-doctor",
        password_hash="test-password-hash",
        display_name="内部医生",
        phone="13900000000",
        license_number="INTERNAL-001",
        department_code="pediatric_surgery",
        title="主治医师",
        specialties=("腹痛",),
        bio="内部测试医生",
        verification_status="approved",
        accepting_cases=True,
    )
    with setup_repository.connect() as connection:
        before = {
            "assignments": connection.execute(
                "SELECT * FROM case_assignments ORDER BY id"
            ).fetchall(),
            "cases": connection.execute(
                "SELECT id, claimed_by FROM cases ORDER BY id"
            ).fetchall(),
            "profiles": connection.execute(
                "SELECT account_id, max_active_cases, last_assigned_at FROM doctor_profiles ORDER BY account_id"
            ).fetchall(),
        }

    def book(patient_id: str, case_id: str, key: str):
        independent = AppointmentService(Repository(database), clock=lambda: NOW)
        try:
            return independent.create_appointment(
                case_id, _principal(patient_id),
                doctor_code=doctor.doctor_code, starts_at=slot.starts_at,
                idempotency_key=key,
            )
        except ProblemException as error:
            return error.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = tuple(
            pool.map(
                lambda args: book(*args),
                (
                    (patient_a, case_a, "appointment-race-a-0001"),
                    (patient_b, case_b, "appointment-race-b-0001"),
                ),
            )
        )

    assert sum(not isinstance(item, str) for item in results) == 1
    assert results.count("APPOINTMENT_SLOT_UNAVAILABLE") == 1
    with setup_repository.connect() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM patient_appointments"
        ).fetchone()[0] == 1
        after = {
            "assignments": connection.execute(
                "SELECT * FROM case_assignments ORDER BY id"
            ).fetchall(),
            "cases": connection.execute(
                "SELECT id, claimed_by FROM cases ORDER BY id"
            ).fetchall(),
            "profiles": connection.execute(
                "SELECT account_id, max_active_cases, last_assigned_at FROM doctor_profiles ORDER BY account_id"
            ).fetchall(),
        }
    assert after == before


def test_concurrent_same_case_different_slots_persists_exactly_one_intent(
    tmp_path: Path,
) -> None:
    database = tmp_path / "case-race.sqlite3"
    setup_repository = Repository(database)
    patient_id = _create_patient(setup_repository, "12")
    case_id = _seed_case(setup_repository, patient_id, analysis=_analysis(str(uuid4())))
    options = _service(setup_repository).get_options(case_id, _principal(patient_id))
    available = [
        (doctor.doctor_code, slot.starts_at)
        for doctor in options.doctors
        for slot in doctor.slots
    ]
    assert len(available) >= 2

    def book(intent: tuple[str, datetime], key: str):
        independent = AppointmentService(Repository(database), clock=lambda: NOW)
        try:
            return independent.create_appointment(
                case_id, _principal(patient_id),
                doctor_code=intent[0], starts_at=intent[1], idempotency_key=key,
            )
        except ProblemException as error:
            return error.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = (
            pool.submit(book, available[0], "appointment-case-race-0001"),
            pool.submit(book, available[1], "appointment-case-race-0002"),
        )
        results = tuple(future.result() for future in futures)

    assert sum(not isinstance(item, str) for item in results) == 1
    assert results.count("APPOINTMENT_ALREADY_CONFIRMED") == 1
    with setup_repository.connect() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM patient_appointments WHERE case_id = ?", (case_id,)
        ).fetchone()[0] == 1


def test_catalog_reference_slot_used_by_service_is_deterministic() -> None:
    expected = build_catalog_match(
        "pediatric_general_surgery",
        ["急性阑尾炎（待排除）"],
        now=NOW,
    )
    assert expected.doctors and expected.doctors[0].slots
