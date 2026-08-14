const DEFAULT_TIMEOUT_MS = 15000

class ApiClientError extends Error {
  constructor(code, message, options = {}) {
    super(message)
    this.name = 'ApiClientError'
    this.code = code
    this.status = options.status || 0
    this.retryable = Boolean(options.retryable)
    this.requestId = options.requestId || ''
    this.retryAfterSeconds = Number.isInteger(options.retryAfterSeconds)
      ? options.retryAfterSeconds
      : 0
  }
}

function createHttpClient(wxLike, options = {}) {
  if (!wxLike || typeof wxLike.request !== 'function') {
    throw new TypeError('缺少可用的微信网络接口')
  }
  const baseUrl = normalizeBaseUrl(options.baseUrl)
  const timeoutMs = boundedInteger(options.timeoutMs, 1, 120000, DEFAULT_TIMEOUT_MS)
  const getRetries = boundedInteger(options.getRetries, 0, 3, 0)

  async function request(input) {
    const method = normalizeMethod(input && input.method)
    const path = normalizePath(input && input.path)
    const attempts = method === 'GET' ? getRetries + 1 : 1
    let lastError = null
    for (let attempt = 0; attempt < attempts; attempt += 1) {
      try {
        const response = await send(wxLike, {
          url: `${baseUrl}${path}`,
          method,
          timeout: timeoutMs,
          header: requestHeaders(input),
          ...(input.body === undefined ? {} : { data: input.body }),
        })
        if (
          method === 'GET'
          && Number(response.statusCode) >= 500
          && attempt + 1 < attempts
        ) continue
        return responsePayload(response, input.validate)
      } catch (error) {
        const normalized = normalizeTransportError(error)
        lastError = normalized
        if (method !== 'GET' || attempt + 1 >= attempts || normalized.code === 'INVALID_RESPONSE') {
          throw normalized
        }
      }
    }
    throw lastError || new ApiClientError('NETWORK_UNAVAILABLE', '网络暂时不可用，请稍后重试。')
  }

  return { request }
}

function send(wxLike, options) {
  return new Promise((resolve, reject) => {
    let settled = false
    const task = wxLike.request({
      ...options,
      success(response) {
        if (settled) return
        settled = true
        resolve(response)
      },
      fail() {
        if (settled) return
        settled = true
        reject(new ApiClientError('NETWORK_UNAVAILABLE', '网络暂时不可用，请稍后重试。', {
          retryable: true,
        }))
      },
    })
    if (task && typeof task.abort === 'function') {
      // Kept by the platform for its configured timeout. Page-level polling is
      // cancelled by no longer scheduling another request.
    }
  })
}

function requestHeaders(input = {}) {
  const header = {
    Accept: 'application/json',
    'X-GastroMAS-Client': 'wechat-mini-program',
  }
  if (input.body !== undefined) header['Content-Type'] = 'application/json'
  if (input.token !== undefined) {
    if (typeof input.token !== 'string' || input.token.length < 32 || input.token.length > 512) {
      throw new ApiClientError('AUTHENTICATION_REQUIRED', '登录状态已失效，请重新进入。')
    }
    header.Authorization = `Bearer ${input.token}`
  }
  if (input.idempotencyKey !== undefined) {
    if (!validOperationId(input.idempotencyKey)) {
      throw new ApiClientError('INVALID_REQUEST', '请求信息无效，请重新操作。')
    }
    header['Idempotency-Key'] = input.idempotencyKey
  }
  if (input.ifMatch !== undefined) {
    if (typeof input.ifMatch !== 'string' || input.ifMatch.length > 160) {
      throw new ApiClientError('INVALID_REQUEST', '请求信息无效，请重新操作。')
    }
    header['If-Match'] = input.ifMatch
  }
  return header
}

function responsePayload(response, validate) {
  if (!response || typeof response !== 'object') throw invalidResponse()
  const status = Number(response.statusCode)
  if (!Number.isInteger(status) || status < 100 || status > 599) throw invalidResponse()
  if (status === 204) {
    if (validate && !validate(undefined)) throw invalidResponse(status)
    return undefined
  }
  const contentType = headerValue(response.header, 'content-type')
  if (!contentType.toLowerCase().includes('application/json')) {
    if (status >= 400) throw httpProblem(status, null, response.header)
    throw invalidResponse(status)
  }
  let payload = response.data
  if (typeof payload === 'string') {
    try {
      payload = JSON.parse(payload)
    } catch {
      if (status >= 400) throw httpProblem(status, null, response.header)
      throw invalidResponse(status)
    }
  }
  if (status >= 400) throw httpProblem(status, payload, response.header)
  if (validate && !validate(payload)) throw invalidResponse(status)
  return payload
}

