#!/usr/bin/env python3
"""Process screenshot-based DOCX clinical cases into GastroMAS data files."""

from __future__ import annotations

import argparse
import csv
import json
import re
import shutil
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple
from xml.etree import ElementTree as ET

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DOCX = [
    ROOT / "data/病例/1-20.docx",
    ROOT / "data/病例/21-40.docx",
    ROOT / "data/病例/41-60.docx",
    ROOT / "data/病例/61-80.docx",
    ROOT / "data/病例/81-101.docx",
]
WORK_DIR = ROOT / "data/processed_docx_cases_new"
MANIFEST = WORK_DIR / "manifest.json"
IMAGE_PATHS = WORK_DIR / "image_paths.txt"
OCR_JSONL = WORK_DIR / "ocr_results.jsonl"

CASE_COLUMNS = [
    "case_id",
    "病例序号",
    "来源文件",
    "来源页范围",
    "抽取状态",
    "是否需要人工核对",
    "患者姓名",
    "性别",
    "年龄",
    "科室",
    "住院号/病案号",
    "就诊场景",
    "主诉",
    "现病史",
    "既往史",
    "个人史",
    "家族史",
    "专科/体格检查",
    "辅助检查_实验室",
    "辅助检查_超声",
    "辅助检查_其他",
    "初步诊断",
    "入院诊断",
    "出院诊断",
    "最终诊断/Gold诊断",
    "Gold诊断_规则清洗",
    "Gold诊断_修复",
    "Gold诊断_修复依据",
    "Gold诊断_修复置信度",
    "Gold机制",
    "Gold建议检查",
    "Gold处理建议",
    "Gold导诊科室",
    "医生关键证据",
    "医生认为缺失信息",
    "医生认为易误判点",
    "病例原文/OCR文本",
    "备注",
]

SUMMARY_COLUMNS = [
    "case_id",
    "病例序号",
    "来源文件",
    "来源页范围",
    "标题诊断",
    "Gold诊断_修复",
    "主诉",
    "初步诊断",
    "科室",
    "OCR字符数",
]

NS = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
}

HEADING_RE = re.compile(r"^\s*(\d{1,3})\s*[.．、]\s*(\S.*)\s*$")


def clean_ws(text: str) -> str:
    lines = [re.sub(r"[ \t\u3000]+", " ", line).strip() for line in text.replace("\r", "\n").split("\n")]
    return "\n".join(line for line in lines if line).strip()


def paragraph_text(paragraph: ET.Element) -> str:
    chunks: List[str] = []
    for node in paragraph.iter():
        if node.tag == f"{{{NS['w']}}}t" and node.text:
            chunks.append(node.text)
        elif node.tag == f"{{{NS['w']}}}tab":
            chunks.append("\t")
        elif node.tag == f"{{{NS['w']}}}br":
            chunks.append("\n")
    return "".join(chunks).strip()


def paragraph_images(paragraph: ET.Element) -> List[str]:
    image_ids: List[str] = []
    for blip in paragraph.iter(f"{{{NS['a']}}}blip"):
        rid = blip.attrib.get(f"{{{NS['r']}}}embed")
        if rid:
            image_ids.append(rid)
    return image_ids


def relationship_map(zip_file: zipfile.ZipFile) -> Dict[str, str]:
    rels = ET.fromstring(zip_file.read("word/_rels/document.xml.rels"))
    mapping: Dict[str, str] = {}
    for rel in rels.findall("rel:Relationship", NS):
        rid = rel.attrib.get("Id")
        target = rel.attrib.get("Target")
        if rid and target:
            mapping[rid] = "word/" + target if not target.startswith("word/") else target
    return mapping


def image_number(image_name: str) -> int:
    match = re.search(r"image(\d+)\.", image_name)
    return int(match.group(1)) if match else 0


