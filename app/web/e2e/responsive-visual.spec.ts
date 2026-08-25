import { expect, test } from '@playwright/test'
import { createAnalyzedCase, createPatientResultFromComplaint, loginDoctor } from './apiHelpers'

test('locked viewport has no horizontal overflow and keeps its main action visible', async ({ page, request }, testInfo) => {
  const isDoctor = testInfo.project.name.startsWith('doctor')
  if (isDoctor) {
    const caseId = await createAnalyzedCase(request, '可视化验证病例')
    await loginDoctor(page)
    await page.waitForLoadState('networkidle')
    await page.goto(`/doctor/cases/${caseId}`)
    await expect(page.getByRole('button', { name: '接诊并记录' })).toBeVisible()
    if (testInfo.project.name === 'doctor-narrow') {
      await expect(page.getByRole('button', { name: '打开候诊队列' })).toBeVisible()
    }
  } else {
    await createPatientResultFromComplaint(page, '孩子反复腹痛伴恶心', '响应式患者')
    await expect(page.getByRole('heading', { name: '推荐预约医生名单' })).toBeVisible()
    await expect(page.getByRole('button', { name: '重新导诊' })).toBeVisible()
  }

  const pageErrors: string[] = []
  const consoleErrors: string[] = []
  const failedRequests: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))
  page.on('console', (message) => {
    if (message.type() === 'error') consoleErrors.push(message.text())
  })
  page.on('requestfailed', (request) => {
    if (request.url().includes('/api/')) failedRequests.push(`${request.method()} ${request.url()}`)
  })

  const dimensions = await page.evaluate(() => ({
    clientWidth: document.documentElement.clientWidth,
    scrollWidth: document.documentElement.scrollWidth,
  }))
  expect(dimensions.scrollWidth).toBe(dimensions.clientWidth)
  expect(pageErrors).toEqual([])
  expect(consoleErrors).toEqual([])
  expect(failedRequests).toEqual([])
  await page.screenshot({ fullPage: true, path: testInfo.outputPath(`${testInfo.project.name}.png`) })
})
