#!/usr/bin/env python3
"""Run a lightweight three-layer inference over the local GastroMAS KG."""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_KG = PROJECT_ROOT / "kg/local"


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", "", text).lower()


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def load_graph(kg_dir: Path) -> tuple[dict[str, dict], list[dict], dict[str, list[str]]]:
    nodes = {row["node_id"]: row for row in load_jsonl(kg_dir / "nodes.jsonl")}
    edges = load_jsonl(kg_dir / "edges.jsonl")
    with (kg_dir / "node_index.json").open(encoding="utf-8") as f:
        alias_index = json.load(f)
    return nodes, edges, alias_index


def detect_case_nodes(case_text: str, nodes: dict[str, dict], alias_index: dict[str, list[str]]) -> list[dict]:
    text_norm = normalize_text(case_text)
    hits = {}

    # Negative evidence should dominate the positive term inside it, e.g.
    # "无发热" must not become both "无发热" and "发热".
    negative_spans = []
    for term, node_ids in alias_index.items():
        if not term:
            continue
        term_norm = normalize_text(term)
        if len(term_norm) < 2:
            continue
        start = text_norm.find(term_norm)
        if start < 0:
            continue
        if any(nodes[node_id]["type"] == "NegativeSymptom" for node_id in node_ids):
            negative_spans.append((start, start + len(term_norm), term_norm))

    for term, node_ids in sorted(alias_index.items(), key=lambda kv: len(normalize_text(kv[0])), reverse=True):
        if not term:
            continue
        term_norm = normalize_text(term)
        if len(term_norm) < 2:
            continue
        start = text_norm.find(term_norm)
        if start < 0:
            continue
        is_negative_term = any(nodes[node_id]["type"] == "NegativeSymptom" for node_id in node_ids)
        if not is_negative_term:
            inside_negative = any(ns <= start and start + len(term_norm) <= ne for ns, ne, _ in negative_spans)
            if inside_negative:
                continue
        for node_id in node_ids:
            node = nodes[node_id]
            current = hits.get(node_id)
            if current is None or len(term) > len(current["matched_term"]):
                hits[node_id] = {
                    "node_id": node_id,
                    "name": node["name"],
                    "layer": node["layer"],
                    "type": node["type"],
                    "scope": node["scope"],
                    "matched_term": term,
                }
    return sorted(hits.values(), key=lambda x: (x["layer"], x["type"], x["name"]))


def score_paths(case_hits: list[dict], nodes: dict[str, dict], edges: list[dict]) -> dict:
    hit_ids = {h["node_id"] for h in case_hits}
    outgoing = defaultdict(list)
    incoming = defaultdict(list)
    for edge in edges:
        outgoing[edge["source"]].append(edge)
        incoming[edge["target"]].append(edge)

    mechanism_scores = Counter()
    mechanism_support = defaultdict(list)
    for hit in case_hits:
        if hit["layer"] != "Evidence":
            continue
        for edge in outgoing.get(hit["node_id"], []):
            target = nodes.get(edge["target"])
            if not target or target["layer"] != "Mechanism":
                continue
            if "SCHEMA" not in edge.get("source_records", []):
                continue
            weight = float(edge.get("weight", 0.5))
            if edge["relation"] == "NEGATES":
                weight *= -0.75
            mechanism_scores[edge["target"]] += weight
            mechanism_support[edge["target"]].append(
                {
                    "evidence": hit["name"],
                    "relation": edge["relation"],
                    "weight": weight,
                    "matched_term": hit["matched_term"],
                }
            )

    # Directly mentioned mechanisms in the case get a small bonus.
    for hit in case_hits:
        if hit["layer"] == "Mechanism":
            mechanism_scores[hit["node_id"]] += 0.8
            mechanism_support[hit["node_id"]].append(
                {"evidence": hit["name"], "relation": "MENTIONED", "weight": 0.8, "matched_term": hit["matched_term"]}
            )

    decision_scores = Counter()
    decision_support = defaultdict(list)
    for mechanism_id, score in mechanism_scores.items():
        if score <= 0:
            continue
        for edge in outgoing.get(mechanism_id, []):
            target = nodes.get(edge["target"])
            if not target or target["layer"] != "Decision":
                continue
            if "SCHEMA" not in edge.get("source_records", []):
                continue
            edge_weight = float(edge.get("weight", 0.5))
            added = score * edge_weight
            decision_scores[edge["target"]] += added
            decision_support[edge["target"]].append(
                {
                    "mechanism": nodes[mechanism_id]["name"],
                    "mechanism_score": round(score, 4),
                    "relation": edge["relation"],
                    "edge_weight": edge_weight,
                    "added_score": round(added, 4),
                }
            )

    for hit in case_hits:
        if hit["layer"] == "Decision":
            decision_scores[hit["node_id"]] += 2.0
            decision_support[hit["node_id"]].append(
                {"mechanism": "病例直接出现", "relation": "MENTIONED", "edge_weight": 1.0, "added_score": 2.0}
            )

    ranked_mechanisms = [
        {
            "node_id": node_id,
            "name": nodes[node_id]["name"],
            "type": nodes[node_id]["type"],
            "scope": nodes[node_id]["scope"],
            "score": round(score, 4),
            "support": mechanism_support[node_id],
        }
        for node_id, score in mechanism_scores.most_common()
        if abs(score) > 0.01
    ]

    ranked_decisions = [
        {
            "node_id": node_id,
            "name": nodes[node_id]["name"],
            "type": nodes[node_id]["type"],
            "scope": nodes[node_id]["scope"],
            "score": round(score, 4),
            "support": decision_support[node_id],
        }
        for node_id, score in decision_scores.most_common()
        if score > 0.01
    ]

    out_of_scope = [
        d for d in ranked_decisions
        if d["name"] == "转出消化科核心范围" or "非消化科" in d.get("scope", "")
    ]

    return {
        "evidence_hits": [h for h in case_hits if h["layer"] == "Evidence"],
        "direct_mechanism_hits": [h for h in case_hits if h["layer"] == "Mechanism"],
        "direct_decision_hits": [h for h in case_hits if h["layer"] == "Decision"],
        "mechanisms": ranked_mechanisms[:20],
        "decisions": ranked_decisions[:30],
        "out_of_scope_alert": bool(out_of_scope),
        "out_of_scope_candidates": out_of_scope[:5],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--kg-dir", type=Path, default=DEFAULT_KG)
    parser.add_argument("--case-text", default="")
    parser.add_argument("--case-file", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    if args.case_file:
        case_text = args.case_file.read_text(encoding="utf-8")
    else:
        case_text = args.case_text
    if not case_text.strip():
        raise SystemExit("Provide --case-text or --case-file.")

    nodes, edges, alias_index = load_graph(args.kg_dir)
    hits = detect_case_nodes(case_text, nodes, alias_index)
    result = score_paths(hits, nodes, edges)
    result["case_text"] = case_text

    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload + "\n", encoding="utf-8")
    print(payload)


if __name__ == "__main__":
    main()
