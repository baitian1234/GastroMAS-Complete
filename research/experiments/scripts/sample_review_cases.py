#!/usr/bin/env python3
"""为实验6（医生人工复核）分层抽取评测病例。

输入：data 2/病例整理_全部201.jsonl（含 201 例原始记录）
输出：
  - review_cases.jsonl      符合 run_experiment.py 的 case_schema（含 case_text）
  - review_gold.jsonl       符合 run_experiment.py 的 gold_schema
  - review_sample_report.md 抽样报告（分层、排除原因、分布）

抽样原则（对应 实验.md 实验6 设计）：
  1. 排除无效例：无诊断、原文过短（<150 字）、无原文。
  2. 按诊断大类分层，每类按比例分配名额，保证覆盖常见/少见病种。
  3. 固定随机种子，保证可复现。
  4. case_text 由结构化字段拼装而成（主诉/现病史/既往史/查体/检查），不导出参考诊断；
     入院诊断短语会隐藏。不使用 OCR 噪声原文作为唯一来源，但保留 OCR 原文片段作为补充。

隐私：本脚本输出仍为去标识化病例文本（不含姓名/住院号），但整体仍属敏感医疗
数据，输出仅用于本机医生复核，不得外发。
"""

from __future__ import annotations

import argparse
import json
import random
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

MIN_TEXT_LEN = 150          # 原文/拼装文本最短阈值
TARGET_SAMPLE = 30          # 实验6 pilot 目标例数
SEED = 20260615

# 诊断大类规则（按 Gold诊断_修复 首诊断归类）
CATEGORY_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("阑尾炎", ("阑尾炎",)),
    ("腹股沟疝", ("腹股沟", "斜疝")),
    ("肛门闭锁", ("肛门闭锁",)),
    ("幽门狭窄", ("幽门",)),
    ("胆道/胆管", ("胆",)),
    ("肠套叠", ("肠套叠",)),
    ("肛周脓肿/肛瘘", ("脓肿", "肛瘘")),
    ("巨结肠", ("巨结肠",)),
    ("隐睾", ("隐睾",)),
    ("肠炎/炎症", ("肠炎", "结肠炎", "小肠炎")),
]
OTHER_CATEGORY = "其他"
SENSITIVE_FIELD_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"[\u4e00-\u9fff]{2,4}之[子女]\s*[A-Za-z]?\d{0,12}"), "[家属关系已脱敏]"),
    (re.compile(r"(姓名[:：]?\s*)[^\s，,；;。]{1,20}"), r"\1[已脱敏]"),
    (re.compile(r"((?:住院号|住院号码|任院号|住阮号|病案号|病案号码|病架号|病菜号|病莱号|柄菜号|住院病案号)[:：]?\s*)[A-Za-z0-9_\-]{3,30}"), r"\1[已脱敏]"),
    (re.compile(r"(床号[:：]?\s*)[A-Za-z0-9_\-]{1,12}"), r"\1[已脱敏]"),
    (re.compile(r"(医师签名[:：]?\s*)[^\s，,；;。]{0,20}"), r"\1[已脱敏]"),
    (re.compile(r"(?<![A-Za-z0-9])[ER]\s*/\s*[ER]?\s*\d{6,}(?![A-Za-z0-9])"), "[已脱敏]"),
    (re.compile(r"(?<![A-Za-z0-9])[ER]\d{6,}(?![A-Za-z0-9])"), "[已脱敏]"),
]
ADMISSION_DIAGNOSIS_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"((?:拟|以)\s*)[“\"][^”\"]{2,80}[”\"](?=[^。；;\n]{0,24}(?:收[入住任人]?|收入|收住|住院|病房))"
        ),
        r"\1[入院诊断已隐藏]",
    ),
    (
        re.compile(r"((?:拟|以)\s*)[^。；;\n]{2,80}(?=(?:收[入住任人]?|收入|收住|住院|病房))"),
        r"\1[入院诊断已隐藏]",
    ),
]


def categorize(diagnosis: str) -> str:
    for cat, keys in CATEGORY_RULES:
        if any(k in diagnosis for k in keys):
            return cat
    return OTHER_CATEGORY


def clean(v: Any) -> str:
    """统一清洗字段值：去 None/nan、压空白。"""
    if v is None:
        return ""
    s = str(v).strip()
    if s in {"nan", "None", "NaN", "NULL", "null"}:
        return ""
    return s


def redact_sensitive_text(text: str) -> str:
    """Redact obvious OCR-residual direct identifiers before review export."""
    redacted = text
    for pattern, replacement in SENSITIVE_FIELD_PATTERNS:
        redacted = pattern.sub(replacement, redacted)
    return redacted


def redact_diagnosis_leakage(text: str) -> str:
    """Hide admission-diagnosis phrases that would leak the reference answer."""
    redacted = text
    for pattern, replacement in ADMISSION_DIAGNOSIS_PATTERNS:
        redacted = pattern.sub(replacement, redacted)
    return redacted


def sanitize_case_fragment(text: Any) -> str:
    return redact_sensitive_text(redact_diagnosis_leakage(clean(text)))


