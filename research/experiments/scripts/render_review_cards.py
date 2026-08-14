#!/usr/bin/env python3
"""Render blinded doctor-review cards for experiment 6.

Inputs:
  - cases JSONL in run_experiment.py case schema
  - optional gold JSONL
  - predictions JSONL from run_experiment.py

Outputs:
  - review_cards.md: doctor-facing blinded A/B cards
  - review_answer_key.csv: private method mapping
  - review_render_report.md: skipped cases and output summary
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import re
from collections import defaultdict
from pathlib import Path
from typing import Any


SENSITIVE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"[\u4e00-\u9fff]{2,4}之[子女]\s*[A-Za-z]?\d{0,12}"), "[家属关系已脱敏]"),
    (re.compile(r"(姓名[:：]?\s*)[^\s，,；;。]{1,20}"), r"\1[已脱敏]"),
    (re.compile(r"((?:住院号|住院号码|任院号|住阮号|病案号|病案号码|病架号|病菜号|病莱号|柄菜号|住院病案号)[:：]?\s*)[A-Za-z0-9_\-]{3,30}"), r"\1[已脱敏]"),
    (re.compile(r"(床号[:：]?\s*)[A-Za-z0-9_\-]{1,12}"), r"\1[已脱敏]"),
    (re.compile(r"(医师签名[:：]?\s*)[^\s，,；;。]{0,20}"), r"\1[已脱敏]"),
    (re.compile(r"(?<![A-Za-z0-9])[ER]\s*/\s*[ER]?\s*\d{6,}(?![A-Za-z0-9])"), "[已脱敏]"),
    (re.compile(r"(?<![A-Za-z0-9])[ER]\d{6,}(?![A-Za-z0-9])"), "[已脱敏]"),
]


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not path.exists():
        return rows
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def redact(text: Any) -> str:
    out = str(text or "").strip()
    for pattern, replacement in SENSITIVE_PATTERNS:
        out = pattern.sub(replacement, out)
    return out


def compact(text: Any, limit: int = 900) -> str:
    value = re.sub(r"\s+", " ", redact(text)).strip()
    if len(value) <= limit:
        return value
    return value[:limit].rstrip() + "..."


def as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if value == "":
        return []
    return [value]


def text_list(items: Any, empty: str = "未输出") -> str:
    values = [redact(item) for item in as_list(items) if redact(item)]
    if not values:
        return empty
    return "；".join(values)


def method_prediction(prediction_row: dict[str, Any]) -> dict[str, Any]:
    return prediction_row.get("prediction") or {}


def raw_outputs(pred: dict[str, Any]) -> dict[str, Any]:
    return pred.get("kimi_raw_outputs") or {}


def render_evidence_chain(pred: dict[str, Any]) -> list[str]:
    raw = raw_outputs(pred)
    evidence_agent = raw.get("evidence_agent") or {}
    evidence_nodes = evidence_agent.get("evidence_nodes") or []
    if evidence_nodes:
        lines = []
        for node in evidence_nodes[:8]:
            if not isinstance(node, dict):
                continue
            name = redact(node.get("name", ""))
            node_type = redact(node.get("type", ""))
            polarity = redact(node.get("polarity", ""))
            span = compact(node.get("source_span", ""), 120)
            confidence = node.get("confidence", "")
            detail = f"{name}"
            meta = " / ".join(item for item in [node_type, polarity, f"confidence={confidence}" if confidence != "" else ""] if item)
            if meta:
                detail += f"（{meta}）"
            if span:
                detail += f"：{span}"
            lines.append(f"- {detail}")
        if lines:
            return lines

    evidence_hits = pred.get("evidence_hits") or []
    if evidence_hits:
        lines = []
        for hit in evidence_hits[:8]:
            if not isinstance(hit, dict):
                continue
            name = redact(hit.get("name", ""))
            hit_type = redact(hit.get("type", ""))
            matched = redact(hit.get("matched_term", ""))
            lines.append(f"- {name}（{hit_type}；匹配词：{matched}）")
        return lines

    llm_only = raw.get("llm_only") or raw.get("rag_llm") or {}
    reasoning = llm_only.get("reasoning")
    if reasoning:
        return [f"- 该方法未输出结构化证据节点；模型说明：{compact(reasoning, 260)}"]
    return ["- 未输出结构化证据链。"]


def render_mechanisms(pred: dict[str, Any]) -> list[str]:
    raw = raw_outputs(pred)
    mechanism_agent = raw.get("mechanism_agent") or {}
    mechanisms = mechanism_agent.get("mechanisms") or []
    if mechanisms:
        lines = []
        for item in mechanisms[:5]:
            if not isinstance(item, dict):
                continue
            name = redact(item.get("name", ""))
            support = text_list(item.get("supporting_evidence"), "未列出支持证据")
            conflict = text_list(item.get("conflicting_evidence"), "无明确冲突证据")
            reason = compact(item.get("reason", ""), 220)
            lines.append(f"- {name}：支持证据={support}；冲突证据={conflict}" + (f"；说明={reason}" if reason else ""))
        if lines:
            return lines

    pred_mechanisms = pred.get("mechanisms") or []
    if pred_mechanisms:
        return [f"- {redact(item)}" for item in pred_mechanisms[:5]]

    llm_only = raw.get("llm_only") or raw.get("rag_llm") or {}
    reasoning = llm_only.get("reasoning")
    if reasoning:
        return [f"- 该方法未单独输出机制结构；模型说明：{compact(reasoning, 260)}"]
    return ["- 未输出机制解释。"]


def render_reasoning_paths(pred: dict[str, Any]) -> list[str]:
    raw = raw_outputs(pred)
    diagnosis_agent = raw.get("diagnosis_agent") or {}
    paths = diagnosis_agent.get("reasoning_paths") or []
    if paths:
        lines = []
        for path in paths[:6]:
            if not isinstance(path, dict):
                continue
            evidence = text_list(path.get("evidence"), "未列出证据")
            mechanism = redact(path.get("mechanism", "未列出机制"))
            decision = redact(path.get("decision", "未列出决策"))
            confidence = path.get("confidence", "")
            suffix = f"（置信度 {confidence}）" if confidence != "" else ""
            lines.append(f"- {evidence} -> {mechanism} -> {decision}{suffix}")
        if lines:
            return lines

    decision_trace = pred.get("decision_trace") or []
    if decision_trace:
        lines = []
        for decision in decision_trace[:6]:
            if not isinstance(decision, dict):
                continue
            name = redact(decision.get("name", ""))
            score = decision.get("score", "")
            support_items = []
            for support in decision.get("support", [])[:4]:
                if isinstance(support, dict):
                    support_items.append(redact(support.get("mechanism", support.get("evidence", ""))))
            support = "、".join(item for item in support_items if item) or "未列出"
            lines.append(f"- {support} -> {name}" + (f"（score={score}）" if score != "" else ""))
        return lines

    return ["- 未输出 E->M->D 结构化推理链。"]


def render_critic(pred: dict[str, Any]) -> list[str]:
    critic = pred.get("critic") or {}
    flags = critic.get("flags") or []
    missing_info = critic.get("missing_info") or []
    lines = []
    if flags:
        for flag in flags[:5]:
            if isinstance(flag, dict):
                lines.append(f"- {redact(flag.get('type', 'flag'))}：{compact(flag.get('message', ''), 180)}")
    if missing_info:
        lines.append(f"- 缺失信息：{text_list(missing_info)}")
    return lines or ["- 未输出 Critic 风险提示。"]


def render_method_card(slot: str, prediction_row: dict[str, Any]) -> list[str]:
    pred = method_prediction(prediction_row)
    lines = [
        f"### 方法 {slot}",
        "",
        f"- 诊断候选：{text_list(pred.get('diagnoses'))}",
        f"- 鉴别诊断：{text_list(pred.get('differential_diagnoses'))}",
        f"- 推荐检查：{text_list(pred.get('recommended_exams'))}",
        f"- 处理建议：{text_list(pred.get('management'))}",
        f"- 导诊方向：{text_list(pred.get('triage_departments'))}",
        "",
        "#### 证据链",
        *render_evidence_chain(pred),
        "",
        "#### 机制解释",
        *render_mechanisms(pred),
        "",
        "#### 推理链（E->M->D）",
        *render_reasoning_paths(pred),
        "",
        "#### 自查/缺失信息",
        *render_critic(pred),
        "",
    ]
    return lines


def render_scoring_table() -> list[str]:
    return [
        "### 医生评分",
        "",
        "| 方法 | 诊断合理性(1-5) | 证据链合理性(1-5) | 机制解释合理性(1-5) | 备注 |",
        "|---|---:|---:|---:|---|",
        "| 方法 A |  |  |  |  |",
        "| 方法 B |  |  |  |  |",
        "",
    ]


def render_review_cards(
    *,
    cases_path: Path,
    gold_path: Path | None,
    predictions_path: Path,
    methods: list[str],
    out_dir: Path,
    seed: int = 20260615,
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    cases = {row["case_id"]: row for row in read_jsonl(cases_path)}
    gold = {row["case_id"]: row for row in read_jsonl(gold_path)} if gold_path else {}
    predictions_by_case: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for row in read_jsonl(predictions_path):
        case_id = row.get("case_id")
        method = row.get("method")
        if case_id and method:
            predictions_by_case[case_id][method] = row

    rng = random.Random(seed)
    cards: list[str] = [
        "# 实验6 医生人工复核盲评卡",
        "",
        "> 医生只需比较方法 A 与方法 B。真实方法名已隐藏，请勿尝试从格式推断方法身份。",
        "",
    ]
    answer_rows: list[dict[str, str]] = []
    skipped: list[str] = []

    for case_id in sorted(cases):
        method_rows = predictions_by_case.get(case_id, {})
        if any(method not in method_rows for method in methods):
            missing = [method for method in methods if method not in method_rows]
            skipped.append(f"{case_id}: missing {', '.join(missing)}")
            continue
        ordered_methods = list(methods)
        rng.shuffle(ordered_methods)
        slot_map = {"A": ordered_methods[0], "B": ordered_methods[1]}
        gold_row = gold.get(case_id, {})
        gold_diagnoses = text_list(gold_row.get("diagnoses"), "")
        for slot, method in slot_map.items():
            answer_rows.append({
                "case_id": case_id,
                "slot": slot,
                "method": method,
                "gold_diagnoses": gold_diagnoses,
            })

        case = cases[case_id]
        cards.extend(
            [
                f"## 病例 {case_id}",
                "",
                f"**病例输入：** {compact(case.get('case_text'), 1000)}",
                "",
            ]
        )
        cards.extend(render_method_card("A", method_rows[slot_map["A"]]))
        cards.extend(render_method_card("B", method_rows[slot_map["B"]]))
        cards.extend(render_scoring_table())

    (out_dir / "review_cards.md").write_text("\n".join(cards).rstrip() + "\n", encoding="utf-8")

    with (out_dir / "review_answer_key.csv").open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=["case_id", "slot", "method", "gold_diagnoses"])
        writer.writeheader()
        writer.writerows(answer_rows)

    report = [
        "# 实验6 盲评卡生成报告",
        "",
        f"- cases: `{cases_path}`",
        f"- predictions: `{predictions_path}`",
        f"- methods: `{', '.join(methods)}`",
        f"- rendered_cases: {len({row['case_id'] for row in answer_rows})}",
        f"- skipped_cases: {len(skipped)}",
        f"- seed: {seed}",
        "",
        "## Skipped",
        "",
    ]
    report.extend(f"- {item}" for item in skipped)
    (out_dir / "review_render_report.md").write_text("\n".join(report).rstrip() + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--gold", type=Path)
    parser.add_argument("--predictions", type=Path, required=True)
    parser.add_argument("--methods", required=True, help="Comma-separated two methods, e.g. llm_only_minimax,minimax_agents")
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=20260615)
    args = parser.parse_args()

    methods = [item.strip() for item in args.methods.split(",") if item.strip()]
    if len(methods) != 2:
        raise SystemExit("--methods must contain exactly two methods for blinded A/B review")
    render_review_cards(
        cases_path=args.cases,
        gold_path=args.gold,
        predictions_path=args.predictions,
        methods=methods,
        out_dir=args.out_dir,
        seed=args.seed,
    )
    print(f"review_cards={args.out_dir / 'review_cards.md'}")
    print(f"answer_key={args.out_dir / 'review_answer_key.csv'}")
    print(f"report={args.out_dir / 'review_render_report.md'}")


if __name__ == "__main__":
    main()
