"""Explicit server-side allowlist projections for patients and doctors."""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Literal, TypeAlias
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .agent.runtime import AnalysisResult
from .contracts import (
    AnalysisErrorCode,
    AnalysisJobView,
    AnalysisProvenanceView,
    AnalysisStage,
    AnalysisStatus,
    Answer,
    CaseStatus,
    ConsultationView,
    DecisionView,
    DoctorCaseView,
    DoctorQueueItem,
    EvidenceView,
    KnowledgeCitationView,
    MechanismView,
    PatientAnalysisErrorCode,
    PatientAnalysisJobView,
    PatientAnalysisStage,
    PatientCaseView,
    Urgency,
)
from .departments import ResolvedDepartment, resolve_department
from .security import (
    EMERGENCY_ACTION,
    EMERGENCY_NOTICE,
    ROUTINE_ACTION,
    ROUTINE_NOTICE,
    SafetyResult,
    safe_queue_complaint,
)


PreparationCode: TypeAlias = Literal[
    "bring_prior_records",
    "bring_medication_list",
    "follow_fasting_instructions",
    "arrange_companion",
]
PREPARATION_TEXT: dict[PreparationCode, str] = {
    "bring_prior_records": "携带既往检查和用药记录",
    "bring_medication_list": "携带当前用药清单",
    "follow_fasting_instructions": "如医疗机构已明确通知，请按要求空腹",
    "arrange_companion": "如行动不便，请安排家属陪同就医",
}
PATIENT_REVIEW_ACTION = (
    "分析结果需要医生复核，请尽快前往线下医疗机构，由医生结合检查评估。"
)
PATIENT_PENDING_ACTION = "分析尚未完成，请留意进度；症状加重时立即就医。"
PATIENT_UNAVAILABLE_ACTION = "分析暂未完成，请联系医疗机构进行人工评估。"
PATIENT_MANUAL_TRIAGE_ACTION = (
    "暂无法确认合适科室，请联系或前往线下医疗机构接受人工分诊。"
)
PATIENT_ADVICE_ITEM_LIMIT = 6
PATIENT_SAFE_MANAGEMENT = (
    "请由接诊医生结合病史、查体和必要检查确认后续处理方案。"
)
_PATIENT_STAGE_BY_INTERNAL: dict[AnalysisStage, PatientAnalysisStage] = {
    "queued": "queued",
    "redacting": "analyzing",
    "retrieving": "analyzing",
    "evidence": "analyzing",
    "mechanism": "analyzing",
    "diagnosis": "analyzing",
    "critic": "analyzing",
    "finalizing": "finalizing",
    "succeeded": "succeeded",
    "failed": "failed",
    "cancelled": "cancelled",
}
_PATIENT_ERROR_BY_INTERNAL: dict[
    AnalysisErrorCode,
    PatientAnalysisErrorCode,
] = {
    "RAG_UNAVAILABLE": "ANALYSIS_UNAVAILABLE",
    "MODEL_PROVIDER_UNAVAILABLE": "ANALYSIS_UNAVAILABLE",
    "MODEL_PROVIDER_NOT_CONFIGURED": "ANALYSIS_UNAVAILABLE",
    "MODEL_REQUEST_REJECTED": "ANALYSIS_FAILED",
    "MODEL_RESPONSE_INVALID": "ANALYSIS_FAILED",
    "ANALYSIS_FAILED": "ANALYSIS_FAILED",
    "ANALYSIS_CANCELLED": "ANALYSIS_CANCELLED",
}


class ProjectionError(ValueError):
    """Stable fail-closed error for inconsistent projection state."""

    def __init__(self, code: str = "PROJECTION_STATE_INVALID") -> None:
        self.code = code
        super().__init__(code)


class StrictProjectionSource(BaseModel):
    """Internal persistence-to-projection boundary with no arbitrary dictionaries."""

    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class CaseProjectionSource(StrictProjectionSource):
    id: str = Field(min_length=1, max_length=128)
    status: CaseStatus
    analysis_status: AnalysisStatus
    base_urgency: Urgency
    age: int | None = Field(default=None, ge=0, le=150)
    sex: Literal["男", "女", "未知"] = "未知"
    chief_complaint: str = Field(default="", max_length=500)
    answers: list[Answer] = Field(default_factory=list, max_length=100)
    patient_story: list[str] = Field(default_factory=list, max_length=100)
    preparation_codes: list[PreparationCode] = Field(default_factory=list, max_length=4)
    job: AnalysisJobView | None = None
    updated_at: datetime
    revision: int = Field(ge=0)

    @field_validator("id")
    @classmethod
    def validate_canonical_uuid4(cls, value: str) -> str:
        try:
            parsed = UUID(value)
        except ValueError as exc:
            raise ValueError("case id must be a canonical UUIDv4") from exc
        if parsed.version != 4 or str(parsed) != value:
            raise ValueError("case id must be a canonical UUIDv4")
        return value


