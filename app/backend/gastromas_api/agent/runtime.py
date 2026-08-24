"""Strict four-stage GastroMAS Agent orchestration over verified local context."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Annotated, Literal, Protocol, TypeAlias, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from ..departments import resolve_department
from .prompts import PROMPT_VERSION, STAGE_PROMPTS, StageName


AGENT_VERSION = "gastromas-agent-runtime-v1"
RETRIEVAL_LIMITS = {"text_units": 5, "entities": 5, "communities": 2}
FORBIDDEN_AUDIT_KEYS = frozenset(
    {"raw_response", "reasoning_content", "usage", "finish_reason", "system_prompt"}
)
RUNTIME_PROVIDER_ERROR_CODES = frozenset(
    {
        "MODEL_PROVIDER_NOT_CONFIGURED",
        "MODEL_REQUEST_REJECTED",
        "MODEL_PROVIDER_UNAVAILABLE",
        "MODEL_RESPONSE_INVALID",
    }
)

NameText: TypeAlias = Annotated[str, Field(min_length=1, max_length=200)]
ShortText: TypeAlias = Annotated[str, Field(min_length=1, max_length=300)]
ExplanationText: TypeAlias = Annotated[str, Field(min_length=1, max_length=1000)]


class StrictAgentModel(BaseModel):
    """Fail closed on unknown stage, result, and provenance fields."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        str_strip_whitespace=True,
    )


class AgentCase(StrictAgentModel):
    case_id: str = Field(min_length=1, max_length=128)
    case_text: str = Field(min_length=1, max_length=8000)


class EvidenceNode(StrictAgentModel):
    name: NameText
    type: Literal[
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
    ]
    polarity: Literal["positive", "negative"]
    source_span: str = Field(min_length=1, max_length=500)
    confidence: float = Field(ge=0, le=1)


class EvidenceStageOutput(StrictAgentModel):
    evidence_nodes: list[EvidenceNode] = Field(max_length=30)
    missing_key_evidence: list[ShortText] = Field(max_length=20)


class MechanismItem(StrictAgentModel):
    name: NameText
    score: float = Field(ge=0, le=1)
    supporting_evidence: list[ShortText] = Field(max_length=20)
    conflicting_evidence: list[ShortText] = Field(max_length=20)
    reason: ExplanationText


class MechanismStageOutput(StrictAgentModel):
    mechanisms: list[MechanismItem] = Field(max_length=20)
    uncertainties: list[ShortText] = Field(max_length=20)


class ReasoningPath(StrictAgentModel):
    evidence: list[ShortText] = Field(max_length=20)
    mechanism: ShortText
    decision: ShortText
    confidence: float = Field(ge=0, le=1)


class DiagnosisStageOutput(StrictAgentModel):
    diagnoses: list[ShortText] = Field(max_length=10)
    differential_diagnoses: list[ShortText] = Field(max_length=10)
    recommended_exams: list[ShortText] = Field(max_length=20)
    management: list[ShortText] = Field(max_length=20)
    triage_departments: list[ShortText] = Field(max_length=10)
    reasoning_paths: list[ReasoningPath] = Field(max_length=20)


class CriticFlag(StrictAgentModel):
    type: Literal[
        "safety",
        "reasoning_gap",
        "missing_evidence",
        "conflict",
        "overdiagnosis",
    ]
    message: str = Field(min_length=1, max_length=500)


class CriticActions(StrictAgentModel):
    closed_nodes: list[ShortText] = Field(default_factory=list, max_length=20)
    cut_edges: list[ShortText] = Field(default_factory=list, max_length=20)
    rollback_required: bool = False
    rewrite_required: bool = False
    trigger_followup_questions: list[ShortText] = Field(
        default_factory=list,
        max_length=20,
    )


class CriticStageOutput(StrictAgentModel):
    flags: list[CriticFlag] = Field(max_length=20)
    missing_info: list[ShortText] = Field(max_length=20)
    actions: CriticActions
    can_conclude: bool


