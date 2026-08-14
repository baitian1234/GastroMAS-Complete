const test = require('node:test')
const assert = require('node:assert/strict')

const { createHttpClient } = require('../miniprogram/services/http-client')
const {
  OPAQUE_STORAGE_KEY,
  createOpaqueResume,
} = require('../miniprogram/services/opaque-resume')
const { createApiTriageService } = require('../miniprogram/services/api-triage-service')

const CASE_ID = '52a42fc7-e3d3-4f56-bda8-2f43182f0992'
const JOB_ID = 'c1833350-ad05-4486-aa1a-f15bc203b99c'
const CREATE_KEY = 'CreatePatient_0123456789abcdefghijklmnopqr'
const FRESH_TOKEN = 'fresh-patient-token-0123456789abcdefghijklmnopqrstuvwxyz'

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

function bootstrap(token = FRESH_TOKEN) {
  return {
    case: patientCase(),
    expiresAt: '2026-07-13T04:00:00Z',
    questionnaire: questionnaire(),
    accessToken: token,
  }
}

function createWxHarness(responses = [], initial = {}) {
  const store = new Map(Object.entries(initial))
  const requests = []
  return {
    wxLike: {
      getStorageSync(key) {
        return store.get(key)
      },
      setStorageSync(key, value) {
        store.set(key, value)
      },
      removeStorageSync(key) {
        store.delete(key)
      },
      request(options) {
        requests.push(options)
        const next = responses.shift()
        queueMicrotask(() => {
          if (next instanceof Error) options.fail(next)
          else options.success(next)
        })
        return { abort() {} }
      },
    },
    requests,
    inspect(key) {
      return store.get(key)
    },
  }
}

function jsonResponse(data, statusCode = 200, header = {}) {
  return {
    statusCode,
    data,
    header: { 'content-type': 'application/json', ...header },
  }
}

test('Mini HTTP client sends the marker and bearer only in headers', async () => {
  const harness = createWxHarness([jsonResponse(patientCase())])
  const client = createHttpClient(harness.wxLike, {
    baseUrl: 'http://127.0.0.1:8000/api/v1',
    getRetries: 0,
  })

  await client.request({
    method: 'GET',
    path: `/patient/cases/${CASE_ID}`,
    token: FRESH_TOKEN,
  })

  assert.equal(harness.requests.length, 1)
  const request = harness.requests[0]
  assert.equal(request.url, `http://127.0.0.1:8000/api/v1/patient/cases/${CASE_ID}`)
  assert.equal(request.header['X-GastroMAS-Client'], 'wechat-mini-program')
  assert.equal(request.header.Authorization, `Bearer ${FRESH_TOKEN}`)
  assert.doesNotMatch(request.url, /token|Bearer/i)
  assert.equal(request.data, undefined)
})

test('HTTP client retries bounded GET but never retries outcome-unknown mutation', async () => {
  const getHarness = createWxHarness([
    new Error('socket failed with secret payload'),
    jsonResponse(patientCase()),
  ])
  const getClient = createHttpClient(getHarness.wxLike, {
    baseUrl: 'http://127.0.0.1:8000/api/v1',
    getRetries: 1,
  })

  await getClient.request({ method: 'GET', path: `/patient/cases/${CASE_ID}` })
  assert.equal(getHarness.requests.length, 2)

  const mutationHarness = createWxHarness([new Error('unknown outcome with patient text')])
  const mutationClient = createHttpClient(mutationHarness.wxLike, {
    baseUrl: 'http://127.0.0.1:8000/api/v1',
    getRetries: 3,
  })
  await assert.rejects(
    mutationClient.request({
      method: 'POST',
      path: `/patient/cases/${CASE_ID}/submit`,
      body: { expectedRevision: 1 },
      idempotencyKey: CREATE_KEY,
    }),
    (error) => error && error.code === 'NETWORK_UNAVAILABLE'
      && !String(error.message).includes('patient text'),
  )
  assert.equal(mutationHarness.requests.length, 1)
})

test('HTTP client preserves a bounded Retry-After hint for rate limits', async () => {
  const harness = createWxHarness([jsonResponse({
    error: {
      code: 'RATE_LIMITED',
      message: 'server-owned text',
      retryable: true,
      requestId: '0e4cda75-3f0b-4bf4-a971-9460a1b12d92',
      details: null,
    },
  }, 429, { 'Retry-After': '12' })])
  const client = createHttpClient(harness.wxLike, { baseUrl: 'http://127.0.0.1:8000/api/v1' })
  await assert.rejects(
    client.request({ method: 'POST', path: '/doctor/sessions', body: { accessCode: 'x' } }),
    (error) => error.code === 'RATE_LIMITED' && error.retryAfterSeconds === 12,
  )
})

