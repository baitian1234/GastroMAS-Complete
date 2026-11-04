"""Copy-preserving ChestMAS import and conservative bilingual terminology.

Aliases are a runtime dictionary, not additional clinical evidence. The imported
English node IDs, names, source support and document bytes remain unchanged.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .graph import GraphSnapshot


CHESTMAS_COUNTS = (195, 388, 2667)
ALIAS_VERSION = "chestmas-zh-aliases-v1"

# Only direct translations/synonyms belong here. Do not infer a diagnosis from
# a symptom (or equate a radiographic finding with its possible cause).
CHINESE_ALIASES: dict[str, tuple[str, ...]] = {
    "cough": ("咳嗽",),
    "fever": ("发热", "发烧"),
    "chest pain": ("胸痛",),
    "chills": ("寒战",),
    "cyanosis": ("发绀", "紫绀"),
    "dyspnea": ("呼吸困难", "气促"),
    "fatigue": ("乏力", "疲劳"),
    "hemoptysis": ("咯血",),
    "night sweats": ("盗汗",),
    "pleuritic chest pain": ("胸膜性胸痛", "胸膜炎性胸痛"),
    "purulent sputum": ("脓痰",),
    "sputum production": ("咳痰",),
    "tachycardia": ("心动过速",),
    "tachypnea": ("呼吸急促", "呼吸增快"),
    "weight loss": ("体重下降", "体重减轻", "消瘦"),
    "wheezing": ("喘鸣",),
    "absence of cough": ("无咳嗽", "否认咳嗽", "没有咳嗽"),
    "no fever": ("无发热", "无发烧", "否认发热", "没有发热"),
    "no dyspnea": ("无呼吸困难", "否认呼吸困难"),
    "no weight loss": ("无体重下降", "无体重减轻", "否认消瘦"),
    "acute onset": ("急性起病", "急性发作"),
    "chronic course": ("慢性病程",),
    "insidious onset": ("隐匿起病", "隐匿性起病"),
    "recurrent episodes": ("反复发作",),
    "COPD history": ("慢阻肺病史", "慢性阻塞性肺疾病史"),
    "prior malignancy": ("恶性肿瘤病史",),
    "prior pneumonia": ("既往肺炎", "肺炎病史"),
    "prior tuberculosis": ("结核病史", "既往肺结核"),
    "anemia": ("贫血",),
    "elevated BNP": ("BNP升高", "脑钠肽升高"),
    "elevated D-dimer": ("D-二聚体升高", "D二聚体升高"),
    "elevated WBC": ("白细胞升高", "白细胞计数升高"),
    "hypoxemia": ("低氧血症",),
    "positive AFB smear": ("抗酸杆菌涂片阳性", "痰抗酸染色阳性"),
    "positive sputum culture": ("痰培养阳性",),
    "adenocarcinoma": ("腺癌",),
    "caseating necrosis": ("干酪样坏死",),
    "granuloma": ("肉芽肿",),
    "malignant cells": ("恶性细胞",),
    "small cell carcinoma": ("小细胞癌",),
    "squamous cell carcinoma": ("鳞状细胞癌", "鳞癌"),
    "crackles": ("湿啰音", "爆裂音"),
    "decreased breath sounds": ("呼吸音减弱",),
    "dullness to percussion": ("叩诊浊音",),
    "egophony": ("羊鸣音",),
    "increased tactile fremitus": ("语颤增强",),
    "pleural friction rub": ("胸膜摩擦音",),
    "rhonchi": ("干啰音",),
    "tracheal deviation": ("气管偏移", "气管移位"),
    "wheezes on auscultation": ("听诊哮鸣音", "哮鸣音"),
    "Kerley lines": ("Kerley线", "克氏线"),
    "air bronchogram": ("空气支气管征", "支气管充气征"),
    "air-fluid level": ("气液平面", "液气平面"),
    "air-space opacity": ("气腔阴影", "肺泡性阴影"),
    "apical opacity": ("肺尖阴影",),
    "cardiomegaly": ("心影增大", "心脏增大"),
    "cavitary lesion": ("空洞性病变", "肺空洞"),
    "consolidation": ("肺实变", "实变"),
    "eggshell calcification": ("蛋壳样钙化",),
    "elevated hemidiaphragm": ("膈肌抬高", "膈顶抬高"),
    "flattened diaphragm": ("膈肌变平",),
    "ground-glass opacity": ("磨玻璃影", "磨玻璃密度影"),
    "hilar enlargement": ("肺门增大",),
    "hydropneumothorax": ("液气胸",),
    "hyperlucency": ("透亮度增高",),
    "lobar collapse": ("肺叶不张",),
    "mediastinal mass": ("纵隔肿块",),
    "miliary pattern": ("粟粒样影", "粟粒状影"),
    "nodular pattern": ("结节样影",),
    "oligemia": ("肺血减少",),
    "perihilar infiltrates": ("肺门周围浸润影",),
    "pleural calcification": ("胸膜钙化",),
    "pleural effusion": ("胸腔积液", "胸水"),
    "pleural thickening": ("胸膜增厚",),
    "pneumomediastinum": ("纵隔气肿",),
    "pneumothorax": ("气胸",),
    "pulmonary mass": ("肺肿块", "肺部肿块"),
    "pulmonary nodule": ("肺结节", "肺部结节"),
    "reticular pattern": ("网状影",),
    "reticulonodular pattern": ("网状结节影",),
    "rib fracture": ("肋骨骨折",),
    "segmental collapse": ("肺段不张",),
    "silhouette sign": ("轮廓征",),
    "subcutaneous emphysema": ("皮下气肿",),
    "volume loss": ("肺容积减小", "肺容积缩小"),
    "widened mediastinum": ("纵隔增宽",),
    "TB contact": ("结核接触史",),
    "asbestos exposure": ("石棉暴露",),
    "chest trauma": ("胸部外伤", "胸部创伤"),
    "immunosuppression": ("免疫抑制",),
    "occupational dust exposure": ("职业粉尘暴露",),
    "prolonged immobilization": ("长期卧床", "长期制动"),
    "recent surgery": ("近期手术",),
    "smoking": ("吸烟",),
    "air-space filling state": ("气腔充填状态",),
    "airway obstruction state": ("气道阻塞状态",),
    "atelectasis state": ("肺不张状态",),
    "cardiac process": ("心源性过程",),
    "infection-inflammation state": ("感染炎症状态",),
    "interstitial process": ("间质性过程",),
    "mediastinal process": ("纵隔病变过程",),
    "neoplasm process": ("肿瘤性过程",),
    "pleural process": ("胸膜病变过程",),
    "trauma process": ("创伤性过程",),
    "vascular process": ("血管性过程",),
    "pneumonia": ("肺炎",),
    "pulmonology": ("呼吸内科", "呼吸科"),
    "thoracic surgery": ("胸外科",),
    "radiology": ("放射科", "影像科"),
    "cardiology": ("心内科", "心血管内科"),
    "emergency department": ("急诊科",),
    "infectious disease": ("感染科",),
    "oncology": ("肿瘤科",),
}


def augment_aliases(
    nodes: dict[str, dict[str, Any]], aliases: dict[str, tuple[str, ...]]
) -> dict[str, tuple[str, ...]]:
    """Add unambiguous translations only for nodes present in this snapshot."""
    result = dict(aliases)
    for node_id, node in nodes.items():
        for alias in CHINESE_ALIASES.get(node["name"], ()):
            existing = result.get(alias, ())
            result[alias] = tuple(dict.fromkeys((*existing, node_id)))
    return result


def expand_query(text: str) -> str:
    """Append canonical query terms without asserting additional case evidence."""
    from .graph import alias_spans

    canonical = [
        name for name, aliases in CHINESE_ALIASES.items()
        if any(alias_spans(text, alias) for alias in aliases)
    ]
    return " ".join([text, *canonical]) if canonical else text


def import_chestmas_snapshot(
    delivery_dir: Path,
    output_dir: Path,
    *,
    expected_counts: tuple[int, int, int] = CHESTMAS_COUNTS,
) -> "GraphSnapshot":
    """Validate and atomically publish a new snapshot, or accept an exact rerun.

    Existing different snapshots are never overwritten. No source is rewritten;
    only the derived summary paths and manifest are generated locally.
    """
    from .graph import GraphSnapshot, GraphSnapshotError, SNAPSHOT_FILES

    delivery = Path(delivery_dir).resolve()
    source = delivery / "kg" / "local"
    destination = Path(output_dir).absolute()
    if delivery == destination.resolve() or delivery in destination.resolve().parents:
        raise GraphSnapshotError("KG_IMPORT_DESTINATION_INVALID", "destination must be outside the delivery source")
    names = ("nodes.jsonl", "edges.jsonl", "node_index.json", "chest_docs.csv", "graph_summary.json")
    try:
        contents = {name: (source / name).read_bytes() for name in names}
        summary = json.loads(contents["graph_summary.json"])
    except (OSError, ValueError) as exc:
        raise GraphSnapshotError("KG_SNAPSHOT_MISSING", "ChestMAS source is incomplete or malformed") from exc
    if not isinstance(summary, dict):
        raise GraphSnapshotError("KG_SUMMARY_INVALID", "ChestMAS summary must be an object")
    source_hashes = {name: hashlib.sha256(value).hexdigest() for name, value in contents.items()}
    version_hash = hashlib.sha256(json.dumps(source_hashes, sort_keys=True).encode()).hexdigest()[:16]
    # Keep counts and non-path source metadata, but never reproduce stale paths.
    summary.pop("outputs", None)
    summary.pop("current_kg", None)
    summary["domain"] = "chest"
    summary["outputs"] = {"local_nodes": "nodes.jsonl", "local_edges": "edges.jsonl", "local_docs_csv": "gastro_docs.csv"}

    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".chestmas-import-", dir=destination.parent) as temporary:
        staging = Path(temporary) / "snapshot"
        staging.mkdir()
        for name in ("nodes.jsonl", "edges.jsonl", "node_index.json"):
            (staging / name).write_bytes(contents[name])
        (staging / "gastro_docs.csv").write_bytes(contents["chest_docs.csv"])
        _write_json(staging / "graph_summary.json", summary)
        counts = dict(zip(("nodes", "edges", "documents"), expected_counts, strict=True))
        manifest = {
            "manifest_version": 1, "version": f"chestmas-v1-{version_hash}",
            "domain": "chest", "counts": counts,
            "sha256": {name: hashlib.sha256((staging / name).read_bytes()).hexdigest() for name in sorted(SNAPSHOT_FILES)},
            "source": "ChestMAS-Delivery/kg/local", "source_sha256": source_hashes,
            "document_compatibility_name": {"gastro_docs.csv": "chest_docs.csv"},
            "runtime_alias_version": ALIAS_VERSION,
        }
        _write_json(staging / "manifest.json", manifest)
        graph = GraphSnapshot.load(staging)
        manifest["source_coverage"] = _verify_source_references(graph, contents["chest_docs.csv"])
        _write_json(staging / "manifest.json", manifest)
        if destination.exists():
            existing = GraphSnapshot.load(destination)
            if (destination / "manifest.json").read_bytes() != (staging / "manifest.json").read_bytes():
                raise GraphSnapshotError("KG_IMPORT_DESTINATION_EXISTS", "destination already contains a different snapshot")
            return existing
        os.rename(staging, destination)
    return GraphSnapshot.load(destination)


def _verify_source_references(graph: "GraphSnapshot", document_bytes: bytes) -> dict[str, int]:
    from .graph import GraphSnapshotError

    documents: set[str] = set()
    try:
        for row in csv.DictReader(io.StringIO(document_bytes.decode("utf-8"))):
            metadata = json.loads(row["metadata"])
            if not row["id"] or row["id"] in documents or not row["title"] or not row["text"]:
                raise ValueError("invalid document identity")
            if not isinstance(metadata, dict) or metadata.get("record_id") != row["id"]:
                raise ValueError("invalid document metadata identity")
            if not metadata.get("book_title") or any(type(metadata.get(key)) is not int or metadata[key] < 1 for key in ("page_start", "page_end")):
                raise ValueError("missing textbook page provenance")
            if metadata["page_end"] < metadata["page_start"]:
                raise ValueError("invalid page range")
            documents.add(row["id"])
    except (ValueError, UnicodeError, KeyError, csv.Error) as exc:
        raise GraphSnapshotError("KG_DOCUMENTS_INVALID", "ChestMAS document provenance is invalid") from exc
    for row in (*graph.nodes.values(), *graph.edges):
        refs = row.get("source_records", [])
        if not isinstance(refs, list) or any(not isinstance(ref, str) or ref not in documents | {"SCHEMA"} for ref in refs):
            raise GraphSnapshotError("KG_SOURCE_REFERENCE_INVALID", "node or edge has unresolved document support")
    return {
        "nodes_without_document_support": sum(not any(ref in documents for ref in node.get("source_records", [])) for node in graph.nodes.values()),
        "schema_only_edges": sum(edge.get("source_records") == ["SCHEMA"] for edge in graph.edges),
        "document_supported_edges": sum(any(ref in documents for ref in edge.get("source_records", [])) for edge in graph.edges),
    }


def _write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
