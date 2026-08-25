import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ApiCriticalAssessment, ApiClarificationExchange } from '../../api/contracts'
import { ServiceProvider } from '../../app/providers'
import { LocalCaseRepository } from '../../test/fixtures/localCaseRepository'
import { MockTriageService } from '../../test/fixtures/MockTriageService'
import type { RecordedAudio } from './useVoiceRecorder'
import { PatientClarificationChat } from './PatientClarificationChat'

const CASE_ID = '123e4567-e89b-42d3-a456-426614174000'

const voiceHarness = vi.hoisted(() => ({
  complete: null as ((recording: RecordedAudio) => void) | null,
}))

vi.mock('./useVoiceRecorder', () => ({
  useVoiceRecorder: (options: { onRecordingComplete: (recording: RecordedAudio) => void }) => {
    voiceHarness.complete = options.onRecordingComplete
    return {
      status: 'idle',
      durationMs: 0,
      error: '',
      supported: true,
      start: vi.fn(async () => undefined),
      stop: vi.fn(),
      cancel: vi.fn(),
      reset: vi.fn(),
    }
  },
}))

const INSUFFICIENT: ApiCriticalAssessment = {
  caseId: CASE_ID,
  mode: 'stub',
  sufficient: false,
  missingDimensions: [
    { dimension: 'duration', reason: '缺少持续时间' },
    { dimension: 'location', reason: '缺少具体部位' },
    { dimension: 'associated', reason: '缺少伴随症状' },
  ],
  followUpPrompts: [
    {
      id: 'duration',
      dimension: 'duration',
      promptText: '这种不舒服持续多久了？',
      expects: 'free_text',
      options: [],
    },
    {
      id: 'location',
      dimension: 'location',
      promptText: '主要是腹部哪个位置？',
      expects: 'single',
      options: ['上腹', '下腹', '脐周'],
    },
    {
      id: 'associated',
      dimension: 'associated',
      promptText: '还伴有哪些表现？',
      expects: 'multi',
      options: ['恶心', '呕吐', '发热'],
    },
  ],
  confidence: 0.72,
  agentVersion: 'critical-stub-v1',
  assessedAt: '2026-08-20T08:00:00Z',
  round: 0,
  maxRounds: 3,
  notice: null,
}

const SUFFICIENT: ApiCriticalAssessment = {
  ...INSUFFICIENT,
  sufficient: true,
  missingDimensions: [],
  followUpPrompts: [],
  confidence: 0.94,
  round: 1,
}

const EXCHANGE: ApiClarificationExchange = {
  id: '123e4567-e89b-42d3-a456-426614174010',
  caseId: CASE_ID,
  round: 1,
  prompts: INSUFFICIENT.followUpPrompts,
  answers: [],
  appendedPresentIllness: '【持续时间】三天；【部位】上腹；【伴随症状】恶心、发热',
  createdAt: '2026-08-20T08:01:00Z',
}

function renderClarification(options: {
  latest?: ApiCriticalAssessment | null
  reassessments?: ApiCriticalAssessment[]
} = {}) {
  const reassessments = [...(options.reassessments ?? [SUFFICIENT])]
  const service = Object.assign(
    new MockTriageService(new LocalCaseRepository(window.localStorage), { delayMs: 0 }),
    {
      getLatestCriticalAssessment: vi.fn(async () => options.latest === undefined
        ? INSUFFICIENT
        : options.latest),
      assessCriticalCase: vi.fn(async () => reassessments.shift() ?? SUFFICIENT),
      saveClarification: vi.fn(async () => EXCHANGE),
      transcribePatientSpeech: vi.fn(async () => ({
        transcriptionId: '123e4567-e89b-42d3-a456-426614174011',
        text: '还有恶心',
        language: 'zh-CN',
        durationMs: 900,
        status: 'completed' as const,
      })),
    },
  )
  render(
    <ServiceProvider service={service}>
      <MemoryRouter initialEntries={[`/patient/cases/${CASE_ID}/clarify`]}>
        <Routes>
          <Route path="/patient/cases/:caseId/clarify" element={<PatientClarificationChat />} />
          <Route path="/patient/cases/:caseId/record" element={<p>电子病例确认页</p>} />
          <Route path="/patient/complaint/:caseId" element={<p>修改原始主诉页</p>} />
        </Routes>
      </MemoryRouter>
    </ServiceProvider>,
  )
  return service
}

