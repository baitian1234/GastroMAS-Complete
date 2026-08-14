import type { APIRequestContext, Page } from '@playwright/test'

const configuredApiPort = Number(process.env.GASTROMAS_E2E_API_PORT ?? 8000)
if (!Number.isInteger(configuredApiPort) || configuredApiPort < 1 || configuredApiPort > 65_535) {
  throw new Error('GASTROMAS_E2E_API_PORT must be an integer TCP port')
}

export const API_BASE = `http://127.0.0.1:${configuredApiPort}/api/v1`
export const DOCTOR_ACCESS_CODE = 'doctor-access-code-strong'

const MINI = { 'X-GastroMAS-Client': 'wechat-mini-program' }

function operationKey(prefix: string): string {
  return `${prefix}_${crypto.randomUUID().replaceAll('-', '')}`
}

function miniAuth(token: string) {
  return { ...MINI, Authorization: `Bearer ${token}` }
}

export async function createAnalyzedCase(
  request: APIRequestContext,
  chiefComplaint = '黑便 2 天，伴头晕乏力',
): Promise<string> {
  const createdResponse = await request.post(`${API_BASE}/patient/cases`, {
    data: {},
    headers: { ...MINI, 'Idempotency-Key': operationKey('e2e-create') },
  })
  if (createdResponse.status() !== 201) throw new Error(`patient create failed: ${createdResponse.status()}`)
  const created = await createdResponse.json()
  const caseId = String(created.case.id)
  const token = String(created.accessToken)
  const revision = Number(created.case.revision)
  const answers = [
    { questionId: 'age', value: 55 },
    { questionId: 'sex', value: 'male' },
    { questionId: 'chief_complaint', value: chiefComplaint },
    { questionId: 'duration', value: 'd1_3' },
    { questionId: 'red_flags', value: ['none'] },
    { questionId: 'medical_history', value: '无特殊病史' },
    { questionId: 'medication', value: 'none' },
  ]
  const savedResponse = await request.put(`${API_BASE}/patient/cases/${caseId}/answers`, {
    data: { answers, expectedRevision: revision },
    headers: {
      ...miniAuth(token),
      'Idempotency-Key': operationKey('e2e-save'),
      'If-Match': `"case-${caseId}-r${revision}"`,
    },
  })
  if (savedResponse.status() !== 200) throw new Error(`answer save failed: ${savedResponse.status()}`)
  const saved = await savedResponse.json()
  const submittedResponse = await request.post(`${API_BASE}/patient/cases/${caseId}/submit`, {
    data: { expectedRevision: saved.revision },
    headers: {
      ...miniAuth(token),
      'Idempotency-Key': operationKey('e2e-submit'),
      'If-Match': `"case-${caseId}-r${saved.revision}"`,
    },
  })
  if (submittedResponse.status() !== 202) throw new Error(`patient submit failed: ${submittedResponse.status()}`)
  const submitted = await submittedResponse.json()
  const jobId = String(submitted.job.id)

  for (let attempt = 0; attempt < 200; attempt += 1) {
    const jobResponse = await request.get(`${API_BASE}/patient/analysis-jobs/${jobId}`, {
      headers: miniAuth(token),
    })
    if (jobResponse.status() !== 200) throw new Error(`job read failed: ${jobResponse.status()}`)
    const job = await jobResponse.json()
    if (job.status === 'succeeded') return caseId
    if (job.status === 'failed' || job.status === 'cancelled') {
      throw new Error(`analysis ended as ${job.status}`)
    }
    await new Promise((resolve) => setTimeout(resolve, 25))
  }
  throw new Error('analysis job timed out')
}

export async function answerRealQuestionnaire(page: Page, complaint: string): Promise<void> {
  await page.getByLabel('年龄').fill('41')
  await page.getByRole('button', { name: '继续' }).click()
  await page.getByRole('radio', { name: '男', exact: true }).click()
  await page.getByRole('button', { name: '继续' }).click()
  await page.getByLabel('主要不适').fill(complaint)
  await page.getByRole('button', { name: '继续' }).click()
  await page.getByRole('radio', { name: '1–3天' }).click()
  await page.getByRole('button', { name: '继续' }).click()
  await page.getByRole('checkbox', { name: '以上均无' }).click()
  await page.getByRole('button', { name: '继续' }).click()
  await page.getByRole('button', { name: '继续' }).click()
  await page.getByRole('radio', { name: '无长期用药' }).click()
  await page.getByRole('button', { name: '继续' }).click()
  await page.getByRole('button', { name: '继续' }).click()
  await page.getByRole('button', { name: '继续' }).click()
}

export async function loginDoctor(page: Page): Promise<void> {
  await page.goto('/doctor')
  await page.getByLabel('医生访问码').fill(DOCTOR_ACCESS_CODE)
  await page.getByRole('button', { name: '进入工作台' }).click()
  await page.getByRole('button', { name: '退出' }).waitFor({ state: 'visible' })
}
