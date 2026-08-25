#!/usr/bin/env python3
"""Start an isolated real GastroAgent API for Playwright."""

from __future__ import annotations

import os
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
                diagnoses=["待医生进一步评估"],
                differential_diagnoses=["需结合查体与检查鉴别"],
                recommended_exams=["由接诊医生评估必要检查"],
                management=["按建议科室预约就诊"],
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
    return "消化内科"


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
        critical_agent_mode="disabled",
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
    repository.create_doctor_account(
        username="doctor",
        username_normalized="doctor",
        password_hash=hash_password("Test123456"),
        display_name="林医生",
        phone="13700008888",
        license_number="E2E-LICENSE-001",
        department_code="gastroenterology",
        title="主治医师",
        specialties=("腹痛", "消化道出血"),
        bio="消化内科测试医生",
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