describe('PatientClarificationChat', () => {
  beforeEach(() => {
    window.localStorage.clear()
    voiceHarness.complete = null
  })

  it('renders legacy single prompts as checkboxes and submits multiple choices in model order', async () => {
    const user = userEvent.setup()
    const service = renderClarification()

    expect(await screen.findByText('这种不舒服持续多久了？')).toBeInTheDocument()
    expect(service.assessCriticalCase).not.toHaveBeenCalled()
    await user.type(screen.getByLabelText('这种不舒服持续多久了？的回答'), '三天')
    expect(screen.queryByRole('radio')).not.toBeInTheDocument()
    await user.click(screen.getByRole('checkbox', { name: '下腹' }))
    await user.click(screen.getByRole('checkbox', { name: '上腹' }))
    await user.click(screen.getByRole('checkbox', { name: '恶心' }))
    await user.click(screen.getByRole('checkbox', { name: '发热' }))
    await user.click(screen.getByRole('button', { name: '提交补充信息' }))

    await waitFor(() => expect(service.saveClarification).toHaveBeenCalledWith(CASE_ID, {
      answers: [
        { promptId: 'duration', value: '三天' },
        { promptId: 'location', value: '上腹、下腹' },
        { promptId: 'associated', value: '恶心、发热' },
      ],
    }))
    expect(service.assessCriticalCase).toHaveBeenCalledWith(CASE_ID)
    expect(await screen.findByText('电子病例确认页')).toBeInTheDocument()
  })

  it('keeps the patient in the loop and renders the next round when information is still insufficient', async () => {
    const user = userEvent.setup()
    const nextRound: ApiCriticalAssessment = {
      ...INSUFFICIENT,
      missingDimensions: [{ dimension: 'severity', reason: '缺少严重程度' }],
      followUpPrompts: [{
        id: 'severity',
        dimension: 'severity',
        promptText: '疼痛大约有多严重？',
        expects: 'single',
        options: ['轻微', '中等', '严重'],
      }],
      round: 1,
    }
    renderClarification({
      latest: {
        ...INSUFFICIENT,
        missingDimensions: [{ dimension: 'duration', reason: '缺少持续时间' }],
        followUpPrompts: [INSUFFICIENT.followUpPrompts[0]],
      },
      reassessments: [nextRound],
    })

    await user.type(await screen.findByLabelText('这种不舒服持续多久了？的回答'), '三天')
    await user.click(screen.getByRole('button', { name: '提交补充信息' }))

    expect(await screen.findByText('疼痛大约有多严重？')).toBeInTheDocument()
    expect(screen.queryByText('电子病例确认页')).not.toBeInTheDocument()
    expect(screen.getByText('第 2 轮补充')).toBeInTheDocument()
  })

  it('assesses a legacy saved record when no latest assessment exists', async () => {
    const service = renderClarification({ latest: null, reassessments: [INSUFFICIENT] })

    expect(await screen.findByText('这种不舒服持续多久了？')).toBeInTheDocument()
    expect(service.assessCriticalCase).toHaveBeenCalledWith(CASE_ID, expect.any(AbortSignal))
  })

  it('requires every prompt in the round before saving', async () => {
    const user = userEvent.setup()
    const service = renderClarification()

    await user.type(await screen.findByLabelText('这种不舒服持续多久了？的回答'), '三天')
    await user.click(screen.getByRole('button', { name: '提交补充信息' }))

    expect(await screen.findByText('请完成本轮所有补充问题后再继续。')).toBeInTheDocument()
    expect(service.saveClarification).not.toHaveBeenCalled()
  })

  it('appends a voice transcription to the selected free-text prompt', async () => {
    const user = userEvent.setup()
    const service = renderClarification()
    const input = await screen.findByLabelText('这种不舒服持续多久了？的回答')
    await user.type(input, '头晕')
    await user.click(screen.getByRole('button', {
      name: '为“这种不舒服持续多久了？”语音补充',
    }))

    await act(async () => {
      voiceHarness.complete?.({
        audio: new Blob(['voice'], { type: 'audio/webm' }),
        durationMs: 900,
      })
    })

    await waitFor(() => expect(input).toHaveValue('头晕，还有恶心'))
    expect(service.transcribePatientSpeech).toHaveBeenCalledWith(
      CASE_ID,
      expect.objectContaining({ language: 'zh-CN', durationMs: 900 }),
    )
  })
})
