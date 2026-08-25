import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiTriageService } from './ApiTriageService'
import { HttpClient, HttpTimeoutError } from './httpClient'
import { PatientResumeRepository } from './patientResumeRepository'

type Fetcher = (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>

const CASE_ID = '52a42fc7-e3d3-4f56-bda8-2f43182f0992'
const JOB_ID = '33f8b3cf-f7b5-41f6-bda0-44625c81b196'
const RETRY_JOB_ID = '9a743023-37e7-4101-9401-91cbde771fb7'
const TRANSCRIPTION_ID = '7ad2aab9-df71-40ac-a5b7-f4e642c7a377'
const NOW = '2026-07-12T01:00:00Z'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function sequenceFetcher(...responses: Response[]) {
  return vi.fn<Fetcher>(async () => {
    const next = responses.shift()
    if (!next) throw new Error('unexpected fetch')
    return next
  })
}

function patientCase(revision: number, overrides: Record<string, unknown> = {}) {
  return {
    id: CASE_ID,
    status: revision < 2 ? 'draft' : 'waiting',
    analysisStatus: revision < 2 ? 'not_started' : 'succeeded',
    urgency: 'routine',
    department: '消化内科',
    departmentCode: 'gastroenterology',
    action: '建议预约消化内科门诊。',
    possibleDirections: revision < 2 ? [] : ['功能性消化不良'],
    recommendedExams: revision < 2 ? [] : ['血常规'],
    management: revision < 2 ? [] : ['请由接诊医生确认后续处理方案。'],
    preparation: ['整理既往资料'],
    safetyNotice: '如症状明显加重，请及时线下就医。',
    job: revision < 2 ? null : patientJob(JOB_ID),
    updatedAt: NOW,
    revision,
    ...overrides,
  }
}

function patientJob(id: string) {
  return {
    id,
    status: 'succeeded',
    stage: 'succeeded',
    progress: 100,
    error: null,
    createdAt: NOW,
    updatedAt: NOW,
  }
}

function patientMedicalRecord(revision: number) {
  return {
    caseId: CASE_ID,
    patientName: '林女士',
    age: 35,
    sex: '女',
    chiefComplaint: '右下腹疼痛一晚，伴轻微恶心',
    revision,
    updatedAt: NOW,
  }
}

function criticalAssessment(sufficient = false) {
  return {
    caseId: CASE_ID,
    mode: 'stub',
    sufficient,
    missingDimensions: sufficient ? [] : [{ dimension: 'duration', reason: '缺少持续时间' }],
    followUpPrompts: sufficient ? [] : [{
      id: 'duration',
      dimension: 'duration',
      promptText: '这种不舒服持续多久了？',
      expects: 'free_text',
      options: [],
    }],
    confidence: 0.82,
    agentVersion: 'critical-stub-v1',
    assessedAt: NOW,
    round: 0,
    maxRounds: 5,
    notice: null,
  }
}

function doctorCase(
  revision: number,
  overrides: Record<string, unknown> = {},
) {
  return {
    id: CASE_ID,
    status: 'waiting',
    analysisStatus: 'succeeded',
    urgency: 'priority',
    displayName: '匿名患者·1234',
    age: 38,
    sex: '男',
    chiefComplaint: '上腹不适',
    updatedAt: NOW,
    revision,
    department: '消化内科',
    action: '建议由消化内科医生结合面诊确认。',
    preparation: ['整理既往检查资料'],
    safetyNotice: '如出现呕血、晕厥等危险信号，请立即急诊。',
    answers: [{ questionId: 'chief_complaint', value: '上腹不适' }],
    patientStory: ['上腹不适一周。'],
    evidence: [{ id: 'e-1', label: '上腹不适', kind: 'positive', source: 'patient', citations: [] }],
    mechanisms: [{ id: 'm-1', label: '胃肠动力异常', explanation: '症状相关', evidenceIds: ['e-1'] }],
    decisions: [{ id: 'd-1', label: '消化内科评估', detail: '建议门诊', mechanismIds: ['m-1'] }],
    candidateDirections: ['功能性消化不良'],
    criticGaps: ['需补充体重变化'],
    priorityQuestions: ['近期体重是否下降？'],
    reviewRecommendations: ['医生复核'],
    provenance: {
      agentVersion: 'agent-v1',
      promptVersion: 'prompt-v1',
      provider: 'local',
      providerModel: 'kg-only',
      providerApiVersion: 'none',
      kgVersion: 'kg-v1',
      indexVersion: 'index-v1',
      embedderVersion: 'hash-v1',
      retrievalUsed: true,
    },
    knowledgeCitations: [],
    generatedAt: NOW,
    consultation: {
      transcript: ['患者补充症状'],
      doctorNotes: '',
      assessment: '',
      plan: '',
      savedAt: null,
      completedAt: null,
    },
    job: {
      id: JOB_ID,
      status: 'succeeded',
      stage: 'succeeded',
      progress: 100,
      error: null,
      createdAt: NOW,
      updatedAt: NOW,
    },
    ...overrides,
  }
}

function doctorDetail(revision: number, overrides: Record<string, unknown> = {}) {
  return {
    case: doctorCase(revision, overrides),
    patientName: null,
    presentIllness: '',
    clarificationHistory: [],
    revisions: [],
  }
}

function doctorQueueItem(revision: number) {
  const value = doctorCase(revision)
  return {
    id: value.id,
    status: value.status,
    analysisStatus: value.analysisStatus,
    urgency: value.urgency,
    displayName: value.displayName,
    age: value.age,
    sex: value.sex,
    chiefComplaint: value.chiefComplaint,
    updatedAt: value.updatedAt,
    revision: value.revision,
  }
}

function requestAt(fetcher: ReturnType<typeof sequenceFetcher>, index: number) {
  const [url, init] = fetcher.mock.calls[index]
  return {
    url,
    init,
    headers: new Headers(init?.headers),
    body: init?.body ? JSON.parse(String(init.body)) as unknown : undefined,
  }
}

describe('ApiTriageService', () => {
  beforeEach(() => {
    vi.useRealTimers()
    localStorage.clear()
    document.cookie = 'gastromas_patient_csrf=patient-csrf; path=/'
    document.cookie = 'gastromas_doctor_csrf=doctor-csrf; path=/'
  })

  it('uploads speech and saves an intake with patient CSRF, idempotency and revision guards', async () => {
    const fetcher = sequenceFetcher(
      jsonResponse({
        transcriptionId: TRANSCRIPTION_ID,
        text: '右下腹疼痛一晚',
        language: 'zh-CN',
        durationMs: 1_200,
        status: 'completed',
      }),
      jsonResponse(patientMedicalRecord(1)),
      jsonResponse(patientMedicalRecord(1)),
    )
    const resume = new PatientResumeRepository(localStorage)
    resume.save({ caseId: CASE_ID, revision: 0, etag: `"case-${CASE_ID}-r0"` })
    const service = new ApiTriageService(
      new HttpClient({ baseUrl: '/api/v1', fetcher }),
      resume,
      { createOperationId: () => 'operation-id-000000000000000000000001' },
    )
    const audio = new Blob(['voice'], { type: 'audio/webm' })

    await expect(service.transcribePatientSpeech(CASE_ID, {
      audio,
      language: 'zh-CN',
      durationMs: 1_200,
    })).resolves.toMatchObject({ transcriptionId: TRANSCRIPTION_ID, text: '右下腹疼痛一晚' })
    const [, speechInit] = fetcher.mock.calls[0]
    const speechHeaders = new Headers(speechInit?.headers)
    expect(speechInit?.body).toBeInstanceOf(FormData)
    const speechBody = speechInit?.body
    if (!(speechBody instanceof FormData)) throw new Error('expected FormData')
    expect(speechBody.get('language')).toBe('zh-CN')
    expect(speechBody.get('durationMs')).toBe('1200')
    expect(speechHeaders.has('Content-Type')).toBe(false)
    expect(speechHeaders.get('X-CSRF-Token')).toBe('patient-csrf')
    expect(speechHeaders.get('Idempotency-Key')).toBe('operation-id-000000000000000000000001')

    await expect(service.savePatientIntake(CASE_ID, {
      chiefComplaint: '右下腹疼痛一晚，伴轻微恶心',
      source: 'voice',
      transcriptionId: TRANSCRIPTION_ID,
    })).resolves.toMatchObject({ patientName: '林女士', revision: 1 })
    expect(requestAt(fetcher, 1)).toMatchObject({
      url: `/api/v1/patient/cases/${CASE_ID}/intake`,
      init: { method: 'PUT' },
      body: {
        chiefComplaint: '右下腹疼痛一晚，伴轻微恶心',
        source: 'voice',
        transcriptionId: TRANSCRIPTION_ID,
        expectedRevision: 0,
      },
    })
    expect(requestAt(fetcher, 1).headers.get('If-Match')).toBe(`"case-${CASE_ID}-r0"`)
    expect(requestAt(fetcher, 1).headers.get('Idempotency-Key')).toBe('operation-id-000000000000000000000001')

    await expect(service.getPatientMedicalRecord(CASE_ID)).resolves.toMatchObject({
      patientName: '林女士', chiefComplaint: '右下腹疼痛一晚，伴轻微恶心',
    })
    expect(requestAt(fetcher, 2)).toMatchObject({
      url: `/api/v1/patient/cases/${CASE_ID}/medical-record`,
      init: { method: 'GET' },
    })
  })

  it('assesses, restores and saves Critical clarification with revision guards', async () => {
    const assessment = criticalAssessment(false)
    const exchange = {
      id: '3cab8340-06c5-44ca-a1dd-4f45c73d1d8b',
      caseId: CASE_ID,
      round: 1,
      prompts: assessment.followUpPrompts,
      answers: [{ promptId: 'duration', value: '三天' }],
      appendedPresentIllness: '【持续时间】三天',
      createdAt: NOW,
    }
    const fetcher = sequenceFetcher(
      jsonResponse(assessment),
      jsonResponse(assessment),
      jsonResponse(exchange),
      jsonResponse({
        ...patientMedicalRecord(2),
        presentIllness: '右下腹疼痛一晚，伴轻微恶心\n【持续时间】三天',
      }),
    )
    const resume = new PatientResumeRepository(localStorage)
    resume.save({ caseId: CASE_ID, revision: 1, etag: `"case-${CASE_ID}-r1"` })
    const service = new ApiTriageService(
      new HttpClient({ baseUrl: '/api/v1', fetcher }),
      resume,
      { createOperationId: () => 'operation-id-critical-000000000001' },
    )

    await expect(service.assessCriticalCase(CASE_ID)).resolves.toMatchObject({ sufficient: false })
    await expect(service.getLatestCriticalAssessment(CASE_ID)).resolves.toMatchObject({
      followUpPrompts: [{ id: 'duration' }],
    })
    await expect(service.saveClarification(CASE_ID, {
      answers: [{ promptId: 'duration', value: '三天' }],
    })).resolves.toMatchObject({ appendedPresentIllness: '【持续时间】三天' })

    expect(requestAt(fetcher, 0)).toMatchObject({
      url: `/api/v1/patient/cases/${CASE_ID}/critical-assessment`,
      init: { method: 'POST' },
      body: {},
    })
    expect(requestAt(fetcher, 0).headers.get('Idempotency-Key')).toBe(
      'operation-id-critical-000000000001',
    )
    expect(requestAt(fetcher, 1)).toMatchObject({
      url: `/api/v1/patient/cases/${CASE_ID}/critical-assessment`,
      init: { method: 'GET' },
    })
    expect(requestAt(fetcher, 2)).toMatchObject({
      url: `/api/v1/patient/cases/${CASE_ID}/clarification`,
      init: { method: 'PUT' },
      body: {
        expectedRevision: 1,
        answers: [{ promptId: 'duration', value: '三天' }],
      },
    })
    expect(requestAt(fetcher, 2).headers.get('If-Match')).toBe(`"case-${CASE_ID}-r1"`)
    expect(requestAt(fetcher, 3)).toMatchObject({
      url: `/api/v1/patient/cases/${CASE_ID}/medical-record`,
      init: { method: 'GET' },
    })
    expect(resume.read()).toMatchObject({ caseId: CASE_ID, revision: 2 })
  })

  it('gives a Critical assessment its dedicated 90 second timeout', async () => {
    vi.useFakeTimers()
    const fetcher = vi.fn<Fetcher>(
      (_url: RequestInfo | URL, init?: RequestInit) =>
        new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () => {
            reject(new DOMException('aborted', 'AbortError'))
          })
        }),
    )
    const resume = new PatientResumeRepository(localStorage)
    resume.save({ caseId: CASE_ID, revision: 1, etag: `"case-${CASE_ID}-r1"` })
    const service = new ApiTriageService(
      new HttpClient({ baseUrl: '/api/v1', fetcher, timeoutMs: 15_000 }),
      resume,
      { createOperationId: () => 'operation-id-critical-timeout-0001' },
    )

    const request = service.assessCriticalCase(CASE_ID)
    const assertion = expect(request).rejects.toEqual(
      expect.objectContaining({
        name: 'HttpTimeoutError',
        code: 'REQUEST_TIMEOUT',
        timeoutMs: 90_000,
      }),
    )
    await vi.advanceTimersByTimeAsync(90_000)

    await assertion
    expect(fetcher).toHaveBeenCalledTimes(1)
  })

  it('implements the complete patient case, answer, submit, poll and retry API', async () => {
    const fetcher = sequenceFetcher(
      jsonResponse({
        case: patientCase(0),
        expiresAt: '2026-07-12T02:00:00Z',
        questionnaire: {
          schemaVersion: 'gastro-intake-v1',
          questions: [{
            id: 'chief_complaint',
            title: '最不舒服的是什么？',
            label: '主要不适',
            type: 'text',
            required: true,
            options: [],
            placeholder: '请描述症状',
          }],
        },
      }),
      jsonResponse({ answers: [], revision: 0, updatedAt: NOW }),
      jsonResponse({
        answers: [{ questionId: 'chief_complaint', value: '上腹不适' }],
        revision: 1,
        updatedAt: NOW,
      }),
      jsonResponse({ case: patientCase(2), job: patientJob(JOB_ID) }, 202),
      jsonResponse(patientCase(2)),
      jsonResponse(patientJob(JOB_ID)),
      jsonResponse({
        case: patientCase(3, { job: patientJob(RETRY_JOB_ID) }),
        job: patientJob(RETRY_JOB_ID),
      }, 202),
      new Response(null, { status: 204 }),
    )
    const resume = new PatientResumeRepository(localStorage)
    const service = new ApiTriageService(
      new HttpClient({ baseUrl: '/api/v1', fetcher }),
      resume,
      { createOperationId: () => 'operation-id-000000000000000000000001' },
    )

    await expect(service.createSession()).resolves.toBe(CASE_ID)
    expect((await service.getQuestionnaire(CASE_ID)).schemaVersion).toBe('gastro-intake-v1')
    await expect(service.getAnswers(CASE_ID)).resolves.toEqual([])
    await service.saveAnswers(CASE_ID, [{ questionId: 'chief_complaint', value: '上腹不适' }])
    await expect(service.submitTriage(CASE_ID)).resolves.toMatchObject({
      id: CASE_ID,
      status: 'waiting',
      analysisStatus: 'succeeded',
      department: '消化内科',
      possibleDirections: ['功能性消化不良'],
      recommendedExams: ['血常规'],
      management: ['请由接诊医生确认后续处理方案。'],
      job: { id: JOB_ID, status: 'succeeded' },
      revision: 2,
    })
    await expect(service.getPatientCase(CASE_ID)).resolves.toMatchObject({ id: CASE_ID })
    await expect(service.getAnalysisJob(JOB_ID)).resolves.toMatchObject({ id: JOB_ID })
    await expect(service.retryAnalysis(RETRY_JOB_ID)).resolves.toMatchObject({ id: CASE_ID })

    expect(requestAt(fetcher, 0)).toMatchObject({
      url: '/api/v1/patient/cases',
      body: {},
    })
    expect(requestAt(fetcher, 0).headers.get('Idempotency-Key')).toBe('operation-id-000000000000000000000001')
    expect(requestAt(fetcher, 0).headers.get('X-CSRF-Token')).toBe('patient-csrf')
    expect(requestAt(fetcher, 1)).toMatchObject({
      url: `/api/v1/patient/cases/${CASE_ID}/answers`,
      init: { method: 'GET' },
    })
    expect(requestAt(fetcher, 2).body).toEqual({
      answers: [{ questionId: 'chief_complaint', value: '上腹不适' }],
      expectedRevision: 0,
    })
    expect(requestAt(fetcher, 2).headers.get('If-Match')).toBe(`"case-${CASE_ID}-r0"`)
    expect(requestAt(fetcher, 3).body).toEqual({ expectedRevision: 1 })
    expect(requestAt(fetcher, 3).headers.get('Idempotency-Key')).toBe('operation-id-000000000000000000000001')
    expect(requestAt(fetcher, 4).url).toBe(`/api/v1/patient/cases/${CASE_ID}`)
    expect(requestAt(fetcher, 5).url).toBe(`/api/v1/patient/analysis-jobs/${JOB_ID}`)
    expect(requestAt(fetcher, 6).body).toEqual({ expectedRevision: 2 })
    expect(requestAt(fetcher, 6).url).toBe(`/api/v1/patient/analysis-jobs/${RETRY_JOB_ID}/retry`)
    expect(resume.read()).toMatchObject({
      caseId: CASE_ID,
      jobId: RETRY_JOB_ID,
      revision: 3,
      etag: `"case-${CASE_ID}-r3"`,
    })
    await expect(service.logoutPatient()).resolves.toBeUndefined()
    expect(requestAt(fetcher, 7)).toMatchObject({
      url: '/api/v1/patient/sessions/current',
      init: { method: 'DELETE' },
    })
    expect(requestAt(fetcher, 7).headers.get('X-CSRF-Token')).toBe('patient-csrf')
    expect(resume.read()).toBeNull()
  })

  it('reuses a persisted create key after an outcome-unknown network failure', async () => {
    let storageAtSend: string | null = null
    const firstFetcher = vi.fn<Fetcher>(async () => {
      storageAtSend = localStorage.getItem('gastromas-web:resume:v2')
      throw new TypeError('connection lost after send')
    })
    const first = new ApiTriageService(
      new HttpClient({ baseUrl: '/api/v1', fetcher: firstFetcher }),
      new PatientResumeRepository(localStorage),
      { createOperationId: () => 'create-operation-00000000000000003' },
    )

    await expect(first.createSession()).rejects.toThrow('connection lost after send')
    expect(storageAtSend).toContain('create-operation-00000000000000003')

    const secondFetcher = sequenceFetcher(jsonResponse({
      case: patientCase(0),
      expiresAt: '2026-07-12T02:00:00Z',
      questionnaire: { schemaVersion: 'gastro-intake-v1', questions: [] },
    }))
    const second = new ApiTriageService(
      new HttpClient({ baseUrl: '/api/v1', fetcher: secondFetcher }),
      new PatientResumeRepository(localStorage),
      { createOperationId: () => 'different-create-operation-0000000004' },
    )

    await expect(second.createSession()).resolves.toBe(CASE_ID)

    expect(requestAt(firstFetcher as ReturnType<typeof sequenceFetcher>, 0).headers.get('Idempotency-Key'))
      .toBe('create-operation-00000000000000003')
    expect(requestAt(secondFetcher, 0).headers.get('Idempotency-Key'))
      .toBe('create-operation-00000000000000003')
    const raw = localStorage.getItem('gastromas-web:resume:v2') ?? ''
    expect(raw).not.toContain('pendingCreateOperationId')
    expect(new PatientResumeRepository(localStorage).read()?.operationIds).toMatchObject({
      'create:0': 'create-operation-00000000000000003',
    })
  })

  it('reuses the persisted submit key when retrying an outcome-unknown submit at the same revision', async () => {
    const resume = new PatientResumeRepository(localStorage)
    resume.save({
      caseId: CASE_ID,
      revision: 4,
      etag: `"case-${CASE_ID}-r4"`,
    })
    const fetcher = vi.fn<Fetcher>()
      .mockRejectedValueOnce(new HttpTimeoutError(15_000))
      .mockResolvedValueOnce(jsonResponse({
        case: patientCase(5),
        job: patientJob(JOB_ID),
      }, 202))
    const firstService = new ApiTriageService(
      new HttpClient({ baseUrl: '/api/v1', fetcher }),
      resume,
      { createOperationId: () => 'submit-operation-00000000000000004' },
    )

    await expect(firstService.submitTriage(CASE_ID)).rejects.toMatchObject({
      code: 'REQUEST_TIMEOUT',
    })
    const restoredService = new ApiTriageService(
      new HttpClient({ baseUrl: '/api/v1', fetcher }),
      resume,
      { createOperationId: () => 'different-submit-operation-000000005' },
    )
    await expect(restoredService.submitTriage(CASE_ID)).resolves.toMatchObject({ id: CASE_ID })

    const first = requestAt(fetcher as ReturnType<typeof sequenceFetcher>, 0)
    const second = requestAt(fetcher as ReturnType<typeof sequenceFetcher>, 1)
    expect(first.headers.get('Idempotency-Key')).toBe('submit-operation-00000000000000004')
    expect(second.headers.get('Idempotency-Key')).toBe(first.headers.get('Idempotency-Key'))
    expect(first.body).toEqual({ expectedRevision: 4 })
    expect(second.body).toEqual(first.body)
    expect(resume.read()?.operationIds).toMatchObject({
      'submit:4': 'submit-operation-00000000000000004',
    })
  })

  it('restores the versioned questionnaire from meta after a page refresh', async () => {
    const resume = new PatientResumeRepository(localStorage)
    resume.save({ caseId: CASE_ID, revision: 2, etag: `"case-${CASE_ID}-r2"` })
    const fetcher = sequenceFetcher(jsonResponse({
      apiVersion: 'v1',
      agentMode: 'agents',
      questionnaire: { schemaVersion: 'gastro-intake-v1', questions: [] },
      runtime: null,
    }))
    const service = new ApiTriageService(
      new HttpClient({ baseUrl: '/api/v1', fetcher }),
      resume,
    )

    await expect(service.getQuestionnaire(CASE_ID)).resolves.toMatchObject({
      schemaVersion: 'gastro-intake-v1',
    })
    expect(requestAt(fetcher, 0)).toMatchObject({ url: '/api/v1/meta', init: { method: 'GET' } })
  })

  it('implements doctor login, queue, detail and every doctor mutation endpoint', async () => {
    const savedConsultation = {
      transcript: ['患者补充症状'],
      doctorNotes: '补充记录',
      assessment: '功能性消化不良可能',
      plan: '完善检查后复评',
      savedAt: NOW,
      completedAt: null,
    }
    const fetcher = sequenceFetcher(
      jsonResponse({ doctorId: 'doctor-1', displayName: '陈医生', expiresAt: '2026-07-12T02:00:00Z' }),
      jsonResponse({ items: [doctorQueueItem(3)] }),
      jsonResponse(doctorDetail(3)),
      jsonResponse(doctorDetail(4, { status: 'in_consultation' })),
      jsonResponse(doctorDetail(5, { status: 'in_consultation', consultation: savedConsultation })),
      jsonResponse(doctorDetail(6, {
        status: 'completed',
        consultation: { ...savedConsultation, completedAt: NOW },
      })),
      jsonResponse({
        id: 'revision-1',
        field: 'assessment',
        previousValue: '功能性消化不良可能',
        nextValue: '修订后的判断',
        reason: '医生修订',
        createdAt: NOW,
      }, 201),
      jsonResponse({
        case: doctorCase(7, {
          status: 'completed',
          consultation: { ...savedConsultation, assessment: '修订后的判断', completedAt: NOW },
        }),
        patientName: null,
        presentIllness: '',
        clarificationHistory: [],
        revisions: [{
          id: 'revision-1',
          field: 'assessment',
          previousValue: '功能性消化不良可能',
          nextValue: '修订后的判断',
          reason: '医生修订',
          createdAt: NOW,
        }],
      }),
      jsonResponse({
        id: 'feedback-1',
        category: 'helpful',
        target: 'analysis',
        comment: '证据链清晰',
        createdAt: NOW,
        revision: 8,
      }),
      new Response(null, { status: 204 }),
    )
    const service = new ApiTriageService(
      new HttpClient({ baseUrl: '/api/v1', fetcher }),
      new PatientResumeRepository(localStorage),
      { createOperationId: () => 'operation-id-000000000000000000000002' },
    )

    await expect(service.loginDoctor('doctor-access-code')).resolves.toMatchObject({ displayName: '陈医生' })
    await expect(service.listDoctorCases({ status: 'waiting', urgency: 'priority' })).resolves.toHaveLength(1)
    await expect(service.getDoctorCase(CASE_ID)).resolves.toMatchObject({
      id: CASE_ID,
      patientResult: {
        department: '消化内科',
        action: '建议由消化内科医生结合面诊确认。',
        preparation: ['整理既往检查资料'],
        safetyNotice: '如出现呕血、晕厥等危险信号，请立即急诊。',
      },
      clinicalAnalysis: {
        criticGaps: ['需补充体重变化'],
        provenance: {
          agentVersion: 'agent-v1',
          kgVersion: 'kg-v1',
          indexVersion: 'index-v1',
          embedderVersion: 'hash-v1',
          retrievalUsed: true,
        },
      },
    })
    await service.startConsultation(CASE_ID)
    await service.saveConsultation(CASE_ID, {
      doctorNotes: '补充记录',
      assessment: '功能性消化不良可能',
      plan: '完善检查后复评',
    })
    await service.completeConsultation(CASE_ID)
    await service.createRevision(CASE_ID, {
      field: 'assessment',
      nextValue: '修订后的判断',
      reason: '复核后修订',
    })
    await expect(service.submitFeedback(CASE_ID, {
      category: 'helpful',
      target: 'analysis',
      comment: '证据链清晰',
    })).resolves.toMatchObject({ id: 'feedback-1', revision: 8 })
    await expect(service.logoutDoctor()).resolves.toBeUndefined()

    expect(requestAt(fetcher, 0).body).toEqual({ accessCode: 'doctor-access-code' })
    expect(requestAt(fetcher, 1).url).toBe('/api/v1/doctor/cases?status=waiting&urgency=priority')
    expect(requestAt(fetcher, 2).url).toBe(`/api/v1/doctor/cases/${CASE_ID}`)
    expect(requestAt(fetcher, 3).body).toEqual({ expectedRevision: 3 })
    expect(requestAt(fetcher, 3).headers.get('If-Match')).toBe(`"case-${CASE_ID}-r3"`)
    expect(requestAt(fetcher, 3).headers.get('Idempotency-Key')).toBe('operation-id-000000000000000000000002')
    expect(requestAt(fetcher, 4).body).toEqual({
      expectedRevision: 4,
      draft: {
        transcript: ['患者补充症状'],
        doctorNotes: '补充记录',
        assessment: '功能性消化不良可能',
        plan: '完善检查后复评',
      },
    })
    expect(requestAt(fetcher, 5).body).toEqual({
      expectedRevision: 5,
      finalDraft: {
        transcript: ['患者补充症状'],
        doctorNotes: '补充记录',
        assessment: '功能性消化不良可能',
        plan: '完善检查后复评',
      },
    })
    expect(requestAt(fetcher, 6).body).toEqual({
      expectedRevision: 6,
      field: 'assessment',
      nextValue: '修订后的判断',
      reason: '复核后修订',
    })
    expect(requestAt(fetcher, 7)).toMatchObject({
      url: `/api/v1/doctor/cases/${CASE_ID}`,
      init: { method: 'GET' },
    })
    expect(requestAt(fetcher, 8).body).toEqual({
      expectedRevision: 7,
      category: 'helpful',
      target: 'analysis',
      comment: '证据链清晰',
    })
    for (const index of [3, 4, 5, 6, 8]) {
      expect(requestAt(fetcher, index).headers.get('X-CSRF-Token')).toBe('doctor-csrf')
      expect(requestAt(fetcher, index).headers.get('Idempotency-Key')).toBe('operation-id-000000000000000000000002')
    }
    expect(requestAt(fetcher, 9)).toMatchObject({
      url: '/api/v1/doctor/sessions/current',
      init: { method: 'DELETE' },
    })
  })

  it('fails closed on schema-invalid patient and doctor success payloads', async () => {
    const patient = new ApiTriageService(
      new HttpClient({
        baseUrl: '/api/v1',
        fetcher: sequenceFetcher(jsonResponse({ case: { id: CASE_ID }, questionnaire: {} })),
      }),
      new PatientResumeRepository(localStorage),
      { createOperationId: () => 'operation-id-000000000000000000000005' },
    )

    await expect(patient.createSession()).rejects.toMatchObject({
      name: 'InvalidResponseError',
      code: 'INVALID_RESPONSE',
    })

    const doctor = new ApiTriageService(
      new HttpClient({
        baseUrl: '/api/v1',
        fetcher: sequenceFetcher(jsonResponse({ case: { id: CASE_ID }, revisions: [] })),
      }),
      new PatientResumeRepository(localStorage),
    )
    await expect(doctor.getDoctorCase(CASE_ID)).rejects.toMatchObject({
      name: 'InvalidResponseError',
      code: 'INVALID_RESPONSE',
    })
  })

  it('rejects otherwise-valid Web DTOs that contain token or hidden reasoning fields', async () => {
    const patient = new ApiTriageService(
      new HttpClient({
        baseUrl: '/api/v1',
        fetcher: sequenceFetcher(jsonResponse({
          case: patientCase(0),
          expiresAt: '2026-07-12T02:00:00Z',
          questionnaire: { schemaVersion: 'gastro-intake-v1', questions: [] },
          accessToken: 'must-not-enter-web-runtime',
        })),
      }),
      new PatientResumeRepository(localStorage),
      { createOperationId: () => 'operation-id-000000000000000000000006' },
    )
    await expect(patient.createSession()).rejects.toMatchObject({ code: 'INVALID_RESPONSE' })

    const login = new ApiTriageService(
      new HttpClient({
        baseUrl: '/api/v1',
        fetcher: sequenceFetcher(jsonResponse({
          doctorId: 'doctor-1',
          displayName: '陈医生',
          expiresAt: '2026-07-12T02:00:00Z',
          accessToken: 'must-not-enter-web-runtime',
        })),
      }),
      new PatientResumeRepository(localStorage),
    )
    await expect(login.loginDoctor('doctor-access-code')).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    })

    const hiddenReasoning = {
      case: { ...doctorCase(3), reasoningContent: 'hidden chain of thought' },
      revisions: [],
    }
    const doctor = new ApiTriageService(
      new HttpClient({
        baseUrl: '/api/v1',
        fetcher: sequenceFetcher(jsonResponse(hiddenReasoning)),
      }),
      new PatientResumeRepository(localStorage),
    )
    await expect(doctor.getDoctorCase(CASE_ID)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    })
  })

  it('preserves needs_clinician_review instead of flattening it to submitted', async () => {
    const service = new ApiTriageService(
      new HttpClient({
        baseUrl: '/api/v1',
        fetcher: sequenceFetcher(jsonResponse(doctorDetail(3, {
          status: 'needs_clinician_review',
        }))),
      }),
      new PatientResumeRepository(localStorage),
    )

    await expect(service.getDoctorCase(CASE_ID)).resolves.toMatchObject({
      status: 'needs_clinician_review',
    })
  })

  it.each(['possibleDirections', 'recommendedExams', 'management'] as const)(
    'fails closed when the patient result omits advice field %s',
    async (field) => {
      const payload = { ...patientCase(3) } as Record<string, unknown>
      delete payload[field]
      const service = new ApiTriageService(
        new HttpClient({
          baseUrl: '/api/v1',
          fetcher: sequenceFetcher(jsonResponse(payload)),
        }),
        new PatientResumeRepository(localStorage),
      )

      await expect(service.getPatientCase(CASE_ID)).rejects.toMatchObject({
        code: 'INVALID_RESPONSE',
      })
    },
  )

  it('rejects patient advice that is oversized or carries hidden analysis fields', async () => {
    const fetcher = sequenceFetcher(
      jsonResponse(patientCase(3, { possibleDirections: ['诊'.repeat(301)] })),
      jsonResponse({
        ...patientCase(3),
        reasoningPaths: ['hidden chain of thought'],
      }),
    )
    const service = new ApiTriageService(
      new HttpClient({
        baseUrl: '/api/v1',
        fetcher,
      }),
      new PatientResumeRepository(localStorage),
    )

    await expect(service.getPatientCase(CASE_ID)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    })
    await expect(service.getPatientCase(CASE_ID)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    })
  })

  it.each(['department', 'action', 'preparation', 'safetyNotice'] as const)(
    'fails closed when the exact doctor detail omits routing field %s',
    async (field) => {
      const detail = doctorDetail(3)
      const caseWithoutField = { ...detail.case } as Record<string, unknown>
      delete caseWithoutField[field]
      const service = new ApiTriageService(
        new HttpClient({
          baseUrl: '/api/v1',
          fetcher: sequenceFetcher(jsonResponse({ ...detail, case: caseWithoutField })),
        }),
        new PatientResumeRepository(localStorage),
      )

      await expect(service.getDoctorCase(CASE_ID)).rejects.toMatchObject({
        code: 'INVALID_RESPONSE',
      })
    },
  )

  it('gets appointment options and creates a booking without local persistence', async () => {
    const appointment = {
      id: '60c503da-0065-42f7-a6ca-312790df8392',
      caseId: CASE_ID,
      doctorCode: 'doctor-public-1',
      doctorName: '刘明坤',
      departmentCode: 'pediatric_surgery',
      departmentName: '小儿外科',
      startsAt: '2026-08-25T01:30:00Z',
      endsAt: '2026-08-25T01:50:00Z',
      createdAt: '2026-08-25T00:10:00Z',
      timezone: 'Asia/Shanghai' as const,
    }
    const fetcher = sequenceFetcher(
      jsonResponse({
        caseId: CASE_ID,
        date: '2026-08-25',
        timezone: 'Asia/Shanghai',
        department: { code: 'pediatric_surgery', name: '小儿外科' },
        visitDirection: '急性阑尾炎（待排除）',
        doctors: [],
        appointment: null,
      }),
      jsonResponse(appointment, 201),
    )
    const service = new ApiTriageService(
      new HttpClient({ baseUrl: '/api/v1', fetcher }),
      new PatientResumeRepository(localStorage),
      { createOperationId: () => '82df75ae-fb30-443f-960d-4737f3fce950' },
    )
    const before = localStorage.length

    await expect(service.getAppointmentOptions(CASE_ID)).resolves.toMatchObject({
      department: { code: 'pediatric_surgery' },
    })
    await expect(service.createAppointment(
      CASE_ID,
      appointment.doctorCode,
      appointment.startsAt,
    )).resolves.toEqual(appointment)

    expect(requestAt(fetcher, 1).headers.get('Idempotency-Key')).toBe(
      '82df75ae-fb30-443f-960d-4737f3fce950',
    )
    expect(requestAt(fetcher, 1).headers.get('X-CSRF-Token')).toBe('patient-csrf')
    expect(localStorage.length).toBe(before)
  })
})
