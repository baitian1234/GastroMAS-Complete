import { describe, expect, it } from 'vitest'
import { ApiProblemError } from './problem'
import { safeErrorNotice } from './safeError'

describe('safeErrorNotice', () => {
  it('maps only registered problem codes and carries the request id separately', () => {
    const error = new ApiProblemError(409, {
      code: 'VERSION_CONFLICT',
      message: 'raw server text must not be rendered',
      retryable: false,
      requestId: 'request-safe-1',
      context: { field: 'revision', reason: 'stale', expected: 2, actual: 3 },
    })

    expect(safeErrorNotice(error)).toEqual({
      code: 'VERSION_CONFLICT',
      message: '病例已被更新，请重新加载后再继续。',
      requestId: 'request-safe-1',
      retryable: false,
    })
  })

  it('never returns unknown error messages or internal context', () => {
    const secret = new Error('token=secret raw reasoning')

    expect(safeErrorNotice(secret)).toEqual({
      code: 'UNEXPECTED_ERROR',
      message: '服务暂时不可用，请稍后重试。',
      requestId: '',
      retryable: true,
    })
  })

  it('maps request timeouts without exposing transport text', () => {
    expect(safeErrorNotice({ code: 'REQUEST_TIMEOUT' })).toEqual({
      code: 'REQUEST_TIMEOUT',
      message: '请求超时，请检查网络后重试。',
      requestId: '',
      retryable: true,
    })
  })

  it('shows a bounded retry delay for rate limits without rendering raw server text', () => {
    const error = new ApiProblemError(429, {
      code: 'RATE_LIMITED',
      message: 'raw server text',
      retryable: true,
      requestId: 'request-rate-limit',
      retryAfterSeconds: 12,
    })

    expect(safeErrorNotice(error)).toEqual({
      code: 'RATE_LIMITED',
      message: '操作过于频繁，请在 12 秒后再试。',
      requestId: 'request-rate-limit',
      retryable: true,
      retryAfterSeconds: 12,
    })
  })

  it.each([
    ['CORS_ORIGIN_DENIED', '跨域请求未获授权。'],
    ['AUTHENTICATION_UNAVAILABLE', '身份服务暂时不可用，请稍后重试。'],
    ['METHOD_NOT_ALLOWED', '当前操作不受支持。'],
    ['UNSUPPORTED_AUDIO', '当前音频格式不受支持，请重试或改用文字输入。'],
    ['NO_SPEECH_DETECTED', '未识别到清晰语音，请重试或改用文字输入。'],
    ['AUDIO_TOO_LONG', '录音超过时长限制，请缩短后重试。'],
    ['SPEECH_UNAVAILABLE', '语音转写服务暂时不可用，请改用文字输入。'],
    ['CRITICAL_AGENT_UNAVAILABLE', '信息充分性核查暂时不可用，请稍后重试。'],
    ['CRITICAL_AGENT_RESPONSE_INVALID', '信息充分性核查响应异常，请稍后重试。'],
    ['CRITICAL_ASSESSMENT_REQUIRED', '信息尚未充分，请先完成补充问题。'],
  ])('registers the latest API problem code %s', (code, message) => {
    expect(safeErrorNotice(new ApiProblemError(400, {
      code,
      message: 'raw backend message',
      retryable: false,
      requestId: 'latest-problem',
    }))).toMatchObject({ code, message, requestId: 'latest-problem' })
  })
})
