#!/usr/bin/env python3
"""Build a first-pass three-layer GastroMAS knowledge graph.

This script intentionally builds a high-precision local graph before any
GraphRAG/LLM indexing step. The output is usable as:
1. local JSONL/CSV index for agents and experiments;
2. Neo4j import CSV for visualization;
3. GraphRAG document CSV input.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = (
    PROJECT_ROOT
    / "data/cleaned_jsonl/gastro_combined.ruleclean_v20.gi_only.jsonl"
)
DEFAULT_OUTPUT = PROJECT_ROOT / "kg"


@dataclass(frozen=True)
class EntitySpec:
    name: str
    layer: str
    type: str
    aliases: tuple[str, ...] = ()
    description: str = ""
    scope: str = "消化科"
    confidence: str = "medium"

    @property
    def all_terms(self) -> tuple[str, ...]:
        return (self.name, *self.aliases)


@dataclass
class Node:
    node_id: str
    name: str
    layer: str
    type: str
    aliases: list[str]
    description: str
    scope: str
    confidence: str
    source_records: set[str] = field(default_factory=set)


@dataclass
class Edge:
    source: str
    target: str
    relation: str
    weight_sum: float = 0.0
    count: int = 0
    confidence_votes: Counter = field(default_factory=Counter)
    evidence_texts: list[str] = field(default_factory=list)
    source_records: set[str] = field(default_factory=set)


def stable_id(prefix: str, name: str) -> str:
    digest = hashlib.sha1(name.encode("utf-8")).hexdigest()[:10]
    return f"{prefix}_{digest}"


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", "", text).lower()


def split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[。；;！？!?])", text)
    return [p.strip() for p in parts if p.strip()]


def contains_any(text_norm: str, terms: Iterable[str]) -> bool:
    return any(normalize_text(term) in text_norm for term in terms if term)


def snippet_for(text: str, terms: Iterable[str], max_len: int = 180) -> str:
    text_norm = normalize_text(text)
    for term in terms:
        term_norm = normalize_text(term)
        pos = text_norm.find(term_norm)
        if pos >= 0:
            # Approximate on raw text. Good enough for audit snippets.
            raw_pos = max(0, min(len(text), pos))
            start = max(0, raw_pos - 45)
            end = min(len(text), raw_pos + max_len)
            return text[start:end].replace("\n", " ")
    return text[:max_len].replace("\n", " ")


def neo4j_safe_label(value: str) -> str:
    mapping = {
        "Evidence": "Evidence",
        "Mechanism": "Mechanism",
        "Decision": "Decision",
    }
    value = mapping.get(value, value)
    return re.sub(r"[^A-Za-z0-9_]", "_", value) or "Node"


EVIDENCE_SPECS: list[EntitySpec] = [
    EntitySpec("腹痛", "Evidence", "Symptom", ("肚子痛", "腹部疼痛"), "腹部疼痛症状"),
    EntitySpec("上腹痛", "Evidence", "Symptom", ("上腹部疼痛",)),
    EntitySpec("右下腹痛", "Evidence", "Symptom", ("右下腹", "转移性右下腹痛")),
    EntitySpec("脐周痛", "Evidence", "Symptom", ("脐周疼痛",)),
    EntitySpec("反酸", "Evidence", "Symptom", ("反流",)),
    EntitySpec("烧心", "Evidence", "Symptom", ("胸骨后烧灼感",)),
    EntitySpec("黑便", "Evidence", "Symptom", ("柏油样便",)),
    EntitySpec("呕血", "Evidence", "Symptom", ("吐血",)),
    EntitySpec("便血", "Evidence", "Symptom", ("血便", "便中带血")),
    EntitySpec("腹泻", "Evidence", "Symptom", ("稀便", "大便次数增多")),
    EntitySpec("便秘", "Evidence", "Symptom", ("排便困难",)),
    EntitySpec("黄疸", "Evidence", "Symptom", ("皮肤巩膜黄染", "眼黄", "尿黄")),
    EntitySpec("恶心", "Evidence", "Symptom"),
    EntitySpec("呕吐", "Evidence", "Symptom"),
    EntitySpec("发热", "Evidence", "Symptom"),
    EntitySpec("体重下降", "Evidence", "Symptom", ("消瘦", "体重减轻")),
    EntitySpec("乏力", "Evidence", "Symptom"),
    EntitySpec("腹胀", "Evidence", "Symptom"),
    EntitySpec("黏液脓血便", "Evidence", "Symptom", ("粘液脓血便",)),
    EntitySpec("吞咽困难", "Evidence", "Symptom"),
    EntitySpec("肛周红肿", "Evidence", "Symptom", ("肛周红肿热痛",)),
    EntitySpec("局部红肿热痛", "Evidence", "Symptom", ("红肿热痛",), scope="外科/感染"),
    EntitySpec("无发热", "Evidence", "NegativeSymptom", ("未发热",)),
    EntitySpec("无呕吐", "Evidence", "NegativeSymptom", ("未呕吐",)),
    EntitySpec("无黑便", "Evidence", "NegativeSymptom", ("未见黑便",)),
    EntitySpec("无体重下降", "Evidence", "NegativeSymptom", ("无消瘦", "体重正常")),
    EntitySpec("无腹痛", "Evidence", "NegativeSymptom"),
    EntitySpec("无黄疸", "Evidence", "NegativeSymptom", ("无眼黄", "无尿黄", "无眼黄尿黄")),
    EntitySpec("既往肝病史", "Evidence", "History", ("肝病史", "乙肝史", "病毒性肝炎史")),
    EntitySpec("消化道出血史", "Evidence", "History", ("呕血黑便史",)),
    EntitySpec("手术史", "Evidence", "History", ("既往手术", "行手术治疗")),
    EntitySpec("肿瘤家族史", "Evidence", "History", ("家族肿瘤史", "癌症家族史")),
    EntitySpec("NSAIDs用药史", "Evidence", "Medication", ("NSAID", "非甾体抗炎药", "布洛芬")),
    EntitySpec("阿司匹林用药史", "Evidence", "Medication", ("阿司匹林",)),
    EntitySpec("抗凝药用药史", "Evidence", "Medication", ("抗凝药", "华法林", "利伐沙班")),
    EntitySpec("PPI用药史", "Evidence", "Medication", ("PPI", "质子泵抑制剂")),
    EntitySpec("饮酒", "Evidence", "RiskFactor", ("酒精", "长期饮酒")),
    EntitySpec("吸烟", "Evidence", "RiskFactor", ("长期吸烟",)),
    EntitySpec("不洁饮食", "Evidence", "RiskFactor", ("进食不洁",)),
    EntitySpec("WBC升高", "Evidence", "LabFinding", ("白细胞升高", "白细胞增多", "WBC")),
    EntitySpec("中性粒细胞比例升高", "Evidence", "LabFinding", ("NE%", "中性粒细胞升高")),
    EntitySpec("CRP升高", "Evidence", "LabFinding", ("C反应蛋白升高", "CRP")),
    EntitySpec("Hb下降", "Evidence", "LabFinding", ("血红蛋白下降", "血红蛋白降低", "贫血")),
    EntitySpec("ALT升高", "Evidence", "LabFinding", ("谷丙转氨酶升高", "ALT")),
    EntitySpec("AST升高", "Evidence", "LabFinding", ("谷草转氨酶升高", "AST")),
    EntitySpec("胆红素升高", "Evidence", "LabFinding", ("总胆红素升高", "直接胆红素升高", "胆红素")),
    EntitySpec("白蛋白降低", "Evidence", "LabFinding", ("低白蛋白", "白蛋白下降")),
    EntitySpec("凝血异常", "Evidence", "LabFinding", ("INR升高", "凝血功能障碍", "凝血")),
    EntitySpec("粪便潜血阳性", "Evidence", "LabFinding", ("便潜血阳性", "大便潜血阳性", "粪潜血阳性")),
    EntitySpec("幽门螺杆菌阳性", "Evidence", "LabFinding", ("HP阳性", "Hp阳性", "幽门螺杆菌感染")),
    EntitySpec("淀粉酶升高", "Evidence", "LabFinding", ("血淀粉酶升高", "淀粉酶")),
    EntitySpec("脂肪酶升高", "Evidence", "LabFinding", ("血脂肪酶升高", "脂肪酶")),
    EntitySpec("CEA升高", "Evidence", "LabFinding", ("CEA",)),
    EntitySpec("CA19-9升高", "Evidence", "LabFinding", ("CA19-9", "CA199")),
    EntitySpec("胃镜溃疡", "Evidence", "ExamFinding", ("胃镜提示溃疡", "胃溃疡")),
    EntitySpec("胃黏膜糜烂", "Evidence", "ExamFinding", ("胃黏膜糜烂", "胃镜糜烂")),
    EntitySpec("肠镜溃疡", "Evidence", "ExamFinding", ("肠镜提示溃疡", "纵行溃疡", "卵石样外观")),
    EntitySpec("结肠息肉", "Evidence", "ExamFinding", ("肠镜息肉", "息肉")),
    EntitySpec("肠壁增厚", "Evidence", "ExamFinding", ("肠壁稍增厚", "肠壁明显增厚")),
    EntitySpec("肠腔狭窄", "Evidence", "ExamFinding", ("狭窄", "肠狭窄")),
    EntitySpec("阑尾增粗", "Evidence", "ExamFinding", ("阑尾增粗", "阑尾肿大")),
    EntitySpec("阑尾壁血供增多", "Evidence", "ExamFinding", ("阑尾壁血供增多",)),
    EntitySpec("肠系膜淋巴结肿大", "Evidence", "ExamFinding", ("肠系膜淋巴结",)),
    EntitySpec("腹股沟淋巴结肿大", "Evidence", "ExamFinding", ("腹股沟淋巴结", "大腿内侧淋巴结", "大腿内侧淋巴结肿大"), scope="外科/感染"),
    EntitySpec("胆囊结石", "Evidence", "ExamFinding", ("胆囊结石", "胆石")),
    EntitySpec("胆管扩张", "Evidence", "ExamFinding", ("胆总管扩张", "胆道扩张")),
    EntitySpec("胰腺肿大", "Evidence", "ExamFinding", ("胰腺水肿", "胰腺增大")),
    EntitySpec("局部波动感", "Evidence", "PhysicalFinding", ("波动感",), scope="外科/肛肠"),
    EntitySpec("压痛", "Evidence", "PhysicalFinding", ("触痛", "腹部压痛")),
    EntitySpec("反跳痛", "Evidence", "PhysicalFinding", ("反跳痛",)),
    EntitySpec("肌紧张", "Evidence", "PhysicalFinding", ("腹肌紧张",)),
    EntitySpec("麦氏点压痛", "Evidence", "PhysicalFinding", ("麦氏点", "McBurney")),
    EntitySpec("墨菲征阳性", "Evidence", "PhysicalFinding", ("Murphy征阳性", "Murphy 征阳性")),
    EntitySpec("腹膜刺激征", "Evidence", "PhysicalFinding", ("腹膜刺激征",)),
    EntitySpec("病理腺癌", "Evidence", "PathologyFinding", ("腺癌", "病理提示腺癌")),
    EntitySpec("异型增生", "Evidence", "PathologyFinding", ("上皮内瘤变", "异型增生")),
    EntitySpec("肉芽肿", "Evidence", "PathologyFinding", ("非干酪性肉芽肿", "干酪样坏死")),
    EntitySpec("急性起病", "Evidence", "Course", ("急性", "突发", "起病急")),
    EntitySpec("慢性反复", "Evidence", "Course", ("慢性", "反复发作", "迁延")),
]


MECHANISM_SPECS: list[EntitySpec] = [
    EntitySpec("消化道出血状态", "Mechanism", "BleedingState", ("消化道出血", "失血")),
    EntitySpec("炎症活动状态", "Mechanism", "InflammationState", ("炎症活动", "炎症反应")),
    EntitySpec("感染性过程", "Mechanism", "InfectionState", ("感染", "化脓")),
    EntitySpec("胃酸相关刺激状态", "Mechanism", "AcidRelatedState", ("胃酸", "酸相关")),
    EntitySpec("黏膜损伤/溃疡形成倾向", "Mechanism", "MucosalInjuryState", ("黏膜损伤", "溃疡形成", "黏膜糜烂")),
    EntitySpec("肝细胞损伤", "Mechanism", "HepatocellularInjury", ("肝损伤", "肝细胞坏死")),
    EntitySpec("胆汁淤积", "Mechanism", "CholestasisState", ("胆汁淤积",)),
    EntitySpec("梗阻/狭窄风险", "Mechanism", "ObstructionRisk", ("梗阻", "狭窄")),
    EntitySpec("肿瘤风险提示状态", "Mechanism", "TumorRiskState", ("肿瘤风险", "癌变", "恶性")),
    EntitySpec("贫血/营养不良状态", "Mechanism", "AnemiaNutritionState", ("贫血", "营养不良", "低白蛋白")),
    EntitySpec("急腹症风险", "Mechanism", "AcuteAbdomenRisk", ("急腹症", "腹膜炎")),
    EntitySpec("局部脓肿/局部感染状态", "Mechanism", "LocalAbscessState", ("脓肿", "局部感染")),
    EntitySpec("非消化科核心范围状态", "Mechanism", "OutOfScopeState", ("蜂窝织炎", "皮肤软组织感染"), scope="非消化科"),
]


DECISION_SPECS: list[EntitySpec] = [
    EntitySpec("急性阑尾炎", "Decision", "Diagnosis", ("阑尾炎",), scope="消化外科/儿外科"),
    EntitySpec("肠系膜淋巴结炎", "Decision", "DifferentialDiagnosis", ("淋巴结炎",), scope="消化外科/儿外科"),
    EntitySpec("肛周脓肿", "Decision", "Diagnosis", ("肛门周围脓肿",), scope="肛肠/消化外科"),
    EntitySpec("下肢蜂窝织炎", "Decision", "Diagnosis", ("蜂窝织炎",), scope="非消化科/外科感染"),
    EntitySpec("消化道出血", "Decision", "Diagnosis", ("胃肠道出血",)),
    EntitySpec("上消化道出血", "Decision", "Diagnosis"),
    EntitySpec("下消化道出血", "Decision", "Diagnosis"),
    EntitySpec("胃食管反流病", "Decision", "Diagnosis", ("GERD", "反流性食管炎")),
    EntitySpec("消化性溃疡", "Decision", "Diagnosis", ("胃溃疡", "十二指肠溃疡")),
    EntitySpec("慢性胃炎", "Decision", "Diagnosis", ("胃炎",)),
    EntitySpec("胃癌", "Decision", "Diagnosis"),
    EntitySpec("结直肠癌", "Decision", "Diagnosis", ("大肠癌", "直肠癌", "结肠癌")),
    EntitySpec("炎症性肠病", "Decision", "Diagnosis", ("IBD",)),
    EntitySpec("克罗恩病", "Decision", "Diagnosis", ("Crohn", "CD")),
    EntitySpec("溃疡性结肠炎", "Decision", "Diagnosis", ("UC",)),
    EntitySpec("功能性胃肠病", "Decision", "Diagnosis", ("功能性消化不良", "肠易激综合征", "IBS")),
    EntitySpec("肠结核", "Decision", "DifferentialDiagnosis"),
    EntitySpec("结核性腹膜炎", "Decision", "DifferentialDiagnosis"),
    EntitySpec("肝硬化", "Decision", "Diagnosis"),
    EntitySpec("原发性肝癌", "Decision", "Diagnosis", ("肝癌",)),
    EntitySpec("药物性肝损伤", "Decision", "Diagnosis", ("DILI",)),
    EntitySpec("脂肪性肝病", "Decision", "Diagnosis", ("非酒精性脂肪性肝病", "脂肪肝")),
    EntitySpec("酒精性肝病", "Decision", "Diagnosis"),
    EntitySpec("肝衰竭", "Decision", "Diagnosis", ("急性肝衰竭",)),
    EntitySpec("胆囊炎", "Decision", "Diagnosis", ("急性胆囊炎",)),
    EntitySpec("胆管炎", "Decision", "Diagnosis"),
    EntitySpec("胰腺炎", "Decision", "Diagnosis", ("急性胰腺炎", "慢性胰腺炎")),
    EntitySpec("胰腺癌", "Decision", "Diagnosis"),
    EntitySpec("胃镜检查", "Decision", "RecommendedExam", ("胃镜",)),
    EntitySpec("肠镜检查", "Decision", "RecommendedExam", ("肠镜", "结肠镜")),
    EntitySpec("腹部超声", "Decision", "RecommendedExam", ("超声", "彩超", "B超")),
    EntitySpec("CT检查", "Decision", "RecommendedExam", ("CT", "腹部CT")),
    EntitySpec("MRI检查", "Decision", "RecommendedExam", ("MRI", "MRCP")),
    EntitySpec("血常规检查", "Decision", "RecommendedExam", ("血常规", "白细胞")),
    EntitySpec("CRP检查", "Decision", "RecommendedExam", ("快速CRP", "C反应蛋白")),
    EntitySpec("肝功能检查", "Decision", "RecommendedExam", ("肝功能",)),
    EntitySpec("粪便潜血检查", "Decision", "RecommendedExam", ("粪便潜血", "便潜血")),
    EntitySpec("幽门螺杆菌检测", "Decision", "RecommendedExam", ("HP检测", "幽门螺杆菌检测")),
    EntitySpec("病理活检", "Decision", "RecommendedExam", ("活检", "病理")),
    EntitySpec("住院观察", "Decision", "Management", ("收住入院", "住院")),
    EntitySpec("急诊处理", "Decision", "Management", ("急诊", "急诊就诊")),
    EntitySpec("外科评估", "Decision", "Management", ("外科", "手术评估")),
    EntitySpec("手术治疗", "Decision", "Management", ("手术", "切除术")),
    EntitySpec("内镜止血", "Decision", "Management", ("止血治疗",)),
    EntitySpec("抗感染治疗", "Decision", "Management", ("抗感染", "抗生素")),
    EntitySpec("PPI治疗", "Decision", "Management", ("质子泵抑制剂", "PPI")),
    EntitySpec("随访复查", "Decision", "Management", ("随访", "复查")),
    EntitySpec("消化内科", "Decision", "TriageDepartment"),
    EntitySpec("消化外科/胃肠外科", "Decision", "TriageDepartment", ("胃肠外科", "消化外科")),
    EntitySpec("肝病门诊", "Decision", "TriageDepartment"),
    EntitySpec("急诊", "Decision", "TriageDepartment"),
    EntitySpec("儿外科", "Decision", "TriageDepartment", ("新生儿外科", "小儿外科")),
    EntitySpec("肛肠外科", "Decision", "TriageDepartment", ("肛肠",)),
    EntitySpec("感染科/普外科", "Decision", "TriageDepartment", ("感染科", "普外科")),
    EntitySpec("补充发热信息", "Decision", "FollowupQuestion", ("是否发热",)),
    EntitySpec("补充黑便/呕血信息", "Decision", "FollowupQuestion", ("是否黑便", "是否呕血")),
    EntitySpec("补充腹痛演变信息", "Decision", "FollowupQuestion", ("腹痛是否转移", "疼痛是否加重")),
    EntitySpec("转出消化科核心范围", "Decision", "RejectOrRedirect", ("非消化科核心范围",), scope="非消化科"),
]


ALL_SPECS = EVIDENCE_SPECS + MECHANISM_SPECS + DECISION_SPECS
SPEC_BY_NAME = {spec.name: spec for spec in ALL_SPECS}


EVIDENCE_TO_MECHANISM: dict[str, list[str]] = {
    "黑便": ["消化道出血状态"],
    "呕血": ["消化道出血状态"],
    "便血": ["消化道出血状态"],
    "粪便潜血阳性": ["消化道出血状态"],
    "Hb下降": ["消化道出血状态", "贫血/营养不良状态"],
    "白蛋白降低": ["贫血/营养不良状态"],
    "体重下降": ["肿瘤风险提示状态", "贫血/营养不良状态"],
    "CRP升高": ["炎症活动状态", "感染性过程"],
    "WBC升高": ["炎症活动状态", "感染性过程"],
    "中性粒细胞比例升高": ["炎症活动状态", "感染性过程"],
    "发热": ["炎症活动状态", "感染性过程"],
    "腹痛": ["急腹症风险", "炎症活动状态"],
    "右下腹痛": ["急腹症风险", "炎症活动状态"],
    "脐周痛": ["急腹症风险"],
    "恶心": ["急腹症风险"],
    "呕吐": ["急腹症风险", "梗阻/狭窄风险"],
    "腹胀": ["梗阻/狭窄风险"],
    "反酸": ["胃酸相关刺激状态"],
    "烧心": ["胃酸相关刺激状态"],
    "NSAIDs用药史": ["黏膜损伤/溃疡形成倾向", "消化道出血状态"],
    "幽门螺杆菌阳性": ["黏膜损伤/溃疡形成倾向"],
    "胃镜溃疡": ["黏膜损伤/溃疡形成倾向"],
    "胃黏膜糜烂": ["黏膜损伤/溃疡形成倾向"],
    "肠镜溃疡": ["炎症活动状态", "黏膜损伤/溃疡形成倾向"],
    "肠壁增厚": ["炎症活动状态", "肿瘤风险提示状态"],
    "肠腔狭窄": ["梗阻/狭窄风险"],
    "胆囊结石": ["炎症活动状态", "胆汁淤积"],
    "胆管扩张": ["胆汁淤积", "梗阻/狭窄风险"],
    "黄疸": ["胆汁淤积", "肝细胞损伤"],
    "胆红素升高": ["胆汁淤积", "肝细胞损伤"],
    "ALT升高": ["肝细胞损伤"],
    "AST升高": ["肝细胞损伤"],
    "凝血异常": ["肝细胞损伤"],
    "淀粉酶升高": ["炎症活动状态"],
    "脂肪酶升高": ["炎症活动状态"],
    "CEA升高": ["肿瘤风险提示状态"],
    "CA19-9升高": ["肿瘤风险提示状态"],
    "病理腺癌": ["肿瘤风险提示状态"],
    "异型增生": ["肿瘤风险提示状态"],
    "反跳痛": ["急腹症风险"],
    "肌紧张": ["急腹症风险"],
    "麦氏点压痛": ["急腹症风险"],
    "墨菲征阳性": ["急腹症风险", "炎症活动状态"],
    "腹膜刺激征": ["急腹症风险"],
    "阑尾增粗": ["急腹症风险", "炎症活动状态"],
    "阑尾壁血供增多": ["急腹症风险", "炎症活动状态"],
    "肠系膜淋巴结肿大": ["炎症活动状态", "感染性过程"],
    "腹股沟淋巴结肿大": ["感染性过程", "局部脓肿/局部感染状态", "非消化科核心范围状态"],
    "肛周红肿": ["局部脓肿/局部感染状态", "感染性过程"],
    "局部红肿热痛": ["局部脓肿/局部感染状态", "感染性过程", "非消化科核心范围状态"],
    "局部波动感": ["局部脓肿/局部感染状态"],
}


NEGATIVE_TO_MECHANISM: dict[str, list[str]] = {
    "无发热": ["感染性过程", "炎症活动状态"],
    "无呕吐": ["梗阻/狭窄风险"],
    "无黑便": ["消化道出血状态"],
    "无体重下降": ["肿瘤风险提示状态", "贫血/营养不良状态"],
    "无腹痛": ["急腹症风险"],
    "无黄疸": ["胆汁淤积", "肝细胞损伤"],
}


MECHANISM_TO_DECISION: dict[str, list[str]] = {
    "消化道出血状态": ["消化道出血", "上消化道出血", "下消化道出血", "胃镜检查", "肠镜检查", "急诊处理"],
    "炎症活动状态": ["炎症性肠病", "克罗恩病", "溃疡性结肠炎", "急性阑尾炎", "肠系膜淋巴结炎", "胆囊炎", "胰腺炎", "CRP检查", "血常规检查"],
    "感染性过程": ["胆管炎", "肛周脓肿", "肠系膜淋巴结炎", "抗感染治疗"],
    "胃酸相关刺激状态": ["胃食管反流病", "消化性溃疡", "慢性胃炎", "PPI治疗", "胃镜检查"],
    "黏膜损伤/溃疡形成倾向": ["消化性溃疡", "慢性胃炎", "胃镜检查", "幽门螺杆菌检测", "PPI治疗"],
    "肝细胞损伤": ["药物性肝损伤", "脂肪性肝病", "酒精性肝病", "肝衰竭", "肝功能检查", "肝病门诊"],
    "胆汁淤积": ["胆管炎", "胆囊炎", "腹部超声", "CT检查", "MRI检查", "急诊处理"],
    "梗阻/狭窄风险": ["克罗恩病", "结直肠癌", "胰腺癌", "CT检查", "外科评估", "手术治疗"],
    "肿瘤风险提示状态": ["胃癌", "结直肠癌", "胰腺癌", "原发性肝癌", "病理活检", "CT检查", "肠镜检查", "胃镜检查"],
    "贫血/营养不良状态": ["消化道出血", "炎症性肠病", "胃癌", "结直肠癌", "血常规检查", "胃镜检查", "肠镜检查"],
    "急腹症风险": ["急性阑尾炎", "胆囊炎", "胰腺炎", "急诊处理", "外科评估", "腹部超声", "CT检查", "住院观察"],
    "局部脓肿/局部感染状态": ["肛周脓肿", "肛肠外科", "儿外科", "外科评估", "抗感染治疗", "手术治疗"],
    "非消化科核心范围状态": ["下肢蜂窝织炎", "感染科/普外科", "转出消化科核心范围", "抗感染治疗"],
}


DISEASE_TO_ACTION: dict[str, list[tuple[str, str]]] = {
    "急性阑尾炎": [("REQUIRES_EXAM", "腹部超声"), ("REQUIRES_EXAM", "血常规检查"), ("REQUIRES_EXAM", "CRP检查"), ("RECOMMENDS", "住院观察"), ("TRIAGE_TO", "儿外科"), ("TRIAGE_TO", "消化外科/胃肠外科")],
    "肠系膜淋巴结炎": [("REQUIRES_EXAM", "腹部超声"), ("REQUIRES_EXAM", "CRP检查"), ("RECOMMENDS", "随访复查"), ("TRIAGE_TO", "儿外科")],
    "肛周脓肿": [("RECOMMENDS", "外科评估"), ("RECOMMENDS", "手术治疗"), ("TRIAGE_TO", "肛肠外科"), ("TRIAGE_TO", "儿外科")],
    "下肢蜂窝织炎": [("RECOMMENDS", "抗感染治疗"), ("TRIAGE_TO", "感染科/普外科"), ("TRIAGE_TO", "儿外科")],
    "消化道出血": [("REQUIRES_EXAM", "血常规检查"), ("REQUIRES_EXAM", "胃镜检查"), ("TRIAGE_TO", "急诊")],
    "上消化道出血": [("REQUIRES_EXAM", "胃镜检查"), ("RECOMMENDS", "内镜止血"), ("TRIAGE_TO", "急诊")],
    "下消化道出血": [("REQUIRES_EXAM", "肠镜检查"), ("TRIAGE_TO", "消化内科")],
    "胃食管反流病": [("RECOMMENDS", "PPI治疗"), ("REQUIRES_EXAM", "胃镜检查"), ("TRIAGE_TO", "消化内科")],
    "消化性溃疡": [("REQUIRES_EXAM", "胃镜检查"), ("REQUIRES_EXAM", "幽门螺杆菌检测"), ("RECOMMENDS", "PPI治疗"), ("TRIAGE_TO", "消化内科")],
    "慢性胃炎": [("REQUIRES_EXAM", "胃镜检查"), ("REQUIRES_EXAM", "幽门螺杆菌检测"), ("TRIAGE_TO", "消化内科")],
    "胃癌": [("REQUIRES_EXAM", "胃镜检查"), ("REQUIRES_EXAM", "病理活检"), ("REQUIRES_EXAM", "CT检查"), ("TRIAGE_TO", "消化外科/胃肠外科")],
    "结直肠癌": [("REQUIRES_EXAM", "肠镜检查"), ("REQUIRES_EXAM", "病理活检"), ("REQUIRES_EXAM", "CT检查"), ("TRIAGE_TO", "消化外科/胃肠外科")],
    "炎症性肠病": [("REQUIRES_EXAM", "肠镜检查"), ("REQUIRES_EXAM", "病理活检"), ("TRIAGE_TO", "消化内科")],
    "克罗恩病": [("REQUIRES_EXAM", "肠镜检查"), ("REQUIRES_EXAM", "CT检查"), ("TRIAGE_TO", "消化内科"), ("TRIAGE_TO", "消化外科/胃肠外科")],
    "溃疡性结肠炎": [("REQUIRES_EXAM", "肠镜检查"), ("REQUIRES_EXAM", "病理活检"), ("TRIAGE_TO", "消化内科")],
    "肝硬化": [("REQUIRES_EXAM", "肝功能检查"), ("REQUIRES_EXAM", "腹部超声"), ("TRIAGE_TO", "肝病门诊")],
    "胆囊炎": [("REQUIRES_EXAM", "腹部超声"), ("RECOMMENDS", "外科评估"), ("TRIAGE_TO", "急诊")],
    "胆管炎": [("REQUIRES_EXAM", "腹部超声"), ("REQUIRES_EXAM", "MRI检查"), ("RECOMMENDS", "急诊处理"), ("TRIAGE_TO", "急诊")],
    "胰腺炎": [("REQUIRES_EXAM", "淀粉酶升高"), ("REQUIRES_EXAM", "脂肪酶升高"), ("REQUIRES_EXAM", "CT检查"), ("TRIAGE_TO", "急诊")],
}


RELATION_CONFIDENCE_WEIGHT = {
    "high": 1.0,
    "medium": 0.7,
    "low": 0.4,
}


def load_records(path: Path) -> list[dict]:
    records = []
    with path.open(encoding="utf-8") as f:
        for line_no, line in enumerate(f, 1):
            if not line.strip():
                continue
            obj = json.loads(line)
            if not obj.get("include_in_gastro_graph"):
                continue
            if obj.get("content_type") != "textbook":
                continue
            text = obj.get("text", "").strip()
            if not text:
                continue
            obj["_line_no"] = line_no
            records.append(obj)
    return records


def add_node(nodes: dict[str, Node], spec: EntitySpec, record_id: str | None = None) -> str:
    node_id = stable_id(spec.layer[:2].lower() + "_" + spec.type.lower(), spec.name)
    node = nodes.get(node_id)
    if not node:
        node = Node(
            node_id=node_id,
            name=spec.name,
            layer=spec.layer,
            type=spec.type,
            aliases=sorted(set(spec.aliases)),
            description=spec.description,
            scope=spec.scope,
            confidence=spec.confidence,
        )
        nodes[node_id] = node
    if record_id:
        node.source_records.add(record_id)
    return node_id


def add_edge(
    edges: dict[tuple[str, str, str], Edge],
    source: str,
    target: str,
    relation: str,
    record_id: str,
    evidence_text: str,
    confidence: str = "medium",
) -> None:
    key = (source, target, relation)
    edge = edges.get(key)
    if not edge:
        edge = Edge(source=source, target=target, relation=relation)
        edges[key] = edge
    edge.count += 1
    edge.weight_sum += RELATION_CONFIDENCE_WEIGHT.get(confidence, 0.7)
    edge.confidence_votes[confidence] += 1
    if evidence_text and len(edge.evidence_texts) < 5:
        edge.evidence_texts.append(evidence_text)
    edge.source_records.add(record_id)


def detect_specs(text: str, specs: Iterable[EntitySpec]) -> dict[str, list[str]]:
    text_norm = normalize_text(text)
    detected = {}
    for spec in specs:
        hits = [term for term in spec.all_terms if term and normalize_text(term) in text_norm]
        if hits:
            detected[spec.name] = hits
    return detected


def relation_confidence_from_sentence(sentence: str, source_name: str, target_name: str) -> str:
    strong_markers = ("诊断", "提示", "主要表现", "特征", "确诊", "推荐", "建议", "应", "需要", "有助于")
    weak_markers = ("可见", "可伴", "可能", "考虑", "鉴别")
    if any(marker in sentence for marker in strong_markers):
        return "high"
    if any(marker in sentence for marker in weak_markers):
        return "medium"
    if source_name in sentence and target_name in sentence:
        return "medium"
    return "low"


def build_graph(records: list[dict]) -> tuple[dict[str, Node], dict[tuple[str, str, str], Edge], list[dict]]:
    nodes: dict[str, Node] = {}
    edges: dict[tuple[str, str, str], Edge] = {}
    docs = []

    # Keep schema nodes available even if a textbook chapter does not mention
    # them literally. Case inference then remains schema-complete.
    for spec in ALL_SPECS:
        add_node(nodes, spec)

    for obj in records:
        record_id = obj.get("record_id") or f"line_{obj['_line_no']}"
        text = obj["text"]
        title_parts = [obj.get("book_title") or obj.get("source_file", ""), obj.get("chapter", ""), obj.get("section", "")]
        title = " / ".join([p for p in title_parts if p])
        metadata = {
            "record_id": record_id,
            "book_title": obj.get("book_title"),
            "source_file": obj.get("source_file"),
            "chapter": obj.get("chapter"),
            "section": obj.get("section"),
            "subsection": obj.get("subsection"),
            "page_start": obj.get("page_start"),
            "page_end": obj.get("page_end"),
            "content_type": obj.get("content_type"),
        }
        docs.append({"id": record_id, "text": text, "title": title, "metadata": metadata})

        detected_evidence = detect_specs(text, EVIDENCE_SPECS)
        detected_mechanisms = detect_specs(text, MECHANISM_SPECS)
        detected_decisions = detect_specs(text, DECISION_SPECS)

        evidence_ids = {}
        mechanism_ids = {}
        decision_ids = {}

        for name in detected_evidence:
            evidence_ids[name] = add_node(nodes, SPEC_BY_NAME[name], record_id)
        for name in detected_mechanisms:
            mechanism_ids[name] = add_node(nodes, SPEC_BY_NAME[name], record_id)
        for name in detected_decisions:
            decision_ids[name] = add_node(nodes, SPEC_BY_NAME[name], record_id)

        # Sentence-level co-occurrence catches explicit textbook claims.
        for sentence in split_sentences(text):
            s_evidence = detect_specs(sentence, EVIDENCE_SPECS)
            s_mechanisms = detect_specs(sentence, MECHANISM_SPECS)
            s_decisions = detect_specs(sentence, DECISION_SPECS)
            for e_name in s_evidence:
                evidence_ids.setdefault(e_name, add_node(nodes, SPEC_BY_NAME[e_name], record_id))
            for m_name in s_mechanisms:
                mechanism_ids.setdefault(m_name, add_node(nodes, SPEC_BY_NAME[m_name], record_id))
            for d_name in s_decisions:
                decision_ids.setdefault(d_name, add_node(nodes, SPEC_BY_NAME[d_name], record_id))
            for e_name in s_evidence:
                for m_name in s_mechanisms:
                    conf = relation_confidence_from_sentence(sentence, e_name, m_name)
                    add_edge(edges, evidence_ids[e_name], mechanism_ids[m_name], "SUPPORTS", record_id, sentence, conf)
            for m_name in s_mechanisms:
                for d_name in s_decisions:
                    relation = "REQUIRES_EXAM" if SPEC_BY_NAME[d_name].type == "RecommendedExam" else "POINTS_TO"
                    if SPEC_BY_NAME[d_name].type == "Management":
                        relation = "RECOMMENDS"
                    if SPEC_BY_NAME[d_name].type == "TriageDepartment":
                        relation = "TRIAGE_TO"
                    conf = relation_confidence_from_sentence(sentence, m_name, d_name)
                    add_edge(edges, mechanism_ids[m_name], decision_ids[d_name], relation, record_id, sentence, conf)

    add_schema_edges(nodes, edges)

    return nodes, edges, docs


def add_schema_edges(nodes: dict[str, Node], edges: dict[tuple[str, str, str], Edge]) -> None:
    name_to_id = {node.name: node_id for node_id, node in nodes.items()}

    for evidence_name, mechanism_names in EVIDENCE_TO_MECHANISM.items():
        source = name_to_id[evidence_name]
        for mechanism_name in mechanism_names:
            add_edge(
                edges,
                source,
                name_to_id[mechanism_name],
                "SUPPORTS",
                "SCHEMA",
                f"schema_mapping: {evidence_name} -> {mechanism_name}",
                "medium",
            )

    for evidence_name, mechanism_names in NEGATIVE_TO_MECHANISM.items():
        source = name_to_id[evidence_name]
        for mechanism_name in mechanism_names:
            add_edge(
                edges,
                source,
                name_to_id[mechanism_name],
                "NEGATES",
                "SCHEMA",
                f"schema_mapping: {evidence_name} -| {mechanism_name}",
                "medium",
            )

    for mechanism_name, decision_names in MECHANISM_TO_DECISION.items():
        source = name_to_id[mechanism_name]
        for decision_name in decision_names:
            spec = SPEC_BY_NAME.get(decision_name)
            if not spec:
                continue
            relation = "POINTS_TO"
            if spec.type == "RecommendedExam":
                relation = "REQUIRES_EXAM"
            elif spec.type == "Management":
                relation = "RECOMMENDS"
            elif spec.type == "TriageDepartment":
                relation = "TRIAGE_TO"
            elif spec.type == "RejectOrRedirect":
                relation = "REDIRECTS_TO"
            add_edge(
                edges,
                source,
                name_to_id[decision_name],
                relation,
                "SCHEMA",
                f"schema_mapping: {mechanism_name} -> {decision_name}",
                "medium",
            )

    for disease_name, actions in DISEASE_TO_ACTION.items():
        if disease_name not in name_to_id:
            continue
        disease_id = name_to_id[disease_name]
        for relation, action_name in actions:
            if action_name not in name_to_id:
                continue
            add_edge(
                edges,
                disease_id,
                name_to_id[action_name],
                relation,
                "SCHEMA",
                f"schema_mapping: {disease_name} -> {action_name}",
                "medium",
            )


def edge_confidence(edge: Edge) -> str:
    if not edge.confidence_votes:
        return "medium"
    return edge.confidence_votes.most_common(1)[0][0]


def edge_weight(edge: Edge) -> float:
    # Cap repeated mentions so one verbose chapter does not dominate the graph.
    if edge.count == 0:
        return 0.0
    base = edge.weight_sum / edge.count
    repetition_bonus = min(0.25, edge.count / 100)
    return round(min(1.0, base + repetition_bonus), 4)


def write_jsonl(path: Path, rows: Iterable[dict]) -> None:
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def write_outputs(output: Path, nodes: dict[str, Node], edges: dict[tuple[str, str, str], Edge], docs: list[dict]) -> None:
    local_dir = output / "local"
    neo4j_dir = output / "neo4j"
    schema_dir = output / "schema"
    prompts_dir = output / "prompts"
    for d in (local_dir, neo4j_dir, schema_dir, prompts_dir):
        d.mkdir(parents=True, exist_ok=True)

    node_rows = []
    for node in sorted(nodes.values(), key=lambda n: (n.layer, n.type, n.name)):
        node_rows.append(
            {
                "node_id": node.node_id,
                "name": node.name,
                "layer": node.layer,
                "type": node.type,
                "aliases": node.aliases,
                "description": node.description,
                "scope": node.scope,
                "confidence": node.confidence,
                "source_record_count": len(node.source_records),
                "source_records": sorted(node.source_records)[:50],
            }
        )

    edge_rows = []
    for edge in sorted(edges.values(), key=lambda e: (e.relation, e.source, e.target)):
        edge_rows.append(
            {
                "source": edge.source,
                "target": edge.target,
                "relation": edge.relation,
                "weight": edge_weight(edge),
                "confidence": edge_confidence(edge),
                "count": edge.count,
                "evidence_text": edge.evidence_texts[0] if edge.evidence_texts else "",
                "evidence_texts": edge.evidence_texts,
                "source_records": sorted(edge.source_records)[:50],
            }
        )

    write_jsonl(local_dir / "nodes.jsonl", node_rows)
    write_jsonl(local_dir / "edges.jsonl", edge_rows)

    with (local_dir / "node_index.json").open("w", encoding="utf-8") as f:
        alias_index = defaultdict(list)
        for node in node_rows:
            terms = [node["name"], *node["aliases"]]
            for term in terms:
                alias_index[term].append(node["node_id"])
        json.dump(alias_index, f, ensure_ascii=False, indent=2)

    with (local_dir / "gastro_docs.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["id", "title", "text", "metadata"])
        writer.writeheader()
        for doc in docs:
            writer.writerow(
                {
                    "id": doc["id"],
                    "title": doc["title"],
                    "text": doc["text"],
                    "metadata": json.dumps(doc["metadata"], ensure_ascii=False),
                }
            )

    with (neo4j_dir / "nodes.csv").open("w", encoding="utf-8", newline="") as f:
        fieldnames = [
            "node_id:ID",
            "name",
            "layer",
            "type",
            "aliases",
            "description",
            "scope",
            "confidence",
            "source_record_count:int",
            ":LABEL",
        ]
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for node in node_rows:
            labels = f"KGNode;{neo4j_safe_label(node['layer'])};{neo4j_safe_label(node['type'])}"
            writer.writerow(
                {
                    "node_id:ID": node["node_id"],
                    "name": node["name"],
                    "layer": node["layer"],
                    "type": node["type"],
                    "aliases": "|".join(node["aliases"]),
                    "description": node["description"],
                    "scope": node["scope"],
                    "confidence": node["confidence"],
                    "source_record_count:int": node["source_record_count"],
                    ":LABEL": labels,
                }
            )

    with (neo4j_dir / "relationships.csv").open("w", encoding="utf-8", newline="") as f:
        fieldnames = [
            ":START_ID",
            ":END_ID",
            ":TYPE",
            "relation",
            "weight:float",
            "confidence",
            "count:int",
            "evidence_text",
            "source_records",
        ]
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for edge in edge_rows:
            writer.writerow(
                {
                    ":START_ID": edge["source"],
                    ":END_ID": edge["target"],
                    ":TYPE": edge["relation"],
                    "relation": edge["relation"],
                    "weight:float": edge["weight"],
                    "confidence": edge["confidence"],
                    "count:int": edge["count"],
                    "evidence_text": edge["evidence_text"],
                    "source_records": "|".join(edge["source_records"]),
                }
            )

    with (neo4j_dir / "import.cypher").open("w", encoding="utf-8") as f:
        f.write(
            """// Put nodes.csv and relationships.csv into Neo4j import directory, then run:
