from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import ValidationError

from gastromas_api.agent.runtime import (
    AnalysisProvenance,
    AnalysisResult,
    CriticActions,
    CriticFlag,
    CriticStageOutput,
    DiagnosisStageOutput,
    EvidenceNode,
    EvidenceStageOutput,
    MechanismItem,
    MechanismStageOutput,
    ReasoningPath,
    SafeKnowledgeCitation,
)
from gastromas_api.problems import ProblemException
from gastromas_api.repository import (
    CaseRecord,
    ConsultationDraft,
    FeedbackRecord,
    Repository,
    RevisionRecord,
    SubmitResult,
)
from gastromas_api.service import CaseService


VALID_ANSWERS = {
    "chief_complaint": "腹痛两天，手机号13800138000",
    "duration": "d1_3",
    "red_flags": ["none"],
    "medication": "none",
    "age": 42,
    "sex": "unknown",
    "medical_history": "无特殊",
}
EMERGENCY_ANSWERS = {
    **VALID_ANSWERS,
    "red_flags": ["hematemesis", "unable_to_stand"],
}


@pytest.fixture
def repository(tmp_path: Path) -> Repository:
    return Repository(tmp_path / "gastromas.sqlite3")


@pytest.fixture
def service(repository: Repository) -> CaseService:
    return CaseService(repository)


def analysis_fixture(case_id: str, *, review: bool = False) -> AnalysisResult:
    actions = CriticActions(
        rollback_required=review,
        rewrite_required=review,
        trigger_followup_questions=["是否持续呕血？"] if review else [],
    )
    return AnalysisResult(
        case_id=case_id,
        evidence=EvidenceStageOutput(
            evidence_nodes=[
                EvidenceNode(
                    name="腹痛",
                    type="Symptom",
                    polarity="positive",
                    source_span="腹痛两天",
                    confidence=0.9,
                )
            ],
            missing_key_evidence=[],
        ),
        mechanisms=MechanismStageOutput(
            mechanisms=[
                MechanismItem(
                    name="炎症活动状态",
                    score=0.8,
                    supporting_evidence=["腹痛"],
                    conflicting_evidence=[],
                    reason="现有证据支持炎症过程。",
                )
            ],
            uncertainties=[],
        ),
        decisions=DiagnosisStageOutput(
            diagnoses=["待医生评估的消化系统炎症性疾病"],
            differential_diagnoses=["功能性胃肠病"],
            recommended_exams=["腹部查体"],
            management=["尽快消化内科就诊"],
            triage_departments=["消化内科"],
            reasoning_paths=[
                ReasoningPath(
                    evidence=["腹痛"],
                    mechanism="炎症活动状态",
                    decision="消化内科就诊",
                    confidence=0.7,
                )
            ],
        ),
        critic=CriticStageOutput(
            flags=(
                [CriticFlag(type="reasoning_gap", message="证据链需要复核")]
                if review
                else []
            ),
            missing_info=[],
            actions=actions,
            can_conclude=not review,
        ),
        review_recommendations=actions,
        needs_clinician_review=review,
        provenance=AnalysisProvenance(
            agent_version="agent-v1",
            prompt_version="prompt-v1",
            provider="fake",
            provider_model="fake-model",
            provider_api_version="protocol-v1",
            kg_version="kg-v1",
            index_version="index-v1",
            embedder_version="embedder-v1",
            retrieval_used=True,
        ),
        knowledge_citations=[
            SafeKnowledgeCitation(
                id="text-1",
                title="合成知识条目",
                source="local-index",
                snippet="用于测试的非真实病例知识片段。",
                kind="text_unit",
                score=0.8,
            )
        ],
        generated_at=datetime.now(UTC),
    )


def submitted_case(
    service: CaseService,
    *,
    answers: dict[str, object] | None = None,
    key_suffix: str = "1",
) -> SubmitResult:
    case = service.create_case("web", f"create-{key_suffix}")
    saved = service.save_answers(
        case.id,
        answers or VALID_ANSWERS,
        case.revision,
        idempotency_key=f"answers-{key_suffix}",
    )
    return service.submit(
        case.id,
        f"submit-{key_suffix}",
        expected_revision=saved.revision,
    )


def completed_analysis_case(
    service: CaseService,
    *,
    review: bool = False,
    key_suffix: str = "1",
) -> CaseRecord:
    submitted = submitted_case(service, key_suffix=key_suffix)
    job = service.repository.claim_next_job("worker-1", lease_seconds=60)
    assert job is not None and job.claim_token is not None
    service.repository.update_job_progress(
        job.id,
        "finalizing",
        95,
        worker_id="worker-1",
        claim_token=job.claim_token,
    )
    return service.repository.finish_job(
        job.id,
        analysis_fixture(submitted.case.id, review=review),
        worker_id="worker-1",
        claim_token=job.claim_token,
    )


