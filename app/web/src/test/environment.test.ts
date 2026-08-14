import { describe, expect, it } from 'vitest'

describe('browser test environment', () => {
  it('provides the browser Storage API through window.localStorage', () => {
    expect(typeof window.localStorage.clear).toBe('function')
  })

  it('exposes the same Storage API on globalThis for browser-oriented tests', () => {
    expect(typeof globalThis.localStorage.clear).toBe('function')
  })
})
