from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from gastromas_api.agent.graph import (
    GraphManifest,
    GraphSnapshot,
    GraphSnapshotError,
)


APPROVED_SNAPSHOT_FILES = {
    "nodes.jsonl",
    "edges.jsonl",
    "node_index.json",
    "gastro_docs.csv",
    "graph_summary.json",
}
EXPECTED_GRAPH_VERSION = "local-pediatric-merged-v1"


@pytest.fixture(scope="session")
def kg_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "data" / "kg"


def copy_snapshot(source: Path, destination: Path) -> Path:
    destination.mkdir(parents=True, exist_ok=True)
    for name in sorted(APPROVED_SNAPSHOT_FILES | {"manifest.json"}):
        shutil.copy2(source / name, destination / name)
    return destination


def refresh_manifest_hash(directory: Path, filename: str) -> None:
    manifest_path = directory / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["sha256"][filename] = hashlib.sha256(
        (directory / filename).read_bytes()
    ).hexdigest()
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def test_snapshot_contains_only_the_five_approved_files_and_manifest(kg_dir: Path) -> None:
    assert {path.name for path in kg_dir.iterdir() if path.is_file()} == (
        APPROVED_SNAPSHOT_FILES | {"manifest.json"}
    )


def test_merged_graph_snapshot_has_expected_integrity(kg_dir: Path) -> None:
    graph = GraphSnapshot.load(kg_dir)

    assert len(graph.nodes) == 348
    assert len(graph.edges) == 1599
    assert all(
        edge["source"] in graph.nodes and edge["target"] in graph.nodes
        for edge in graph.edges
    )
    assert graph.document_count == 2591
    assert graph.version == EXPECTED_GRAPH_VERSION


def test_manifest_records_exact_counts_and_file_hashes(kg_dir: Path) -> None:
    manifest = GraphManifest.load(kg_dir / "manifest.json")

    assert manifest.version == EXPECTED_GRAPH_VERSION
    assert manifest.node_count == 348
    assert manifest.edge_count == 1599
    assert manifest.document_count == 2591
    assert set(manifest.file_hashes) == APPROVED_SNAPSHOT_FILES
    for filename, expected_hash in manifest.file_hashes.items():
        assert hashlib.sha256((kg_dir / filename).read_bytes()).hexdigest() == expected_hash


def test_machine_specific_paths_are_removed_from_local_graph_summary(kg_dir: Path) -> None:
    raw_summary = (kg_dir / "graph_summary.json").read_text(encoding="utf-8")
    summary = json.loads(raw_summary)

    assert "/Users/" not in raw_summary
    assert summary["current_kg"] == "local"
    assert summary["extension_kg"] == "pediatric_surgery_extension"
    assert summary["outputs"] == {
        "local_nodes": "nodes.jsonl",
        "local_edges": "edges.jsonl",
        "local_docs_csv": "gastro_docs.csv",
    }


def test_missing_snapshot_file_is_rejected(tmp_path: Path, kg_dir: Path) -> None:
    snapshot = copy_snapshot(kg_dir, tmp_path / "kg")
    (snapshot / "edges.jsonl").unlink()

    with pytest.raises(GraphSnapshotError, match="KG_SNAPSHOT_MISSING"):
        GraphSnapshot.load(snapshot)


def test_manifest_hash_mismatch_is_rejected(tmp_path: Path, kg_dir: Path) -> None:
    snapshot = copy_snapshot(kg_dir, tmp_path / "kg")
    (snapshot / "nodes.jsonl").write_text("{}\n", encoding="utf-8")

    with pytest.raises(GraphSnapshotError, match="KG_MANIFEST_MISMATCH"):
        GraphSnapshot.load(snapshot)


def test_malformed_jsonl_is_rejected(tmp_path: Path, kg_dir: Path) -> None:
    snapshot = copy_snapshot(kg_dir, tmp_path / "kg")
    (snapshot / "nodes.jsonl").write_text("not-json\n", encoding="utf-8")
    refresh_manifest_hash(snapshot, "nodes.jsonl")

    with pytest.raises(GraphSnapshotError, match="KG_JSONL_INVALID"):
        GraphSnapshot.load(snapshot)


def test_duplicate_node_id_is_rejected(tmp_path: Path, kg_dir: Path) -> None:
    snapshot = copy_snapshot(kg_dir, tmp_path / "kg")
    nodes_path = snapshot / "nodes.jsonl"
    first_node = nodes_path.read_text(encoding="utf-8").splitlines()[0]
    with nodes_path.open("a", encoding="utf-8") as output:
        output.write(first_node + "\n")
    refresh_manifest_hash(snapshot, "nodes.jsonl")

    with pytest.raises(GraphSnapshotError, match="KG_DUPLICATE_NODE_ID"):
        GraphSnapshot.load(snapshot)


