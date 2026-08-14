#!/usr/bin/env python3
"""Run stricter internal ablations for GastroMAS.

The original kg_only/rag_only/kg_rag/full table shared the same
case-diagnosis phrase normalizer, so diagnosis Top-k scores were almost
identical. This script separates that component from raw KG/RAG propagation.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from pathlib import Path


os.environ.setdefault("GASTROMAS_NO_PYTHON_REEXEC", "1")
PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT / "experiments" / "scripts") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "experiments" / "scripts"))

from run_experiment import (  # noqa: E402
    DEFAULT_LANCEDB,
    DEFAULT_KG_DIR,
    build_agent_outputs,
    case_text_diagnosis_candidates,
    evaluate_predictions,
    load_graph,
    merge_predictions,
    prediction_from_kg,
    prediction_from_rag,
    read_jsonl,
    retrieve,
    run_critic,
    score_kg_paths,
    write_jsonl,
    write_metrics_csv,
)


METHODS = (
    "kg_raw",
    "rag_raw",
    "kg_rag_raw",
    "case_dx_only",
    "kg_case_dx",
    "kg_rag_case_dx",
    "full",
)


DIAGNOSIS_LABEL_RE = re.compile(
    r"(初步诊断|入院诊断|出院诊断|门诊诊断|诊断|门诊拟|门诊以|拟以|拟|考虑|现患儿考虑)"
    r"[：:为以“\"']{0,4}"
    r"[^。；;\n]{1,120}"
)


def mask_explicit_diagnosis_context(case_text: str) -> str:
    """Remove explicit diagnosis labels for raw reasoning ablations.

    Hospital admission notes often contain "初步诊断/入院诊断/出院诊断".
    Keeping those fields in raw KG/RAG ablations lets every method read the
    answer directly, which makes the ablation table artificially flat.
    """

    return DIAGNOSIS_LABEL_RE.sub(r"\1：[DIAGNOSIS_LABEL_MASKED]", case_text or "")


def unique_keep_order(items: list[str]) -> list[str]:
    seen = set()
    out = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def prediction_from_case_dx(case_text: str, graph) -> dict:
    diagnoses = case_text_diagnosis_candidates(case_text, graph, 5)
    return {
        "diagnoses": diagnoses,
        "differential_diagnoses": [],
        "mechanisms": [],
        "recommended_exams": [],
        "management": [],
        "triage_departments": [],
        "followup_questions": [],
        "evidence_hits": [],
        "decision_trace": [],
    }


def make_prediction(case: dict, method: str, graph, lancedb_dir: Path) -> dict:
    case_text = case["case_text"]
    raw_reasoning_text = mask_explicit_diagnosis_context(case_text)
    kg_result = score_kg_paths(raw_reasoning_text, graph)
    retrieved = retrieve(raw_reasoning_text, lancedb_dir, {"text_units": 5, "entities": 5, "communities": 2})

    kg_raw = prediction_from_kg(kg_result)
    rag_raw = prediction_from_rag(retrieved, graph)
    case_dx = prediction_from_case_dx(case_text, graph)

    if method == "kg_raw":
        pred = kg_raw
    elif method == "rag_raw":
        pred = rag_raw
    elif method == "kg_rag_raw":
        pred = merge_predictions(kg_raw, rag_raw)
    elif method == "case_dx_only":
        pred = case_dx
    elif method == "kg_case_dx":
        pred = merge_predictions(case_dx, kg_raw)
    elif method == "kg_rag_case_dx":
        pred = merge_predictions(merge_predictions(case_dx, kg_raw), rag_raw)
    elif method == "full":
        pred = merge_predictions(merge_predictions(case_dx, kg_raw), rag_raw)
        pred["critic"] = run_critic(case_text, pred)
    else:
        raise ValueError(f"Unknown method: {method}")

    if method != "full":
        pred["critic"] = {"flags": [], "missing_info": [], "can_conclude": True}

    return {
        "case_id": case["case_id"],
        "method": method,
        "prediction": pred,
        "agent_outputs": build_agent_outputs(kg_result, pred),
        "kg_result": kg_result,
        "retrieved": retrieved,
    }


def metric_value(row: dict, metric: str) -> float | None:
    value = row.get(metric, "")
    if value == "" or value is None:
        return None
    return float(value)


def exact_mcnemar(win: int, loss: int) -> float:
    n = win + loss
    if n == 0:
        return 1.0
    k = min(win, loss)
    # Exact two-sided binomial test under p=0.5.
    from math import comb

    p = sum(comb(n, i) for i in range(k + 1)) / (2**n)
    return min(1.0, 2 * p)


def write_pairwise_significance(out_dir: Path, per_case_path: Path) -> None:
    rows = []
    with per_case_path.open(encoding="utf-8") as f:
        per_case = list(csv.DictReader(f))
    by_method: dict[str, dict[str, dict]] = {}
    for row in per_case:
        by_method.setdefault(row["method"], {})[row["case_id"]] = row

    comparisons = [
        ("case_dx_only", "kg_raw"),
        ("kg_case_dx", "kg_raw"),
        ("kg_rag_case_dx", "kg_rag_raw"),
        ("full", "kg_rag_case_dx"),
        ("full", "kg_raw"),
        ("full", "rag_raw"),
    ]
    metrics = ["diagnosis_top1_accuracy", "diagnosis_top3_recall", "diagnosis_top5_recall", "safety_flag_rate"]
    for method, baseline in comparisons:
        if method not in by_method or baseline not in by_method:
            continue
        common_ids = sorted(set(by_method[method]) & set(by_method[baseline]))
        for metric in metrics:
            valid = []
            for case_id in common_ids:
                a = metric_value(by_method[method][case_id], metric)
                b = metric_value(by_method[baseline][case_id], metric)
                if a is None or b is None:
                    continue
                valid.append((a > 0.5, b > 0.5))
            if not valid:
                continue
            win = sum(1 for a, b in valid if a and not b)
            loss = sum(1 for a, b in valid if (not a) and b)
            a_rate = sum(1 for a, _ in valid if a) / len(valid)
            b_rate = sum(1 for _, b in valid if b) / len(valid)
            rows.append(
                {
                    "method": method,
                    "baseline": baseline,
                    "metric": metric,
                    "n": len(valid),
                    "method_rate": round(a_rate, 4),
                    "baseline_rate": round(b_rate, 4),
                    "delta": round(a_rate - b_rate, 4),
                    "win": win,
                    "loss": loss,
                    "mcnemar_exact_p": exact_mcnemar(win, loss),
                }
            )

    path = out_dir / "pairwise_significance.csv"
    with path.open("w", encoding="utf-8", newline="") as f:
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
    parser.add_argument("--lancedb-dir", type=Path, default=DEFAULT_LANCEDB)
    args = parser.parse_args()

    cases = read_jsonl(args.cases)
    gold = read_jsonl(args.gold)
    graph = load_graph(args.kg_dir)
    args.out_dir.mkdir(parents=True, exist_ok=True)

    predictions = []
    for case in cases:
        for method in METHODS:
            predictions.append(make_prediction(case, method, graph, args.lancedb_dir))
    write_jsonl(args.out_dir / "predictions.jsonl", predictions)

    metrics = evaluate_predictions(predictions, gold)
    (args.out_dir / "metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    write_metrics_csv(args.out_dir, metrics)
    write_pairwise_significance(args.out_dir, args.out_dir / "per_case_metrics.csv")

    print(json.dumps(metrics["summary"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
