import type { DoctorCaseView, PatientCaseView, TriageCase } from './types'

export function toPatientView(caseData: TriageCase): PatientCaseView {
  return {
    id: caseData.id,
    status: caseData.status,
    analysisStatus: caseData.status === 'analysis_failed'
      ? 'failed'
      : ['waiting', 'in_consultation', 'completed'].includes(caseData.status)
        ? 'succeeded'
        : caseData.status === 'draft' ? 'not_started' : 'running',
    department: caseData.patientResult.department,
    departmentCode: null,
    urgency: caseData.urgency,
    action: caseData.patientResult.action,
    possibleDirections: [],
    recommendedExams: [],
    management: [],
    preparation: [...caseData.patientResult.preparation],
    safetyNotice: caseData.patientResult.safetyNotice,
    job: null,
    updatedAt: caseData.createdAt,
    revision: 0,
  }
}

export function toDoctorView(caseData: TriageCase): DoctorCaseView {
  const clone = structuredClone(caseData)
  return {
    ...clone,
    analysisStatus: caseData.status === 'analysis_failed'
      ? 'failed'
      : ['waiting', 'needs_clinician_review', 'in_consultation', 'completed'].includes(caseData.status)
        ? 'succeeded'
        : caseData.status === 'draft' ? 'not_started' : 'running',
    updatedAt: clone.createdAt,
    revision: 0,
    priorityQuestions: [...clone.clinicalAnalysis.criticGaps],
    patientName: null,
    presentIllness: '',
    clarificationHistory: [],
  }
}
