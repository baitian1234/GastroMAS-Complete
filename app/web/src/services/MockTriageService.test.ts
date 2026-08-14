import { beforeEach, describe, expect, it } from 'vitest'
import { scenarioCatalog } from '../test/fixtures/scenarios'
import { LocalCaseRepository } from '../test/fixtures/localCaseRepository'
import { MockTriageService } from '../test/fixtures/MockTriageService'

function makeService() {
  return new MockTriageService(new LocalCaseRepository(localStorage), { delayMs: 0 })
}

describe('MockTriageService', () => {
  beforeEach(() => localStorage.clear())

  it('exposes exactly seven fixed Chinese scenarios', () => {
    expect(scenarioCatalog).toHaveLength(7)
    expect(new Set(scenarioCatalog.map((item) => item.id)).size).toBe(7)
    expect(scenarioCatalog.every((item) => item.title.length > 0)).toBe(true)
  })

  it('restores a saved priority case from the versioned namespace', async () => {
    const service = makeService()
    await service.loadScenario('bleeding-risk')

    const cases = await service.listDoctorCases()
    expect(cases[0].chiefComplaint).toBe('黑便 2 天，伴头晕乏力')
    expect(cases[0].urgency).toBe('priority')
    expect(localStorage.getItem('gastromas-web:v1')).toContain('bleeding-risk')
  })

  it('returns identical analysis for identical scenario input', async () => {
    const first = makeService()
    await first.loadScenario('missing-information')
    const firstCase = await first.getDoctorCase('case-missing-information')

    localStorage.clear()
    const second = makeService()
    await second.loadScenario('missing-information')
    const secondCase = await second.getDoctorCase('case-missing-information')

    expect(secondCase).toEqual(firstCase)
  })

  it('keeps answers after the first analysis failure and succeeds on retry', async () => {
    const service = makeService()
    await service.loadScenario('analysis-retry')
    const sessionId = await service.createSession()
    await service.saveAnswers(sessionId, [
      { questionId: 'chief-complaint', value: '反复上腹胀满' },
    ])

    await expect(service.submitTriage(sessionId)).rejects.toThrow('暂时无法生成导诊结果')
    await expect(service.submitTriage(sessionId)).resolves.toMatchObject({ department: '消化内科' })

    const doctorCase = await service.getDoctorCase(sessionId)
    expect(doctorCase.answers).toEqual([
      { questionId: 'chief-complaint', value: '反复上腹胀满' },
    ])
    expect(doctorCase.status).toBe('waiting')
  })

  it('turns submitted patient answers into the doctor intake story', async () => {
    const service = makeService()
    await service.loadScenario('routine-digestive')
    const sessionId = await service.createSession()
    await service.saveAnswers(sessionId, [
      { questionId: 'chief-complaint', value: '饭后上腹胀满一个月' },
      { questionId: 'duration', value: '1 个月以上' },
      { questionId: 'red-flags', value: ['以上均无'] },
      { questionId: 'medication', value: '否' },
      { questionId: 'additional-description', value: '近期进食后更明显' },
    ])

    await service.submitTriage(sessionId)
    const doctorCase = await service.getDoctorCase(sessionId)

    expect(doctorCase.chiefComplaint).toBe('饭后上腹胀满一个月')
    expect(doctorCase.clinicalAnalysis.patientStory.join('')).toContain('近期进食后更明显')
    expect(doctorCase.clinicalAnalysis.evidence).toContainEqual(
      expect.objectContaining({ label: '饭后上腹胀满一个月', source: 'patient' }),
    )
    expect(doctorCase.clinicalAnalysis.sourceCount.answers).toBe(5)
  })

  it('uses the state machine for consultation and completion', async () => {
    const service = makeService()
    await service.loadScenario('routine-digestive')

    const started = await service.startConsultation('case-routine-digestive')
    expect(started.status).toBe('in_consultation')
    await service.saveConsultation(started.id, {
      doctorNotes: '患者已补充症状变化',
      assessment: '功能性消化不良可能',
      plan: '完成基础检查后复评',
    })
    const completed = await service.completeConsultation(started.id)

    expect(completed.status).toBe('completed')
    expect(completed.consultation.completedAt).toBeTruthy()
  })

  it('refuses to complete a consultation without assessment and plan', async () => {
    const service = makeService()
    await service.loadScenario('routine-digestive')
    await service.startConsultation('case-routine-digestive')

    await expect(service.completeConsultation('case-routine-digestive')).rejects.toThrow('请先填写初步判断和处置计划')
    expect((await service.getDoctorCase('case-routine-digestive')).status).toBe('in_consultation')
  })
})
