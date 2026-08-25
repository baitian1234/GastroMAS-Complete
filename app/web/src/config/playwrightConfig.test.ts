import { describe, expect, it } from 'vitest'
import { e2eWebServerCommand } from './e2ePreview'

describe('Playwright preview isolation', () => {
  it('builds test-only assets outside the normal preview directory', () => {
    expect(e2eWebServerCommand(4173)).toContain('--outDir .e2e-dist')
  })
})
