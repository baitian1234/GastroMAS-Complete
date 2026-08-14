import { describe, expect, it } from 'vitest'
import { resolveRuntimeConfig } from './runtime'

describe('resolveRuntimeConfig', () => {
  it('uses the same-origin v1 API and a bounded timeout by default', () => {
    expect(resolveRuntimeConfig({})).toEqual({
      apiBaseUrl: '/api/v1',
      requestTimeoutMs: 15_000,
      getRetries: 1,
    })
  })

  it('normalizes an explicit API base URL without changing its origin', () => {
    expect(resolveRuntimeConfig({
      VITE_GASTROMAS_API_BASE_URL: 'https://api.example.test/api/v1/',
      VITE_GASTROMAS_REQUEST_TIMEOUT_MS: '20000',
      VITE_GASTROMAS_GET_RETRIES: '2',
    })).toEqual({
      apiBaseUrl: 'https://api.example.test/api/v1',
      requestTimeoutMs: 20_000,
      getRetries: 2,
    })
  })

  it('falls back safely for invalid timeout and retry settings', () => {
    expect(resolveRuntimeConfig({
      VITE_GASTROMAS_REQUEST_TIMEOUT_MS: 'unbounded',
      VITE_GASTROMAS_GET_RETRIES: '99',
    })).toMatchObject({ requestTimeoutMs: 15_000, getRetries: 1 })
  })
})
