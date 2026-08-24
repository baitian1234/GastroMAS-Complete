import { describe, expect, it } from 'vitest'
import {
  isApiClarificationExchange,
  isApiCriticalAssessment,
  isApiPatientMedicalRecord,
} from './contracts'

const CASE_ID = '123e4567-e89b-42d3-a456-426614174000'

function insufficientAssessment() {
  return {
    caseId: CASE_ID,
    mode: 'stub',
    sufficient: false,
    missingDimensions: [{ dimension: 'duration', reason: '缺少持续时间' }],
    followUpPrompts: [{
      id: 'duration',
      dimension: 'duration',
      promptText: '这种不舒服持续多久了？',
      expects: 'free_text',
      options: [],
    }],
    confidence: 0.8,
    agentVersion: 'critical-stub-v1',
    assessedAt: '2026-08-20T08:00:00Z',
    round: 0,
    maxRounds: 3,
    notice: null,
  }
}

describe('Critical API runtime contracts', () => {
  it('accepts the exact insufficient assessment and clarification exchange DTOs', () => {
    const assessment = insufficientAssessment()
    expect(isApiCriticalAssessment(assessment)).toBe(true)
    expect(isApiClarificationExchange({
      id: '123e4567-e89b-42d3-a456-426614174001',
      caseId: CASE_ID,
      round: 1,
      prompts: assessment.followUpPrompts,
      answers: [{ promptId: 'duration', value: '三天' }],
      appendedPresentIllness: '【持续时间】三天',
      createdAt: '2026-08-20T08:01:00Z',
    })).toBe(true)
  })

  it('rejects inconsistent verdicts and hidden extra fields', () => {
    const assessment = insufficientAssessment()
    expect(isApiCriticalAssessment({ ...assessment, followUpPrompts: [] })).toBe(false)
    expect(isApiCriticalAssessment({
      ...assessment,
      rawModelOutput: 'must never enter the web runtime',
    })).toBe(false)
    expect(isApiCriticalAssessment({
      ...assessment,
      sufficient: true,
    })).toBe(false)
  })

  it('rejects a fourth Critical prompt, dimension or clarification answer', () => {
    const assessment = insufficientAssessment()
    const fourPrompts = Array.from({ length: 4 }, (_, index) => ({
      ...assessment.followUpPrompts[0],
      id: `clarify_duration_${index}`,
    }))
    expect(isApiCriticalAssessment({
      ...assessment,
      followUpPrompts: fourPrompts,
    })).toBe(false)
    expect(isApiCriticalAssessment({
      ...assessment,
      missingDimensions: Array.from({ length: 4 }, () => ({
        dimension: 'duration',
        reason: '缺少持续时间',
      })),
    })).toBe(false)
    expect(isApiClarificationExchange({
      id: '123e4567-e89b-42d3-a456-426614174001',
      caseId: CASE_ID,
      round: 1,
      prompts: fourPrompts,
      answers: fourPrompts.map((prompt) => ({
        promptId: prompt.id,
        value: '三天',
      })),
      appendedPresentIllness: '补充回答',
      createdAt: '2026-08-20T08:01:00Z',
    })).toBe(false)
  })

  it('accepts a bounded present illness and rejects oversized clinical text', () => {
    const record = {
      caseId: CASE_ID,
      patientName: '林女士',
      age: 35,
      sex: '女',
      chiefComplaint: '右下腹疼痛一晚',
      presentIllness: '右下腹疼痛一晚\n【持续时间】三天',
      updatedAt: '2026-08-20T08:00:00Z',
      revision: 2,
    }
    expect(isApiPatientMedicalRecord(record)).toBe(true)
    expect(isApiPatientMedicalRecord({
      ...record,
      presentIllness: '症'.repeat(8_001),
    })).toBe(false)
  })
})
