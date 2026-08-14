#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List

from pypdf import PdfReader


CHAPTER_RE = re.compile(r"^第([一二三四五六七八九十百零〇\d]+)章[ \u3000]*(.*)$")
SECTION_RE = re.compile(r"^第([一二三四五六七八九十百零〇\d]+)节[ \u3000]*(.*)$")
SUBSECTION_RE = re.compile(r"^[一二三四五六七八九十]+[、.．][ \u3000]*(.*)$")
NOISE_PATTERNS = [
    re.compile(r"^\s*$"),
    re.compile(r"^\d+\s*$"),
    re.compile(r"^目\s*录\s*$"),
    re.compile(r"^前言\s*$"),
    re.compile(r"^版权.*$"),
    re.compile(r"^ISBN.*$", re.IGNORECASE),
    re.compile(r"^第.{0,8}版.*$"),
    re.compile(r"^第.{0,8}次印刷.*$"),
]
SECTION_KEYWORDS = {
    "概述",
    "病因",
    "病因及发病机制",
    "病因发病学",
    "发病机制",
    "病理",
    "病理变化",
    "病理改变",
    "临床表现",
    "辅助检查",
    "实验室检查",
    "影像学检查",
    "内镜检查",
    "诊断",
    "诊断与鉴别诊断",
    "鉴别诊断",
    "治疗",
    "预后",
    "并发症",
    "诊治体会",
}
CANONICAL_SECTION_KEYWORDS = {re.sub(r"\s+", "", k.strip()) for k in SECTION_KEYWORDS}


@dataclass
class Record:
    record_id: str
    book_title: str
    chapter: str
    section: str
    subsection: str
    page_start: int
    page_end: int
    source_file: str
    source_type: str
    ocr: bool
    content_type: str
    language: str
    text: str


def normalize_text(text: str) -> str:
    text = text.replace("\x0c", "\n")
    text = text.replace("\u3000", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[，。；：！？、（）《》“”])", "", text)
    text = re.sub(r"(?<=[，。；：！？、（）《》“”])\s+(?=[\u4e00-\u9fff])", "", text)
    return text.strip()


def clean_heading(text: str) -> str:
    text = normalize_text(text)
    text = re.sub(r"^[\"'“”‘’`|]+", "", text)
    text = re.sub(r"[|丨]\s*\d+\s*$", "", text)
    text = re.sub(r"\s+\d+\s*$", "", text)
    text = re.sub(r"^[第篇章节一二三四五六七八九十百零〇\d\s.、]+\s*", "", text)
    text = text.strip(" -|丨:：")
    return text.strip()


def is_noise_line(line: str) -> bool:
    line = line.strip()
    if not line:
        return True
    for pattern in NOISE_PATTERNS:
        if pattern.match(line):
            return True
    return False


def split_lines(text: str) -> List[str]:
    lines = []
    for raw_line in text.splitlines():
        line = normalize_text(raw_line)
        if is_noise_line(line):
            continue
        lines.append(line)
    return lines


def chunk_text(text: str, min_len: int = 300, max_len: int = 1200) -> List[str]:
    text = normalize_text(text)
    if len(text) <= max_len:
        return [text] if text else []

    sentences = re.split(r"(?<=[。！？；])", text)
    if len(sentences) <= 2:
        sentences = re.split(r"(?<=[，、])", text)
    if len(sentences) <= 2:
        return [text[i : i + max_len] for i in range(0, len(text), max_len)]
    chunks: List[str] = []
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


def extract_text_pdf(pdf_path: Path) -> List[str]:
    reader = PdfReader(str(pdf_path))
    return [(page.extract_text() or "") for page in reader.pages]


def run_cmd(cmd: List[str]) -> str:
    result = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return result.stdout


