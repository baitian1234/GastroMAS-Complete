import { expect, test } from '@playwright/test'
import { createAnalyzedCase, loginDoctor } from './apiHelpers'

test('a patient complaint passes Critical review and is manually submitted into diagnosis', async ({ page }) => {
  const suffix = crypto.randomUUID().replaceAll('-', '').slice(0, 10)
  const phone = `138${(Number.parseInt(suffix.slice(0, 8), 16) % 100_000_000).toString().padStart(8, '0')}`
  await page.goto('/patient')
  await page.getByRole('button', { name: '注册' }).click()
  await page.getByLabel('用户名').fill(`patient_${suffix}`)
  await page.getByLabel('密码').fill('PatientVoice2026!')
  await page.getByLabel('姓名').fill('林女士')
  await page.getByLabel('手机号').fill(phone)
  await page.getByLabel('出生日期').fill('1990-01-01')
  await page.getByLabel('性别').selectOption('女')
  await page.getByRole('button', { name: '注册并进入' }).click()
  await page.getByRole('button', { name: '新建电子病例' }).click()
  await page.getByRole('button', { name: '文字输入' }).click()
  await page.getByLabel('主诉文字').fill('饭后上腹胀满一个月')
  await page.getByRole('button', { name: '发送主诉' }).click()

  await expect(page.getByRole('heading', { name: '电子病例' })).toBeVisible()
  await expect(page.getByText('林女士')).toBeVisible()
  await expect(page.getByText(/\d+ 岁/)).toBeVisible()
  await expect(page.getByText('女', { exact: true })).toBeVisible()
  await expect(page.getByText('饭后上腹胀满一个月').first()).toBeVisible()
  await expect(page.getByRole('button', { name: '提交进入诊断' })).toBeEnabled()
  await page.getByRole('button', { name: '提交进入诊断' }).click()
  await expect(page).toHaveURL(new RegExp(`/patient/result/[^/]+$`))
  await expect(page.getByText('导诊已完成')).toBeVisible({ timeout: 20_000 })
  await expect(page.getByRole('link', { name: '继续完整导诊' })).toHaveCount(0)
  await expect(page.locator('body')).not.toContainText('问卷')
})

test('an API-created analyzed case remains available to the doctor workflow', async ({ page, request }) => {
  const caseId = await createAnalyzedCase(request, '饭后上腹胀满一个月')
  await loginDoctor(page)
  await page.goto(`/doctor/cases/${caseId}`)
  await expect(page.getByRole('heading', { name: '饭后上腹胀满一个月' })).toBeVisible({ timeout: 12_000 })

  await page.getByRole('button', { name: '反馈问题' }).click()
  await page.getByLabel('反馈内容').fill('请复核长期用药信息。')
  await page.getByRole('button', { name: '提交反馈' }).click()
  await expect(page.getByText('反馈已记录')).toBeVisible()

  await page.getByRole('button', { name: '接诊并记录' }).click()
  await page.getByLabel('接诊记录').fill('患者补充近一周无明显体重下降。')
  await page.getByLabel('初步判断').fill('考虑功能性消化不良可能。')
  await page.getByLabel('处置计划').fill('完善幽门螺杆菌检查，结合结果复评。')
  await page.getByRole('button', { name: '完成接诊' }).click()

  await expect(page.getByText('接诊结论', { exact: true })).toBeVisible({ timeout: 12_000 })
  await expect(page.getByText('考虑功能性消化不良可能。')).toBeVisible()
  await page.getByRole('button', { name: '退出' }).click()
  await expect(page.getByRole('heading', { name: '进入消化诊疗工作台' })).toBeVisible()
})
