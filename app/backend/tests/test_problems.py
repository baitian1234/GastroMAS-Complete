import pytest

from gastromas_api.problems import (
    PROBLEM_SPECS,
    ProblemException,
    build_problem,
)


EXPECTED_SPECS = {
    "BAD_REQUEST": (400, "请求无效。", False),
    "CORS_ORIGIN_DENIED": (400, "跨域请求未获授权。", False),
    "IDEMPOTENCY_KEY_REQUIRED": (400, "缺少幂等请求键。", False),
    "AUTHENTICATION_REQUIRED": (401, "请先完成身份验证。", False),
    "AUTHENTICATION_FAILED": (401, "身份验证失败。", False),
    "ACCOUNT_ALREADY_EXISTS": (409, "用户名、手机号或执业信息已被使用。", False),
    "ACCOUNT_INPUT_INVALID": (422, "账号资料不符合要求。", False),
    "PASSWORD_POLICY_FAILED": (422, "密码需为 10 至 128 位并同时包含字母和数字。", False),
    "DOCTOR_INVITE_INVALID": (403, "医生注册邀请码无效。", False),
    "DOCTOR_REGISTRATION_DISABLED": (403, "当前未开放医生自主注册。", False),
    "AUTHENTICATION_UNAVAILABLE": (503, "身份服务暂时不可用。", True),
    "CSRF_VALIDATION_FAILED": (403, "请求安全验证失败。", False),
    "RESOURCE_NOT_FOUND": (404, "未找到请求的资源。", False),
    "METHOD_NOT_ALLOWED": (405, "请求方法不受支持。", False),
    "VERSION_CONFLICT": (409, "病例已更新，请刷新后重试。", False),
    "IDEMPOTENCY_CONFLICT": (409, "幂等键与本次请求不一致。", False),
    "INVALID_STATE_TRANSITION": (409, "当前状态不允许此操作。", False),
    "CASE_ALREADY_CLAIMED": (409, "该病例已由其他医生接诊。", False),
    "APPOINTMENT_NOT_AVAILABLE": (409, "当前病例暂不可预约。", False),
    "APPOINTMENT_ALREADY_CONFIRMED": (409, "该病例已确认预约。", False),
    "APPOINTMENT_SLOT_UNAVAILABLE": (409, "该时段已不可预约，请选择其他时间。", False),
    "REQUEST_TIMEOUT": (408, "请求超时，请检查网络后重试。", True),
    "PRECONDITION_FAILED": (412, "请求条件已失效，请刷新后重试。", False),
    "PAYLOAD_TOO_LARGE": (413, "请求内容过大。", False),
    "UNSUPPORTED_AUDIO": (415, "不支持该音频格式。", False),
    "VALIDATION_ERROR": (422, "请求内容不符合要求。", False),
    "PROFILE_INCOMPLETE": (422, "请先补全出生日期和性别。", False),
    "NO_SPEECH_DETECTED": (422, "未识别到清晰语音，请重试或改用文字输入。", False),
    "AUDIO_TOO_LONG": (422, "录音时长超过限制。", False),
    "PRECONDITION_REQUIRED": (428, "缺少必要的版本条件。", False),
    "RATE_LIMITED": (429, "操作过于频繁，请稍后再试。", True),
    "INTERNAL_ERROR": (500, "服务暂时不可用。", True),
    "DATABASE_UNAVAILABLE": (503, "数据服务暂时不可用。", True),
    "KG_UNAVAILABLE": (503, "知识图谱暂时不可用。", True),
    "RAG_UNAVAILABLE": (503, "知识检索暂时不可用。", True),
    "WORKER_UNAVAILABLE": (503, "分析服务暂时不可用。", True),
    "SPEECH_UNAVAILABLE": (503, "语音转写服务暂时不可用，请改用文字输入。", True),
    "EXTERNAL_LLM_DISABLED": (503, "外部模型分析未启用。", False),
    "MODEL_PROVIDER_NOT_CONFIGURED": (503, "模型服务未配置。", False),
    "CRITICAL_AGENT_UNAVAILABLE": (
        503, "信息充分性核查暂时不可用，请稍后重试。", True,
    ),
    "CRITICAL_AGENT_RESPONSE_INVALID": (
        503, "信息充分性核查返回异常，请稍后重试。", False,
    ),
    "CRITICAL_ASSESSMENT_REQUIRED": (
        409, "信息尚未充分，请先完善补问后再提交。", False,
    ),
}
EXPECTED_STATUS = {code: values[0] for code, values in EXPECTED_SPECS.items()}