class ConsultationProjectionSource(StrictProjectionSource):
    transcript: list[str] = Field(default_factory=list, max_length=200)
    doctor_notes: str = Field(default="", max_length=10_000)
    assessment: str = Field(default="", max_length=10_000)
    plan: str = Field(default="", max_length=10_000)
    saved_at: datetime | None = None
    completed_at: datetime | None = None


_URGENCY_RANK: dict[Urgency, int] = {"routine": 0, "priority": 1, "emergency": 2}


def to_patient_view(
    case: CaseProjectionSource,
    analysis: AnalysisResult | None,
    safety: SafetyResult,
) -> PatientCaseView:
    """Project the fixed patient-safe allowlist."""

    _validate_case_analysis(case, analysis)
    urgency = _highest_urgency(case.base_urgency, safety.urgency)
    status = _effective_status(case.status, analysis)
    department: str | None = None
    department_code: str | None = None
    action: str | None = None
    possible_directions: list[str] = []
    recommended_exams: list[str] = []
    management: list[str] = []
    safety_notice = ROUTINE_NOTICE
    resolved_department = resolve_department(
        analysis.decisions.triage_departments if analysis is not None else [],
        urgency=urgency,
    )

    if resolved_department.status == "emergency":
        department = "急诊科"
        department_code = "emergency"
        action = EMERGENCY_ACTION
        safety_notice = EMERGENCY_NOTICE
    elif analysis is not None and analysis.needs_clinician_review:
        department = "线下医疗机构"
        action = PATIENT_REVIEW_ACTION
    elif analysis is not None and case.analysis_status == "succeeded":
        department, department_code, action = _patient_routing(resolved_department)
    elif case.analysis_status in {"queued", "running", "not_started"}:
        action = PATIENT_PENDING_ACTION
    elif case.analysis_status in {"failed", "cancelled"}:
        department = "线下医疗机构"
        action = PATIENT_UNAVAILABLE_ACTION

    if _can_publish_patient_advice(
        case,
        analysis,
        urgency,
        routing_emergency=resolved_department.status == "emergency",
    ):
        assert analysis is not None
        possible_directions = _patient_advice_items(
            analysis.decisions.diagnoses,
            analysis.decisions.differential_diagnoses,
        )
        recommended_exams = _patient_advice_items(
            analysis.decisions.recommended_exams
        )
        management = [PATIENT_SAFE_MANAGEMENT]

    return PatientCaseView(
        id=case.id,
        status=status,
        analysis_status=case.analysis_status,
        urgency=urgency,
        department=department,
        department_code=department_code,
        action=action,
        possible_directions=possible_directions,
        recommended_exams=recommended_exams,
        management=management,
        preparation=[PREPARATION_TEXT[code] for code in case.preparation_codes],
        safety_notice=safety_notice,
        job=to_patient_job_view(case.job),
        updated_at=case.updated_at,
        revision=case.revision,
    )


def to_doctor_queue_item(
    case: CaseProjectionSource,
    safety: SafetyResult,
) -> DoctorQueueItem:
    """Project only fields needed to prioritize the anonymous waiting queue."""

    return DoctorQueueItem(
        id=case.id,
        status=case.status,
        analysis_status=case.analysis_status,
        urgency=_highest_urgency(case.base_urgency, safety.urgency),
        display_name=_anonymous_display_name(case.id),
        age=case.age,
        sex=case.sex,
        chief_complaint=safe_queue_complaint(case.chief_complaint),
        updated_at=case.updated_at,
        revision=case.revision,
    )


