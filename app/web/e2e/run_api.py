#!/usr/bin/env python3
"""Start an isolated real GastroAgent API for Playwright."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import uvicorn
from pydantic import SecretStr


DEFAULT_BACKEND = Path(__file__).resolve().parents[2] / "backend"
BACKEND_ROOT = Path(
    os.environ.get("GASTROMAS_E2E_BACKEND_ROOT", DEFAULT_BACKEND)
).resolve()
sys.path.insert(0, str(BACKEND_ROOT))

from gastromas_api.agent.retrieval import KnowledgeIndex  # noqa: E402
from gastromas_api.config import Settings  # noqa: E402
from gastromas_api.main import create_app  # noqa: E402


def main() -> None:
    api_port = _port_from_environment("GASTROMAS_E2E_API_PORT", 8000)
    web_port = _port_from_environment("GASTROMAS_E2E_WEB_PORT", 4173)
    runtime_dir = Path(tempfile.mkdtemp(prefix="gastromas-web-e2e-"))
    index_dir = runtime_dir / "knowledge-index"
    kg_dir = BACKEND_ROOT / "data" / "kg"
    KnowledgeIndex.build(kg_dir, index_dir)
    settings = Settings(
        agent_mode="kg_only",
        database_path=runtime_dir / "gastromas.sqlite3",
        kg_dir=kg_dir,
        index_dir=index_dir,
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
    uvicorn.run(
        create_app(settings), host="127.0.0.1", port=api_port, log_level="warning"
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
