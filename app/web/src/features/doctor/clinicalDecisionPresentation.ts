import type { DecisionItem } from '../../domain/triage/types'

const mainBriefOnlyDetails = new Set([
  '导诊科室',
  '诊断候选',
  '鉴别方向',
  '推理路径',
])

/** Routing belongs to the patient-safe result, not the doctor's clinical brief. */
export function isPatientRoutingDecision(decision: Pick<DecisionItem, 'detail'>): boolean {
  return decision.detail.trim() === '导诊科室'
}

/** Keep the main clinical brief focused on actionable checks and disposition. */
export function isNextStepClinicalRecommendation(decision: Pick<DecisionItem, 'detail'>): boolean {
  return !mainBriefOnlyDetails.has(decision.detail.trim())
}
