import { beforeEach, describe, expect, it } from 'vitest'
import { PatientResumeRepository } from './patientResumeRepository'

const CASE_ID = '52a42fc7-e3d3-4f56-bda8-2f43182f0992'
const JOB_ID = '33f8b3cf-f7b5-41f6-bda0-44625c81b196'

describe('PatientResumeRepository', () => {
  beforeEach(() => localStorage.clear())

  it('round-trips only opaque identifiers, revision and ETag metadata', () => {
    const repository = new PatientResumeRepository(localStorage)
    repository.save({
      caseId: CASE_ID,
      currentQuestionId: 'chief_complaint',
      jobId: JOB_ID,
      revision: 2,
      etag: `"case-${CASE_ID}-r2"`,
      operationIds: { 'submit:2': 'submit-operation-00000000000000001' },
    })

    expect(repository.read()).toEqual({
      caseId: CASE_ID,
      currentQuestionId: 'chief_complaint',
      jobId: JOB_ID,
      revision: 2,
      etag: `"case-${CASE_ID}-r2"`,
      operationIds: { 'submit:2': 'submit-operation-00000000000000001' },
    })
  })

  it('does not persist clinical answers, credentials or arbitrary caller fields', () => {
    const repository = new PatientResumeRepository(localStorage)
    repository.save({
      caseId: CASE_ID,
      revision: 1,
      patientToken: 'patient-secret-token',
      doctorToken: 'doctor-secret-token',
      answers: [{ questionId: 'chief_complaint', value: '黑便' }],
      analysis: { diagnosis: 'private clinical result' },
    } as never)

    const raw = localStorage.getItem('gastromas-web:resume:v2') ?? ''
    expect(raw).not.toContain('黑便')
    expect(raw).not.toContain('private clinical result')
    expect(raw).not.toContain('secret-token')
    expect(raw).not.toContain('answers')
    expect(repository.read()).toEqual({ caseId: CASE_ID, revision: 1 })
  })

  it('keeps a stable opaque idempotency id for the same operation revision', () => {
    const repository = new PatientResumeRepository(localStorage)
    repository.save({ caseId: CASE_ID, revision: 4 })
    const create = () => 'submit-operation-00000000000000004'

    const first = repository.getOrCreateOperationId(CASE_ID, 'submit:4', create)
    const second = repository.getOrCreateOperationId(CASE_ID, 'submit:4', () => 'must-not-win')

    expect(first).toBe('submit-operation-00000000000000004')
    expect(second).toBe(first)
  })

  it('persists a pending create operation before a case id exists and promotes it on success', () => {
    const repository = new PatientResumeRepository(localStorage)
    const first = repository.getOrCreatePendingCreateOperationId(
      () => 'create-operation-00000000000000001',
    )
    const second = repository.getOrCreatePendingCreateOperationId(() => 'must-not-win')

    expect(first).toBe('create-operation-00000000000000001')
    expect(second).toBe(first)
    expect(localStorage.getItem('gastromas-web:resume:v2')).toContain('pendingCreateOperationId')
    expect(repository.read()).toBeNull()

    repository.completePendingCreate(CASE_ID, 0)

    const raw = localStorage.getItem('gastromas-web:resume:v2') ?? ''
    expect(raw).not.toContain('pendingCreateOperationId')
    expect(repository.read()).toEqual({
      caseId: CASE_ID,
      revision: 0,
      etag: `"case-${CASE_ID}-r0"`,
      operationIds: { 'create:0': first },
    })
  })

  it('requires canonical UUIDv4 case and job ids and an ETag bound to both case and revision', () => {
    const repository = new PatientResumeRepository(localStorage)

    expect(() => repository.save({ caseId: 'case_1', revision: 0 })).toThrow('本地恢复信息无效')
    expect(() => repository.save({ caseId: CASE_ID.toUpperCase(), revision: 0 })).toThrow('本地恢复信息无效')
    expect(() => repository.save({ caseId: CASE_ID, jobId: 'job_1', revision: 0 })).toThrow('本地恢复信息无效')
    expect(() => repository.save({
      caseId: CASE_ID,
      revision: 2,
      etag: `"case-${CASE_ID}-r1"`,
    })).toThrow('本地恢复信息无效')
    expect(() => repository.save({
      caseId: CASE_ID,
      revision: 2,
      etag: `"case-${JOB_ID}-r2"`,
    })).toThrow('本地恢复信息无效')
  })

  it('rejects malformed stored data without silently deleting it', () => {
    const raw = JSON.stringify({ version: 2, caseId: CASE_ID, revision: 1, answers: ['黑便'] })
    localStorage.setItem('gastromas-web:resume:v2', raw)
    const repository = new PatientResumeRepository(localStorage)

    expect(() => repository.read()).toThrow('本地恢复信息无效')
    expect(localStorage.getItem('gastromas-web:resume:v2')).toBe(raw)
  })

  it('clears only the resume namespace', () => {
    localStorage.setItem('unrelated', 'keep')
    const repository = new PatientResumeRepository(localStorage)
    repository.save({ caseId: CASE_ID, revision: 0 })

    repository.clear()

    expect(repository.read()).toBeNull()
    expect(localStorage.getItem('unrelated')).toBe('keep')
  })
})
