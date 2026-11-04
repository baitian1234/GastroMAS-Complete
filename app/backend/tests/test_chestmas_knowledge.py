"""Synthetic ChestMAS contracts; no clinical records or book text in fixtures."""

from __future__ import annotations

import csv
import hashlib
import importlib
import importlib.util
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from gastromas_api.agent.graph import GraphSnapshot, GraphSnapshotError, SNAPSHOT_FILES
from gastromas_api.agent.kg_only import KgOnlyRuntime
from gastromas_api.agent.retrieval import KnowledgeIndex, RetrievalError
from gastromas_api.agent.runtime import AgentCase, AgentRuntime
from gastromas_api.config import Settings
from gastromas_api.runtime_factory import build_critical_agent
from gastromas_api.agent.critical_contract import CriticalAgentCase
from gastromas_api.patient_intake import PatientMedicalRecord


def _json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


@pytest.fixture
def delivery(tmp_path: Path) -> Path:
    root = tmp_path / "delivery"
    local = root / "kg" / "local"
    local.mkdir(parents=True)
    descriptions = [
        ("e_cough", "cough", "Evidence", "Symptom"),
        ("e_fever", "fever", "Evidence", "Symptom"),
        ("e_no_fever", "no fever", "Evidence", "NegativeSymptom"),
        ("e_consolidation", "consolidation", "Evidence", "RadiographicFinding"),
        ("e_effusion", "pleural effusion", "Evidence", "RadiographicFinding"),
        ("m_airspace", "air-space filling state", "Mechanism", "AirspaceFillingState"),
        ("d_pneumonia", "pneumonia", "Decision", "Diagnosis"),
        ("d_pulmonology", "pulmonology", "Decision", "TriageDepartment"),
    ]
    nodes = [
        {"node_id": nid, "name": name, "layer": layer, "type": kind,
         "aliases": [], "scope": "thoracic", "source_records": ["doc-1"],
         "source_record_count": 1}
        for nid, name, layer, kind in descriptions
    ]
    edges = [
        {"source": "e_cough", "target": "m_airspace", "relation": "SUPPORTS", "weight": 0.8, "source_records": ["SCHEMA"]},
        {"source": "e_consolidation", "target": "m_airspace", "relation": "SUPPORTS", "weight": 0.8, "source_records": ["doc-1"]},
        {"source": "m_airspace", "target": "d_pneumonia", "relation": "POINTS_TO", "weight": 0.8, "source_records": ["SCHEMA"]},
        {"source": "m_airspace", "target": "d_pulmonology", "relation": "TRIAGE_TO", "weight": 0.8, "source_records": ["SCHEMA"]},
    ]
    for name, rows in (("nodes.jsonl", nodes), ("edges.jsonl", edges)):
        (local / name).write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    _json(local / "node_index.json", {node["name"]: [node["node_id"]] for node in nodes})
    _json(local / "graph_summary.json", {
        "node_count": 8, "edge_count": 4, "document_count": 2,
        "outputs": {"local_nodes": "C:\\ChestMAS\\kg\\local\\nodes.jsonl", "neo4j_nodes": "C:\\stale\\nodes.csv"},
    })
    with (local / "chest_docs.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["id", "title", "text", "metadata"])
        writer.writeheader()
        for number, text in ((1, "Synthetic cough consolidation air-space filling example."), (2, "Synthetic pleural effusion imaging example.")):
            writer.writerow({"id": f"doc-{number}", "title": f"Synthetic source {number}", "text": text,
                             "metadata": json.dumps({"record_id": f"doc-{number}", "book_title": "Synthetic textbook", "page_start": number, "page_end": number, "content_type": "textbook"})})
    return root


@pytest.fixture
def chest_snapshot(delivery: Path) -> Path:
    local = delivery / "kg" / "local"
    (local / "gastro_docs.csv").write_bytes((local / "chest_docs.csv").read_bytes())
    _json(local / "manifest.json", {
        "manifest_version": 1, "version": "chestmas-test-v1", "domain": "chest",
        "counts": {"nodes": 8, "edges": 4, "documents": 2},
        "sha256": {name: hashlib.sha256((local / name).read_bytes()).hexdigest() for name in SNAPSHOT_FILES},
    })
    return local


def _importer():
    assert importlib.util.find_spec("gastromas_api.agent.chestmas") is not None, "ChestMAS importer is missing"
    return importlib.import_module("gastromas_api.agent.chestmas").import_chestmas_snapshot


def test_import_preserves_source_bytes_and_traceable_counts(delivery: Path, tmp_path: Path) -> None:
    before = {path.name: path.read_bytes() for path in (delivery / "kg/local").iterdir()}
    output = tmp_path / "snapshot"
    graph = _importer()(delivery, output, expected_counts=(8, 4, 2))

    assert (len(graph.nodes), len(graph.edges), graph.document_count) == (8, 4, 2)
    assert graph.domain == "chest"
    assert {path.name: path.read_bytes() for path in (delivery / "kg/local").iterdir()} == before
    for filename in ("nodes.jsonl", "edges.jsonl", "node_index.json"):
        assert (output / filename).read_bytes() == before[filename]
    assert (output / "gastro_docs.csv").read_bytes() == before["chest_docs.csv"]
    manifest = json.loads((output / "manifest.json").read_text())
    assert manifest["source_sha256"]["chest_docs.csv"] == hashlib.sha256(before["chest_docs.csv"]).hexdigest()
    assert "C:" not in (output / "graph_summary.json").read_text()
    assert graph.edges[0]["source_records"] == ["SCHEMA"]
    assert graph.edges[1]["source_records"] == ["doc-1"]
    assert _importer()(delivery, output, expected_counts=(8, 4, 2)).version == graph.version


def test_import_rejects_unresolved_document_support_before_publishing(delivery: Path, tmp_path: Path) -> None:
    edges = delivery / "kg/local/edges.jsonl"
    edges.write_text(edges.read_text().replace('"doc-1"', '"missing-doc"'))
    output = tmp_path / "bad-snapshot"
    with pytest.raises(GraphSnapshotError, match="KG_SOURCE_REFERENCE_INVALID"):
        _importer()(delivery, output, expected_counts=(8, 4, 2))
    assert not output.exists()


def test_import_rejects_wrong_expected_counts(delivery: Path, tmp_path: Path) -> None:
    with pytest.raises(GraphSnapshotError, match="KG_COUNT_MISMATCH"):
        _importer()(delivery, tmp_path / "wrong-counts")


def test_import_never_writes_inside_the_delivery_tree(delivery: Path) -> None:
    output = delivery / "runtime"
    with pytest.raises(GraphSnapshotError, match="KG_IMPORT_DESTINATION_INVALID"):
        _importer()(delivery, output, expected_counts=(8, 4, 2))
    assert not output.exists()


def test_chinese_aliases_preserve_canonical_ids_and_artifacts(chest_snapshot: Path) -> None:
    before = (chest_snapshot / "node_index.json").read_bytes()
    graph = GraphSnapshot.load(chest_snapshot)
    result = graph.score_paths("咳嗽伴肺实变")
    assert {item["node_id"] for item in result["evidence_hits"]} == {"e_cough", "e_consolidation"}
    assert {item["name"] for item in result["evidence_hits"]} == {"cough", "consolidation"}
    assert result["mechanisms"][0]["node_id"] == "m_airspace"
    assert graph.alias_index["咳嗽"] == ("e_cough",)
    assert (chest_snapshot / "node_index.json").read_bytes() == before


@pytest.mark.parametrize("text", [
    "No cough or fever. Without consolidation.",
    "Patient denies cough and fever; no evidence of consolidation.",
    "无咳嗽、发热，未见肺实变。",
    "Cough absent. Fever negative. Consolidation not seen.",
    "Possible cough. Cannot exclude consolidation.",
    "肺实变？是否有胸腔积液。",
])
def test_negation_and_uncertainty_do_not_become_positive_evidence(chest_snapshot: Path, text: str) -> None:
    graph = GraphSnapshot.load(chest_snapshot)
    positive = {item["name"] for item in graph.score_paths(text)["evidence_hits"] if item["type"] != "NegativeSymptom"}
    assert positive == set()


def test_english_word_boundaries_and_later_positive_mentions(chest_snapshot: Path) -> None:
    graph = GraphSnapshot.load(chest_snapshot)
    assert graph.score_paths("scough and consolidationary")['evidence_hits'] == []
    evidence = graph.score_paths("No cough, but later cough with consolidation.")["evidence_hits"]
    assert {item["name"] for item in evidence} == {"cough", "consolidation"}


def test_public_matcher_preserves_offsets_and_english_word_separation() -> None:
    from gastromas_api.agent.graph import alias_spans

    text = "  Cough，胸 腔积液；pleural  effusion."
    assert alias_spans(text, "cough") == ((2, 7),)
    assert alias_spans(text, "胸腔积液") == ((8, 13),)
    assert alias_spans(text, "pleural effusion") == ((14, 31),)
    assert alias_spans("pleuraleffusion", "pleural effusion") == ()


def test_bilingual_index_retrieval_preserves_domain_and_document_pages(chest_snapshot: Path, tmp_path: Path) -> None:
    index = KnowledgeIndex.build(chest_snapshot, tmp_path / "index")
    result = index.search("胸腔积液", {"text_units": 1, "entities": 1, "communities": 1})
    assert result["entities"][0]["id"] == "e_effusion"
    assert result["text_units"][0]["citation"].endswith(":doc-2")
    assert result["text_units"][0]["metadata"]["page_start"] == 2
    assert result["entities"][0]["source"] == "ChestMAS KG"


def test_index_requires_rebuild_after_runtime_alias_version_changes(chest_snapshot: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from gastromas_api.agent import chestmas

    index_dir = tmp_path / "index"
    KnowledgeIndex.build(chest_snapshot, index_dir)
    monkeypatch.setattr(chestmas, "ALIAS_VERSION", "chestmas-zh-aliases-next")
    with pytest.raises(RetrievalError, match="stale"):
        KnowledgeIndex.load(index_dir, chest_snapshot)


def test_kg_only_keeps_radiographic_finding_type(chest_snapshot: Path, tmp_path: Path) -> None:
    graph = GraphSnapshot.load(chest_snapshot)
    index = KnowledgeIndex.build(chest_snapshot, tmp_path / "index")
    result = KgOnlyRuntime(graph=graph, index=index).run(AgentCase(case_id="synthetic", case_text="咳嗽，肺实变"), lambda *_: None)
    assert {item.name: item.type for item in result.evidence.evidence_nodes}["consolidation"] == "RadiographicFinding"
    assert result.needs_clinician_review


class _ChestProvider:
    provider_name = "synthetic-provider"
    model = "synthetic-model"

    def complete(self, stage: str, prompt: str, payload: dict[str, object]) -> object:
        assert "ChestMAS" in prompt and "消化科" not in prompt
        if stage == "evidence":
            assert payload["kg_evidence_candidates"][0]["node_id"] == "e_consolidation"
            return {"evidence_nodes": [{"name": "consolidation", "type": "RadiographicFinding", "polarity": "positive", "source_span": "肺实变", "confidence": 0.8}], "missing_key_evidence": []}
        if stage == "mechanism":
            return {"mechanisms": [], "uncertainties": ["Synthetic no-decision case"]}
        if stage == "diagnosis":
            return {"diagnoses": [], "differential_diagnoses": [], "recommended_exams": [], "management": [], "triage_departments": [], "reasoning_paths": []}
        return {"flags": [], "missing_info": ["Synthetic incomplete case"], "actions": {}, "can_conclude": False}


def test_existing_agent_runtime_selects_chest_prompts(chest_snapshot: Path, tmp_path: Path) -> None:
    result = AgentRuntime(graph=GraphSnapshot.load(chest_snapshot), index=KnowledgeIndex.build(chest_snapshot, tmp_path / "index"), provider=_ChestProvider()).run(AgentCase(case_id="synthetic", case_text="肺实变"), lambda *_: None)
    assert result.provenance.prompt_version.startswith("chestmas-")
    assert result.evidence.evidence_nodes[0].name == "consolidation"


def _critical_case() -> CriticalAgentCase:
    case_id = "b05a0cee-19df-4aad-93b5-b42541882d76"
    return CriticalAgentCase(case_id=case_id, medical_record=PatientMedicalRecord(case_id=case_id, patient_name="合成患者", age=30, sex="女", chief_complaint="胸部不适", present_illness="", updated_at=datetime.now(UTC), revision=1))


def test_default_knowledge_paths_and_critical_profile_are_chest() -> None:
    settings = Settings(agent_mode="kg_only", critical_agent_mode="stub")
    assert settings.kg_dir.name == "chestmas"
    assert settings.index_dir.name == "chestmas-index"
    verdict = build_critical_agent(settings).assess(_critical_case())
    assert all("腹" not in item.prompt_text for item in verdict.follow_up_prompts)


def test_llm_critical_auto_profile_uses_chest_prompt(chest_snapshot: Path) -> None:
    class Provider:
        def complete_typed(self, *, system_prompt: str, **kwargs: object) -> object:
            assert "ChestMAS" in system_prompt and "小儿消化科" not in system_prompt
            return {"sufficient": True, "missing_dimensions": [], "follow_up_prompts": [], "confidence": 0.7}
    agent = build_critical_agent(Settings(kg_dir=chest_snapshot, critical_agent_mode="llm"), provider=Provider())
    assert agent.assess(_critical_case()).sufficient