def ocr_page(pdf_path: Path, page_num: int, tessdata_dir: Path, dpi: int = 150) -> str:
    with tempfile.TemporaryDirectory(prefix="gastromas_ocr_") as tmpdir:
        prefix = Path(tmpdir) / "page"
        subprocess.run(
            [
                "pdftoppm",
                "-f",
                str(page_num),
                "-l",
                str(page_num),
                "-r",
                str(dpi),
                "-png",
                str(pdf_path),
                str(prefix),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        image_path = prefix.with_name(f"{prefix.name}-{page_num:03d}.png")
        result = subprocess.run(
            [
                "tesseract",
                str(image_path),
                "stdout",
                "-l",
                "chi_sim+eng",
                "--tessdata-dir",
                str(tessdata_dir),
                "--psm",
                "3",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        return result.stdout


def extract_ocr_pdf(
    pdf_path: Path,
    tessdata_dir: Path,
    page_limit: int | None = None,
    dpi: int = 150,
    start_page: int = 1,
    end_page: int | None = None,
) -> List[str]:
    reader = PdfReader(str(pdf_path))
    page_count = len(reader.pages)
    texts: List[str] = []
    first_page = max(start_page, 1)
    last_page = page_count
    if page_limit is not None:
        last_page = min(last_page, page_limit)
    if end_page is not None:
        last_page = min(last_page, end_page)
    for page_num in range(first_page, last_page + 1):
        texts.append(ocr_page(pdf_path, page_num, tessdata_dir, dpi=dpi))
    return texts


def slice_page_texts(page_texts: List[str], start_page: int, end_page: int | None) -> List[str]:
    start_idx = max(start_page - 1, 0)
    end_idx = len(page_texts) if end_page is None else min(end_page, len(page_texts))
    return page_texts[start_idx:end_idx]


def likely_toc_page(lines: List[str]) -> bool:
    if not lines:
        return True
    joined = " ".join(lines[:30])
    if "目录" in joined:
        return True
    chapter_hits = sum(1 for line in lines if CHAPTER_RE.match(line))
    section_hits = sum(1 for line in lines if SECTION_RE.match(line))
    return chapter_hits + section_hits >= 4


def canonical_title(line: str) -> str:
    return re.sub(r"\s+", "", line.strip())


def looks_like_section_title(line: str) -> bool:
    return canonical_title(line) in CANONICAL_SECTION_KEYWORDS


def build_records(
    page_texts: List[str],
    book_title: str,
    source_file: str,
    ocr: bool,
    record_prefix: str,
    page_offset: int = 0,
    counter_start: int = 1,
) -> List[Record]:
    records: List[Record] = []
    chapter = "unknown"
    section = ""
    subsection = ""
    buffer: List[str] = []
    page_start = 1
    page_end = 1
    counter = counter_start

    def flush() -> None:
        nonlocal buffer, page_start, page_end, counter
        text = normalize_text("\n".join(buffer))
        if len(text) < 80:
            buffer = []
            return
        for chunk in chunk_text(text):
            if len(chunk) < 50:
                continue
            records.append(
                Record(
                    record_id=f"{record_prefix}_{counter:06d}",
                    book_title=book_title,
                    chapter=chapter or "unknown",
                    section=section,
                    subsection=subsection,
                    page_start=page_start,
                    page_end=page_end,
                    source_file=source_file,
                    source_type="pdf",
                    ocr=ocr,
                    content_type="textbook",
                    language="zh",
                    text=chunk,
                )
            )
            counter += 1
        buffer = []

    for page_index, raw_text in enumerate(page_texts, start=1 + page_offset):
        lines = split_lines(raw_text)
        if likely_toc_page(lines):
            continue

        for line in lines:
            chapter_match = CHAPTER_RE.match(line)
            if chapter_match:
                flush()
                title = clean_heading(chapter_match.group(2)) or clean_heading(line) or line.strip()
                chapter = title if title else line.strip()
                section = ""
                subsection = ""
                page_start = page_index
                page_end = page_index
                continue

            section_match = SECTION_RE.match(line)
            if section_match:
                flush()
                title = clean_heading(section_match.group(2)) or clean_heading(line) or line.strip()
                section = title
                subsection = ""
                page_start = page_index
                page_end = page_index
                continue

            subsection_match = SUBSECTION_RE.match(line)
            if subsection_match and len(line) <= 30:
                candidate = clean_heading(subsection_match.group(1))
                if candidate:
                    flush()
                    if looks_like_section_title(candidate):
                        section = candidate
                        subsection = ""
                    else:
                        subsection = candidate
                    page_start = page_index
                    page_end = page_index
                    continue

            if len(line) <= 20 and looks_like_section_title(line):
                flush()
                section = line
                subsection = ""
                page_start = page_index
                page_end = page_index
                continue

            if not buffer:
                page_start = page_index
            page_end = page_index
            buffer.append(line)

    flush()
    return records


def write_jsonl(records: Iterable[Record], output_path: Path) -> None:
    with output_path.open("w", encoding="utf-8") as f:
        for record in records:
            f.write(json.dumps(record.__dict__, ensure_ascii=False) + "\n")


def append_jsonl(records: Iterable[Record], output_path: Path) -> None:
    with output_path.open("a", encoding="utf-8") as f:
        for record in records:
            f.write(json.dumps(record.__dict__, ensure_ascii=False) + "\n")


def detect_next_record_index(output_path: Path) -> int:
    if not output_path.exists() or output_path.stat().st_size == 0:
        return 1
    last_nonempty = ""
    with output_path.open("r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                last_nonempty = line
    if not last_nonempty:
        return 1
    obj = json.loads(last_nonempty)
    record_id = obj.get("record_id", "")
    match = re.search(r"_(\d+)$", record_id)
    if not match:
        return 1
    return int(match.group(1)) + 1


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pdf", required=True, help="PDF path")
    parser.add_argument("--book-title", required=True)
    parser.add_argument("--output", required=True, help="Output JSONL path")
    parser.add_argument("--record-prefix", required=True)
    parser.add_argument("--mode", choices=["text", "ocr"], required=True)
    parser.add_argument("--tessdata-dir", default="")
    parser.add_argument("--page-limit", type=int, default=None)
    parser.add_argument("--start-page", type=int, default=1)
    parser.add_argument("--end-page", type=int, default=None)
    parser.add_argument("--append", action="store_true")
    parser.add_argument("--dpi", type=int, default=150)
    args = parser.parse_args()

    pdf_path = Path(args.pdf)
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if args.mode == "text":
        page_texts = extract_text_pdf(pdf_path)
        ocr = False
    else:
        if not args.tessdata_dir:
            raise SystemExit("--tessdata-dir is required for ocr mode")
        page_texts = extract_ocr_pdf(
            pdf_path,
            Path(args.tessdata_dir),
            args.page_limit,
            dpi=args.dpi,
            start_page=args.start_page,
            end_page=args.end_page,
        )
        ocr = True
        page_offset = max(args.start_page - 1, 0)
    if args.mode == "text":
        page_texts = slice_page_texts(page_texts, args.start_page, args.end_page)
        page_offset = max(args.start_page - 1, 0)

    counter_start = detect_next_record_index(output_path) if args.append else 1
    records = build_records(
        page_texts=page_texts,
        book_title=args.book_title,
        source_file=pdf_path.name,
        ocr=ocr,
        record_prefix=args.record_prefix,
        page_offset=page_offset,
        counter_start=counter_start,
    )
    if args.append:
        append_jsonl(records, output_path)
    else:
        write_jsonl(records, output_path)
    print(f"wrote {len(records)} records to {output_path}")


if __name__ == "__main__":
    main()
