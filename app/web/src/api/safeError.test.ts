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

  it('marks request timeouts as outcome unknown without exposing transport text', () => {
    expect(safeErrorNotice({ code: 'REQUEST_TIMEOUT' })).toEqual({
      code: 'REQUEST_TIMEOUT',
      message: '未能确认操作结果，请先重新加载最新状态。',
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
  ])('registers the latest API problem code %s', (code, message) => {
    expect(safeErrorNotice(new ApiProblemError(400, {
      code,
      message: 'raw backend message',
      retryable: false,
      requestId: 'latest-problem',
    }))).toMatchObject({ code, message, requestId: 'latest-problem' })
  })
})
