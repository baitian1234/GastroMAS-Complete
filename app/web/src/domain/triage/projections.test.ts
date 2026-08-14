import { describe, expect, it } from 'vitest'
import { toDoctorView, toPatientView } from './projections'
import type { TriageCase } from './types'

function makeDomainFixture(criticGaps: string[] = []): TriageCase {
  return {
    id: 'case-domain-fixture',
    scenarioId: 'domain-fixture',
    displayName: '周先生',
    age: 55,
    sex: '男',
    createdAt: '2026-07-10T09:36:00+08:00',
    status: 'waiting',
    urgency: 'priority',
    chiefComplaint: '黑便 2 天，伴头晕乏力',
    answers: [],
    patientResult: {
      department: '消化内科',
      action: '建议尽快就诊',
      preparation: ['携带已有检查结果'],
      safetyNotice: '如出现晕厥或生命体征不稳，请尽快急诊处理。',
    },
    clinicalAnalysis: {
      patientStory: ['患者自述近 2 天反复黑便。'],
      evidence: [],
      mechanisms: [],
      decisions: [],
      candidateDirections: ['上消化道出血可能'],
      criticGaps,
      sourceCount: { answers: 12, history: 3, knowledge: 8 },
    },
    consultation: {
      transcript: [],
      doctorNotes: '',
      assessment: '',
      plan: '',
      revisions: [],
    },
  }
}

describe('case projections', () => {
  it('removes every doctor-only field from the patient view', () => {
    const patient = toPatientView(makeDomainFixture())

    expect(patient).not.toHaveProperty('clinicalAnalysis')
    expect(JSON.stringify(patient)).not.toContain('上消化道出血可能')
    expect(patient.department).toBe('消化内科')
    expect(patient.urgency).toBe('priority')
  })

  it('maps Critic gaps to doctor priority questions', () => {
    const question = '当前血压、心率，是否出现晕厥或心悸？'
    const doctor = toDoctorView(makeDomainFixture([question]))

    expect(doctor.priorityQuestions).toEqual([question])
  })

  it('returns a defensive copy for doctor editing', () => {
    const source = makeDomainFixture()
    const doctor = toDoctorView(source)
    doctor.consultation.assessment = '医生修改'

    expect(source.consultation.assessment).toBe('')
  })
})
