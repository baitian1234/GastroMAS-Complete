import { ApiProblemError } from './problem'

export interface SafeErrorNotice {
  code: string
  message: string
  requestId: string
  retryable: boolean
  retryAfterSeconds?: number
}

const REGISTERED_MESSAGES: Readonly<Record<string, string>> = Object.freeze({
  BAD_REQUEST: '请求无效，请检查后重试。',
  CORS_ORIGIN_DENIED: '跨域请求未获授权。',
  IDEMPOTENCY_KEY_REQUIRED: '请求无效，请重新加载后重试。',
  AUTHENTICATION_REQUIRED: '请先完成身份验证。',
  AUTHENTICATION_FAILED: '访问码不正确，请重新输入。',
  AUTHENTICATION_UNAVAILABLE: '身份服务暂时不可用，请稍后重试。',
  CSRF_VALIDATION_FAILED: '请求安全验证失败，请重新加载后重试。',
  RESOURCE_NOT_FOUND: '未找到请求的内容。',
  METHOD_NOT_ALLOWED: '当前操作不受支持。',
  VERSION_CONFLICT: '病例已被更新，请重新加载后再继续。',
  IDEMPOTENCY_CONFLICT: '操作状态冲突，请重新加载最新状态。',
  INVALID_STATE_TRANSITION: '当前状态不允许此操作，请重新加载。',
  CASE_ALREADY_CLAIMED: '该病例已由其他医生接诊，请刷新队列。',
  APPOINTMENT_NOT_AVAILABLE: '当前就诊结果暂无可预约号源。',
  APPOINTMENT_ALREADY_CONFIRMED: '该病例已确认预约，请刷新查看。',
  APPOINTMENT_SLOT_UNAVAILABLE: '该时段刚刚已被预约，请重新选择。',
  PRECONDITION_FAILED: '操作条件已失效，请重新加载后重试。',
  PAYLOAD_TOO_LARGE: '录音或输入内容过大，请缩短后重试。',
  UNSUPPORTED_AUDIO: '当前音频格式不受支持，请重试或改用文字输入。',
  AUDIO_TOO_LONG: '录音超过时长限制，请缩短后重试。',
  NO_SPEECH_DETECTED: '未识别到清晰语音，请重试或改用文字输入。',
  VALIDATION_ERROR: '输入内容不符合要求，请检查后重试。',
  PRECONDITION_REQUIRED: '缺少必要的版本信息，请重新加载。',
  PROFILE_INCOMPLETE: '请先完善姓名、出生日期和性别后再继续。',
  RATE_LIMITED: '操作过于频繁，请稍后重试。',
  INTERNAL_ERROR: '服务暂时不可用，请稍后重试。',
  DATABASE_UNAVAILABLE: '数据服务暂时不可用，请稍后重试。',
  KG_UNAVAILABLE: '医学知识服务暂时不可用，请稍后重试。',
  RAG_UNAVAILABLE: '医学知识检索暂时不可用，请稍后重试。',
  WORKER_UNAVAILABLE: '分析服务暂时不可用，请稍后重试。',
  SPEECH_UNAVAILABLE: '语音转写服务暂时不可用，请改用文字输入。',
  CRITICAL_AGENT_UNAVAILABLE: '信息充分性核查暂时不可用，请稍后重试。',
  CRITICAL_AGENT_RESPONSE_INVALID: '信息充分性核查响应异常，请稍后重试。',
  CRITICAL_ASSESSMENT_REQUIRED: '信息尚未充分，请先完成补充问题。',
  EXTERNAL_LLM_DISABLED: '分析服务尚未启用，请联系管理员。',
  MODEL_PROVIDER_NOT_CONFIGURED: '分析服务尚未配置，请联系管理员。',
  REQUEST_TIMEOUT: '请求超时，请检查网络后重试。',
  INVALID_RESPONSE: '服务响应异常，请稍后重试。',
  HTTP_ERROR: '服务暂时不可用，请稍后重试。',
})

const FALLBACK = '服务暂时不可用，请稍后重试。'

export function safeErrorNotice(error: unknown): SafeErrorNotice {
  const code = readCode(error)
  const retryAfterSeconds = error instanceof ApiProblemError
    ? error.retryAfterSeconds
    : undefined
  const message = code === 'RATE_LIMITED' && retryAfterSeconds !== undefined
    ? `操作过于频繁，请在 ${retryAfterSeconds} 秒后再试。`
    : REGISTERED_MESSAGES[code] ?? FALLBACK
  if (error instanceof ApiProblemError) {
    return {
      code,
      message,
      requestId: error.requestId,
      retryable: error.retryable,
      ...(retryAfterSeconds !== undefined ? { retryAfterSeconds } : {}),
    }
  }
  return {
    code,
    message,
    requestId: '',
    retryable: code === 'REQUEST_TIMEOUT' || code === 'UNEXPECTED_ERROR',
  }
}

function readCode(error: unknown): string {
  if (error instanceof ApiProblemError) return error.code
  if (typeof error === 'object' && error !== null && 'code' in error) {
    const value = (error as { code?: unknown }).code
    if (typeof value === 'string' && Object.hasOwn(REGISTERED_MESSAGES, value)) return value
  }
  return 'UNEXPECTED_ERROR'
}