function httpProblem(status, payload, headers) {
  const error = isRecord(payload) && isRecord(payload.error) ? payload.error : null
  if (
    error
    && typeof error.code === 'string'
    && typeof error.message === 'string'
    && typeof error.retryable === 'boolean'
    && typeof error.requestId === 'string'
  ) {
    const retryAfterSeconds = boundedRetryAfter(headerValue(headers, 'retry-after'))
    return new ApiClientError(error.code, safeProblemMessage(error.code), {
      status,
      retryable: error.retryable,
      requestId: error.requestId,
      retryAfterSeconds: error.code === 'RATE_LIMITED' ? retryAfterSeconds : 0,
    })
  }
  return new ApiClientError('HTTP_ERROR', `请求失败（HTTP ${status}）。`, {
    status,
    retryable: status >= 500,
    requestId: headerValue(headers, 'x-request-id'),
  })
}

function boundedRetryAfter(value) {
  if (!/^\d{1,5}$/.test(value)) return 0
  const parsed = Number(value)
  return parsed >= 1 && parsed <= 86400 ? parsed : 0
}

function safeProblemMessage(code) {
  const messages = {
    AUTHENTICATION_REQUIRED: '登录状态已失效，请重新进入。',
    AUTHENTICATION_FAILED: '登录信息无效，请重新登录。',
    CSRF_VALIDATION_FAILED: '安全校验失败，请刷新后重试。',
    RESOURCE_NOT_FOUND: '未找到对应记录，或当前账号无权查看。',
    VERSION_CONFLICT: '记录已在其他位置更新，请刷新后重试。',
    PRECONDITION_FAILED: '记录版本已变化，请刷新后重试。',
    RATE_LIMITED: '操作过于频繁，请稍后再试。',
    WORKER_UNAVAILABLE: '分析服务暂时不可用，请稍后重试。',
    ANALYSIS_FAILED: '本次分析未能完成，请稍后重试。',
  }
  return messages[code] || '暂时无法完成请求，请稍后重试。'
}

function invalidResponse(status = 0) {
  return new ApiClientError('INVALID_RESPONSE', '服务器响应格式无效。', { status })
}

function normalizeTransportError(error) {
  return error instanceof ApiClientError
    ? error
    : new ApiClientError('NETWORK_UNAVAILABLE', '网络暂时不可用，请稍后重试。', {
      retryable: true,
    })
}

function normalizeBaseUrl(value) {
  if (typeof value !== 'string' || !/^https?:\/\/[^\s]+\/api\/v1\/?$/.test(value)) {
    throw new TypeError('API 地址无效')
  }
  return value.replace(/\/+$/, '')
}

function normalizePath(value) {
  if (
    typeof value !== 'string'
    || !value.startsWith('/')
    || value.startsWith('//')
    || /[\r\n]/.test(value)
    || /(?:access[_-]?token|authorization|bearer)/i.test(value)
  ) throw new ApiClientError('INVALID_REQUEST', '请求信息无效，请重新操作。')
  return value
}

function normalizeMethod(value) {
  const method = typeof value === 'string' ? value.toUpperCase() : 'GET'
  if (!['GET', 'POST', 'PUT', 'PATCH', 'DELETE'].includes(method)) {
    throw new ApiClientError('INVALID_REQUEST', '请求信息无效，请重新操作。')
  }
  return method
}

function boundedInteger(value, minimum, maximum, fallback) {
  if (value === undefined) return fallback
  if (!Number.isInteger(value) || value < minimum || value > maximum) {
    throw new RangeError('网络配置超出允许范围')
  }
  return value
}

function validOperationId(value) {
  return typeof value === 'string' && /^[A-Za-z0-9][A-Za-z0-9._:-]{31,127}$/.test(value)
}

function headerValue(headers, name) {
  if (!isRecord(headers)) return ''
  const found = Object.keys(headers).find((key) => key.toLowerCase() === name)
  return found && typeof headers[found] === 'string' ? headers[found] : ''
}

function isRecord(value) {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

module.exports = {
  ApiClientError,
  createHttpClient,
  validOperationId,
}