def parse_docx(docx_path: Path, image_dir: Path) -> Dict[str, object]:
    titles: List[Dict[str, object]] = []
    images: List[Dict[str, object]] = []

    with zipfile.ZipFile(docx_path) as zf:
        document = ET.fromstring(zf.read("word/document.xml"))

        for paragraph in document.findall(".//w:body/w:p", NS):
            text = paragraph_text(paragraph)
            heading = HEADING_RE.match(text)

            if heading:
                number = int(heading.group(1))
                title = clean_ws(heading.group(2))
                titles.append(
                    {
                        "case_id": f"HOSP_NEW_{number:03d}",
                        "case_number": number,
                        "title_diagnosis": title,
                    }
                )

        media_names = sorted(
            [name for name in zf.namelist() if name.startswith("word/media/image")],
            key=image_number,
        )
        for zip_name in media_names:
            suffix = Path(zip_name).suffix or ".jpeg"
            num = image_number(zip_name)
            out_name = f"{docx_path.stem}_image{num:03d}{suffix.lower()}"
            out_path = image_dir / out_name
            with zf.open(zip_name) as src, out_path.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            images.append({"image_index": num, "image_path": str(out_path.resolve())})

    return {"source_file": docx_path.name, "titles": titles, "images": images}


def prepare(docx_paths: List[Path]) -> None:
    image_dir = WORK_DIR / "images"
    image_dir.mkdir(parents=True, exist_ok=True)
    for old_image in image_dir.glob("*"):
        old_image.unlink()

    documents: List[Dict[str, object]] = []
    for docx_path in docx_paths:
        documents.append(parse_docx(docx_path, image_dir))

    WORK_DIR.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(json.dumps(documents, ensure_ascii=False, indent=2), encoding="utf-8")

    paths = [image["image_path"] for doc in documents for image in doc["images"]]
    IMAGE_PATHS.write_text("\n".join(paths) + "\n", encoding="utf-8")
    print(f"prepared_documents={len(documents)}")
    print(f"prepared_cases={sum(len(doc['titles']) for doc in documents)}")
    print(f"prepared_images={len(paths)}")
    print(f"manifest={MANIFEST}")
    print(f"image_paths={IMAGE_PATHS}")


def is_case_start(text: str) -> bool:
    return any(
        re.search(pattern, text)
        for pattern in [
            r"主诉\s*[：:]",
            r"现病史\s*[：:]",
            r"病历陈述者",
            r"可靠程度",
        ]
    )


def group_document_images(
    document: Dict[str, object], ocr: Dict[str, Dict[str, str]]
) -> Tuple[List[Dict[str, object]], str]:
    titles = document["titles"]
    images = document["images"]
    starts: List[int] = []
    for idx, image in enumerate(images):
        text = ocr.get(str(Path(image["image_path"]).resolve()), {}).get("text", "")
        if is_case_start(text):
            starts.append(idx)

    if images and (not starts or starts[0] != 0):
        starts = [0] + starts

    warning = ""
    if len(starts) != len(titles):
        warning = (
            f"{document['source_file']}: detected {len(starts)} OCR starts "
            f"for {len(titles)} titles; using proportional fallback"
        )
        starts = []
        total_images = len(images)
        total_titles = len(titles)
        cursor = 0
        for idx in range(total_titles):
            starts.append(cursor)
            remaining_images = total_images - cursor
            remaining_titles = total_titles - idx
            group_size = max(1, round(remaining_images / remaining_titles))
            cursor += group_size
        starts = starts[:total_titles]

    grouped: List[Dict[str, object]] = []
    for idx, title in enumerate(titles):
        start = starts[idx]
        end = starts[idx + 1] if idx + 1 < len(starts) else len(images)
        group_images = images[start:end]
        indices = [int(image["image_index"]) for image in group_images]
        if indices and min(indices) != max(indices):
            source_pages = f"{min(indices)}-{max(indices)}"
        elif indices:
            source_pages = str(indices[0])
        else:
            source_pages = ""
        grouped.append(
            {
                "case_id": title["case_id"],
                "case_number": title["case_number"],
                "title_diagnosis": title["title_diagnosis"],
                "source_file": document["source_file"],
                "image_paths": [image["image_path"] for image in group_images],
                "image_indices": indices,
                "source_pages": source_pages,
            }
        )
    return grouped, warning


