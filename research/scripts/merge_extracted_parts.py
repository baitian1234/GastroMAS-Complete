#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path


def normalize_text(text: str) -> str:
    text = text.replace("\x0c", "\n")
    text = text.replace("\u3000", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[，。；：！？、（）《》“”])", "", text)
    text = re.sub(r"(?<=[，。；：！？、（）《》“”])\s+(?=[\u4e00-\u9fff])", "", text)
    return text.strip()


def chunk_text(text: str, min_len: int = 300, max_len: int = 1200) -> list[str]:
    text = normalize_text(text)
    if len(text) <= max_len:
        return [text] if text else []
    sentences = re.split(r"(?<=[。！？；])", text)
    if len(sentences) <= 2:
        sentences = re.split(r"(?<=[，、])", text)
    if len(sentences) <= 2:
        return [text[i : i + max_len] for i in range(0, len(text), max_len)]
    chunks: list[str] = []
    buf = ""
    for sentence in sentences:
        sentence = sentence.strip()
        if not sentence:
            continue
        if not buf:
            buf = sentence
            continue
        if len(buf) + len(sentence) <= max_len:
            buf += sentence
            continue
        if len(buf) >= min_len:
            chunks.append(buf)
            buf = sentence
        else:
            buf += sentence
            chunks.append(buf)
            buf = ""
    if buf:
        if chunks and len(buf) < min_len:
            chunks[-1] += buf
        else:
            chunks.append(buf)
    return [c for c in chunks if c.strip()]


def load_rows(path: Path) -> list[dict]:
    with path.open("r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def fix_context(rows: list[dict]) -> list[dict]:
    last_chapter = "unknown"
    last_section = ""
    last_subsection = ""
    for row in rows:
        chapter = (row.get("chapter") or "").strip()
        section = (row.get("section") or "").strip()
        subsection = (row.get("subsection") or "").strip()
        if chapter and chapter != "unknown":
            last_chapter = chapter
        else:
            row["chapter"] = last_chapter
        if section:
            last_section = section
            last_subsection = ""
        elif row["chapter"] == last_chapter and last_section:
            row["section"] = last_section
        if subsection:
            last_subsection = subsection
        elif row["chapter"] == last_chapter and row.get("section", "") == last_section and last_subsection:
            row["subsection"] = last_subsection
    return rows


def renumber(rows: list[dict], prefix: str) -> list[dict]:
    for idx, row in enumerate(rows, start=1):
        row["record_id"] = f"{prefix}_{idx:06d}"
    return rows


def rechunk_rows(rows: list[dict]) -> list[dict]:
    out: list[dict] = []
    for row in rows:
        chunks = chunk_text(row.get("text", ""))
        if not chunks:
            continue
        if len(chunks) == 1:
            row["text"] = chunks[0]
            out.append(row)
            continue
        for chunk in chunks:
            new_row = dict(row)
            new_row["text"] = chunk
            out.append(new_row)
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--inputs", nargs="+", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--record-prefix", required=True)
    args = parser.parse_args()

    rows: list[dict] = []
    for path_str in args.inputs:
        rows.extend(load_rows(Path(path_str)))

    rows.sort(key=lambda r: (r.get("page_start", 0), r.get("page_end", 0), r.get("record_id", "")))
    rows = fix_context(rows)
    rows = rechunk_rows(rows)
    rows = renumber(rows, args.record_prefix)

    output = Path(args.output)
    with output.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    print(f"wrote {len(rows)} records to {output}")


if __name__ == "__main__":
    main()
