#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path


NOISY_LINE_PATTERNS = [
    re.compile(r"^\s*$"),
    re.compile(r"^\d+\s*$"),
    re.compile(r"^图\s*[\dA-Za-z\-—_（）()\.]+.*$"),
    re.compile(r"^表\s*[\dA-Za-z\-—_（）()\.]+.*$"),
    re.compile(r"^参考文献\s*$"),
    re.compile(r"^参考文南\s*$"),
    re.compile(r"^考文南\s*$"),
    re.compile(r"^\[\d+\].*$"),
    re.compile(r"^[A-Za-z][A-Za-z0-9, .:;()\-]{30,}$"),
]

TRUNCATE_MARKERS = [
    "参考文献",
    "参考文南",
    "考文南",
]

HEADING_CANONICAL_MAP = {
    "临床思维知言": "临床思维箴言",
    "慢性骨炎治疗要点一一": "慢性胃炎治疗要点",
    "慢性胃夫": "慢性胃炎",
    "功能性角肠病心理因素的治疗": "功能性胃肠病心理因素的治疗",
    "功能性胃戊病": "功能性胃肠病",
    "肝衰竟": "肝衰竭",
    "肝误竟": "肝衰竭",
    "非当体抗炎药所致胃肠": "非甾体抗炎药所致胃肠",
    "NSAID所致胃肠损伤的预防与治疗": "NSAID所致胃肠损伤的预防与治疗",
    "超声内镜介入技术": "超声内镜介入技术",
    "有V": "IgG4相关性疾病",
}


def normalize_text(text: str) -> str:
    text = text.replace("\x0c", "\n")
    text = text.replace("\u3000", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[，。；：！？、（）《》“”])", "", text)
    text = re.sub(r"(?<=[，。；：！？、（）《》“”])\s+(?=[\u4e00-\u9fff])", "", text)
    text = re.sub(r"\s*\n\s*", "\n", text)
    return text.strip()


def clean_heading(text: str) -> str:
    text = normalize_text(text)
    text = re.sub(r"^[，,:：;；.。、“”\"'`]+", "", text)
    text = re.sub(r"^[第篇章节一二三四五六七八九十百零〇\d\s.、\-_（）()]+", "", text)
    text = re.sub(r"[|丨]\s*\d+\s*$", "", text)
    text = re.sub(r"\s+\d+\s*$", "", text)
    text = text.strip(" -|丨:：，。；;")
    return HEADING_CANONICAL_MAP.get(text, text)


def remove_reference_tail(text: str) -> str:
    for marker in TRUNCATE_MARKERS:
        idx = text.find(marker)
        if idx != -1:
            text = text[:idx]
    return text


def should_drop_line(line: str) -> bool:
    line = line.strip()
    if not line:
        return True
    return any(p.match(line) for p in NOISY_LINE_PATTERNS)


def clean_body(text: str) -> str:
    text = normalize_text(text)
    text = remove_reference_tail(text)
    lines = []
    for raw_line in text.splitlines():
        line = normalize_text(raw_line)
        if should_drop_line(line):
            continue
        if len(line) <= 2:
            continue
        lines.append(line)
    text = "\n".join(lines)
    text = re.sub(r"【摘要】|【学习要点】|【思考题】", "", text)
    text = re.sub(r"\[\s*思考题\s*\]", "", text)
    text = re.sub(r"\[\s*摘要\s*\]", "", text)
    text = re.sub(r"\[\s*学习要点\s*\]", "", text)
    text = re.sub(r"第[一二三四五六七八九十百零〇\d]+篇.*?\|?\s*\d*", "", text)
    text = re.sub(r"第[一二三四五六七八九十百零〇\d]+章.*?\|?\s*\d*", "", text)
    text = re.sub(r"(?<![A-Za-z])([A-Z]{2,})(?![A-Za-z])", r" \1 ", text)
    text = re.sub(r"\n{2,}", "\n", text)
    text = re.sub(r" +", " ", text)
    return text.strip()


def chunk_text(text: str, min_len: int = 250, max_len: int = 1000) -> list[str]:
    text = normalize_text(text)
    if len(text) <= max_len:
        return [text] if text else []

    for sep in [r"(?<=[。！？；])", r"(?<=[，、])", r"\n"]:
        pieces = [p.strip() for p in re.split(sep, text) if p.strip()]
        if len(pieces) > 2:
            break
    else:
        pieces = [text[i : i + max_len] for i in range(0, len(text), max_len)]

    chunks: list[str] = []
    buf = ""
    for piece in pieces:
        if not buf:
            buf = piece
            continue
        if len(buf) + len(piece) <= max_len:
            buf += piece
            continue
        if len(buf) >= min_len:
            chunks.append(buf)
            buf = piece
        else:
            chunks.append((buf + piece)[:max_len])
            buf = (buf + piece)[max_len:]
    if buf:
        if chunks and len(buf) < min_len:
            chunks[-1] += buf
        else:
            chunks.append(buf)

    out: list[str] = []
    for chunk in chunks:
        chunk = normalize_text(chunk)
        if len(chunk) > max_len:
            out.extend([chunk[i : i + max_len] for i in range(0, len(chunk), max_len)])
        elif chunk:
            out.append(chunk)
    return out


def load_rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.open(encoding="utf-8") if line.strip()]


def renumber(rows: list[dict], prefix: str) -> list[dict]:
    for idx, row in enumerate(rows, start=1):
        row["record_id"] = f"{prefix}_{idx:06d}"
    return rows


def fill_context(rows: list[dict]) -> list[dict]:
    last_chapter = "unknown"
    last_section = ""
    last_subsection = ""
    for row in rows:
        chapter = row.get("chapter", "").strip()
        section = row.get("section", "").strip()
        subsection = row.get("subsection", "").strip()
        if chapter and chapter != "unknown":
            last_chapter = chapter
        else:
            row["chapter"] = last_chapter
        if section:
            last_section = section
            last_subsection = ""
        elif row.get("chapter") == last_chapter and last_section:
            row["section"] = last_section
        if subsection:
            last_subsection = subsection
        elif row.get("chapter") == last_chapter and row.get("section", "") == last_section and last_subsection:
            row["subsection"] = last_subsection
    return rows


def clean_rows(rows: list[dict]) -> list[dict]:
    cleaned: list[dict] = []
    for row in rows:
        chapter = clean_heading(row.get("chapter", "")) or "unknown"
        section = clean_heading(row.get("section", ""))
        subsection = clean_heading(row.get("subsection", ""))
        text = clean_body(row.get("text", ""))
        if len(text) < 50:
            continue
        chunks = chunk_text(text)
        for chunk in chunks:
            if len(chunk.strip()) < 50:
                continue
            new_row = dict(row)
            new_row["chapter"] = chapter
            new_row["section"] = section
            new_row["subsection"] = subsection
            new_row["text"] = chunk
            cleaned.append(new_row)
    return cleaned


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--record-prefix", required=True)
    args = parser.parse_args()

    rows = load_rows(Path(args.input))
    cleaned = clean_rows(rows)
    cleaned = fill_context(cleaned)
    cleaned = renumber(cleaned, args.record_prefix)

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8") as f:
        for row in cleaned:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    print(f"wrote {len(cleaned)} records to {output}")


if __name__ == "__main__":
    main()