LABEL_VARIANTS = {
    "chief_complaint": ["主诉", "王诉"],
    "history_present_illness": ["现病史", "现病中"],
    "past_history": ["既往史", "既往病史"],
    "personal_history": ["个人史"],
    "family_history": ["家族史", "家庭史"],
    "physical_exam": ["专科查体", "专科检查", "专科/体格检查", "体格检查"],
    "auxiliary": ["辅助检查", "辅肋检查", "助检查", "辅助检査"],
    "initial_diagnosis": ["初步诊断", "初步诊新", "初步诊斷"],
    "admission_diagnosis": ["入院诊断", "人院诊断"],
    "discharge_diagnosis": ["出院诊断"],
}


def extract_sections(raw_text: str) -> Dict[str, str]:
    variant_to_key: Dict[str, str] = {}
    for key, variants in LABEL_VARIANTS.items():
        for variant in variants:
            variant_to_key[variant] = key
    pattern = re.compile(r"(?m)(?:^|\n)\s*(" + "|".join(map(re.escape, variant_to_key)) + r")\s*[：:]")
    matches = list(pattern.finditer(raw_text))
    sections: Dict[str, str] = defaultdict(str)
    for idx, match in enumerate(matches):
        key = variant_to_key[match.group(1)]
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(raw_text)
        value = clean_ws(raw_text[match.end() : end])
        if value and not sections[key]:
            sections[key] = value
    return dict(sections)


def cut_after_signatures(text: str) -> str:
    if not text:
        return ""
    stop = re.search(r"(?m)^\s*(医师签名|医生签名|签名|日期|日\s*期|第\s*\d+\s*页)\b", text)
    if stop:
        text = text[: stop.start()]
    return clean_ws(text)


def clean_diagnosis_block(text: str) -> str:
    text = cut_after_signatures(text)
    if not text:
        return ""
    lines = []
    for line in text.split("\n"):
        line = re.sub(r"^\s*\d+\s*[）》).、]\s*", "", line).strip()
        line = re.sub(r"\s+", " ", line)
        if line and not re.match(r"^(医师签名|日期|日\s*期)", line):
            lines.append(line)
    return "\n".join(lines).strip()


def extract_department(raw_text: str) -> str:
    match = re.search(r"(?:科室|料室)[：:]\s*([^\n]+)", raw_text)
    if not match:
        return ""
    value = match.group(1)
    value = re.split(r"\s+|床号|病案号|住院号", value)[0]
    return value.strip(" ：:")


def normalize_title(title: str) -> str:
    title = clean_ws(title)
    title = re.sub(r"^\d+\s*[.．、]\s*", "", title)
    return title.strip()


def repair_diagnosis(title: str, raw_text: str, initial: str) -> Tuple[str, str, str]:
    base = normalize_title(title)
    quoted_plans = "\n".join(re.findall(r"拟[“\"']?([^”\"'\n]{0,40})[”\"']?", raw_text))
    primary_initial = next((line for line in initial.splitlines() if line.strip()), "")
    side_context = primary_initial or initial
    diagnosis_context = f"{base}\n{side_context}\n{quoted_plans}"
    reason = "文档标题诊断"
    confidence = "1.0"

    if "腹股沟斜疝" in base or "腹股沟疝" in base:
        has_right = bool(re.search(r"[右石](?:侧|側)?(?:单侧)?[^；，,\n]{0,8}腹股沟|右腹股沟", diagnosis_context))
        has_left = bool(re.search(r"左(?:侧|側)?(?:单侧)?[^；，,\n]{0,8}腹股沟|左腹股沟", diagnosis_context))
        if "双侧" in diagnosis_context or (has_right and has_left):
            return "双侧腹股沟斜疝", "根据OCR正文补充双侧腹股沟斜疝侧别", "0.95"
        if has_right:
            if "嵌顿" in diagnosis_context or "嵌顿" in base:
                return "右侧单侧嵌顿性腹股沟斜疝", "根据OCR正文补充右侧嵌顿性腹股沟斜疝侧别", "0.95"
            return "右侧单侧腹股沟斜疝", "根据OCR正文补充右侧腹股沟斜疝侧别", "0.95"
        if has_left:
            if "嵌顿" in diagnosis_context or "嵌顿" in base:
                return "左侧单侧嵌顿性腹股沟斜疝", "根据OCR正文补充左侧嵌顿性腹股沟斜疝侧别", "0.95"
            return "左侧单侧腹股沟斜疝", "根据OCR正文补充左侧腹股沟斜疝侧别", "0.95"

    if "隐睾" in base:
        has_right = "右侧" in diagnosis_context or "右睾" in diagnosis_context
        has_left = "左侧" in diagnosis_context or "左睾" in diagnosis_context
        if "双侧" in diagnosis_context or (has_right and has_left):
            return "双侧隐睾", "根据OCR正文补充双侧隐睾侧别", "0.95"
        if has_right:
            return "右侧隐睾", "根据OCR正文补充右侧隐睾侧别", "0.95"
        if has_left:
            return "左侧隐睾", "根据OCR正文补充左侧隐睾侧别", "0.95"

    return base, reason, confidence


