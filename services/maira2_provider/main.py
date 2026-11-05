import faulthandler
faulthandler.enable()
faulthandler.dump_traceback_later(300, repeat=True)
"""M1接口层；真实算法在 adapters.py 中接入。"""
import logging
import hashlib
import os
import re
import secrets
from contextlib import asynccontextmanager
from uuid import uuid4
from fastapi import FastAPI, Request, Depends, HTTPException
from fastapi.security import APIKeyHeader
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from adapters import extract_document
from image_service import ImageService, BackendError
from provider_api import router as provider_router, BodyLimit

@asynccontextmanager
async def lifespan(app):
    digest = os.environ.get("M1_API_KEY_SHA256", "")
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise RuntimeError("请先设置 M1_API_KEY_SHA256 为有效的 SHA-256 摘要，再启动服务")
    app.state.api_key_sha256 = digest
    images = ImageService()
    images.start()
    app.state.images = images
    try:
        yield
    finally:
        images.close()


app = FastAPI(lifespan=lifespan, title="M1 Case Data API", version="0.2.0", description="M1统一接口；文字仍模拟，影像默认模拟，可显式配置MAIRA后端。")
logger = logging.getLogger("m1")
app.include_router(provider_router)
app.add_middleware(BodyLimit)

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False, scheme_name="M1ApiKey")


def authorize(request: Request, key=Depends(api_key_header)):
    # 与学姐方案一致：服务端只保存摘要，使用恒定时间比较。
    actual = hashlib.sha256((key or "").encode()).hexdigest()
    expected = request.app.state.api_key_sha256
    if not key or not secrets.compare_digest(actual, expected):
        raise HTTPException(status_code=401, detail="缺少或无效的 API Key",
                            headers={"WWW-Authenticate": "APIKey"})


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: str = Field(min_length=1, max_length=128)

    @field_validator("*", mode="before")
    @classmethod
    def validate_identifier(cls, value):
        import re
        if isinstance(value, str):
            value = value.strip()
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", value):
                raise ValueError("编号仅支持字母、数字、下划线、连字符，不能为空")
        return value

class TextInput(Input):
    asset_id: str = Field(min_length=1, max_length=128)

class ImageInput(Input):
    study_id: str = Field(min_length=1, max_length=128)

class TextData(BaseModel):
    text: str
    pages: list[dict] = Field(default_factory=list)

class ImageData(BaseModel):
    findings_text: str
    observations: list[dict] = Field(default_factory=list)
    source_asset_ids: list[str] = Field(default_factory=list)
    grounding: list[dict] = Field(default_factory=list)
    grounding_coordinate_space: str | None = None
    elapsed_seconds: float | None = None

class Output(BaseModel):
    request_id: str
    case_id: str
    execution_mode: str
    source_type: str
    warnings: list[str]

class TextOutput(Output):
    asset_id: str
    data: TextData

class ImageOutput(Output):
    study_id: str
    model_version: str
    data: ImageData

class ErrorBody(BaseModel):
    request_id: str
    error: dict

@app.middleware("http")
async def trace(request: Request, call_next):
    request.state.request_id = str(uuid4())
    response = await call_next(request)
    response.headers["X-Request-ID"] = request.state.request_id
    return response

def error(request, status, code, message, details=None):
    return JSONResponse(status_code=status, content={"request_id": request.state.request_id,
        "error": {"code": code, "message": message, "details": details or []}})

@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    code = "UNAUTHORIZED" if exc.status_code == 401 else "HTTP_ERROR"
    response = error(request, exc.status_code, code, str(exc.detail))
    response.headers.update(exc.headers or {})
    return response


@app.exception_handler(RequestValidationError)
async def invalid(request: Request, exc):
    details = [{"field": ".".join(map(str,e["loc"])), "message":e["msg"]} for e in exc.errors()]
    return error(request,422,"INVALID_INPUT","请求参数不符合约定",details)

@app.get("/health", include_in_schema=False)
def health():
    return {"status":"ok"}

@app.get("/ready", include_in_schema=False, dependencies=[Depends(authorize)])
def ready(request: Request):
    result = request.app.state.images.readiness()
    if not result["ready"]:
        raise HTTPException(503, "影像后端未就绪")
    return result


ERRORS = {404:{"model":ErrorBody},429:{"model":ErrorBody},401:{"model":ErrorBody},422:{"model":ErrorBody},503:{"model":ErrorBody}}

@app.post("/extract-text", operation_id="extract_text", response_model=TextOutput, responses=ERRORS, dependencies=[Depends(authorize)])
def extract_text(payload: TextInput, request: Request):
    """提取已登记报告文字。当前模拟，不读取文件或验证资产归属。"""
    try:
        data=TextData.model_validate(extract_document(payload.case_id,payload.asset_id))
    except Exception:
        logger.exception("文本模块失败 request_id=%s",request.state.request_id)
        return error(request,503,"BACKEND_FAILURE","文本处理模块执行失败")
    return TextOutput(request_id=request.state.request_id,case_id=payload.case_id,
        asset_id=payload.asset_id,execution_mode="mock",source_type="document",
        data=data,warnings=["模拟结果，未读取真实文件，未执行真实文本提取"])

@app.post("/infer-images", operation_id="infer_images", response_model=ImageOutput, responses=ERRORS, dependencies=[Depends(authorize)])
def infer_images(payload: ImageInput, request: Request):
    """按病例及检查编号获取影像所见。运行模式由服务端配置，调用方不能切换。"""
    try:
        data=ImageData.model_validate(request.app.state.images.infer(payload.case_id,payload.study_id))
    except BackendError as exc:
        response = error(request, exc.status, exc.code, exc.message)
        if exc.status == 429:
            response.headers["Retry-After"] = "10"
        return response
    except Exception:
        logger.exception("影像模块失败 request_id=%s",request.state.request_id)
        return error(request,503,"BACKEND_FAILURE","影像处理模块执行失败")
    return ImageOutput(request_id=request.state.request_id,case_id=payload.case_id,
        study_id=payload.study_id,execution_mode=request.app.state.images.mode,source_type="image_model",
        model_version=request.app.state.images.version,data=data,
        warnings=(["模拟结果，未读取真实影像，未执行真实推理"] if request.app.state.images.mode == "mock"
                  else ["MAIRA胸片所见输出，未验证超声或CT能力；grounding关闭；结构化观察未提取；生成截断检测尚未实现"]))
