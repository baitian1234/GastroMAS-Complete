const test = require('node:test')
const assert = require('node:assert/strict')

const { createOpaqueResume } = require('../miniprogram/services/opaque-resume')
const { createApiTriageService } = require('../miniprogram/services/api-triage-service')

const CASE_ID = '52a42fc7-e3d3-4f56-bda8-2f43182f0992'
const JOB_ID = 'c1833350-ad05-4486-aa1a-f15bc203b99c'
const CREATE_KEY = 'CreatePatient_0123456789abcdefghijklmnopqr'
const PATIENT_TOKEN = 'patient-token-0123456789abcdefghijklmnopqrstuvwxyz'
const DOCTOR_TOKEN = 'doctor-token-0123456789abcdefghijklmnopqrstuvwxyz'

test('server meta contract includes the public API version and server questionnaire', async () => {
  const questionnaire = {
    schemaVersion: 'gastromas-questionnaire-v1',
    questions: [{
      id: 'chief_complaint',
      title: '请描述主要不适',
      label: '主要不适',
      type: 'text',
      required: true,
      options: [],
      placeholder: '请输入',
    }],
  }
  const client = fakeClient([{
    apiVersion: 'v1',
    agentMode: 'kg_only',
    questionnaire,
    runtime: null,
  }])
  const resume = createOpaqueResume(memoryWx())
  const service = createApiTriageService({ client, resume, createOperationId: operationFactory() })
  const received = await service.getQuestionnaire('uncached-case')
  assert.deepEqual(received, questionnaire)
})

function memoryWx() {
  const store = new Map()
  return {
    getStorageSync(key) { return store.get(key) },
    setStorageSync(key, value) { store.set(key, value) },
    removeStorageSync(key) { store.delete(key) },
  }
}

function operationFactory() {
  let count = 0
  return () => `Operation_${String(count += 1).padStart(3, '0')}_0123456789abcdefghijklmnopqr`
}

function fakeClient(responses) {
  const requests = []
  return {
    requests,
    async request(input) {
      requests.push(input)
      const next = responses.shift()
      if (next instanceof Error) throw next
      if (input.validate && !input.validate(next)) {
        const error = new Error('服务器响应格式无效。')
        error.code = 'INVALID_RESPONSE'
        throw error
      }
      return structuredClone(next)
    },
  }
}

function job(overrides = {}) {
  return {
    id: JOB_ID,
    status: 'running',
    stage: 'analyzing',
    progress: 35,
    error: null,
    createdAt: '2026-07-12T04:00:00Z',
    updatedAt: '2026-07-12T04:00:10Z',
    ...overrides,
  }
}

function patientCase(overrides = {}) {
  return {
    id: CASE_ID,
    status: 'draft',
    analysisStatus: 'not_started',
    urgency: 'routine',
    department: null,
    action: null,
    preparation: [],
    safetyNotice: '症状加重时请及时就医。',
    job: null,
    updatedAt: '2026-07-12T04:00:00Z',
    revision: 0,
    ...overrides,
  }
}

function questionnaire() {
  return {
    schemaVersion: 'gastro-intake-v1',
    questions: [{
      id: 'chief_complaint',
      title: '请说明最主要的不适',
      label: '主要不适',
      type: 'text',
      required: true,
      options: [],
      placeholder: '例如：腹痛两天',
    }],
  }
}

function bootstrap() {
  return {
    case: patientCase(),
    expiresAt: '2026-07-13T04:00:00Z',
    questionnaire: questionnaire(),
    accessToken: PATIENT_TOKEN,
  }
}

function doctorQueueItem(overrides = {}) {
  return {
    id: CASE_ID,
    status: 'needs_clinician_review',
    analysisStatus: 'succeeded',
    urgency: 'priority',
    displayName: '匿名患者·1234',
    age: 58,
    sex: '男',
    chiefComplaint: '呕血伴黑便',
    updatedAt: '2026-07-12T04:01:00Z',
    revision: 3,
    ...overrides,
  }
}

function doctorDetail(overrides = {}) {
  const caseData = {
    ...doctorQueueItem(),
    department: '消化内科',
    action: '请尽快由医生进行线下评估。',
    preparation: ['携带既往检查资料'],
    safetyNotice: '如再次呕血或晕厥请立即急诊。',
    answers: [{ questionId: 'chief_complaint', value: '呕血伴黑便' }],
    patientStory: ['患者近一天出现呕血伴黑便。'],
    evidence: [{
      id: 'e1',
      label: '呕血',
      kind: 'risk',
      source: 'patient',
      citations: [],
    }],
    mechanisms: [{
      id: 'm1',
      label: '上消化道出血机制',
      explanation: '需结合检查确认。',
      evidenceIds: ['e1'],
    }],
    decisions: [{
      id: 'd1',
      label: '推荐检查',
      detail: '血常规',
      mechanismIds: ['m1'],
    }],
    candidateDirections: [],
    criticGaps: ['需核对生命体征'],
    priorityQuestions: ['是否再次晕厥？'],
    reviewRecommendations: ['优先评估循环状态'],
    provenance: {
      agentVersion: 'gastromas-kg-only-runtime-v1',
      promptVersion: 'not-applicable-kg-only-v1',
      provider: 'local-knowledge-graph',
      providerModel: 'kg-only-conservative-v1',
      providerApiVersion: 'offline-v1',
      kgVersion: 'merged-v1',
      indexVersion: 'index-v1',
      embedderVersion: 'blake2b-char-ngram-v1',
      retrievalUsed: true,
    },
    knowledgeCitations: [],
    generatedAt: '2026-07-12T04:00:30Z',
    consultation: {
      transcript: [],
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
      createdAt: '2026-07-12T04:00:00Z',
      updatedAt: '2026-07-12T04:00:30Z',
    },
    ...overrides,
  }
  return { case: caseData, revisions: [] }
}