test('opaque resume storage rejects clinical fields and never stores a bearer', () => {
  const harness = createWxHarness()
  const resume = createOpaqueResume(harness.wxLike)

  assert.equal(resume.getOrCreatePendingCreate(() => CREATE_KEY), CREATE_KEY)
  resume.completeCreate(CASE_ID, 0)
  assert.throws(
    () => resume.savePatient({
      caseId: CASE_ID,
      revision: 0,
      answers: [{ questionId: 'chief_complaint', value: '呕血' }],
    }),
    /本地恢复信息无效/,
  )

  const raw = JSON.stringify(harness.inspect(OPAQUE_STORAGE_KEY))
  assert.doesNotMatch(raw, /呕血|chief_complaint|Bearer|token|access/i)
  assert.match(raw, new RegExp(CASE_ID))
  assert.match(raw, new RegExp(CREATE_KEY))
})

test('patient create persists its operation before the request and replays it for a fresh in-memory token', async () => {
  const first = createWxHarness([jsonResponse(bootstrap(), 201)])
  const firstResume = createOpaqueResume(first.wxLike)
  const firstService = createApiTriageService({
    client: createHttpClient(first.wxLike, { baseUrl: 'http://127.0.0.1:8000/api/v1' }),
    resume: firstResume,
    createOperationId: () => CREATE_KEY,
  })

  assert.equal(await firstService.createSession(), CASE_ID)
  firstResume.updatePatient(CASE_ID, { currentQuestionId: 'chief_complaint', jobId: JOB_ID })
  assert.equal(first.requests[0].header['Idempotency-Key'], CREATE_KEY)
  const persisted = JSON.stringify(first.inspect(OPAQUE_STORAGE_KEY))
  assert.match(persisted, new RegExp(CREATE_KEY))
  assert.doesNotMatch(persisted, new RegExp(FRESH_TOKEN))

  const secondToken = `${FRESH_TOKEN}-second`
  const second = createWxHarness([
    jsonResponse(bootstrap(secondToken), 201),
    jsonResponse(patientCase({
      status: 'analyzing',
      analysisStatus: 'running',
      job: {
        id: JOB_ID,
        status: 'running',
        stage: 'analyzing',
        progress: 30,
        error: null,
        createdAt: '2026-07-12T04:01:00Z',
        updatedAt: '2026-07-12T04:01:10Z',
      },
      revision: 2,
    })),
  ], { [OPAQUE_STORAGE_KEY]: first.inspect(OPAQUE_STORAGE_KEY) })
  const secondService = createApiTriageService({
    client: createHttpClient(second.wxLike, { baseUrl: 'http://127.0.0.1:8000/api/v1' }),
    resume: createOpaqueResume(second.wxLike),
    createOperationId: () => assert.fail('pending create key should be replayed'),
  })

  assert.equal(await secondService.ensurePatientSession(CASE_ID), CASE_ID)
  const restored = createOpaqueResume(second.wxLike).readPatient()
  assert.equal(restored.currentQuestionId, 'chief_complaint')
  assert.equal(restored.jobId, JOB_ID)
  await secondService.getPatientCase(CASE_ID)
  assert.equal(second.requests[0].header['Idempotency-Key'], CREATE_KEY)
  assert.equal(second.requests[1].header.Authorization, `Bearer ${secondToken}`)
  assert.doesNotMatch(JSON.stringify(second.inspect(OPAQUE_STORAGE_KEY)), new RegExp(secondToken))
})

test('strict bootstrap validator rejects Web payloads and hidden response fields', async () => {
  const webPayload = { ...bootstrap(), accessToken: undefined }
  delete webPayload.accessToken
  const hiddenPayload = { ...bootstrap(), reasoningContent: 'private chain' }
  const harness = createWxHarness([
    jsonResponse(webPayload, 201),
    jsonResponse(hiddenPayload, 201),
  ])
  const service = createApiTriageService({
    client: createHttpClient(harness.wxLike, { baseUrl: 'http://127.0.0.1:8000/api/v1' }),
    resume: createOpaqueResume(harness.wxLike),
    createOperationId: () => CREATE_KEY,
  })

  await assert.rejects(service.createSession(), (error) => error.code === 'INVALID_RESPONSE')
  await assert.rejects(service.createSession(), (error) => error.code === 'INVALID_RESPONSE')
})
