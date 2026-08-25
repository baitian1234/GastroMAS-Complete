import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiProblemError } from '../../api/problem'
import { ServiceProvider } from '../../app/providers'
import type { ApiQuestionnaire } from '../../api/contracts'
import type { ScenarioId } from '../../test/fixtures/scenarios'
import { MockTriageService } from '../../test/fixtures/MockTriageService'
import { LocalCaseRepository } from '../../test/fixtures/localCaseRepository'
import { PatientResultPage } from './PatientResult'
import { QuestionCanvas } from './QuestionCanvas'

async function renderPatientRoute(
  scenarioId: ScenarioId = 'resume-draft',
  configure?: (service: MockTriageService, sessionId: string) => void | Promise<void>,
) {
  const service = new MockTriageService(new LocalCaseRepository(window.localStorage), { delayMs: 0 })
  await service.loadScenario(scenarioId)
  const sessionId = await service.createSession()
  await configure?.(service, sessionId)
  render(
    <ServiceProvider service={service}>
      <MemoryRouter initialEntries={[`/patient/triage/${sessionId}`]}>
        <Routes>
          <Route path="/patient/triage/:sessionId" element={<QuestionCanvas />} />
          <Route path="/patient/review/:sessionId" element={<p>已进入提交前检查</p>} />
          <Route path="/patient/result/:caseId" element={<PatientResultPage />} />
        </Routes>
      </MemoryRouter>
    </ServiceProvider>,
  )
  return { service, sessionId }
}

const serverQuestionnaire: ApiQuestionnaire = {
  schemaVersion: 'server-v7',
  questions: [
    {
      id: 'server-location',
      title: '服务器问题：哪里不舒服？',
      label: '不适位置',
      type: 'single',
      required: true,
      options: [
        { code: 'UPPER_ABDOMEN', label: '上腹部', exclusive: false, emergency: false },
        { code: 'LOWER_ABDOMEN', label: '下腹部', exclusive: false, emergency: false },
      ],
      placeholder: null,
    },
    {
      id: 'server-age',
      title: '服务器问题：患者年龄？',
      label: '年龄',
      type: 'integer',
      required: true,
      options: [],
      placeholder: '请输入周岁',
    },
  ],
}

