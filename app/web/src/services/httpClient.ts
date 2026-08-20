import { problemFromResponse } from '../api/problem'

type Fetcher = (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>
type HttpMethod = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'

export interface HttpRequestOptions<T = unknown> {
  idempotencyKey?: string
  ifMatch?: string
  signal?: AbortSignal
  timeoutMs?: number
  validate?: (payload: unknown) => payload is T
}

export interface HttpClientOptions {
  baseUrl: string
  fetcher?: Fetcher
  timeoutMs?: number
  getRetries?: number
  csrfToken?: (path: string) => string | null | undefined
  csrfCookieNames?: {
    patient?: string
    doctor?: string
  }
}

export class HttpTimeoutError extends Error {
  readonly code = 'REQUEST_TIMEOUT'
  readonly timeoutMs: number

  constructor(timeoutMs: number) {
    super(`请求在 ${timeoutMs} 毫秒内未完成。`)
    this.name = 'HttpTimeoutError'
    this.timeoutMs = timeoutMs
  }
}

export class InvalidResponseError extends Error {
  readonly code = 'INVALID_RESPONSE'
  readonly status: number

  constructor(status: number) {
    super('服务器响应格式无效。')
    this.name = 'InvalidResponseError'
    this.status = status
  }
}

const MUTATION_METHODS = new Set<HttpMethod>(['POST', 'PUT', 'PATCH', 'DELETE'])

export class HttpClient {
  private readonly baseUrl: string
  private readonly fetcher: Fetcher
  private readonly timeoutMs: number
  private readonly getRetries: number
  private readonly csrfToken?: (path: string) => string | null | undefined
  private readonly csrfCookieNames: { patient: string; doctor: string }

  constructor(options: HttpClientOptions) {
    this.baseUrl = options.baseUrl.replace(/\/+$/, '')
    this.fetcher = options.fetcher ?? globalThis.fetch.bind(globalThis)
    this.timeoutMs = boundedTimeout(options.timeoutMs ?? 15_000)
    this.getRetries = boundedGetRetries(options.getRetries ?? 0)
    this.csrfToken = options.csrfToken
    this.csrfCookieNames = {
      patient: options.csrfCookieNames?.patient ?? 'gastromas_patient_csrf',
      doctor: options.csrfCookieNames?.doctor ?? 'gastromas_doctor_csrf',
    }
  }

  get<T>(path: string, options: HttpRequestOptions<T> = {}): Promise<T> {
    return this.request<T>('GET', path, undefined, options)
  }

  post<T>(path: string, body?: unknown, options: HttpRequestOptions<T> = {}): Promise<T> {
    return this.request<T>('POST', path, body, options)
  }

  postForm<T>(path: string, body: FormData, options: HttpRequestOptions<T> = {}): Promise<T> {
    return this.request<T>('POST', path, body, options, 'form')
  }

  put<T>(path: string, body?: unknown, options: HttpRequestOptions<T> = {}): Promise<T> {
    return this.request<T>('PUT', path, body, options)
  }

  patch<T>(path: string, body?: unknown, options: HttpRequestOptions<T> = {}): Promise<T> {
    return this.request<T>('PATCH', path, body, options)
  }

  delete<T>(path: string, options: HttpRequestOptions<T> = {}): Promise<T> {
    return this.request<T>('DELETE', path, undefined, options)
  }

  private async request<T>(
    method: HttpMethod,
    path: string,
    body: unknown,
    options: HttpRequestOptions<T>,
    bodyFormat: 'json' | 'form' = 'json',
  ): Promise<T> {
    if (options.signal?.aborted) {
      throw options.signal.reason ?? new DOMException('aborted', 'AbortError')
    }
    const timeoutMs = boundedTimeout(options.timeoutMs ?? this.timeoutMs)
    const controller = new AbortController()
    let timedOut = false
    const timeout = globalThis.setTimeout(() => {
      timedOut = true
      controller.abort()
    }, timeoutMs)
    const abortFromCaller = () => controller.abort(options.signal?.reason)
    options.signal?.addEventListener('abort', abortFromCaller, { once: true })

    const headers = new Headers({ Accept: 'application/json' })
    if (body !== undefined && bodyFormat === 'json') headers.set('Content-Type', 'application/json')
    if (options.idempotencyKey) headers.set('Idempotency-Key', options.idempotencyKey)
    if (options.ifMatch) headers.set('If-Match', options.ifMatch)
    if (MUTATION_METHODS.has(method)) {
      const csrf = this.resolveCsrfToken(path)
      if (csrf) headers.set('X-CSRF-Token', csrf)
    }

    try {
      for (let attempt = 0; ; attempt += 1) {
        let response: Response
        try {
          response = await this.fetcher(this.resolvePath(path), {
            method,
            credentials: 'include',
            headers,
            signal: controller.signal,
            ...(body === undefined
              ? {}
              : { body: bodyFormat === 'form' ? body as FormData : JSON.stringify(body) }),
          })
        } catch (error) {
          if (timedOut) throw new HttpTimeoutError(timeoutMs)
          if (method === 'GET' && attempt < this.getRetries && !controller.signal.aborted) {
            continue
          }
          throw error
        }
        if (method === 'GET' && response.status >= 500 && attempt < this.getRetries) {
          continue
        }
        return await responsePayload<T>(response, options.validate)
      }
    } catch (error) {
      if (timedOut) throw new HttpTimeoutError(timeoutMs)
      throw error
    } finally {
      globalThis.clearTimeout(timeout)
      options.signal?.removeEventListener('abort', abortFromCaller)
    }
  }

  private resolvePath(path: string): string {
    return `${this.baseUrl}/${path.replace(/^\/+/, '')}`
  }

  private resolveCsrfToken(path: string): string | null | undefined {
    if (this.csrfToken) return this.csrfToken(path)
    const normalized = `/${path.replace(/^\/+/, '')}`
    const cookieName = normalized === '/doctor' || normalized.startsWith('/doctor/')
      ? this.csrfCookieNames.doctor
      : this.csrfCookieNames.patient
    return readCookie(cookieName)
  }
}

async function responsePayload<T>(
  response: Response,
  validate?: (payload: unknown) => payload is T,
): Promise<T> {
  if (response.status === 204) {
    if (validate && !validate(undefined)) throw new InvalidResponseError(response.status)
    return undefined as T
  }
  const contentType = response.headers.get('Content-Type')?.toLowerCase() ?? ''
  if (!contentType.includes('application/json')) {
    if (!response.ok) {
      throw problemFromResponse(
        response.status,
        undefined,
        response.headers.get('X-Request-Id') ?? '',
        response.headers.get('Retry-After') ?? '',
      )
    }
    throw new InvalidResponseError(response.status)
  }

  let payload: unknown
  try {
    const text = await response.text()
    if (text.length === 0) throw new SyntaxError('empty response')
    payload = JSON.parse(text)
  } catch {
    if (!response.ok) {
      throw problemFromResponse(
        response.status,
        undefined,
        response.headers.get('X-Request-Id') ?? '',
        response.headers.get('Retry-After') ?? '',
      )
    }
    throw new InvalidResponseError(response.status)
  }
  if (!response.ok) {
    throw problemFromResponse(
      response.status,
      payload,
      response.headers.get('X-Request-Id') ?? '',
      response.headers.get('Retry-After') ?? '',
    )
  }
  if (validate && !validate(payload)) throw new InvalidResponseError(response.status)
  return payload as T
}

function boundedGetRetries(value: number): number {
  if (!Number.isInteger(value) || value < 0 || value > 3) {
    throw new RangeError('getRetries 必须是 0 到 3 之间的整数。')
  }
  return value
}

function boundedTimeout(value: number): number {
  if (!Number.isInteger(value) || value < 1 || value > 120_000) {
    throw new RangeError('timeoutMs 必须是 1 到 120000 之间的整数。')
  }
  return value
}

export function readCookie(name: string): string | null {
  if (typeof document === 'undefined') return null
  const prefix = `${name}=`
  const entry = document.cookie
    .split(';')
    .map((item) => item.trim())
    .find((item) => item.startsWith(prefix))
  if (!entry) return null
  const value = entry.slice(prefix.length)
  try {
    return decodeURIComponent(value)
  } catch {
    return null
  }
}