def test_create_case_is_strict_uuid4_draft_and_idempotent(service: CaseService) -> None:
    first = service.create_case("web", "create-1")
    second = service.create_case("web", "create-1")

    assert first == second
    assert UUID(first.id).version == 4
    assert first.status == "draft"
    assert first.analysis_status == "not_started"
    assert first.revision == 0
    with pytest.raises(ValidationError, match="extra_forbidden"):
        CaseRecord.model_validate({**first.model_dump(), "raw_response": "forbidden"})


def test_same_key_with_different_create_payload_is_conflict(service: CaseService) -> None:
    service.create_case("web", "same-key")

    with pytest.raises(ProblemException, match="IDEMPOTENCY_CONFLICT") as exc_info:
        service.create_case("mini", "same-key")

    assert exc_info.value.status_code == 409
    assert "mini" not in str(exc_info.value)


def test_save_answers_requires_revision_and_draft_state(service: CaseService) -> None:
    case = service.create_case("web", "create-1")
    saved = service.save_answers(case.id, VALID_ANSWERS, case.revision)

    assert saved.revision == 1
    with pytest.raises(ProblemException, match="VERSION_CONFLICT"):
        service.save_answers(case.id, VALID_ANSWERS, case.revision)

    submitted = service.submit(case.id, "submit-1", expected_revision=saved.revision)
    with pytest.raises(ProblemException, match="INVALID_STATE_TRANSITION"):
        service.save_answers(submitted.case.id, VALID_ANSWERS, submitted.case.revision)


def test_submit_requires_core_answers(service: CaseService) -> None:
    case = service.create_case("web", "create-1")
    incomplete = {"chief_complaint": "腹痛"}
    saved = service.save_answers(case.id, incomplete, case.revision)

    with pytest.raises(ProblemException, match="VALIDATION_ERROR"):
        service.submit(case.id, "submit-1", expected_revision=saved.revision)


def test_submit_builds_server_text_and_agent_only_receives_redacted_text(
    service: CaseService,
) -> None:
    submitted = submitted_case(service)
    stored = service.get_case(submitted.case.id)
    agent_case = service.agent_case(submitted.case.id)

    assert "主要不适：" in stored.raw_case_text
    assert "手机号13800138000" in stored.raw_case_text
    assert "13800138000" not in stored.redacted_case_text
    assert "13800138000" not in agent_case.case_text
    assert agent_case.case_text == stored.redacted_case_text
    assert stored.redaction_count == 1


def test_same_submit_key_and_payload_returns_same_single_job(service: CaseService) -> None:
    case = service.create_case("web", "create-1")
    saved = service.save_answers(case.id, VALID_ANSWERS, case.revision)

    first = service.submit(case.id, "submit-1", expected_revision=saved.revision)
    second = service.submit(case.id, "submit-1", expected_revision=saved.revision)

    assert first == second
    assert first.job.id == second.job.id
    assert service.repository.count_jobs(case.id) == 1


def test_concurrent_double_submit_creates_one_side_effect(service: CaseService) -> None:
    case = service.create_case("web", "create-1")
    saved = service.save_answers(case.id, VALID_ANSWERS, case.revision)

    def submit_once() -> SubmitResult:
        return service.submit(
            case.id,
            "submit-concurrent",
            expected_revision=saved.revision,
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _index: submit_once(), range(2)))

    assert results[0].job.id == results[1].job.id
    assert service.repository.count_jobs(case.id) == 1


def test_concurrent_stale_answer_writes_allow_exactly_one(service: CaseService) -> None:
    case = service.create_case("web", "create-1")

    def save(value: str) -> str:
        try:
            service.save_answers(
                case.id,
                {**VALID_ANSWERS, "chief_complaint": value},
                case.revision,
            )
            return "ok"
        except ProblemException as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(save, ("腹痛", "腹胀")))

    assert sorted(outcomes) == ["VERSION_CONFLICT", "ok"]


def test_emergency_submit_still_queues_analysis_and_is_doctor_visible(
    service: CaseService,
) -> None:
    result = submitted_case(service, answers=EMERGENCY_ANSWERS)
    queue = service.list_doctor_cases("doctor-1")

    assert result.case.status == "analyzing"
    assert result.case.analysis_status == "queued"
    assert result.case.base_urgency == "emergency"
    assert result.job.status == "queued"
    assert [item.id for item in queue] == [result.case.id]


