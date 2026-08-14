#!/usr/bin/env python3
"""Run graph-contribution ablations on diagnosis-field-masked cases.

This experiment asks a narrower question than the full hospital benchmark:
after explicit diagnosis labels are masked, does three-layer KG propagation
improve diagnosis candidate coverage over direct disease-name matching?
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from math import comb
from pathlib import Path


os.environ.setdefault("GASTROMAS_NO_PYTHON_REEXEC", "1")
PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT / "experiments" / "scripts") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "experiments" / "scripts"))

from run_experiment import (  # noqa: E402
    DECISION_TYPES,
    DEFAULT_KG_DIR,
    evaluate_predictions,
    load_graph,
    read_jsonl,
    score_kg_paths,
    write_jsonl,
    write_metrics_csv,
)


DIAGNOSIS_LABEL_RE = re.compile(
    r"(初步诊断|入院诊断|出院诊断|门诊诊断|诊断|门诊拟|门诊以|拟以|拟|考虑|现患儿考虑)"
    r"[：:为以“\"']{0,4}"
    r"[^。；;\n]{1,120}"
)


def mask_explicit_diagnosis_context(case_text: str) -> str:
    return DIAGNOSIS_LABEL_RE.sub(r"\1：[DIAGNOSIS_LABEL_MASKED]", case_text or "")


def direct_mention_score(case_text: str, graph) -> dict:
    """Only use directly mentioned Decision nodes, without KG propagation."""

    kg_result = score_kg_paths(case_text, graph)
    seen = set()
    decisions = []
    for hit in kg_result.get("direct_decision_hits", []):
        if hit.get("type") not in DECISION_TYPES or hit["node_id"] in seen:
            continue
        seen.add(hit["node_id"])
        bonus = 8.0 if hit.get("type") == "Diagnosis" else 3.5
        decisions.append(
            {
                "node_id": hit["node_id"],
                "name": hit["name"],
                "type": hit["type"],
                "scope": hit.get("scope", ""),
                "score": bonus,
                "support": [
                    {
                        "mechanism": "direct_case_mention",
                        "relation": "MENTIONED",
                        "added_score": bonus,
                    }
                ],
            }
        )
    decisions.sort(key=lambda item: (item["score"], len(item["name"])), reverse=True)
    return {
        "evidence_hits": [],
        "direct_mechanism_hits": [],
        "direct_decision_hits": kg_result.get("direct_decision_hits", []),
        "mechanisms": [],
        "decisions": decisions[:40],
    }


def mechanism_path_score(case_text: str, graph) -> dict:
    """Use only Evidence -> Mechanism -> Decision paths."""

    kg_result = score_kg_paths(case_text, graph)
    decisions = []
    for decision in kg_result.get("decisions", []):
        support = [
            item
            for item in decision.get("support", [])
            if item.get("mechanism") != "direct_case_mention"
        ]
        score = sum(float(item.get("added_score", 0.0)) for item in support)
        if score <= 0.01:
            continue
        updated = dict(decision)
        updated["support"] = support
        updated["score"] = round(score, 4)
        decisions.append(updated)
    decisions.sort(key=lambda item: item["score"], reverse=True)
    updated_result = dict(kg_result)
    updated_result["direct_decision_hits"] = []
    updated_result["decisions"] = decisions[:40]
    return updated_result


def prediction_from_kg_result(case_id: str, method: str, kg_result: dict) -> dict:
    decisions = kg_result.get("decisions", [])[:40]
    prediction = {
        "diagnoses": [d["name"] for d in decisions if d.get("type") == "Diagnosis"][:5],
        "differential_diagnoses": [
            d["name"] for d in decisions if d.get("type") == "DifferentialDiagnosis"
        ][:5],
        "mechanisms": [m["name"] for m in kg_result.get("mechanisms", [])[:5]],
        "recommended_exams": [
            d["name"] for d in decisions if d.get("type") == "RecommendedExam"
        ][:5],
        "management": [d["name"] for d in decisions if d.get("type") == "Management"][:5],
        "triage_departments": [
            d["name"] for d in decisions if d.get("type") == "TriageDepartment"
        ][:3],
        "followup_questions": [],
        "evidence_hits": kg_result.get("evidence_hits", [])[:20],
        "decision_trace": decisions[:10],
        "critic": {"flags": [], "missing_info": [], "can_conclude": True},
    }
    return {
        "case_id": case_id,
        "method": method,
        "prediction": prediction,
        "agent_outputs": {},
        "kg_result": kg_result,
        "retrieved": {},
    }


def exact_mcnemar(win: int, loss: int) -> float:
    n = win + loss
    if n == 0:
        return 1.0
    k = min(win, loss)
    p = sum(comb(n, i) for i in range(k + 1)) / (2**n)
    return min(1.0, 2 * p)


def metric_bool(value: str | None) -> bool | None:
    if value is None or value == "":
        return None
    return float(value) > 0.5


def write_pairwise(out_dir: Path, per_case_path: Path) -> None:
    with per_case_path.open(encoding="utf-8") as f:
        per_case = list(csv.DictReader(f))
    by_method: dict[str, dict[str, dict]] = {}
    for row in per_case:
        by_method.setdefault(row["method"], {})[row["case_id"]] = row

    rows = []
    comparisons = [
        ("three_layer_kg", "direct_mention"),
        ("three_layer_kg", "mechanism_path_only"),
    ]
    metrics = [
        "diagnosis_top1_accuracy",
        "diagnosis_top3_recall",
        "diagnosis_top5_recall",
    ]
    for method, baseline in comparisons:
        common = sorted(set(by_method.get(method, {})) & set(by_method.get(baseline, {})))
        for metric in metrics:
            valid = []
            for case_id in common:
                a = metric_bool(by_method[method][case_id].get(metric))
                b = metric_bool(by_method[baseline][case_id].get(metric))
                if a is not None and b is not None:
                    valid.append((a, b))
            if not valid:
                continue
            win = sum(1 for a, b in valid if a and not b)
            loss = sum(1 for a, b in valid if (not a) and b)
            method_rate = sum(1 for a, _ in valid if a) / len(valid)
            baseline_rate = sum(1 for _, b in valid if b) / len(valid)
            rows.append(
                {
                    "method": method,
                    "baseline": baseline,
                    "metric": metric,
                    "n": len(valid),
                    "method_rate": round(method_rate, 4),
                    "baseline_rate": round(baseline_rate, 4),
                    "delta": round(method_rate - baseline_rate, 4),
                    "win": win,
                    "loss": loss,
                    "mcnemar_exact_p": exact_mcnemar(win, loss),
                }
            )

    with (out_dir / "pairwise_significance.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "method",
                "baseline",
                "metric",
                "n",
                "method_rate",
                "baseline_rate",
                "delta",
                "win",
                "loss",
                "mcnemar_exact_p",
            ],
        )
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--gold", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--kg-dir", type=Path, default=DEFAULT_KG_DIR)
    args = parser.parse_args()

    cases = read_jsonl(args.cases)
    gold = read_jsonl(args.gold)
    graph = load_graph(args.kg_dir)
    args.out_dir.mkdir(parents=True, exist_ok=True)

    predictions = []
    for case in cases:
        masked_text = mask_explicit_diagnosis_context(case["case_text"])
        method_results = {
            "direct_mention": direct_mention_score(masked_text, graph),
            "mechanism_path_only": mechanism_path_score(masked_text, graph),
            "three_layer_kg": score_kg_paths(masked_text, graph),
        }
        for method, kg_result in method_results.items():
            predictions.append(prediction_from_kg_result(case["case_id"], method, kg_result))

    write_jsonl(args.out_dir / "predictions.jsonl", predictions)
    metrics = evaluate_predictions(predictions, gold)
    (args.out_dir / "metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    write_metrics_csv(args.out_dir, metrics)
    write_pairwise(args.out_dir, args.out_dir / "per_case_metrics.csv")
    print(json.dumps(metrics["summary"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