def build_case_text(rec: dict[str, Any], min_text_len: int = MIN_TEXT_LEN) -> str:
    """把结构化字段拼成病例叙述文本，作为系统输入。

    优先用干净的结构化字段（主诉/现病史等），避免直接喂整段 OCR 噪声。
    若结构化字段整体缺失，回退到 OCR 原文。
    """
    parts: list[str] = []

    def add(label: str, val: str) -> None:
        val = sanitize_case_fragment(val)
        if val:
            parts.append(f"{label}：{val}")

    # 基本信息（脱敏：性别/年龄/科室/就诊场景，不含姓名住院号）
    sex = clean(rec.get("性别"))
    age = clean(rec.get("年龄"))
    dept = clean(rec.get("科室"))
    visit = clean(rec.get("就诊场景"))
    basic = "，".join(x for x in [sex and f"性别{sex}", age and f"年龄{age}", dept, visit and f"{visit}就诊"] if x)
    if basic:
        parts.append(f"【基本信息】{basic}")

    add("【主诉】", rec.get("主诉"))
    add("【现病史】", rec.get("现病史"))
    add("【既往史】", rec.get("既往史"))
    add("【个人史】", rec.get("个人史"))
    add("【家族史】", rec.get("家族史"))
    add("【专科/体格检查】", rec.get("专科/体格检查"))
    add("【辅助检查_实验室】", rec.get("辅助检查_实验室"))
    add("【辅助检查_超声】", rec.get("辅助检查_超声"))
    add("【辅助检查_其他】", rec.get("辅助检查_其他"))

    text = "\n".join(parts).strip()

    # 如果结构化拼装结果太短（OCR 病例字段稀疏），回退用 OCR 原文
    if len(text) < min_text_len:
        ocr = clean(rec.get("病例原文/OCR文本"))
        if len(ocr) >= min_text_len:
            text = sanitize_case_fragment(ocr)

    return text


def split_diagnoses(raw: str) -> list[str]:
    """把诊断字符串拆成多个诊断项，去除编号前缀。"""
    if not raw:
        return []
    items: list[str] = []
    for chunk in raw.replace("；", "、").replace(";", "、").replace("\n", "、").split("、"):
        s = chunk.strip()
        # 去掉前缀编号：1) 1. （1） 1、 等
        s = re.sub(r"^[\(（]?\d+[\)）\.、\)）]?\s*", "", s)
        if s and len(s) >= 2:
            items.append(s)
    return items


def build_gold(rec: dict[str, Any]) -> dict[str, Any]:
    dx_source = clean(rec.get("Gold诊断_修复")) or clean(rec.get("最终诊断/Gold诊断"))
    return {
        "case_id": rec["case_id"],
        "diagnoses": split_diagnoses(dx_source),
        "mechanisms": [],   # 数据集未标注，留空
        "triage_departments": [clean(rec.get("Gold导诊科室"))] if clean(rec.get("Gold导诊科室")) else [],
        "recommended_exams": split_diagnoses(clean(rec.get("Gold建议检查"))),
        "management": split_diagnoses(clean(rec.get("Gold处理建议"))),
        "missing_info": [],
        "notes": clean(rec.get("医生认为缺失信息")) or "",
    }


def is_valid(rec: dict[str, Any], text: str, gold_dx: list[str], min_text_len: int = MIN_TEXT_LEN) -> tuple[bool, str]:
    """返回 (是否有效, 排除原因)。"""
    if not gold_dx:
        return False, "无诊断"
    if len(text) < min_text_len:
        return False, f"文本过短({len(text)}字)"
    return True, ""


