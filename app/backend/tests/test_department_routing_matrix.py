"""Deterministic producer contracts; target model/KG validation remains Task 12."""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Literal

import pytest

from gastromas_api.agent.kg_only import KgOnlyRuntime
from gastromas_api.agent.runtime import (
    AgentCase,
    AgentRuntime,
    CriticActions,
    CriticStageOutput,
    DiagnosisStageOutput,
    EvidenceStageOutput,
    MechanismStageOutput,
)
from gastromas_api.departments import resolve_department


Urgency = Literal["routine", "priority", "emergency"]


@dataclass(frozen=True)
class SyntheticRoutingCase:
    complaint: str
    present_illness: str
    produced_departments: tuple[str, ...]
    urgency: Urgency
    expected_code: str | None

    @property
    def case_text(self) -> str:
        return f"主诉：{self.complaint}\n现病史：{self.present_illness}"


AGENT_PRODUCTION_MATRIX = (
    SyntheticRoutingCase(
        "反复右下腹痛伴呕吐",
        "12小时前开始，行走时加重",
        ("小儿普外科",),
        "routine",
        "pediatric_general_surgery",
    ),
    SyntheticRoutingCase(
        "反复咳嗽伴发热",
        "三天来食欲减退，无急腹症表现",
        ("儿科",),
        "routine",
        "pediatrics",
    ),
    SyntheticRoutingCase(
        "语言发育迟缓",
        "近半年语言进步缓慢并伴注意力不集中",
        ("发育行为儿科",),
        "routine",
        "developmental_behavioral_pediatrics",
    ),
    SyntheticRoutingCase(
        "新生儿腹胀与呕吐",
        "出生7天，疑似先天性消化道畸形",
        ("新生儿外科",),
        "routine",
        "neonatal_surgery",
    ),
    SyntheticRoutingCase(
        "反复皮疹伴瘙痒",
        "接触刺激物后明显加重",
        ("皮肤科",),
        "routine",
        "dermatology",
    ),
    SyntheticRoutingCase(
        "反复咳嗽伴喘息",
        "三天来夜间咳嗽明显，无急腹症表现",
        ("小儿呼吸科",),
        "routine",
        "pediatric_pulmonology",
    ),
    SyntheticRoutingCase(
        "突发剧烈腹痛伴意识模糊",
        "症状数分钟内快速加重",
        ("急诊科",),
        "emergency",
        "emergency",
    ),
    SyntheticRoutingCase(
        "非特异不适",
        "当前信息无法支持唯一科室判断",
        (),
        "routine",
        None,
    ),
)


def _retrieval_fixture() -> dict[str, list[dict[str, object]]]:
    return {
        collection: [
            {
                "id": f"{collection}-1",
                "title": f"{collection} title",
                "source": "synthetic-routing-fixture",
                "text": "仅用于确定性路由合同测试。",
                "score": 0.9,
            }
        ]
        for collection in ("text_units", "entities", "communities")
    }


class RoutingIndex:
    manifest = SimpleNamespace(
        version="synthetic-index-v1",
        embedder="synthetic-embedder-v1",
    )

    def search(
        self,
        _text: str,
        _top_k: object,
    ) -> dict[str, list[dict[str, object]]]:
        return _retrieval_fixture()


class AgentRoutingGraph:
    version = "synthetic-agent-graph-v1"

    def __init__(self) -> None:
        self.received_case_texts: list[str] = []

    def score_paths(self, case_text: str) -> dict[str, object]:
        self.received_case_texts.append(case_text)
        return {"evidence_hits": [], "mechanisms": [], "decisions": []}


class CaseTextRoutingProvider:
    provider_name = "synthetic-routing-provider"
    model = "deterministic-case-text-router-v1"

    def __init__(self, routes_by_case_text: dict[str, tuple[str, ...]]) -> None:
        self.routes_by_case_text = routes_by_case_text
        self.received: list[tuple[str, str]] = []

    def complete(
        self,
        stage: str,
        _system_prompt: str,
        payload: dict[str, object],
    ) -> object:
        case_text = payload.get("case_text")
        assert isinstance(case_text, str)
        assert case_text in self.routes_by_case_text
        self.received.append((stage, case_text))
        if stage == "evidence":
            return EvidenceStageOutput(evidence_nodes=[], missing_key_evidence=[])
        if stage == "mechanism":
            return MechanismStageOutput(
                mechanisms=[],
                uncertainties=["确定性路由测试夹具"],
            )
        if stage == "diagnosis":
            return DiagnosisStageOutput(
                diagnoses=[],
                differential_diagnoses=[],
                recommended_exams=[],
                management=[],
                triage_departments=list(self.routes_by_case_text[case_text]),
                reasoning_paths=[],
            )
        if stage == "critic":
            return CriticStageOutput(
                flags=[],
                missing_info=[],
                actions=CriticActions(),
                can_conclude=True,
            )
        raise AssertionError(f"unexpected stage: {stage}")


@pytest.mark.parametrize("case", AGENT_PRODUCTION_MATRIX)
def test_agent_runtime_production_matrix_routes_from_full_case_text(
    case: SyntheticRoutingCase,
) -> None:
    provider = CaseTextRoutingProvider(
        {
            matrix_case.case_text: matrix_case.produced_departments
            for matrix_case in AGENT_PRODUCTION_MATRIX
        }
    )
    graph = AgentRoutingGraph()
    runtime = AgentRuntime(graph=graph, index=RoutingIndex(), provider=provider)

    result = runtime.run(
        AgentCase(case_id="synthetic-agent-case", case_text=case.case_text),
        lambda _stage, _value: None,
    )
    resolved = resolve_department(
        result.decisions.triage_departments,
        urgency=case.urgency,
    )

    assert graph.received_case_texts == [case.case_text]
    assert provider.received == [
        (stage, case.case_text)
        for stage in ("evidence", "mechanism", "diagnosis", "critic")
    ]
    assert resolved.code == case.expected_code


