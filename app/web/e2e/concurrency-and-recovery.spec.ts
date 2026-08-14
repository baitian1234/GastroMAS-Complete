import { expect, test } from '@playwright/test'
import { answerRealQuestionnaire, createAnalyzedCase, loginDoctor } from './apiHelpers'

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

test('an outcome-unknown submit checks real state instead of submitting twice', async ({ page }) => {
  let submitCount = 0
  await page.route('**/api/v1/patient/cases/*/submit', async (route) => {
    submitCount += 1
    const response = await route.fetch()
    await new Promise((resolve) => setTimeout(resolve, 2_500))
    try {
      await route.fulfill({ response })
    } catch {
      // The browser intentionally timed out after the server accepted the write.
    }
  })

  await page.goto('/patient')
  await page.getByRole('button', { name: '开始导诊' }).click()
  await answerRealQuestionnaire(page, '请求结果未知测试')
  await page.getByRole('button', { name: '确认并提交' }).click()

  await expect(page.getByRole('heading', { name: /建议下一步|建议尽快就医|请尽快寻求紧急医疗帮助/ })).toBeVisible({ timeout: 20_000 })
  expect(submitCount).toBe(1)
})

test('a submit that never reached the API can be retried once from the confirmed draft', async ({ page }) => {
  let blockedSubmitCount = 0
  const submitPattern = '**/api/v1/patient/cases/*/submit'
  await page.route(submitPattern, async (route) => {
    blockedSubmitCount += 1
    await new Promise((resolve) => setTimeout(resolve, 2_500))
    try {
      await route.abort('failed')
    } catch {
      // The browser timeout intentionally aborts this request before it reaches the API.
    }
  })

  await page.goto('/patient')
  await page.getByRole('button', { name: '开始导诊' }).click()
  await answerRealQuestionnaire(page, '请求未到服务器测试')
  await page.getByRole('button', { name: '确认并提交' }).click()

  await expect(page.getByRole('heading', { name: '导诊尚未提交' })).toBeVisible({ timeout: 12_000 })
  expect(blockedSubmitCount).toBe(1)
  await page.unroute(submitPattern)
  await page.getByRole('button', { name: '重试提交' }).click()
  await expect(page.getByRole('heading', {
    name: /建议下一步|建议尽快就医|请尽快寻求紧急医疗帮助/,
  })).toBeVisible({ timeout: 20_000 })
})
