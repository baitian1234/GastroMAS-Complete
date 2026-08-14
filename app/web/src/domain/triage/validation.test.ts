import { describe, expect, it } from 'vitest'
import { validateAnswer } from './validation'

describe('validateAnswer', () => {
  it.each([undefined, '', '   ', []])('rejects an empty required answer: %j', (value) => {
    expect(validateAnswer(true, value)).toBe('请完成当前问题')
  })

  it.each([0, 2, '黑便', ['头晕']])('accepts a completed required answer: %j', (value) => {
    expect(validateAnswer(true, value)).toBeNull()
  })

  it('accepts an empty optional answer', () => {
    expect(validateAnswer(false, undefined)).toBeNull()
  })
})