def stratified_sample(
    candidates: list[dict[str, Any]],
    target: int,
    seed: int,
) -> list[dict[str, Any]]:
    """按诊断大类分层抽样，每类名额 ∝ 该类样本量，小类至少 1 例。"""
    if target <= 0:
        return []
    if len(candidates) <= target:
        return sorted(candidates, key=lambda c: c["case_id"])

    by_cat: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in candidates:
        by_cat[c["_category"]].append(c)

    rng = random.Random(seed)
    for cat in by_cat:
        rng.shuffle(by_cat[cat])

    ranked_cats = sorted(by_cat, key=lambda k: (-len(by_cat[k]), k))
    # 若类别数超过目标数，只保留样本量最大的 target 个类别，避免“小类至少 1 例”导致超抽。
    selected_cats = ranked_cats[: min(target, len(ranked_cats))]
    quota: dict[str, int] = {cat: 1 for cat in selected_cats}

    # 剩余额度按各类剩余存量补齐。这样既覆盖大类，也保证最终数量严格受 target 控制。
    while sum(quota.values()) < target:
        stocked = [
            cat
            for cat in selected_cats
            if quota[cat] < len(by_cat[cat])
        ]
        if not stocked:
            break
        for cat in sorted(stocked, key=lambda k: (len(by_cat[k]) - quota[k], len(by_cat[k]), k), reverse=True):
            if sum(quota.values()) >= target:
                break
            quota[cat] += 1

    picked: list[dict[str, Any]] = []
    for cat in selected_cats:
        items = by_cat[cat]
        picked.extend(items[: quota[cat]])
    picked.sort(key=lambda c: c["case_id"])
    return picked


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--input", type=Path, default=Path("data 2/病例整理_全部201.jsonl"))
    ap.add_argument("--out-dir", type=Path, default=Path("/private/tmp/gastromas_review"))
    ap.add_argument("--target", type=int, default=TARGET_SAMPLE)
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--min-text-len", type=int, default=MIN_TEXT_LEN)
    args = ap.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    rows = [json.loads(l) for l in args.input.read_text(encoding="utf-8").splitlines() if l.strip()]

    # 构建候选 + 过滤
    candidates: list[dict[str, Any]] = []
    excluded: Counter[str] = Counter()
    for rec in rows:
        text = build_case_text(rec, args.min_text_len)
        gold = build_gold(rec)
        ok, reason = is_valid(rec, text, gold["diagnoses"], args.min_text_len)
        if not ok:
            excluded[reason] += 1
            continue
        section_value = lambda key: sanitize_case_fragment(rec.get(key)) or None
        rec_out = {
            "case_id": rec["case_id"],
            "case_text": text,
            "patient_profile": {
                "age": _num_or_none(rec.get("年龄")),
                "sex": clean(rec.get("性别")) or None,
                "visit_type": clean(rec.get("就诊场景")) or None,
                "department": clean(rec.get("科室")) or None,
            },
            "sections": {
                "chief_complaint": section_value("主诉"),
                "history_present_illness": section_value("现病史"),
                "past_history": section_value("既往史"),
                "exam_or_labs": _join_nonempty(rec, ["辅助检查_实验室", "辅助检查_超声", "辅助检查_其他", "专科/体格检查"]),
            },
            "metadata": {
                "source": "data 2/病例整理_全部201.jsonl",
                "split": "review_pilot",
            },
            # 仅本脚本内部用于分层，不写入最终 JSONL
            "_gold": gold,
            "_category": categorize(gold["diagnoses"][0]) if gold["diagnoses"] else OTHER_CATEGORY,
            "_text_len": len(text),
        }
        candidates.append(rec_out)

    picked = stratified_sample(candidates, args.target, args.seed)

    # 写 case / gold JSONL
    cases_path = args.out_dir / "review_cases.jsonl"
    gold_path = args.out_dir / "review_gold.jsonl"
    with cases_path.open("w", encoding="utf-8") as f:
        for c in picked:
            c2 = {k: v for k, v in c.items() if not k.startswith("_")}
            f.write(json.dumps(c2, ensure_ascii=False) + "\n")
    with gold_path.open("w", encoding="utf-8") as f:
        for c in picked:
            f.write(json.dumps(c["_gold"], ensure_ascii=False) + "\n")

    # 抽样报告
    cat_picked = Counter(c["_category"] for c in picked)
    cat_pool = Counter(c["_category"] for c in candidates)
    report = ["# 实验6 医生复核抽样报告", ""]
    report.append(f"- 输入: `{args.input}`  共 {len(rows)} 条原始记录")
    report.append(f"- 有效候选: {len(candidates)} 条")
    report.append(f"- 排除统计: {dict(excluded)}（合计 {sum(excluded.values())}）")
    report.append(f"- 目标抽样: {args.target} 例  实际抽出: {len(picked)} 例")
    report.append(f"- 随机种子: {args.seed}")
    report.append("")
    report.append("## 分层分布（抽取/候选）")
    report.append("")
    report.append("| 诊断大类 | 抽取 | 候选池 |")
    report.append("|---|---:|---:|")
    for cat in sorted(cat_pool, key=lambda k: (-cat_picked.get(k, 0), -cat_pool[k])):
        report.append(f"| {cat} | {cat_picked.get(cat,0)} | {cat_pool[cat]} |")
    report.append("")
    report.append("## 抽中病例清单")
    report.append("")
    report.append("| case_id | 大类 | 首诊断 | 文本字数 |")
    report.append("|---|---|---|---:|")
    for c in picked:
        dx = c["_gold"]["diagnoses"][0] if c["_gold"]["diagnoses"] else "—"
        report.append(f"| {c['case_id']} | {c['_category']} | {dx[:20]} | {c['_text_len']} |")

    report_path = args.out_dir / "review_sample_report.md"
    report_path.write_text("\n".join(report), encoding="utf-8")

    print(f"有效候选 {len(candidates)} 条，排除 {sum(excluded.values())} 条")
    print(f"已写入 {len(picked)} 例到:")
    print(f"  cases: {cases_path}")
    print(f"  gold:  {gold_path}")
    print(f"  report:{report_path}")


def _num_or_none(v: Any) -> float | int | None:
    s = clean(v)
    if not s:
        return None
    try:
        return int(s)
    except ValueError:
        try:
            return float(s)
        except ValueError:
            return None


def _join_nonempty(rec: dict[str, Any], keys: list[str]) -> str | None:
    parts = [f"{k}: {sanitize_case_fragment(rec.get(k))}" for k in keys if clean(rec.get(k))]
    return "；".join(parts) if parts else None


if __name__ == "__main__":
    main()
