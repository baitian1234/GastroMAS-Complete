import { expect, test } from '@playwright/test'
import {
  completeClarificationIfPresent,
  createAnalyzedCase,
  createPatientResultFromComplaint,
  loginDoctor,
} from './apiHelpers'

const departmentRoutes = [
  {
    complaint: '孩子右下腹持续疼痛，怀疑阑尾炎',
    code: 'pediatric_surgery',
    department: '小儿外科',
    doctors: ['刘明坤', '林宇', '黄文华', '沈勇'],
  },
  {
    complaint: '孩子反复咳嗽伴食欲不佳',
    code: 'pediatrics',
    department: '小儿科',
    doctors: ['叶红', '林海', '王世彪', '钱亨强'],
  },
  {
    complaint: '孩子生长发育缓慢，身高偏低',
    code: 'child_health',
    department: '儿童保健科',
    doctors: ['刘秀梅', '陈曦', '肖子如', '连大华'],
  },
  {
    complaint: '新生儿出生后黄疸持续',
    code: 'neonatology',
    department: '新生儿科',
    doctors: ['徐颖', '王建云', '陈涵强', '杨长仪'],
  },
  {
    complaint: '月经不规律伴盆腔疼痛',
    code: 'gynecology',
    department: '妇科',
    doctors: ['姚宝钗', '谢熙', '张白雪', '郑祥钦'],
  },
  {
    complaint: '孕晚期血压偏高，需要产科评估',
    code: 'obstetrics', department: '产科',
    doctors: ['卢芳', '刘兆董', '刘青闽', '陈水仙'],
  },
  {
    complaint: '备孕一年未孕，想做生殖医学评估',
    code: 'reproductive_medicine', department: '生殖中心',
    doctors: ['郑备红', '徐慧灵', '廖秀花', '姜雯雯'],
  },
  {
    complaint: '家族有遗传病史，需要优生咨询',
    code: 'genetic_counseling', department: '遗传与优生门诊',
    doctors: ['何淑琼', '林娜', '何德钦', '李丽英'],
  },
  {
    complaint: '发现乳房肿块和甲状腺结节',
    code: 'thyroid_breast_surgery', department: '甲状腺、乳腺外科',
    doctors: ['黄晓曦', '刘瑞磊', '陈壮威'],
  },
  {
    complaint: '孩子先天性唇裂，想咨询整形修复',
    code: 'plastic_surgery', department: '整形外科',
    doctors: ['陈敏建', '陈平'],
  },
  {
    complaint: '产前筛查提示胎儿发育异常',
    code: 'prenatal_diagnosis', department: '产前诊断中心',
    doctors: ['薛会丽', '郭丹华', '江夏丽'],
  },
  {
    complaint: '孩子反复泡沫尿和眼睑浮肿',
    code: 'pediatric_nephrology', department: '儿童肾脏病中心',
    doctors: ['赵锋'],
  },
  {
    complaint: '孩子反复鼻塞打鼾伴听力下降',
    code: 'pediatric_ent', department: '小儿耳鼻喉科',
    doctors: ['潘旭烽'],
  },
  {
    complaint: '孩子查出先天性心脏病，需心外科评估',
    code: 'pediatric_cardiac_surgery', department: '儿童心外科',
    doctors: ['洪俊杰'],
  },
  {
    complaint: '孩子胸壁凹陷，怀疑漏斗胸',
    code: 'pediatric_thoracic_surgery', department: '儿童胸外科',
    doctors: ['黄晋熙'],
  },
  {
    complaint: '孩子走路跛行，膝关节疼痛',
    code: 'pediatric_orthopedics', department: '小儿骨科',
    doctors: ['陈辉', '王剑峰'],
  },
  {
    complaint: '排尿疼痛伴血尿，怀疑泌尿系结石',
    code: 'urology', department: '泌尿外科',
    doctors: ['许隆耀'],
  },
  {
    complaint: '男性不育伴性功能障碍',
    code: 'andrology', department: '男科',
    doctors: ['康跃凡', '李长模'],
  },
  {
    complaint: '孩子视力下降，怀疑近视和弱视',
    code: 'ophthalmology', department: '眼科',
    doctors: ['陈金国', '周月惠'],
  },
  {
    complaint: '孩子牙痛伴龋齿',
    code: 'stomatology', department: '口腔综合科',
    doctors: ['何辉', '蔡泓贝'],
  },
  {
    complaint: '孩子反复食欲不佳，想用中医调理',
    code: 'traditional_chinese_medicine', department: '中医科',
    doctors: ['许金榜'],
  },
  {
    complaint: '慢性腰背痛，想咨询针灸治疗',
    code: 'acupuncture', department: '针灸科',
    doctors: ['杨娟', '游秀密', '邱展业'],
  },
] as const

