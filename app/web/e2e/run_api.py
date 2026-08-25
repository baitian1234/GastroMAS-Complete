#!/usr/bin/env python3
"""Start an isolated real GastroAgent API for Playwright."""

from __future__ import annotations

import os
import re
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Callable

import uvicorn
from pydantic import SecretStr


DEFAULT_BACKEND = Path(__file__).resolve().parents[2] / "backend"
BACKEND_ROOT = Path(
    os.environ.get("GASTROMAS_E2E_BACKEND_ROOT", DEFAULT_BACKEND)
).resolve()
sys.path.insert(0, str(BACKEND_ROOT))

from gastromas_api.agent.runtime import (  # noqa: E402
    AnalysisProvenance,
    AnalysisResult,
    CriticActions,
    CriticStageOutput,
    DiagnosisStageOutput,
    EvidenceNode,
    EvidenceStageOutput,
    MechanismItem,
    MechanismStageOutput,
    ReasoningPath,
)
from gastromas_api.agent.kg_only import KgOnlyRuntime  # noqa: E402
from gastromas_api.config import Settings  # noqa: E402
from gastromas_api.auth import hash_password  # noqa: E402
from gastromas_api.main import create_app  # noqa: E402
from gastromas_api.repository import Repository  # noqa: E402
from gastromas_api.runtime_factory import RuntimeBundle  # noqa: E402


class _E2EGraph:
    version = "e2e-deterministic-graph-v1"
    nodes = (None,) * 348
    edges = (None,) * 1_599
    document_count = 2_591

    @staticmethod
    def score_paths(_text: str) -> dict[str, list[object]]:
        return {
            "evidence_hits": [object()],
            "mechanisms": [object()],
            "decisions": [object()],
        }


class _E2EIndex:
    manifest = SimpleNamespace(
        version="e2e-deterministic-index-v1",
        embedder="e2e-deterministic-embedder-v1",
        counts={"text_units": 2_591, "entities": 348, "communities": 37},
    )

    @staticmethod
    def search(_text: str, _limits: object) -> dict[str, list[object]]:
        return {
            "text_units": [object()],
            "entities": [object()],
            "communities": [object()],
        }


class _E2ERuntime(KgOnlyRuntime):
    def run(
        self,
        case: object,
        progress: Callable[[str, int], None],
    ) -> AnalysisResult:
        case_id = str(getattr(case, "case_id"))
        case_text = str(getattr(case, "case_text"))
        department = _department_for_case(case_text)
        diagnoses, differentials, exams, management = _clinical_summary_for_case(
            case_text,
            department,
        )
        for stage, value in (
            ("retrieving", 10), ("evidence", 25), ("mechanism", 50),
            ("diagnosis", 72), ("critic", 90), ("finalizing", 95),
        ):
            progress(stage, value)
        actions = CriticActions()
        return AnalysisResult(
            case_id=case_id,
            evidence=EvidenceStageOutput(
                evidence_nodes=[EvidenceNode(
                    name="患者主诉",
                    type="Symptom",
                    polarity="positive",
                    source_span=case_text[:500],
                    confidence=0.9,
                )],
                missing_key_evidence=[],
            ),
            mechanisms=MechanismStageOutput(
                mechanisms=[MechanismItem(
                    name="待临床评估",
                    score=0.7,
                    supporting_evidence=["患者主诉"],
                    conflicting_evidence=[],
                    reason="根据患者主诉建议由对应科室进一步评估。",
                )],
                uncertainties=[],
            ),
            decisions=DiagnosisStageOutput(
                diagnoses=diagnoses,
                differential_diagnoses=differentials,
                recommended_exams=exams,
                management=management,
                triage_departments=[department],
                reasoning_paths=[ReasoningPath(
                    evidence=["患者主诉"],
                    mechanism="待临床评估",
                    decision=f"建议前往{department}",
                    confidence=0.7,
                )],
            ),
            critic=CriticStageOutput(
                flags=[], missing_info=[], actions=actions, can_conclude=True,
            ),
            review_recommendations=actions,
            needs_clinician_review=False,
            provenance=AnalysisProvenance(
                agent_version="e2e-agent-v1",
                prompt_version="e2e-prompt-v1",
                provider="deterministic-e2e",
                provider_model="deterministic-e2e",
                provider_api_version="e2e-v1",
                kg_version=_E2EGraph.version,
                index_version=_E2EIndex.manifest.version,
                embedder_version=_E2EIndex.manifest.embedder,
                retrieval_used=False,
            ),
            knowledge_citations=[],
            generated_at=datetime.now(UTC),
        )


