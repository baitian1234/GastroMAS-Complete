"""Machine-readable API problem contract."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, StrictInt


@dataclass(frozen=True)
class ProblemSpec:
    """One public error mapping with no exception-derived message text."""

    status_code: int
    message: str
    retryable: bool = False


PROBLEM_SPECS = MappingProxyType({
    "BAD_REQUEST": ProblemSpec(400, "请求无效。"),
    "CORS_ORIGIN_DENIED": ProblemSpec(400, "跨域请求未获授权。"),
    "IDEMPOTENCY_KEY_REQUIRED": ProblemSpec(400, "缺少幂等请求键。"),
    "AUTHENTICATION_REQUIRED": ProblemSpec(401, "请先完成身份验证。"),
    "AUTHENTICATION_FAILED": ProblemSpec(401, "身份验证失败。"),
    "ACCOUNT_ALREADY_EXISTS": ProblemSpec(409, "用户名、手机号或执业信息已被使用。"),
    "ACCOUNT_INPUT_INVALID": ProblemSpec(422, "账号资料不符合要求。"),
    "PASSWORD_POLICY_FAILED": ProblemSpec(422, "密码需为 10 至 128 位并同时包含字母和数字。"),
    "DOCTOR_INVITE_INVALID": ProblemSpec(403, "医生注册邀请码无效。"),
    "DOCTOR_REGISTRATION_DISABLED": ProblemSpec(403, "当前未开放医生自主注册。"),
    "AUTHENTICATION_UNAVAILABLE": ProblemSpec(503, "身份服务暂时不可用。", True),
    "CSRF_VALIDATION_FAILED": ProblemSpec(403, "请求安全验证失败。"),
    "RESOURCE_NOT_FOUND": ProblemSpec(404, "未找到请求的资源。"),
    "METHOD_NOT_ALLOWED": ProblemSpec(405, "请求方法不受支持。"),
    "VERSION_CONFLICT": ProblemSpec(409, "病例已更新，请刷新后重试。"),
    "IDEMPOTENCY_CONFLICT": ProblemSpec(409, "幂等键与本次请求不一致。"),
    "INVALID_STATE_TRANSITION": ProblemSpec(409, "当前状态不允许此操作。"),
    "CASE_ALREADY_CLAIMED": ProblemSpec(409, "该病例已由其他医生接诊。"),
    "APPOINTMENT_NOT_AVAILABLE": ProblemSpec(409, "当前病例暂不可预约。"),
    "APPOINTMENT_ALREADY_CONFIRMED": ProblemSpec(409, "该病例已确认预约。"),
    "APPOINTMENT_SLOT_UNAVAILABLE": ProblemSpec(
        409, "该时段已不可预约，请选择其他时间。"
    ),
    "REQUEST_TIMEOUT": ProblemSpec(408, "请求超时，请检查网络后重试。", True),
    "PRECONDITION_FAILED": ProblemSpec(412, "请求条件已失效，请刷新后重试。"),
    "PAYLOAD_TOO_LARGE": ProblemSpec(413, "请求内容过大。"),
    "UNSUPPORTED_AUDIO": ProblemSpec(415, "不支持该音频格式。"),
    "VALIDATION_ERROR": ProblemSpec(422, "请求内容不符合要求。"),
    "PROFILE_INCOMPLETE": ProblemSpec(422, "请先补全出生日期和性别。"),
    "NO_SPEECH_DETECTED": ProblemSpec(422, "未识别到清晰语音，请重试或改用文字输入。"),
    "AUDIO_TOO_LONG": ProblemSpec(422, "录音时长超过限制。"),
    "PRECONDITION_REQUIRED": ProblemSpec(428, "缺少必要的版本条件。"),
    "RATE_LIMITED": ProblemSpec(429, "操作过于频繁，请稍后再试。", True),
    "INTERNAL_ERROR": ProblemSpec(500, "服务暂时不可用。", True),
    "DATABASE_UNAVAILABLE": ProblemSpec(503, "数据服务暂时不可用。", True),
    "KG_UNAVAILABLE": ProblemSpec(503, "知识图谱暂时不可用。", True),
    "RAG_UNAVAILABLE": ProblemSpec(503, "知识检索暂时不可用。", True),
    "WORKER_UNAVAILABLE": ProblemSpec(503, "分析服务暂时不可用。", True),
    "SPEECH_UNAVAILABLE": ProblemSpec(503, "语音转写服务暂时不可用，请改用文字输入。", True),
    "EXTERNAL_LLM_DISABLED": ProblemSpec(503, "外部模型分析未启用。"),
    "MODEL_PROVIDER_NOT_CONFIGURED": ProblemSpec(503, "模型服务未配置。"),
    "CRITICAL_AGENT_UNAVAILABLE": ProblemSpec(
        503, "信息充分性核查暂时不可用，请稍后重试。", True
    ),
    "CRITICAL_AGENT_RESPONSE_INVALID": ProblemSpec(
        503, "信息充分性核查返回异常，请稍后重试。"
    ),
    "CRITICAL_ASSESSMENT_REQUIRED": ProblemSpec(
        409, "信息尚未充分，请先完善补问后再提交。"
    ),
})
PROBLEM_STATUS = MappingProxyType({
    code: spec.status_code for code, spec in PROBLEM_SPECS.items()
})


class ProblemException(RuntimeError):
    """Stable service failure without clinical or persistence context."""

    def __init__(self, code: object) -> None:
        safe_code = (
            code
            if isinstance(code, str) and code in PROBLEM_SPECS
            else "INTERNAL_ERROR"
        )
        spec = PROBLEM_SPECS[safe_code]
        self.code = safe_code
        self.status_code = spec.status_code
        self.message = spec.message
        self.retryable = spec.retryable
        super().__init__(safe_code)


class StrictProblemContract(BaseModel):
    """Reject unknown error fields and use API aliases for JSON by default."""

    model_config = ConfigDict(
        extra="forbid",
        validate_by_alias=True,
        validate_by_name=True,
        serialize_by_alias=True,
    )


class ProblemDetail(StrictProblemContract):
    """Whitelisted, non-sensitive context for a machine-readable problem."""

    field: Literal["revision", "ifMatch", "idempotencyKey", "requestBody"] | None = None
    reason: Literal["stale", "missing", "mismatch", "invalid", "conflict"]
    expected: StrictInt | None = None
    actual: StrictInt | None = None


class ProblemError(StrictProblemContract):
    """Exact error object exposed inside the public problem envelope."""

    code: str
    message: str
    retryable: bool
    request_id: str = Field(
        validation_alias="requestId",
        serialization_alias="requestId",
    )
    details: ProblemDetail | None = None


class Problem(StrictProblemContract):
    """Public ``{error: ...}`` body; HTTP status remains transport metadata."""

    error: ProblemError


def build_problem(
    exception: ProblemException,
    *,
    request_id: object,
    field: object = None,
    reason: object = None,
    expected: object = None,
    actual: object = None,
) -> Problem:
    """Build the sole public problem envelope from fixed server-owned text."""

    safe_fields = {None, "revision", "ifMatch", "idempotencyKey", "requestBody"}
    safe_reasons = {"stale", "missing", "mismatch", "invalid", "conflict"}
    safe_numbers = all(value is None or type(value) is int for value in (expected, actual))
    details = None
    field_is_safe = field is None or (
        isinstance(field, str) and field in safe_fields
    )
    reason_is_safe = isinstance(reason, str) and reason in safe_reasons
    if field_is_safe and reason_is_safe and safe_numbers:
        details = ProblemDetail(
            field=field,  # type: ignore[arg-type]
            reason=reason,  # type: ignore[arg-type]
            expected=expected,  # type: ignore[arg-type]
            actual=actual,  # type: ignore[arg-type]
        )
    code = (
        exception.code
        if isinstance(exception, ProblemException)
        and isinstance(exception.code, str)
        and exception.code in PROBLEM_SPECS
        else "INTERNAL_ERROR"
    )
    spec = PROBLEM_SPECS[code]
    return Problem(
        error=ProblemError(
            code=code,
            message=spec.message,
            retryable=spec.retryable,
            request_id=_safe_request_id(request_id),
            details=details,
        )
    )


def _safe_request_id(value: object) -> str:
    if isinstance(value, str):
        try:
            parsed = UUID(value)
        except ValueError:
            parsed = None
        if parsed is not None and parsed.version == 4 and str(parsed) == value:
            return value
    return str(uuid4())