const allPublicDoctors = departmentRoutes.flatMap((route) => route.doctors)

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
  await completeClarificationIfPresent(page)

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
  await expect(page.getByRole('heading', { name: '电子病历' })).toBeVisible()
  await expect(page.locator('.doctor-emr__row > h2')).toHaveText([
    '主诉', '现病史', '问诊记录', '系统拟诊', '建议诊疗项目',
  ])
  await expect(page.locator('.doctor-emr')).not.toContainText('过敏史')
  await expect(page.locator('.doctor-emr')).not.toContainText('病历陈述者')
  await expect(page.locator('.doctor-emr')).not.toContainText('可靠程度')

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
  await expect(page.getByRole('heading', { name: '进入你的接诊工作台' })).toBeVisible()
})

test('a formal patient selects and recovers a public same-department appointment', async ({ page }) => {
  const account = await createPatientResultFromComplaint(page, '孩子反复腹痛伴恶心', '小宇')

  await expect(page.getByText('建议科室')).toBeVisible()
  await expect(page.getByText('小儿科', { exact: true }).first()).toBeVisible()
  await expect(page.getByRole('heading', { name: '今天可选择的医生' })).toBeVisible()
  const cards = page.locator('.appointment-doctor')
  await expect(cards).toHaveCount(4)
  await expect(page.getByRole('heading', { name: '叶红' })).toBeVisible()
  await expect(page.getByRole('heading', { name: '林海' })).toBeVisible()
  await expect(page.getByRole('heading', { name: '王世彪' })).toBeVisible()
  await expect(page.getByRole('heading', { name: '钱亨强' })).toBeVisible()
  await expect(page.locator('body')).not.toContainText('林医生')

  const doctorWithAnotherRemainingSlot = cards.filter({
    has: page.locator('.appointment-doctor__slots button:nth-child(2)'),
  }).first()
  await expect(doctorWithAnotherRemainingSlot).toBeVisible()
  await doctorWithAnotherRemainingSlot.locator('.appointment-doctor__slots button').first().click()
  await page.getByRole('button', { name: '确认预约' }).click()
  await expect(page.getByLabel('已确认预约')).toBeVisible()
  const confirmedText = (await page.getByLabel('已确认预约').innerText()).replaceAll(/\s/g, '')

  await page.reload()
  await expect.poll(async () => (
    await page.getByLabel('已确认预约').innerText()
  ).replaceAll(/\s/g, '')).toBe(confirmedText)

  await page.goto('/patient')
  await page.getByRole('button', { name: '退出' }).click()
  await page.getByLabel('用户名').fill(account.username)
  await page.getByLabel('密码').fill(account.password)
  await page.getByRole('button', { name: '登录患者端' }).click()
  await page.getByRole('button', { name: '退出' }).waitFor({ state: 'visible' })
  await page.goto(`/patient/result/${account.caseId}`)
  await expect.poll(async () => (
    await page.getByLabel('已确认预约').innerText()
  ).replaceAll(/\s/g, '')).toBe(confirmedText)
  await expect(page.locator('body')).not.toContainText(/Demo|demo|演示|模拟|非医院真实号源|真实挂号|不是真实号源|不会进入真实挂号系统/)
})

