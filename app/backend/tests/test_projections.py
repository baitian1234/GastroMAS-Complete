from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from gastromas_api.agent.runtime import (
    AnalysisProvenance,
    AnalysisResult,
    SafeKnowledgeCitation,
)
from gastromas_api.agent.provider import (
    CriticActions,
    CriticFlag,
    CriticStageOutput,
    DiagnosisStageOutput,
    EvidenceNode,
    EvidenceStageOutput,
    MechanismItem,
    MechanismStageOutput,
    ReasoningPath,
)
from gastromas_api.contracts import (
    AnalysisJobView,
    Answer,
    DoctorCaseView,
    DoctorQueueItem,
    PatientAnalysisJobView,
    PatientCaseView,
)
from gastromas_api.projections import (
    CaseProjectionSource,
    ConsultationProjectionSource,
    to_doctor_case_view,
    to_doctor_queue_item,
    to_patient_view,
)
from gastromas_api.security import (
    EMERGENCY_ACTION,
    ROUTINE_ACTION,
    ROUTINE_NOTICE,
    SafetyResult,
    evaluate_red_flags,
)


NOW = datetime(2026, 7, 12, 8, 30, tzinfo=UTC)
CASE_ID = "123e4567-e89b-42d3-a456-426614174000"
JOB_ID = "123e4567-e89b-42d3-a456-426614174002"


def job(status: str = "succeeded") -> AnalysisJobView:
    stages = {
        "queued": "queued",
        "running": "retrieving",
        "succeeded": "succeeded",
        "failed": "failed",
        "cancelled": "cancelled",
    }
    return AnalysisJobView(
        id=JOB_ID,
        status=status,
        stage=stages[status],
        progress=0 if status == "queued" else 100 if status == "succeeded" else 50,
        error=(
            "ANALYSIS_FAILED"
            if status == "failed"
            else "ANALYSIS_CANCELLED"
            if status == "cancelled"
            else None
        ),
        created_at=NOW,
        updated_at=NOW,
    )


def case_source(**overrides: object) -> CaseProjectionSource:
    payload: dict[str, object] = {
        "id": CASE_ID,
        "status": "waiting",
        "analysis_status": "succeeded",
        "base_urgency": "routine",
        "age": 42,
        "sex": "未知",
        "chief_complaint": "腹痛伴黑便",
        "answers": [Answer(question_id="chief_complaint", value="腹痛伴黑便")],
        "patient_story": ["近两日腹痛。", "伴黑便。"],
        "job": job(),
        "updated_at": NOW,
        "revision": 3,
    }
    payload.update(overrides)
    return CaseProjectionSource.model_validate(payload)


def analysis_result(*, needs_review: bool = False) -> AnalysisResult:
    actions = CriticActions(
        closed_nodes=["证据不足节点"] if needs_review else [],
        cut_edges=["跳步路径"] if needs_review else [],
        rollback_required=needs_review,
        rewrite_required=needs_review,
        trigger_followup_questions=["是否再次出现呕血？"],
    )
    return AnalysisResult(
        case_id=CASE_ID,
        evidence=EvidenceStageOutput(
            evidence_nodes=[
                EvidenceNode(
                    name="黑便",
                    type="Symptom",
                    polarity="positive",
                    source_span="近两日黑便",
                    confidence=0.9,
                ),
                EvidenceNode(
                    name="无发热",
                    type="NegativeSymptom",
                    polarity="negative",
                    source_span="无发热",
                    confidence=0.8,
                ),
            ],
            missing_key_evidence=["血常规结果"],
        ),
        mechanisms=MechanismStageOutput(
            mechanisms=[
                MechanismItem(
                    name="消化道出血状态",
                    score=0.8,
                    supporting_evidence=["黑便"],
                    conflicting_evidence=["无呕血"],
                    reason="症状支持出血机制，但仍需检查确认。",
                )
            ],
            uncertainties=["缺少血红蛋白结果"],
        ),
        decisions=DiagnosisStageOutput(
            diagnoses=["待医生确认的消化道出血"],
            differential_diagnoses=["下消化道出血"],
            recommended_exams=["血常规", "胃镜检查"],
            management=["尽快前往急诊评估"],
            triage_departments=["消化内科"],
            reasoning_paths=[
                ReasoningPath(
                    evidence=["黑便"],
                    mechanism="消化道出血状态",
                    decision="消化内科评估",
                    confidence=0.75,
                )
            ],
        ),
        critic=CriticStageOutput(
            flags=[CriticFlag(type="missing_evidence", message="缺少血常规")],
            missing_info=["血红蛋白结果"],
            actions=actions,
            can_conclude=not needs_review,
        ),
        review_recommendations=actions,
        needs_clinician_review=needs_review,
        provenance=AnalysisProvenance(
            agent_version="agent-v1",
            prompt_version="prompt-v2",
            provider="fake-provider",
            provider_model="fake-model",
            provider_api_version="protocol-v1",
            kg_version="kg-v1",
            index_version="index-v1",
            embedder_version="blake2b-char-ngram-v1",
            retrieval_used=True,
        ),
        knowledge_citations=[
            SafeKnowledgeCitation(
                id="kg:text-unit:000001",
                title="消化道出血评估",
                source="教材",
                snippet="黑便需要结合血红蛋白及内镜检查进一步评估。",
                kind="text_unit",
                score=0.91,
            )
        ],
        generated_at=NOW,
    )


