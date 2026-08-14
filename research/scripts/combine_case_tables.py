#!/usr/bin/env python3
"""Combine old and newly processed case tables into one workbook."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Dict, Iterable, List

from process_docx_cases import CASE_COLUMNS, ROOT, write_csv, write_jsonl, write_xlsx


OUTPUT_STEM = "病例整理_全部201"


def read_jsonl(path: Path, batch: str) -> List[Dict[str, str]]:
    rows: List[Dict[str, str]] = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            row = json.loads(line)
            row = {column: str(row.get(column, "")) for column in CASE_COLUMNS}
            row["数据批次"] = batch
            rows.append(row)
    return rows


def write_summary(path: Path, rows: Iterable[Dict[str, str]]) -> None:
    rows = list(rows)
    by_batch = Counter(row["数据批次"] for row in rows)
    by_source = Counter(row["来源文件"] for row in rows)
    by_diag = Counter(row["Gold诊断_修复"] for row in rows)
    missing_chief = [row["case_id"] for row in rows if not row["主诉"]]

    lines = [
        "# 病例整理总表汇总",
        "",
        f"- 总病例数：{len(rows)}",
        f"- 旧批次：{by_batch.get('旧100例', 0)}",
        f"- 新增批次：{by_batch.get('新增101例', 0)}",
        f"- 未抽到主诉：{len(missing_chief)}",
        "",
        "## 按来源文件统计",
        "",
    ]
    for source, count in sorted(by_source.items()):
        lines.append(f"- {source}：{count} 例")

    lines.extend(["", "## 诊断分布（Gold诊断_修复，前30项）", ""])
    for diagnosis, count in by_diag.most_common(30):
        lines.append(f"- {diagnosis or '空'}：{count}")

    lines.extend(
        [
            "",
            "## 输出文件",
            "",
            f"- data/{OUTPUT_STEM}.xlsx",
            f"- data/{OUTPUT_STEM}.csv",
            f"- data/{OUTPUT_STEM}.jsonl",
        ]
    )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    old_rows = read_jsonl(ROOT / "data/病例整理.jsonl", "旧100例")
    new_rows = read_jsonl(ROOT / "data/病例整理_新增101.jsonl", "新增101例")
    rows = old_rows + new_rows

    columns = ["数据批次"] + CASE_COLUMNS
    out_jsonl = ROOT / f"data/{OUTPUT_STEM}.jsonl"
    out_csv = ROOT / f"data/{OUTPUT_STEM}.csv"
    out_xlsx = ROOT / f"data/{OUTPUT_STEM}.xlsx"
    out_summary = ROOT / f"data/{OUTPUT_STEM}_汇总.md"

    write_jsonl(out_jsonl, rows)
    write_csv(out_csv, rows, columns)
    write_xlsx(out_xlsx, rows, columns)
    write_summary(out_summary, rows)

    print(f"combined_cases={len(rows)}")
    print(f"xlsx={out_xlsx}")
    print(f"csv={out_csv}")
    print(f"jsonl={out_jsonl}")
    print(f"summary={out_summary}")


if __name__ == "__main__":
    main()
