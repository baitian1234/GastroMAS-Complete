import { describe, expect, it } from 'vitest'
import { toDoctorView } from '../../domain/triage/projections'
import { makeSyntheticCase } from '../../test/fixtures/scenarios'
import { doctorMedicalRecordPresentation } from './doctorMedicalRecordPresentation'

describe('doctorMedicalRecordPresentation', () => {
  it('separates diagnosis, differential, examination and measures without reasoning text', () => {
    const caseData = toDoctorView(makeSyntheticCase('routine-digestive'))
    caseData.clinicalAnalysis.decisions.push(
      { id: 'diagnosis', label: '急性胃炎', detail: '诊断候选' },
      { id: 'differential', label: '食物不耐受', detail: '鉴别方向' },
      { id: 'exam', label: '血常规', detail: '推荐检查' },
      { id: 'measure', label: '补液观察', detail: '处置建议' },
      { id: 'routing', label: '消化内科', detail: '导诊科室' },
      { id: 'reasoning', label: '内部推理路径', detail: '推理路径' },
    )

    const result = doctorMedicalRecordPresentation(caseData)

    expect(result.primaryDiagnosis).toBe(caseData.clinicalAnalysis.candidateDirections[0])
    expect(result.secondaryDiagnoses).toContain('急性胃炎')
    expect(result.differentialDirections).toEqual(['食物不耐受'])
    expect(result.recommendedExams).toEqual(['血常规'])
    expect(result.recommendedMeasures).toEqual(['补液观察'])
    expect(JSON.stringify(result)).not.toContain('内部推理路径')
    expect(JSON.stringify(result)).not.toContain('消化内科')
  })
})
