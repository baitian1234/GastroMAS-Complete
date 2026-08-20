import { expect, test } from '@playwright/test'
import { createAnalyzedCase, loginDoctor } from './apiHelpers'

test('locked viewport has no horizontal overflow and keeps its main action visible', async ({ page, request }, testInfo) => {
  const isDoctor = testInfo.project.name.startsWith('doctor')
  if (isDoctor) {
    const caseId = await createAnalyzedCase(request, '可视化验证病例')
    await loginDoctor(page)
    await page.goto(`/doctor/cases/${caseId}`)
    await expect(page.getByRole('button', { name: '接诊并记录' })).toBeVisible()
    if (testInfo.project.name === 'doctor-narrow') {
      await expect(page.getByRole('button', { name: '打开候诊队列' })).toBeVisible()
    }
  } else {
    await page.goto('/patient')
    await expect(page.getByRole('button', { name: '登录患者端' })).toBeVisible()
  }

  const dimensions = await page.evaluate(() => ({
    clientWidth: document.documentElement.clientWidth,
    scrollWidth: document.documentElement.scrollWidth,
  }))
  expect(dimensions.scrollWidth).toBe(dimensions.clientWidth)
  await page.screenshot({ fullPage: true, path: testInfo.outputPath(`${testInfo.project.name}.png`) })
})