def to_doctor_case_view(
    case: CaseProjectionSource,
    analysis: AnalysisResult | None,
    safety: SafetyResult,
    consultation: ConsultationProjectionSource | None,
) -> DoctorCaseView:
    """Map every doctor-visible field without passing through arbitrary payloads."""

    _validate_case_analysis(case, analysis)
    queue = to_doctor_queue_item(case, safety)
    patient_safe = to_patient_view(case, analysis, safety)
    routing = {
        "department": patient_safe.department,
        "action": patient_safe.action,
        "preparation": list(patient_safe.preparation),
        "safety_notice": patient_safe.safety_notice,
    }
    consultation_view = _consultation_view(consultation)
    if analysis is None:
        return DoctorCaseView(
            **queue.model_dump(),
            **routing,
            answers=list(case.answers),
            patient_story=list(case.patient_story),
            consultation=consultation_view,
            job=case.job,
        )

    evidence, evidence_ids = _evidence_views(analysis)
    mechanisms, mechanism_ids_by_name = _mechanism_views(analysis, evidence_ids)
    decisions, provenance_gaps = _decision_views(
        analysis,
        mechanism_ids_by_name,
    )
    critic_gaps = _unique(
        [flag.message for flag in analysis.critic.flags]
        + list(analysis.critic.missing_info)
        + list(analysis.mechanisms.uncertainties)
        + provenance_gaps
    )
    priority_questions = _unique(
        list(analysis.evidence.missing_key_evidence)
        + list(analysis.critic.actions.trigger_followup_questions)
    )
    return DoctorCaseView(
        **{
            **queue.model_dump(),
            "status": _effective_status(case.status, analysis),
        },
        **routing,
        answers=list(case.answers),
        patient_story=list(case.patient_story),
        evidence=evidence,
        mechanisms=mechanisms,
        decisions=decisions,
        candidate_directions=_unique(
            list(analysis.decisions.diagnoses)
            + list(analysis.decisions.differential_diagnoses)
        ),
        critic_gaps=critic_gaps,
        priority_questions=priority_questions,
        review_recommendations=_review_recommendations(analysis),
        provenance=AnalysisProvenanceView.model_validate(
            analysis.provenance.model_dump()
        ),
        knowledge_citations=[
            KnowledgeCitationView.model_validate(citation.model_dump())
            for citation in analysis.knowledge_citations
        ],
        generated_at=analysis.generated_at,
        consultation=consultation_view,
        job=case.job,
    )


def _validate_case_analysis(
    case: CaseProjectionSource, analysis: AnalysisResult | None
) -> None:
    if case.analysis_status == "succeeded":
        if analysis is None or analysis.case_id != case.id:
            raise ProjectionError()
        return
    if analysis is not None:
        raise ProjectionError()


def _highest_urgency(base: Urgency, safety: str) -> Urgency:
    safety_urgency: Urgency = "emergency" if safety == "emergency" else "routine"
    return max((base, safety_urgency), key=_URGENCY_RANK.__getitem__)


def _effective_status(
    status: CaseStatus, analysis: AnalysisResult | None
) -> CaseStatus:
    if (
        status in {"waiting", "needs_clinician_review"}
        and analysis is not None
        and analysis.needs_clinician_review
    ):
        return "needs_clinician_review"
    return status


def _anonymous_display_name(case_id: str) -> str:
    digest = hashlib.sha256(case_id.encode("utf-8")).hexdigest()[:16].upper()
    return f"匿名患者·{digest}"


def _patient_routing(
    resolved: ResolvedDepartment,
) -> tuple[str, str | None, str]:
    if resolved.code is not None and resolved.name is not None:
        action = EMERGENCY_ACTION if resolved.status == "emergency" else ROUTINE_ACTION
        return resolved.name, resolved.code, action
    return "线下医疗机构", None, PATIENT_MANUAL_TRIAGE_ACTION


def _can_publish_patient_advice(
    case: CaseProjectionSource,
    analysis: AnalysisResult | None,
    urgency: Urgency,
    *,
    routing_emergency: bool = False,
) -> bool:
    """Release bounded provisional summaries; Critic state controls presentation."""

    return (
        analysis is not None
        and case.analysis_status == "succeeded"
        and urgency != "emergency"
        and not routing_emergency
    )


def _patient_advice_items(*groups: object) -> list[str]:
    """Normalize only short, non-empty strings from explicitly allowed fields."""

    items: list[str] = []
    seen: set[str] = set()
    for group in groups:
        if not isinstance(group, list):
            continue
        for value in group:
            if type(value) is not str:
                continue
            normalized = value.strip()
            if not normalized or len(normalized) > 300 or normalized in seen:
                continue
            seen.add(normalized)
            items.append(normalized)
            if len(items) == PATIENT_ADVICE_ITEM_LIMIT:
                return items
    return items


def to_patient_job_view(
    job: AnalysisJobView | None,
) -> PatientAnalysisJobView | None:
    """Collapse internal worker stages and errors for patient polling."""

    if job is None:
        return None
    return PatientAnalysisJobView(
        id=job.id,
        status=job.status,
        stage=_PATIENT_STAGE_BY_INTERNAL[job.stage],
        progress=job.progress,
        error=(
            _PATIENT_ERROR_BY_INTERNAL[job.error]
            if job.error is not None
            else None
        ),
        created_at=job.created_at,
        updated_at=job.updated_at,
    )


