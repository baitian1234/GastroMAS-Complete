from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from time import sleep
from types import SimpleNamespace

import pytest
from pydantic import SecretStr

from gastromas_api.agent.graph import GraphSnapshot
from gastromas_api.agent.kg_only import KG_ONLY_AGENT_VERSION, KgOnlyRuntime
from gastromas_api.agent.retrieval import KnowledgeIndex
from gastromas_api.agent.runtime import AgentCase, AgentRunError, AgentRuntime
from gastromas_api.config import Settings
from gastromas_api.projections import (
    CaseProjectionSource,
    to_doctor_case_view,
    to_patient_view,
)
from gastromas_api.runtime_factory import (
    RuntimeBundle,
    RuntimeFactoryError,
    build_runtime,
)
from gastromas_api.security import SafetyResult


@pytest.fixture(scope="module")
def real_graph() -> GraphSnapshot:
    kg_dir = Path(__file__).resolve().parents[1] / "data" / "kg"
    return GraphSnapshot.load(kg_dir)


@pytest.fixture(scope="module")
def real_index(
    tmp_path_factory: pytest.TempPathFactory,
    real_graph: GraphSnapshot,
) -> KnowledgeIndex:
    del real_graph
    kg_dir = Path(__file__).resolve().parents[1] / "data" / "kg"
    index_dir = tmp_path_factory.mktemp("kg-only-index") / "index"
    return KnowledgeIndex.build(kg_dir, index_dir)


def test_real_kg_only_runtime_is_conservative_auditable_and_not_a_fake_agent(
    real_graph: GraphSnapshot,
    real_index: KnowledgeIndex,
) -> None:
    progress: list[tuple[str, int]] = []
    runtime = KgOnlyRuntime(graph=real_graph, index=real_index)

    result = runtime.run(
        AgentCase(
            case_id="case-real-kg-only",
            case_text="58岁，呕血伴晕厥，黑便两天，无明显胸痛。",
        ),
        lambda stage, value: progress.append((stage, value)),
    )

    assert len(real_graph.nodes) == 348
    assert len(real_graph.edges) == 1599
    assert real_graph.document_count == 2591
    assert progress == [
        ("retrieving", 10),
        ("evidence", 25),
        ("mechanism", 50),
        ("diagnosis", 72),
        ("critic", 90),
        ("finalizing", 95),
    ]
    assert {node.name for node in result.evidence.evidence_nodes} >= {"呕血", "黑便"}
    assert result.mechanisms.mechanisms
    assert result.decisions.diagnoses == []
    assert result.decisions.differential_diagnoses == []
    assert result.decisions.reasoning_paths
    published_mechanisms = {
        item.name for item in result.mechanisms.mechanisms
    }
    assert all(
        path.mechanism in published_mechanisms
        for path in result.decisions.reasoning_paths
    )
    assert {
        path.decision for path in result.decisions.reasoning_paths
    } == set(result.decisions.recommended_exams + result.decisions.triage_departments)
    assert all(path.evidence and path.mechanism for path in result.decisions.reasoning_paths)
    assert all(path.confidence == 1.0 for path in result.decisions.reasoning_paths)
    assert result.decisions.recommended_exams
    assert result.critic.can_conclude is False
    assert result.needs_clinician_review is True
    assert result.provenance.agent_version == KG_ONLY_AGENT_VERSION
    assert result.provenance.provider == "local-knowledge-graph"
    assert result.provenance.provider_model == "kg-only-conservative-v1"
    assert result.provenance.retrieval_used is True
    assert result.knowledge_citations
    serialized = result.model_dump_json().lower()
    assert "mock" not in serialized
    assert "fake" not in serialized
    assert "raw_response" not in serialized
    assert "reasoning_content" not in serialized


def test_kg_only_runtime_fails_closed_when_any_real_retrieval_collection_is_empty(
    real_graph: GraphSnapshot,
) -> None:
    class EmptyIndex:
        manifest = SimpleNamespace(version="empty-index", embedder="empty")

        def search(self, _text: str, _top_k: object) -> dict[str, list[object]]:
            return {"text_units": [], "entities": [], "communities": []}

    runtime = KgOnlyRuntime(graph=real_graph, index=EmptyIndex())  # type: ignore[arg-type]

    with pytest.raises(AgentRunError, match="RAG_UNAVAILABLE"):
        runtime.run(
            AgentCase(case_id="case-empty", case_text="腹痛"),
            lambda _stage, _value: None,
        )


