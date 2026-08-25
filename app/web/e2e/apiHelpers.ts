import type { APIRequestContext, Page } from '@playwright/test'

const configuredApiPort = Number(process.env.GASTROMAS_E2E_API_PORT ?? 8000)
if (!Number.isInteger(configuredApiPort) || configuredApiPort < 1 || configuredApiPort > 65_535) {
  throw new Error('GASTROMAS_E2E_API_PORT must be an integer TCP port')
}

export const API_BASE = `http://127.0.0.1:${configuredApiPort}/api/v1`
export const DOCTOR_ACCESS_CODE = 'doctor-access-code-strong'
export const DOCTOR_USERNAME = 'doctor'
export const DOCTOR_PASSWORD = 'Test123456'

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
  const suffix = crypto.randomUUID().replaceAll('-', '').slice(0, 10)
  const phone = `135${(Number.parseInt(suffix.slice(0, 8), 16) % 100_000_000).toString().padStart(8, '0')}`
  const registrationResponse = await request.post(`${API_BASE}/auth/patients/register`, {
    data: {
      username: `api_patient_${suffix}`,
      password: 'PatientVoice2026!',
      displayName: '接口测试患者',
      phone,
      birthDate: '1971-01-01',
      sex: '男',
    },
    headers: MINI,
  })
  if (registrationResponse.status() !== 201) {
    throw new Error(`patient registration failed: ${registrationResponse.status()}`)
  }
  const token = String((await registrationResponse.json()).accessToken)
  const authHeaders = miniAuth(token)
  const createdResponse = await request.post(`${API_BASE}/patient/me/cases`, {
    data: {},
    headers: { ...authHeaders, 'Idempotency-Key': operationKey('e2e-create') },
  })
  if (createdResponse.status() !== 201) throw new Error(`patient create failed: ${createdResponse.status()}`)
  const created = await createdResponse.json()
  const caseId = String(created.id)
  let revision = Number(created.revision)
  const savedResponse = await request.put(`${API_BASE}/patient/cases/${caseId}/intake`, {
    data: { chiefComplaint, expectedRevision: revision, source: 'text' },
    headers: {
      ...authHeaders,
      'Idempotency-Key': operationKey('e2e-save'),
      'If-Match': `"case-${caseId}-r${revision}"`,
    },
  })
  if (savedResponse.status() !== 200) throw new Error(`answer save failed: ${savedResponse.status()}`)
  revision = Number((await savedResponse.json()).revision)

  let sufficient = false
  for (let round = 0; round < 4; round += 1) {
    const assessmentResponse = await request.post(
      `${API_BASE}/patient/cases/${caseId}/critical-assessment`,
      {
        headers: {
          ...authHeaders,
          'Idempotency-Key': operationKey('e2e-assess'),
        },
      },
    )
    if (assessmentResponse.status() !== 200) {
      throw new Error(`critical assessment failed: ${assessmentResponse.status()}`)
    }
    const assessment = await assessmentResponse.json()
    if (assessment.sufficient === true) {
      sufficient = true
      break
    }
    const answers = assessment.followUpPrompts.map((prompt: { id: string; dimension: string }) => ({
      promptId: prompt.id,
      value: clarificationValue(prompt.dimension),
    }))
    const clarificationResponse = await request.put(
      `${API_BASE}/patient/cases/${caseId}/clarification`,
      {
        data: { expectedRevision: revision, answers },
        headers: {
          ...authHeaders,
          'Idempotency-Key': operationKey('e2e-clarify'),
          'If-Match': `"case-${caseId}-r${revision}"`,
        },
      },
    )
    if (clarificationResponse.status() !== 200) {
      throw new Error(`clarification failed: ${clarificationResponse.status()}`)
    }
    revision += 1
  }
  if (!sufficient) throw new Error('critical assessment did not become sufficient')
  const submittedResponse = await request.post(`${API_BASE}/patient/cases/${caseId}/submit`, {
    data: { expectedRevision: revision },
    headers: {
      ...authHeaders,
      'Idempotency-Key': operationKey('e2e-submit'),
      'If-Match': `"case-${caseId}-r${revision}"`,
    },
  })
  if (submittedResponse.status() !== 202) throw new Error(`patient submit failed: ${submittedResponse.status()}`)
  const submitted = await submittedResponse.json()
  const jobId = String(submitted.job.id)

  for (let attempt = 0; attempt < 200; attempt += 1) {
    const jobResponse = await request.get(`${API_BASE}/patient/analysis-jobs/${jobId}`, {
      headers: authHeaders,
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

function clarificationValue(dimension: string): string {
  if (dimension === 'location') return '上腹正中'
  if (dimension === 'duration') return '1–3天'
  if (dimension === 'quality') return '隐痛'
  if (dimension === 'associated') return '呕吐、食欲下降'
  if (dimension === 'severity') return '中等程度'
  if (dimension === 'onset') return '逐渐出现'
  if (dimension === 'aggravating') return '饭后加重'
  if (dimension === 'context') return '近期饮食规律'
  return '症状反复，需要进一步评估'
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
  await page.getByLabel('用户名').fill(DOCTOR_USERNAME)
  await page.getByLabel('密码').fill(DOCTOR_PASSWORD)
  await page.getByRole('button', { name: '进入工作台' }).click()
  await page.getByRole('button', { name: '退出' }).waitFor({ state: 'visible' })
}

export async function completeClarificationIfPresent(page: Page): Promise<void> {
  for (let attempt = 0; attempt < 4; attempt += 1) {
    const recordHeading = page.getByRole('heading', { name: '电子病例' })
    if (await recordHeading.isVisible().catch(() => false)) return

    const clarificationHeading = page.getByRole('heading', { name: '再补充一点病情信息' })
    if (!await clarificationHeading.isVisible().catch(() => false)) {
      await Promise.race([
        recordHeading.waitFor({ state: 'visible' }),
        clarificationHeading.waitFor({ state: 'visible' }),
      ])
      if (await recordHeading.isVisible().catch(() => false)) return
    }

    await page.locator('.patient-clarification__item').first().waitFor({ state: 'visible' })
    const optionGroups = page.locator('.patient-clarification__options')
    for (let index = 0; index < await optionGroups.count(); index += 1) {
      await optionGroups.nth(index).locator('input[type="checkbox"]').first().check()
    }
    const textAnswers = page.locator('.patient-clarification__field textarea')
    for (let index = 0; index < await textAnswers.count(); index += 1) {
      await textAnswers.nth(index).fill('脐周，症状较前无明显缓解')
    }
    const currentRound = await page.locator('.patient-clarification__round').innerText()
    await page.getByRole('button', { name: '提交补充信息' }).click()
    await page.waitForFunction((previousRound) => {
      if (window.location.pathname.endsWith('/record')) return true
      const nextRound = document.querySelector('.patient-clarification__round')?.textContent?.trim()
      return Boolean(nextRound && nextRound !== previousRound.trim())
    }, currentRound)
  }
  throw new Error('clarification did not reach the electronic medical record')
}

export async function createPatientResultFromComplaint(
  page: Page,
  complaint: string,
  displayName = '测试患者',
): Promise<{ caseId: string; username: string; password: string; departmentCode: string }> {
  const suffix = crypto.randomUUID().replaceAll('-', '').slice(0, 10)
  const phone = `139${(Number.parseInt(suffix.slice(0, 8), 16) % 100_000_000).toString().padStart(8, '0')}`
  const username = `e2e_patient_${suffix}`
  const password = 'PatientVoice2026!'
  await page.goto('/patient')
  await page.getByRole('button', { name: '注册' }).click()
  await page.getByLabel('用户名').fill(username)
  await page.getByLabel('密码').fill(password)
  await page.getByLabel('姓名').fill(displayName)
  await page.getByLabel('手机号').fill(phone)
  await page.getByLabel('出生日期').fill('2018-01-01')
  await page.getByLabel('性别').selectOption('男')
  await page.getByRole('button', { name: '注册并进入' }).click()
  await page.getByRole('button', { name: '新建电子病例' }).click()
  await page.getByRole('button', { name: '文字输入' }).click()
  await page.getByLabel('主诉文字').fill(complaint)
  await page.getByRole('button', { name: '发送主诉' }).click()
  await completeClarificationIfPresent(page)
  const appointmentOptionsPromise = page.waitForResponse((response) => (
    response.request().method() === 'GET'
    && response.url().includes('/appointment-options')
    && response.status() === 200
  ))
  await page.getByRole('button', { name: '提交进入诊断' }).click()
  await page.getByText('导诊已完成').waitFor({ state: 'visible', timeout: 20_000 })
  const appointmentOptions = await (await appointmentOptionsPromise).json()
  const match = page.url().match(/\/patient\/result\/([^/]+)$/)
  if (!match) throw new Error(`unexpected patient result URL: ${page.url()}`)
  return {
    caseId: match[1],
    username,
    password,
    departmentCode: String(appointmentOptions.department.code),
  }
}