test('an incomplete pediatric abdominal complaint is clarified before meaningful diagnosis and booking', async ({ page }) => {
  const suffix = crypto.randomUUID().replaceAll('-', '').slice(0, 10)
  const phone = `136${(Number.parseInt(suffix.slice(0, 8), 16) % 100_000_000).toString().padStart(8, '0')}`
  await page.goto('/patient')
  await page.getByRole('button', { name: '注册' }).click()
  await page.getByLabel('用户名').fill(`clarify_${suffix}`)
  await page.getByLabel('密码').fill('PatientVoice2026!')
  await page.getByLabel('姓名').fill('追问测试患者')
  await page.getByLabel('手机号').fill(phone)
  await page.getByLabel('出生日期').fill('2018-01-01')
  await page.getByLabel('性别').selectOption('男')
  await page.getByRole('button', { name: '注册并进入' }).click()
  await page.getByRole('button', { name: '新建电子病例' }).click()
  await page.getByRole('button', { name: '文字输入' }).click()
  await page.getByLabel('主诉文字').fill('下腹疼痛并且恶心')
  await page.getByRole('button', { name: '发送主诉' }).click()

  await expect(page.getByRole('heading', { name: '再补充一点病情信息' })).toBeVisible()
  await expect(page.getByText('可选择多项').first()).toBeVisible()
  await page.getByRole('checkbox', { name: '1–3天' }).check()
  await page.getByRole('checkbox', { name: '隐痛' }).check()
  await page.getByRole('checkbox', { name: '呕吐' }).check()
  await page.getByRole('checkbox', { name: '食欲下降' }).check()
  await page.getByRole('button', { name: '提交补充信息' }).click()

  await expect(page.getByRole('heading', { name: '电子病例' })).toBeVisible()
  await page.getByRole('button', { name: '提交进入诊断' }).click()
  await expect(page.getByText('导诊已完成')).toBeVisible({ timeout: 20_000 })
  await expect(page.getByText('急性胃肠炎（待排）')).toBeVisible()
  await expect(page.getByText('腹部超声')).toBeVisible()
  await expect(page.getByText('小儿科', { exact: true }).first()).toBeVisible()
  await expect(page.locator('.appointment-doctor')).toHaveCount(4)

  const caseId = page.url().match(/\/patient\/result\/([^/]+)$/)?.[1]
  if (!caseId) throw new Error(`unexpected patient result URL: ${page.url()}`)
  await loginDoctor(page)
  await page.goto(`/doctor/cases/${caseId}`)
  await expect(page.getByRole('heading', { name: '电子病历' })).toBeVisible()
  await expect(page.getByLabel('系统拟诊结果')).toContainText('急性胃肠炎（待排）')
  await expect(page.getByLabel('电子病历').getByText('腹部超声')).toBeVisible()
  await expect(page.getByText('第 1 轮')).toBeVisible()
  await expect(page.locator('.doctor-emr__history dd').filter({ hasText: '呕吐、食欲下降' })).toBeVisible()
})

for (const route of departmentRoutes) {
  test(`routes a real complaint to ${route.department} and only its public doctors`, async ({ page }) => {
    const result = await createPatientResultFromComplaint(page, route.complaint, `${route.department}患者`)

    expect(result.departmentCode).toBe(route.code)
    await expect(page.getByText(route.department, { exact: true }).first()).toBeVisible()
    await expect(page.locator('.appointment-doctor')).toHaveCount(route.doctors.length)
    for (const doctor of route.doctors) {
      await expect(page.getByRole('heading', { name: doctor, exact: true })).toBeVisible()
    }
    for (const doctor of allPublicDoctors.filter((name) => !route.doctors.includes(name))) {
      await expect(page.getByRole('heading', { name: doctor, exact: true })).toHaveCount(0)
    }
  })
}
