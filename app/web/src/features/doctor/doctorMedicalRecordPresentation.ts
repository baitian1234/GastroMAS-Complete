import type { DoctorCaseView } from '../../domain/triage/types'

export interface DoctorMedicalRecordPresentation {
  primaryDiagnosis: string | null
  secondaryDiagnoses: string[]
  differentialDirections: string[]
  recommendedExams: string[]
  recommendedMeasures: string[]
}

export function doctorMedicalRecordPresentation(
  caseData: DoctorCaseView,
): DoctorMedicalRecordPresentation {
  const diagnosisCandidates = unique([
    ...caseData.clinicalAnalysis.candidateDirections,
    ...labelsFor(caseData, '诊断候选'),
  ])
  return {
    primaryDiagnosis: diagnosisCandidates[0] ?? null,
    secondaryDiagnoses: diagnosisCandidates.slice(1),
    differentialDirections: unique(labelsFor(caseData, '鉴别方向')),
    recommendedExams: unique(labelsFor(caseData, '推荐检查')),
    recommendedMeasures: unique(labelsFor(caseData, '处置建议')),
  }
}

function labelsFor(caseData: DoctorCaseView, detail: string): string[] {
  return caseData.clinicalAnalysis.decisions
    .filter((item) => item.detail === detail)
    .map((item) => item.label)
}

function unique(values: string[]): string[] {
  const seen = new Set<string>()
  return values.filter((value) => {
    const normalized = value.trim()
    if (!normalized || seen.has(normalized)) return false
    seen.add(normalized)
    return true
  })
}
