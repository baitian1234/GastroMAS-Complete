import { act, fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ApiQuestionnaire } from '../../api/contracts'
import { ApiProblemError } from '../../api/problem'
import { ServiceProvider } from '../../app/providers'
import { MockTriageService } from '../../test/fixtures/MockTriageService'
import { LocalCaseRepository } from '../../test/fixtures/localCaseRepository'
import { AnswerReview } from './AnswerReview'
import { PatientResultPage } from './PatientResult'

const realQuestionnaire: ApiQuestionnaire = {
  schemaVersion: 'gastromas-questionnaire-v1',
  questions: [
    {
      id: 'chief_complaint',
      title: '请描述您现在最主要的不适',
      label: '主要不适',
      type: 'text',
      required: true,
      options: [],
      placeholder: '例如：饭后上腹胀满、反酸',
    },
    {
      id: 'duration',
      title: '这种不适持续了多久',
      label: '持续时间',
      type: 'duration',
      required: true,
      options: [
        { code: 'today', label: '今日起病', exclusive: false, emergency: false },
        { code: 'd1_3', label: '1–3天', exclusive: false, emergency: false },
      ],
      placeholder: null,
    },
    {
      id: 'red_flags',
      title: '目前是否出现以下危险信号',
      label: '危险信号',
      type: 'multi',
      required: true,
      options: [
        { code: 'none', label: '以上均无', exclusive: true, emergency: false },
        { code: 'hematemesis', label: '呕血', exclusive: false, emergency: true },
      ],
      placeholder: null,
    },
    {
      id: 'medical_history',
      title: '请补充与本次不适相关的既往史',
      label: '既往史',
      type: 'text',
      required: false,
      options: [],
      placeholder: '如无特殊情况可留空',
    },
    {
      id: 'medication',
      title: '是否有长期用药',
      label: '长期用药',
      type: 'single',
      required: true,
      options: [
        { code: 'long_term', label: '有长期用药', exclusive: false, emergency: false },
        { code: 'none', label: '无长期用药', exclusive: false, emergency: false },
        { code: 'unsure', label: '不确定', exclusive: false, emergency: false },
      ],
      placeholder: null,
    },
  ],
}

async function saveDefaultRequiredAnswers(service: MockTriageService, sessionId: string) {
  await service.saveAnswers(sessionId, [
    { questionId: 'chief-complaint', value: '上腹不适' },
    { questionId: 'duration', value: '1–3 天' },
    { questionId: 'red-flags', value: ['以上均无'] },
    { questionId: 'medication', value: '否' },
  ])
}

