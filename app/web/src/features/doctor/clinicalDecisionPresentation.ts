import type { DecisionItem } from '../../domain/triage/types'

/** Routing belongs to the patient-safe result, not the doctor's clinical brief. */
export function isPatientRoutingDecision(decision: Pick<DecisionItem, 'detail'>): boolean {
  return decision.detail.trim() === '导诊科室'
}