function serviceWith(responses) {
  const client = fakeClient(responses)
  const service = createApiTriageService({
    client,
    resume: createOpaqueResume(memoryWx()),
    createOperationId: operationFactory(),
  })
  return { client, service }
}

test('patient API flow uses revision, strong ETag and stable operation ids end to end', async () => {
  const answers = [{ questionId: 'chief_complaint', value: '腹痛两天' }]
  const saved = { answers, revision: 1, updatedAt: '2026-07-12T04:00:01Z' }
  const submittedCase = patientCase({
    status: 'analyzing',
    analysisStatus: 'running',
    job: job(),
    revision: 2,
  })
  const accepted = { case: submittedCase, job: job() }
  const failedJob = job({
    status: 'failed',
    stage: 'failed',
    progress: 35,
    error: 'ANALYSIS_FAILED',
  })
  const retryAccepted = {
    case: patientCase({
      status: 'analyzing',
      analysisStatus: 'queued',
      job: job({ status: 'queued', stage: 'queued', progress: 0 }),
      revision: 3,
    }),
    job: job({ status: 'queued', stage: 'queued', progress: 0 }),
  }
  const { client, service } = serviceWith([
    bootstrap(),
    { answers: [], revision: 0, updatedAt: '2026-07-12T04:00:00Z' },
    saved,
    accepted,
    failedJob,
    retryAccepted,
  ])

  assert.equal(await service.createSession(), CASE_ID)
  assert.deepEqual(await service.getAnswers(CASE_ID), [])
  await service.saveAnswers(CASE_ID, answers)
  const submitted = await service.submitTriage(CASE_ID)
  assert.equal(submitted.status, 'analyzing')
  assert.equal((await service.getAnalysisJob(JOB_ID)).error, 'ANALYSIS_FAILED')
  assert.equal((await service.retryAnalysis(JOB_ID)).revision, 3)

  const saveRequest = client.requests[2]
  assert.equal(saveRequest.method, 'PUT')
  assert.deepEqual(saveRequest.body, { answers, expectedRevision: 0 })
  assert.equal(saveRequest.ifMatch, `"case-${CASE_ID}-r0"`)
  assert.match(saveRequest.idempotencyKey, /^Operation_/)
  const submitRequest = client.requests[3]
  assert.deepEqual(submitRequest.body, { expectedRevision: 1 })
  assert.equal(submitRequest.ifMatch, `"case-${CASE_ID}-r1"`)
  const retryRequest = client.requests[5]
  assert.equal(retryRequest.path, `/patient/analysis-jobs/${JOB_ID}/retry`)
  assert.deepEqual(retryRequest.body, { expectedRevision: 2 })
  assert.equal(retryRequest.token, PATIENT_TOKEN)
})

test('patient logout clears memory and opaque resume even when the network outcome is unknown', async () => {
  const networkError = Object.assign(new Error('network'), { code: 'NETWORK_UNAVAILABLE' })
  const { service } = serviceWith([bootstrap(), networkError])
  await service.createSession()

  await assert.rejects(service.logoutPatient(), /network/)
  await assert.rejects(
    service.getPatientCase(CASE_ID),
    (error) => error.code === 'AUTHENTICATION_REQUIRED',
  )
})

