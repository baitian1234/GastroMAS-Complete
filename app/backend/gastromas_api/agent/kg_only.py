"""Conservative offline analysis over the verified KG and local index only."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from datetime import UTC, datetime

from pydantic import ValidationError

from ..departments import resolve_department
from .runtime import (
    RETRIEVAL_LIMITS,
    AgentCase,
    AgentRunError,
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


KG_ONLY_AGENT_VERSION = "gastromas-kg-only-runtime-v1"
KG_ONLY_PROMPT_VERSION = "not-applicable-kg-only-v1"
KG_ONLY_PROVIDER = "local-knowledge-graph"
KG_ONLY_MODEL = "kg-only-conservative-v1"
_EVIDENCE_TYPES = {
    "Symptom",
    "NegativeSymptom",
    "History",
    "Medication",
    "RiskFactor",
    "LabFinding",
    "ExamFinding",
    "PhysicalFinding",
    "PathologyFinding",
    "Course",
}


class KgOnlyRuntime:
    """Produce auditable associations while explicitly withholding a diagnosis."""

    def __init__(self, *, graph: object, index: object) -> None:
        self.graph = graph
        self.index = index

    def run(
        self,
        case: AgentCase,
        progress: Callable[[str, int], None],
    ) -> AnalysisResult:
        progress("retrieving", 10)
        try:
            kg_result = self.graph.score_paths(case.case_text)
            retrieved = self.index.search(case.case_text, RETRIEVAL_LIMITS)
        except Exception:
            raise AgentRunError("RAG_UNAVAILABLE") from None
        if not isinstance(kg_result, dict):
            raise AgentRunError("RAG_UNAVAILABLE")
        citations = _validated_citations(retrieved)

        try:
            progress("evidence", 25)
            evidence = _evidence_output(kg_result)
            progress("mechanism", 50)
            mechanisms = _mechanism_output(kg_result)
            progress("diagnosis", 72)
            decisions = _decision_output(
                kg_result,
                frozenset(item.name for item in mechanisms.mechanisms),
            )
            progress("critic", 90)
            critic = _critic_output()
            progress("finalizing", 95)
            provenance = AnalysisProvenance(
                agent_version=KG_ONLY_AGENT_VERSION,
                prompt_version=KG_ONLY_PROMPT_VERSION,
                provider=KG_ONLY_PROVIDER,
                provider_model=KG_ONLY_MODEL,
                provider_api_version="offline-v1",
                kg_version=_version(self.graph, "version"),
                index_version=_version(self.index.manifest, "version"),
                embedder_version=_version(self.index.manifest, "embedder"),
                retrieval_used=True,
            )
            return AnalysisResult(
                case_id=case.case_id,
                evidence=evidence,
                mechanisms=mechanisms,
                decisions=decisions,
                critic=critic,
                review_recommendations=critic.actions,
                needs_clinician_review=True,
                provenance=provenance,
                knowledge_citations=citations,
                generated_at=datetime.now(UTC),
            )
        except (AttributeError, TypeError, ValueError, ValidationError):
            raise AgentRunError("RAG_UNAVAILABLE") from None


def _evidence_output(kg_result: Mapping[str, object]) -> EvidenceStageOutput:
    raw_hits = kg_result.get("evidence_hits")
    nodes: list[EvidenceNode] = []
    if isinstance(raw_hits, list):
        for raw in raw_hits[:20]:
            if not isinstance(raw, dict):
                continue
            name = _short_text(raw.get("name"), 200)
            source_span = _short_text(raw.get("matched_term") or name, 500)
            raw_type = raw.get("type")
            node_type = raw_type if raw_type in _EVIDENCE_TYPES else "ExamFinding"
            if not name or not source_span:
                continue
            nodes.append(
                EvidenceNode(
                    name=name,
                    type=node_type,  # type: ignore[arg-type]
                    polarity="negative" if node_type == "NegativeSymptom" else "positive",
                    source_span=source_span,
                    confidence=1.0,
                )
            )
    missing = ["需由医生补充病史、查体及必要检查后复核"]
    if not nodes:
        missing.insert(0, "本地图谱未识别到可靠的结构化症状节点")
    return EvidenceStageOutput(evidence_nodes=nodes, missing_key_evidence=missing)


def _mechanism_output(kg_result: Mapping[str, object]) -> MechanismStageOutput:
    raw_items = kg_result.get("mechanisms")
    mechanisms: list[MechanismItem] = []
    if isinstance(raw_items, list):
        for raw in raw_items[:8]:
            if not isinstance(raw, dict):
                continue
            name = _short_text(raw.get("name"), 200)
            raw_score = raw.get("score")
            if not name or not _finite_number(raw_score):
                continue
            if float(raw_score) < 0.15:
                continue
            supporting: list[str] = []
            conflicting: list[str] = []
            support_rows = raw.get("support")
            if isinstance(support_rows, list):
                for row in support_rows[:20]:
                    if not isinstance(row, dict):
                        continue
                    label = _short_text(row.get("evidence"), 300)
                    if not label:
                        continue
                    weight = row.get("weight")
                    target = conflicting if _finite_number(weight) and float(weight) < 0 else supporting
                    if label not in target:
                        target.append(label)
            deterministic_score = min(max(float(raw_score), 0.0), 1.0)
            mechanisms.append(
                MechanismItem(
                    name=name,
                    score=round(deterministic_score, 6),
                    supporting_evidence=supporting,
                    conflicting_evidence=conflicting,
                    reason=(
                        "该分值为确定性图谱规则关联强度（截断至0–1），"
                        "不是临床概率；仍需医生结合检查确认。"
                    ),
                )
            )
    uncertainties = ["离线图谱模式不作确定诊断，不能替代医生判断"]
    if not mechanisms:
        uncertainties.insert(0, "未形成足够稳定的图谱机制路径")
    return MechanismStageOutput(mechanisms=mechanisms, uncertainties=uncertainties)


def _decision_output(
    kg_result: Mapping[str, object],
    published_mechanisms: frozenset[str],
) -> DiagnosisStageOutput:
    exams: list[str] = []
    route_candidates: list[tuple[str, ReasoningPath]] = []
    reasoning_paths: list[ReasoningPath] = []
    mechanism_evidence = _bound_mechanism_evidence(
        kg_result,
        published_mechanisms,
    )
    raw_items = kg_result.get("decisions")
    if isinstance(raw_items, list):
        for raw in raw_items[:40]:
            if not isinstance(raw, dict):
                continue
            name = _short_text(raw.get("name"), 300)
            kind = raw.get("type")
            if not name or kind not in {"RecommendedExam", "TriageDepartment"}:
                continue
            expected_relation = (
                "REQUIRES_EXAM" if kind == "RecommendedExam" else "TRIAGE_TO"
            )
            bound = _bind_decision_path(
                raw.get("support"),
                mechanism_evidence,
                expected_relation,
            )
            if bound is None:
                continue
            mechanism, evidence = bound
            path = ReasoningPath(
                evidence=evidence,
                mechanism=mechanism,
                decision=name,
                # This certifies a structurally verified graph path, not disease
                # likelihood or any other clinical probability.
                confidence=1.0,
            )
            if kind == "RecommendedExam":
                if name in exams or len(exams) >= 5:
                    continue
                exams.append(name)
                reasoning_paths.append(path)
                continue
            if any(candidate == name for candidate, _path in route_candidates):
                continue
            route_candidates.append((name, path))

    departments: list[str] = []
    resolved = resolve_department([name for name, _path in route_candidates])
    if resolved.status in {"single", "emergency"} and resolved.name is not None:
        departments.append(resolved.name)
        for candidate, path in route_candidates:
            candidate_resolution = resolve_department([candidate])
            if candidate_resolution.code == resolved.code:
                reasoning_paths.append(
                    path.model_copy(update={"decision": resolved.name})
                )
                break
    return DiagnosisStageOutput(
        diagnoses=[],
        differential_diagnoses=[],
        recommended_exams=exams,
        management=["请由接诊医生结合病史、查体和必要检查制定处置计划"],
        triage_departments=departments,
        reasoning_paths=reasoning_paths,
    )


def _bound_mechanism_evidence(
    kg_result: Mapping[str, object],
    published_mechanisms: frozenset[str],
) -> dict[str, list[str]]:
    """Return only positive Evidence -> Mechanism bindings emitted by the graph."""

    bindings: dict[str, list[str]] = {}
    raw_evidence = kg_result.get("evidence_hits")
    if not isinstance(raw_evidence, list):
        return bindings
    evidence_hits = {
        name
        for row in raw_evidence[:30]
        if isinstance(row, dict)
        and (name := _short_text(row.get("name"), 300))
    }
    if not evidence_hits:
        return bindings
    raw_items = kg_result.get("mechanisms")
    if not isinstance(raw_items, list):
        return bindings
    for raw in raw_items[:20]:
        if not isinstance(raw, dict):
            continue
        mechanism = _short_text(raw.get("name"), 300)
        score = raw.get("score")
        support = raw.get("support")
        if (
            not mechanism
            or mechanism not in published_mechanisms
            or not _finite_number(score)
            or float(score) <= 0
        ):
            continue
        if not isinstance(support, list):
            continue
        evidence: list[str] = []
        for row in support[:20]:
            if not isinstance(row, dict) or row.get("relation") != "SUPPORTS":
                continue
            weight = row.get("weight")
            label = _short_text(row.get("evidence"), 300)
            if (
                not label
                or label not in evidence_hits
                or not _finite_number(weight)
                or float(weight) <= 0
                or label in evidence
            ):
                continue
            evidence.append(label)
        if evidence:
            bindings[mechanism] = evidence
    return bindings


def _bind_decision_path(
    value: object,
    mechanism_evidence: Mapping[str, list[str]],
    expected_relation: str,
) -> tuple[str, list[str]] | None:
    """Bind one Decision to a graph-supported mechanism and its source evidence."""

    if not isinstance(value, list):
        return None
    best: tuple[float, str, list[str]] | None = None
    for row in value[:20]:
        if not isinstance(row, dict) or row.get("relation") != expected_relation:
            continue
        mechanism = _short_text(row.get("mechanism"), 300)
        added_score = row.get("added_score")
        evidence = mechanism_evidence.get(mechanism)
        if (
            evidence
            and _finite_number(added_score)
            and float(added_score) > 0
        ):
            score = float(added_score)
            if best is None or score > best[0]:
                best = (score, mechanism, list(evidence))
    return None if best is None else (best[1], best[2])


def _critic_output() -> CriticStageOutput:
    actions = CriticActions(
        rollback_required=False,
        rewrite_required=False,
        trigger_followup_questions=[
            "请医生核对症状部位、持续时间、诱因及伴随危险信号",
            "请根据查体和必要检查排除紧急情况",
        ],
    )
    return CriticStageOutput(
        flags=[
            CriticFlag(
                type="reasoning_gap",
                message=(
                    "当前为离线知识图谱关联结果，未运行外部模型四阶段 Agent 链；"
                    "所有 score/confidence 仅表示确定性规则匹配或结构绑定，"
                    "不是临床概率。"
                ),
            )
        ],
        missing_info=["需由医生核对完整病史、查体和检查结果"],
        actions=actions,
        can_conclude=False,
    )


def _validated_citations(value: object) -> list[SafeKnowledgeCitation]:
    if not isinstance(value, dict) or set(value) != set(RETRIEVAL_LIMITS):
        raise AgentRunError("RAG_UNAVAILABLE")
    kind_map = {
        "text_units": "text_unit",
        "entities": "entity",
        "communities": "mechanism_community",
    }
    citations: list[SafeKnowledgeCitation] = []
    seen: set[str] = set()
    for collection, limit in RETRIEVAL_LIMITS.items():
        rows = value.get(collection)
        if not isinstance(rows, list) or not rows:
            raise AgentRunError("RAG_UNAVAILABLE")
        collection_added = 0
        for row in rows[:limit]:
            if not isinstance(row, dict):
                raise AgentRunError("RAG_UNAVAILABLE")
            citation_id = _short_text(row.get("citation") or row.get("id"), 200)
            title = _short_text(row.get("title"), 200)
            source = _short_text(row.get("source"), 200)
            snippet = _short_text(row.get("text"), 260)
            score = row.get("score")
            if (
                not citation_id
                or not title
                or not source
                or not snippet
                or not _finite_number(score)
                or not -1 <= float(score) <= 1
            ):
                raise AgentRunError("RAG_UNAVAILABLE")
            if citation_id in seen:
                raise AgentRunError("RAG_UNAVAILABLE")
            seen.add(citation_id)
            collection_added += 1
            citations.append(
                SafeKnowledgeCitation(
                    id=citation_id,
                    title=title,
                    source=source,
                    snippet=snippet,
                    kind=kind_map[collection],  # type: ignore[arg-type]
                    score=round(float(score), 6),
                )
            )
        if collection_added == 0:
            raise AgentRunError("RAG_UNAVAILABLE")
    return citations[:20]


def _short_text(value: object, limit: int) -> str:
    return str(value).strip()[:limit] if isinstance(value, str) else ""


def _finite_number(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _version(value: object, attribute: str) -> str:
    raw = getattr(value, attribute)
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("runtime version is invalid")
    return raw.strip()[:200]
