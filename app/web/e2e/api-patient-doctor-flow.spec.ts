import { expect, test } from '@playwright/test'
import { answerRealQuestionnaire, loginDoctor } from './apiHelpers'

test('real patient answers become a doctor consultation and completed record', async ({ page }) => {
  await page.goto('/patient')
  await page.getByRole('button', { name: '开始导诊' }).click()
  await answerRealQuestionnaire(page, '饭后上腹胀满一个月')

  await expect(page.getByRole('heading', { name: '确认一下，我们有没有理解错' })).toBeVisible()
  await page.getByRole('button', { name: '确认并提交' }).click()
  await expect(page.getByRole('heading', { name: /建议下一步|建议尽快就医|请尽快寻求紧急医疗帮助/ })).toBeVisible({ timeout: 20_000 })
  const caseId = new URL(page.url()).pathname.split('/').at(-1)
  expect(caseId).toBeTruthy()
  await expect(page.locator('body')).not.toContainText('候选诊断')
  await expect(page.locator('body')).not.toContainText('provider')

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

test('a real emergency answer shows immediate safety advice before later required answers', async ({ page }) => {
  await page.goto('/patient')
  await page.getByRole('button', { name: '开始导诊' }).click()
  await page.getByLabel('年龄').fill('55')
  await page.getByRole('button', { name: '继续' }).click()
  await page.getByRole('radio', { name: '男', exact: true }).click()
  await page.getByRole('button', { name: '继续' }).click()
  await page.getByLabel('主要不适').fill('突然呕血')
  await page.getByRole('button', { name: '继续' }).click()
  await page.getByRole('radio', { name: '今日起病' }).click()
  await page.getByRole('button', { name: '继续' }).click()
  await page.getByRole('checkbox', { name: '呕血', exact: true }).click()
  await page.getByRole('button', { name: '继续' }).click()

  await expect(page.getByRole('heading', { name: '请尽快寻求紧急医疗帮助' })).toBeVisible()
  await expect(page.getByText(/当前问卷尚未提交，后台分析尚未启动/)).toBeVisible()
  await expect(page.getByText('急诊科')).toBeVisible()
  await expect(page.getByText('导诊已完成')).toHaveCount(0)

  await page.getByRole('button', { name: '情况允许，继续填写' }).click()
  await expect(page.getByRole('heading', { name: '请补充与本次不适相关的既往史' })).toBeVisible()
  await page.getByRole('button', { name: '继续' }).click()
  await page.getByRole('radio', { name: '无长期用药' }).click()
  await page.getByRole('button', { name: '继续' }).click()
  await page.getByRole('button', { name: '继续' }).click()
  await page.getByRole('button', { name: '继续' }).click()
  await expect(page.getByRole('heading', { name: '确认一下，我们有没有理解错' })).toBeVisible()
  await page.getByRole('button', { name: '确认并提交' }).click()

  await expect(page.getByRole('heading', { name: '请尽快寻求紧急医疗帮助' })).toBeVisible({
    timeout: 20_000,
  })
})