LOAD CSV WITH HEADERS FROM 'file:///nodes.csv' AS row
MERGE (n:KGNode {node_id: row.`node_id:ID`})
SET n.name = row.name,
    n.layer = row.layer,
    n.type = row.type,
    n.aliases = split(coalesce(row.aliases, ''), '|'),
    n.description = row.description,
    n.scope = row.scope,
    n.confidence = row.confidence,
    n.source_record_count = toInteger(row.`source_record_count:int`);

LOAD CSV WITH HEADERS FROM 'file:///relationships.csv' AS row
MATCH (s:KGNode {node_id: row.`:START_ID`})
MATCH (t:KGNode {node_id: row.`:END_ID`})
CALL apoc.create.relationship(
  s,
  row.`:TYPE`,
  {
    relation: row.relation,
    weight: toFloat(row.`weight:float`),
    confidence: row.confidence,
    count: toInteger(row.`count:int`),
    evidence_text: row.evidence_text,
    source_records: split(coalesce(row.source_records, ''), '|')
  },
  t
) YIELD rel
RETURN count(rel);
"""
        )

    layer_counts = Counter(n.layer for n in nodes.values())
    type_counts = Counter(f"{n.layer}.{n.type}" for n in nodes.values())
    relation_counts = Counter(e.relation for e in edges.values())
    summary = {
        "node_count": len(nodes),
        "edge_count": len(edges),
        "document_count": len(docs),
        "layer_counts": dict(layer_counts),
        "type_counts": dict(type_counts),
        "relation_counts": dict(relation_counts),
        "outputs": {
            "local_nodes": str(local_dir / "nodes.jsonl"),
            "local_edges": str(local_dir / "edges.jsonl"),
            "local_docs_csv": str(local_dir / "gastro_docs.csv"),
            "neo4j_nodes": str(neo4j_dir / "nodes.csv"),
            "neo4j_relationships": str(neo4j_dir / "relationships.csv"),
            "neo4j_import_cypher": str(neo4j_dir / "import.cypher"),
        },
    }
    with (local_dir / "graph_summary.json").open("w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    records = load_records(args.input)
    nodes, edges, docs = build_graph(records)
    write_outputs(args.output, nodes, edges, docs)
    print(json.dumps({
        "records": len(records),
        "nodes": len(nodes),
        "edges": len(edges),
        "output": str(args.output),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
