import { expect, test } from '@playwright/test'
import { createAnalyzedCase, loginDoctor } from './apiHelpers'

const LEGACY_CASE_ID = '123e4567-e89b-42d3-a456-426614174000'

test('a stale doctor autosave reloads safely and latest edits win', async ({ page, request }) => {
  const caseId = await createAnalyzedCase(request, '并发保存测试病例')
  await loginDoctor(page)
  await page.goto(`/doctor/cases/${caseId}`)
  await expect(page.getByRole('heading', { name: '并发保存测试病例' })).toBeVisible()
  await page.getByRole('button', { name: '接诊并记录' }).click()
  await expect(page.getByLabel('接诊记录')).toBeVisible()

  const externalStatus = await page.evaluate(async (id) => {
    const detailResponse = await fetch(`/api/v1/doctor/cases/${id}`, { credentials: 'include' })
    const detail = await detailResponse.json()
    const revision = detail.case.revision
    const csrf = document.cookie.split('; ').find((item) => item.startsWith('gastromas_doctor_csrf='))?.split('=')[1] ?? ''
    const response = await fetch(`/api/v1/doctor/cases/${id}/consultation`, {
      method: 'PUT',
      credentials: 'include',
      headers: {
        'Content-Type': 'application/json',
        'Idempotency-Key': `external-${crypto.randomUUID()}`,
        'If-Match': `"case-${id}-r${revision}"`,
        'X-CSRF-Token': decodeURIComponent(csrf),
      },
      body: JSON.stringify({
        expectedRevision: revision,
        draft: {
          transcript: detail.case.consultation.transcript,
          doctorNotes: '外部窗口已保存的记录',
          assessment: '',
          plan: '',
        },
      }),
    })
    return response.status
  }, caseId)
  expect(externalStatus).toBe(200)

  await page.getByLabel('接诊记录').fill('本窗口的过期记录')
  await expect(page.getByRole('alert')).toContainText('病例已被更新', { timeout: 8_000 })
  await expect(page.getByLabel('接诊记录')).toHaveValue('本窗口的过期记录')
  await page.getByRole('button', { name: '保留草稿并同步最新版本' }).click()
  await expect(page.getByText('已自动保存')).toBeVisible({ timeout: 8_000 })
  const recoveredNotes = await page.evaluate(async (id) => {
    const response = await fetch(`/api/v1/doctor/cases/${id}`, { credentials: 'include' })
    return (await response.json()).case.consultation.doctorNotes
  }, caseId)
  expect(recoveredNotes).toBe('本窗口的过期记录')

  await page.getByLabel('接诊记录').fill('第一版')
  await page.getByLabel('接诊记录').fill('第二版')
  await page.getByLabel('接诊记录').fill('最终版记录')
  await expect(page.getByText('已自动保存')).toBeVisible({ timeout: 8_000 })
  const savedNotes = await page.evaluate(async (id) => {
    const response = await fetch(`/api/v1/doctor/cases/${id}`, { credentials: 'include' })
    return (await response.json()).case.consultation.doctorNotes
  }, caseId)
  expect(savedNotes).toBe('最终版记录')
})

test('legacy questionnaire links redirect to complaint entry', async ({ page }) => {
  await page.goto(`/patient/triage/${LEGACY_CASE_ID}`)
  await expect(page).toHaveURL(`/patient/complaint/${LEGACY_CASE_ID}`)
  await expect(page.getByRole('heading', { name: '请说说您的不舒服' })).toBeVisible()
  await expect(page.locator('body')).not.toContainText('问卷')
  await expect(page.locator('body')).not.toContainText('确认并提交')
})

test('the patient result route remains a real status page without restoring the questionnaire', async ({ page }) => {
  await page.goto(`/patient/result/${LEGACY_CASE_ID}`)
  await expect(page).toHaveURL(`/patient/result/${LEGACY_CASE_ID}`)
  await expect(page.getByText('导诊结果')).toBeVisible()
  await expect(page.locator('body')).not.toContainText('问卷')
})
