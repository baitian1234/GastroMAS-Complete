export interface ApiProblemDetails {
  code: string
  message: string
  retryable: boolean
  requestId: string
  context?: ApiProblemContext
  retryAfterSeconds?: number
}

export interface ApiProblemContext {
  field?: 'revision' | 'ifMatch' | 'idempotencyKey' | 'requestBody'
  reason: 'stale' | 'missing' | 'mismatch' | 'invalid' | 'conflict'
  expected?: number
  actual?: number
}

export class ApiProblemError extends Error implements ApiProblemDetails {
  readonly status: number
  readonly code: string
  readonly retryable: boolean
  readonly requestId: string
  readonly context?: Readonly<ApiProblemContext>
  readonly retryAfterSeconds?: number

  constructor(status: number, problem: ApiProblemDetails) {
    super(problem.message)
    this.name = 'ApiProblemError'
    this.status = status
    this.code = problem.code
    this.retryable = problem.retryable
    this.requestId = problem.requestId
    if (problem.context) this.context = problem.context
    if (problem.retryAfterSeconds !== undefined) {
      this.retryAfterSeconds = problem.retryAfterSeconds
    }
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

export function problemFromResponse(
  status: number,
  payload: unknown,
  fallbackRequestId = '',
  retryAfterHeader = '',
): ApiProblemError {
  const envelope = isRecord(payload) &&
    Object.keys(payload).length === 1 &&
    isRecord(payload.error) &&
    hasOnlyProblemKeys(payload.error)
    ? payload.error
    : null
  if (
    envelope &&
    typeof envelope.code === 'string' &&
    typeof envelope.message === 'string' &&
    typeof envelope.retryable === 'boolean' &&
    typeof envelope.requestId === 'string'
  ) {
    return new ApiProblemError(status, {
      code: envelope.code,
      message: envelope.message,
      retryable: envelope.retryable,
      requestId: envelope.requestId,
      ...parseProblemContext(envelope.details),
      ...(envelope.code === 'RATE_LIMITED'
        ? boundedRetryAfter(retryAfterHeader)
        : {}),
    })
  }

  return new ApiProblemError(status, {
    code: 'HTTP_ERROR',
    message: `请求失败（HTTP ${status}）。`,
    retryable: status >= 500,
    requestId: fallbackRequestId,
  })
}

function boundedRetryAfter(value: string): { retryAfterSeconds?: number } {
  if (!/^\d{1,5}$/.test(value)) return {}
  const seconds = Number(value)
  return seconds >= 1 && seconds <= 86_400 ? { retryAfterSeconds: seconds } : {}
}

function hasOnlyProblemKeys(value: Record<string, unknown>): boolean {
  const required = ['code', 'message', 'retryable', 'requestId']
  const allowed = [...required, 'details']
  return required.every((key) => Object.hasOwn(value, key)) &&
    Object.keys(value).every((key) => allowed.includes(key))
}

const PROBLEM_FIELDS = new Set(['revision', 'ifMatch', 'idempotencyKey', 'requestBody'])
const PROBLEM_REASONS = new Set(['stale', 'missing', 'mismatch', 'invalid', 'conflict'])

function parseProblemContext(details: unknown): { context?: ApiProblemContext } {
  if (!isRecord(details)) return {}
  if (Object.keys(details).some((key) => !['field', 'reason', 'expected', 'actual'].includes(key))) {
    return {}
  }
  const field = details.field
  const reason = details.reason
  const expected = details.expected
  const actual = details.actual
  if (
    !(field === undefined || field === null || (typeof field === 'string' && PROBLEM_FIELDS.has(field))) ||
    typeof reason !== 'string' ||
    !PROBLEM_REASONS.has(reason) ||
    !(expected === undefined || expected === null || Number.isSafeInteger(expected)) ||
    !(actual === undefined || actual === null || Number.isSafeInteger(actual))
  ) {
    return {}
  }
  return {
    context: {
      ...(typeof field === 'string' ? { field: field as ApiProblemContext['field'] } : {}),
      reason: reason as ApiProblemContext['reason'],
      ...(typeof expected === 'number' ? { expected } : {}),
      ...(typeof actual === 'number' ? { actual } : {}),
    },
  }
}
