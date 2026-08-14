import { expect, test } from '@playwright/test'
import { API_BASE, createAnalyzedCase, DOCTOR_ACCESS_CODE } from './apiHelpers'

test('auth boundaries, production routes, and queue fields stay isolated', async ({ page, request }) => {
  const unauthenticated = await request.get(`${API_BASE}/doctor/cases`)
  expect(unauthenticated.status()).toBe(401)
  const unauthenticatedBody = await unauthenticated.json()
  expect(unauthenticatedBody.error.code).toBe('AUTHENTICATION_REQUIRED')
  expect(unauthenticatedBody.error).not.toHaveProperty('token')

  const rejectedOrigin = await request.post(`${API_BASE}/patient/cases`, {
    data: {},
    headers: {
      Origin: 'https://untrusted.invalid',
      'Idempotency-Key': `e2e-cors-${crypto.randomUUID()}`,
    },
  })
  expect(rejectedOrigin.status()).toBe(400)
  expect((await rejectedOrigin.json()).error.code).toBe('CORS_ORIGIN_DENIED')

  const caseId = await createAnalyzedCase(request, '字段隔离测试病例')
  await page.goto('/demo')
  await expect(page.getByRole('heading', { name: '让就医，从被理解开始' })).toBeVisible()
  await expect(page.getByText('场景示例')).toHaveCount(0)

  await page.goto('/doctor')
  await page.getByLabel('医生访问码').fill('wrong-code')
  await page.getByRole('button', { name: '进入工作台' }).click()
  await expect(page.getByRole('alert')).toContainText('访问码不正确')
  await expect(page.getByRole('alert')).not.toContainText('token')

  await page.getByLabel('医生访问码').fill(DOCTOR_ACCESS_CODE)
  await page.getByRole('button', { name: '进入工作台' }).click()
  const queue = await page.evaluate(async () => {
    const response = await fetch('/api/v1/doctor/cases', { credentials: 'include' })
    return await response.json()
  })
  expect(queue.items.length).toBeGreaterThan(0)
  for (const item of queue.items) {
    expect(Object.keys(item).sort()).toEqual([
      'age', 'analysisStatus', 'chiefComplaint', 'displayName', 'id', 'revision',
      'sex', 'status', 'updatedAt', 'urgency',
    ].sort())
    expect(item).not.toHaveProperty('answers')
    expect(item).not.toHaveProperty('department')
    expect(item).not.toHaveProperty('patientStory')
  }
  const detail = await page.evaluate(async (id) => {
    const response = await fetch(`/api/v1/doctor/cases/${id}`, { credentials: 'include' })
    return await response.json()
  }, caseId)
  for (const field of ['department', 'action', 'preparation', 'safetyNotice']) {
    expect(Object.hasOwn(detail.case, field)).toBe(true)
  }
  expect(detail.case.department === null || typeof detail.case.department === 'string').toBe(true)
  expect(detail.case.action === null || typeof detail.case.action === 'string').toBe(true)
  expect(detail.case.preparation).toEqual(expect.any(Array))
  expect(detail.case.safetyNotice).toEqual(expect.any(String))
})