StageOutput: TypeAlias = (
    EvidenceStageOutput
    | MechanismStageOutput
    | DiagnosisStageOutput
    | CriticStageOutput
)
STAGE_MODELS: dict[StageName, type[StageOutput]] = {
    "evidence": EvidenceStageOutput,
    "mechanism": MechanismStageOutput,
    "diagnosis": DiagnosisStageOutput,
    "critic": CriticStageOutput,
}


class AnalysisProvenance(StrictAgentModel):
    agent_version: str = Field(min_length=1, max_length=100)
    prompt_version: str = Field(min_length=1, max_length=100)
    provider: str = Field(min_length=1, max_length=100)
    provider_model: str = Field(min_length=1, max_length=200)
    provider_api_version: str = Field(min_length=1, max_length=100)
    kg_version: str = Field(min_length=1, max_length=200)
    index_version: str = Field(min_length=1, max_length=200)
    embedder_version: str = Field(min_length=1, max_length=200)
    retrieval_used: bool


class SafeKnowledgeCitation(StrictAgentModel):
    id: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=200)
    source: str = Field(min_length=1, max_length=200)
    snippet: str = Field(min_length=1, max_length=260)
    kind: Literal["text_unit", "entity", "mechanism_community"]
    score: float = Field(ge=-1, le=1)