describe('AnswerReview', () => {
  beforeEach(() => window.localStorage.clear())

  it('keeps the answers visible after failure and succeeds on retry', async () => {
    const user = userEvent.setup()
    const service = new MockTriageService(new LocalCaseRepository(window.localStorage), { delayMs: 0 })
    await service.loadScenario('analysis-retry')
    const sessionId = await service.createSession()
    await service.saveAnswers(sessionId, [
      { questionId: 'chief-complaint', value: '腹泻 3 天' },
      { questionId: 'duration', value: '1–3 天' },
      { questionId: 'red-flags', value: ['以上均无'] },
      { questionId: 'medication', value: '否' },
    ])

    render(
      <ServiceProvider service={service}>
        <MemoryRouter initialEntries={[`/patient/review/${sessionId}`]}>
          <Routes>
            <Route path="/patient/review/:sessionId" element={<AnswerReview />} />
            <Route path="/patient/result/:caseId" element={<PatientResultPage />} />
          </Routes>
        </MemoryRouter>
      </ServiceProvider>,
    )

    expect(await screen.findByText('腹泻 3 天')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '确认并提交' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('服务暂时不可用，请稍后重试。')
    expect(screen.getByText('腹泻 3 天')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '重试' }))
    expect(await screen.findByRole('heading', { name: '建议下一步' })).toBeInTheDocument()
  })

  it('uses server question labels and option labels on the review page', async () => {
    const service = new MockTriageService(new LocalCaseRepository(window.localStorage), { delayMs: 0 })
    const sessionId = await service.createSession()
    vi.spyOn(service, 'getQuestionnaire').mockResolvedValue({
      schemaVersion: 'server-review-v1',
      questions: [{
        id: 'server-location',
        title: '位置',
        label: '服务器字段：不适位置',
        type: 'single',
        required: true,
        options: [{
          code: 'UPPER_ABDOMEN',
          label: '上腹部',
          exclusive: false,
          emergency: false,
        }],
        placeholder: null,
      }],
    })
    await service.saveAnswers(sessionId, [
      { questionId: 'server-location', value: 'UPPER_ABDOMEN' },
    ])

    render(
      <ServiceProvider service={service}>
        <MemoryRouter initialEntries={[`/patient/review/${sessionId}`]}>
          <Routes>
            <Route path="/patient/review/:sessionId" element={<AnswerReview />} />
          </Routes>
        </MemoryRouter>
      </ServiceProvider>,
    )

    expect(await screen.findByText('服务器字段：不适位置')).toBeInTheDocument()
    expect(screen.getByText('上腹部')).toBeInTheDocument()
    expect(screen.queryByText('UPPER_ABDOMEN')).not.toBeInTheDocument()
    expect(screen.queryByText('主要不适')).not.toBeInTheDocument()
  })

  it('blocks direct review submission when a real required answer is missing', async () => {
    const service = new MockTriageService(new LocalCaseRepository(window.localStorage), { delayMs: 0 })
    const sessionId = await service.createSession()
    vi.spyOn(service, 'getQuestionnaire').mockResolvedValue(realQuestionnaire)
    await service.saveAnswers(sessionId, [
      { questionId: 'chief_complaint', value: '上腹不适' },
      { questionId: 'duration', value: 'd1_3' },
      { questionId: 'red_flags', value: ['none'] },
    ])
    const submit = vi.spyOn(service, 'submitTriage')

    render(
      <ServiceProvider service={service}>
        <MemoryRouter initialEntries={[`/patient/review/${sessionId}`]}>
          <Routes>
            <Route path="/patient/review/:sessionId" element={<AnswerReview />} />
          </Routes>
        </MemoryRouter>
      </ServiceProvider>,
    )

    await screen.findByText('长期用药')
    expect(screen.getAllByText('未填写')).toHaveLength(2)
    expect(screen.getByRole('alert')).toHaveTextContent('请先补充“长期用药”，再确认提交。')
    expect(screen.getByRole('link', { name: '前往修改' })).toHaveAttribute(
      'href',
      `/patient/triage/${sessionId}?step=4`,
    )

    const submitButton = screen.getByRole('button', { name: '确认并提交' })
    expect(submitButton).toBeDisabled()
    submitButton.removeAttribute('disabled')
    fireEvent.click(submitButton)
    expect(submit).not.toHaveBeenCalled()
  })

  it('allows submission when only optional real questionnaire answers are missing', async () => {
    const user = userEvent.setup()
    const service = new MockTriageService(new LocalCaseRepository(window.localStorage), { delayMs: 0 })
    const sessionId = await service.createSession()
    vi.spyOn(service, 'getQuestionnaire').mockResolvedValue(realQuestionnaire)
    await service.saveAnswers(sessionId, [
      { questionId: 'chief_complaint', value: '上腹不适' },
      { questionId: 'duration', value: 'd1_3' },
      { questionId: 'red_flags', value: ['none'] },
      { questionId: 'medication', value: 'none' },
    ])
    const submit = vi.spyOn(service, 'submitTriage')

    render(
      <ServiceProvider service={service}>
        <MemoryRouter initialEntries={[`/patient/review/${sessionId}`]}>
          <Routes>
            <Route path="/patient/review/:sessionId" element={<AnswerReview />} />
            <Route path="/patient/result/:caseId" element={<p>提交成功</p>} />
          </Routes>
        </MemoryRouter>
      </ServiceProvider>,
    )

    await screen.findByText('长期用药')
    expect(screen.getAllByText('未填写')).toHaveLength(1)
    const submitButton = screen.getByRole('button', { name: '确认并提交' })
    expect(submitButton).toBeEnabled()
    await user.click(submitButton)
    expect(submit).toHaveBeenCalledOnce()
  })

  it('shows only a registered safe error and request id', async () => {
    const user = userEvent.setup()
    const service = new MockTriageService(new LocalCaseRepository(window.localStorage), { delayMs: 0 })
    const sessionId = await service.createSession()
    await saveDefaultRequiredAnswers(service, sessionId)
    vi.spyOn(service, 'submitTriage').mockRejectedValue(new ApiProblemError(503, {
      code: 'WORKER_UNAVAILABLE',
      message: 'secret provider traceback',
      retryable: true,
      requestId: 'req-patient-safe',
    }))

    render(
      <ServiceProvider service={service}>
        <MemoryRouter initialEntries={[`/patient/review/${sessionId}`]}>
          <Routes>
            <Route path="/patient/review/:sessionId" element={<AnswerReview />} />
          </Routes>
        </MemoryRouter>
      </ServiceProvider>,
    )

    await screen.findByText('主要不适')
    await user.click(screen.getByRole('button', { name: '确认并提交' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('分析服务暂时不可用，请稍后重试。')
    expect(screen.getByRole('alert')).toHaveTextContent('req-patient-safe')
    expect(screen.queryByText(/secret provider traceback/)).not.toBeInTheDocument()
  })

  it('checks the case result instead of blindly resubmitting after an outcome-unknown timeout', async () => {
    const user = userEvent.setup()
    const service = new MockTriageService(new LocalCaseRepository(window.localStorage), { delayMs: 0 })
    const sessionId = await service.createSession()
    await saveDefaultRequiredAnswers(service, sessionId)
    const submit = vi.spyOn(service, 'submitTriage').mockRejectedValue(new ApiProblemError(504, {
      code: 'REQUEST_TIMEOUT',
      message: 'upstream timeout details',
      retryable: true,
      requestId: 'req-outcome-unknown',
    }))

    render(
      <ServiceProvider service={service}>
        <MemoryRouter initialEntries={[`/patient/review/${sessionId}`]}>
          <Routes>
            <Route path="/patient/review/:sessionId" element={<AnswerReview />} />
            <Route path="/patient/result/:caseId" element={<p>正在确认提交结果</p>} />
          </Routes>
        </MemoryRouter>
      </ServiceProvider>,
    )

    await screen.findByText('主要不适')
    await user.click(screen.getByRole('button', { name: '确认并提交' }))

    expect(await screen.findByText('正在确认提交结果')).toBeInTheDocument()
    expect(submit).toHaveBeenCalledOnce()
  })

  it('offers one idempotent resubmit when a timed-out submit left the case draft without a job', async () => {
    const user = userEvent.setup()
    const service = new MockTriageService(new LocalCaseRepository(window.localStorage), { delayMs: 0 })
    const sessionId = await service.createSession()
    await saveDefaultRequiredAnswers(service, sessionId)
    let resolveRetry!: (value: Awaited<ReturnType<typeof service.submitTriage>>) => void
    const retryResponse = new Promise<Awaited<ReturnType<typeof service.submitTriage>>>((resolve) => {
      resolveRetry = resolve
    })
    const submit = vi.spyOn(service, 'submitTriage')
      .mockRejectedValueOnce(new ApiProblemError(504, {
        code: 'REQUEST_TIMEOUT',
        message: 'raw transport details that must stay hidden',
        retryable: true,
        requestId: 'req-submit-timeout-draft',
      }))
      .mockImplementationOnce(() => retryResponse)
    vi.spyOn(service, 'getPatientCase')
      .mockResolvedValueOnce({
        id: sessionId,
        status: 'draft',
        analysisStatus: 'not_started',
        urgency: 'routine',
        department: null,
        departmentCode: null,
        action: '分析尚未完成，请留意进度；症状加重时立即就医。',
        possibleDirections: [],
        recommendedExams: [],
        management: [],
        preparation: [],
        safetyNotice: '本导诊不能替代医生面诊；症状加重时请及时就医。',
        job: null,
        updatedAt: '2026-07-12T10:00:00+08:00',
        revision: 0,
      })
      .mockResolvedValue({
        id: sessionId,
        status: 'waiting',
        analysisStatus: 'succeeded',
        urgency: 'routine',
        department: '消化内科',
        departmentCode: 'gastroenterology',
        action: '建议预约消化内科门诊。',
        possibleDirections: [],
        recommendedExams: [],
        management: [],
        preparation: [],
        safetyNotice: '如症状明显加重，请及时线下就医。',
        job: null,
        updatedAt: '2026-07-12T10:00:01+08:00',
        revision: 1,
      })

    render(
      <ServiceProvider service={service}>
        <MemoryRouter initialEntries={[`/patient/review/${sessionId}`]}>
          <Routes>
            <Route path="/patient/review/:sessionId" element={<AnswerReview />} />
            <Route path="/patient/result/:caseId" element={<PatientResultPage />} />
          </Routes>
        </MemoryRouter>
      </ServiceProvider>,
    )

    await screen.findByText('主要不适')
    await user.click(screen.getByRole('button', { name: '确认并提交' }))

    expect(await screen.findByRole('heading', { name: '导诊尚未提交' })).toBeInTheDocument()
    expect(screen.queryByText(/raw transport details/)).not.toBeInTheDocument()
    const retryButton = screen.getByRole('button', { name: '重试提交' })
    fireEvent.click(retryButton)
    fireEvent.click(retryButton)
    expect(submit).toHaveBeenCalledTimes(2)
    expect(retryButton).toBeDisabled()

    await act(async () => {
      resolveRetry({
        id: sessionId,
        status: 'analyzing',
        analysisStatus: 'queued',
        urgency: 'routine',
        department: null,
        departmentCode: null,
        action: '分析尚未完成，请留意进度；症状加重时立即就医。',
        possibleDirections: [],
        recommendedExams: [],
        management: [],
        preparation: [],
        safetyNotice: '本导诊不能替代医生面诊；症状加重时请及时就医。',
        job: null,
        updatedAt: '2026-07-12T10:00:00+08:00',
        revision: 1,
      })
    })

    expect(await screen.findByRole('heading', { name: '建议下一步' })).toBeInTheDocument()
  })
})
