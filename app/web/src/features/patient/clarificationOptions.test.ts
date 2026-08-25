import { describe, expect, it } from 'vitest'
import {
  isExclusiveClarificationOption,
  normalizeClarificationSelection,
  serializeClarificationSelection,
  toggleClarificationOption,
} from './clarificationOptions'

describe('clarificationOptions', () => {
  it.each([1, 2, 7, 12])('preserves all %i dynamic options in model order', (count) => {
    const options = Array.from({ length: count }, (_, index) => `选项${index + 1}`)
    expect(normalizeClarificationSelection(options, [...options].reverse())).toEqual(options)
  })

  it('serializes in original model order instead of click order', () => {
    expect(serializeClarificationSelection(['恶心', '呕吐', '发热'], ['发热', '恶心'])).toBe('恶心、发热')
  })

  it.each(['以上均无', '均无', '都没有', '不知道', '不清楚', '不确定', '未知', '记不清', '无法回答'])(
    'recognizes the exact exclusive label %s',
    (label) => expect(isExclusiveClarificationOption(label)).toBe(true),
  )

  it('switches from normal choices to one exclusive choice', () => {
    expect(toggleClarificationOption(['恶心', '发热'], '以上均无', true, ['恶心', '发热', '以上均无'])).toEqual(['以上均无'])
  })

  it('switches from exclusive to normal choices and keeps normal choices combinable', () => {
    expect(toggleClarificationOption(['不清楚'], '无力', true, ['无力', '头晕', '不清楚'])).toEqual(['无力'])
    expect(toggleClarificationOption(['无力'], '头晕', true, ['无力', '头晕', '不清楚'])).toEqual(['无力', '头晕'])
    expect(isExclusiveClarificationOption('无力')).toBe(false)
  })

  it('keeps multiple exclusive labels mutually exclusive', () => {
    expect(toggleClarificationOption(['不知道'], '无法回答', true, ['不知道', '无法回答'])).toEqual(['无法回答'])
  })

  it('removes an unchecked value and rejects values absent from the current prompt', () => {
    expect(toggleClarificationOption(['恶心', '发热'], '恶心', false, ['恶心', '发热'])).toEqual(['发热'])
    expect(normalizeClarificationSelection(['恶心'], ['恶心', '旧选项'])).toEqual(['恶心'])
  })
})