const realQuestionnaireThroughMedication: ApiQuestionnaire = {
  schemaVersion: 'gastromas-questionnaire-v1',
  questions: [
    {
      id: 'age',
      title: '请填写您的年龄',
      label: '年龄',
      type: 'integer',
      required: false,
      options: [],
      placeholder: '请输入周岁年龄',
    },
    {
      id: 'sex',
      title: '请选择性别',
      label: '性别',
      type: 'single',
      required: false,
      options: [
        { code: 'male', label: '男', exclusive: false, emergency: false },
        { code: 'female', label: '女', exclusive: false, emergency: false },
        { code: 'unknown', label: '未知', exclusive: false, emergency: false },
      ],
      placeholder: null,
    },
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

describe('patient question flow', () => {
  beforeEach(() => window.localStorage.clear())

  it('asks one question at a time and restores the previous answer', async () => {
    const user = userEvent.setup()
    await renderPatientRoute()

    expect(
      await screen.findByRole('heading', { name: '请用一句话说明最主要的不适' }),
    ).toBeInTheDocument()
    expect(screen.queryByText('症状持续了多久？')).not.toBeInTheDocument()

    await user.type(screen.getByLabelText('主要不适'), '反复上腹胀满')
    await user.click(screen.getByRole('button', { name: '继续' }))
    expect(await screen.findByRole('heading', { name: '症状持续了多久？' })).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '上一步' }))
    expect(screen.getByLabelText('主要不适')).toHaveValue('反复上腹胀满')
  })

  it('keeps the user on the current question when a required answer is empty', async () => {
    const user = userEvent.setup()
    await renderPatientRoute()
    await screen.findByRole('heading', { name: '请用一句话说明最主要的不适' })

    await user.click(screen.getByRole('button', { name: '继续' }))

    expect(screen.getByRole('alert')).toHaveTextContent('请完成当前问题')
    expect(screen.queryByText('症状持续了多久？')).not.toBeInTheDocument()
  })

  it('renders the server questionnaire, saves option codes progressively, and supports integer answers', async () => {
    const user = userEvent.setup()
    const saveAnswers = vi.fn()
    const { service } = await renderPatientRoute('resume-draft', (runtime) => {
      vi.spyOn(runtime, 'getQuestionnaire').mockResolvedValue(serverQuestionnaire)
      vi.spyOn(runtime, 'saveAnswers').mockImplementation(async (caseId, answers) => {
        saveAnswers(caseId, answers)
      })
    })

    expect(
      await screen.findByRole('heading', { name: '服务器问题：哪里不舒服？' }),
    ).toBeInTheDocument()
    expect(screen.queryByText('请用一句话说明最主要的不适')).not.toBeInTheDocument()

    await user.click(screen.getByRole('radio', { name: '上腹部' }))
    await user.click(screen.getByRole('button', { name: '继续' }))

    expect(saveAnswers).toHaveBeenLastCalledWith(
      expect.any(String),
      [{ questionId: 'server-location', value: 'UPPER_ABDOMEN' }],
    )
    expect(service.getPatientResume()?.currentQuestionId).toBe('server-age')
    expect(await screen.findByLabelText('年龄')).toHaveAttribute('type', 'number')

    await user.type(screen.getByLabelText('年龄'), '12')
    await user.click(screen.getByRole('button', { name: '继续' }))
    expect(saveAnswers).toHaveBeenLastCalledWith(
      expect.any(String),
      expect.arrayContaining([{ questionId: 'server-age', value: 12 }]),
    )
    expect(await screen.findByText('已进入提交前检查')).toBeInTheDocument()
  })

  it('restores the current server question from the opaque patient resume', async () => {
    await renderPatientRoute('resume-draft', async (service, sessionId) => {
      vi.spyOn(service, 'getQuestionnaire').mockResolvedValue(serverQuestionnaire)
      await service.saveAnswers(sessionId, [
        { questionId: 'server-location', value: 'LOWER_ABDOMEN' },
      ])
      service.setCurrentQuestion(sessionId, 'server-age')
    })

    expect(
      await screen.findByRole('heading', { name: '服务器问题：患者年龄？' }),
    ).toBeInTheDocument()
    expect(screen.getByText('2 / 2')).toBeInTheDocument()
  })

  it('uses exclusive and emergency flags from server options', async () => {
    const user = userEvent.setup()
    const questionnaire: ApiQuestionnaire = {
      schemaVersion: 'server-v8',
      questions: [{
        id: 'server-danger',
        title: '服务器问题：危险信号',
        label: '危险信号',
        type: 'multi',
        required: true,
        options: [
          { code: 'BLEEDING', label: '大量出血', exclusive: false, emergency: true },
          { code: 'NONE', label: '均无', exclusive: true, emergency: false },
        ],
        placeholder: null,
      }],
    }
    const submit = vi.fn().mockResolvedValue({ id: 'emergency-case' })
    await renderPatientRoute('resume-draft', (service) => {
      vi.spyOn(service, 'getQuestionnaire').mockResolvedValue(questionnaire)
      vi.spyOn(service, 'submitTriage').mockImplementation(submit)
    })

    await screen.findByRole('heading', { name: '服务器问题：危险信号' })
    await user.click(screen.getByRole('checkbox', { name: '大量出血' }))
    await user.click(screen.getByRole('checkbox', { name: '均无' }))
    expect(screen.getByRole('checkbox', { name: '大量出血' })).not.toBeChecked()
    await user.click(screen.getByRole('checkbox', { name: '大量出血' }))
    expect(screen.getByRole('checkbox', { name: '均无' })).not.toBeChecked()
    await user.click(screen.getByRole('button', { name: '继续' }))

    expect(submit).toHaveBeenCalledOnce()
  })

  it('shows the saved emergency projection without submitting before later required medication', async () => {
    const user = userEvent.setup()
    let submit: ReturnType<typeof vi.spyOn>
    let saveAnswers: ReturnType<typeof vi.spyOn>
    const { sessionId } = await renderPatientRoute('resume-draft', (service, caseId) => {
      vi.spyOn(service, 'getQuestionnaire').mockResolvedValue(realQuestionnaireThroughMedication)
      saveAnswers = vi.spyOn(service, 'saveAnswers')
      submit = vi.spyOn(service, 'submitTriage').mockRejectedValue(new Error('backend rejected incomplete answers'))
      vi.spyOn(service, 'getPatientCase').mockResolvedValue({
        id: caseId,
        status: 'draft',
        analysisStatus: 'not_started',
        urgency: 'emergency',
        department: '急诊科',
        departmentCode: 'emergency',
        action: '请立即联系120急救或前往最近急诊，不要自行驾车。',
        possibleDirections: [],
        recommendedExams: [],
        management: [],
        preparation: [],
        safetyNotice: '危险信号优先于智能分析；请立即按急诊建议行动。',
        job: null,
        updatedAt: '2026-07-12T10:00:00+08:00',
        revision: 5,
      })
    })

    await screen.findByRole('heading', { name: '请填写您的年龄' })
    await user.click(screen.getByRole('button', { name: '继续' }))
    await user.click(screen.getByRole('button', { name: '继续' }))
    await user.type(screen.getByLabelText('主要不适'), '突然呕血')
    await user.click(screen.getByRole('button', { name: '继续' }))
    await user.click(screen.getByRole('radio', { name: '今日起病' }))
    await user.click(screen.getByRole('button', { name: '继续' }))
    await user.click(screen.getByRole('checkbox', { name: '呕血' }))
    await user.click(screen.getByRole('button', { name: '继续' }))

    expect(
      await screen.findByRole('heading', { name: '请尽快寻求紧急医疗帮助' }),
    ).toBeInTheDocument()
    expect(screen.getByText('急诊科')).toBeInTheDocument()
    expect(screen.getByText('危险信号优先于智能分析；请立即按急诊建议行动。')).toBeInTheDocument()
    expect(screen.getByText(/问卷尚未提交.*后台分析尚未启动/)).toBeInTheDocument()
    expect(submit!).not.toHaveBeenCalled()
    expect(saveAnswers!).toHaveBeenLastCalledWith(
      sessionId,
      [
        { questionId: 'chief_complaint', value: '突然呕血' },
        { questionId: 'duration', value: 'today' },
        { questionId: 'red_flags', value: ['hematemesis'] },
      ],
    )

    await user.click(screen.getByRole('button', { name: '情况允许，继续填写' }))
    expect(await screen.findByRole('heading', {
      name: '请补充与本次不适相关的既往史',
    })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '继续' }))
    expect(await screen.findByRole('heading', { name: '是否有长期用药' })).toBeInTheDocument()
  })

  it('shows conservative emergency advice immediately while saving is slow and projection loading fails', async () => {
    const user = userEvent.setup()
    let resolveSave!: () => void
    const pendingSave = new Promise<void>((resolve) => {
      resolveSave = resolve
    })
    const questionnaire: ApiQuestionnaire = {
      schemaVersion: realQuestionnaireThroughMedication.schemaVersion,
      questions: [
        realQuestionnaireThroughMedication.questions[4],
        realQuestionnaireThroughMedication.questions[6],
      ],
    }
    let submit: ReturnType<typeof vi.spyOn>
    let getPatientCase: ReturnType<typeof vi.spyOn>
    await renderPatientRoute('resume-draft', (service) => {
      vi.spyOn(service, 'getQuestionnaire').mockResolvedValue(questionnaire)
      vi.spyOn(service, 'saveAnswers').mockImplementation(() => pendingSave)
      getPatientCase = vi.spyOn(service, 'getPatientCase')
        .mockRejectedValue(new Error('raw projection failure with private details'))
      submit = vi.spyOn(service, 'submitTriage')
    })

    await screen.findByRole('heading', { name: '目前是否出现以下危险信号' })
    await user.click(screen.getByRole('checkbox', { name: '呕血' }))
    await user.click(screen.getByRole('button', { name: '继续' }))

    expect(
      await screen.findByRole('heading', { name: '请尽快寻求紧急医疗帮助' }),
    ).toBeInTheDocument()
    expect(screen.getByText(/请立即联系120急救或前往最近急诊/)).toBeInTheDocument()
    expect(screen.queryByText('急诊科')).not.toBeInTheDocument()
    expect(screen.queryByText('导诊已完成')).not.toBeInTheDocument()
    expect(submit!).not.toHaveBeenCalled()

    await act(async () => resolveSave())
    await waitFor(() => expect(getPatientCase!).toHaveBeenCalledOnce())
    expect(await screen.findByText('服务暂时不可用，请稍后重试。')).toBeInTheDocument()
    expect(screen.queryByText(/raw projection failure/)).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '情况允许，继续填写' })).toBeInTheDocument()
  })

  it('retries an unsynced emergency answer before moving to the next required question', async () => {
    const user = userEvent.setup()
    const questionnaire: ApiQuestionnaire = {
      schemaVersion: realQuestionnaireThroughMedication.schemaVersion,
      questions: [
        realQuestionnaireThroughMedication.questions[4],
        realQuestionnaireThroughMedication.questions[6],
      ],
    }
    let saveAnswers: ReturnType<typeof vi.spyOn>
    const { sessionId } = await renderPatientRoute('resume-draft', (service, caseId) => {
      vi.spyOn(service, 'getQuestionnaire').mockResolvedValue(questionnaire)
      const realSave = service.saveAnswers.bind(service)
      saveAnswers = vi.spyOn(service, 'saveAnswers')
        .mockRejectedValueOnce(new ApiProblemError(0, {
          code: 'REQUEST_TIMEOUT',
          message: 'raw emergency save timeout',
          retryable: true,
          requestId: 'emergency-save-timeout',
        }))
        .mockImplementation(realSave)
      vi.spyOn(service, 'getPatientCase').mockResolvedValue({
        id: caseId,
        status: 'draft',
        analysisStatus: 'not_started',
        urgency: 'emergency',
        department: '急诊科',
        departmentCode: 'emergency',
        action: '请立即联系120急救或前往最近急诊，不要自行驾车。',
        possibleDirections: [],
        recommendedExams: [],
        management: [],
        preparation: [],
        safetyNotice: '危险信号优先于智能分析。',
        job: null,
        updatedAt: '2026-07-12T10:00:00+08:00',
        revision: 1,
      })
    })

    await screen.findByRole('heading', { name: '目前是否出现以下危险信号' })
    await user.click(screen.getByRole('checkbox', { name: '呕血' }))
    await user.click(screen.getByRole('button', { name: '继续' }))

    expect(await screen.findByRole('heading', { name: '请尽快寻求紧急医疗帮助' })).toBeInTheDocument()
    expect(await screen.findByText(/请求超时，请检查网络后重试/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '情况允许，继续填写' }))

    expect(await screen.findByRole('heading', { name: '是否有长期用药' })).toBeInTheDocument()
    expect(saveAnswers!).toHaveBeenCalledTimes(2)
    expect(saveAnswers!).toHaveBeenLastCalledWith(
      sessionId,
      [{ questionId: 'red_flags', value: ['hematemesis'] }],
    )
  })

  it('ends the ordinary questionnaire immediately after an emergency red flag', async () => {
    const user = userEvent.setup()
    await renderPatientRoute('routine-digestive')
    await screen.findByRole('heading', { name: '请用一句话说明最主要的不适' })

    await user.type(screen.getByLabelText('主要不适'), '呕血并伴晕厥感')
    await user.click(screen.getByRole('button', { name: '继续' }))
    await user.click(screen.getByRole('radio', { name: '1–3 天' }))
    await user.click(screen.getByRole('button', { name: '继续' }))
    await user.click(screen.getByRole('checkbox', { name: '呕血或大量便血' }))
    await user.click(screen.getByRole('button', { name: '继续' }))

    expect(
      await screen.findByRole('heading', { name: '请尽快寻求紧急医疗帮助' }),
    ).toBeInTheDocument()
  })
})