def test_kg_only_result_respects_patient_isolation_and_doctor_provenance(
    real_graph: GraphSnapshot,
    real_index: KnowledgeIndex,
) -> None:
    case_id = "9fd9fdfd-43db-4977-891b-54dc459d8cf7"
    analysis = KgOnlyRuntime(graph=real_graph, index=real_index).run(
        AgentCase(case_id=case_id, case_text="黑便伴头晕两天"),
        lambda _stage, _value: None,
    )
    source = CaseProjectionSource(
        id=case_id,
        status="waiting",
        analysis_status="succeeded",
        base_urgency="routine",
        chief_complaint="黑便伴头晕两天",
        updated_at=datetime.now(UTC),
        revision=2,
    )

    patient = to_patient_view(source, analysis, SafetyResult.routine())
    doctor = to_doctor_case_view(source, analysis, SafetyResult.routine(), None)

    assert set(patient.model_dump()) == {
        "id",
        "status",
        "analysis_status",
        "urgency",
        "department",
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
    assert patient.possible_directions == []
    assert patient.recommended_exams == []
    assert patient.management == []
    assert "diagnos" not in patient.model_dump_json().lower()
    assert doctor.candidate_directions == []
    assert doctor.provenance is not None
    assert doctor.provenance.provider == "local-knowledge-graph"
    assert doctor.critic_gaps
    assert not any(
        "推理路径机制来源绑定失败" in gap
        for gap in doctor.critic_gaps
    )


def test_runtime_factory_builds_explicit_kg_only_without_provider_or_key(
    real_graph: GraphSnapshot,
    real_index: KnowledgeIndex,
) -> None:
    bundle = build_runtime(
        Settings(agent_mode="kg_only"),
        graph=real_graph,
        index=real_index,
    )

    assert isinstance(bundle.runtime, KgOnlyRuntime)
    assert bundle.provider is None
    bundle.close()
    bundle.close()


@pytest.mark.parametrize(
    ("settings", "code"),
    [
        (
            Settings(agent_mode="agents", external_llm_enabled=False),
            "EXTERNAL_LLM_DISABLED",
        ),
        (
            Settings(agent_mode="agents", external_llm_enabled=True),
            "MODEL_PROVIDER_NOT_CONFIGURED",
        ),
    ],
)
def test_agents_factory_never_silently_falls_back(
    settings: Settings,
    code: str,
    real_graph: GraphSnapshot,
    real_index: KnowledgeIndex,
) -> None:
    with pytest.raises(RuntimeFactoryError, match=code):
        build_runtime(settings, graph=real_graph, index=real_index)


def test_agents_factory_passes_validated_settings_and_closes_provider_once(
    real_graph: GraphSnapshot,
    real_index: KnowledgeIndex,
) -> None:
    calls: list[dict[str, object]] = []

    class FakeProvider:
        provider_name = "test-provider"
        api_version = "test-v1"
        model = "test-model"

        def __init__(self, **kwargs: object) -> None:
            calls.append(kwargs)
            self.close_count = 0

        def complete(self, *_args: object, **_kwargs: object) -> object:
            raise AssertionError("factory test must not call a model")

        def close(self) -> None:
            self.close_count += 1

    settings = Settings(
        agent_mode="agents",
        external_llm_enabled=True,
        llm_api_key=SecretStr("provider-test-key"),
        llm_send_thinking=True,
        llm_send_reasoning_effort=False,
        llm_send_response_format=True,
        llm_strict_json_schema=True,
        llm_require_parameters=True,
    )
    bundle = build_runtime(
        settings,
        graph=real_graph,
        index=real_index,
        provider_factory=FakeProvider,
    )

    assert isinstance(bundle.runtime, AgentRuntime)
    assert isinstance(bundle.provider, FakeProvider)
    assert len(calls) == 1
    assert calls[0]["api_key"] == settings.llm_api_key
    assert calls[0]["base_url"] == settings.llm_base_url
    assert calls[0]["allowed_hosts"] == settings.llm_allowed_hosts
    assert calls[0]["model"] == settings.llm_model
    assert calls[0]["send_thinking"] is True
    assert calls[0]["send_reasoning_effort"] is False
    assert calls[0]["send_response_format"] is True
    assert calls[0]["strict_json_schema"] is True
    assert calls[0]["require_parameters"] is True
    bundle.close()
    bundle.close()
    assert bundle.provider.close_count == 1


@pytest.mark.parametrize(
    "malformation",
    [
        "missing_complete",
        "noncallable_complete",
        "empty_provider_name",
        "unsafe_provider_name",
        "empty_model",
        "unsafe_model",
        "noncallable_close",
        "raising_metadata",
    ],
)
def test_agents_factory_rejects_and_closes_malformed_provider_before_publish(
    malformation: str,
    real_graph: GraphSnapshot,
    real_index: KnowledgeIndex,
) -> None:
    created: list[object] = []

    class MalformedProvider:
        provider_name: object = "test-provider"
        model: object = "test-model"

        def __init__(self) -> None:
            self.close_count = 0
            if malformation == "noncallable_complete":
                self.complete = None  # type: ignore[assignment]
            if malformation == "empty_provider_name":
                self.provider_name = ""
            if malformation == "unsafe_provider_name":
                self.provider_name = "provider\nsecret"
            if malformation == "empty_model":
                self.model = " "
            if malformation == "unsafe_model":
                self.model = "model?key=secret"
            if malformation == "noncallable_close":
                self.close = "not-callable"  # type: ignore[method-assign]

        if malformation != "missing_complete":

            def complete(self, *_args: object, **_kwargs: object) -> object:
                raise AssertionError("must not be called")

        if malformation == "raising_metadata":

            @property
            def provider_name(self) -> object:  # type: ignore[no-redef]
                raise RuntimeError("private provider failure")

        def close(self) -> None:
            self.close_count += 1

    def factory(**_kwargs: object) -> object:
        provider = MalformedProvider()
        created.append(provider)
        return provider

    settings = Settings(
        agent_mode="agents",
        external_llm_enabled=True,
        llm_api_key=SecretStr("provider-test-key"),
    )
    with pytest.raises(RuntimeFactoryError, match="MODEL_PROVIDER_NOT_CONFIGURED"):
        build_runtime(
            settings,
            graph=real_graph,
            index=real_index,
            provider_factory=factory,
        )

    assert len(created) == 1
    provider = created[0]
    if malformation != "noncallable_close":
        assert getattr(provider, "close_count") == 1


def test_runtime_bundle_close_is_thread_safe_exactly_once(
    real_graph: GraphSnapshot,
    real_index: KnowledgeIndex,
) -> None:
    class SlowProvider:
        def __init__(self) -> None:
            self.close_count = 0
            self.lock = Lock()

        def close(self) -> None:
            sleep(0.01)
            with self.lock:
                self.close_count += 1

    provider = SlowProvider()
    bundle = RuntimeBundle(
        graph=real_graph,
        index=real_index,
        runtime=KgOnlyRuntime(graph=real_graph, index=real_index),
        provider=provider,
    )

    with ThreadPoolExecutor(max_workers=16) as executor:
        list(executor.map(lambda _index: bundle.close(), range(64)))

    assert provider.close_count == 1


def test_runtime_bundle_close_swallows_getattr_failure_exactly_once(
    real_graph: GraphSnapshot,
    real_index: KnowledgeIndex,
) -> None:
    class RaisingClose:
        def __init__(self) -> None:
            self.close_accesses = 0

        @property
        def close(self) -> object:
            self.close_accesses += 1
            raise RuntimeError("private shutdown detail")

    provider = RaisingClose()
    bundle = RuntimeBundle(
        graph=real_graph,
        index=real_index,
        runtime=KgOnlyRuntime(graph=real_graph, index=real_index),
        provider=provider,
    )

    bundle.close()
    bundle.close()

    assert provider.close_accesses == 1


def _valid_retrieval() -> dict[str, list[dict[str, object]]]:
    return {
        "text_units": [
            {
                "citation": "text-1",
                "title": "text title",
                "source": "text source",
                "text": "text snippet",
                "score": 0.9,
            }
        ],
        "entities": [
            {
                "citation": "entity-1",
                "title": "entity title",
                "source": "entity source",
                "text": "entity snippet",
                "score": 0.8,
            }
        ],
        "communities": [
            {
                "citation": "community-1",
                "title": "community title",
                "source": "community source",
                "text": "community snippet",
                "score": 0.7,
            }
        ],
    }


@pytest.mark.parametrize("bad_kind", ["duplicate", "non_mapping", "bad_score"])
def test_kg_only_runtime_rejects_duplicate_or_mistyped_citations(
    bad_kind: str,
) -> None:
    retrieved = _valid_retrieval()
    if bad_kind == "duplicate":
        retrieved["entities"][0]["citation"] = "text-1"
    elif bad_kind == "non_mapping":
        retrieved["entities"] = ["not-a-row"]  # type: ignore[list-item]
    else:
        retrieved["communities"][0]["score"] = "0.7"

    class Graph:
        version = "graph-v1"

        def score_paths(self, _text: str) -> dict[str, object]:
            return {}

    class Index:
        manifest = SimpleNamespace(version="index-v1", embedder="embedder-v1")

        def search(self, _text: str, _top_k: object) -> object:
            return retrieved

    with pytest.raises(AgentRunError, match="RAG_UNAVAILABLE"):
        KgOnlyRuntime(graph=Graph(), index=Index()).run(  # type: ignore[arg-type]
            AgentCase(case_id="bad-citations", case_text="腹痛"),
            lambda _stage, _value: None,
        )


def test_kg_only_emits_only_decisions_with_bound_evidence_mechanism_paths() -> None:
    kg_result: dict[str, object] = {
        "evidence_hits": [
            {
                "name": "黑便",
                "type": "Symptom",
                "matched_term": "黑便",
            }
        ],
        "mechanisms": [
            {
                "name": "消化道出血状态",
                "score": 2.5,
                "support": [
                    {
                        "evidence": "黑便",
                        "relation": "SUPPORTS",
                        "weight": 0.8,
                    }
                ],
            },
            {
                "name": "伪造的机制绑定",
                "score": 0.9,
                "support": [
                    {
                        "evidence": "未在证据命中中的文字",
                        "relation": "SUPPORTS",
                        "weight": 0.9,
                    }
                ],
            },
            {
                "name": "活动性出血",
                "score": 0.8,
                "support": [
                    {
                        "evidence": "黑便",
                        "relation": "SUPPORTS",
                        "weight": 0.7,
                    }
                ],
            },
        ],
        "decisions": [
            {
                "name": "胃镜检查",
                "type": "RecommendedExam",
                "support": [
                    {
                        "mechanism": "消化道出血状态",
                        "relation": "REQUIRES_EXAM",
                        "added_score": 0.6,
                    },
                    {
                        "mechanism": "活动性出血",
                        "relation": "REQUIRES_EXAM",
                        "added_score": 0.9,
                    }
                ],
            },
                {
                    "name": "儿科",
                "type": "TriageDepartment",
                "support": [
                    {
                        "mechanism": "消化道出血状态",
                        "relation": "TRIAGE_TO",
                        "added_score": 0.4,
                    }
                ],
            },
            {
                "name": "无支持的检查",
                "type": "RecommendedExam",
                "support": [
                    {
                        "mechanism": "不存在的机制",
                        "relation": "REQUIRES_EXAM",
                        "added_score": 0.9,
                    }
                ],
            },
            {
                "name": "无支持的科室",
                "type": "TriageDepartment",
                "support": [
                    {
                        "mechanism": "伪造的机制绑定",
                        "relation": "TRIAGE_TO",
                        "added_score": 0.9,
                    }
                ],
            },
        ],
    }

    class Graph:
        version = "graph-v1"

        def score_paths(self, _text: str) -> dict[str, object]:
            return kg_result

    class Index:
        manifest = SimpleNamespace(version="index-v1", embedder="embedder-v1")

        def search(self, _text: str, _top_k: object) -> object:
            return _valid_retrieval()

    result = KgOnlyRuntime(graph=Graph(), index=Index()).run(  # type: ignore[arg-type]
        AgentCase(case_id="bound-path", case_text="黑便"),
        lambda _stage, _value: None,
    )

    assert result.decisions.recommended_exams == ["胃镜检查"]
    assert result.decisions.triage_departments == ["儿科"]
    assert [path.model_dump() for path in result.decisions.reasoning_paths] == [
        {
            "evidence": ["黑便"],
            "mechanism": "活动性出血",
            "decision": "胃镜检查",
            "confidence": 1.0,
        },
        {
            "evidence": ["黑便"],
            "mechanism": "消化道出血状态",
                "decision": "儿科",
            "confidence": 1.0,
        },
    ]
    assert result.evidence.evidence_nodes[0].confidence == 1.0
    assert result.mechanisms.mechanisms[0].score == 1.0
    assert "不是临床概率" in result.mechanisms.mechanisms[0].reason
    assert "所有 score/confidence" in result.critic.flags[0].message


def test_kg_only_does_not_invent_default_department_without_bound_path() -> None:
    class Graph:
        version = "graph-v1"

        def score_paths(self, _text: str) -> dict[str, object]:
            return {}

    class Index:
        manifest = SimpleNamespace(version="index-v1", embedder="embedder-v1")

        def search(self, _text: str, _top_k: object) -> object:
            return _valid_retrieval()

    result = KgOnlyRuntime(graph=Graph(), index=Index()).run(  # type: ignore[arg-type]
        AgentCase(case_id="no-path", case_text="未匹配表述"),
        lambda _stage, _value: None,
    )

    assert result.decisions.recommended_exams == []
    assert result.decisions.triage_departments == []
    assert result.decisions.reasoning_paths == []
    assert "消化内科" not in result.model_dump_json()


def _kg_only_result_for_routes(
    routes: list[str],
    *,
    unbound_routes: list[str] | None = None,
):
    decisions = [
        {
            "name": route,
            "type": "TriageDepartment",
            "support": [
                {
                    "mechanism": "炎症活动状态",
                    "relation": "TRIAGE_TO",
                    "added_score": 0.8,
                }
            ],
        }
        for route in routes
    ]
    decisions.extend(
        {
            "name": route,
            "type": "TriageDepartment",
            "support": [
                {
                    "mechanism": "伪造的未发布机制",
                    "relation": "TRIAGE_TO",
                    "added_score": 1.0,
                }
            ],
        }
        for route in (unbound_routes or [])
    )

    class Graph:
        version = "graph-v1"

        def score_paths(self, _text: str) -> dict[str, object]:
            return {
                "evidence_hits": [
                    {
                        "name": "腹痛",
                        "type": "Symptom",
                        "matched_term": "腹痛",
                    }
                ],
                "mechanisms": [
                    {
                        "name": "炎症活动状态",
                        "type": "ClinicalState",
                        "score": 0.8,
                        "support": [
                            {
                                "evidence": "腹痛",
                                "relation": "SUPPORTS",
                                "weight": 0.8,
                            }
                        ],
                    }
                ],
                "decisions": decisions,
            }

    class Index:
        manifest = SimpleNamespace(version="index-v1", embedder="embedder-v1")

        def search(self, _text: str, _top_k: object) -> object:
            return _valid_retrieval()

    return KgOnlyRuntime(graph=Graph(), index=Index()).run(  # type: ignore[arg-type]
        AgentCase(case_id="route-case", case_text="腹痛"),
        lambda _stage, _value: None,
    )


@pytest.mark.parametrize(
    ("route", "expected"),
    [
        ("儿科", "儿科"),
        ("胸外科", "胸外科"),
        ("急诊", "急诊科"),
    ],
)
def test_kg_only_publishes_one_canonical_route_from_shared_taxonomy(
    route: str,
    expected: str,
) -> None:
    result = _kg_only_result_for_routes([route])

    assert result.decisions.triage_departments == [expected]
    route_paths = [
        path
        for path in result.decisions.reasoning_paths
        if path.decision == expected
    ]
    assert len(route_paths) == 1


@pytest.mark.parametrize(
    "routes",
    [
        ["呼吸内科"],
        ["pediatrics"],
        ["小儿外科", "妇科"],
        ["小儿外科", "伪造科室"],
    ],
)
def test_kg_only_does_not_publish_invalid_or_ambiguous_route_nodes(
    routes: list[str],
) -> None:
    result = _kg_only_result_for_routes(routes)

    assert result.decisions.triage_departments == []
    assert all(
        path.decision not in routes
        for path in result.decisions.reasoning_paths
    )
    assert result.needs_clinician_review is True


ROUTINE_CANONICAL_DEPARTMENTS = [
    "小儿外科",
    "小儿科",
    "儿童保健科",
    "新生儿科",
    "妇科",
    "消化内科",
    "普通外科",
    "胃肠外科",
    "肝胆外科",
    "肛肠外科",
]


@pytest.mark.parametrize(
    "routes",
    [
        [*ROUTINE_CANONICAL_DEPARTMENTS, "急诊科"],
        [
            *[
                ROUTINE_CANONICAL_DEPARTMENTS[index % 10]
                for index in range(39)
            ],
            "急诊科",
        ],
    ],
)
def test_kg_only_bound_emergency_wins_even_at_late_decision_boundary(
    routes: list[str],
) -> None:
    result = _kg_only_result_for_routes(routes)

    assert result.decisions.triage_departments == ["急诊科"]
    assert [
        path.decision
        for path in result.decisions.reasoning_paths
        if path.decision == "急诊科"
    ] == ["急诊科"]


def test_kg_only_unbound_fake_emergency_never_overrides_bound_routine() -> None:
    result = _kg_only_result_for_routes(
        ["小儿科"],
        unbound_routes=["急诊科"],
    )

    assert result.decisions.triage_departments == ["儿科"]
    assert all(
        path.decision != "急诊科"
        for path in result.decisions.reasoning_paths
    )
