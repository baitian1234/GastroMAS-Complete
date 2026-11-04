"""Four REST/OpenAPI tool groups for the Nexent API-to-MCP adapter."""

from __future__ import annotations

from contextlib import asynccontextmanager
import copy
import hmac
import os
from pathlib import Path
import sqlite3

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader

from ..config import BACKEND_ROOT, Settings
from ..runtime_factory import build_runtime, RuntimeFactoryError
from .engine import InferenceEngine
from .input_models import (
    ImageInferenceRequest,
    ImageInferenceResult,
    TextExtractionRequest,
    TextExtractionResult,
)
from .inputs import extract_text, ImageInferenceClient, InputError
from .models import (
    ApiError,
    CaseRun,
    CrossLayerRequest,
    ExpandRequest,
    GraphContext,
    InferenceError,
    MapEvidenceRequest,
    MissingInfoResult,
    MutationRequest,
    RunQuery,
    VerificationResult,
)
from .store import RunStore

GROUPS = ("case-data", "graph-engine", "cross-layer-reasoning", "critic-verification")
MAX_BODY_BYTES = 12 * 1024 * 1024


class BodyLimit:
    """Bound actual bytes, including chunked bodies, before JSON/base64 parsing."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body.extend(message.get("body", b""))
            if len(body) > MAX_BODY_BYTES:
                return await JSONResponse(
                    {"code": "REQUEST_TOO_LARGE"}, status_code=413
                )(scope, receive, send)
            if not message.get("more_body", False):
                break
        sent = False

        async def replay():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        await self.app(scope, replay, send)


def grouped_openapi(app: FastAPI, group: str, base_url: str | None = None) -> dict:
    if group not in GROUPS:
        raise InferenceError("API_GROUP_NOT_FOUND", 404)
    spec = copy.deepcopy(app.openapi())
    spec["info"]["title"] = "ChestMAS / " + group
    spec["paths"] = {
        path: {
            method: op
            for method, op in operations.items()
            if group in op.get("tags", [])
        }
        for path, operations in spec["paths"].items()
        if any(group in op.get("tags", []) for op in operations.values())
    }
    if base_url:
        spec["servers"] = [{"url": base_url.rstrip("/")}]
    return spec


def create_app(
    *,
    engine: InferenceEngine | None = None,
    api_key: str | None = None,
    image_client: ImageInferenceClient | None = None,
    settings: Settings | None = None,
) -> FastAPI:
    key = api_key if api_key is not None else os.getenv("INFERENCE_API_KEY")
    client_id = os.getenv("INFERENCE_CLIENT_ID", "nexent")

    @asynccontextmanager
    async def lifespan(app):
        bundle = None
        app.state.engine = engine
        app.state.source_store = engine.store if engine is not None else None
        app.state.startup_error = None
        if engine is None:
            try:
                app.state.source_store = RunStore(
                    Path(
                        os.getenv(
                            "INFERENCE_DATABASE_PATH",
                            str(BACKEND_ROOT / "var/inference.sqlite3"),
                        )
                    )
                )
                selected = settings or Settings.from_env()
                mode = os.getenv("INFERENCE_MODE", selected.agent_mode)
                if mode not in {"agents", "kg_only"}:
                    raise InferenceError("INFERENCE_MODE_INVALID", 503)
                # Deployed Nexent v2.6.1 allows 120 seconds; leave time for HTTP and persistence.
                selected = selected.model_copy(
                    update={
                        "agent_mode": mode,
                        "critical_agent_mode": "disabled",
                        "speech_provider": "disabled",
                        "llm_timeout_seconds": min(90.0, selected.llm_timeout_seconds),
                    }
                )
                bundle = build_runtime(selected)
                app.state.engine = InferenceEngine(
                    graph=bundle.graph,
                    index=bundle.index,
                    store=app.state.source_store,
                    mode=mode,
                    provider=bundle.provider,
                )
            except (RuntimeFactoryError, InferenceError) as exc:
                app.state.startup_error = exc.code
            except Exception:
                app.state.startup_error = "INFERENCE_STARTUP_FAILED"
        yield
        if bundle is not None:
            bundle.close()

    app = FastAPI(
        title="ChestMAS Inference API",
        version="1.0.0",
        lifespan=lifespan,
        description="Nexent M1–M4：病例输入、图谱映射查询、两阶段跨层推理和审查。S1–S5 由 Nexent 编排。",
        responses={
            status: {"model": ApiError, "description": description}
            for status, description in {
                401: "无效 API Key",
                409: "版本、状态或幂等冲突",
                413: "请求超出大小限制",
                422: "输入校验失败",
                502: "模型或上游响应无效",
                503: "依赖或鉴权未配置",
            }.items()
        },
        servers=[
            {"url": os.getenv("INFERENCE_PUBLIC_BASE_URL", "http://127.0.0.1:8001")}
        ],
    )
    app.add_middleware(BodyLimit)
    header = APIKeyHeader(
        name="X-API-Key",
        scheme_name="NexentApiKey",
        auto_error=False,
        description="在 Nexent 自定义请求头配置；不要让模型生成或传递密钥。",
    )

    def authorize(value: str | None = Depends(header)) -> str:
        if key is None or len(key) < 32:
            raise InferenceError("API_AUTH_NOT_CONFIGURED", 503)
        if value is None or not hmac.compare_digest(value.encode(), key.encode()):
            raise InferenceError("UNAUTHORIZED", 401)
        return client_id

    def get_engine() -> InferenceEngine:
        selected = getattr(app.state, "engine", None)
        if selected is None:
            raise InferenceError(
                getattr(app.state, "startup_error", None) or "INFERENCE_UNAVAILABLE",
                503,
            )
        return selected

    @app.exception_handler(InferenceError)
    async def inference_error(_request, exc):
        return JSONResponse(
            {"code": exc.code},
            status_code=exc.status_code,
            headers={"Cache-Control": "no-store"},
        )

    @app.exception_handler(InputError)
    async def input_error(_request, exc):
        return JSONResponse(
            {"code": exc.code},
            status_code=exc.status_code,
            headers={"Cache-Control": "no-store"},
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request, _exc):
        return JSONResponse({"code": "VALIDATION_ERROR"}, status_code=422)

    @app.exception_handler(sqlite3.Error)
    async def store_error(_request, _exc):
        return JSONResponse({"code": "RUN_STORE_UNAVAILABLE"}, status_code=503)

    @app.middleware("http")
    async def response_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/health/live", include_in_schema=False)
    def live():
        return {"status": "alive"}

    @app.get("/health/ready", include_in_schema=False)
    def ready():
        selected = get_engine()
        if key is None or len(key) < 32:
            raise InferenceError("API_AUTH_NOT_CONFIGURED", 503)
        return dict(
            status="ready",
            mode=selected.mode,
            kg_version=selected.graph.version,
            index_version=selected.index.manifest.version,
            nodes=len(selected.graph.nodes),
            edges=len(selected.graph.edges),
            documents=selected.graph.document_count,
        )

    @app.get("/openapi/{group}.json", include_in_schema=False)
    def group_spec(group: str):
        return grouped_openapi(app, group)

    m1 = APIRouter(
        prefix="/api/v1/case-data",
        tags=["case-data"],
        dependencies=[Depends(authorize)],
    )

    @m1.post(
        "/extract-text",
        operation_id="extract_text",
        response_model=TextExtractionResult,
        summary="提取病历与报告文字",
        description="输入 inline text 或 base64 UTF-8/PDF，返回可溯源页码和文字区间。扫描 PDF 无文本时明确返回 OCR_REQUIRED。",
    )
    def text_tool(request: TextExtractionRequest):
        return extract_text(request)

    @m1.post(
        "/infer-images",
        operation_id="infer_images",
        response_model=ImageInferenceResult,
        summary="获取结构化影像所见",
        description="调用配置的独立医学影像服务，返回所见、极性、原始影像标识及模型版本。未配置服务时返回 503。",
    )
    def image_tool(request: ImageInferenceRequest, actor: str = Depends(authorize)):
        result = (image_client or ImageInferenceClient.from_env()).infer(request)
        source_store = getattr(app.state, "source_store", None)
        if source_store is None:
            raise InferenceError("RUN_STORE_UNAVAILABLE", 503)
        source_store.register_image(actor, result.model_dump(mode="json"))
        return result

    m2 = APIRouter(prefix="/api/v1/graph-engine", tags=["graph-engine"])

    @m2.post(
        "/map-evidence-nodes",
        operation_id="map_evidence_nodes",
        response_model=CaseRun,
        summary="映射证据并建立病例轮次",
        description="Nexent S1 先整理结构化 evidence。保留原文、极性和未映射项；补问后提供完整新病例状态和 parent_run_id，创建新轮次。request_id 用于幂等重试。",
    )
    def map_tool(request: MapEvidenceRequest, actor: str = Depends(authorize)):
        return get_engine().map_evidence(request, actor)

    @m2.post(
        "/expand-reasoning-paths",
        operation_id="expand_reasoning_paths",
        response_model=GraphContext,
        summary="查询受限的跨层图谱上下文",
        description="只查询 E→M 或 M→D 的候选节点、关系、完整路径与来源；不调用推理模型、不修改病例状态。",
    )
    def expand_tool(request: ExpandRequest, actor: str = Depends(authorize)):
        return get_engine().expand(request, actor)

    m4 = APIRouter(
        prefix="/api/v1/cross-layer-reasoning", tags=["cross-layer-reasoning"]
    )

    @m4.post(
        "/infer-cross-layer",
        operation_id="infer_cross_layer",
        response_model=CaseRun,
        summary="执行一次跨层推理",
        description="同一个 Tool 先用 Evidence/Mechanism 调用，再用 Mechanism/Decision 调用。第二次继承第一阶段证据依赖。必须传入最新 revision、同一 kg_version；重试复用 request_id。修订 E→M 会使下游决策和审查失效。",
    )
    def infer_tool(request: CrossLayerRequest, actor: str = Depends(authorize)):
        return get_engine().infer(request, actor)

    m3 = APIRouter(prefix="/api/v1/critic-verification", tags=["critic-verification"])

    @m3.post(
        "/get-case-run",
        operation_id="get_case_run",
        response_model=CaseRun,
        summary="取得当前病例推理轮次",
        description="读取原始证据、映射、机制与决策两个独立阶段、审查及版本记录；历史轮次不会因追问而改写。",
    )
    def get_tool(request: RunQuery, actor: str = Depends(authorize)):
        return get_engine().get_run(request, actor)

    @m3.post(
        "/critic-review",
        operation_id="critic_review",
        response_model=CaseRun,
        summary="审查完整 E–M–D 证据链",
        description="必须完成两个推理阶段。审查推断、阴性证据、路径和缺口；kg_only 只执行结构审查，始终要求医生复核。",
    )
    def review_tool(request: MutationRequest, actor: str = Depends(authorize)):
        return get_engine().review(request, actor)

    @m3.post(
        "/verify-support",
        operation_id="verify_support",
        response_model=VerificationResult,
        summary="核查路径与知识来源",
        description="确定性检查节点、关系、观察证据依赖及教材出处；区分人工规则与教材支持，不把来源存在当作医学正确性证明。",
    )
    def verify_tool(request: RunQuery, actor: str = Depends(authorize)):
        return get_engine().verify(request, actor)

    @m3.post(
        "/need-more-info",
        operation_id="need_more_info",
        response_model=MissingInfoResult,
        summary="判断是否需要补充病例信息",
        description="读取本轮 Critic 结果，区分需要用户补充信息与需要医生复核。Nexent 根据结果和停止条件组织后续交互。",
    )
    def need_tool(request: RunQuery, actor: str = Depends(authorize)):
        return get_engine().need_more_info(request, actor)

    @m3.post(
        "/get-missing-info",
        operation_id="get_missing_info",
        response_model=MissingInfoResult,
        summary="获取缺失信息项与追问目的",
        description="将缺口交给 Nexent S4 提问；回答由 S1 整理后传回 map_evidence_nodes 建立新轮次，不复用旧机制状态。",
    )
    def missing_tool(request: RunQuery, actor: str = Depends(authorize)):
        return get_engine().get_missing_info(request, actor)

    for router in (m1, m2, m4, m3):
        app.include_router(router)
    return app
