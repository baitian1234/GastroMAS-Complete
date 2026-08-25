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
        (("产前筛查", "胎儿发育异常", "产前诊断"), "产前诊断中心"),
        (("男性不育", "性功能障碍", "男科"), "男科"),
        (("备孕", "不孕", "生殖医学"), "生殖中心"),
        (("遗传病", "优生", "遗传咨询"), "遗传与优生门诊"),
        (("乳房", "乳腺", "甲状腺"), "甲状腺、乳腺外科"),
        (("唇裂", "瘢痕", "整形修复"), "整形外科"),
        (("泡沫尿", "肾脏病", "眼睑浮肿"), "儿童肾脏病中心"),
        (("鼻塞", "听力下降", "耳鼻喉"), "小儿耳鼻喉科"),
        (("先天性心脏病", "心外科"), "儿童心外科"),
        (("胸壁凹陷", "漏斗胸", "胸外科"), "儿童胸外科"),
        (("跛行", "膝关节", "小儿骨科"), "小儿骨科"),
        (("排尿疼痛", "血尿", "泌尿系结石"), "泌尿外科"),
        (("视力下降", "近视", "弱视"), "眼科"),
        (("牙痛", "龋齿", "口腔"), "口腔综合科"),
        (("针灸",), "针灸科"),
        (("中医调理", "中医科"), "中医科"),
        (("孕晚期", "产科", "妊娠"), "产科"),
    )
    for keywords, department in keyword_routes:
        if any(value in case_text for value in keywords):
            return department
    if any(value in case_text for value in ("月经", "盆腔", "妇科")):
        return "妇科"
    if any(value in case_text for value in ("新生儿", "出生后", "黄疸")):
        return "新生儿科"
    if any(value in case_text for value in ("生长发育", "身高", "儿童保健")):
        return "儿童保健科"
    if any(value in case_text for value in ("右下腹", "阑尾", "疝气")):
        return "小儿外科"
    if any(value in case_text for value in ("孩子", "儿童", "小儿")):
        return "小儿科"
    age_match = re.search(r"年龄：(?P<age>\d{1,3})岁", case_text)
    if age_match is not None and int(age_match.group("age")) < 18:
        return "小儿科"
    return "消化内科"


def _clinical_summary_for_case(
    case_text: str,
    department: str,
) -> tuple[list[str], list[str], list[str], list[str]]:
    """Provide complete structured fixture data for UI/E2E acceptance."""

    if department == "小儿外科":
        return (
            ["急性阑尾炎（待排）"],
            ["肠系膜淋巴结炎", "急性胃肠炎", "肠套叠"],
            ["腹部查体", "血常规及C反应蛋白", "腹部超声"],
            ["尽快由小儿外科医生评估", "疼痛加重或反复呕吐时及时急诊就医"],
        )
    if department == "小儿科":
        if any(value in case_text for value in ("腹痛", "肚子疼", "下腹", "恶心", "呕吐")):
            return (
                ["急性胃肠炎（待排）"],
                ["急性阑尾炎", "肠系膜淋巴结炎", "泌尿系统感染"],
                ["腹部查体", "血常规及C反应蛋白", "腹部超声", "尿常规"],
                ["由小儿科医生结合查体进一步评估", "少量多次补充水分并观察精神状态", "疼痛加重、持续呕吐或发热时及时就医"],
            )
        return (
            ["儿童呼吸道感染（待排）"],
            ["支气管炎", "肺炎", "过敏性咳嗽"],
            ["呼吸系统查体", "血常规及C反应蛋白", "必要时胸部影像检查"],
            ["由小儿科医生评估病情", "观察体温、呼吸和进食情况"],
        )
    if department == "儿童保健科":
        return (
            ["儿童生长发育偏离（待评估）"],
            ["营养摄入不足", "生长激素相关问题", "慢性疾病影响"],
            ["身高体重及生长曲线评估", "膳食与喂养评估", "必要时骨龄及相关实验室检查"],
            ["携带既往生长记录就诊", "由儿童保健科制定个体化评估计划"],
        )
    if department == "新生儿科":
        return (
            ["新生儿黄疸（待评估）"],
            ["生理性黄疸", "母乳性黄疸", "感染或溶血相关黄疸"],
            ["经皮或血清胆红素检测", "喂养及体重评估", "必要时血型与溶血相关检查"],
            ["尽快由新生儿科医生评估", "观察吃奶、精神反应及皮肤黄染变化"],
        )
    if department == "妇科":
        return (
            ["月经异常伴盆腔疼痛（待评估）"],
            ["痛经", "盆腔炎性疾病", "子宫内膜异位症"],
            ["妇科查体", "盆腔超声", "必要时血常规及妊娠相关检查"],
            ["记录月经周期和疼痛变化", "由妇科医生结合检查明确后续方案"],
        )
    if department != "消化内科":
        return (
            [f"{department}相关情况（待评估）"],
            ["需由专科医生结合病史与查体进一步鉴别"],
            ["专科查体", "由接诊医生评估必要的检查"],
            [f"携带既往资料前往{department}评估", "如症状明显加重请及时就医"],
        )
    return (
        ["功能性消化不良（待排）"],
        ["慢性胃炎", "胃食管反流病", "消化性溃疡"],
        ["消化系统查体", "幽门螺杆菌检测", "必要时血常规及腹部超声"],
        ["规律饮食并记录症状与进食关系", "由消化内科医生评估是否需要进一步检查"],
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
