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
    code: 'pediatric_general_surgery', department: '小儿普外科',
    doctors: ['陈杰', '方一凡', '张建钦', '林宇', '刘明坤', '张炳', '黄文华', '严磊', '王允金', '张虹', '陈运培', '陈建财', '白建喜', '郑超', '林晟', '何渊彬', '洪俊杰', '陈飞', '曾林熠', '陈志强', '范建森', '谢斯琦', '陈伟明', '郑伟军'],
  },
  {
    complaint: '孩子腹痛伴恶心和食欲不佳',
    code: 'pediatrics', department: '儿科',
    doctors: ['陈同辛', '陈玉云', '吴海霖', '杨勇辉', '庄士豪', '林翊君', '黄丽芳', '魏建行', '肖志斌', '黄思晗', '陈久鹏'],
  },
  {
    complaint: '孩子语言发育迟缓并且注意力不集中',
    code: 'developmental_behavioral_pediatrics', department: '发育行为儿科',
    doctors: ['金志娟', '黄婷', '王依萍', '毛鸿杰', '陈熔', '陈鑫'],
  },
  {
    complaint: '孩子查出先天性心脏病并有心脏杂音',
    code: 'heart_center', department: '心脏中心',
    doctors: ['罗凯', '王顺民', '吉炜', '戴望胜', '孙锴鹏'],
  },
  {
    complaint: '孩子排尿疼痛伴血尿',
    code: 'pediatric_urology', department: '小儿泌尿科',
    doctors: ['崔旭', '陈流', '陈书申', '许隆耀', '周馨玉'],
  },
  {
    complaint: '孩子头部外伤后怀疑颅内问题',
    code: 'neurosurgery', department: '神经外科',
    doctors: ['宋云海', '荆俊杰', '赵清爽', '应建彬', '张桃桃'],
  },
  {
    complaint: '孩子反复皮疹和皮肤瘙痒',
    code: 'dermatology', department: '皮肤科',
    doctors: ['邓丹', '刘晓依', '杨蓓蓓', '关羽'],
  },
  {
    complaint: '孩子反复泡沫尿和眼睑浮肿',
    code: 'nephrology_rheumatology_immunology', department: '肾脏/风湿免疫科',
    doctors: ['余自华', '赵锋', '童华娟'],
  },
  {
    complaint: '孩子走路跛行并且膝关节疼痛',
    code: 'orthopedics', department: '骨科',
    doctors: ['陈辉', '郑子兵', '林恺楠'],
  },
  {
    complaint: '孩子运动发育落后需要康复训练',
    code: 'rehabilitation', department: '康复科',
    doctors: ['廖丽君', '丁怀利', '卢皓瀚'],
  },
  {
    complaint: '新生儿出生后腹胀怀疑先天性消化道畸形',
    code: 'neonatal_surgery', department: '新生儿外科',
    doctors: ['刘明坤', '林云峰', '欧阳夏'],
  },
  {
    complaint: '孩子烧伤后需要瘢痕修复',
    code: 'plastic_burn_surgery', department: '整形烧伤科',
    doctors: ['王学明', '何德荣'],
  },
  {
    complaint: '孩子反复抽搐怀疑癫痫',
    code: 'neurology', department: '神经内科',
    doctors: ['周有峰', '胡春辉'],
  },
  {
    complaint: '孩子反复咳嗽伴喘息',
    code: 'pediatric_pulmonology', department: '小儿呼吸科',
    doctors: ['张皓', '张智楠'],
  },
  {
    complaint: '孩子不明原因贫血和淤青',
    code: 'hematology_oncology', department: '血液肿瘤科',
    doctors: ['尹伟民'],
  },
  {
    complaint: '孩子身材矮小并有性早熟表现',
    code: 'endocrinology_genetics_metabolism', department: '内分泌遗传代谢科',
    doctors: ['周清'],
  },
  {
    complaint: '孩子食物过敏伴荨麻疹',
    code: 'allergy_immunology', department: '过敏免疫科',
    doctors: ['李静晶'],
  },
  {
    complaint: '孩子反复鼻塞打鼾伴听力下降',
    code: 'otolaryngology', department: '耳鼻咽喉科',
    doctors: ['辛渊', '焦宇', '马淑巍', '张秋韵', '游永晶', '刘馨颖', '徐青青'],
  },
  {
    complaint: '孩子视力下降，怀疑近视和弱视',
    code: 'pediatric_ophthalmology', department: '小儿眼科',
    doctors: ['方成', '沈惠玲', '张婉瑜', '黄恩纳'],
  },
  {
    complaint: '孩子牙痛伴龋齿',
    code: 'stomatology', department: '口腔科',
    doctors: ['王松', '徐柳芳', '孙丽君'],
  },
  {
    complaint: '孩子反复食欲不佳，想用中医调理',
    code: 'traditional_chinese_medicine', department: '中医科',
    doctors: ['胡剑云', '黄涛'],
  },
  {
    complaint: '孩子胸壁凹陷怀疑漏斗胸',
    code: 'thoracic_surgery', department: '胸外科',
    doctors: ['黄晋熙'],
  },
  {
    complaint: '孩子心律不齐伴心悸',
    code: 'cardiology', department: '心血管内科',
    doctors: ['陈志强'],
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
  await expect(page.getByText('儿科', { exact: true }).first()).toBeVisible()
  await expect(page.getByRole('heading', { name: '推荐预约医生名单' })).toBeVisible()
  const cards = page.locator('.appointment-doctor')
  await expect(cards).toHaveCount(4)
  await expect(page.getByRole('heading', { name: '陈同辛' })).toBeVisible()
  await expect(page.getByRole('heading', { name: '陈玉云' })).toBeVisible()
  await expect(page.getByRole('heading', { name: '吴海霖' })).toBeVisible()
  await expect(page.getByRole('heading', { name: '杨勇辉' })).toBeVisible()
  await expect(page.locator('body')).not.toContainText('林医生')
  await expect(page.locator('.appointment-doctor__slots')).toHaveCount(0)

  const doctorCard = cards.filter({ has: page.getByRole('heading', { name: '陈同辛' }) })
  await expect(doctorCard.getByRole('link', { name: '查看医生公开资料' })).toHaveAttribute(
    'href',
    'https://www.haodf.com/doctor/75209.html',
  )
  const scheduleToggle = doctorCard.getByRole('button', { name: '未来三天排班' })
  await expect(scheduleToggle).toHaveAttribute('aria-expanded', 'false')
  await scheduleToggle.click()
  await expect(page.getByLabel('陈同辛未来三天排班')).toBeVisible()
  await expect(scheduleToggle).toHaveAttribute('aria-expanded', 'true')
  await page.getByLabel('陈同辛未来三天排班').locator('.appointment-doctor__slots button').first().click()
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
  await expect(page.getByText('儿科', { exact: true }).first()).toBeVisible()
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
    if (route.doctors.length > 4) {
      await page.getByRole('button', { name: new RegExp(`查看全部推荐医生（共 ${route.doctors.length} 位）`) }).click()
    }
    await expect(page.locator('.appointment-doctor')).toHaveCount(route.doctors.length)
    for (const doctor of route.doctors) {
      await expect(page.getByRole('heading', { name: doctor, exact: true })).toBeVisible()
    }
    for (const doctor of allPublicDoctors.filter((name) => !route.doctors.includes(name))) {
      await expect(page.getByRole('heading', { name: doctor, exact: true })).toHaveCount(0)
    }
  })
}
