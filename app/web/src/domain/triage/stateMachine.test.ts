import { describe, expect, it } from 'vitest'
import { transitionCase } from './stateMachine'

describe('transitionCase', () => {
  it('allows the complete happy-path sequence', () => {
    expect(transitionCase('draft', 'SUBMIT')).toBe('submitted')
    expect(transitionCase('submitted', 'ANALYSIS_SUCCEEDED')).toBe('waiting')
    expect(transitionCase('waiting', 'START_CONSULTATION')).toBe('in_consultation')
    expect(transitionCase('in_consultation', 'COMPLETE_CONSULTATION')).toBe('completed')
  })

  it('preserves a failed analysis as its own retriable state', () => {
    expect(transitionCase('submitted', 'ANALYSIS_FAILED')).toBe('analysis_failed')
    expect(transitionCase('analysis_failed', 'RETRY_ANALYSIS')).toBe('analyzing')
  })

  it('rejects skipped transitions', () => {
    expect(() => transitionCase('waiting', 'COMPLETE_CONSULTATION')).toThrow(
      '不允许的病例状态转换',
    )
  })
})
