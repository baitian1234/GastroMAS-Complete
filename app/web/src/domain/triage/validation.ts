import type { AnswerValue } from './types'

export function validateAnswer(required: boolean, value: AnswerValue | undefined): string | null {
  if (!required) return null
  if (value === undefined) return '请完成当前问题'
  if (typeof value === 'string' && value.trim() === '') return '请完成当前问题'
  if (Array.isArray(value) && value.length === 0) return '请完成当前问题'
  return null
}
