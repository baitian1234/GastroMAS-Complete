from __future__ import annotations

import importlib
import importlib.util
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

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
from gastromas_api.api_models import AnswersView, DoctorCaseDetailView, DoctorQueueView
from gastromas_api.auth import AuthError, PatientPrincipal
from gastromas_api.contracts import PatientAnalysisJobView, PatientCaseView
from gastromas_api.projections import ProjectionError
from gastromas_api.repository import ConsultationDraft, Repository
from gastromas_api.service import CaseService


def test_projection_assembler_public_contract_exists() -> None:
    spec = importlib.util.find_spec("gastromas_api.assembler")

    assert spec is not None
    module = importlib.import_module("gastromas_api.assembler")
    assembler_type = getattr(module, "ProjectionAssembler", None)
    assert assembler_type is not None
    assert {
        "build_patient_case",
        "build_patient_answers",
        "build_patient_job",
        "build_doctor_queue",
        "build_doctor_case",
    } <= set(dir(assembler_type))


def test_patient_answers_and_revision_are_assembled_from_one_snapshot(
    repository: Repository,
    assembler,
) -> None:
    service = CaseService(repository)
    case = service.create_case("web", "create-answer-snapshot")
    saved = service.save_answers(
        case.id,
        VALID_ANSWERS,
        case.revision,
        idempotency_key="save-answer-snapshot",
    )

    view = assembler.build_patient_answers(saved.id, _principal(saved.id))

    assert isinstance(view, AnswersView)
    assert view.revision == saved.revision
    assert view.updated_at == saved.updated_at
    assert [item.question_id for item in view.answers] == list(VALID_ANSWERS)


NOW = datetime(2026, 7, 12, 9, 30, tzinfo=UTC)
DOCTOR_ID = "doctor-001"
VALID_ANSWERS: dict[str, object] = {
    "age": 68,
    "sex": "female",
    "chief_complaint": "联系人手机号13800138000，腹痛并呕血",
    "duration": "d1_3",
    "red_flags": ["hematemesis"],
    "medical_history": "姓名：张三，既往胃溃疡",
    "medication": "long_term",
    "medication_details": "阿司匹林每日一次",
    "additional_information": "家属电话13900139000",
}


@pytest.fixture
def repository(tmp_path: Path) -> Repository:
    return Repository(tmp_path / "gastromas.sqlite3")


@pytest.fixture
def assembler(repository: Repository):
    from gastromas_api.assembler import ProjectionAssembler

    return ProjectionAssembler(repository)


def _principal(case_id: str) -> PatientPrincipal:
    return PatientPrincipal(
        session_id=str(uuid4()),
        case_id=case_id,
        channel="web",
        expires_at=NOW + timedelta(hours=1),
    )


def _analysis(case_id: str, *, needs_review: bool = False) -> AnalysisResult:
    actions = CriticActions(
        rollback_required=needs_review,
        rewrite_required=needs_review,
    )
    return AnalysisResult(
        case_id=case_id,
        evidence=EvidenceStageOutput(
            evidence_nodes=[],
            missing_key_evidence=["血常规结果"],
        ),
        mechanisms=MechanismStageOutput(
            mechanisms=[],
            uncertainties=["仍需医生查体"],
        ),
        decisions=DiagnosisStageOutput(
            diagnoses=["待医生评估的消化道出血"],
            differential_diagnoses=[],
            recommended_exams=["胃镜检查"],
            management=["尽快线下就医"],
            triage_departments=["消化内科"],
            reasoning_paths=[],
        ),
        critic=CriticStageOutput(
            flags=[],
            missing_info=["血常规结果"],
            actions=actions,
            can_conclude=not needs_review,
        ),
        review_recommendations=actions,
        needs_clinician_review=needs_review,
        provenance=AnalysisProvenance(
            agent_version="agent-v1",
            prompt_version="prompt-v1",
            provider="test-provider",
            provider_model="test-model",
            provider_api_version="protocol-v1",
            kg_version="kg-v1",
            index_version="index-v1",
            embedder_version="embedder-v1",
            retrieval_used=True,
        ),
        knowledge_citations=[],
        generated_at=NOW,
    )


def _submitted(
    repository: Repository,
    *,
    answers: dict[str, object] | None = None,
    source: str = "web",
) -> tuple[CaseService, object]:
    service = CaseService(repository)
    suffix = uuid4().hex
    case = service.create_case(source, f"create-{suffix}")  # type: ignore[arg-type]
    saved = service.save_answers(
        case.id,
        answers or VALID_ANSWERS,
        case.revision,
        idempotency_key=f"answers-{suffix}",
    )
    submitted = service.submit(
        case.id,
        f"submit-{suffix}",
        expected_revision=saved.revision,
    )
    return service, submitted