def build_case_text(row: Dict[str, str]) -> str:
    auxiliary = "\n".join(
        part
        for part in [
            row.get("辅助检查_实验室", ""),
            row.get("辅助检查_超声", ""),
            row.get("辅助检查_其他", ""),
        ]
        if part
    )
    parts = [
        f"就诊场景：{row.get('就诊场景', '')}",
        f"科室：{row.get('科室', '')}",
        f"主诉：{row.get('主诉', '')}",
        f"现病史：{row.get('现病史', '')}",
        f"既往史：{row.get('既往史', '')}",
        f"个人史：{row.get('个人史', '')}",
        f"家族史：{row.get('家族史', '')}",
        f"专科/体格检查：{row.get('专科/体格检查', '')}",
        f"辅助检查： {auxiliary}",
    ]
    return " ".join(parts)


def read_ocr(path: Path) -> Dict[str, Dict[str, str]]:
    results: Dict[str, Dict[str, str]] = {}
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            item = json.loads(line)
            results[str(Path(item["path"]).resolve())] = item
    return results


def write_jsonl(path: Path, rows: Iterable[Dict[str, object]]) -> None:
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def write_csv(path: Path, rows: List[Dict[str, str]], columns: List[str]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def write_xlsx(path: Path, rows: List[Dict[str, str]], columns: List[str]) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "病例整理"
    ws.append(columns)
    header_fill = PatternFill("solid", fgColor="D9EAF7")
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for row in rows:
        ws.append([row.get(column, "") for column in columns])
    ws.freeze_panes = "A2"
    for idx, column in enumerate(columns, start=1):
        width = 14
        if column in {"现病史", "既往史", "个人史", "专科/体格检查", "辅助检查_其他", "病例原文/OCR文本"}:
            width = 42
        elif column in {"主诉", "初步诊断", "最终诊断/Gold诊断", "Gold诊断_修复", "Gold诊断_修复依据"}:
            width = 24
        ws.column_dimensions[get_column_letter(idx)].width = width
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    wb.save(path)


def build_outputs() -> None:
    documents = json.loads(MANIFEST.read_text(encoding="utf-8"))
    ocr = read_ocr(OCR_JSONL)
    cases: List[Dict[str, object]] = []
    grouping_warnings: List[str] = []
    for document in documents:
        grouped, warning = group_document_images(document, ocr)
        cases.extend(grouped)
        if warning:
            grouping_warnings.append(warning)
    cases.sort(key=lambda item: int(item["case_number"]))

    rows: List[Dict[str, str]] = []
    experiment_cases: List[Dict[str, object]] = []
    gold_raw: List[Dict[str, object]] = []
    gold_repaired: List[Dict[str, object]] = []

    for case in cases:
        raw_parts = []
        ocr_errors = []
        for image_path in case["image_paths"]:
            item = ocr.get(str(Path(image_path).resolve()), {})
            if item.get("error"):
                ocr_errors.append(f"{Path(image_path).name}: {item['error']}")
            raw_parts.append(item.get("text", ""))
        raw_text = clean_ws("\n".join(raw_parts))
        sections = extract_sections(raw_text)
        initial = clean_diagnosis_block(sections.get("initial_diagnosis", ""))
        admission = clean_diagnosis_block(sections.get("admission_diagnosis", ""))
        discharge = clean_diagnosis_block(sections.get("discharge_diagnosis", ""))
        title_diagnosis = normalize_title(str(case["title_diagnosis"]))
        repaired, repair_reason, confidence = repair_diagnosis(title_diagnosis, raw_text, initial)

        row = {column: "" for column in CASE_COLUMNS}
        row.update(
            {
                "case_id": str(case["case_id"]),
                "病例序号": str(case["case_number"]),
                "来源文件": str(case["source_file"]),
                "来源页范围": str(case["source_pages"]),
                "抽取状态": "Vision OCR自动抽取，需人工核对",
                "是否需要人工核对": "是",
                "科室": extract_department(raw_text),
                "就诊场景": "住院",
                "主诉": sections.get("chief_complaint", ""),
                "现病史": sections.get("history_present_illness", ""),
                "既往史": sections.get("past_history", ""),
                "个人史": sections.get("personal_history", ""),
                "家族史": sections.get("family_history", ""),
                "专科/体格检查": sections.get("physical_exam", ""),
                "辅助检查_其他": sections.get("auxiliary", ""),
                "初步诊断": initial or title_diagnosis,
                "入院诊断": admission,
                "出院诊断": discharge,
                "最终诊断/Gold诊断": title_diagnosis,
                "Gold诊断_规则清洗": title_diagnosis,
                "Gold诊断_修复": repaired,
                "Gold诊断_修复依据": repair_reason,
                "Gold诊断_修复置信度": confidence,
                "病例原文/OCR文本": raw_text,
                "备注": "由嵌入截图经macOS Vision OCR生成，存在识别错误，正式评估前需人工核对。"
                + (f" OCR错误：{'；'.join(ocr_errors)}" if ocr_errors else ""),
            }
        )
        rows.append(row)

        case_text = build_case_text(row)
        experiment_cases.append(
            {
                "case_id": row["case_id"],
                "patient_profile": {
                    "age": row["年龄"],
                    "sex": row["性别"],
                    "visit_type": row["就诊场景"],
                    "department": row["科室"],
                },
                "sections": {
                    "chief_complaint": row["主诉"],
                    "history_present_illness": row["现病史"],
                    "past_history": row["既往史"],
                    "physical_exam": row["专科/体格检查"],
                    "exam_or_labs": row["辅助检查_其他"],
                    "doctor_diagnosis": row["初步诊断"],
                },
                "case_text": case_text,
                "metadata": {
                    "split": "hospital_docx_new",
                    "source_file": row["来源文件"],
                    "source_pages": row["来源页范围"],
                    "source_title_diagnosis": title_diagnosis,
                    "ocr_needs_review": True,
                },
            }
        )
        gold_raw.append(
            {
                "case_id": row["case_id"],
                "diagnoses": [title_diagnosis] if title_diagnosis else [],
                "mechanisms": [],
                "triage_departments": [],
                "recommended_exams": [],
                "management": [],
                "missing_info": [],
            }
        )
        gold_repaired.append(
            {
                "case_id": row["case_id"],
                "diagnoses": [repaired] if repaired else [],
                "mechanisms": [],
                "triage_departments": [],
                "recommended_exams": [],
                "management": [],
                "missing_info": [],
            }
        )

    out_jsonl = ROOT / "data/病例整理_新增101.jsonl"
    out_csv = ROOT / "data/病例整理_新增101.csv"
    out_xlsx = ROOT / "data/病例整理_新增101.xlsx"
    out_summary_csv = ROOT / "data/病例整理_新增101_汇总.csv"
    out_summary_md = ROOT / "data/病例整理_新增101_汇总.md"
    exp_cases = ROOT / "experiments/data/hospital_cases_from_docx_new.jsonl"
    exp_gold = ROOT / "experiments/data/hospital_gold_from_docx_new.jsonl"
    exp_gold_repaired = ROOT / "experiments/data/hospital_gold_repaired_from_docx_new.jsonl"

    write_jsonl(out_jsonl, rows)
    write_csv(out_csv, rows, CASE_COLUMNS)
    write_xlsx(out_xlsx, rows, CASE_COLUMNS)
    write_jsonl(exp_cases, experiment_cases)
    write_jsonl(exp_gold, gold_raw)
    write_jsonl(exp_gold_repaired, gold_repaired)

    summary_rows = [
        {
            "case_id": row["case_id"],
            "病例序号": row["病例序号"],
            "来源文件": row["来源文件"],
            "来源页范围": row["来源页范围"],
            "标题诊断": row["Gold诊断_规则清洗"],
            "Gold诊断_修复": row["Gold诊断_修复"],
            "主诉": row["主诉"],
            "初步诊断": row["初步诊断"],
            "科室": row["科室"],
            "OCR字符数": str(len(row["病例原文/OCR文本"])),
        }
        for row in rows
    ]
    write_csv(out_summary_csv, summary_rows, SUMMARY_COLUMNS)

    by_file = Counter(row["来源文件"] for row in rows)
    by_diag = Counter(row["Gold诊断_修复"] for row in rows)
    ocr_lengths = [len(row["病例原文/OCR文本"]) for row in rows]
    missing_chief = [row["病例序号"] for row in rows if not row["主诉"]]
    missing_initial = [row["病例序号"] for row in rows if not row["初步诊断"]]

    md_lines = [
        "# 新增DOCX病例处理汇总",
        "",
        f"- 处理病例数：{len(rows)}",
        f"- 处理截图数：{sum(len(case['image_paths']) for case in cases)}",
        f"- OCR字符数：最少 {min(ocr_lengths) if ocr_lengths else 0}，最多 {max(ocr_lengths) if ocr_lengths else 0}，平均 {sum(ocr_lengths) / len(ocr_lengths):.1f}",
        f"- 未抽到主诉：{', '.join(missing_chief) if missing_chief else '0'}",
        f"- 未抽到初步诊断：{', '.join(missing_initial) if missing_initial else '0'}",
        "",
    ]
    if grouping_warnings:
        md_lines.extend(["## 分组告警", ""])
        for warning in grouping_warnings:
            md_lines.append(f"- {warning}")
        md_lines.append("")
    md_lines.extend(["## 按来源文件统计", ""])
    for source, count in sorted(by_file.items()):
        md_lines.append(f"- {source}：{count} 例")
    md_lines.extend(["", "## 诊断分布（Gold诊断_修复）", ""])
    for diag, count in by_diag.most_common():
        md_lines.append(f"- {diag}：{count}")
    md_lines.extend(
        [
            "",
            "## 输出文件",
            "",
            f"- 宽表JSONL：{out_jsonl.relative_to(ROOT)}",
            f"- 宽表CSV：{out_csv.relative_to(ROOT)}",
            f"- 宽表XLSX：{out_xlsx.relative_to(ROOT)}",
            f"- 简表CSV：{out_summary_csv.relative_to(ROOT)}",
            f"- 实验cases：{exp_cases.relative_to(ROOT)}",
            f"- 实验gold原始：{exp_gold.relative_to(ROOT)}",
            f"- 实验gold修复：{exp_gold_repaired.relative_to(ROOT)}",
            "",
            "备注：本批数据由嵌入截图经macOS Vision OCR自动生成，正式实验或论文报告前仍建议人工核对关键诊断和OCR噪声。",
        ]
    )
    out_summary_md.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    print(f"built_cases={len(rows)}")
    print(f"wide_jsonl={out_jsonl}")
    print(f"wide_csv={out_csv}")
    print(f"wide_xlsx={out_xlsx}")
    print(f"summary_md={out_summary_md}")
    print(f"experiment_cases={exp_cases}")
    print(f"experiment_gold_repaired={exp_gold_repaired}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["prepare", "build"])
    parser.add_argument("--docx", nargs="*", type=Path, default=DEFAULT_DOCX)
    args = parser.parse_args()

    if args.command == "prepare":
        prepare(args.docx)
    else:
        build_outputs()


if __name__ == "__main__":
    main()
