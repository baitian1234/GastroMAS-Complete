export interface RuntimeConfig {
  apiBaseUrl: string
  requestTimeoutMs: number
  getRetries: number
}

interface RuntimeEnv {
  readonly [key: string]: unknown
  VITE_GASTROMAS_API_BASE_URL?: string
  VITE_GASTROMAS_REQUEST_TIMEOUT_MS?: string
  VITE_GASTROMAS_GET_RETRIES?: string
}

const DEFAULT_CONFIG: RuntimeConfig = {
  apiBaseUrl: '/api/v1',
  requestTimeoutMs: 15_000,
  getRetries: 1,
}

export function resolveRuntimeConfig(env: RuntimeEnv): RuntimeConfig {
  const configuredBaseUrl = env.VITE_GASTROMAS_API_BASE_URL?.trim()
  return {
    apiBaseUrl: configuredBaseUrl
      ? configuredBaseUrl.replace(/\/+$/, '')
      : DEFAULT_CONFIG.apiBaseUrl,
    requestTimeoutMs: boundedInteger(
      env.VITE_GASTROMAS_REQUEST_TIMEOUT_MS,
      1_000,
      120_000,
      DEFAULT_CONFIG.requestTimeoutMs,
    ),
    getRetries: boundedInteger(
      env.VITE_GASTROMAS_GET_RETRIES,
      0,
      3,
      DEFAULT_CONFIG.getRetries,
    ),
  }
}

export const runtimeConfig = resolveRuntimeConfig(import.meta.env)

function boundedInteger(
  raw: string | undefined,
  minimum: number,
  maximum: number,
  fallback: number,
): number {
  if (raw === undefined || !/^(?:0|[1-9][0-9]*)$/.test(raw)) return fallback
  const value = Number(raw)
  return Number.isSafeInteger(value) && value >= minimum && value <= maximum
    ? value
    : fallback
}
