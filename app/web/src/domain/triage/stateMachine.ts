import type { CaseStatus } from './types'

export type CaseEvent =
  | 'SUBMIT'
  | 'ANALYSIS_SUCCEEDED'
  | 'ANALYSIS_FAILED'
  | 'RETRY_ANALYSIS'
  | 'START_CONSULTATION'
  | 'SAVE_DRAFT'
  | 'COMPLETE_CONSULTATION'
  | 'SAVE_REVISION'

const transitions: Record<CaseStatus, Partial<Record<CaseEvent, CaseStatus>>> = {
  draft: { SUBMIT: 'submitted' },
  submitted: {
    ANALYSIS_SUCCEEDED: 'waiting',
    ANALYSIS_FAILED: 'analysis_failed',
  },
  analyzing: {
    ANALYSIS_SUCCEEDED: 'waiting',
    ANALYSIS_FAILED: 'analysis_failed',
  },
  analysis_failed: { RETRY_ANALYSIS: 'analyzing' },
  needs_clinician_review: { START_CONSULTATION: 'in_consultation' },
  waiting: { START_CONSULTATION: 'in_consultation' },
  in_consultation: {
    SAVE_DRAFT: 'in_consultation',
    COMPLETE_CONSULTATION: 'completed',
  },
  completed: { SAVE_REVISION: 'completed' },
}

export function transitionCase(status: CaseStatus, event: CaseEvent): CaseStatus {
  const next = transitions[status][event]
  if (!next) {
    throw new Error(`不允许的病例状态转换：${status} -> ${event}`)
  }
  return next
}