test('doctor API flow maps real routing and completes with one atomic final draft', async () => {
  const started = doctorDetail({
    status: 'in_consultation',
    revision: 4,
    consultation: {
      transcript: [],
      doctorNotes: '',
      assessment: '',
      plan: '',
      savedAt: '2026-07-12T04:02:00Z',
      completedAt: null,
    },
  })
  const completed = doctorDetail({
    status: 'completed',
    revision: 5,
    consultation: {
      transcript: [],
      doctorNotes: '已核对生命体征',
      assessment: '上消化道出血待排',
      plan: '完善血常规并急诊评估',
      savedAt: '2026-07-12T04:03:00Z',
      completedAt: '2026-07-12T04:03:00Z',
    },
  })
  const revision = {
    id: 'revision-1',
    field: 'doctor_notes',
    previousValue: '已核对生命体征',
    nextValue: '已再次核对生命体征',
    reason: '补充记录',
    createdAt: '2026-07-12T04:04:00Z',
  }
  const feedback = {
    id: 'feedback-1',
    category: 'helpful',
    target: 'analysis',
    comment: '图谱路径有助于复核',
    createdAt: '2026-07-12T04:05:00Z',
    revision: 7,
  }
  const { client, service } = serviceWith([
    {
      doctorId: 'doctor-primary',
      displayName: '张医生',
      expiresAt: '2026-07-12T12:00:00Z',
      accessToken: DOCTOR_TOKEN,
    },
    { items: [doctorQueueItem()] },
    doctorDetail(),
    started,
    completed,
    revision,
    completed,
    feedback,
  ])

  const identity = await service.loginDoctor('local-access-code')
  assert.equal(identity.displayName, '张医生')
  const queue = await service.listDoctorCases({ urgency: 'priority' })
  assert.equal(queue[0].chiefComplaint, '呕血伴黑便')
  const detail = await service.getDoctorCase(CASE_ID)
  assert.equal(detail.patientResult.department, '消化内科')
  assert.equal(detail.patientResult.safetyNotice, '如再次呕血或晕厥请立即急诊。')
  await service.startConsultation(CASE_ID)
  const finalDraft = {
    doctorNotes: '已核对生命体征',
    assessment: '上消化道出血待排',
    plan: '完善血常规并急诊评估',
  }
  await service.completeConsultation(CASE_ID, finalDraft)
  await service.saveRevision(CASE_ID, 'doctor_notes', '已再次核对生命体征', '补充记录')
  await service.submitFeedback(CASE_ID, {
    category: 'helpful',
    target: 'analysis',
    comment: '图谱路径有助于复核',
  })

  assert.equal(client.requests[0].body.accessCode, 'local-access-code')
  assert.equal(client.requests[1].token, DOCTOR_TOKEN)
  assert.equal(client.requests[1].path, '/doctor/cases?urgency=priority')
  const completeRequest = client.requests[4]
  assert.equal(completeRequest.path, `/doctor/cases/${CASE_ID}/complete`)
  assert.deepEqual(completeRequest.body, {
    expectedRevision: 4,
    finalDraft: { transcript: [], ...finalDraft },
  })
  assert.equal(completeRequest.ifMatch, `"case-${CASE_ID}-r4"`)
  const revisionRequest = client.requests[5]
  assert.deepEqual(revisionRequest.body, {
    expectedRevision: 5,
    field: 'doctor_notes',
    nextValue: '已再次核对生命体征',
    reason: '补充记录',
  })
  assert.equal(client.requests[7].body.comment, '图谱路径有助于复核')
})

test('doctor logout clears its bearer after a failed request', async () => {
  const failure = Object.assign(new Error('outcome unknown'), { code: 'NETWORK_UNAVAILABLE' })
  const { service } = serviceWith([
    {
      doctorId: 'doctor-primary',
      displayName: '张医生',
      expiresAt: '2026-07-12T12:00:00Z',
      accessToken: DOCTOR_TOKEN,
    },
    failure,
  ])
  await service.loginDoctor('local-access-code')

  await assert.rejects(service.logoutDoctor(), /outcome unknown/)
  await assert.rejects(
    service.listDoctorCases(),
    (error) => error.code === 'AUTHENTICATION_REQUIRED',
  )
})

test('authentication failures invalidate in-memory Mini sessions', async () => {
  const authError = Object.assign(new Error('expired'), { code: 'AUTHENTICATION_REQUIRED' })
  const { service } = serviceWith([
    {
      doctorId: 'doctor-primary',
      displayName: '张医生',
      expiresAt: '2026-07-12T12:00:00Z',
      accessToken: DOCTOR_TOKEN,
    },
    authError,
  ])
  await service.loginDoctor('local-access-code')
  await assert.rejects(service.listDoctorCases(), (error) => error.code === 'AUTHENTICATION_REQUIRED')
  assert.equal(service.hasDoctorSession(), false)
})

test('doctor version conflicts discard stale detail before the next mutation', async () => {
  const conflict = Object.assign(new Error('stale'), { code: 'VERSION_CONFLICT' })
  const fresh = doctorDetail({ status: 'in_consultation', revision: 4 })
  const saved = doctorDetail({
    status: 'in_consultation',
    revision: 5,
    consultation: {
      transcript: [],
      doctorNotes: '补充记录',
      assessment: '待评估',
      plan: '完善检查',
      savedAt: '2026-07-12T04:06:00Z',
      completedAt: null,
    },
  })
  const { client, service } = serviceWith([
    {
      doctorId: 'doctor-primary',
      displayName: '张医生',
      expiresAt: '2026-07-12T12:00:00Z',
      accessToken: DOCTOR_TOKEN,
    },
    doctorDetail({ status: 'in_consultation', revision: 3 }),
    conflict,
    fresh,
    saved,
  ])
  await service.loginDoctor('local-access-code')
  await service.getDoctorCase(CASE_ID)
  const patch = { doctorNotes: '补充记录', assessment: '待评估', plan: '完善检查' }
  await assert.rejects(service.saveConsultation(CASE_ID, patch), (error) => error.code === 'VERSION_CONFLICT')
  await service.saveConsultation(CASE_ID, patch)
  assert.equal(client.requests[3].method, 'GET')
  assert.equal(client.requests[4].body.expectedRevision, 4)
})
