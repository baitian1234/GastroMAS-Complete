"""Strict data contracts shared by the four Nexent inference tool groups."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Identifier = Annotated[
    str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
]
Layer = Literal["Evidence", "Mechanism", "Decision"]
Polarity = Literal["positive", "negative", "uncertain"]


class InferenceError(RuntimeError):
    def __init__(self, code: str, status_code: int = 409):
        self.code, self.status_code = code, status_code
        super().__init__(code)


class Contract(BaseModel):
    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=False, allow_inf_nan=False
    )


class ApiError(Contract):
    code: str = Field(description="稳定错误码；不包含病例正文、服务密钥或内部异常。")


class Observation(Contract):
    evidence_id: Identifier
    name: str = Field(min_length=1, max_length=200)
    polarity: Polarity
    source_span: str = Field(min_length=1, max_length=2000)
    source_start: int | None = Field(default=None, ge=0)
    source_end: int | None = Field(default=None, ge=1)
    source_id: Identifier
    source_type: Literal["text", "image", "patient_answer"] = "text"
    page_number: int | None = Field(default=None, ge=1)
    model_version: str | None = Field(default=None, max_length=200)
    source_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def paired_offsets(self):
        if (self.source_start is None) != (self.source_end is None):
            raise ValueError("source_start and source_end must be provided together")
        if self.source_start is not None and self.source_end <= self.source_start:
            raise ValueError("source_end must follow source_start")
        return self


class MapEvidenceRequest(Contract):
    request_id: Identifier
    case_id: Identifier
    kg_version: str = Field(min_length=1, max_length=200)
    case_text: str = Field(min_length=1, max_length=32000)
    evidence: list[Observation] = Field(min_length=1, max_length=80)
    parent_run_id: Identifier | None = None

    @model_validator(mode="after")
    def unique_evidence_ids(self):
        if len({x.evidence_id for x in self.evidence}) != len(self.evidence):
            raise ValueError("evidence_id must be unique")
        return self


class RunQuery(Contract):
    run_id: Identifier
    kg_version: str = Field(min_length=1, max_length=200)


class MutationRequest(RunQuery):
    request_id: Identifier
    expected_revision: int = Field(ge=1, strict=True)


class LayerPair(Contract):
    source_layer: Layer
    target_layer: Layer

    @model_validator(mode="after")
    def adjacent_layers(self):
        if (self.source_layer, self.target_layer) not in {
            ("Evidence", "Mechanism"),
            ("Mechanism", "Decision"),
        }:
            raise ValueError(
                "only Evidence→Mechanism or Mechanism→Decision is supported"
            )
        return self


class ExpandRequest(RunQuery, LayerPair):
    limit: int = Field(default=100, ge=1, le=200, strict=True)


class CrossLayerRequest(MutationRequest, LayerPair):
    feedback: list[Annotated[str, Field(min_length=1, max_length=1000)]] = Field(
        default_factory=list, max_length=20
    )


class MappedEvidence(Contract):
    evidence_id: Identifier
    node_id: str
    name: str
    type: str
    polarity: Polarity
    source_span: str
    source_id: Identifier


class SourceReference(Contract):
    record_id: str
    kind: Literal["textbook", "schema"]
    title: str
    source_file: str = ""
    chapter: str = ""
    page_start: int | None = None
    page_end: int | None = None
    resolved: bool


class SupportPath(Contract):
    path_id: str
    node_ids: list[str]
    edge_ids: list[str]
    evidence_ids: list[str]
    effect: Literal["supports", "opposes", "uncertain"]
    source_references: list[SourceReference]


class ContextNode(Contract):
    node_id: str
    name: str
    layer: Layer
    type: str


class ContextEdge(Contract):
    edge_id: str
    source: str
    target: str
    relation: str
    weight: float
    source_references: list[SourceReference]


class KnowledgePassage(Contract):
    record_id: str
    citation: str
    title: str
    snippet: str = Field(max_length=800)
    source_file: str
    chapter: str
    page_start: int | None
    page_end: int | None
    retrieval_score: float


class GraphContext(Contract):
    run_id: str
    revision: int
    kg_version: str
    source_layer: Layer
    target_layer: Layer
    nodes: list[ContextNode]
    edges: list[ContextEdge]
    paths: list[SupportPath]
    retrieved_knowledge: list[KnowledgePassage] = Field(
        default_factory=list, max_length=5
    )
    truncated: bool = False


class ModelHypothesis(Contract):
    node_id: str = Field(min_length=1, max_length=200)
    score: float = Field(ge=0, le=1)
    supporting_evidence_ids: list[Identifier] = Field(max_length=80)
    conflicting_evidence_ids: list[Identifier] = Field(
        default_factory=list, max_length=80
    )
    reason: str = Field(min_length=1, max_length=2000)


class ModelStageOutput(Contract):
    results: list[ModelHypothesis] = Field(max_length=40)
    uncertainties: list[str] = Field(default_factory=list, max_length=30)


class Hypothesis(ModelHypothesis):
    name: str
    type: str
    status: Literal["inferred_hypothesis", "candidate_decision"]


class StageRecord(Contract):
    source_layer: Layer
    target_layer: Layer
    input_revision: int
    mode: Literal["agents", "kg_only"]
    provider: str
    model: str
    prompt_version: str = "chestmas-cross-layer-v1"
    index_version: str = ""
    retrieved_knowledge: list[KnowledgePassage] = Field(
        default_factory=list, max_length=5
    )
    results: list[Hypothesis]
    paths: list[SupportPath]
    uncertainties: list[str]
    feedback: list[str] = Field(default_factory=list)
    generated_at: str


class ReviewResult(Contract):
    can_conclude: bool
    flags: list[str] = Field(default_factory=list, max_length=50)
    missing_info: list[str] = Field(default_factory=list, max_length=50)
    needs_clinician_review: bool = True
    checked_revision: int
    provider: str
    model: str


class ModelReview(Contract):
    can_conclude: bool
    flags: list[str] = Field(max_length=30)
    missing_info: list[str] = Field(max_length=30)


class VerificationResult(Contract):
    run_id: str
    revision: int
    kg_version: str
    structural_support_valid: bool
    sources_resolved: bool
    clinical_correctness_verified: bool = False
    issues: list[str]
    paths_checked: int
    schema_only_path_count: int


class MissingInfoResult(Contract):
    run_id: str
    revision: int
    needs_more_info: bool
    needs_clinician_review: bool
    items: list[str]
    purposes: list[str]


class CaseRun(Contract):
    run_id: str
    case_id: str
    round_number: int
    parent_run_id: str | None
    kg_version: str
    revision: int
    case_text: str
    observations: list[Observation]
    mapped_evidence: list[MappedEvidence]
    unmapped_evidence_ids: list[str]
    mechanism_stage: StageRecord | None = None
    decision_stage: StageRecord | None = None
    review: ReviewResult | None = None
    created_at: str
    updated_at: str


def utc_now() -> str:
    return datetime.now(UTC).isoformat()
