#!/usr/bin/env node

const assert = require('node:assert/strict')
const { randomBytes } = require('node:crypto')
const { createApiTriageService } = require('../miniprogram/services/api-triage-service')
const { createHttpClient } = require('../miniprogram/services/http-client')
const { createOpaqueResume } = require('../miniprogram/services/opaque-resume')

const baseUrl = process.env.GASTROMAS_MINI_API_URL || 'http://127.0.0.1:8000/api/v1'
const doctorAccessCode = process.env.GASTROMAS_DOCTOR_ACCESS_CODE
if (!doctorAccessCode) throw new Error('需要设置 GASTROMAS_DOCTOR_ACCESS_CODE')

function wxAdapter() {
  const store = new Map()
  return {
    getStorageSync(key) { return store.get(key) },
    setStorageSync(key, value) { store.set(key, value) },
    removeStorageSync(key) { store.delete(key) },
    request(options) {
      const controller = new AbortController()
      const timer = setTimeout(() => controller.abort(), options.timeout || 15000)
      fetch(options.url, {
        method: options.method,
        headers: options.header,
        body: options.data === undefined ? undefined : JSON.stringify(options.data),
        signal: controller.signal,
      }).then(async (response) => {
        const text = await response.text()
        let data = text
        try { data = text ? JSON.parse(text) : undefined } catch {}
        options.success({
          statusCode: response.status,
          data,
          header: Object.fromEntries(response.headers.entries()),
        })
      }).catch(() => options.fail()).finally(() => clearTimeout(timer))
      return { abort: () => controller.abort() }
    },
  }
}

function operationFactory() {
  let value = 0
  const runId = randomBytes(16).toString('hex')
  return () => `mini_e2e_${runId}_${String(value += 1).padStart(6, '0')}`
}

function answerFor(question) {
  const values = {
    age: 34,
    sex: 'female',
    chief_complaint: '反复上腹胀伴反酸三天',
    duration: 'd1_3',
    red_flags: ['none'],
    medical_history: '无特殊既往史',
    medication: 'none',
    additional_information: '饭后较明显',
  }
  if (Object.hasOwn(values, question.id)) return values[question.id]
  return question.required ? (question.type === 'multi' ? [question.options[0].code] : question.options[0]?.code || '无') : undefined
}

async function waitForAnalysis(service, initial) {
  let current = initial
  for (let attempt = 0; attempt < 160; attempt += 1) {
    if (current.status === 'succeeded') return current
    if (current.status === 'failed' || current.status === 'cancelled') {
      throw new Error(`分析任务进入失败终态：${current.status}`)
    }
    await new Promise((resolve) => setTimeout(resolve, 100))
    current = await service.getAnalysisJob(current.id)
  }
  throw new Error('等待真实分析任务超时')
}

async function main() {
  const wxLike = wxAdapter()
  const service = createApiTriageService({
    client: createHttpClient(wxLike, { baseUrl, getRetries: 1, timeoutMs: 15000 }),
    resume: createOpaqueResume(wxLike),
    createOperationId: operationFactory(),
  })

  const caseId = await service.createSession()
  const questionnaire = await service.getQuestionnaire(caseId)
  const answers = questionnaire.questions.flatMap((question) => {
    const value = answerFor(question)
    return value === undefined ? [] : [{ questionId: question.id, value }]
  })
  await service.saveAnswers(caseId, answers)
  let patientCase = await service.submitTriage(caseId)
  assert.ok(patientCase.job)
  await waitForAnalysis(service, patientCase.job)
  patientCase = await service.getPatientCase(caseId)
  assert.ok(patientCase.department)
  assert.ok(patientCase.action)
  assert.ok(patientCase.safetyNotice)

  await service.loginDoctor(doctorAccessCode)
  const queue = await service.listDoctorCases()
  assert.ok(queue.some((item) => item.id === caseId))
  let detail = await service.getDoctorCase(caseId)
  assert.ok(detail.clinicalAnalysis.knowledgeCitations.length > 0)
  assert.ok(detail.patientResult.department)
  if (detail.status !== 'in_consultation') detail = await service.startConsultation(caseId)
  detail = await service.completeConsultation(caseId, {
    doctorNotes: '已核对主要症状与危险信号。',
    assessment: '上消化道症状，需结合查体与检查进一步判断。',
    plan: '完善病史、查体及必要检查，症状加重及时急诊。',
  })
  assert.equal(detail.status, 'completed')
  detail = await service.saveRevision(
    caseId,
    'doctor_notes',
    '已核对主要症状、危险信号及用药情况。',
    '补充接诊核对记录',
  )
  assert.ok(detail.consultation.revisions.length > 0)
  const feedback = await service.submitFeedback(caseId, {
    category: 'helpful',
    target: 'analysis',
    comment: '知识依据路径有助于快速核对。',
  })
  assert.equal(feedback.category, 'helpful')
  await service.logoutDoctor()
  await service.logoutPatient()

  process.stdout.write(`${JSON.stringify({
    status: 'passed',
    mode: 'real-api-kg-only',
    questionnaireQuestions: questionnaire.questions.length,
    caseStatus: detail.status,
    knowledgeCitations: detail.clinicalAnalysis.knowledgeCitations.length,
    routing: {
      department: patientCase.department,
      urgency: patientCase.urgency,
    },
  })}\n`)
}

main().catch((error) => {
  process.stderr.write(`真实 API 验收失败：${error.message}\n`)
  process.exitCode = 1
})
