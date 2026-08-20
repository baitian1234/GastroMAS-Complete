import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiProblemError } from '../api/problem'
import { HttpClient } from './httpClient'

type Fetcher = (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>

function jsonResponse(body: unknown, init: ResponseInit = {}): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
    ...init,
  })
}

describe('HttpClient', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it('sends cookies, JSON, CSRF, idempotency and If-Match on a mutation', async () => {
    const fetcher = vi.fn<Fetcher>(async () => jsonResponse({ revision: 3 }))
    const client = new HttpClient({
      baseUrl: '/api/v1/',
      csrfToken: () => 'csrf-from-cookie',
      fetcher,
    })

    await client.put(
      '/patient/cases/case-1/answers',
      { answers: [], expectedRevision: 2 },
      {
        idempotencyKey: 'save-answers-00000000000000000001',
        ifMatch: '"case-case-1-r2"',
      },
    )

    expect(fetcher).toHaveBeenCalledTimes(1)
    const [url, init] = fetcher.mock.calls[0]
    const headers = new Headers(init?.headers)
    expect(url).toBe('/api/v1/patient/cases/case-1/answers')
    expect(init).toMatchObject({ method: 'PUT', credentials: 'include' })
    expect(headers.get('Content-Type')).toBe('application/json')
    expect(headers.get('X-CSRF-Token')).toBe('csrf-from-cookie')
    expect(headers.get('Idempotency-Key')).toBe('save-answers-00000000000000000001')
    expect(headers.get('If-Match')).toBe('"case-case-1-r2"')
    expect(init?.body).toBe(JSON.stringify({ answers: [], expectedRevision: 2 }))
  })

  it('uploads FormData with cookies and CSRF without overriding the multipart boundary', async () => {
    const fetcher = vi.fn<Fetcher>(async () => jsonResponse({ text: '腹痛', language: 'zh-CN', durationMs: 900 }))
    const client = new HttpClient({
      baseUrl: '/api/v1',
      csrfToken: () => 'csrf-from-cookie',
      fetcher,
    })
    const form = new FormData()
    form.append('audio', new Blob(['voice'], { type: 'audio/webm' }), 'complaint.webm')
    form.append('language', 'zh-CN')
    form.append('durationMs', '900')

    await client.postForm('/patient/cases/case-1/speech/transcriptions', form, {
      idempotencyKey: 'speech-upload-000000000000000000001',
    })

    const [url, init] = fetcher.mock.calls[0]
    const headers = new Headers(init?.headers)
    expect(url).toBe('/api/v1/patient/cases/case-1/speech/transcriptions')
    expect(init).toMatchObject({ method: 'POST', credentials: 'include', body: form })
    expect(headers.has('Content-Type')).toBe(false)
    expect(headers.get('X-CSRF-Token')).toBe('csrf-from-cookie')
    expect(headers.get('Idempotency-Key')).toBe('speech-upload-000000000000000000001')
  })

  it('does not send a CSRF header on a safe request', async () => {
    const fetcher = vi.fn<Fetcher>(async () => jsonResponse({ status: 'ready' }))
    const client = new HttpClient({
      baseUrl: '/api/v1',
      csrfToken: () => 'csrf-from-cookie',
      fetcher,
    })

    await client.get('/health/ready')

    const [, init] = fetcher.mock.calls[0]
    expect(init).toMatchObject({ method: 'GET', credentials: 'include' })
    expect(new Headers(init?.headers).has('X-CSRF-Token')).toBe(false)
  })

  it('maps the API problem envelope without retrying a non-idempotent mutation', async () => {
    const fetcher = vi.fn<Fetcher>(async () =>
      jsonResponse(
        {
          error: {
            code: 'MODEL_PROVIDER_UNAVAILABLE',
            message: '模型服务暂时不可用。',
            retryable: true,
            requestId: 'request-1',
            details: { provider: 'must-not-reach-the-ui' },
          },
        },
        { status: 503 },
      ),
    )
    const client = new HttpClient({ baseUrl: '/api/v1', fetcher })

    const request = client.post(
      '/patient/cases/case-1/submit',
      { expectedRevision: 2 },
      { idempotencyKey: 'submit-case-0000000000000000000001' },
    )

    await expect(request).rejects.toEqual(
      expect.objectContaining<ApiProblemError>({
        name: 'ApiProblemError',
        status: 503,
        code: 'MODEL_PROVIDER_UNAVAILABLE',
        message: '模型服务暂时不可用。',
        retryable: true,
        requestId: 'request-1',
      }),
    )
    await request.catch((error: unknown) => {
      expect(error).not.toHaveProperty('details')
      expect((error as ApiProblemError).context).toBeUndefined()
    })
    expect(fetcher).toHaveBeenCalledTimes(1)
  })

  it('preserves only a bounded Retry-After hint for rate limits', async () => {
    const fetcher = vi.fn<Fetcher>(async () =>
      jsonResponse({
        error: {
          code: 'RATE_LIMITED',
          message: 'raw server text',
          retryable: true,
          requestId: 'request-rate-limit',
        },
      }, { status: 429, headers: { 'Content-Type': 'application/json', 'Retry-After': '12' } }),
    )
    const client = new HttpClient({ baseUrl: '/api/v1', fetcher })

    await expect(client.post('/doctor/sessions', {})).rejects.toMatchObject({
      code: 'RATE_LIMITED',
      retryAfterSeconds: 12,
    })
  })

  it('exposes only the whitelisted revision conflict context', async () => {
    const fetcher = vi.fn<Fetcher>(async () =>
      jsonResponse(
        {
          error: {
            code: 'VERSION_CONFLICT',
            message: '病例已更新，请刷新后重试。',
            retryable: false,
            requestId: 'request-2',
            details: { field: 'revision', reason: 'stale', expected: 2, actual: 3 },
          },
        },
        { status: 409 },
      ),
    )
    const client = new HttpClient({ baseUrl: '/api/v1', fetcher })

    await expect(client.put('/doctor/cases/case-1/consultation', {})).rejects.toEqual(
      expect.objectContaining({
        code: 'VERSION_CONFLICT',
        context: { field: 'revision', reason: 'stale', expected: 2, actual: 3 },
      }),
    )
  })

  it('retries configured GET requests after network and 5xx failures only', async () => {
    const fetcher = vi
      .fn<Fetcher>()
      .mockRejectedValueOnce(new TypeError('network down'))
      .mockResolvedValueOnce(
        jsonResponse(
          {
            error: {
              code: 'WORKER_UNAVAILABLE',
              message: '分析服务暂时不可用。',
              retryable: true,
              requestId: 'request-3',
            },
          },
          { status: 503 },
        ),
      )
      .mockResolvedValueOnce(jsonResponse({ status: 'ready' }))
    const client = new HttpClient({ baseUrl: '/api/v1', fetcher, getRetries: 2 })

    await expect(client.get('/health/ready')).resolves.toEqual({ status: 'ready' })
    expect(fetcher).toHaveBeenCalledTimes(3)
  })

  it('never retries mutations even when GET retries are configured', async () => {
    const fetcher = vi.fn<Fetcher>(async () => {
      throw new TypeError('network down')
    })
    const client = new HttpClient({ baseUrl: '/api/v1', fetcher, getRetries: 3 })

    await expect(client.post('/patient/cases', {})).rejects.toThrow('network down')
    expect(fetcher).toHaveBeenCalledTimes(1)
  })

  it('does not retry a caller-aborted GET', async () => {
    const controller = new AbortController()
    const aborted = new DOMException('caller cancelled', 'AbortError')
    const fetcher = vi.fn<Fetcher>(
      (_url: string | URL | Request, init?: RequestInit) =>
        new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () => reject(aborted))
        }),
    )
    const client = new HttpClient({ baseUrl: '/api/v1', fetcher, getRetries: 3 })

    const request = client.get('/health/ready', { signal: controller.signal })
    controller.abort()

    await expect(request).rejects.toBe(aborted)
    expect(fetcher).toHaveBeenCalledTimes(1)
  })

  it('does not start a request when the caller signal is already aborted', async () => {
    const controller = new AbortController()
    const reason = new DOMException('already cancelled', 'AbortError')
    controller.abort(reason)
    const fetcher = vi.fn<Fetcher>(async () => jsonResponse({ mustNot: 'run' }))
    const client = new HttpClient({ baseUrl: '/api/v1', fetcher, getRetries: 3 })

    await expect(client.get('/health/ready', { signal: controller.signal })).rejects.toBe(reason)
    expect(fetcher).not.toHaveBeenCalled()
  })

  it('rejects unbounded constructor and per-request timeout values', async () => {
    expect(() => new HttpClient({ baseUrl: '/api/v1', timeoutMs: 0 })).toThrow(RangeError)
    expect(() => new HttpClient({ baseUrl: '/api/v1', timeoutMs: 120_001 })).toThrow(RangeError)

    const fetcher = vi.fn<Fetcher>(async () => jsonResponse({ mustNot: 'run' }))
    const client = new HttpClient({ baseUrl: '/api/v1', fetcher })
    await expect(client.get('/health/ready', { timeoutMs: 120_001 })).rejects.toBeInstanceOf(RangeError)
    expect(fetcher).not.toHaveBeenCalled()
  })

  it('uses the patient and doctor CSRF cookies according to the request path', async () => {
    document.cookie = 'gastromas_patient_csrf=patient-token; path=/'
    document.cookie = 'gastromas_doctor_csrf=doctor-token; path=/'
    const fetcher = vi.fn<Fetcher>(async () => jsonResponse({ ok: true }))
    const client = new HttpClient({ baseUrl: '/api/v1', fetcher })

    await client.post('/patient/cases', {})
    await client.post('/doctor/cases/case-1/start', {})

    const patientHeaders = new Headers(fetcher.mock.calls[0][1]?.headers)
    const doctorHeaders = new Headers(fetcher.mock.calls[1][1]?.headers)
    expect(patientHeaders.get('X-CSRF-Token')).toBe('patient-token')
    expect(doctorHeaders.get('X-CSRF-Token')).toBe('doctor-token')
  })

  it('maps non-JSON and malformed error responses to a fixed HTTP_ERROR', async () => {
    const fetcher = vi
      .fn<Fetcher>()
      .mockResolvedValueOnce(
        new Response('upstream secret text', {
          status: 502,
          headers: { 'Content-Type': 'text/plain', 'X-Request-Id': 'safe-request-id' },
        }),
      )
      .mockResolvedValueOnce(jsonResponse({ unexpected: 'private error text' }, { status: 400 }))
      .mockResolvedValueOnce(jsonResponse({
        error: {
          code: 'BAD_REQUEST',
          message: '请求无效。',
          retryable: false,
          requestId: 'request-4',
          rawResponse: 'hidden provider payload',
        },
      }, { status: 400 }))
    const client = new HttpClient({ baseUrl: '/api/v1', fetcher })

    for (const path of ['/first', '/second', '/third']) {
      await expect(client.get(path)).rejects.toEqual(
        expect.objectContaining({
          name: 'ApiProblemError',
          code: 'HTTP_ERROR',
          message: expect.not.stringContaining('secret'),
        }),
      )
    }
  })

  it('maps a non-JSON successful response to a fixed INVALID_RESPONSE', async () => {
    const fetcher = vi.fn<Fetcher>(async () =>
      new Response('clinical response text', {
        status: 200,
        headers: { 'Content-Type': 'text/plain' },
      }),
    )
    const client = new HttpClient({ baseUrl: '/api/v1', fetcher })

    const request = client.get('/patient/cases/case-1')
    await expect(request).rejects.toEqual(
      expect.objectContaining({
        name: 'InvalidResponseError',
        code: 'INVALID_RESPONSE',
        message: '服务器响应格式无效。',
        status: 200,
      }),
    )
    await request.catch((error: unknown) => {
      expect(String(error)).not.toContain('clinical response text')
    })
  })

  it('maps a schema-invalid JSON success to INVALID_RESPONSE without exposing payload fields', async () => {
    const fetcher = vi.fn<Fetcher>(async () =>
      jsonResponse({ unexpected: 'private clinical payload' }),
    )
    const client = new HttpClient({ baseUrl: '/api/v1', fetcher })

    const request = client.get<{ status: string }>('/health/ready', {
      validate: (payload): payload is { status: string } =>
        typeof payload === 'object' && payload !== null &&
        'status' in payload && typeof payload.status === 'string',
    })

    await expect(request).rejects.toEqual(expect.objectContaining({
      name: 'InvalidResponseError',
      code: 'INVALID_RESPONSE',
      message: '服务器响应格式无效。',
      status: 200,
    }))
    await request.catch((error: unknown) => {
      expect(String(error)).not.toContain('private clinical payload')
    })
  })

  it('uses a bounded timeout and reports it as a typed client error', async () => {
    vi.useFakeTimers()
    const fetcher = vi.fn<Fetcher>(
      (_url: string | URL | Request, init?: RequestInit) =>
        new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () => {
            reject(new DOMException('aborted', 'AbortError'))
          })
        }),
    )
    const client = new HttpClient({ baseUrl: '/api/v1', fetcher, timeoutMs: 25 })

    const request = client.get('/health/ready')
    const assertion = expect(request).rejects.toEqual(
      expect.objectContaining({
        name: 'HttpTimeoutError',
        code: 'REQUEST_TIMEOUT',
        timeoutMs: 25,
      }),
    )
    await vi.advanceTimersByTimeAsync(25)

    await assertion
    expect(fetcher).toHaveBeenCalledTimes(1)
  })

  it('preserves a caller abort signal instead of converting it to a timeout', async () => {
    const controller = new AbortController()
    const aborted = new DOMException('caller cancelled', 'AbortError')
    const fetcher = vi.fn<Fetcher>(
      (_url: string | URL | Request, init?: RequestInit) =>
        new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () => reject(aborted))
        }),
    )
    const client = new HttpClient({ baseUrl: '/api/v1', fetcher })

    const request = client.get('/patient/cases/case-1', { signal: controller.signal })
    controller.abort()

    await expect(request).rejects.toBe(aborted)
  })

  it('returns undefined for a successful empty response', async () => {
    const fetcher = vi.fn<Fetcher>(async () => new Response(null, { status: 204 }))
    const client = new HttpClient({ baseUrl: '/api/v1', fetcher })

    await expect(client.delete('/doctor/sessions/current')).resolves.toBeUndefined()
  })

  it('rejects an unexpected 204 when the endpoint requires a response schema', async () => {
    const fetcher = vi.fn<Fetcher>(async () => new Response(null, { status: 204 }))
    const client = new HttpClient({ baseUrl: '/api/v1', fetcher })

    await expect(client.get<{ id: string }>('/patient/cases/case-1', {
      validate: (payload): payload is { id: string } =>
        typeof payload === 'object' && payload !== null &&
        'id' in payload && typeof payload.id === 'string',
    })).rejects.toMatchObject({ code: 'INVALID_RESPONSE', status: 204 })
  })
})