def publishable_analysis() -> AnalysisResult:
    analysis = analysis_result()
    critic = analysis.critic.model_copy(update={"flags": [], "missing_info": []})
    return analysis.model_copy(update={"critic": critic})


def recursive_keys(value: object) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {
            key
            for item in value.values()
            for key in recursive_keys(item)
        }
    if isinstance(value, list):
        return {key for item in value for key in recursive_keys(item)}
    return set()


FORBIDDEN_PATIENT_OR_QUEUE_FRAGMENTS = {
    "diagnos",
    "mechanism",
    "evidence",
    "critic",
    "consultation",
    "retrieved",
    "kg_",
    "raw",
    "reasoning",
    "system_prompt",
    "doctor",
    "answer",
    "story",
    "provenance",
    "citation",
}


@pytest.mark.parametrize(
    "analysis_status",
    ["not_started", "queued", "running", "succeeded", "failed", "cancelled"],
)
def test_emergency_projection_is_immediate_for_every_analysis_state(
    analysis_status: str,
) -> None:
    analysis = analysis_result() if analysis_status == "succeeded" else None
    case = case_source(
        status="analyzing" if analysis_status in {"queued", "running"} else "waiting",
        analysis_status=analysis_status,
        job=job("running") if analysis_status in {"queued", "running"} else job(),
    )

    patient = to_patient_view(case, analysis, evaluate_red_flags(["hematemesis"]))

    assert patient.urgency == "emergency"
    assert patient.department == "急诊科"
    assert patient.department_code == "emergency"
    assert "不要自行驾车" in (patient.action or "")


def test_base_priority_and_emergency_always_outrank_agent_output() -> None:
    priority = to_patient_view(
        case_source(base_urgency="priority"), analysis_result(), SafetyResult.routine()
    )
    emergency = to_patient_view(
        case_source(base_urgency="priority"),
        analysis_result(),
        evaluate_red_flags(["syncope"]),
    )

    assert priority.urgency == "priority"
    assert emergency.urgency == "emergency"


def test_patient_needs_review_gets_provisional_advice_without_reasoning() -> None:
    patient = to_patient_view(
        case_source(), analysis_result(needs_review=True), SafetyResult.routine()
    )
    payload = patient.model_dump(mode="json")

    assert patient.status == "needs_clinician_review"
    assert patient.department_code is None
    assert "医生复核" in (patient.action or "")
    assert patient.possible_directions == [
        "待医生确认的消化道出血",
        "下消化道出血",
    ]
    assert patient.recommended_exams == ["血常规", "胃镜检查"]
    assert patient.management == [
        "请由接诊医生结合病史、查体和必要检查确认后续处理方案。"
    ]
    assert "缺少血常规" not in str(payload)
    keys = {key.lower() for key in recursive_keys(payload)}
    assert not any(
        fragment in key
        for fragment in FORBIDDEN_PATIENT_OR_QUEUE_FRAGMENTS
        for key in keys
    )