def test_worker_claim_is_emergency_first_then_fifo(service: CaseService) -> None:
    routine = submitted_case(service, key_suffix="routine")
    emergency = submitted_case(
        service,
        answers=EMERGENCY_ANSWERS,
        key_suffix="emergency",
    )

    first = service.repository.claim_next_job("worker-1", lease_seconds=60)
    second = service.repository.claim_next_job("worker-2", lease_seconds=60)

    assert first is not None and first.case_id == emergency.case.id
    assert second is not None and second.case_id == routine.case.id
    assert first.status == "running"
    assert first.stage == "redacting"


def test_worker_progress_recovery_finish_and_strict_analysis(service: CaseService) -> None:
    submitted = submitted_case(service)
    claimed = service.repository.claim_next_job("worker-1", lease_seconds=60)
    assert claimed is not None and claimed.claim_token is not None
    progressed = service.repository.update_job_progress(
        claimed.id,
        "retrieving",
        10,
        worker_id="worker-1",
        claim_token=claimed.claim_token,
    )
    assert progressed.progress == 10

    with service.repository.transaction() as connection:
        connection.execute(
            "UPDATE analysis_jobs SET lease_expires_at = ? WHERE id = ?",
            ("2000-01-01T00:00:00+00:00", claimed.id),
        )
    assert service.repository.recover_running_jobs(max_attempts=3) == 1
    reclaimed = service.repository.claim_next_job("worker-2", lease_seconds=60)
    assert reclaimed is not None and reclaimed.claim_token is not None
    service.repository.update_job_progress(
        reclaimed.id,
        "finalizing",
        95,
        worker_id="worker-2",
        claim_token=reclaimed.claim_token,
    )
    completed = service.repository.finish_job(
        reclaimed.id,
        analysis_fixture(submitted.case.id),
        worker_id="worker-2",
        claim_token=reclaimed.claim_token,
    )

    assert completed.status == "waiting"
    assert completed.analysis_status == "succeeded"
    assert service.repository.get_job(reclaimed.id).status == "succeeded"
    assert service.repository.get_analysis(submitted.case.id) == analysis_fixture(
        submitted.case.id
    ).model_copy(update={"generated_at": service.repository.get_analysis(submitted.case.id).generated_at})


def test_review_analysis_transitions_to_needs_clinician_review(
    service: CaseService,
) -> None:
    case = completed_analysis_case(service, review=True)

    assert case.status == "needs_clinician_review"
    assert case.analysis_status == "succeeded"


def test_failed_job_has_no_fake_analysis_and_only_failed_case_can_retry(
    service: CaseService,
) -> None:
    submitted = submitted_case(service)
    claimed = service.repository.claim_next_job("worker-1", lease_seconds=60)
    assert claimed is not None and claimed.claim_token is not None
    failed = service.repository.fail_job(
        claimed.id,
        "MODEL_PROVIDER_UNAVAILABLE",
        worker_id="worker-1",
        claim_token=claimed.claim_token,
    )

    assert failed.status == "analysis_failed"
    assert failed.analysis_status == "failed"
    assert service.repository.get_analysis(failed.id) is None
    retried = service.retry_analysis(
        failed.id,
        "retry-0001",
        expected_revision=failed.revision,
    )
    assert retried.case.status == "analyzing"
    assert retried.job.id != submitted.job.id

    with pytest.raises(ProblemException, match="INVALID_STATE_TRANSITION"):
        service.retry_analysis(
            retried.case.id,
            "retry-0002",
            expected_revision=retried.case.revision,
        )


def test_two_doctors_cannot_claim_same_case(service: CaseService) -> None:
    case = completed_analysis_case(service)
    started = service.start_consultation(
        case.id,
        "doctor-1",
        "start-0001",
        expected_revision=case.revision,
    )

    assert started.status == "in_consultation"
    with pytest.raises(ProblemException, match="CASE_ALREADY_CLAIMED"):
        service.start_consultation(
            case.id,
            "doctor-2",
            "start-0002",
            expected_revision=case.revision,
        )


def test_consultation_save_checks_current_doctor_and_stale_revision(
    service: CaseService,
) -> None:
    case = completed_analysis_case(service)
    started = service.start_consultation(
        case.id,
        "doctor-1",
        "start-0001",
        expected_revision=case.revision,
    )
    draft = ConsultationDraft(
        doctor_id="doctor-1",
        doctor_notes="合成记录A",
        assessment="待检查",
        plan="完善检查",
    )
    saved = service.save_consultation(
        started.id,
        draft,
        started.revision,
        idempotency_key="save-0001",
    )

    assert saved.revision == started.revision + 1
    with pytest.raises(ProblemException, match="VERSION_CONFLICT"):
        service.save_consultation(
            started.id,
            draft.model_copy(update={"doctor_notes": "合成记录B"}),
            started.revision,
        )
    with pytest.raises(ProblemException, match="CASE_ALREADY_CLAIMED"):
        service.save_consultation(
            started.id,
            draft.model_copy(update={"doctor_id": "doctor-2"}),
            saved.revision,
        )