def _consultation_view(
    source: ConsultationProjectionSource | None,
) -> ConsultationView:
    if source is None:
        return ConsultationView()
    return ConsultationView(
        transcript=list(source.transcript),
        doctor_notes=source.doctor_notes,
        assessment=source.assessment,
        plan=source.plan,
        saved_at=source.saved_at,
        completed_at=source.completed_at,
    )


def _evidence_views(
    analysis: AnalysisResult,
) -> tuple[list[EvidenceView], dict[str, str]]:
    views: list[EvidenceView] = []
    ids_by_name: dict[str, str] = {}
    for index, item in enumerate(analysis.evidence.evidence_nodes, start=1):
        evidence_id = f"evidence_{index:03d}"
        ids_by_name.setdefault(item.name, evidence_id)
        views.append(
            EvidenceView(
                id=evidence_id,
                label=item.name,
                kind="negative" if item.polarity == "negative" else "positive",
                source="triage",
                citations=[],
            )
        )
    return views, ids_by_name


def _mechanism_views(
    analysis: AnalysisResult,
    evidence_ids: dict[str, str],
) -> tuple[list[MechanismView], dict[str, list[str]]]:
    views: list[MechanismView] = []
    ids_by_name: dict[str, list[str]] = {}
    for index, item in enumerate(analysis.mechanisms.mechanisms, start=1):
        mechanism_id = f"mechanism_{index:03d}"
        ids_by_name.setdefault(item.name, []).append(mechanism_id)
        views.append(
            MechanismView(
                id=mechanism_id,
                label=item.name,
                explanation=item.reason,
                evidence_ids=_unique(
                    [
                        evidence_ids[name]
                        for name in item.supporting_evidence
                        if name in evidence_ids
                    ]
                ),
            )
        )
    return views, ids_by_name


def _decision_views(
    analysis: AnalysisResult,
    mechanism_ids_by_name: dict[str, list[str]],
) -> tuple[list[DecisionView], list[str]]:
    views: list[DecisionView] = []
    provenance_gaps: list[str] = []
    categories = (
        ("diagnosis", "诊断候选", analysis.decisions.diagnoses),
        ("differential", "鉴别方向", analysis.decisions.differential_diagnoses),
        ("exam", "推荐检查", analysis.decisions.recommended_exams),
        ("management", "处置建议", analysis.decisions.management),
        ("triage", "导诊科室", analysis.decisions.triage_departments),
    )
    for prefix, detail, values in categories:
        for index, value in enumerate(values, start=1):
            views.append(
                DecisionView(
                    id=f"{prefix}_{index:03d}",
                    label=value,
                    detail=detail,
                    mechanism_ids=[],
                )
            )
    for index, path in enumerate(analysis.decisions.reasoning_paths, start=1):
        evidence = "、".join(path.evidence)
        matched_ids = mechanism_ids_by_name.get(path.mechanism, [])
        mechanism_ids = matched_ids if len(matched_ids) == 1 else []
        if not matched_ids:
            provenance_gaps.append(
                f"推理路径机制来源绑定失败：{path.mechanism}未匹配到机制节点。"
            )
        elif len(matched_ids) > 1:
            provenance_gaps.append(
                f"推理路径机制来源绑定失败：{path.mechanism}匹配到多个机制节点。"
            )
        views.append(
            DecisionView(
                id=f"reasoning_path_{index:03d}",
                label=f"{evidence} → {path.mechanism} → {path.decision}",
                detail="推理路径",
                mechanism_ids=list(mechanism_ids),
            )
        )
    return views, _unique(provenance_gaps)


def _review_recommendations(analysis: AnalysisResult) -> list[str]:
    actions = analysis.review_recommendations
    recommendations: list[str] = []
    if actions.closed_nodes:
        recommendations.append(
            f"复核建议：检查需关闭节点：{'、'.join(actions.closed_nodes)}。"
        )
    if actions.cut_edges:
        recommendations.append(
            f"复核建议：检查需切断推理边：{'、'.join(actions.cut_edges)}。"
        )
    if actions.rollback_required:
        recommendations.append("复核建议：回看当前推理路径；系统未自动执行回滚。")
    if actions.rewrite_required:
        recommendations.append("复核建议：由医生重新整理结论；系统未自动改写诊断。")
    if analysis.needs_clinician_review and not recommendations:
        recommendations.append("复核建议：证据不足，请由医生人工复核后再下结论。")
    return recommendations


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(value for value in values if value))