def test_patient_contract_field_set_does_not_expand() -> None:
    assert set(PatientCaseView.model_fields) == {
        "id",
        "status",
        "analysis_status",
        "urgency",
        "department",
        "department_code",
        "action",
        "possible_directions",
        "recommended_exams",
        "management",
        "preparation",
        "safety_notice",
        "job",
        "updated_at",
        "revision",
    }


def test_patient_success_projection_publishes_only_bounded_decision_summaries() -> None:
    analysis = publishable_analysis()
    decisions = analysis.decisions.model_copy(
        update={
            "diagnoses": ["方向A", "方向A", "方向B"],
            "differential_diagnoses": [
                "方向B",
                *[f"鉴别方向{index}" for index in range(1, 11)],
            ],
            "recommended_exams": ["血常规", "血常规", "胃镜检查"],
            "management": ["PRIVATE_MODEL_MANAGEMENT"],
            "reasoning_paths": [
                ReasoningPath(
                    evidence=["PRIVATE_EVIDENCE"],
                    mechanism="PRIVATE_MECHANISM",
                    decision="PRIVATE_REASONING_DECISION",
                    confidence=0.99,
                )
            ],
        }
    )
    patient = to_patient_view(
        case_source(),
        analysis.model_copy(update={"decisions": decisions}),
        SafetyResult.routine(),
    )
    payload = patient.model_dump(mode="json")

    assert patient.possible_directions == [
        "方向A",
        "方向B",
        *[f"鉴别方向{index}" for index in range(1, 5)],
    ]
    assert patient.recommended_exams == ["血常规", "胃镜检查"]
    assert patient.management == [
        "请由接诊医生结合病史、查体和必要检查确认后续处理方案。"
    ]
    assert len(patient.possible_directions) == 6
    serialized = str(payload)
    for private in (
        "PRIVATE_EVIDENCE",
        "PRIVATE_MECHANISM",
        "PRIVATE_REASONING_DECISION",
        "PRIVATE_MODEL_MANAGEMENT",
        "confidence",
        "provenance",
    ):
        assert private not in serialized


def test_patient_advice_drops_blank_oversized_and_non_string_items() -> None:
    analysis = publishable_analysis()
    decisions = analysis.decisions.model_copy(
        update={
            "diagnoses": ["  方向A  ", "   ", "超" * 301, 7],
            "differential_diagnoses": ["方向A", "方向B"],
            "recommended_exams": ["  血常规  ", "", "检" * 301, None],
            "management": ["PRIVATE_MODEL_MANAGEMENT"],
        }
    )

    patient = to_patient_view(
        case_source(),
        analysis.model_copy(update={"decisions": decisions}),
        SafetyResult.routine(),
    )

    assert patient.possible_directions == ["方向A", "方向B"]
    assert patient.recommended_exams == ["血常规"]
    assert "PRIVATE_MODEL_MANAGEMENT" not in patient.model_dump_json()


@pytest.mark.parametrize(
    "flag_type",
    ["safety", "reasoning_gap", "missing_evidence", "conflict", "overdiagnosis"],
)
def test_patient_advice_remains_provisional_for_critic_flags(
    flag_type: str,
) -> None:
    analysis = publishable_analysis()
    critic = analysis.critic.model_copy(
        update={"flags": [CriticFlag(type=flag_type, message="需要医生复核")]}
    )

    patient = to_patient_view(
        case_source(),
        analysis.model_copy(update={"critic": critic}),
        SafetyResult.routine(),
    )

    assert patient.possible_directions == [
        "待医生确认的消化道出血",
        "下消化道出血",
    ]
    assert patient.recommended_exams == ["血常规", "胃镜检查"]
    assert patient.management == [
        "请由接诊医生结合病史、查体和必要检查确认后续处理方案。"
    ]
    assert "需要医生复核" not in patient.model_dump_json()


def test_patient_advice_remains_provisional_when_critic_has_missing_info() -> None:
    analysis = publishable_analysis()
    critic = analysis.critic.model_copy(update={"missing_info": ["仍缺少血常规"]})

    patient = to_patient_view(
        case_source(),
        analysis.model_copy(update={"critic": critic}),
        SafetyResult.routine(),
    )

    assert patient.possible_directions == [
        "待医生确认的消化道出血",
        "下消化道出血",
    ]
    assert patient.recommended_exams == ["血常规", "胃镜检查"]
    assert patient.management == [
        "请由接诊医生结合病史、查体和必要检查确认后续处理方案。"
    ]
    assert "仍缺少血常规" not in patient.model_dump_json()