def test_dangling_edge_endpoint_is_rejected(tmp_path: Path, kg_dir: Path) -> None:
    snapshot = copy_snapshot(kg_dir, tmp_path / "kg")
    edges_path = snapshot / "edges.jsonl"
    edges = [json.loads(line) for line in edges_path.read_text(encoding="utf-8").splitlines()]
    edges[0]["target"] = "missing-node"
    edges_path.write_text(
        "".join(json.dumps(edge, ensure_ascii=False) + "\n" for edge in edges),
        encoding="utf-8",
    )
    refresh_manifest_hash(snapshot, "edges.jsonl")

    with pytest.raises(GraphSnapshotError, match="KG_DANGLING_EDGE"):
        GraphSnapshot.load(snapshot)


def test_document_count_mismatch_is_rejected(tmp_path: Path, kg_dir: Path) -> None:
    snapshot = copy_snapshot(kg_dir, tmp_path / "kg")
    manifest_path = snapshot / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["counts"]["documents"] = 2590
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(GraphSnapshotError, match="KG_COUNT_MISMATCH"):
        GraphSnapshot.load(snapshot)


def test_alias_index_references_only_loaded_nodes_and_is_deduplicated(kg_dir: Path) -> None:
    graph = GraphSnapshot.load(kg_dir)

    assert graph.alias_index
    assert all(isinstance(node_ids, tuple) for node_ids in graph.alias_index.values())
    assert all(len(node_ids) == len(set(node_ids)) for node_ids in graph.alias_index.values())
    assert all(
        node_id in graph.nodes
        for node_ids in graph.alias_index.values()
        for node_id in node_ids
    )
    assert all(
        node["node_id"] in graph.alias_index[node["name"]]
        for node in graph.nodes.values()
    )


def test_unknown_alias_node_is_rejected(tmp_path: Path, kg_dir: Path) -> None:
    snapshot = copy_snapshot(kg_dir, tmp_path / "kg")
    index_path = snapshot / "node_index.json"
    alias_index = json.loads(index_path.read_text(encoding="utf-8"))
    alias_index["黑便"].append("missing-node")
    index_path.write_text(
        json.dumps(alias_index, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    refresh_manifest_hash(snapshot, "node_index.json")

    with pytest.raises(GraphSnapshotError, match="KG_ALIAS_INDEX_INVALID"):
        GraphSnapshot.load(snapshot)


def test_score_paths_uses_real_alias_nodes_and_edges(kg_dir: Path) -> None:
    graph = GraphSnapshot.load(kg_dir)

    result = graph.score_paths("柏油样便伴吐血")

    evidence_by_name = {item["name"]: item for item in result["evidence_hits"]}
    assert evidence_by_name["黑便"]["matched_term"] == "柏油样便"
    assert evidence_by_name["呕血"]["matched_term"] == "吐血"
    assert any(item["name"] == "消化道出血状态" for item in result["mechanisms"])
    assert result["decisions"]
    assert all(item["node_id"] in graph.nodes for item in result["mechanisms"])
    assert all(item["node_id"] in graph.nodes for item in result["decisions"])
    assert all(item["support"] for item in result["mechanisms"])
    assert all(item["support"] for item in result["decisions"])


def test_score_paths_returns_empty_rankings_for_unmatched_text(kg_dir: Path) -> None:
    graph = GraphSnapshot.load(kg_dir)

    result = graph.score_paths("xyzzy-plugh-12345")

    assert result == {
        "evidence_hits": [],
        "direct_mechanism_hits": [],
        "direct_decision_hits": [],
        "mechanisms": [],
        "decisions": [],
    }


def test_score_paths_keeps_later_positive_occurrence_after_earlier_negation(
    kg_dir: Path,
) -> None:
    graph = GraphSnapshot.load(kg_dir)

    result = graph.score_paths("无黑便，后出现黑便")

    evidence_names = [item["name"] for item in result["evidence_hits"]]
    assert evidence_names.count("黑便") == 1
    assert evidence_names.count("无黑便") == 1


def test_score_paths_keeps_earlier_positive_occurrence_before_later_negation(
    kg_dir: Path,
) -> None:
    graph = GraphSnapshot.load(kg_dir)

    result = graph.score_paths("黑便，后否认继续黑便")
    negated_only = graph.score_paths("后否认继续黑便")

    evidence_names = [item["name"] for item in result["evidence_hits"]]
    negated_only_names = [item["name"] for item in negated_only["evidence_hits"]]
    assert evidence_names.count("黑便") == 1
    assert "黑便" not in negated_only_names
