import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type {
  ApiCriticalAssessment,
  ApiPatientMedicalRecord,
  ApiSpeechTranscription,
} from '../../api/contracts'
import { ApiProblemError } from '../../api/problem'
import { ServiceProvider } from '../../app/providers'
import { LocalCaseRepository } from '../../test/fixtures/localCaseRepository'
import { MockTriageService } from '../../test/fixtures/MockTriageService'
import type { RecordedAudio } from './useVoiceRecorder'
import { appendVoiceTranscript } from './appendVoiceTranscript'
import { PatientComplaintChat } from './PatientComplaintChat'

const CASE_ID = '123e4567-e89b-42d3-a456-426614174000'
const TRANSCRIPTION_ID = '123e4567-e89b-42d3-a456-426614174001'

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

const EMPTY_RECORD: ApiPatientMedicalRecord = {
  caseId: CASE_ID,
  patientName: '林女士',
  age: 35,
  sex: '女',
  chiefComplaint: '',
  revision: 0,
  updatedAt: '2026-08-16T08:00:00Z',
}

const SUFFICIENT_ASSESSMENT: ApiCriticalAssessment = {
  caseId: CASE_ID,
  mode: 'stub',
  sufficient: true,
  missingDimensions: [],
  followUpPrompts: [],
  confidence: 0.92,
  agentVersion: 'critical-stub-v1',
  assessedAt: '2026-08-20T08:00:00Z',
  round: 0,
  maxRounds: 5,
  notice: null,
}

function renderComplaint(
  loadError?: unknown,
  initialRecord: ApiPatientMedicalRecord = EMPTY_RECORD,
) {
  const service = Object.assign(
    new MockTriageService(new LocalCaseRepository(window.localStorage), { delayMs: 0 }),
    {
      getPatientMedicalRecord: vi.fn(async () => {
        if (loadError) throw loadError
        return initialRecord
      }),
      transcribePatientSpeech: vi.fn(async () => ({
        transcriptionId: TRANSCRIPTION_ID,
        text: '我从昨晚开始右下腹疼痛',
        language: 'zh-CN',
        durationMs: 1_200,
        status: 'completed' as const,
      })),
      savePatientIntake: vi.fn(async (_caseId: string, input: { chiefComplaint: string }) => ({
        ...EMPTY_RECORD,
        chiefComplaint: input.chiefComplaint,
        revision: 1,
      })),
      assessCriticalCase: vi.fn(async () => SUFFICIENT_ASSESSMENT),
    },
  )
  render(
    <ServiceProvider service={service}>
      <MemoryRouter initialEntries={[`/patient/complaint/${CASE_ID}`]}>
        <Routes>
          <Route path="/patient/complaint/:caseId" element={<PatientComplaintChat />} />
          <Route path="/patient/cases/:caseId/clarify" element={<p>病例补问已打开</p>} />
          <Route path="/patient/cases/:caseId/record" element={<p>电子病例已打开</p>} />
        </Routes>
      </MemoryRouter>
    </ServiceProvider>,
  )
  return service
}