def test_emergency_projection_withholds_ai_advice_even_after_success() -> None:
    patient = to_patient_view(
        case_source(),
        publishable_analysis(),
        evaluate_red_flags(["hematemesis"]),
    )

    assert patient.department == "急诊科"
    assert patient.possible_directions == []
    assert patient.recommended_exams == []
    assert patient.management == []


def test_queue_is_minimal_anonymous_and_accepts_unknown_age_and_sex() -> None:
    queue = to_doctor_queue_item(
        case_source(age=None, sex="未知"), SafetyResult.routine()
    )
    payload = queue.model_dump(mode="json")

    assert set(payload) == {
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
    assert queue.display_name.startswith("匿名患者")
    assert "case_sensitive" not in queue.display_name
    assert queue.age is None and queue.sex == "未知"
    keys = {key.lower() for key in recursive_keys(payload)}
    assert not any(
        fragment in key
        for fragment in FORBIDDEN_PATIENT_OR_QUEUE_FRAGMENTS
        for key in keys
    )


def test_doctor_detail_maps_strict_analysis_consultation_and_safe_sources() -> None:
    consultation = ConsultationProjectionSource(
        transcript=["医生：请描述症状。", "患者：近两日黑便。"],
        doctor_notes="等待血常规。",
        assessment="需排查消化道出血。",
        plan="完善检查后复评。",
        saved_at=NOW,
        completed_at=None,
    )

    doctor = to_doctor_case_view(
        case_source(), analysis_result(needs_review=True), SafetyResult.routine(), consultation
    )
    payload = doctor.model_dump(mode="json")

    assert isinstance(doctor, DoctorCaseView)
    assert [item.label for item in doctor.evidence] == ["黑便", "无发热"]
    assert doctor.mechanisms[0].label == "消化道出血状态"
    assert {item.detail for item in doctor.decisions} >= {
        "诊断候选",
        "鉴别方向",
        "推荐检查",
        "处置建议",
        "导诊科室",
        "推理路径",
    }
    assert "缺少血常规" in doctor.critic_gaps
    assert "是否再次出现呕血？" in doctor.priority_questions
    assert doctor.review_recommendations
    assert all("复核建议" in value for value in doctor.review_recommendations)
    assert "已回滚" not in str(doctor.review_recommendations)
    assert doctor.consultation.assessment == "需排查消化道出血。"
    assert doctor.provenance is not None
    assert doctor.provenance.kg_version == "kg-v1"
    assert len(doctor.knowledge_citations) == 1
    assert doctor.knowledge_citations[0].snippet.endswith("评估。")
    assert len(doctor.knowledge_citations[0].snippet) <= 260
    assert doctor.generated_at == NOW
    assert "source_count" not in recursive_keys(payload)
    forbidden = {"raw_response", "reasoning_content", "system_prompt", "retrieved_text"}
    assert forbidden.isdisjoint(recursive_keys(payload))


def test_doctor_routing_and_safety_exactly_match_same_patient_safe_projection() -> None:
    source = case_source(preparation_codes=["bring_prior_records"])
    analysis = analysis_result(needs_review=True)
    safety = evaluate_red_flags(["hematemesis"])

    patient = to_patient_view(source, analysis, safety)
    doctor = to_doctor_case_view(source, analysis, safety, None)

    assert doctor.department == patient.department
    assert doctor.action == patient.action
    assert doctor.preparation == patient.preparation
    assert doctor.safety_notice == patient.safety_notice
    assert doctor.urgency == "emergency"


def test_doctor_detail_without_analysis_is_strict_and_empty() -> None:
    source = case_source(
        analysis_status="running",
        status="analyzing",
        job=job("running"),
    )
    doctor = to_doctor_case_view(
        source,
        None,
        SafetyResult.routine(),
        None,
    )
    patient = to_patient_view(source, None, SafetyResult.routine())

    assert doctor.analysis_status == "running"
    assert doctor.department == patient.department
    assert doctor.action == patient.action
    assert doctor.preparation == patient.preparation
    assert doctor.safety_notice == patient.safety_notice
    assert doctor.evidence == []
    assert doctor.mechanisms == []
    assert doctor.decisions == []
    assert doctor.knowledge_citations == []
    assert doctor.provenance is None


def test_doctor_failed_analysis_routing_matches_patient_unavailable_state() -> None:
    source = case_source(
        analysis_status="failed",
        status="analysis_failed",
        job=job("failed"),
    )

    patient = to_patient_view(source, None, SafetyResult.routine())
    doctor = to_doctor_case_view(source, None, SafetyResult.routine(), None)

    assert doctor.department == patient.department == "线下医疗机构"
    assert doctor.action == patient.action
    assert doctor.preparation == patient.preparation
    assert doctor.safety_notice == patient.safety_notice


def test_internal_projection_sources_and_new_nested_contracts_are_strict() -> None:
    with pytest.raises(ValidationError, match="extra_forbidden"):
        CaseProjectionSource.model_validate(
            {**case_source().model_dump(), "patient_name": "真实姓名"}
        )
    with pytest.raises(ValidationError, match="extra_forbidden"):
        ConsultationProjectionSource.model_validate(
            {"transcript": [], "raw_response": "forbidden"}
        )
    with pytest.raises(ValidationError, match="extra_forbidden"):
        SafeKnowledgeCitation(
            id="citation",
            title="title",
            source="source",
            snippet="safe",
            kind="text_unit",
            score=0.5,
            retrieved_text="forbidden",
        )


@pytest.mark.parametrize(
    ("analysis_status", "include_analysis"),
    [
        ("succeeded", False),
        ("not_started", True),
        ("queued", True),
        ("running", True),
        ("failed", True),
        ("cancelled", True),
    ],
)
def test_projection_state_rejects_invalid_analysis_presence(
    analysis_status: str,
    include_analysis: bool,
) -> None:
    case = case_source(analysis_status=analysis_status)
    analysis = analysis_result() if include_analysis else None

    with pytest.raises(Exception) as exc_info:
        to_patient_view(case, analysis, SafetyResult.routine())

    assert exc_info.value.__class__.__name__ == "ProjectionError"
    assert getattr(exc_info.value, "code", None) == "PROJECTION_STATE_INVALID"


def test_projection_state_rejects_analysis_from_another_case() -> None:
    mismatched = analysis_result().model_copy(
        update={"case_id": "123e4567-e89b-42d3-a456-426614174001"}
    )

    with pytest.raises(Exception) as exc_info:
        to_patient_view(case_source(), mismatched, SafetyResult.routine())

    assert exc_info.value.__class__.__name__ == "ProjectionError"
    assert getattr(exc_info.value, "code", None) == "PROJECTION_STATE_INVALID"


def test_patient_projection_uses_only_server_templates_and_preparation_codes() -> None:
    source_payload = case_source().model_dump(exclude={"preparation"})
    with pytest.raises(ValidationError):
        CaseProjectionSource.model_validate(
            {**source_payload, "preparation": ["SECRET_SYSTEM_PROMPT"]}
        )
    prepared_case = CaseProjectionSource.model_validate(
        {**source_payload, "preparation_codes": ["bring_prior_records"]}
    )
    analysis = analysis_result()
    polluted_decisions = analysis.decisions.model_copy(
        update={
            "management": ["SECRET_DIAGNOSIS SECRET_REASONING_CONTENT"],
            "triage_departments": ["SECRET_RETRIEVED_TEXT SECRET_SYSTEM_PROMPT"],
        }
    )
    polluted = analysis.model_copy(update={"decisions": polluted_decisions})

    patient = to_patient_view(prepared_case, polluted, SafetyResult.routine())
    serialized = str(patient.model_dump(mode="json"))

    assert "人工分诊" in (patient.action or "")
    assert patient.department == "线下医疗机构"
    assert patient.preparation == ["携带既往检查和用药记录"]
    assert patient.safety_notice == ROUTINE_NOTICE
    for secret in (
        "SECRET_DIAGNOSIS",
        "SECRET_REASONING_CONTENT",
        "SECRET_RETRIEVED_TEXT",
        "SECRET_SYSTEM_PROMPT",
    ):
        assert secret not in serialized


def test_decision_provenance_links_only_unique_exact_reasoning_path_mechanism() -> None:
    analysis = analysis_result()
    mechanisms = MechanismStageOutput(
        mechanisms=[
            MechanismItem(
                name="机制A",
                score=0.9,
                supporting_evidence=["黑便"],
                conflicting_evidence=[],
                reason="A",
            ),
            MechanismItem(
                name="机制B",
                score=0.7,
                supporting_evidence=["黑便"],
                conflicting_evidence=[],
                reason="B1",
            ),
            MechanismItem(
                name="机制B",
                score=0.6,
                supporting_evidence=["黑便"],
                conflicting_evidence=[],
                reason="B2",
            ),
        ],
        uncertainties=[],
    )
    decisions = DiagnosisStageOutput(
        diagnoses=["诊断候选"],
        differential_diagnoses=[],
        recommended_exams=[],
        management=[],
        triage_departments=[],
        reasoning_paths=[
            ReasoningPath(
                evidence=["黑便"], mechanism="机制A", decision="A决策", confidence=0.8
            ),
            ReasoningPath(
                evidence=["黑便"], mechanism="机制B", decision="B决策", confidence=0.7
            ),
            ReasoningPath(
                evidence=["黑便"], mechanism="机制C", decision="C决策", confidence=0.6
            ),
        ],
    )
    analysis = analysis.model_copy(
        update={"mechanisms": mechanisms, "decisions": decisions}
    )

    doctor = to_doctor_case_view(
        case_source(), analysis, SafetyResult.routine(), None
    )
    ordinary = [item for item in doctor.decisions if item.detail != "推理路径"]
    paths = [item for item in doctor.decisions if item.detail == "推理路径"]

    assert all(item.mechanism_ids == [] for item in ordinary)
    assert paths[0].mechanism_ids == ["mechanism_001"]
    assert paths[1].mechanism_ids == []
    assert paths[2].mechanism_ids == []
    assert any("机制B" in gap and "多个" in gap for gap in doctor.critic_gaps)
    assert any("机制C" in gap and "未匹配" in gap for gap in doctor.critic_gaps)


def test_queue_requires_uuid_redacts_complaint_and_uses_64_bit_alias() -> None:
    queue = to_doctor_queue_item(
        case_source(
            chief_complaint="姓名：张三，手机号13800138000，" + "腹痛" * 200
        ),
        SafetyResult.routine(),
    )

    assert queue.id == CASE_ID
    assert re.fullmatch(r"匿名患者·[0-9A-F]{16}", queue.display_name)
    assert "张三" not in queue.chief_complaint
    assert "13800138000" not in queue.chief_complaint
    assert len(queue.chief_complaint) <= 300
    with pytest.raises(ValidationError):
        case_source(id="姓名：张三 手机号13800138000")


def test_analysis_generated_at_requires_awareness_and_normalizes_to_utc() -> None:
    payload = analysis_result().model_dump()
    with pytest.raises(ValidationError):
        AnalysisResult.model_validate(
            {**payload, "generated_at": datetime(2026, 7, 12, 8, 30)}
        )

    shifted = datetime(
        2026,
        7,
        12,
        16,
        30,
        tzinfo=timezone(timedelta(hours=8)),
    )
    normalized = AnalysisResult.model_validate(
        {**payload, "generated_at": shifted}
    ).generated_at
    assert normalized == NOW
    assert normalized.tzinfo is UTC


def test_doctor_generated_at_rejects_naive_datetime() -> None:
    doctor = to_doctor_case_view(
        case_source(), analysis_result(), SafetyResult.routine(), None
    )

    with pytest.raises(ValidationError):
        DoctorCaseView.model_validate(
            {**doctor.model_dump(), "generated_at": datetime(2026, 7, 12, 8, 30)}
        )


@pytest.mark.parametrize(
    ("field", "polluted"),
    [
        ("id", "姓名：张三 手机号13800138000"),
        ("stage", "system_prompt reasoning_content"),
        ("error", "raw_response: 患者私密文本"),
        ("created_at", datetime(2026, 7, 12, 8, 30)),
        ("updated_at", datetime(2026, 7, 12, 8, 30)),
    ],
)
def test_analysis_job_rejects_polluted_codes_ids_and_naive_timestamps(
    field: str,
    polluted: object,
) -> None:
    payload = job().model_dump()

    with pytest.raises(ValidationError):
        AnalysisJobView.model_validate({**payload, field: polluted})


def test_patient_projection_rebuilds_a_distinct_safe_job_view() -> None:
    shifted = datetime(
        2026,
        7,
        12,
        16,
        30,
        tzinfo=timezone(timedelta(hours=8)),
    )
    source_job = AnalysisJobView.model_validate(
        {
            **job("running").model_dump(),
            "created_at": shifted,
            "updated_at": shifted,
        }
    )
    case = case_source(
        analysis_status="running",
        status="analyzing",
        job=source_job,
    )

    patient = to_patient_view(case, None, SafetyResult.routine())

    assert patient.job is not None
    assert patient.job.__class__.__name__ == "PatientAnalysisJobView"
    assert patient.job is not source_job
    assert patient.job.id == source_job.id
    assert patient.job.status == source_job.status
    assert patient.job.stage == "analyzing"
    assert patient.job.progress == source_job.progress
    assert patient.job.error is None
    assert patient.job.created_at == source_job.created_at
    assert patient.job.updated_at == source_job.updated_at
    assert patient.job.created_at.tzinfo is UTC
    assert patient.job.updated_at.tzinfo is UTC


@pytest.mark.parametrize(
    (
        "triage_departments",
        "expected_department",
        "expected_department_code",
        "manual_triage",
    ),
    [
        ([], "线下医疗机构", None, True),
        (["SECRET_SYSTEM_PROMPT"], "线下医疗机构", None, True),
        (["小儿呼吸科"], "小儿呼吸科", "pediatric_pulmonology", False),
        (["小儿外科", "儿科"], "线下医疗机构", None, True),
        (["小儿外科", "神经内科"], "线下医疗机构", None, True),
    ],
)
def test_patient_triage_requires_an_exact_department_allowlist_match(
    triage_departments: list[str],
    expected_department: str,
    expected_department_code: str | None,
    manual_triage: bool,
) -> None:
    analysis = analysis_result()
    decisions = analysis.decisions.model_copy(
        update={"triage_departments": triage_departments}
    )
    analysis = analysis.model_copy(update={"decisions": decisions})

    patient = to_patient_view(case_source(), analysis, SafetyResult.routine())

    assert patient.department == expected_department
    assert patient.department_code == expected_department_code
    if manual_triage:
        assert "人工分诊" in (patient.action or "")
    else:
        assert patient.action == ROUTINE_ACTION


def test_patient_triage_department_exact_emergency_alias_takes_precedence() -> None:
    analysis = analysis_result()
    decisions = analysis.decisions.model_copy(
        update={"triage_departments": ["小儿外科", "急诊"]}
    )
    analysis = analysis.model_copy(update={"decisions": decisions})

    patient = to_patient_view(case_source(), analysis, SafetyResult.routine())

    assert patient.department == "急诊科"
    assert patient.department_code == "emergency"
    assert patient.action == EMERGENCY_ACTION
    assert patient.possible_directions == []
    assert patient.recommended_exams == []
    assert patient.management == []


def test_patient_triage_emergency_alias_precedes_clinician_review_protection() -> None:
    analysis = analysis_result(needs_review=True)
    decisions = analysis.decisions.model_copy(
        update={"triage_departments": ["小儿外科", "急诊科"]}
    )
    analysis = analysis.model_copy(update={"decisions": decisions})

    patient = to_patient_view(case_source(), analysis, SafetyResult.routine())

    assert patient.department == "急诊科"
    assert patient.department_code == "emergency"
    assert patient.action == EMERGENCY_ACTION


@pytest.mark.parametrize(
    ("status", "overrides"),
    [
        ("queued", {"stage": "retrieving"}),
        ("queued", {"progress": 1}),
        ("queued", {"error": "ANALYSIS_FAILED"}),
        ("running", {"stage": "queued"}),
        ("running", {"progress": 0}),
        ("running", {"progress": 100}),
        ("running", {"error": "RAG_UNAVAILABLE"}),
        ("succeeded", {"stage": "finalizing"}),
        ("succeeded", {"progress": 99}),
        ("succeeded", {"error": "ANALYSIS_FAILED"}),
        ("failed", {"stage": "diagnosis"}),
        ("failed", {"error": None}),
        ("failed", {"error": "ANALYSIS_CANCELLED"}),
        ("cancelled", {"stage": "failed"}),
        ("cancelled", {"error": "ANALYSIS_FAILED"}),
        ("succeeded", {"updated_at": NOW - timedelta(seconds=1)}),
    ],
)
def test_internal_analysis_job_rejects_cross_field_inconsistency(
    status: str,
    overrides: dict[str, object],
) -> None:
    payload = job(status).model_dump()

    with pytest.raises(ValidationError):
        AnalysisJobView.model_validate({**payload, **overrides})


@pytest.mark.parametrize(
    ("internal_stage", "patient_stage"),
    [
        ("redacting", "analyzing"),
        ("retrieving", "analyzing"),
        ("evidence", "analyzing"),
        ("mechanism", "analyzing"),
        ("diagnosis", "analyzing"),
        ("critic", "analyzing"),
        ("finalizing", "finalizing"),
    ],
)
def test_patient_job_maps_internal_phases_to_coarse_safe_stage(
    internal_stage: str,
    patient_stage: str,
) -> None:
    source_job = AnalysisJobView.model_validate(
        {**job("running").model_dump(), "stage": internal_stage}
    )
    case = case_source(
        status="analyzing",
        analysis_status="running",
        job=source_job,
    )

    patient = to_patient_view(case, None, SafetyResult.routine())
    serialized = str(patient.model_dump(mode="json"))

    assert patient.job is not None
    assert patient.job.stage == patient_stage
    for architecture_code in (
        "redacting",
        "retrieving",
        "evidence",
        "mechanism",
        "diagnosis",
        "critic",
    ):
        assert architecture_code not in serialized


@pytest.mark.parametrize(
    ("internal_error", "patient_error"),
    [
        ("RAG_UNAVAILABLE", "ANALYSIS_UNAVAILABLE"),
        ("MODEL_PROVIDER_UNAVAILABLE", "ANALYSIS_UNAVAILABLE"),
        ("MODEL_PROVIDER_NOT_CONFIGURED", "ANALYSIS_UNAVAILABLE"),
        ("MODEL_REQUEST_REJECTED", "ANALYSIS_FAILED"),
        ("MODEL_RESPONSE_INVALID", "ANALYSIS_FAILED"),
        ("ANALYSIS_FAILED", "ANALYSIS_FAILED"),
    ],
)
def test_patient_job_maps_internal_errors_to_coarse_safe_error(
    internal_error: str,
    patient_error: str,
) -> None:
    source_job = AnalysisJobView.model_validate(
        {**job("failed").model_dump(), "error": internal_error}
    )
    case = case_source(
        status="analysis_failed",
        analysis_status="failed",
        job=source_job,
    )

    patient = to_patient_view(case, None, SafetyResult.routine())
    serialized = str(patient.model_dump(mode="json"))

    assert patient.job is not None
    assert patient.job.error == patient_error
    assert internal_error not in serialized or internal_error == patient_error
    assert "RAG_" not in serialized
    assert "MODEL_PROVIDER" not in serialized
    assert "MODEL_REQUEST" not in serialized
    assert "MODEL_RESPONSE" not in serialized


@pytest.mark.parametrize(
    "overrides",
    [
        {"status": "running", "stage": "succeeded", "progress": 50},
        {"status": "running", "stage": "analyzing", "progress": 0},
        {"status": "failed", "stage": "failed", "error": None},
        {
            "status": "cancelled",
            "stage": "cancelled",
            "error": "ANALYSIS_FAILED",
        },
        {"status": "running", "stage": "evidence", "progress": 50},
        {
            "status": "failed",
            "stage": "failed",
            "error": "RAG_UNAVAILABLE",
        },
    ],
)
def test_patient_analysis_job_rejects_internal_codes_and_invalid_state(
    overrides: dict[str, object],
) -> None:
    payload: dict[str, object] = {
        "id": JOB_ID,
        "status": "running",
        "stage": "analyzing",
        "progress": 50,
        "error": None,
        "created_at": NOW,
        "updated_at": NOW,
    }

    with pytest.raises(ValidationError):
        PatientAnalysisJobView.model_validate({**payload, **overrides})