def _succeeded(
    repository: Repository,
    *,
    needs_review: bool = False,
) -> tuple[CaseService, object]:
    service, submitted = _submitted(repository)
    job = repository.claim_next_job("worker-001", lease_seconds=60)
    assert job is not None and job.claim_token is not None
    repository.update_job_progress(
        job.id,
        "finalizing",
        95,
        worker_id="worker-001",
        claim_token=job.claim_token,
    )
    case = repository.finish_job(
        job.id,
        _analysis(submitted.case.id, needs_review=needs_review),
        worker_id="worker-001",
        claim_token=job.claim_token,
    )
    return service, case


def test_patient_authorization_happens_before_any_case_detail_load(
    repository: Repository,
    assembler,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    own = repository.create_case(source="web")
    foreign = repository.create_case(source="web")

    def forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("foreign case detail was loaded")

    monkeypatch.setattr(repository, "get_case", forbidden)

    with pytest.raises(AuthError, match="RESOURCE_NOT_FOUND") as exc_info:
        assembler.build_patient_case(foreign.id, _principal(own.id))

    assert exc_info.value.code == "RESOURCE_NOT_FOUND"


@pytest.mark.parametrize(
    "bad_id",
    ["not-a-uuid", "00000000-0000-0000-0000-000000000000", ""],
)
def test_malformed_patient_case_and_job_ids_share_the_missing_resource_error(
    repository: Repository,
    assembler,
    bad_id: str,
) -> None:
    case = repository.create_case(source="web")
    principal = _principal(case.id)

    with pytest.raises(AuthError) as case_error:
        assembler.build_patient_case(bad_id, principal)
    with pytest.raises(AuthError) as job_error:
        assembler.build_patient_job(bad_id, principal)

    assert case_error.value.code == job_error.value.code == "RESOURCE_NOT_FOUND"


def test_patient_job_query_is_case_scoped_and_never_uses_unscoped_job_load(
    repository: Repository,
    assembler,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, first = _submitted(repository)
    _, second = _submitted(repository, source="mini")

    def forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("unscoped job load was used")

    monkeypatch.setattr(repository, "get_job", forbidden)

    with pytest.raises(AuthError, match="RESOURCE_NOT_FOUND"):
        assembler.build_patient_job(second.job.id, _principal(first.case.id))


def test_pending_patient_case_maps_current_job_without_loading_analysis(
    repository: Repository,
    assembler,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, submitted = _submitted(repository)

    def forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("analysis was loaded before success")

    monkeypatch.setattr(repository, "get_analysis_for_job", forbidden)

    view = assembler.build_patient_case(
        submitted.case.id,
        _principal(submitted.case.id),
    )

    assert isinstance(view, PatientCaseView)
    assert view.analysis_status == "queued"
    assert view.job is not None
    assert view.job.id == submitted.job.id
    assert view.job.stage == "queued"


def test_non_succeeded_current_job_with_stored_analysis_fails_without_loading_it(
    repository: Repository,
    assembler,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, submitted = _submitted(repository)
    with repository.transaction() as connection:
        connection.execute(
            """INSERT INTO analyses(case_id, job_id, result_json, created_at)
               VALUES (?, ?, ?, ?)""",
            (
                submitted.case.id,
                submitted.job.id,
                json.dumps({"must": "not be loaded"}),
                NOW.isoformat(),
            ),
        )

    def forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("non-succeeded analysis payload was loaded")

    monkeypatch.setattr(repository, "get_analysis_for_job", forbidden)

    with pytest.raises(ProjectionError, match="PROJECTION_STATE_INVALID"):
        assembler.build_patient_case(
            submitted.case.id,
            _principal(submitted.case.id),
        )


def test_patient_projection_rebuilds_redacted_story_safety_and_preparation(
    repository: Repository,
    assembler,
) -> None:
    _, case = _succeeded(repository)

    view = assembler.build_patient_case(case.id, _principal(case.id))
    payload = view.model_dump(mode="json")

    assert isinstance(view, PatientCaseView)
    assert view.urgency == "emergency"
    assert view.department == "急诊科"
    assert view.department_code == "emergency"
    assert view.job is not None and view.job.stage == "succeeded"
    assert set(view.preparation) >= {
        "携带既往检查和用药记录",
        "携带当前用药清单",
        "如医疗机构已明确通知，请按要求空腹",
        "如行动不便，请安排家属陪同就医",
    }
    serialized = json.dumps(payload, ensure_ascii=False)
    assert "13800138000" not in serialized
    assert "13900139000" not in serialized
    assert "张三" not in serialized
    assert not ({"raw_case_text", "redacted_case_text", "answers"} & set(payload))


def test_patient_job_returns_only_the_coarse_public_contract(
    repository: Repository,
    assembler,
) -> None:
    _, submitted = _submitted(repository)

    view = assembler.build_patient_job(
        submitted.job.id,
        _principal(submitted.case.id),
    )
    payload = view.model_dump(mode="json")

    assert isinstance(view, PatientAnalysisJobView)
    assert set(payload) == {
        "id",
        "status",
        "stage",
        "progress",
        "error",
        "created_at",
        "updated_at",
    }
    assert not ({"case_id", "attempt_count", "claimed_by", "claim_token"} & set(payload))


def test_doctor_queue_applies_strict_filters_ownership_and_fixed_bound(
    repository: Repository,
    assembler,
) -> None:
    with repository.transaction() as connection:
        for index in range(205):
            record = repository.create_case(source="web", connection=connection)
            job_id = str(uuid4())
            connection.execute(
                """INSERT INTO analysis_jobs(
                       id, case_id, status, stage, progress, attempt_count,
                       max_attempts, claimed_by, claim_token, lease_expires_at,
                       error, created_at, updated_at
                   ) VALUES (?, ?, 'succeeded', 'succeeded', 100, 1, 3,
                             'worker-001', NULL, NULL, NULL, ?, ?)""",
                (job_id, record.id, NOW.isoformat(), NOW.isoformat()),
            )
            connection.execute(
                """INSERT INTO analyses(case_id, job_id, result_json, created_at)
                   VALUES (?, ?, ?, ?)""",
                (
                    record.id,
                    job_id,
                    json.dumps(
                        _analysis(record.id).model_dump(mode="json"),
                        ensure_ascii=False,
                    ),
                    NOW.isoformat(),
                ),
            )
            connection.execute(
                """UPDATE cases SET status = 'waiting',
                       analysis_status = 'succeeded', base_urgency = ?,
                       chief_complaint = ?, current_job_id = ?, updated_at = ?
                       WHERE id = ?""",
                (
                    "priority" if index % 2 else "routine",
                    f"腹痛{index}",
                    job_id,
                    (NOW + timedelta(seconds=index)).isoformat(),
                    record.id,
                ),
            )
        other = repository.create_case(source="web", connection=connection)
        connection.execute(
            """UPDATE cases SET status = 'completed', analysis_status = 'succeeded',
                   claimed_by = 'doctor-other' WHERE id = ?""",
            (other.id,),
        )

    all_items = assembler.build_doctor_queue(DOCTOR_ID)
    priority_items = assembler.build_doctor_queue(
        DOCTOR_ID,
        status="waiting",
        urgency="priority",
    )

    assert isinstance(all_items, DoctorQueueView)
    assert len(all_items.items) == 200
    assert len(priority_items.items) == 102
    assert all(item.status == "waiting" for item in priority_items.items)
    assert all(item.urgency == "priority" for item in priority_items.items)
    assert all(item.id != other.id for item in all_items.items)
    assert all(
        set(item.model_dump())
        == {
            "id",
            "status",
            "analysis_status",
            "urgency",
            "display_name",
            "age",
            "sex",
            "chief_complaint",
            "updated_at",
            "revision",
        }
        for item in all_items.items
    )


@pytest.mark.parametrize(
    ("status", "urgency"),
    [("draft", None), (None, "critical"), (1, None)],
)
def test_doctor_queue_rejects_filters_outside_literal_allowlists(
    assembler,
    status: object,
    urgency: object,
) -> None:
    with pytest.raises(ProjectionError, match="PROJECTION_FILTER_INVALID"):
        assembler.build_doctor_queue(
            DOCTOR_ID,
            status=status,  # type: ignore[arg-type]
            urgency=urgency,  # type: ignore[arg-type]
        )


def test_doctor_cannot_load_another_doctors_claimed_case(
    repository: Repository,
    assembler,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, case = _succeeded(repository)
    claimed = service.start_consultation(
        case.id,
        DOCTOR_ID,
        "start-consultation",
        expected_revision=case.revision,
    )

    def forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("unauthorized doctor loaded sensitive detail")

    monkeypatch.setattr(repository, "get_answers", forbidden)
    monkeypatch.setattr(repository, "get_analysis_for_job", forbidden)
    monkeypatch.setattr(repository, "get_consultation", forbidden)
    monkeypatch.setattr(repository, "get_case_owner_profile", forbidden)
    monkeypatch.setattr(repository, "get_present_illness", forbidden)
    monkeypatch.setattr(repository, "list_clarification_exchanges", forbidden)

    with pytest.raises(AuthError, match="RESOURCE_NOT_FOUND") as exc_info:
        assembler.build_doctor_case(claimed.id, "doctor-other")

    assert exc_info.value.code == "RESOURCE_NOT_FOUND"


def test_doctor_detail_assembles_real_sqlite_analysis_consultation_and_safe_revisions(
    repository: Repository,
    assembler,
) -> None:
    service, case = _succeeded(repository)
    started = service.start_consultation(
        case.id,
        DOCTOR_ID,
        "start-consultation",
        expected_revision=case.revision,
    )
    completed = service.complete(
        case.id,
        ConsultationDraft(
            doctor_id=DOCTOR_ID,
            transcript=["医生：请描述症状。", "患者：腹痛并呕血。"],
            doctor_notes="等待血常规。",
            assessment="考虑消化道出血。",
            plan="完善胃镜检查。",
        ),
        started.revision,
        "complete-consultation",
    )
    service.revise(
        case.id,
        field="assessment",
        next_value="消化道出血待检查确认。",
        reason="补充鉴别范围",
        actor=DOCTOR_ID,
        expected_revision=completed.revision,
        idempotency_key="revise-assessment",
    )

    detail = assembler.build_doctor_case(case.id, DOCTOR_ID)
    payload = detail.model_dump(mode="json")

    assert isinstance(detail, DoctorCaseDetailView)
    assert detail.case.id == case.id
    assert detail.case.job is not None and detail.case.job.stage == "succeeded"
    assert detail.case.candidate_directions == ["待医生评估的消化道出血"]
    assert detail.case.consultation.assessment == "消化道出血待检查确认。"
    assert len(detail.revisions) == 1
    assert detail.revisions[0].reason == "补充鉴别范围"
    revision_payload = payload["revisions"][0]
    serialized = json.dumps(payload, ensure_ascii=False)
    assert "13800138000" not in serialized
    assert "13900139000" not in serialized
    assert "张三" not in serialized
    assert "[手机号已隐藏]" in serialized
    assert "actor" not in revision_payload
    assert "case_id" not in revision_payload
    assert not ({"raw_case_text", "redacted_case_text", "result_json"} & set(payload))


def test_doctor_detail_includes_present_illness_and_prompt_ordered_history(
    repository: Repository,
    assembler,
) -> None:
    _service, case = _succeeded(repository)
    prompts = [
        {
            "id": "pain_location",
            "dimension": "location",
            "prompt_text": "疼痛具体位于哪里？",
            "expects": "free_text",
            "options": [],
        },
        {
            "id": "other_symptoms",
            "dimension": "associated",
            "prompt_text": "还伴有哪些症状？",
            "expects": "free_text",
            "options": [],
        },
    ]
    answers = [{"prompt_id": "pain_location", "value": "右下腹"}]
    with repository.transaction() as connection:
        repository.upsert_present_illness(
            case.id,
            "右下腹疼痛十二小时，伴轻微恶心。",
            updated_at=NOW,
            connection=connection,
        )
        repository.insert_clarification_exchange(
            case_id=case.id,
            round=1,
            prompts_json=json.dumps(prompts, ensure_ascii=False),
            answers_json=json.dumps(answers, ensure_ascii=False),
            appended_present_illness="问答正文",
            created_at=NOW,
            connection=connection,
        )

    detail = assembler.build_doctor_case(case.id, DOCTOR_ID)

    assert detail.patient_name is None
    assert detail.present_illness == "右下腹疼痛十二小时，伴轻微恶心。"
    assert [item.model_dump() for item in detail.clarification_history] == [
        {
            "round": 1,
            "prompt_answers": [
                {
                    "prompt_id": "pain_location",
                    "prompt_text": "疼痛具体位于哪里？",
                    "answer_text": "右下腹",
                },
                {
                    "prompt_id": "other_symptoms",
                    "prompt_text": "还伴有哪些症状？",
                    "answer_text": None,
                },
            ],
        }
    ]


def test_approved_assigned_formal_doctor_sees_only_patient_display_name(
    repository: Repository,
    assembler,
) -> None:
    patient, _patient_profile = repository.create_patient_account(
        username="patient-emr",
        username_normalized="patient-emr",
        password_hash="test-password-hash",
        display_name="测试患儿",
        phone="13800000001",
        birth_date="2020-01-01",
        sex="男",
        emergency_contact_name=None,
        emergency_contact_phone=None,
    )
    doctor, _doctor_profile = repository.create_doctor_account(
        username="doctor-emr",
        username_normalized="doctor-emr",
        password_hash="test-password-hash",
        display_name="测试医生",
        phone="13900000001",
        license_number="TEST-EMR-001",
        department_code="gastroenterology",
        title="主治医师",
        specialties=("腹痛",),
        bio="测试",
        verification_status="approved",
        accepting_cases=True,
    )
    service = CaseService(repository)
    case = repository.create_case_for_patient(patient_id=patient.id, source="web")
    saved = service.save_answers(
        case.id,
        VALID_ANSWERS,
        case.revision,
        idempotency_key="formal-emr-answers",
    )
    submitted = service.submit(
        case.id,
        "formal-emr-submit",
        expected_revision=saved.revision,
    )
    job = repository.claim_next_job("formal-emr-worker", lease_seconds=60)
    assert job is not None and job.claim_token is not None
    repository.update_job_progress(
        job.id,
        "finalizing",
        95,
        worker_id="formal-emr-worker",
        claim_token=job.claim_token,
    )
    repository.finish_job(
        job.id,
        _analysis(submitted.case.id),
        worker_id="formal-emr-worker",
        claim_token=job.claim_token,
    )

    detail = assembler.build_doctor_case(case.id, doctor.id)
    assert detail.patient_name == "测试患儿"
    serialized = json.dumps(detail.model_dump(mode="json"), ensure_ascii=False)
    assert "13800000001" not in serialized

    with repository.transaction() as connection:
        connection.execute(
            "UPDATE doctor_profiles SET verification_status = 'pending' WHERE account_id = ?",
            (doctor.id,),
        )
    assert assembler.build_doctor_case(case.id, doctor.id).patient_name is None


@pytest.mark.parametrize(
    ("prompts_json", "answers_json"),
    [
        (
            '[{"id":"dup","dimension":"other","prompt_text":"甲？","expects":"free_text","options":[]},'
            '{"id":"dup","dimension":"other","prompt_text":"乙？","expects":"free_text","options":[]}]',
            "[]",
        ),
        (
            '[{"id":"known","dimension":"other","prompt_text":"甲？","expects":"free_text","options":[]}]',
            '[{"prompt_id":"unknown","value":"答案"}]',
        ),
        ("not-json", "[]"),
    ],
)
def test_doctor_clarification_history_fails_closed_on_malformed_storage(
    repository: Repository,
    assembler,
    prompts_json: str,
    answers_json: str,
) -> None:
    _service, case = _succeeded(repository)
    with repository.transaction() as connection:
        repository.insert_clarification_exchange(
            case_id=case.id,
            round=1,
            prompts_json=prompts_json,
            answers_json=answers_json,
            appended_present_illness="",
            created_at=NOW,
            connection=connection,
        )

    with pytest.raises(ProjectionError, match="PROJECTION_STATE_INVALID"):
        assembler.build_doctor_case(case.id, DOCTOR_ID)


def test_needs_review_status_is_exact_before_during_and_after_consultation(
    repository: Repository,
    assembler,
) -> None:
    service, case = _succeeded(repository, needs_review=True)

    waiting = assembler.build_doctor_case(case.id, DOCTOR_ID)
    started = service.start_consultation(
        case.id,
        DOCTOR_ID,
        "start-needs-review",
        expected_revision=case.revision,
    )
    consulting = assembler.build_doctor_case(case.id, DOCTOR_ID)
    completed = service.complete(
        case.id,
        ConsultationDraft(
            doctor_id=DOCTOR_ID,
            assessment="已复核。",
            plan="继续随访。",
        ),
        started.revision,
        "complete-needs-review",
    )
    done = assembler.build_doctor_case(case.id, DOCTOR_ID)

    assert waiting.case.status == "needs_clinician_review"
    assert consulting.case.status == "in_consultation"
    assert done.case.status == "completed"
    assert completed.status == "completed"


@pytest.mark.parametrize(
    ("needs_review", "corrupt_status"),
    [(False, "needs_clinician_review"), (True, "waiting")],
)
def test_unclaimed_succeeded_status_must_match_analysis_review_flag(
    repository: Repository,
    assembler,
    needs_review: bool,
    corrupt_status: str,
) -> None:
    _, case = _succeeded(repository, needs_review=needs_review)
    with repository.transaction() as connection:
        connection.execute(
            "UPDATE cases SET status = ? WHERE id = ?",
            (corrupt_status, case.id),
        )

    with pytest.raises(ProjectionError, match="PROJECTION_STATE_INVALID"):
        assembler.build_patient_case(case.id, _principal(case.id))


def test_non_draft_case_requires_all_required_answers_and_matching_case_fields(
    repository: Repository,
    assembler,
) -> None:
    _, submitted = _submitted(repository)
    with repository.transaction() as connection:
        connection.execute(
            "DELETE FROM answers WHERE case_id = ? AND question_id = 'duration'",
            (submitted.case.id,),
        )

    with pytest.raises(ProjectionError, match="PROJECTION_STATE_INVALID"):
        assembler.build_patient_case(
            submitted.case.id,
            _principal(submitted.case.id),
        )


def test_emr_only_projection_allows_core_profile_and_complaint_without_questionnaire(
    repository: Repository,
) -> None:
    from gastromas_api.assembler import ProjectionAssembler

    _, submitted = _submitted(repository)
    with repository.transaction() as connection:
        connection.execute(
            """DELETE FROM answers
               WHERE case_id = ?
                 AND question_id NOT IN ('age', 'sex', 'chief_complaint')""",
            (submitted.case.id,),
        )

    assembler = ProjectionAssembler(
        repository,
        questionnaire_required=False,
    )
    view = assembler.build_patient_case(
        submitted.case.id,
        _principal(submitted.case.id),
    )

    assert view.id == submitted.case.id
    assert view.analysis_status == "queued"


@pytest.mark.parametrize(
    ("column", "value"),
    [("age", 7), ("sex", "男"), ("chief_complaint", "被篡改的主诉")],
)
def test_denormalized_case_fields_must_match_canonical_answers(
    repository: Repository,
    assembler,
    column: str,
    value: object,
) -> None:
    _, submitted = _submitted(repository)
    with repository.transaction() as connection:
        connection.execute(
            f"UPDATE cases SET {column} = ? WHERE id = ?",
            (value, submitted.case.id),
        )

    with pytest.raises(ProjectionError, match="PROJECTION_STATE_INVALID"):
        assembler.build_patient_case(
            submitted.case.id,
            _principal(submitted.case.id),
        )


def test_draft_with_orphan_job_fails_closed(
    repository: Repository,
    assembler,
) -> None:
    case = repository.create_case(source="web")
    with repository.transaction() as connection:
        connection.execute(
            """INSERT INTO analysis_jobs(
                   id, case_id, status, stage, progress, attempt_count,
                   max_attempts, claimed_by, claim_token, lease_expires_at,
                   error, created_at, updated_at
               ) VALUES (?, ?, 'queued', 'queued', 0, 0, 3, NULL, NULL,
                         NULL, NULL, ?, ?)""",
            (str(uuid4()), case.id, NOW.isoformat(), NOW.isoformat()),
        )

    with pytest.raises(ProjectionError, match="PROJECTION_STATE_INVALID"):
        assembler.build_patient_case(case.id, _principal(case.id))


def test_queue_redacts_full_complaint_before_public_truncation(
    repository: Repository,
    assembler,
) -> None:
    service, case = _succeeded(repository)
    del service
    complaint = "甲" * 294 + "13800138000" + "乙" * 50
    with repository.transaction() as connection:
        connection.execute(
            "UPDATE cases SET chief_complaint = ? WHERE id = ?",
            (complaint, case.id),
        )

    queue = assembler.build_doctor_queue(DOCTOR_ID)

    assert len(queue.items) == 1
    assert len(queue.items[0].chief_complaint) <= 300
    assert "13800138000" not in queue.items[0].chief_complaint
    assert "[手机号已隐藏]" in queue.items[0].chief_complaint


def test_queue_fails_closed_on_authorized_row_with_invalid_state(
    repository: Repository,
    assembler,
) -> None:
    _, case = _succeeded(repository)
    with repository.transaction() as connection:
        connection.execute(
            "UPDATE cases SET analysis_status = 'failed' WHERE id = ?",
            (case.id,),
        )

    with pytest.raises(ProjectionError, match="PROJECTION_STATE_INVALID"):
        assembler.build_doctor_queue(DOCTOR_ID)


def test_succeeded_queue_row_requires_matching_analysis_metadata(
    repository: Repository,
    assembler,
) -> None:
    _, case = _succeeded(repository)
    with repository.transaction() as connection:
        connection.execute(
            "DELETE FROM analyses WHERE case_id = ?",
            (case.id,),
        )

    with pytest.raises(ProjectionError, match="PROJECTION_STATE_INVALID"):
        assembler.build_doctor_queue(DOCTOR_ID)


def test_analyzing_queue_row_rejects_stale_analysis_from_any_prior_job(
    repository: Repository,
    assembler,
) -> None:
    _, submitted = _submitted(repository)
    old_job_id = str(uuid4())
    with repository.transaction() as connection:
        connection.execute(
            """INSERT INTO analysis_jobs(
                   id, case_id, status, stage, progress, attempt_count,
                   max_attempts, claimed_by, claim_token, lease_expires_at,
                   error, created_at, updated_at
               ) VALUES (?, ?, 'succeeded', 'succeeded', 100, 1, 3,
                         'worker-old', NULL, NULL, NULL, ?, ?)""",
            (
                old_job_id,
                submitted.case.id,
                NOW.isoformat(),
                NOW.isoformat(),
            ),
        )
        connection.execute(
            """INSERT INTO analyses(case_id, job_id, result_json, created_at)
               VALUES (?, ?, ?, ?)""",
            (
                submitted.case.id,
                old_job_id,
                json.dumps(
                    _analysis(submitted.case.id).model_dump(mode="json"),
                    ensure_ascii=False,
                ),
                NOW.isoformat(),
            ),
        )

    with pytest.raises(ProjectionError, match="PROJECTION_STATE_INVALID"):
        assembler.build_doctor_queue(DOCTOR_ID)


def test_in_consultation_rejects_completed_timestamp(
    repository: Repository,
    assembler,
) -> None:
    service, case = _succeeded(repository)
    started = service.start_consultation(
        case.id,
        DOCTOR_ID,
        "start-timeline",
        expected_revision=case.revision,
    )
    with repository.transaction() as connection:
        connection.execute(
            "UPDATE consultations SET completed_at = ? WHERE case_id = ?",
            (
                (NOW + timedelta(minutes=1)).isoformat(),
                started.id,
            ),
        )

    with pytest.raises(ProjectionError, match="PROJECTION_STATE_INVALID"):
        assembler.build_doctor_case(started.id, DOCTOR_ID)


def test_consultation_transcript_budget_is_revalidated_on_read(
    repository: Repository,
    assembler,
) -> None:
    service, case = _succeeded(repository)
    started = service.start_consultation(
        case.id,
        DOCTOR_ID,
        "start-transcript-budget",
        expected_revision=case.revision,
    )
    with repository.transaction() as connection:
        connection.execute(
            "UPDATE consultations SET transcript_json = ? WHERE case_id = ?",
            (
                json.dumps(["甲" * 2_001], ensure_ascii=False),
                started.id,
            ),
        )

    with pytest.raises(ProjectionError, match="PROJECTION_STATE_INVALID"):
        assembler.build_doctor_case(started.id, DOCTOR_ID)


def test_completed_at_cannot_follow_saved_at(
    repository: Repository,
    assembler,
) -> None:
    service, case = _succeeded(repository)
    started = service.start_consultation(
        case.id,
        DOCTOR_ID,
        "start-reverse-time",
        expected_revision=case.revision,
    )
    service.complete(
        case.id,
        ConsultationDraft(
            doctor_id=DOCTOR_ID,
            assessment="已完成。",
            plan="继续随访。",
        ),
        started.revision,
        "complete-reverse-time",
    )
    with repository.transaction() as connection:
        consultation = repository.get_consultation(case.id, connection=connection)
        assert consultation is not None
        connection.execute(
            "UPDATE consultations SET completed_at = ? WHERE case_id = ?",
            (
                (consultation.saved_at + timedelta(seconds=1)).isoformat(),
                case.id,
            ),
        )

    with pytest.raises(ProjectionError, match="PROJECTION_STATE_INVALID"):
        assembler.build_doctor_case(case.id, DOCTOR_ID)


def test_completed_consultation_and_revision_timeline_fail_closed(
    repository: Repository,
    assembler,
) -> None:
    service, case = _succeeded(repository)
    started = service.start_consultation(
        case.id,
        DOCTOR_ID,
        "start-revision-time",
        expected_revision=case.revision,
    )
    completed = service.complete(
        case.id,
        ConsultationDraft(
            doctor_id=DOCTOR_ID,
            assessment="初始判断",
            plan="初始计划",
        ),
        started.revision,
        "complete-revision-time",
    )
    revision = service.revise(
        case.id,
        field="assessment",
        next_value="第一次修订",
        reason="首次复核",
        actor=DOCTOR_ID,
        expected_revision=completed.revision,
        idempotency_key="revision-time-one",
    )
    with repository.transaction() as connection:
        consultation = repository.get_consultation(case.id, connection=connection)
        assert consultation is not None and consultation.completed_at is not None
        connection.execute(
            "UPDATE revisions SET created_at = ? WHERE id = ?",
            (
                (consultation.completed_at - timedelta(seconds=1)).isoformat(),
                revision.id,
            ),
        )

    with pytest.raises(ProjectionError, match="PROJECTION_STATE_INVALID"):
        assembler.build_doctor_case(case.id, DOCTOR_ID)


def test_revision_at_exact_completion_time_is_not_after_completion(
    repository: Repository,
    assembler,
) -> None:
    service, case = _succeeded(repository)
    started = service.start_consultation(
        case.id,
        DOCTOR_ID,
        "start-revision-equal-time",
        expected_revision=case.revision,
    )
    completed = service.complete(
        case.id,
        ConsultationDraft(
            doctor_id=DOCTOR_ID,
            assessment="初始判断",
            plan="初始计划",
        ),
        started.revision,
        "complete-revision-equal-time",
    )
    revision = service.revise(
        case.id,
        field="assessment",
        next_value="第一次修订",
        reason="首次复核",
        actor=DOCTOR_ID,
        expected_revision=completed.revision,
        idempotency_key="revision-equal-time",
    )
    with repository.transaction() as connection:
        consultation = repository.get_consultation(case.id, connection=connection)
        assert consultation is not None and consultation.completed_at is not None
        connection.execute(
            "UPDATE revisions SET created_at = ? WHERE id = ?",
            (consultation.completed_at.isoformat(), revision.id),
        )

    with pytest.raises(ProjectionError, match="PROJECTION_STATE_INVALID"):
        assembler.build_doctor_case(case.id, DOCTOR_ID)


def test_revision_field_chain_and_final_value_must_match_consultation(
    repository: Repository,
    assembler,
) -> None:
    service, case = _succeeded(repository)
    started = service.start_consultation(
        case.id,
        DOCTOR_ID,
        "start-revision-chain",
        expected_revision=case.revision,
    )
    completed = service.complete(
        case.id,
        ConsultationDraft(
            doctor_id=DOCTOR_ID,
            assessment="初始判断",
            plan="初始计划",
        ),
        started.revision,
        "complete-revision-chain",
    )
    first = service.revise(
        case.id,
        field="assessment",
        next_value="第一次修订",
        reason="首次复核",
        actor=DOCTOR_ID,
        expected_revision=completed.revision,
        idempotency_key="revision-chain-one",
    )
    current = repository.get_case(case.id)
    assert current is not None
    second = service.revise(
        case.id,
        field="assessment",
        next_value="第二次修订",
        reason="再次复核",
        actor=DOCTOR_ID,
        expected_revision=current.revision,
        idempotency_key="revision-chain-two",
    )
    with repository.transaction() as connection:
        connection.execute(
            "UPDATE revisions SET previous_json = ? WHERE id = ?",
            (json.dumps("伪造的前值", ensure_ascii=False), second.id),
        )
        assert first.id != second.id

    with pytest.raises(ProjectionError, match="PROJECTION_STATE_INVALID"):
        assembler.build_doctor_case(case.id, DOCTOR_ID)


def test_revision_final_value_must_equal_current_consultation_field(
    repository: Repository,
    assembler,
) -> None:
    service, case = _succeeded(repository)
    started = service.start_consultation(
        case.id,
        DOCTOR_ID,
        "start-revision-final",
        expected_revision=case.revision,
    )
    completed = service.complete(
        case.id,
        ConsultationDraft(
            doctor_id=DOCTOR_ID,
            assessment="初始判断",
            plan="原计划",
        ),
        started.revision,
        "complete-revision-final",
    )
    service.revise(
        case.id,
        field="plan",
        next_value="修订后计划",
        reason="调整计划",
        actor=DOCTOR_ID,
        expected_revision=completed.revision,
        idempotency_key="revision-final-one",
    )
    with repository.transaction() as connection:
        connection.execute(
            "UPDATE consultations SET plan = '未记录的最终值' WHERE case_id = ?",
            (case.id,),
        )

    with pytest.raises(ProjectionError, match="PROJECTION_STATE_INVALID"):
        assembler.build_doctor_case(case.id, DOCTOR_ID)


def test_current_job_case_scope_mismatch_fails_closed(
    repository: Repository,
    assembler,
) -> None:
    _, first = _submitted(repository)
    _, second = _submitted(repository)
    with repository.transaction() as connection:
        connection.execute(
            "UPDATE cases SET current_job_id = ? WHERE id = ?",
            (second.job.id, first.case.id),
        )

    with pytest.raises(ProjectionError, match="PROJECTION_STATE_INVALID"):
        assembler.build_patient_case(first.case.id, _principal(first.case.id))


def test_missing_analysis_for_succeeded_current_job_fails_closed(
    repository: Repository,
    assembler,
) -> None:
    _, succeeded = _succeeded(repository)
    with repository.transaction() as connection:
        connection.execute(
            "DELETE FROM analyses WHERE case_id = ?",
            (succeeded.id,),
        )

    with pytest.raises(ProjectionError, match="PROJECTION_STATE_INVALID"):
        assembler.build_patient_case(succeeded.id, _principal(succeeded.id))


def test_case_status_and_current_job_state_mismatch_fails_closed(
    repository: Repository,
    assembler,
) -> None:
    _, succeeded = _succeeded(repository)
    with repository.transaction() as connection:
        connection.execute(
            "UPDATE cases SET status = 'analyzing' WHERE id = ?",
            (succeeded.id,),
        )

    with pytest.raises(ProjectionError, match="PROJECTION_STATE_INVALID"):
        assembler.build_patient_case(succeeded.id, _principal(succeeded.id))