class AnalysisResult(StrictAgentModel):
    case_id: str = Field(min_length=1, max_length=128)
    evidence: EvidenceStageOutput
    mechanisms: MechanismStageOutput
    decisions: DiagnosisStageOutput
    critic: CriticStageOutput
    review_recommendations: CriticActions
    needs_clinician_review: bool
    provenance: AnalysisProvenance
    knowledge_citations: list[SafeKnowledgeCitation] = Field(max_length=20)
    generated_at: datetime

    @field_validator("generated_at")
    @classmethod
    def require_aware_utc_timestamp(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("generated_at must be timezone-aware")
        return value.astimezone(UTC)


class GraphProtocol(Protocol):
    version: str

    def score_paths(self, case_text: str) -> dict[str, object]: ...


class IndexManifestProtocol(Protocol):
    version: str
    embedder: str


class IndexProtocol(Protocol):
    manifest: IndexManifestProtocol

    def search(
        self,
        text: str,
        top_k: Mapping[str, int],
    ) -> dict[str, list[dict[str, object]]]: ...


class ProviderProtocol(Protocol):
    provider_name: str
    model: str

    def complete(
        self,
        stage: StageName,
        system_prompt: str,
        payload: dict[str, object],
    ) -> object: ...


class AgentRunError(RuntimeError):
    """Non-leaking stable failure from the real Agent path."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


OutputT = TypeVar("OutputT", bound=StageOutput)


class AgentRuntime:
    """Run evidence -> mechanism -> diagnosis -> critic with no fallback."""

    def __init__(
        self,
        *,
        graph: GraphProtocol,
        index: IndexProtocol,
        provider: ProviderProtocol,
    ) -> None:
        self.graph = graph
        self.index = index
        self.provider = provider

    def run(
        self,
        case: AgentCase,
        progress: Callable[[str, int], None],
    ) -> AnalysisResult:
        progress("retrieving", 10)
        retrieval_failed = False
        kg_result: object = None
        retrieved: object = None
        try:
            kg_result = self.graph.score_paths(case.case_text)
            retrieved = self.index.search(case.case_text, RETRIEVAL_LIMITS)
        except Exception:
            retrieval_failed = True
        if retrieval_failed:
            raise AgentRunError("RAG_UNAVAILABLE")
        if not isinstance(kg_result, dict):
            raise AgentRunError("RAG_UNAVAILABLE")
        _validate_retrieval_ready(retrieved)
        assert isinstance(retrieved, dict)
        compact_retrieved = _compact_retrieval(retrieved)

        progress("evidence", 25)
        evidence = self._complete(
            "evidence",
            {
                "case_id": case.case_id,
                "case_text": case.case_text,
                "kg_evidence_candidates": _compact_hits(
                    kg_result.get("evidence_hits"),
                    20,
                ),
            },
            EvidenceStageOutput,
        )

        progress("mechanism", 50)
        mechanism = self._complete(
            "mechanism",
            {
                "case_id": case.case_id,
                "case_text": case.case_text,
                "evidence_agent_output": evidence.model_dump(mode="json"),
                "kg_mechanism_candidates": _compact_hits(
                    kg_result.get("mechanisms"),
                    12,
                ),
                "retrieved_context": compact_retrieved,
            },
            MechanismStageOutput,
        )

        progress("diagnosis", 72)
        diagnosis = self._complete(
            "diagnosis",
            {
                "case_id": case.case_id,
                "case_text": case.case_text,
                "evidence_agent_output": evidence.model_dump(mode="json"),
                "mechanism_agent_output": mechanism.model_dump(mode="json"),
                "kg_decision_candidates": _compact_hits(
                    kg_result.get("decisions"),
                    20,
                ),
                "retrieved_context": compact_retrieved,
            },
            DiagnosisStageOutput,
        )
        diagnosis = _canonicalize_produced_diagnosis(diagnosis)

        progress("critic", 90)
        critic = self._complete(
            "critic",
            {
                "case_id": case.case_id,
                "case_text": case.case_text,
                "evidence_agent_output": evidence.model_dump(mode="json"),
                "mechanism_agent_output": mechanism.model_dump(mode="json"),
                "diagnosis_agent_output": diagnosis.model_dump(mode="json"),
            },
            CriticStageOutput,
        )
        progress("finalizing", 95)

        actions = critic.actions
        needs_review = (
            not critic.can_conclude
            or actions.rollback_required
            or actions.rewrite_required
        )
        manifest = self.index.manifest
        provenance_failed = False
        provenance: AnalysisProvenance | None = None
        try:
            provenance = AnalysisProvenance(
                agent_version=AGENT_VERSION,
                prompt_version=PROMPT_VERSION,
                provider=_safe_version(self.provider.provider_name),
                provider_model=_safe_version(self.provider.model),
                provider_api_version=_safe_version(
                    getattr(self.provider, "api_version", "protocol-v1")
                ),
                kg_version=_safe_version(self.graph.version),
                index_version=_safe_version(manifest.version),
                embedder_version=_safe_version(manifest.embedder),
                retrieval_used=True,
            )
        except (AttributeError, ValidationError):
            provenance_failed = True
        if provenance_failed or provenance is None:
            raise AgentRunError("RAG_UNAVAILABLE")
        knowledge_citations = _knowledge_citations(compact_retrieved)
        return AnalysisResult(
            case_id=case.case_id,
            evidence=evidence,
            mechanisms=mechanism,
            decisions=diagnosis,
            critic=critic,
            review_recommendations=actions,
            needs_clinician_review=needs_review,
            provenance=provenance,
            knowledge_citations=knowledge_citations,
            generated_at=datetime.now(UTC),
        )

    def _complete(
        self,
        stage: StageName,
        payload: dict[str, object],
        model: type[OutputT],
    ) -> OutputT:
        if _contains_forbidden_audit_key(payload):
            raise AgentRunError("MODEL_RESPONSE_INVALID")
        failure_code: str | None = None
        raw: object = None
        try:
            raw = self.provider.complete(stage, STAGE_PROMPTS[stage], payload)
        except Exception as exc:
            code = getattr(exc, "code", "MODEL_PROVIDER_UNAVAILABLE")
            if code not in RUNTIME_PROVIDER_ERROR_CODES:
                code = "MODEL_PROVIDER_UNAVAILABLE"
            failure_code = code
        if failure_code is not None:
            payload = {}
            raw = None
            raise AgentRunError(failure_code)
        validation_failed = False
        try:
            validated = model.model_validate(raw)
        except ValidationError:
            validation_failed = True
            validated = None
        if validation_failed or validated is None:
            payload = {}
            raw = None
            raise AgentRunError("MODEL_RESPONSE_INVALID")
        return validated


def _canonicalize_produced_diagnosis(
    diagnosis: DiagnosisStageOutput,
) -> DiagnosisStageOutput:
    """Validate only newly produced routes without narrowing historical rows."""

    departments = diagnosis.triage_departments
    if not departments:
        return diagnosis
    if len(departments) != 1:
        raise AgentRunError("MODEL_RESPONSE_INVALID")
    resolved = resolve_department(departments)
    if resolved.status not in {"single", "emergency"} or resolved.name is None:
        raise AgentRunError("MODEL_RESPONSE_INVALID")
    return diagnosis.model_copy(
        update={"triage_departments": [resolved.name]}
    )


def _safe_version(value: object) -> str:
    text = str(value).strip()
    if not text:
        raise ValueError("version is empty")
    return text[:200]


def _validate_retrieval_ready(
    retrieved: object,
) -> None:
    if not isinstance(retrieved, dict) or set(retrieved) != set(RETRIEVAL_LIMITS):
        raise AgentRunError("RAG_UNAVAILABLE")
    if any(
        not isinstance(retrieved[name], list) or not retrieved[name]
        for name in RETRIEVAL_LIMITS
    ):
        raise AgentRunError("RAG_UNAVAILABLE")


def _compact_hits(value: object, limit: int) -> list[dict[str, object]]:
    if not isinstance(value, list):
        return []
    allowed = ("node_id", "name", "layer", "type", "scope", "matched_term", "score")
    compact: list[dict[str, object]] = []
    for item in value[:limit]:
        if not isinstance(item, dict):
            continue
        row: dict[str, object] = {}
        for key in allowed:
            raw = item.get(key)
            if isinstance(raw, str):
                row[key] = raw[:200]
            elif key == "score" and isinstance(raw, (int, float)) and not isinstance(raw, bool):
                row[key] = round(float(raw), 4)
        if row:
            compact.append(row)
    return compact


def _compact_retrieval(
    retrieved: dict[str, list[dict[str, object]]],
) -> dict[str, list[dict[str, object]]]:
    kind_by_collection = {
        "text_units": "text_unit",
        "entities": "entity",
        "communities": "mechanism_community",
    }
    compact: dict[str, list[dict[str, object]]] = {}
    for name, limit in RETRIEVAL_LIMITS.items():
        rows: list[dict[str, object]] = []
        for item in retrieved[name][:limit]:
            if not isinstance(item, dict):
                continue
            score = item.get("score")
            citation_id = str(item.get("citation") or item.get("id") or "")[:200]
            title = str(item.get("title") or "")[:200]
            source = str(item.get("source") or "")[:200]
            snippet = str(item.get("text") or "")[:260]
            if (
                not citation_id
                or not title
                or not source
                or not snippet
                or not isinstance(score, (int, float))
                or isinstance(score, bool)
                or not -1 <= float(score) <= 1
            ):
                continue
            rows.append(
                {
                    "id": citation_id,
                    "title": title,
                    "kind": kind_by_collection[name],
                    "source": source,
                    "snippet": snippet,
                    "score": round(float(score), 6),
                }
            )
        if not rows:
            raise AgentRunError("RAG_UNAVAILABLE")
        compact[name] = rows
    return compact


def _knowledge_citations(
    retrieved: dict[str, list[dict[str, object]]],
) -> list[SafeKnowledgeCitation]:
    citations: list[SafeKnowledgeCitation] = []
    seen: set[str] = set()
    for name in RETRIEVAL_LIMITS:
        for row in retrieved[name]:
            citation = SafeKnowledgeCitation.model_validate(row)
            if citation.id in seen:
                continue
            seen.add(citation.id)
            citations.append(citation)
    return citations


def _contains_forbidden_audit_key(value: object) -> bool:
    if isinstance(value, dict):
        return any(
            str(key).lstrip("_") in FORBIDDEN_AUDIT_KEYS
            or _contains_forbidden_audit_key(item)
            for key, item in value.items()
        )
    if isinstance(value, list):
        return any(_contains_forbidden_audit_key(item) for item in value)
    return False