def _department_for_case(case_text: str) -> str:
    keyword_routes = (
        (("语言发育迟缓", "注意力不集中", "多动", "孤独症"), "发育行为儿科"),
        (("先天性心脏病", "心脏杂音", "紫绀"), "心脏中心"),
        (("排尿疼痛", "血尿", "遗尿", "包茎"), "小儿泌尿科"),
        (("头部外伤", "脑积水", "颅内占位"), "神经外科"),
        (("皮疹", "湿疹", "皮肤瘙痒"), "皮肤科"),
        (("泡沫尿", "眼睑浮肿", "关节肿痛"), "肾脏/风湿免疫科"),
        (("跛行", "膝关节", "脊柱侧弯"), "骨科"),
        (("运动发育落后", "术后康复", "康复训练"), "康复科"),
        (("新生儿肠梗阻", "出生后腹胀", "先天性消化道畸形"), "新生儿外科"),
        (("烧伤", "唇裂", "瘢痕修复"), "整形烧伤科"),
        (("抽搐", "癫痫", "反复头痛"), "神经内科"),
        (("反复咳嗽", "喘息", "肺炎"), "小儿呼吸科"),
        (("贫血", "不明原因淤青", "血液肿瘤"), "血液肿瘤科"),
        (("身材矮小", "性早熟", "糖尿病"), "内分泌遗传代谢科"),
        (("食物过敏", "过敏性鼻炎", "荨麻疹"), "过敏免疫科"),
        (("鼻塞", "听力下降", "打鼾"), "耳鼻咽喉科"),
        (("视力下降", "近视", "弱视"), "小儿眼科"),
        (("牙痛", "龋齿", "口腔"), "口腔科"),
        (("中医调理", "中医科"), "中医科"),
        (("胸壁凹陷", "漏斗胸", "胸腔肿物"), "胸外科"),
        (("心律不齐", "心悸", "心肌炎"), "心血管内科"),
        (("右下腹", "阑尾", "疝气"), "小儿普外科"),
    )
    for keywords, department in keyword_routes:
        if any(value in case_text for value in keywords):
            return department
    if any(value in case_text for value in ("孩子", "儿童", "小儿", "新生儿", "出生后", "黄疸")):
        return "儿科"
    age_match = re.search(r"年龄：(?P<age>\d{1,3})岁", case_text)
    if age_match is not None and int(age_match.group("age")) < 18:
        return "儿科"
    return "儿科"


def _clinical_summary_for_case(
    case_text: str,
    department: str,
) -> tuple[list[str], list[str], list[str], list[str]]:
    """Provide complete structured fixture data for UI/E2E acceptance."""

    if department == "小儿普外科":
        return (
            ["急性阑尾炎（待排）"],
            ["肠系膜淋巴结炎", "急性胃肠炎", "肠套叠"],
            ["腹部查体", "血常规及C反应蛋白", "腹部超声"],
            ["尽快由小儿普外科医生评估", "疼痛加重或反复呕吐时及时急诊就医"],
        )
    if department == "儿科":
        if any(value in case_text for value in ("腹痛", "肚子疼", "下腹", "恶心", "呕吐")):
            return (
                ["急性胃肠炎（待排）"],
                ["急性阑尾炎", "肠系膜淋巴结炎", "泌尿系统感染"],
                ["腹部查体", "血常规及C反应蛋白", "腹部超声", "尿常规"],
                ["由儿科医生结合查体进一步评估", "少量多次补充水分并观察精神状态", "疼痛加重、持续呕吐或发热时及时就医"],
            )
        return (
            ["儿童呼吸道感染（待排）"],
            ["支气管炎", "肺炎", "过敏性咳嗽"],
            ["呼吸系统查体", "血常规及C反应蛋白", "必要时胸部影像检查"],
            ["由儿科医生评估病情", "观察体温、呼吸和进食情况"],
        )
    return (
        [f"{department}相关情况（待评估）"],
        ["需由专科医生结合病史与查体进一步鉴别"],
        ["专科查体", "由接诊医生评估必要的检查"],
        [f"携带既往资料前往{department}评估", "如症状明显加重请及时就医"],
    )


def _runtime_bundle() -> RuntimeBundle:
    graph = _E2EGraph()
    index = _E2EIndex()
    return RuntimeBundle(  # type: ignore[arg-type]
        graph=graph,
        index=index,
        runtime=_E2ERuntime(graph=graph, index=index),
    )


def main() -> None:
    api_port = _port_from_environment("GASTROMAS_E2E_API_PORT", 8000)
    web_port = _port_from_environment("GASTROMAS_E2E_WEB_PORT", 4173)
    runtime_dir = Path(tempfile.mkdtemp(prefix="gastromas-web-e2e-"))
    settings = Settings(
        agent_mode="kg_only",
        critical_agent_mode="rules",
        database_path=runtime_dir / "gastromas.sqlite3",
        kg_dir=runtime_dir / "unused-kg",
        index_dir=runtime_dir / "unused-index",
        session_hmac_secret=SecretStr(
            "e2e-session-hmac-secret-4f8b2d7a9c1e6g3h5j0k"
        ),
        doctor_access_code=SecretStr("doctor-access-code-strong"),
        doctor_id="doctor-e2e",
        doctor_display_name="测试接诊医生",
        allowed_origins=(f"http://127.0.0.1:{web_port}",),
        analysis_workers=1,
        analysis_poll_interval_seconds=0.02,
        analysis_lease_seconds=10,
        analysis_heartbeat_seconds=1.0,
        analysis_reaper_interval_seconds=1.0,
    )
    repository = Repository(settings.database_path)
    repository.create_patient_account(
        username="patient",
        username_normalized="patient",
        password_hash=hash_password("Test123456"),
        display_name="测试患者",
        phone="13800008888",
        birth_date="2018-01-01",
        sex="男",
        emergency_contact_name=None,
        emergency_contact_phone=None,
    )
    repository.create_doctor_account(
        username="doctor",
        username_normalized="doctor",
        password_hash=hash_password("Test123456"),
        display_name="林医生",
        phone="13700008888",
        license_number="E2E-LICENSE-001",
        department_code="general_medicine",
        title="主治医师",
        specialties=("腹痛", "消化道出血"),
        bio="消化系统常见症状与综合接诊",
        verification_status="approved",
        accepting_cases=True,
        max_active_cases=20,
    )
    uvicorn.run(
        create_app(settings, runtime=_runtime_bundle()),
        host="127.0.0.1",
        port=api_port,
        log_level="warning",
    )


def _port_from_environment(name: str, default: int) -> int:
    raw = os.environ.get(name, str(default))
    try:
        port = int(raw)
    except ValueError as error:
        raise SystemExit(f"{name} must be an integer TCP port") from error
    if not 1 <= port <= 65535:
        raise SystemExit(f"{name} must be between 1 and 65535")
    return port


if __name__ == "__main__":
    main()