def test_complete_atomically_persists_final_content_and_is_idempotent(
    service: CaseService,
) -> None:
    case = completed_analysis_case(service)
    started = service.start_consultation(
        case.id,
        "doctor-1",
        "start-0001",
        expected_revision=case.revision,
    )
    final = ConsultationDraft(
        doctor_id="doctor-1",
        doctor_notes="最终合成记录",
        assessment="最终评估",
        plan="最终方案",
    )

    first = service.complete(
        started.id,
        final,
        started.revision,
        "complete-1",
    )
    second = service.complete(
        started.id,
        final,
        started.revision,
        "complete-1",
    )
    consultation = service.repository.get_consultation(started.id)

    assert first == second
    assert first.status == "completed"
    assert consultation is not None
    assert consultation.doctor_notes == "最终合成记录"
    assert consultation.assessment == "最终评估"
    assert consultation.plan == "最终方案"
    assert consultation.completed_at is not None


def test_revision_keeps_previous_next_reason_actor_and_audit(
    service: CaseService,
) -> None:
    case = completed_analysis_case(service)
    started = service.start_consultation(
        case.id,
        "doctor-1",
        "start-0001",
        expected_revision=case.revision,
    )
    completed = service.complete(
        started.id,
        ConsultationDraft(
            doctor_id="doctor-1",
            doctor_notes="记录",
            assessment="旧评估",
            plan="旧方案",
        ),
        started.revision,
        "complete-1",
    )

    revision = service.revise(
        completed.id,
        field="assessment",
        next_value="新评估",
        reason="补充检查结果",
        actor="doctor-1",
        expected_revision=completed.revision,
        idempotency_key="revise-1",
    )

    assert isinstance(revision, RevisionRecord)
    assert revision.previous_value == "旧评估"
    assert revision.next_value == "新评估"
    assert revision.reason == "补充检查结果"
    assert revision.actor == "doctor-1"
    assert service.repository.get_consultation(completed.id).assessment == "新评估"


def test_feedback_is_really_persisted_and_idempotent(service: CaseService) -> None:
    case = completed_analysis_case(service)

    first = service.feedback(
        case.id,
        category="helpful",
        target="analysis",
        comment="合成反馈",
        doctor_id="doctor-1",
        expected_revision=case.revision,
        idempotency_key="feedback-1",
    )
    second = service.feedback(
        case.id,
        category="helpful",
        target="analysis",
        comment="合成反馈",
        doctor_id="doctor-1",
        expected_revision=case.revision,
        idempotency_key="feedback-1",
    )

    assert isinstance(first, FeedbackRecord)
    assert first == second
    assert service.repository.list_feedback(case.id) == [first]


def test_audit_events_never_store_clinical_payload_or_idempotency_key(
    service: CaseService,
) -> None:
    result = submitted_case(service)
    events = service.repository.list_audit_events(result.case.id)
    serialized = json.dumps(
        [event.model_dump(mode="json") for event in events], ensure_ascii=False
    )

    assert events
    for forbidden in (
        "13800138000",
        "腹痛两天",
        "奥美拉唑",
        "submit-1",
        "answers-1",
    ):
        assert forbidden not in serialized


def test_audit_rejects_clinical_actor_and_drops_unsafe_request_id(
    service: CaseService,
) -> None:
    case = service.create_case(
        "web",
        "create-safe-audit",
        request_id="腹痛手机号13800138000",
    )

    event = service.repository.list_audit_events(case.id)[0]
    assert event.request_id is None
    with pytest.raises(ProblemException, match="VALIDATION_ERROR"):
        service.feedback(
            case.id,
            category="helpful",
            target="analysis",
            comment="",
            doctor_id="腹痛手机号13800138000",
            expected_revision=case.revision,
            idempotency_key="unsafe-actor",
        )


def test_missing_resources_use_one_non_enumerating_problem(service: CaseService) -> None:
    missing = "00000000-0000-4000-8000-000000000000"

    with pytest.raises(ProblemException, match="RESOURCE_NOT_FOUND") as exc_info:
        service.get_case(missing)

    assert exc_info.value.status_code == 404
    assert missing not in str(exc_info.value)