def test_problem_registry_has_every_required_stable_status() -> None:
    assert {
        code: (spec.status_code, spec.message, spec.retryable)
        for code, spec in PROBLEM_SPECS.items()
    } == EXPECTED_SPECS


@pytest.mark.parametrize(("code", "status"), EXPECTED_STATUS.items())
def test_problem_exception_derives_only_registry_status_and_retryability(
    code: str,
    status: int,
) -> None:
    exception = ProblemException(code)

    assert exception.code == code
    assert exception.status_code == status
    assert exception.message == PROBLEM_SPECS[code].message
    assert exception.retryable is PROBLEM_SPECS[code].retryable
    assert str(exception) == code


def test_unknown_exception_code_fails_closed_without_echoing_input() -> None:
    secret = "unknown-provider-error-with-secret-13800138000"

    exception = ProblemException(secret)

    assert exception.code == "INTERNAL_ERROR"
    assert exception.status_code == 500
    assert secret not in str(exception)
    assert secret not in exception.message


@pytest.mark.parametrize("value", [None, 7, True, [], {}, object()])
def test_non_string_problem_codes_fail_closed_without_type_errors(value: object) -> None:
    exception = ProblemException(value)

    assert exception.code == "INTERNAL_ERROR"
    assert str(exception) == "INTERNAL_ERROR"


def test_build_problem_uses_fixed_message_and_whitelisted_safe_details() -> None:
    problem = build_problem(
        ProblemException("VERSION_CONFLICT"),
        request_id="a8a7821e-265f-4f7b-8535-9446cf7f081a",
        field="revision",
        reason="stale",
        expected=5,
        actual=4,
    )

    assert problem.model_dump(mode="json", by_alias=True) == {
        "error": {
            "code": "VERSION_CONFLICT",
            "message": PROBLEM_SPECS["VERSION_CONFLICT"].message,
            "retryable": False,
            "requestId": "a8a7821e-265f-4f7b-8535-9446cf7f081a",
            "details": {
                "field": "revision",
                "reason": "stale",
                "expected": 5,
                "actual": 4,
            },
        }
    }


def test_build_problem_never_serializes_exception_token_or_clinical_details() -> None:
    secret = "Bearer opaque-token 患者呕血住院号A12345"

    problem = build_problem(
        ProblemException("VERSION_CONFLICT"),
        request_id="a8a7821e-265f-4f7b-8535-9446cf7f081a",
        field="revision",
        reason=str(RuntimeError(secret)),
        expected=secret,
        actual=secret,
    )
    serialized = problem.model_dump_json(by_alias=True)

    assert secret not in serialized
    assert problem.error.details is None


def test_build_problem_rehydrates_spec_and_sanitizes_request_id() -> None:
    secret = "Bearer_opaque_token_患者腹痛"
    exception = ProblemException("INTERNAL_ERROR")
    exception.message = secret
    exception.retryable = False

    problem = build_problem(exception, request_id=secret)
    serialized = problem.model_dump_json(by_alias=True)

    assert secret not in serialized
    assert problem.error.message == EXPECTED_SPECS["INTERNAL_ERROR"][1]
    assert problem.error.retryable is True
    assert problem.error.request_id != secret
    assert len(problem.error.request_id) == 36


def test_build_problem_drops_unhashable_detail_inputs_without_raising() -> None:
    problem = build_problem(
        ProblemException("BAD_REQUEST"),
        request_id="a8a7821e-265f-4f7b-8535-9446cf7f081a",
        field={"unsafe": "field"},
        reason=["unsafe", "reason"],
        expected={"unsafe": "expected"},
        actual=["unsafe", "actual"],
    )

    assert problem.error.details is None