def test_distinct_agent_complaints_do_not_collapse_to_pediatric_surgery() -> None:
    results: dict[str, str | None] = {}
    routes = {
        case.case_text: case.produced_departments
        for case in AGENT_PRODUCTION_MATRIX
    }
    for index, case in enumerate(AGENT_PRODUCTION_MATRIX):
        runtime = AgentRuntime(
            graph=AgentRoutingGraph(),
            index=RoutingIndex(),
            provider=CaseTextRoutingProvider(routes),
        )
        result = runtime.run(
            AgentCase(case_id=f"distinct-{index}", case_text=case.case_text),
            lambda _stage, _value: None,
        )
        results[case.complaint] = resolve_department(
            result.decisions.triage_departments,
            urgency=case.urgency,
        ).code

    assert results["反复右下腹痛伴呕吐"] == "pediatric_general_surgery"
    assert results["反复皮疹伴瘙痒"] == "dermatology"
    assert len(set(results.values())) > 2


KG_PRODUCTION_MATRIX = (
    *AGENT_PRODUCTION_MATRIX[:7],
    SyntheticRoutingCase(
        "呼吸不适",
        "当前图谱返回非法科室",
        ("呼吸内科",),
        "routine",
        None,
    ),
    SyntheticRoutingCase(
        "跨科症状",
        "图谱同时返回两个科室",
        ("小儿普外科", "皮肤科"),
        "routine",
        None,
    ),
    SyntheticRoutingCase(
        "未匹配症状",
        "图谱无有效路径",
        (),
        "routine",
        None,
    ),
)


class CaseTextRoutingKgGraph:
    version = "synthetic-kg-routing-v1"

    def __init__(self, routes_by_case_text: dict[str, tuple[str, ...]]) -> None:
        self.routes_by_case_text = routes_by_case_text
        self.received_case_texts: list[str] = []

    def score_paths(self, case_text: str) -> dict[str, object]:
        assert case_text in self.routes_by_case_text
        self.received_case_texts.append(case_text)
        routes = self.routes_by_case_text[case_text]
        return {
            "evidence_hits": [
                {
                    "name": "当前主诉证据",
                    "type": "Symptom",
                    "matched_term": "当前主诉",
                }
            ],
            "mechanisms": [
                {
                    "name": "导诊机制",
                    "type": "ClinicalState",
                    "score": 0.8,
                    "support": [
                        {
                            "evidence": "当前主诉证据",
                            "relation": "SUPPORTS",
                            "weight": 0.8,
                        }
                    ],
                }
            ],
            "decisions": [
                {
                    "name": route,
                    "type": "TriageDepartment",
                    "support": [
                        {
                            "mechanism": "导诊机制",
                            "relation": "TRIAGE_TO",
                            "added_score": 0.8,
                        }
                    ],
                }
                for route in routes
            ],
        }


@pytest.mark.parametrize("case", KG_PRODUCTION_MATRIX)
def test_kg_only_production_matrix_routes_from_full_case_text(
    case: SyntheticRoutingCase,
) -> None:
    graph = CaseTextRoutingKgGraph(
        {
            matrix_case.case_text: matrix_case.produced_departments
            for matrix_case in KG_PRODUCTION_MATRIX
        }
    )
    runtime = KgOnlyRuntime(graph=graph, index=RoutingIndex())

    result = runtime.run(
        AgentCase(case_id="synthetic-kg-case", case_text=case.case_text),
        lambda _stage, _value: None,
    )
    resolved = resolve_department(
        result.decisions.triage_departments,
        urgency=case.urgency,
    )

    assert graph.received_case_texts == [case.case_text]
    assert resolved.code == case.expected_code
    if case.expected_code is None:
        assert result.decisions.triage_departments == []
    assert result.needs_clinician_review is True


def test_distinct_kg_complaints_do_not_collapse_to_pediatric_surgery() -> None:
    routes = {
        case.case_text: case.produced_departments
        for case in KG_PRODUCTION_MATRIX
    }
    results: dict[str, str | None] = {}
    for index, case in enumerate(KG_PRODUCTION_MATRIX):
        graph = CaseTextRoutingKgGraph(routes)
        result = KgOnlyRuntime(graph=graph, index=RoutingIndex()).run(
            AgentCase(case_id=f"distinct-kg-{index}", case_text=case.case_text),
            lambda _stage, _value: None,
        )
        assert graph.received_case_texts == [case.case_text]
        results[case.complaint] = resolve_department(
            result.decisions.triage_departments,
            urgency=case.urgency,
        ).code

    assert results["反复右下腹痛伴呕吐"] == "pediatric_general_surgery"
    assert results["反复咳嗽伴发热"] == "pediatrics"
    assert results["反复皮疹伴瘙痒"] == "dermatology"
    assert len(set(results.values())) > 2


CONSUMER_MATRIX = (
    (("儿科",), "routine", "pediatrics"),
    (("小儿科", "儿科"), "routine", "pediatrics"),
    (("胸外科",), "routine", "thoracic_surgery"),
    (("小儿普外科", "皮肤科"), "routine", None),
    (("未知科室",), "routine", None),
    (("小儿普外科",), "emergency", "emergency"),
)


@pytest.mark.parametrize(
    ("departments", "urgency", "expected_code"),
    CONSUMER_MATRIX,
)
def test_canonical_consumer_matrix_is_separate_from_producer_fixtures(
    departments: tuple[str, ...],
    urgency: Urgency,
    expected_code: str | None,
) -> None:
    resolved = resolve_department(list(departments), urgency=urgency)

    assert resolved.code == expected_code