describe('PatientComplaintChat', () => {
  beforeEach(() => {
    window.localStorage.clear()
    voiceHarness.complete = null
  })

  it('keeps text input as a fallback and saves it as a draft complaint', async () => {
    const user = userEvent.setup()
    const service = renderComplaint()
    await screen.findByText('您好，请说说您现在哪里不舒服，以及大概从什么时候开始。')

    await user.click(screen.getByRole('button', { name: '文字输入' }))
    await user.type(screen.getByLabelText('主诉文字'), '饭后上腹胀满并伴有反酸')
    await user.click(screen.getByRole('button', { name: '发送主诉' }))

    await waitFor(() => expect(service.savePatientIntake).toHaveBeenCalledWith(CASE_ID, {
      chiefComplaint: '饭后上腹胀满并伴有反酸',
      source: 'text',
    }))
    expect(service.assessCriticalCase).toHaveBeenCalledWith(CASE_ID)
    expect(await screen.findByText('电子病例已打开')).toBeInTheDocument()
  })

  it('routes an insufficient complaint to the Critical follow-up page', async () => {
    const user = userEvent.setup()
    const service = renderComplaint()
    vi.mocked(service.assessCriticalCase).mockResolvedValueOnce({
      ...SUFFICIENT_ASSESSMENT,
      sufficient: false,
      missingDimensions: [{ dimension: 'duration', reason: '缺少持续时间' }],
      followUpPrompts: [{
        id: 'duration',
        dimension: 'duration',
        promptText: '这种不舒服持续多久了？',
        expects: 'free_text',
        options: [],
      }],
    })

    await user.click(await screen.findByRole('button', { name: '文字输入' }))
    await user.type(screen.getByLabelText('主诉文字'), '肚子疼')
    await user.click(screen.getByRole('button', { name: '发送主诉' }))

    expect(await screen.findByText('病例补问已打开')).toBeInTheDocument()
    expect(screen.queryByText('电子病例已打开')).not.toBeInTheDocument()
  })

  it('treats a new case without a saved complaint as an empty composer', async () => {
    renderComplaint(new ApiProblemError(409, {
      code: 'INVALID_STATE_TRANSITION',
      message: 'raw state detail',
      retryable: false,
      requestId: 'request-new-draft',
    }))

    expect(await screen.findByLabelText('主诉文字')).toHaveValue('')
    expect(screen.queryByText('暂时无法完成当前操作')).not.toBeInTheDocument()
    expect(screen.queryByText('raw state detail')).not.toBeInTheDocument()
  })

  it('puts a voice transcription into the editable field and links its id on save', async () => {
    const user = userEvent.setup()
    const service = renderComplaint()
    await screen.findByLabelText('主诉文字')

    await act(async () => {
      voiceHarness.complete?.({
        audio: new Blob(['voice'], { type: 'audio/webm' }),
        durationMs: 1_200,
      })
    })
    const input = await screen.findByLabelText('主诉文字')
    await waitFor(() => expect(input).toHaveValue('我从昨晚开始右下腹疼痛'))
    await user.clear(input)
    await user.type(input, '我从昨晚开始右下腹疼痛，还有一点恶心')
    await user.click(screen.getByRole('button', { name: '发送主诉' }))

    await waitFor(() => expect(service.transcribePatientSpeech).toHaveBeenCalledWith(
      CASE_ID,
      expect.objectContaining({ language: 'zh-CN', durationMs: 1_200 }),
    ))
    expect(service.savePatientIntake).toHaveBeenCalledWith(CASE_ID, {
      chiefComplaint: '我从昨晚开始右下腹疼痛，还有一点恶心',
      source: 'voice',
      transcriptionId: TRANSCRIPTION_ID,
    })
  })

  it('appends every later voice transcription without overwriting earlier speech', async () => {
    const user = userEvent.setup()
    const service = renderComplaint()
    const transcribe = vi.mocked(service.transcribePatientSpeech)
    transcribe
      .mockResolvedValueOnce({
        transcriptionId: '123e4567-e89b-42d3-a456-426614174010',
        text: '我头晕',
        language: 'zh-CN',
        durationMs: 900,
        status: 'completed',
      })
      .mockResolvedValueOnce({
        transcriptionId: '123e4567-e89b-42d3-a456-426614174011',
        text: '肚子疼，有点恶心',
        language: 'zh-CN',
        durationMs: 1_100,
        status: 'completed',
      })
    const input = await screen.findByLabelText('主诉文字')

    await act(async () => {
      voiceHarness.complete?.({
        audio: new Blob(['voice-one'], { type: 'audio/webm' }),
        durationMs: 900,
      })
    })
    await waitFor(() => expect(input).toHaveValue('我头晕'))

    await act(async () => {
      voiceHarness.complete?.({
        audio: new Blob(['voice-two'], { type: 'audio/webm' }),
        durationMs: 1_100,
      })
    })
    await waitFor(() => expect(input).toHaveValue('我头晕，肚子疼，有点恶心'))

    await user.click(screen.getByRole('button', { name: '发送主诉' }))
    await waitFor(() => expect(service.savePatientIntake).toHaveBeenCalledWith(CASE_ID, {
      chiefComplaint: '我头晕，肚子疼，有点恶心',
      source: 'voice',
      transcriptionId: '123e4567-e89b-42d3-a456-426614174011',
    }))
  })

  it('appends new speech after a previously saved complaint when the patient returns to edit', async () => {
    const user = userEvent.setup()
    renderComplaint(undefined, {
      ...EMPTY_RECORD,
      chiefComplaint: '我已经头晕两天了',
      revision: 1,
    })
    const input = await screen.findByLabelText('主诉文字')
    expect(input).toHaveValue('我已经头晕两天了')
    await user.click(screen.getByRole('button', { name: '语音输入' }))

    await act(async () => {
      voiceHarness.complete?.({
        audio: new Blob(['later-voice'], { type: 'audio/webm' }),
        durationMs: 1_200,
      })
    })

    await waitFor(() => expect(input).toHaveValue(
      '我已经头晕两天了，我从昨晚开始右下腹疼痛',
    ))
  })

  it('appends to the latest manual edit when transcription finishes later', async () => {
    const service = renderComplaint()
    let resolveTranscription: ((value: ApiSpeechTranscription) => void) | undefined
    vi.mocked(service.transcribePatientSpeech).mockImplementationOnce(
      () => new Promise<ApiSpeechTranscription>((resolve) => {
        resolveTranscription = resolve
      }),
    )
    const input = await screen.findByLabelText('主诉文字')

    await act(async () => {
      voiceHarness.complete?.({
        audio: new Blob(['pending-voice'], { type: 'audio/webm' }),
        durationMs: 1_000,
      })
    })
    fireEvent.change(input, { target: { value: '我先手工补充了头晕' } })
    await act(async () => {
      resolveTranscription?.({
        transcriptionId: '123e4567-e89b-42d3-a456-426614174012',
        text: '肚子也有点疼',
        language: 'zh-CN',
        durationMs: 1_000,
        status: 'completed',
      })
      await Promise.resolve()
    })

    expect(input).toHaveValue('我先手工补充了头晕，肚子也有点疼')
  })

  it('keeps the complete appended text and blocks saving when voice pushes it over 500 characters', async () => {
    const service = renderComplaint()
    vi.mocked(service.transcribePatientSpeech).mockResolvedValueOnce({
      transcriptionId: '123e4567-e89b-42d3-a456-426614174013',
      text: '继续补充十个字症状',
      language: 'zh-CN',
      durationMs: 1_000,
      status: 'completed',
    })
    const input = await screen.findByLabelText('主诉文字')
    const existing = '症'.repeat(495)
    fireEvent.change(input, { target: { value: existing } })

    await act(async () => {
      voiceHarness.complete?.({
        audio: new Blob(['long-voice'], { type: 'audio/webm' }),
        durationMs: 1_000,
      })
    })

    const expected = `${existing}，继续补充十个字症状`
    await waitFor(() => expect(input).toHaveValue(expected))
    expect(screen.getByText('转写文字超过 500 字，请精简后再发送。')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '发送主诉' })).toBeDisabled()
    expect(service.savePatientIntake).not.toHaveBeenCalled()
  })
})

describe('appendVoiceTranscript', () => {
  it.each([
    ['', '  我头晕  ', '我头晕'],
    ['我头晕', '肚子疼', '我头晕，肚子疼'],
    ['我头晕。', '肚子疼', '我头晕。肚子疼'],
    ['我头晕\n', '肚子疼', '我头晕\n肚子疼'],
    ['我头晕', '，还有点恶心', '我头晕，还有点恶心'],
    ['我头晕', '   ', '我头晕'],
  ])('appends %j after %j without losing existing text', (current, next, expected) => {
    expect(appendVoiceTranscript(current, next)).toBe(expected)
  })
})
