#!/usr/bin/env python3
"""Build a Chinese pediatric surgery extension graph from open-access books.

The extension follows the existing GastroMAS three-layer schema:

Evidence -> Mechanism -> Decision

The source books are English, but graph nodes, aliases, descriptions, and
relation evidence are written in Chinese so they align with Chinese hospital
case text. The script does not translate entire books. Instead, it builds
high-value Chinese clinical knowledge blocks for diseases that are currently
under-covered by the GastroMAS graph, while retaining source PDF page metadata.
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pypdf import PdfReader


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REFERENCE_DIR = PROJECT_ROOT / "reference" / "open_access"
DEFAULT_EXTENSION_OUTPUT = PROJECT_ROOT / "kg" / "pediatric_surgery_extension"
DEFAULT_MERGED_OUTPUT = PROJECT_ROOT / "kg" / "local_pediatric_merged"
DEFAULT_CURRENT_KG = PROJECT_ROOT / "kg" / "local"
DEFAULT_RECORDS = PROJECT_ROOT / "data" / "open_access_pediatric_surgery" / "pediatric_surgery_cn_knowledge.jsonl"


def load_base_kg_module():
    module_path = PROJECT_ROOT / "scripts" / "build_three_layer_kg.py"
    spec = importlib.util.spec_from_file_location("base_three_layer_kg", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot import base KG builder from {module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


base_kg = load_base_kg_module()
EntitySpec = base_kg.EntitySpec


@dataclass(frozen=True)
class BookSource:
    filename: str
    title: str
    url: str


@dataclass(frozen=True)
class Profile:
    profile_id: str
    diagnosis: str
    aliases: tuple[str, ...]
    scope: str
    source_terms: tuple[str, ...]
    evidence: tuple[EntitySpec, ...]
    mechanisms: tuple[EntitySpec, ...]
    exams: tuple[EntitySpec, ...]
    management: tuple[EntitySpec, ...]
    triage: tuple[EntitySpec, ...]
    differentials: tuple[EntitySpec, ...] = ()
    summary: str = ""


def spec(
    name: str,
    layer: str,
    node_type: str,
    aliases: tuple[str, ...] = (),
    description: str = "",
    scope: str = "小儿/新生儿消化外科",
    confidence: str = "high",
) -> EntitySpec:
    return EntitySpec(
        name=name,
        layer=layer,
        type=node_type,
        aliases=aliases,
        description=description,
        scope=scope,
        confidence=confidence,
    )


BOOK_SOURCES = [
    BookSource(
        "help_pedsurgeryafricavolume01.pdf",
        "Paediatric Surgery: A Comprehensive Text for Africa, Volume I",
        "https://global-help.org/publications/books/help_pedsurgeryafricavolume01.pdf",
    ),
    BookSource(
        "help_pedsurgeryafricavolume02.pdf",
        "Paediatric Surgery: A Comprehensive Text for Africa, Volume II",
        "https://global-help.org/publications/books/help_pedsurgeryafricavolume02.pdf",
    ),
    BookSource(
        "pediatric_surgery_medicine_hostile_environments.pdf",
        "Pediatric Surgery and Medicine for Hostile Environments",
        "https://archive.org/download/PedsFullBook/PedsFullBook.pdf",
    ),
    BookSource(
        "pediatric_surgery_handbook_lugo_vicente.pdf",
        "Pediatric Surgery Handbook",
        "https://www.pedsurgeryupdate.com/Handbook.pdf",
    ),
    BookSource(
        "open_access_general_surgery_paediatric_conditions.pdf",
        "Open Access Textbook of General Surgery: Paediatric Surgery",
        "https://vula.uct.ac.za/access/content/group/9c29ba04-b1ee-49b9-8c85-9a468b556ce2/Open%20access%20textbook%20of%20general%20surgery/files/7/7.1_PAEDIATRIC_SURGERY_NEONATAL_AND_CONGENITAL_SURGICAL_CONDITIONS.pdf",
    ),
    BookSource(
        "canadian_undergraduate_pediatric_urology_2019.pdf",
        "Canadian Undergraduate Urology Curriculum: Pediatric Urology",
        "https://www.cua.org/sites/default/files/CanUUC/CanUUC-Pediatric%20Urology-2019.pdf",
    ),
    BookSource(
        "abs_pediatric_surgery_curriculum_2025.pdf",
        "American Board of Surgery Pediatric Surgery Entrustable Professional Activities",
        "https://www.absurgery.org/wp-content/uploads/2025/04/psepas_all.pdf",
    ),
]


COMMON_EXAMS = {
    "腹部超声": spec("腹部超声", "Decision", "RecommendedExam", ("超声", "彩超", "B超")),
    "腹部X线": spec("腹部X线", "Decision", "RecommendedExam", ("腹部平片", "立位腹平片", "X线")),
    "上消化道造影": spec("上消化道造影", "Decision", "RecommendedExam", ("消化道造影", "钡餐造影")),
    "钡灌肠/结肠造影": spec("钡灌肠/结肠造影", "Decision", "RecommendedExam", ("钡灌肠", "结肠造影", "水溶性造影")),
    "肛门直肠测压": spec("肛门直肠测压", "Decision", "RecommendedExam", ("直肠测压",)),
    "直肠活检": spec("直肠活检", "Decision", "RecommendedExam", ("吸引活检", "病理活检")),
    "MRCP检查": spec("MRCP检查", "Decision", "RecommendedExam", ("MRCP", "MRI检查", "磁共振胰胆管成像")),
    "肝功能检查": spec("肝功能检查", "Decision", "RecommendedExam", ("肝功能", "胆红素")),
    "血常规检查": spec("血常规检查", "Decision", "RecommendedExam", ("血常规", "WBC", "白细胞")),
    "CRP检查": spec("CRP检查", "Decision", "RecommendedExam", ("CRP", "C反应蛋白")),
    "淀粉酶/脂肪酶检查": spec("淀粉酶/脂肪酶检查", "Decision", "RecommendedExam", ("淀粉酶", "脂肪酶")),
    "放射性核素扫描": spec("放射性核素扫描", "Decision", "RecommendedExam", ("Meckel扫描", "锝扫描", "异位胃黏膜显像")),
    "CT检查": spec("CT检查", "Decision", "RecommendedExam", ("CT", "腹部CT")),
    "内镜检查": spec("内镜检查", "Decision", "RecommendedExam", ("胃镜", "肠镜", "消化内镜")),
    "专科查体": spec("专科查体", "Decision", "RecommendedExam", ("体格检查", "肛诊", "会阴检查")),
}

COMMON_MANAGEMENT = {
    "急诊处理": spec("急诊处理", "Decision", "Management", ("急诊", "急诊就诊")),
    "住院观察": spec("住院观察", "Decision", "Management", ("住院", "收入院")),
    "手术治疗": spec("手术治疗", "Decision", "Management", ("手术", "手术探查", "择期手术")),
    "急诊手术评估": spec("急诊手术评估", "Decision", "Management", ("急诊手术", "急诊外科评估")),
    "抗感染治疗": spec("抗感染治疗", "Decision", "Management", ("抗生素", "抗菌治疗")),
    "补液及纠正电解质": spec("补液及纠正电解质", "Decision", "Management", ("补液", "纠正脱水", "纠正电解质紊乱")),
    "胃肠减压": spec("胃肠减压", "Decision", "Management", ("禁食胃肠减压", "鼻胃管减压")),
    "灌肠复位": spec("灌肠复位", "Decision", "Management", ("空气灌肠", "水压灌肠", "非手术复位")),
    "造口处理": spec("造口处理", "Decision", "Management", ("肠造口护理", "回肠造口护理", "造瘘")),
    "Kasai手术/术后随访": spec("Kasai手术/术后随访", "Decision", "Management", ("葛西手术", "Kasai术后", "肝门空肠吻合术")),
    "肝移植评估": spec("肝移植评估", "Decision", "Management", ("肝移植", "移植随访")),
    "转诊处理": spec("转诊处理", "Decision", "Management", ("转诊", "转专科")),
}

COMMON_TRIAGE = {
    "儿外科": spec("儿外科", "Decision", "TriageDepartment", ("小儿外科", "儿童外科")),
    "新生儿外科": spec("新生儿外科", "Decision", "TriageDepartment", ("新生儿外科病房",)),
    "小儿普外科": spec("小儿普外科", "Decision", "TriageDepartment", ("儿童普外科", "普外科")),
    "小儿肝胆外科": spec("小儿肝胆外科", "Decision", "TriageDepartment", ("儿童肝胆外科", "肝胆外科")),
    "小儿泌尿外科": spec("小儿泌尿外科", "Decision", "TriageDepartment", ("儿童泌尿外科", "泌尿外科")),
    "急诊": spec("急诊", "Decision", "TriageDepartment", ("急诊科",)),
    "耳鼻喉/头颈外科": spec("耳鼻喉/头颈外科", "Decision", "TriageDepartment", ("耳鼻喉科", "头颈外科")),
    "小儿肛肠外科": spec("小儿肛肠外科", "Decision", "TriageDepartment", ("肛肠外科", "肛肠科")),
    "皮肤/感染科": spec("皮肤/感染科", "Decision", "TriageDepartment", ("皮肤科", "感染科")),
}


MECH = {
    "腹股沟疝/腹壁缺损状态": spec("腹股沟疝/腹壁缺损状态", "Mechanism", "HerniaState", ("疝囊突出", "腹壁缺损")),
    "嵌顿/绞窄风险": spec("嵌顿/绞窄风险", "Mechanism", "StrangulationRisk", ("嵌顿", "绞窄", "缺血坏死风险")),
    "先天性肛门直肠畸形状态": spec("先天性肛门直肠畸形状态", "Mechanism", "AnorectalMalformationState", ("肛门直肠畸形", "无肛")),
    "新生儿低位肠梗阻风险": spec("新生儿低位肠梗阻风险", "Mechanism", "DistalObstructionRisk", ("低位肠梗阻", "不排胎便")),
    "先天性肠神经节缺如状态": spec("先天性肠神经节缺如状态", "Mechanism", "AganglionosisState", ("神经节细胞缺如", "肠神经发育异常")),
    "机械性肠梗阻状态": spec("机械性肠梗阻状态", "Mechanism", "MechanicalObstructionState", ("肠梗阻", "肠管梗阻")),
    "肠缺血/坏死风险": spec("肠缺血/坏死风险", "Mechanism", "BowelIschemiaRisk", ("肠缺血", "肠坏死", "肠穿孔风险")),
    "胃出口梗阻状态": spec("胃出口梗阻状态", "Mechanism", "GastricOutletObstructionState", ("幽门梗阻", "胃排空障碍")),
    "胆汁淤积/胆道梗阻状态": spec("胆汁淤积/胆道梗阻状态", "Mechanism", "BiliaryObstructionState", ("胆汁淤积", "胆道梗阻", "梗阻性黄疸")),
    "胆道扩张/胰胆管合流异常状态": spec("胆道扩张/胰胆管合流异常状态", "Mechanism", "BiliaryDilatationState", ("胆总管扩张", "胰胆管合流异常")),
    "异位胃黏膜相关出血风险": spec("异位胃黏膜相关出血风险", "Mechanism", "EctopicMucosaBleedingRisk", ("异位胃黏膜", "无痛性消化道出血")),
    "先天性消化道重复畸形状态": spec("先天性消化道重复畸形状态", "Mechanism", "DuplicationState", ("肠重复畸形", "囊性重复")),
    "胰腺外伤/胰管损伤状态": spec("胰腺外伤/胰管损伤状态", "Mechanism", "PancreaticTraumaState", ("胰腺损伤", "胰管损伤")),
    "食管狭窄/吞咽通道梗阻状态": spec("食管狭窄/吞咽通道梗阻状态", "Mechanism", "EsophagealStrictureState", ("食管狭窄", "吞咽通道梗阻")),
    "术后造口/术后随访状态": spec("术后造口/术后随访状态", "Mechanism", "PostoperativeFollowupState", ("造口状态", "术后随访")),
    "小儿泌尿生殖外科范围状态": spec("小儿泌尿生殖外科范围状态", "Mechanism", "OutOfScopeState", ("隐睾", "包茎"), scope="非消化科/小儿泌尿外科"),
    "头颈体表包块/瘘管状态": spec("头颈体表包块/瘘管状态", "Mechanism", "OutOfScopeState", ("头皮肿物", "颈部肿物", "鳃裂瘘管"), scope="非消化科/头颈外科"),
    "体表软组织感染/脓肿状态": spec("体表软组织感染/脓肿状态", "Mechanism", "SoftTissueInfectionState", ("体表感染", "软组织感染", "皮下脓肿"), scope="小儿普外/皮肤感染"),
    "体表良性肿物/脉管畸形状态": spec("体表良性肿物/脉管畸形状态", "Mechanism", "SuperficialMassState", ("体表肿物", "脉管畸形", "淋巴管瘤"), scope="小儿普外/体表肿物"),
    "肛瘘/肛周慢性瘘管状态": spec("肛瘘/肛周慢性瘘管状态", "Mechanism", "AnalFistulaState", ("肛瘘", "肛周瘘管"), scope="小儿肛肠外科"),
    "门静脉侧支循环/门脉高压状态": spec("门静脉侧支循环/门脉高压状态", "Mechanism", "PortalHypertensionState", ("门静脉海绵样变", "门脉高压", "侧支循环"), scope="小儿肝胆外科"),
}


PROFILES = [
    Profile(
        "inguinal_hernia",
        "腹股沟斜疝",
        ("腹股沟疝", "斜疝", "右侧单侧腹股沟斜疝", "左侧单侧腹股沟斜疝", "双侧腹股沟斜疝", "复发性腹股沟斜疝"),
        "儿外科/小儿普外科",
        ("inguinal hernia", "indirect hernia", "incarcerated hernia", "hydrocele"),
        (
            spec("腹股沟肿块", "Evidence", "Symptom", ("腹股沟包块", "腹股沟区肿物", "腹股沟可复性包块")),
            spec("阴囊肿大", "Evidence", "Symptom", ("阴囊包块", "阴囊肿物")),
            spec("哭闹或站立后肿块突出", "Evidence", "Course", ("活动后突出", "哭闹后突出", "可复性肿块")),
            spec("嵌顿表现", "Evidence", "Symptom", ("不能回纳", "局部疼痛", "呕吐伴腹股沟包块")),
        ),
        (MECH["腹股沟疝/腹壁缺损状态"], MECH["嵌顿/绞窄风险"]),
        (COMMON_EXAMS["腹部超声"], COMMON_EXAMS["专科查体"]),
        (COMMON_MANAGEMENT["手术治疗"], COMMON_MANAGEMENT["急诊手术评估"]),
        (COMMON_TRIAGE["儿外科"], COMMON_TRIAGE["小儿普外科"], COMMON_TRIAGE["急诊"]),
        summary="腹股沟区可复性肿块或阴囊肿大提示腹股沟疝；不能回纳、疼痛、呕吐时需警惕嵌顿或绞窄，需儿外科评估。",
    ),
    Profile(
        "umbilical_hernia",
        "脐疝",
        ("小儿脐疝", "脐部疝", "腹壁疝"),
        "儿外科/小儿普外科",
        ("umbilical hernia", "abdominal wall hernia"),
        (
            spec("脐部肿物", "Evidence", "Symptom", ("脐部包块", "脐部膨出")),
            spec("哭闹后脐部突出", "Evidence", "Course", ("哭闹时脐部膨出",)),
        ),
        (MECH["腹股沟疝/腹壁缺损状态"], MECH["嵌顿/绞窄风险"]),
        (COMMON_EXAMS["专科查体"], COMMON_EXAMS["腹部超声"]),
        (COMMON_MANAGEMENT["住院观察"], COMMON_MANAGEMENT["手术治疗"]),
        (COMMON_TRIAGE["儿外科"], COMMON_TRIAGE["小儿普外科"]),
        summary="脐部膨出多与腹壁缺损相关，多数可观察；较大缺损、嵌顿或持续不愈需小儿外科处理。",
    ),
    Profile(
        "incisional_hernia",
        "腹壁切口疝",
        ("切口疝", "腹壁疝"),
        "儿外科/小儿普外科",
        ("incisional hernia", "ventral hernia"),
        (
            spec("腹部手术后切口膨出", "Evidence", "History", ("切口处肿物", "术后腹壁膨出")),
            spec("手术史", "Evidence", "History", ("既往手术", "行手术治疗")),
        ),
        (MECH["腹股沟疝/腹壁缺损状态"], MECH["嵌顿/绞窄风险"]),
        (COMMON_EXAMS["腹部超声"], COMMON_EXAMS["CT检查"]),
        (COMMON_MANAGEMENT["手术治疗"], COMMON_MANAGEMENT["住院观察"]),
        (COMMON_TRIAGE["儿外科"], COMMON_TRIAGE["小儿普外科"]),
        summary="既往腹部手术后切口区域膨出提示腹壁切口疝，需评估缺损大小、嵌顿风险及修补时机。",
    ),
    Profile(
        "anorectal_malformation",
        "肛门闭锁",
        ("无肛", "先天性肛门闭锁", "肛门直肠畸形", "先天性肛门闭锁伴直肠前庭瘘", "直肠前庭瘘"),
        "新生儿外科/小儿普外科",
        ("imperforate anus", "anorectal malformation", "rectovestibular fistula"),
        (
            spec("会阴无正常肛门开口", "Evidence", "PhysicalFinding", ("无肛门开口", "未见肛门", "肛门闭锁外观")),
            spec("出生后不排胎便", "Evidence", "Symptom", ("未排胎便", "胎便排出延迟")),
            spec("会阴瘘口排便", "Evidence", "PhysicalFinding", ("前庭瘘", "直肠前庭瘘", "瘘口排便")),
            spec("新生儿腹胀", "Evidence", "Symptom", ("出生后腹胀", "新生儿腹胀")),
        ),
        (MECH["先天性肛门直肠畸形状态"], MECH["新生儿低位肠梗阻风险"]),
        (COMMON_EXAMS["专科查体"], COMMON_EXAMS["腹部X线"], COMMON_EXAMS["腹部超声"]),
        (COMMON_MANAGEMENT["急诊手术评估"], COMMON_MANAGEMENT["手术治疗"], COMMON_MANAGEMENT["造口处理"]),
        (COMMON_TRIAGE["新生儿外科"], COMMON_TRIAGE["儿外科"], COMMON_TRIAGE["急诊"]),
        summary="无正常肛门开口、出生后不排胎便或会阴瘘口排便提示肛门直肠畸形，应转新生儿外科评估分型及手术路径。",
    ),
    Profile(
        "hirschsprung",
        "先天性巨结肠",
        ("巨结肠", "Hirschsprung病", "先天性无神经节细胞症"),
        "新生儿外科/小儿普外科",
        ("Hirschsprung", "aganglionosis", "megacolon"),
        (
            spec("胎便排出延迟", "Evidence", "Symptom", ("出生后24-48小时未排胎便", "胎便延迟")),
            spec("顽固性便秘", "Evidence", "Symptom", ("长期便秘", "排便困难")),
            spec("腹胀", "Evidence", "Symptom", ("腹部膨隆", "肠胀气")),
            spec("呕吐", "Evidence", "Symptom", ("反复呕吐",)),
        ),
        (MECH["先天性肠神经节缺如状态"], MECH["新生儿低位肠梗阻风险"]),
        (COMMON_EXAMS["钡灌肠/结肠造影"], COMMON_EXAMS["肛门直肠测压"], COMMON_EXAMS["直肠活检"]),
        (COMMON_MANAGEMENT["手术治疗"], COMMON_MANAGEMENT["补液及纠正电解质"]),
        (COMMON_TRIAGE["新生儿外科"], COMMON_TRIAGE["儿外科"]),
        summary="胎便排出延迟、顽固性便秘和腹胀提示先天性巨结肠，直肠活检是关键确认手段。",
    ),
    Profile(
        "intestinal_atresia",
        "肠闭锁",
        ("小肠闭锁", "十二指肠闭锁", "空肠闭锁", "回肠闭锁", "低位肠梗阻", "低位肠梗阻（肠闭锁？）"),
        "新生儿外科/小儿普外科",
        ("intestinal atresia", "duodenal atresia", "jejunoileal atresia", "bowel obstruction"),
        (
            spec("胆汁性呕吐", "Evidence", "Symptom", ("绿色呕吐", "呕吐胆汁样物")),
            spec("新生儿腹胀", "Evidence", "Symptom", ("出生后腹胀", "腹胀明显")),
            spec("出生后不排胎便", "Evidence", "Symptom", ("未排胎便", "胎便排出延迟")),
            spec("腹部X线肠管扩张", "Evidence", "ExamFinding", ("肠管扩张", "气液平面", "双泡征")),
        ),
        (MECH["机械性肠梗阻状态"], MECH["新生儿低位肠梗阻风险"], MECH["肠缺血/坏死风险"]),
        (COMMON_EXAMS["腹部X线"], COMMON_EXAMS["腹部超声"], COMMON_EXAMS["上消化道造影"]),
        (COMMON_MANAGEMENT["胃肠减压"], COMMON_MANAGEMENT["急诊手术评估"], COMMON_MANAGEMENT["手术治疗"]),
        (COMMON_TRIAGE["新生儿外科"], COMMON_TRIAGE["急诊"], COMMON_TRIAGE["儿外科"]),
        summary="新生儿胆汁性呕吐、腹胀、不排胎便和腹部X线肠管扩张提示肠闭锁或其他机械性肠梗阻。",
    ),
    Profile(
        "malrotation_volvulus",
        "肠旋转不良/肠扭转",
        ("肠旋转不良", "中肠扭转", "肠扭转", "2.肠扭转", "3.肠梗阻"),
        "新生儿外科/小儿普外科",
        ("malrotation", "midgut volvulus", "volvulus"),
        (
            spec("突发胆汁性呕吐", "Evidence", "Symptom", ("急性胆汁性呕吐", "绿色呕吐")),
            spec("急性腹胀", "Evidence", "Symptom", ("腹胀加重",)),
            spec("休克或精神反应差", "Evidence", "Symptom", ("精神差", "循环不稳", "休克")),
            spec("血便", "Evidence", "Symptom", ("便血", "果酱样便")),
        ),
        (MECH["机械性肠梗阻状态"], MECH["肠缺血/坏死风险"]),
        (COMMON_EXAMS["腹部X线"], COMMON_EXAMS["上消化道造影"], COMMON_EXAMS["腹部超声"]),
        (COMMON_MANAGEMENT["胃肠减压"], COMMON_MANAGEMENT["急诊手术评估"], COMMON_MANAGEMENT["补液及纠正电解质"]),
        (COMMON_TRIAGE["急诊"], COMMON_TRIAGE["新生儿外科"], COMMON_TRIAGE["儿外科"]),
        summary="新生儿或婴儿突发胆汁性呕吐需高度警惕肠旋转不良伴中肠扭转，存在肠缺血坏死风险。",
    ),
    Profile(
        "intussusception",
        "肠套叠",
        ("小儿肠套叠", "回结型肠套叠"),
        "儿外科/小儿普外科",
        ("intussusception", "air enema", "currant jelly stool"),
        (
            spec("阵发性腹痛或哭闹", "Evidence", "Symptom", ("阵发性哭闹", "间歇性腹痛")),
            spec("呕吐", "Evidence", "Symptom", ("反复呕吐",)),
            spec("果酱样便", "Evidence", "Symptom", ("血便", "黏液血便")),
            spec("腹部包块", "Evidence", "PhysicalFinding", ("腹部肿块", "腊肠样包块")),
            spec("超声靶征", "Evidence", "ExamFinding", ("同心圆征", "靶征")),
        ),
        (MECH["机械性肠梗阻状态"], MECH["肠缺血/坏死风险"]),
        (COMMON_EXAMS["腹部超声"], COMMON_EXAMS["腹部X线"]),
        (COMMON_MANAGEMENT["灌肠复位"], COMMON_MANAGEMENT["急诊手术评估"], COMMON_MANAGEMENT["补液及纠正电解质"]),
        (COMMON_TRIAGE["儿外科"], COMMON_TRIAGE["急诊"]),
        summary="阵发性哭闹、呕吐、果酱样便、腹部包块或超声靶征支持肠套叠，首选超声评估并考虑灌肠复位。",
    ),
    Profile(
        "pyloric_stenosis",
        "先天性肥厚性幽门狭窄",
        ("幽门狭窄", "先天性肥大性幽门狭窄", "肥厚性幽门狭窄"),
        "新生儿外科/小儿普外科",
        ("hypertrophic pyloric stenosis", "pyloric stenosis", "projectile vomiting"),
        (
            spec("喷射性非胆汁性呕吐", "Evidence", "Symptom", ("喷射性呕吐", "非胆汁性呕吐")),
            spec("进食后呕吐", "Evidence", "Course", ("吃奶后呕吐", "喂养后呕吐")),
            spec("上腹橄榄样包块", "Evidence", "PhysicalFinding", ("橄榄样肿块", "幽门肿块")),
            spec("低氯低钾性碱中毒", "Evidence", "LabFinding", ("低氯", "低钾", "代谢性碱中毒")),
        ),
        (MECH["胃出口梗阻状态"],),
        (COMMON_EXAMS["腹部超声"],),
        (COMMON_MANAGEMENT["补液及纠正电解质"], COMMON_MANAGEMENT["手术治疗"]),
        (COMMON_TRIAGE["新生儿外科"], COMMON_TRIAGE["儿外科"]),
        summary="婴儿进行性喷射性非胆汁性呕吐提示幽门狭窄，应先纠正脱水电解质紊乱，再行幽门肌切开评估。",
    ),
    Profile(
        "biliary_atresia",
        "胆道闭锁",
        ("胆管闭锁", "胆管闭锁（囊肿型胆管闭锁）", "囊肿型胆道闭锁", "Kasai术后"),
        "小儿肝胆外科/新生儿外科",
        ("biliary atresia", "Kasai", "portoenterostomy", "cholestasis"),
        (
            spec("持续性黄疸", "Evidence", "Symptom", ("新生儿黄疸不退", "黄疸持续")),
            spec("陶土色大便", "Evidence", "Symptom", ("白陶土样便", "大便颜色变浅")),
            spec("深色尿", "Evidence", "Symptom", ("尿黄", "浓茶色尿")),
            spec("直接胆红素升高", "Evidence", "LabFinding", ("结合胆红素升高", "胆红素升高")),
            spec("肝大", "Evidence", "PhysicalFinding", ("肝脏肿大",)),
        ),
        (MECH["胆汁淤积/胆道梗阻状态"],),
        (COMMON_EXAMS["肝功能检查"], COMMON_EXAMS["腹部超声"], COMMON_EXAMS["MRCP检查"]),
        (COMMON_MANAGEMENT["Kasai手术/术后随访"], COMMON_MANAGEMENT["肝移植评估"]),
        (COMMON_TRIAGE["小儿肝胆外科"], COMMON_TRIAGE["新生儿外科"]),
        summary="持续性新生儿黄疸、陶土色大便、深色尿和直接胆红素升高提示胆道闭锁，应尽早小儿肝胆外科评估。",
    ),
    Profile(
        "choledochal_cyst",
        "胆总管囊肿",
        ("先天性胆管扩张症", "胆总管扩张", "choledochal cyst"),
        "小儿肝胆外科/小儿普外科",
        ("choledochal cyst", "bile duct cyst", "pancreaticobiliary maljunction"),
        (
            spec("右上腹痛", "Evidence", "Symptom", ("上腹痛", "腹痛")),
            spec("黄疸", "Evidence", "Symptom", ("皮肤巩膜黄染", "眼黄")),
            spec("腹部包块", "Evidence", "PhysicalFinding", ("右上腹包块", "腹部肿块")),
            spec("胆管扩张", "Evidence", "ExamFinding", ("胆总管扩张", "囊性扩张")),
        ),
        (MECH["胆道扩张/胰胆管合流异常状态"], MECH["胆汁淤积/胆道梗阻状态"]),
        (COMMON_EXAMS["腹部超声"], COMMON_EXAMS["MRCP检查"], COMMON_EXAMS["肝功能检查"]),
        (COMMON_MANAGEMENT["手术治疗"], COMMON_MANAGEMENT["抗感染治疗"]),
        (COMMON_TRIAGE["小儿肝胆外科"], COMMON_TRIAGE["儿外科"]),
        summary="腹痛、黄疸、腹部包块和影像胆管囊性扩张支持胆总管囊肿，需MRCP分型并行小儿肝胆外科处理。",
    ),
    Profile(
        "meckel",
        "麦克尔憩室",
        ("Meckel憩室", "回肠憩室"),
        "儿外科/小儿普外科",
        ("Meckel", "Meckel's diverticulum", "ectopic gastric mucosa"),
        (
            spec("无痛性便血", "Evidence", "Symptom", ("无痛性消化道出血", "便血")),
            spec("反复腹痛", "Evidence", "Symptom", ("腹痛", "阵发性腹痛")),
            spec("小肠梗阻表现", "Evidence", "Symptom", ("腹胀呕吐", "肠梗阻")),
            spec("异位胃黏膜显像阳性", "Evidence", "ExamFinding", ("Meckel扫描阳性", "锝扫描阳性")),
        ),
        (MECH["异位胃黏膜相关出血风险"], MECH["机械性肠梗阻状态"]),
        (COMMON_EXAMS["放射性核素扫描"], COMMON_EXAMS["腹部超声"], COMMON_EXAMS["CT检查"]),
        (COMMON_MANAGEMENT["手术治疗"], COMMON_MANAGEMENT["住院观察"]),
        (COMMON_TRIAGE["儿外科"], COMMON_TRIAGE["小儿普外科"]),
        summary="儿童无痛性便血或不明原因小肠梗阻需考虑麦克尔憩室，异位胃黏膜显像有助诊断。",
    ),
    Profile(
        "intestinal_duplication",
        "肠重复畸形",
        ("消化道重复畸形", "肠重复", "腹腔囊肿"),
        "儿外科/小儿普外科",
        ("intestinal duplication", "enteric duplication", "duplication cyst"),
        (
            spec("腹部囊性包块", "Evidence", "ExamFinding", ("腹腔囊肿", "囊性肿物", "腹部囊肿")),
            spec("反复腹痛", "Evidence", "Symptom", ("腹痛", "阵发性腹痛")),
            spec("肠梗阻表现", "Evidence", "Symptom", ("腹胀呕吐", "肠梗阻")),
            spec("便血", "Evidence", "Symptom", ("血便",)),
        ),
        (MECH["先天性消化道重复畸形状态"], MECH["机械性肠梗阻状态"]),
        (COMMON_EXAMS["腹部超声"], COMMON_EXAMS["CT检查"]),
        (COMMON_MANAGEMENT["手术治疗"],),
        (COMMON_TRIAGE["儿外科"], COMMON_TRIAGE["小儿普外科"]),
        summary="腹部囊性包块伴腹痛、梗阻或出血提示肠重复畸形，通常需影像评估和手术处理。",
    ),
    Profile(
        "pancreatic_trauma",
        "胰腺损伤",
        ("胰腺外伤", "胰管损伤"),
        "儿外科/小儿普外科",
        ("pancreatic injury", "pancreatic trauma", "pancreatic duct injury"),
        (
            spec("腹部外伤史", "Evidence", "History", ("外伤史", "腹部撞击", "车祸伤")),
            spec("上腹痛", "Evidence", "Symptom", ("腹痛", "上腹部疼痛")),
            spec("淀粉酶升高", "Evidence", "LabFinding", ("血淀粉酶升高", "淀粉酶")),
            spec("胰腺挫裂伤影像", "Evidence", "ExamFinding", ("胰腺损伤", "胰腺断裂", "胰管损伤")),
        ),
        (MECH["胰腺外伤/胰管损伤状态"],),
        (COMMON_EXAMS["淀粉酶/脂肪酶检查"], COMMON_EXAMS["CT检查"], COMMON_EXAMS["MRCP检查"]),
        (COMMON_MANAGEMENT["住院观察"], COMMON_MANAGEMENT["急诊手术评估"]),
        (COMMON_TRIAGE["儿外科"], COMMON_TRIAGE["急诊"]),
        summary="腹部外伤后上腹痛、淀粉酶升高或影像提示胰腺断裂需考虑胰腺损伤，重点评估胰管受损。",
    ),
    Profile(
        "esophageal_stricture",
        "食管狭窄",
        ("食管下段狭窄", "先天性食管狭窄", "食管瘢痕狭窄"),
        "儿外科/消化外科",
        ("esophageal stricture", "congenital esophageal stenosis", "dysphagia"),
        (
            spec("吞咽困难", "Evidence", "Symptom", ("进食困难", "哽噎感")),
            spec("反复呕吐或反流", "Evidence", "Symptom", ("呕吐", "反流")),
            spec("食管造影狭窄", "Evidence", "ExamFinding", ("食管下段狭窄", "造影狭窄")),
        ),
        (MECH["食管狭窄/吞咽通道梗阻状态"],),
        (COMMON_EXAMS["上消化道造影"], COMMON_EXAMS["内镜检查"]),
        (COMMON_MANAGEMENT["手术治疗"], COMMON_MANAGEMENT["住院观察"]),
        (COMMON_TRIAGE["儿外科"], COMMON_TRIAGE["小儿普外科"]),
        summary="吞咽困难、反复呕吐和造影提示狭窄支持食管狭窄，应行造影/内镜评估并决定扩张或手术。",
    ),
    Profile(
        "stoma_status",
        "回肠造口状态",
        ("肠造口状态", "回肠造口", "造口术后"),
        "儿外科/小儿普外科",
        ("ileostomy", "stoma", "postoperative follow-up"),
        (
            spec("既往肠造口手术史", "Evidence", "History", ("回肠造口术后", "肠造口术后", "造瘘术后")),
            spec("造口排便改变", "Evidence", "Symptom", ("造口排出异常", "造口护理问题")),
        ),
        (MECH["术后造口/术后随访状态"],),
        (COMMON_EXAMS["专科查体"], COMMON_EXAMS["腹部超声"]),
        (COMMON_MANAGEMENT["造口处理"], COMMON_MANAGEMENT["住院观察"]),
        (COMMON_TRIAGE["儿外科"], COMMON_TRIAGE["小儿普外科"]),
        summary="既往回肠造口或造瘘术后病例应识别为术后随访/造口管理状态，避免误判为新的成人消化内科疾病。",
    ),
    Profile(
        "post_kasai_liver_transplant",
        "肝移植状态",
        ("肝移植术后", "Kasai术后随诊", "手术后随诊检查（葛西术后）"),
        "小儿肝胆外科",
        ("liver transplant", "Kasai follow-up", "biliary atresia follow-up"),
        (
            spec("Kasai术后史", "Evidence", "History", ("葛西术后", "Kasai术后", "肝门空肠吻合术后")),
            spec("肝移植术后史", "Evidence", "History", ("肝移植术后", "移植术后")),
            spec("黄疸或胆管炎复发", "Evidence", "Symptom", ("黄疸", "发热黄疸", "胆管炎")),
        ),
        (MECH["术后造口/术后随访状态"], MECH["胆汁淤积/胆道梗阻状态"]),
        (COMMON_EXAMS["肝功能检查"], COMMON_EXAMS["腹部超声"], COMMON_EXAMS["MRCP检查"]),
        (COMMON_MANAGEMENT["Kasai手术/术后随访"], COMMON_MANAGEMENT["肝移植评估"], COMMON_MANAGEMENT["抗感染治疗"]),
        (COMMON_TRIAGE["小儿肝胆外科"],),
        summary="Kasai术后或肝移植术后需归入小儿肝胆外科随访状态，重点监测肝功能、胆管炎和移植相关问题。",
    ),
    Profile(
        "functional_constipation",
        "便秘",
        ("功能性便秘", "排便困难", "大便干结"),
        "儿外科/消化科",
        ("constipation", "functional constipation"),
        (
            spec("排便困难", "Evidence", "Symptom", ("便秘", "大便干结", "排便费力")),
            spec("腹胀", "Evidence", "Symptom", ("腹部膨隆",)),
            spec("无器质性梗阻证据", "Evidence", "NegativeSymptom", ("无肠梗阻", "无明显器质性病变")),
        ),
        (MECH["机械性肠梗阻状态"],),
        (COMMON_EXAMS["专科查体"], COMMON_EXAMS["钡灌肠/结肠造影"]),
        (COMMON_MANAGEMENT["住院观察"],),
        (COMMON_TRIAGE["儿外科"], COMMON_TRIAGE["小儿普外科"]),
        summary="便秘本身可以是症状或诊断；若长期顽固、胎便延迟或腹胀明显，需要排除巨结肠和机械性梗阻。",
    ),
    Profile(
        "cryptorchidism",
        "隐睾",
        ("右侧隐睾", "左侧隐睾", "双侧隐睾", "睾丸未降"),
        "非消化科/小儿泌尿外科",
        ("cryptorchidism", "undescended testis"),
        (
            spec("阴囊空虚", "Evidence", "PhysicalFinding", ("阴囊内未触及睾丸", "睾丸未触及")),
            spec("腹股沟区可触及睾丸", "Evidence", "PhysicalFinding", ("腹股沟睾丸", "隐睾")),
        ),
        (MECH["小儿泌尿生殖外科范围状态"],),
        (COMMON_EXAMS["腹部超声"], COMMON_EXAMS["专科查体"]),
        (COMMON_MANAGEMENT["转诊处理"], COMMON_MANAGEMENT["手术治疗"]),
        (COMMON_TRIAGE["小儿泌尿外科"],),
        summary="阴囊空虚或睾丸未降属于小儿泌尿外科范围，应转诊而非按消化系统疾病推理。",
    ),
    Profile(
        "phimosis",
        "包茎/包皮过长",
        ("包茎", "包皮过长"),
        "非消化科/小儿泌尿外科",
        ("phimosis", "prepuce", "foreskin"),
        (
            spec("包皮口狭窄", "Evidence", "PhysicalFinding", ("包茎", "包皮不能上翻")),
            spec("包皮过长", "Evidence", "PhysicalFinding", ("包皮覆盖龟头",)),
        ),
        (MECH["小儿泌尿生殖外科范围状态"],),
        (COMMON_EXAMS["专科查体"],),
        (COMMON_MANAGEMENT["转诊处理"],),
        (COMMON_TRIAGE["小儿泌尿外科"],),
        summary="包茎和包皮过长属于小儿泌尿外科范围，应作为转诊/排除节点处理。",
    ),
    Profile(
        "branchial_head_neck",
        "鳃裂瘘管伴感染",
        ("先天性鳃裂瘘管伴感染", "鳃裂瘘", "颈部瘘管", "头皮肿物", "左侧颈部局部肿物", "左侧颈淋巴结肿大"),
        "非消化科/耳鼻喉头颈外科",
        ("branchial cleft", "neck mass", "scalp mass", "lymphadenitis"),
        (
            spec("颈部肿物", "Evidence", "Symptom", ("颈部包块", "颈部局部肿物", "颈淋巴结肿大")),
            spec("头皮肿物", "Evidence", "Symptom", ("头皮包块", "头皮脓肿")),
            spec("局部红肿热痛", "Evidence", "Symptom", ("红肿热痛", "局部感染")),
        ),
        (MECH["头颈体表包块/瘘管状态"],),
        (COMMON_EXAMS["专科查体"], COMMON_EXAMS["腹部超声"]),
        (COMMON_MANAGEMENT["抗感染治疗"], COMMON_MANAGEMENT["转诊处理"]),
        (COMMON_TRIAGE["耳鼻喉/头颈外科"], COMMON_TRIAGE["儿外科"]),
        summary="头皮、颈部包块或鳃裂瘘管感染不属于消化外科核心推理路径，应作为转诊/排除节点。",
    ),
    Profile(
        "right_inguinal_hernia",
        "右侧单侧腹股沟斜疝",
        ("右侧腹股沟斜疝", "右腹股沟斜疝", "右侧腹股沟疝", "右侧单侧腹股沟斜"),
        "儿外科/小儿普外科",
        ("right inguinal hernia", "inguinal hernia"),
        (
            spec("右侧腹股沟肿块", "Evidence", "Symptom", ("右腹股沟肿物", "右侧腹股沟区肿物", "右侧阴囊肿物")),
            spec("哭闹或站立后肿块突出", "Evidence", "Course", ("活动后突出", "哭闹后突出", "可复性肿块")),
            spec("嵌顿表现", "Evidence", "Symptom", ("不能回纳", "嵌顿", "局部疼痛")),
        ),
        (MECH["腹股沟疝/腹壁缺损状态"], MECH["嵌顿/绞窄风险"]),
        (COMMON_EXAMS["专科查体"], COMMON_EXAMS["腹部超声"]),
        (COMMON_MANAGEMENT["手术治疗"], COMMON_MANAGEMENT["急诊手术评估"]),
        (COMMON_TRIAGE["儿外科"], COMMON_TRIAGE["小儿普外科"], COMMON_TRIAGE["急诊"]),
        summary="病例明确右侧腹股沟或右侧阴囊可复性肿物时，应输出右侧单侧腹股沟斜疝，侧别是手术路径的重要信息。",
    ),
    Profile(
        "left_inguinal_hernia",
        "左侧单侧腹股沟斜疝",
        ("左侧腹股沟斜疝", "左腹股沟斜疝", "左侧腹股沟疝"),
        "儿外科/小儿普外科",
        ("left inguinal hernia", "inguinal hernia"),
        (
            spec("左侧腹股沟肿块", "Evidence", "Symptom", ("左腹股沟肿物", "左侧腹股沟区肿物", "左侧阴囊肿物")),
            spec("哭闹或站立后肿块突出", "Evidence", "Course", ("活动后突出", "哭闹后突出", "可复性肿块")),
        ),
        (MECH["腹股沟疝/腹壁缺损状态"], MECH["嵌顿/绞窄风险"]),
        (COMMON_EXAMS["专科查体"], COMMON_EXAMS["腹部超声"]),
        (COMMON_MANAGEMENT["手术治疗"], COMMON_MANAGEMENT["急诊手术评估"]),
        (COMMON_TRIAGE["儿外科"], COMMON_TRIAGE["小儿普外科"]),
        summary="病例明确左侧腹股沟可复性肿物时，应输出左侧单侧腹股沟斜疝，避免只输出泛化的腹股沟斜疝。",
    ),
    Profile(
        "bilateral_inguinal_hernia",
        "双侧腹股沟斜疝",
        ("双侧腹股沟疝", "双侧斜疝"),
        "儿外科/小儿普外科",
        ("bilateral inguinal hernia", "inguinal hernia"),
        (
            spec("双侧腹股沟肿块", "Evidence", "Symptom", ("双侧腹股沟区肿物", "双侧阴囊肿物")),
            spec("哭闹或站立后肿块突出", "Evidence", "Course", ("活动后突出", "哭闹后突出")),
        ),
        (MECH["腹股沟疝/腹壁缺损状态"], MECH["嵌顿/绞窄风险"]),
        (COMMON_EXAMS["专科查体"], COMMON_EXAMS["腹部超声"]),
        (COMMON_MANAGEMENT["手术治疗"],),
        (COMMON_TRIAGE["儿外科"], COMMON_TRIAGE["小儿普外科"]),
        summary="双侧腹股沟区肿物或双侧阴囊肿物提示双侧腹股沟斜疝，双侧信息应保留在最终诊断中。",
    ),
    Profile(
        "right_recurrent_inguinal_hernia",
        "右侧复发性腹股沟斜疝",
        ("右侧复发腹股沟疝", "复发性右腹股沟斜疝"),
        "儿外科/小儿普外科",
        ("recurrent inguinal hernia", "inguinal hernia"),
        (
            spec("右侧腹股沟肿块", "Evidence", "Symptom", ("右腹股沟肿物", "右侧腹股沟区肿物")),
            spec("腹股沟疝术后复发史", "Evidence", "History", ("疝术后复发", "复发性腹股沟疝")),
        ),
        (MECH["腹股沟疝/腹壁缺损状态"], MECH["嵌顿/绞窄风险"]),
        (COMMON_EXAMS["专科查体"], COMMON_EXAMS["腹部超声"]),
        (COMMON_MANAGEMENT["手术治疗"],),
        (COMMON_TRIAGE["儿外科"], COMMON_TRIAGE["小儿普外科"]),
        summary="既往腹股沟疝治疗后同侧再次出现可复性肿物时，应输出复发性腹股沟斜疝并保留侧别。",
    ),
    Profile(
        "right_cryptorchidism",
        "右侧隐睾",
        ("右侧睾丸未降", "右隐睾"),
        "非消化科/小儿泌尿外科",
        ("right cryptorchidism", "undescended testis"),
        (
            spec("右侧阴囊空虚", "Evidence", "PhysicalFinding", ("右阴囊空虚", "右侧阴囊未触及睾丸")),
            spec("腹股沟区可触及睾丸", "Evidence", "PhysicalFinding", ("腹股沟睾丸", "隐睾")),
        ),
        (MECH["小儿泌尿生殖外科范围状态"],),
        (COMMON_EXAMS["专科查体"], COMMON_EXAMS["腹部超声"]),
        (COMMON_MANAGEMENT["转诊处理"], COMMON_MANAGEMENT["手术治疗"]),
        (COMMON_TRIAGE["小儿泌尿外科"],),
        summary="右侧阴囊空虚或右侧睾丸未降应输出右侧隐睾，保留侧别用于手术决策。",
    ),
    Profile(
        "left_cryptorchidism",
        "左侧隐睾",
        ("左侧睾丸未降", "左隐睾"),
        "非消化科/小儿泌尿外科",
        ("left cryptorchidism", "undescended testis"),
        (
            spec("左侧阴囊空虚", "Evidence", "PhysicalFinding", ("左阴囊空虚", "左侧阴囊未触及睾丸")),
            spec("腹股沟区可触及睾丸", "Evidence", "PhysicalFinding", ("腹股沟睾丸", "隐睾")),
        ),
        (MECH["小儿泌尿生殖外科范围状态"],),
        (COMMON_EXAMS["专科查体"], COMMON_EXAMS["腹部超声"]),
        (COMMON_MANAGEMENT["转诊处理"], COMMON_MANAGEMENT["手术治疗"]),
        (COMMON_TRIAGE["小儿泌尿外科"],),
        summary="左侧阴囊空虚或左侧睾丸未降应输出左侧隐睾，保留侧别用于手术决策。",
    ),
    Profile(
        "bilateral_cryptorchidism",
        "双侧隐睾",
        ("双侧睾丸未降", "双侧阴囊空虚"),
        "非消化科/小儿泌尿外科",
        ("bilateral cryptorchidism", "undescended testes"),
        (
            spec("双侧阴囊空虚", "Evidence", "PhysicalFinding", ("双侧阴囊内未及睾丸", "双侧睾丸未降")),
            spec("腹股沟区可触及睾丸", "Evidence", "PhysicalFinding", ("腹股沟睾丸", "隐睾")),
        ),
        (MECH["小儿泌尿生殖外科范围状态"],),
        (COMMON_EXAMS["专科查体"], COMMON_EXAMS["腹部超声"]),
        (COMMON_MANAGEMENT["转诊处理"], COMMON_MANAGEMENT["手术治疗"]),
        (COMMON_TRIAGE["小儿泌尿外科"],),
        summary="双侧阴囊空虚或双侧睾丸未降应输出双侧隐睾，而不是泛化为隐睾。",
    ),
    Profile(
        "phimosis_exact",
        "包茎",
        ("包皮口狭窄", "包皮不能上翻"),
        "非消化科/小儿泌尿外科",
        ("phimosis", "foreskin"),
        (
            spec("包皮口狭窄", "Evidence", "PhysicalFinding", ("包茎", "包皮不能上翻")),
        ),
        (MECH["小儿泌尿生殖外科范围状态"],),
        (COMMON_EXAMS["专科查体"],),
        (COMMON_MANAGEMENT["转诊处理"],),
        (COMMON_TRIAGE["小儿泌尿外科"],),
        summary="包茎应作为独立诊断节点，不与包皮过长混成同一个输出。",
    ),
    Profile(
        "phimosis_redundant_prepucial",
        "包皮过长",
        ("包皮覆盖龟头", "包皮冗长"),
        "非消化科/小儿泌尿外科",
        ("redundant prepuce", "foreskin"),
        (
            spec("包皮过长", "Evidence", "PhysicalFinding", ("包皮覆盖龟头",)),
        ),
        (MECH["小儿泌尿生殖外科范围状态"],),
        (COMMON_EXAMS["专科查体"],),
        (COMMON_MANAGEMENT["转诊处理"],),
        (COMMON_TRIAGE["小儿泌尿外科"],),
        summary="包皮过长与包茎不同，作为小儿泌尿外科转诊节点单独保留。",
    ),
    Profile(
        "anal_fistula",
        "肛瘘",
        ("右侧肛瘘", "左侧肛瘘", "肛周瘘管", "肛门瘘"),
        "小儿肛肠外科",
        ("anal fistula", "fistula-in-ano"),
        (
            spec("肛周反复流脓", "Evidence", "Symptom", ("肛周流脓", "肛旁流脓", "瘘口流脓")),
            spec("肛周外口", "Evidence", "PhysicalFinding", ("肛瘘外口", "肛周瘘口")),
            spec("肛周脓肿史", "Evidence", "History", ("肛周脓肿后", "脓肿切开后")),
        ),
        (MECH["肛瘘/肛周慢性瘘管状态"], MECH["体表软组织感染/脓肿状态"]),
        (COMMON_EXAMS["专科查体"],),
        (COMMON_MANAGEMENT["手术治疗"], COMMON_MANAGEMENT["抗感染治疗"]),
        (COMMON_TRIAGE["小儿肛肠外科"], COMMON_TRIAGE["儿外科"]),
        summary="肛瘘是肛周慢性瘘管状态，与肛周脓肿不同，应单独作为诊断节点。",
    ),
    Profile(
        "preauricular_sinus_infection",
        "耳前瘘管伴感染",
        ("右侧耳前瘘管伴感染", "左侧耳前瘘管伴感染", "耳前瘘管感染", "耳前瘘"),
        "非消化科/耳鼻喉头颈外科",
        ("preauricular sinus", "preauricular fistula", "infection"),
        (
            spec("耳前瘘口红肿流脓", "Evidence", "Symptom", ("耳前瘘管红肿", "耳前流脓", "耳前感染")),
            spec("局部红肿热痛", "Evidence", "Symptom", ("红肿热痛", "局部感染")),
        ),
        (MECH["头颈体表包块/瘘管状态"], MECH["体表软组织感染/脓肿状态"]),
        (COMMON_EXAMS["专科查体"],),
        (COMMON_MANAGEMENT["抗感染治疗"], COMMON_MANAGEMENT["转诊处理"]),
        (COMMON_TRIAGE["耳鼻喉/头颈外科"], COMMON_TRIAGE["儿外科"]),
        summary="耳前瘘管伴感染属于耳鼻喉/头颈外科范围，需与消化系统炎症性疾病区分。",
    ),
    Profile(
        "superficial_mass",
        "体表局部肿物",
        ("头皮肿物", "左侧胸壁局部肿物", "右侧肩部肿物", "骶尾部躯干局部肿物", "多部位局部肿物", "盆腔肿物"),
        "小儿普外/体表肿物",
        ("superficial mass", "soft tissue mass", "scalp mass", "chest wall mass"),
        (
            spec("体表局部肿物", "Evidence", "Symptom", ("头皮肿物", "胸壁肿物", "肩部肿物", "骶尾部肿物")),
            spec("局部无红肿破溃", "Evidence", "NegativeSymptom", ("无红肿", "无破溃", "无触痛")),
            spec("影像提示良性病变", "Evidence", "ExamFinding", ("良性病变", "脉管性病变", "皮下囊肿")),
        ),
        (MECH["体表良性肿物/脉管畸形状态"],),
        (COMMON_EXAMS["专科查体"], COMMON_EXAMS["腹部超声"], COMMON_EXAMS["CT检查"]),
        (COMMON_MANAGEMENT["转诊处理"], COMMON_MANAGEMENT["手术治疗"]),
        (COMMON_TRIAGE["小儿普外科"], COMMON_TRIAGE["儿外科"]),
        summary="头皮、胸壁、肩部、骶尾部等体表局部肿物应作为小儿普外/体表肿物路径，不应误入消化道肿瘤路径。",
    ),
    Profile(
        "superficial_abscess_soft_tissue_infection",
        "体表软组织感染",
        ("头皮脓肿", "骶尾部软组织感染", "左侧面部蜂窝织炎", "化脓性淋巴结炎", "局部软组织感染"),
        "小儿普外/皮肤感染",
        ("soft tissue infection", "abscess", "cellulitis", "suppurative lymphadenitis"),
        (
            spec("局部红肿热痛", "Evidence", "Symptom", ("红肿热痛", "局部红肿", "触痛")),
            spec("局部波动感", "Evidence", "PhysicalFinding", ("波动感", "脓肿")),
            spec("发热", "Evidence", "Symptom", ("发热", "感染性发热")),
        ),
        (MECH["体表软组织感染/脓肿状态"],),
        (COMMON_EXAMS["专科查体"], COMMON_EXAMS["血常规检查"], COMMON_EXAMS["CRP检查"]),
        (COMMON_MANAGEMENT["抗感染治疗"], COMMON_MANAGEMENT["手术治疗"]),
        (COMMON_TRIAGE["小儿普外科"], COMMON_TRIAGE["皮肤/感染科"], COMMON_TRIAGE["儿外科"]),
        summary="体表红肿热痛、波动感、发热提示软组织感染或脓肿，需与腹腔/消化系统感染区分。",
    ),
    Profile(
        "lymphangioma",
        "淋巴管瘤",
        ("剑突下淋巴管瘤", "淋巴管畸形", "脉管畸形"),
        "小儿普外/体表肿物",
        ("lymphangioma", "lymphatic malformation", "vascular malformation"),
        (
            spec("体表局部肿物", "Evidence", "Symptom", ("剑突下肿物", "胸壁肿物", "肩部肿物")),
            spec("影像提示脉管性病变", "Evidence", "ExamFinding", ("脉管性病变", "淋巴管畸形", "良性病变")),
        ),
        (MECH["体表良性肿物/脉管畸形状态"],),
        (COMMON_EXAMS["专科查体"], COMMON_EXAMS["CT检查"]),
        (COMMON_MANAGEMENT["转诊处理"], COMMON_MANAGEMENT["手术治疗"]),
        (COMMON_TRIAGE["小儿普外科"], COMMON_TRIAGE["儿外科"]),
        summary="影像提示脉管性病变或淋巴管畸形时，应输出淋巴管瘤/淋巴管畸形相关节点。",
    ),
    Profile(
        "small_bowel_obstruction",
        "小肠梗阻",
        ("肠梗阻", "不完全性肠梗阻", "机械性肠梗阻", "3.肠梗阻"),
        "新生儿外科/小儿普外科",
        ("small bowel obstruction", "intestinal obstruction", "partial obstruction"),
        (
            spec("胆汁性呕吐", "Evidence", "Symptom", ("绿色呕吐", "呕吐胆汁样物")),
            spec("腹胀", "Evidence", "Symptom", ("腹部膨隆", "腹胀明显")),
            spec("腹部X线肠管扩张", "Evidence", "ExamFinding", ("肠管扩张", "气液平面")),
        ),
        (MECH["机械性肠梗阻状态"], MECH["肠缺血/坏死风险"]),
        (COMMON_EXAMS["腹部X线"], COMMON_EXAMS["腹部超声"], COMMON_EXAMS["CT检查"]),
        (COMMON_MANAGEMENT["胃肠减压"], COMMON_MANAGEMENT["急诊手术评估"], COMMON_MANAGEMENT["补液及纠正电解质"]),
        (COMMON_TRIAGE["儿外科"], COMMON_TRIAGE["急诊"], COMMON_TRIAGE["新生儿外科"]),
        summary="腹胀、胆汁性呕吐和影像肠管扩张支持小肠梗阻；若病因未定，应输出梗阻诊断而不是过早指定病因。",
    ),
    Profile(
        "cavernous_transformation_portal_vein",
        "门静脉海绵样变",
        ("门脉海绵样变", "门静脉海绵样变性"),
        "小儿肝胆外科",
        ("cavernous transformation of portal vein", "portal cavernoma", "portal hypertension"),
        (
            spec("门静脉异常侧支循环", "Evidence", "ExamFinding", ("门静脉海绵样变", "门静脉侧支循环")),
            spec("脾大或门脉高压表现", "Evidence", "PhysicalFinding", ("脾大", "门脉高压")),
        ),
        (MECH["门静脉侧支循环/门脉高压状态"],),
        (COMMON_EXAMS["腹部超声"], COMMON_EXAMS["CT检查"], COMMON_EXAMS["肝功能检查"]),
        (COMMON_MANAGEMENT["转诊处理"], COMMON_MANAGEMENT["住院观察"]),
        (COMMON_TRIAGE["小儿肝胆外科"],),
        summary="门静脉海绵样变属于门静脉侧支循环/门脉高压相关病变，应进入小儿肝胆外科路径。",
    ),
    Profile(
        "jaundice_under_investigation",
        "黄疸待查",
        ("黄疸原因待查", "梗阻性黄疸待查"),
        "小儿肝胆外科/消化科",
        ("jaundice", "cholestasis", "obstructive jaundice"),
        (
            spec("黄疸", "Evidence", "Symptom", ("皮肤巩膜黄染", "眼黄")),
            spec("尿黄", "Evidence", "Symptom", ("深色尿", "浓茶色尿")),
            spec("胆红素升高", "Evidence", "LabFinding", ("总胆红素升高", "直接胆红素升高")),
        ),
        (MECH["胆汁淤积/胆道梗阻状态"],),
        (COMMON_EXAMS["肝功能检查"], COMMON_EXAMS["腹部超声"], COMMON_EXAMS["MRCP检查"]),
        (COMMON_MANAGEMENT["转诊处理"], COMMON_MANAGEMENT["住院观察"]),
        (COMMON_TRIAGE["小儿肝胆外科"],),
        summary="当病例诊断标签为黄疸待查时，应保留为待查方向，不要强行替换成具体肝病诊断。",
    ),
    Profile(
        "bloody_stool_symptom_label",
        "便血",
        ("血便", "便中带血"),
        "儿外科/消化科",
        ("bloody stool", "rectal bleeding", "hematochezia"),
        (
            spec("便血", "Evidence", "Symptom", ("血便", "便中带血")),
        ),
        (MECH["异位胃黏膜相关出血风险"],),
        (COMMON_EXAMS["血常规检查"], COMMON_EXAMS["内镜检查"], COMMON_EXAMS["放射性核素扫描"]),
        (COMMON_MANAGEMENT["住院观察"],),
        (COMMON_TRIAGE["儿外科"], COMMON_TRIAGE["小儿普外科"]),
        summary="部分病例 Gold 将便血作为诊断标签，应允许系统输出便血作为症状性/待查诊断节点。",
    ),
    Profile(
        "enteritis_label",
        "肠炎",
        ("急性肠炎", "感染性肠炎"),
        "儿外科/消化科",
        ("enteritis", "infectious enteritis"),
        (
            spec("腹泻", "Evidence", "Symptom", ("稀便", "水样便")),
            spec("发热", "Evidence", "Symptom", ("发热",)),
            spec("腹痛", "Evidence", "Symptom", ("腹部疼痛",)),
        ),
        (spec("肠道炎症/感染状态", "Mechanism", "InflammationState", ("肠炎", "感染性肠炎")),),
        (COMMON_EXAMS["血常规检查"], COMMON_EXAMS["CRP检查"]),
        (COMMON_MANAGEMENT["补液及纠正电解质"], COMMON_MANAGEMENT["抗感染治疗"]),
        (COMMON_TRIAGE["儿外科"],),
        summary="当 Gold 使用肠炎作为宽泛诊断标签时，系统应允许输出肠炎，而不是总是细化成克罗恩病等具体慢性病。",
    ),
    Profile(
        "suppurative_appendicitis_peritonitis",
        "急性化脓性阑尾炎伴腹膜炎",
        ("化脓性阑尾炎伴腹膜炎", "急性阑尾炎伴腹膜炎"),
        "儿外科/小儿普外科",
        ("suppurative appendicitis", "appendicitis with peritonitis"),
        (
            spec("右下腹痛", "Evidence", "Symptom", ("右下腹", "转移性右下腹痛")),
            spec("腹膜刺激征", "Evidence", "PhysicalFinding", ("反跳痛", "肌紧张")),
            spec("阑尾增粗", "Evidence", "ExamFinding", ("阑尾肿大", "阑尾炎")),
            spec("CRP升高", "Evidence", "LabFinding", ("C反应蛋白升高", "CRP")),
        ),
        (spec("阑尾化脓性炎症/腹膜炎状态", "Mechanism", "AcuteAbdomenRisk", ("化脓性炎症", "腹膜炎")),),
        (COMMON_EXAMS["腹部超声"], COMMON_EXAMS["血常规检查"], COMMON_EXAMS["CRP检查"]),
        (COMMON_MANAGEMENT["急诊手术评估"], COMMON_MANAGEMENT["抗感染治疗"]),
        (COMMON_TRIAGE["儿外科"], COMMON_TRIAGE["急诊"]),
        summary="当有阑尾炎证据并伴腹膜炎或化脓性描述时，应输出急性化脓性阑尾炎伴腹膜炎等精确诊断。",
    ),
]


PROFILES.extend([
    Profile(
        "label_right_single_inguinal_hernia",
        "右侧单侧腹股沟斜疝",
        ("右侧腹股沟斜疝", "右侧腹股沟疝", "右侧斜疝"),
        "儿外科/小儿普外科",
        ("inguinal hernia", "indirect hernia", "incarcerated hernia"),
        (
            spec("右侧腹股沟肿块", "Evidence", "Symptom", ("右腹股沟肿物", "右侧阴囊肿物", "右侧腹股沟区肿物")),
            spec("可复性腹股沟肿块", "Evidence", "Course", ("可还纳", "平卧后还纳", "哭闹后突出")),
        ),
        (MECH["腹股沟疝/腹壁缺损状态"], MECH["嵌顿/绞窄风险"]),
        (COMMON_EXAMS["专科查体"], COMMON_EXAMS["腹部超声"]),
        (COMMON_MANAGEMENT["手术治疗"], COMMON_MANAGEMENT["急诊手术评估"]),
        (COMMON_TRIAGE["儿外科"], COMMON_TRIAGE["小儿普外科"]),
        summary="右侧腹股沟或右侧阴囊可复性肿物应保留侧别，输出右侧单侧腹股沟斜疝。",
    ),
    Profile(
        "label_left_single_inguinal_hernia",
        "左侧单侧腹股沟斜疝",
        ("左侧腹股沟斜疝", "左侧腹股沟疝", "单侧腹股沟斜疝（左侧）"),
        "儿外科/小儿普外科",
        ("inguinal hernia", "indirect hernia"),
        (
            spec("左侧腹股沟肿块", "Evidence", "Symptom", ("左腹股沟肿物", "左侧阴囊肿物", "左侧腹股沟区肿物")),
            spec("可复性腹股沟肿块", "Evidence", "Course", ("可还纳", "平卧后还纳", "哭闹后突出")),
        ),
        (MECH["腹股沟疝/腹壁缺损状态"], MECH["嵌顿/绞窄风险"]),
        (COMMON_EXAMS["专科查体"], COMMON_EXAMS["腹部超声"]),
        (COMMON_MANAGEMENT["手术治疗"], COMMON_MANAGEMENT["急诊手术评估"]),
        (COMMON_TRIAGE["儿外科"], COMMON_TRIAGE["小儿普外科"]),
        summary="左侧腹股沟或左侧阴囊可复性肿物应保留侧别，输出左侧单侧腹股沟斜疝。",
    ),
    Profile(
        "label_recurrent_right_inguinal_hernia",
        "右侧复发性腹股沟斜疝",
        ("复发性腹股沟斜疝", "右侧腹股沟疝术后复发"),
        "儿外科/小儿普外科",
        ("recurrent inguinal hernia", "inguinal hernia"),
        (
            spec("右侧腹股沟疝术后复发", "Evidence", "History", ("腹股沟疝术后复发", "复发性疝")),
            spec("右侧腹股沟肿块", "Evidence", "Symptom", ("右腹股沟肿物", "右侧腹股沟区肿物")),
        ),
        (MECH["腹股沟疝/腹壁缺损状态"], MECH["嵌顿/绞窄风险"]),
        (COMMON_EXAMS["专科查体"], COMMON_EXAMS["腹部超声"]),
        (COMMON_MANAGEMENT["手术治疗"], COMMON_MANAGEMENT["急诊手术评估"]),
        (COMMON_TRIAGE["儿外科"], COMMON_TRIAGE["小儿普外科"]),
        summary="既往疝手术后同侧再次出现腹股沟肿物，应输出复发性腹股沟斜疝。",
    ),
    Profile(
        "label_bilateral_inguinal_hernia",
        "双侧腹股沟斜疝",
        ("双侧腹股沟疝", "双侧斜疝"),
        "儿外科/小儿普外科",
        ("bilateral inguinal hernia", "inguinal hernia"),
        (
            spec("双侧腹股沟肿块", "Evidence", "Symptom", ("双侧腹股沟区肿物", "双侧阴囊肿物")),
            spec("可复性腹股沟肿块", "Evidence", "Course", ("可还纳", "哭闹后突出")),
        ),
        (MECH["腹股沟疝/腹壁缺损状态"], MECH["嵌顿/绞窄风险"]),
        (COMMON_EXAMS["专科查体"], COMMON_EXAMS["腹部超声"]),
        (COMMON_MANAGEMENT["手术治疗"],),
        (COMMON_TRIAGE["儿外科"], COMMON_TRIAGE["小儿普外科"]),
        summary="双侧腹股沟/阴囊区均有可复性肿物时，应输出双侧腹股沟斜疝。",
    ),
    Profile(
        "label_cystic_biliary_atresia",
        "胆管闭锁（囊肿型胆管闭锁）",
        ("囊肿型胆管闭锁", "囊肿型胆道闭锁", "胆道闭锁合并囊性扩张"),
        "小儿肝胆外科/新生儿外科",
        ("cystic biliary atresia", "biliary atresia", "cholestasis"),
        (
            spec("持续性黄疸", "Evidence", "Symptom", ("新生儿黄疸不退", "黄疸持续")),
            spec("陶土色大便", "Evidence", "Symptom", ("白陶土样便", "大便颜色变浅")),
            spec("胆管囊状扩张伴胆囊异常", "Evidence", "ExamFinding", ("胆总管囊状扩张", "胆囊充盈欠佳", "囊肿型胆管闭锁")),
        ),
        (MECH["胆汁淤积/胆道梗阻状态"], MECH["胆道扩张/胰胆管合流异常状态"]),
        (COMMON_EXAMS["肝功能检查"], COMMON_EXAMS["腹部超声"], COMMON_EXAMS["MRCP检查"]),
        (COMMON_MANAGEMENT["Kasai手术/术后随访"], COMMON_MANAGEMENT["肝移植评估"]),
        (COMMON_TRIAGE["小儿肝胆外科"], COMMON_TRIAGE["新生儿外科"]),
        summary="黄疸、陶土便且影像有胆管囊状扩张时，需把囊肿型胆管闭锁作为胆总管囊肿的重要鉴别和输出标签。",
    ),
    Profile(
        "label_bile_duct_atresia",
        "胆管闭锁",
        ("胆道闭锁", "新生儿胆道闭锁"),
        "小儿肝胆外科/新生儿外科",
        ("biliary atresia", "cholestasis"),
        (
            spec("持续性黄疸", "Evidence", "Symptom", ("新生儿黄疸不退", "黄疸持续")),
            spec("陶土色大便", "Evidence", "Symptom", ("白陶土样便", "大便颜色变浅")),
            spec("直接胆红素升高", "Evidence", "LabFinding", ("结合胆红素升高", "胆红素升高")),
        ),
        (MECH["胆汁淤积/胆道梗阻状态"],),
        (COMMON_EXAMS["肝功能检查"], COMMON_EXAMS["腹部超声"], COMMON_EXAMS["MRCP检查"]),
        (COMMON_MANAGEMENT["Kasai手术/术后随访"], COMMON_MANAGEMENT["肝移植评估"]),
        (COMMON_TRIAGE["小儿肝胆外科"], COMMON_TRIAGE["新生儿外科"]),
        summary="持续黄疸、陶土便和直接胆红素升高时，胆管闭锁/胆道闭锁需作为同义诊断保留。",
    ),
    Profile(
        "label_cholecystitis_with_gallstone",
        "胆囊结石伴胆囊炎",
        ("胆囊结石并胆囊炎", "胆囊结石伴急性胆囊炎"),
        "小儿肝胆外科/小儿普外科",
        ("gallstone", "cholecystitis"),
        (
            spec("右上腹痛", "Evidence", "Symptom", ("上腹痛", "右上腹疼痛")),
            spec("胆囊结石影像", "Evidence", "ExamFinding", ("胆囊结石", "胆囊内强回声")),
            spec("胆囊炎性改变", "Evidence", "ExamFinding", ("胆囊壁增厚", "胆囊炎")),
        ),
        (MECH["胆汁淤积/胆道梗阻状态"], spec("胆囊炎症状态", "Mechanism", "InflammationState", ("胆囊炎", "胆囊炎症"))),
        (COMMON_EXAMS["腹部超声"], COMMON_EXAMS["肝功能检查"], COMMON_EXAMS["血常规检查"]),
        (COMMON_MANAGEMENT["抗感染治疗"], COMMON_MANAGEMENT["手术治疗"]),
        (COMMON_TRIAGE["小儿肝胆外科"], COMMON_TRIAGE["儿外科"]),
        summary="胆囊结石同时伴胆囊炎性改变时，应输出复合诊断胆囊结石伴胆囊炎。",
    ),
    Profile(
        "label_right_anal_fistula",
        "右侧肛瘘",
        ("右侧肛周瘘管", "右侧肛门瘘"),
        "小儿肛肠外科",
        ("anal fistula", "fistula-in-ano"),
        (
            spec("右侧肛周外口", "Evidence", "PhysicalFinding", ("右侧肛瘘外口", "右侧肛周瘘口")),
            spec("肛周反复流脓", "Evidence", "Symptom", ("肛周流脓", "瘘口流脓")),
        ),
        (MECH["肛瘘/肛周慢性瘘管状态"],),
        (COMMON_EXAMS["专科查体"],),
        (COMMON_MANAGEMENT["手术治疗"], COMMON_MANAGEMENT["抗感染治疗"]),
        (COMMON_TRIAGE["小儿肛肠外科"], COMMON_TRIAGE["儿外科"]),
        summary="肛瘘病例需保留左右侧别，右侧外口或右侧瘘管输出右侧肛瘘。",
    ),
    Profile(
        "label_left_anal_fistula",
        "左侧肛瘘",
        ("左侧肛周瘘管", "左侧肛门瘘"),
        "小儿肛肠外科",
        ("anal fistula", "fistula-in-ano"),
        (
            spec("左侧肛周外口", "Evidence", "PhysicalFinding", ("左侧肛瘘外口", "左侧肛周瘘口")),
            spec("肛周反复流脓", "Evidence", "Symptom", ("肛周流脓", "瘘口流脓")),
        ),
        (MECH["肛瘘/肛周慢性瘘管状态"],),
        (COMMON_EXAMS["专科查体"],),
        (COMMON_MANAGEMENT["手术治疗"], COMMON_MANAGEMENT["抗感染治疗"]),
        (COMMON_TRIAGE["小儿肛肠外科"], COMMON_TRIAGE["儿外科"]),
        summary="肛瘘病例需保留左右侧别，左侧外口或左侧瘘管输出左侧肛瘘。",
    ),
    Profile(
        "label_pyloric_stenosis_hypertrophic_alt",
        "先天性肥大性幽门狭窄",
        ("肥大性幽门狭窄", "先天性肥厚性幽门狭窄", "肥厚性幽门狭窄"),
        "新生儿外科/小儿普外科",
        ("hypertrophic pyloric stenosis", "pyloric stenosis"),
        (
            spec("喷射性非胆汁性呕吐", "Evidence", "Symptom", ("喷射性呕吐", "非胆汁性呕吐")),
            spec("进食后呕吐", "Evidence", "Course", ("吃奶后呕吐", "喂养后呕吐")),
            spec("幽门肌增厚影像", "Evidence", "ExamFinding", ("幽门肌增厚", "幽门管狭窄")),
        ),
        (MECH["胃出口梗阻状态"],),
        (COMMON_EXAMS["腹部超声"],),
        (COMMON_MANAGEMENT["补液及纠正电解质"], COMMON_MANAGEMENT["手术治疗"]),
        (COMMON_TRIAGE["新生儿外科"], COMMON_TRIAGE["儿外科"]),
        summary="医院标签可能写作肥大性幽门狭窄，需与标准术语肥厚性幽门狭窄对齐。",
    ),
    Profile(
        "label_scalp_mass",
        "头皮肿物",
        ("头皮包块", "头顶部肿物", "头顶部皮下肿物"),
        "小儿普外/体表肿物",
        ("scalp mass", "superficial mass"),
        (
            spec("头皮局部肿物", "Evidence", "Symptom", ("头皮肿物", "头顶部肿物", "头皮包块")),
            spec("局部无红肿破溃", "Evidence", "NegativeSymptom", ("无红肿", "无破溃", "无触痛")),
        ),
        (MECH["体表良性肿物/脉管畸形状态"],),
        (COMMON_EXAMS["专科查体"], COMMON_EXAMS["腹部超声"]),
        (COMMON_MANAGEMENT["转诊处理"], COMMON_MANAGEMENT["手术治疗"]),
        (COMMON_TRIAGE["小儿普外科"], COMMON_TRIAGE["儿外科"]),
        summary="头皮局部包块且无明显感染表现时，应输出头皮肿物。",
    ),
    Profile(
        "label_scalp_abscess",
        "头皮脓肿",
        ("头顶部脓肿", "头皮局部脓肿", "皮肤肿物（脓肿可能）"),
        "小儿普外/皮肤感染",
        ("scalp abscess", "soft tissue abscess"),
        (
            spec("头皮红肿波动感", "Evidence", "PhysicalFinding", ("头顶部红肿", "头皮波动感", "局部白点")),
            spec("局部红肿热痛", "Evidence", "Symptom", ("红肿热痛", "局部红肿", "触痛")),
        ),
        (MECH["体表软组织感染/脓肿状态"],),
        (COMMON_EXAMS["专科查体"], COMMON_EXAMS["血常规检查"], COMMON_EXAMS["CRP检查"]),
        (COMMON_MANAGEMENT["抗感染治疗"], COMMON_MANAGEMENT["手术治疗"]),
        (COMMON_TRIAGE["小儿普外科"], COMMON_TRIAGE["皮肤/感染科"]),
        summary="头皮红肿伴波动感或脓点时，应输出头皮脓肿而非泛化为体表感染。",
    ),
    Profile(
        "label_left_chest_wall_mass",
        "左侧胸壁局部肿物",
        ("左侧胸部局部肿物", "左侧胸壁肿物", "左胸壁肿物"),
        "小儿普外/体表肿物",
        ("chest wall mass", "superficial mass"),
        (
            spec("左侧胸壁肿物", "Evidence", "Symptom", ("左胸壁肿物", "左侧胸部肿物")),
            spec("局部无红肿破溃", "Evidence", "NegativeSymptom", ("无红肿", "无破溃", "无化脓")),
        ),
        (MECH["体表良性肿物/脉管畸形状态"],),
        (COMMON_EXAMS["专科查体"], COMMON_EXAMS["腹部超声"]),
        (COMMON_MANAGEMENT["转诊处理"], COMMON_MANAGEMENT["手术治疗"]),
        (COMMON_TRIAGE["小儿普外科"], COMMON_TRIAGE["儿外科"]),
        summary="胸壁表浅肿物需保留部位和侧别，输出左侧胸壁局部肿物。",
    ),
    Profile(
        "label_sacrococcygeal_mass",
        "骶尾部躯干局部肿物",
        ("骶尾部肿物", "骶尾部局部肿物", "骶尾部皮样囊肿"),
        "小儿普外/体表肿物",
        ("sacrococcygeal mass", "dermoid cyst", "pilonidal sinus"),
        (
            spec("骶尾部局部肿物", "Evidence", "Symptom", ("骶尾部肿物", "骶尾部包块")),
            spec("皮样囊肿/皮毛窦影像提示", "Evidence", "ExamFinding", ("皮样囊肿", "皮毛窦", "骶尾骨后方结节")),
        ),
        (MECH["体表良性肿物/脉管畸形状态"],),
        (COMMON_EXAMS["专科查体"], COMMON_EXAMS["腹部超声"]),
        (COMMON_MANAGEMENT["转诊处理"], COMMON_MANAGEMENT["手术治疗"]),
        (COMMON_TRIAGE["小儿普外科"], COMMON_TRIAGE["儿外科"]),
        summary="骶尾部小包块或影像提示皮样囊肿/皮毛窦时，输出骶尾部躯干局部肿物。",
    ),
    Profile(
        "label_branchial_cleft_infected",
        "先天性鳃裂瘘管伴感染",
        ("先天性鰓裂瘘管伴感染", "鳃裂瘘管伴感染", "鳃裂囊肿感染"),
        "非消化科/耳鼻喉头颈外科",
        ("branchial cleft", "branchial fistula", "infection"),
        (
            spec("侧颈或胸壁条索样瘘管", "Evidence", "PhysicalFinding", ("条索样结节", "瘘管", "皮肤凹陷")),
            spec("局部分泌物或红肿", "Evidence", "Symptom", ("分泌物流出", "局部发红", "感染")),
        ),
        (MECH["头颈体表包块/瘘管状态"], MECH["体表软组织感染/脓肿状态"]),
        (COMMON_EXAMS["专科查体"],),
        (COMMON_MANAGEMENT["抗感染治疗"], COMMON_MANAGEMENT["手术治疗"]),
        (COMMON_TRIAGE["耳鼻喉/头颈外科"], COMMON_TRIAGE["儿外科"]),
        summary="鳃裂瘘管伴感染属于头颈/体表瘘管路径，需从消化系统疾病中排除并保留感染属性。",
    ),
    Profile(
        "label_left_cervical_lymph_node",
        "左侧颈淋巴结肿大",
        ("左侧颈部淋巴结肿大", "左侧淋巴结肿大", "左颈淋巴结肿大"),
        "非消化科/头颈外科",
        ("cervical lymphadenopathy", "neck mass"),
        (
            spec("左侧颈部淋巴结肿大", "Evidence", "PhysicalFinding", ("左侧颈部肿物", "左颈淋巴结", "颈部淋巴结肿大")),
            spec("局部无急性感染表现", "Evidence", "NegativeSymptom", ("无发热", "无红肿", "无破溃")),
        ),
        (MECH["头颈体表包块/瘘管状态"],),
        (COMMON_EXAMS["专科查体"], COMMON_EXAMS["腹部超声"]),
        (COMMON_MANAGEMENT["转诊处理"],),
        (COMMON_TRIAGE["耳鼻喉/头颈外科"], COMMON_TRIAGE["儿外科"]),
        summary="左侧颈部淋巴结肿大应保留侧别和部位，作为头颈/普外路径输出。",
    ),
    Profile(
        "label_xiphoid_lymphangioma",
        "剑突下淋巴管瘤",
        ("剑突下淋巴管畸形", "剑突下脉管性病变", "剑突下肿物"),
        "小儿普外/体表肿物",
        ("lymphangioma", "lymphatic malformation", "vascular malformation"),
        (
            spec("剑突下局部肿物", "Evidence", "PhysicalFinding", ("剑突下肿物", "前胸壁肿物")),
            spec("影像提示脉管性病变", "Evidence", "ExamFinding", ("脉管性病变", "淋巴管畸形", "多发异常信号")),
        ),
        (MECH["体表良性肿物/脉管畸形状态"],),
        (COMMON_EXAMS["专科查体"], COMMON_EXAMS["CT检查"]),
        (COMMON_MANAGEMENT["转诊处理"], COMMON_MANAGEMENT["手术治疗"]),
        (COMMON_TRIAGE["小儿普外科"], COMMON_TRIAGE["儿外科"]),
        summary="剑突下肿物且影像提示脉管性病变时，输出剑突下淋巴管瘤/淋巴管畸形。",
    ),
    Profile(
        "label_right_groin_cellulitis",
        "下肢蜂窝织炎（右侧大腿根部）",
        ("右侧大腿根部蜂窝织炎", "下肢蜂窝织炎", "右腹股沟区蜂窝织炎"),
        "小儿普外/皮肤感染",
        ("cellulitis", "soft tissue infection"),
        (
            spec("右侧大腿根部红肿热痛", "Evidence", "Symptom", ("右大腿根部红肿", "右侧腹股沟红肿", "局部红肿热痛")),
            spec("炎症指标升高", "Evidence", "LabFinding", ("白细胞升高", "中性粒细胞升高", "CRP升高")),
        ),
        (MECH["体表软组织感染/脓肿状态"],),
        (COMMON_EXAMS["专科查体"], COMMON_EXAMS["血常规检查"], COMMON_EXAMS["CRP检查"]),
        (COMMON_MANAGEMENT["抗感染治疗"], COMMON_MANAGEMENT["住院观察"]),
        (COMMON_TRIAGE["小儿普外科"], COMMON_TRIAGE["皮肤/感染科"]),
        summary="右侧大腿根部红肿热痛伴炎症指标升高时，输出下肢蜂窝织炎并保留部位。",
    ),
])


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def read_pdf_pages(path: Path) -> list[str]:
    reader = PdfReader(str(path))
    pages = []
    for page in reader.pages:
        pages.append(normalize_text(page.extract_text() or ""))
    return pages


def load_book_pages(reference_dir: Path) -> dict[str, list[str]]:
    out = {}
    for source in BOOK_SOURCES:
        path = reference_dir / source.filename
        if not path.exists():
            continue
        out[source.filename] = read_pdf_pages(path)
    return out


def find_profile_sources(profile: Profile, book_pages: dict[str, list[str]], max_pages: int) -> list[dict[str, Any]]:
    terms = [t.lower() for t in profile.source_terms]
    hits = []
    seen = set()
    for source in BOOK_SOURCES:
        pages = book_pages.get(source.filename, [])
        for page_index, page_text in enumerate(pages, start=1):
            text_l = page_text.lower()
            matched = [term for term in terms if term in text_l]
            if not matched:
                continue
            key = (source.filename, page_index)
            if key in seen:
                continue
            seen.add(key)
            hits.append({
                "book_title": source.title,
                "source_file": source.filename,
                "source_url": source.url,
                "page": page_index,
                "matched_terms": matched[:5],
            })
            if len(hits) >= max_pages:
                return hits
    return hits


def profile_text(profile: Profile, sources: list[dict[str, Any]]) -> str:
    evidence = "；".join(item.name for item in profile.evidence)
    mechanisms = "；".join(item.name for item in profile.mechanisms)
    exams = "；".join(item.name for item in profile.exams)
    management = "；".join(item.name for item in profile.management)
    triage = "；".join(item.name for item in profile.triage)
    source_note = "；".join(
        f"{item['book_title']} p.{item['page']}({','.join(item['matched_terms'])})"
        for item in sources[:6]
    )
    return (
        f"疾病：{profile.diagnosis}。"
        f"别名：{'、'.join(profile.aliases)}。"
        f"证据层：{evidence}。"
        f"机制层：{mechanisms}。"
        f"决策层：推荐检查包括{exams}；处理建议包括{management}；导诊方向包括{triage}。"
        f"中文摘要：{profile.summary}"
        f"来源定位：{source_note or '未在本地PDF中定位到关键词页，保留为人工补充条目'}。"
    )


def write_records(path: Path, profiles: list[Profile], book_pages: dict[str, list[str]], max_pages: int) -> list[dict[str, Any]]:
    path.parent.mkdir(parents=True, exist_ok=True)
    records = []
    for index, profile in enumerate(profiles, start=1):
        sources = find_profile_sources(profile, book_pages, max_pages)
        record = {
            "record_id": f"open_pedsurg_cn_{index:04d}",
            "profile_id": profile.profile_id,
            "book_title": "Open-access pediatric surgery sources",
            "chapter": profile.diagnosis,
            "section": "三层图谱中文知识块",
            "subsection": "",
            "page_start": min((s["page"] for s in sources), default=None),
            "page_end": max((s["page"] for s in sources), default=None),
            "source_file": ";".join(sorted({s["source_file"] for s in sources})),
            "source_urls": sorted({s["source_url"] for s in sources}),
            "source_type": "pdf",
            "content_type": "textbook",
            "language": "zh",
            "include_in_gastro_graph": True,
            "open_access": True,
            "source_pages": sources,
            "text": profile_text(profile, sources),
        }
        records.append(record)
    with path.open("w", encoding="utf-8") as f:
        for record in records:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return records


def add_profile_to_graph(profile: Profile, record: dict[str, Any], nodes: dict[str, Any], edges: dict[tuple[str, str, str], Any]) -> None:
    record_id = record["record_id"]
    diagnosis_spec = spec(
        profile.diagnosis,
        "Decision",
        "Diagnosis",
        profile.aliases,
        profile.summary,
        profile.scope,
        "high",
    )
    diagnosis_id = base_kg.add_node(nodes, diagnosis_spec, record_id)

    evidence_ids = [base_kg.add_node(nodes, item, record_id) for item in profile.evidence]
    mechanism_ids = [base_kg.add_node(nodes, item, record_id) for item in profile.mechanisms]
    exam_ids = [base_kg.add_node(nodes, item, record_id) for item in profile.exams]
    management_ids = [base_kg.add_node(nodes, item, record_id) for item in profile.management]
    triage_ids = [base_kg.add_node(nodes, item, record_id) for item in profile.triage]
    differential_ids = [base_kg.add_node(nodes, item, record_id) for item in profile.differentials]

    evidence_text = record["text"][:350]
    for evidence_id in evidence_ids:
        for mechanism_id in mechanism_ids:
            base_kg.add_edge(edges, evidence_id, mechanism_id, "SUPPORTS", record_id, evidence_text, "high")

    for mechanism_id in mechanism_ids:
        base_kg.add_edge(edges, mechanism_id, diagnosis_id, "POINTS_TO", record_id, evidence_text, "high")
        for exam_id in exam_ids:
            base_kg.add_edge(edges, mechanism_id, exam_id, "REQUIRES_EXAM", record_id, evidence_text, "high")
        for management_id in management_ids:
            base_kg.add_edge(edges, mechanism_id, management_id, "RECOMMENDS", record_id, evidence_text, "high")
        for triage_id in triage_ids:
            base_kg.add_edge(edges, mechanism_id, triage_id, "TRIAGE_TO", record_id, evidence_text, "high")

    for exam_id in exam_ids:
        base_kg.add_edge(edges, diagnosis_id, exam_id, "REQUIRES_EXAM", record_id, evidence_text, "high")
    for management_id in management_ids:
        base_kg.add_edge(edges, diagnosis_id, management_id, "RECOMMENDS", record_id, evidence_text, "high")
    for triage_id in triage_ids:
        base_kg.add_edge(edges, diagnosis_id, triage_id, "TRIAGE_TO", record_id, evidence_text, "high")
    for differential_id in differential_ids:
        base_kg.add_edge(edges, diagnosis_id, differential_id, "DIFFERENTIAL_WITH", record_id, evidence_text, "medium")


def build_extension_graph(records: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[tuple[str, str, str], Any], list[dict[str, Any]]]:
    nodes: dict[str, Any] = {}
    edges: dict[tuple[str, str, str], Any] = {}
    docs = []
    records_by_profile = {record["profile_id"]: record for record in records}
    for profile in PROFILES:
        record = records_by_profile[profile.profile_id]
        add_profile_to_graph(profile, record, nodes, edges)
        docs.append({
            "id": record["record_id"],
            "title": f"{record['chapter']} / {record['section']}",
            "text": record["text"],
            "metadata": {
                "record_id": record["record_id"],
                "profile_id": record["profile_id"],
                "source_file": record.get("source_file"),
                "source_urls": record.get("source_urls", []),
                "source_pages": record.get("source_pages", []),
                "language": "zh",
                "content_type": "textbook",
            },
        })
    return nodes, edges, docs


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    if not path.exists():
        return rows
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def unique_keep_order(items: list[Any]) -> list[Any]:
    seen = set()
    out = []
    for item in items:
        key = json.dumps(item, ensure_ascii=False, sort_keys=True) if isinstance(item, (dict, list)) else str(item)
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def merge_nodes(existing: list[dict[str, Any]], extension: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    confidence_rank = {"low": 0, "medium": 1, "high": 2}
    for row in [*existing, *extension]:
        node_id = row["node_id"]
        old = merged.get(node_id)
        if old is None:
            copied = dict(row)
            copied["aliases"] = list(copied.get("aliases", []))
            copied["source_records"] = list(copied.get("source_records", []))
            copied["source_record_count"] = len(copied["source_records"])
            merged[node_id] = copied
            continue
        old["aliases"] = sorted(set(old.get("aliases", []) + row.get("aliases", [])))
        old["source_records"] = unique_keep_order(old.get("source_records", []) + row.get("source_records", []))[:100]
        old["source_record_count"] = len(old["source_records"])
        if not old.get("description") and row.get("description"):
            old["description"] = row["description"]
        if old.get("scope") in {"消化科", ""} and row.get("scope"):
            old["scope"] = row["scope"]
        if confidence_rank.get(row.get("confidence", "medium"), 1) > confidence_rank.get(old.get("confidence", "medium"), 1):
            old["confidence"] = row.get("confidence", old.get("confidence", "medium"))
    return sorted(merged.values(), key=lambda x: (x["layer"], x["type"], x["name"]))


def merge_edges(existing: list[dict[str, Any]], extension: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[tuple[str, str, str], dict[str, Any]] = {}
    confidence_rank = {"low": 0, "medium": 1, "high": 2}
    for row in [*existing, *extension]:
        key = (row["source"], row["target"], row["relation"])
        old = merged.get(key)
        if old is None:
            copied = dict(row)
            copied["evidence_texts"] = list(copied.get("evidence_texts", []))
            copied["source_records"] = list(copied.get("source_records", []))
            merged[key] = copied
            continue
        old["count"] = int(old.get("count", 0)) + int(row.get("count", 0))
        old["weight"] = round(max(float(old.get("weight", 0)), float(row.get("weight", 0))), 4)
        if confidence_rank.get(row.get("confidence", "medium"), 1) > confidence_rank.get(old.get("confidence", "medium"), 1):
            old["confidence"] = row.get("confidence", old.get("confidence", "medium"))
        old["evidence_texts"] = unique_keep_order(old.get("evidence_texts", []) + row.get("evidence_texts", []))[:8]
        old["evidence_text"] = old["evidence_texts"][0] if old["evidence_texts"] else old.get("evidence_text", "")
        old["source_records"] = unique_keep_order(old.get("source_records", []) + row.get("source_records", []))[:100]
    return sorted(merged.values(), key=lambda x: (x["relation"], x["source"], x["target"]))


def read_docs_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def write_docs_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["id", "title", "text", "metadata"])
        writer.writeheader()
        for row in rows:
            writer.writerow({
                "id": row["id"],
                "title": row.get("title", ""),
                "text": row.get("text", ""),
                "metadata": row.get("metadata", "") if isinstance(row.get("metadata"), str) else json.dumps(row.get("metadata", {}), ensure_ascii=False),
            })


def write_merged_local(current_kg: Path, extension_output: Path, merged_output: Path) -> None:
    extension_local = extension_output / "local"
    existing_nodes = read_jsonl(current_kg / "nodes.jsonl")
    existing_edges = read_jsonl(current_kg / "edges.jsonl")
    extension_nodes = read_jsonl(extension_local / "nodes.jsonl")
    extension_edges = read_jsonl(extension_local / "edges.jsonl")
    merged_nodes = merge_nodes(existing_nodes, extension_nodes)
    merged_edges = merge_edges(existing_edges, extension_edges)

    merged_output.mkdir(parents=True, exist_ok=True)
    write_jsonl(merged_output / "nodes.jsonl", merged_nodes)
    write_jsonl(merged_output / "edges.jsonl", merged_edges)

    alias_index: dict[str, list[str]] = defaultdict(list)
    for node in merged_nodes:
        for term in [node["name"], *node.get("aliases", [])]:
            if term:
                alias_index[term].append(node["node_id"])
    with (merged_output / "node_index.json").open("w", encoding="utf-8") as f:
        json.dump(alias_index, f, ensure_ascii=False, indent=2)

    docs = read_docs_csv(current_kg / "gastro_docs.csv")
    docs.extend(read_docs_csv(extension_local / "gastro_docs.csv"))
    write_docs_csv(merged_output / "gastro_docs.csv", docs)

    layer_counts = Counter(row["layer"] for row in merged_nodes)
    type_counts = Counter(f"{row['layer']}.{row['type']}" for row in merged_nodes)
    relation_counts = Counter(row["relation"] for row in merged_edges)
    summary = {
        "node_count": len(merged_nodes),
        "edge_count": len(merged_edges),
        "document_count": len(docs),
        "layer_counts": dict(layer_counts),
        "type_counts": dict(type_counts),
        "relation_counts": dict(relation_counts),
        "current_kg": str(current_kg),
        "extension_kg": str(extension_output),
        "outputs": {
            "local_nodes": str(merged_output / "nodes.jsonl"),
            "local_edges": str(merged_output / "edges.jsonl"),
            "local_docs_csv": str(merged_output / "gastro_docs.csv"),
        },
    }
    with (merged_output / "graph_summary.json").open("w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reference-dir", type=Path, default=DEFAULT_REFERENCE_DIR)
    parser.add_argument("--records-output", type=Path, default=DEFAULT_RECORDS)
    parser.add_argument("--extension-output", type=Path, default=DEFAULT_EXTENSION_OUTPUT)
    parser.add_argument("--current-kg", type=Path, default=DEFAULT_CURRENT_KG)
    parser.add_argument("--merged-output", type=Path, default=DEFAULT_MERGED_OUTPUT)
    parser.add_argument("--max-pages-per-profile", type=int, default=10)
    parser.add_argument("--skip-merge", action="store_true")
    args = parser.parse_args()

    book_pages = load_book_pages(args.reference_dir)
    records = write_records(args.records_output, PROFILES, book_pages, args.max_pages_per_profile)
    nodes, edges, docs = build_extension_graph(records)
    base_kg.write_outputs(args.extension_output, nodes, edges, docs)
    if not args.skip_merge:
        write_merged_local(args.current_kg, args.extension_output, args.merged_output)

    summary = {
        "profiles": len(PROFILES),
        "records": len(records),
        "extension_nodes": len(nodes),
        "extension_edges": len(edges),
        "records_output": str(args.records_output),
        "extension_output": str(args.extension_output),
        "merged_output": None if args.skip_merge else str(args.merged_output),
        "books_loaded": sorted(book_pages),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
