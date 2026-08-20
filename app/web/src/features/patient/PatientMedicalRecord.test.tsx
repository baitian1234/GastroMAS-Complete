import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ApiCriticalAssessment, ApiPatientMedicalRecord } from '../../api/contracts'
import { ApiProblemError } from '../../api/problem'
import { ServiceProvider } from '../../app/providers'
import { LocalCaseRepository } from '../../test/fixtures/localCaseRepository'
import { MockTriageService } from '../../test/fixtures/MockTriageService'
import { PatientMedicalRecord } from './PatientMedicalRecord'

const CASE_ID = '123e4567-e89b-42d3-a456-426614174000'

const RECORD: ApiPatientMedicalRecord = {
  caseId: CASE_ID,
  patientName: '林女士',
  age: 35,
  sex: '女',
  chiefComplaint: '右下腹疼痛一晚，伴轻微恶心',
  presentIllness: '右下腹疼痛一晚，伴轻微恶心\n【持续时间】昨晚开始',
  revision: 1,
  updatedAt: '2026-08-16T08:00:00Z',
}

const SUFFICIENT: ApiCriticalAssessment = {
  caseId: CASE_ID,
  mode: 'stub',
  sufficient: true,
  missingDimensions: [],
  followUpPrompts: [],
  confidence: 0.91,
  agentVersion: 'critical-stub-v1',
  assessedAt: '2026-08-16T08:01:00Z',
  round: 1,
  maxRounds: 5,
  notice: null,
}

describe('PatientMedicalRecord', () => {
  beforeEach(() => window.localStorage.clear())

  it('shows the complete record and submits a sufficient case into diagnosis', async () => {
    const user = userEvent.setup()
    const service = Object.assign(
      new MockTriageService(new LocalCaseRepository(window.localStorage), { delayMs: 0 }),
      {
        getPatientMedicalRecord: vi.fn(async () => RECORD),
        getLatestCriticalAssessment: vi.fn(async () => SUFFICIENT),
        assessCriticalCase: vi.fn(async () => SUFFICIENT),
        submitTriage: vi.fn(async () => ({
          id: CASE_ID,
          status: 'analyzing' as const,
          analysisStatus: 'queued' as const,
          urgency: 'routine' as const,
          department: null,
          action: null,
          preparation: [],
          safetyNotice: '',
          job: null,
          updatedAt: '2026-08-16T08:02:00Z',
          revision: 2,
        })),
      },
    )
    render(
      <ServiceProvider service={service}>
        <MemoryRouter initialEntries={[`/patient/cases/${CASE_ID}/record`]}>
          <Routes>
            <Route path="/patient/cases/:caseId/record" element={<PatientMedicalRecord />} />
            <Route path="/patient/result/:caseId" element={<p>诊断结果处理中</p>} />
          </Routes>
        </MemoryRouter>
      </ServiceProvider>,
    )

    expect(await screen.findByRole('heading', { name: '电子病例' })).toBeInTheDocument()
    expect(screen.getByText('林女士')).toBeInTheDocument()
    expect(screen.getByText('35 岁')).toBeInTheDocument()
    expect(screen.getByText('女')).toBeInTheDocument()
    expect(screen.getByText('右下腹疼痛一晚，伴轻微恶心')).toBeInTheDocument()
    expect(screen.getByText(/【持续时间】昨晚开始/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '修改主诉' })).toHaveAttribute(
      'href',
      `/patient/complaint/${CASE_ID}`,
    )
    expect(screen.getByRole('button', { name: '提交进入诊断' })).toBeEnabled()
    await user.click(screen.getByRole('button', { name: '提交进入诊断' }))
    expect(await screen.findByText('诊断结果处理中')).toBeInTheDocument()
    expect(service.submitTriage).toHaveBeenCalledWith(CASE_ID)
    expect(screen.queryByRole('link', { name: '继续完整导诊' })).not.toBeInTheDocument()
    expect(screen.queryByText(/完整导诊|问卷|后续分析流程/)).not.toBeInTheDocument()
  })

  it('blocks submission and links back to follow-up when the assessment is insufficient', async () => {
    const insufficient: ApiCriticalAssessment = {
      ...SUFFICIENT,
      sufficient: false,
      missingDimensions: [{ dimension: 'duration', reason: '缺少持续时间' }],
      followUpPrompts: [{
        id: 'duration',
        dimension: 'duration',
        promptText: '这种不舒服持续多久了？',
        expects: 'free_text',
        options: [],
      }],
    }
    const service = Object.assign(
      new MockTriageService(new LocalCaseRepository(window.localStorage), { delayMs: 0 }),
      {
        getPatientMedicalRecord: vi.fn(async () => RECORD),
        getLatestCriticalAssessment: vi.fn(async () => insufficient),
        assessCriticalCase: vi.fn(async () => insufficient),
      },
    )
    render(
      <ServiceProvider service={service}>
        <MemoryRouter initialEntries={[`/patient/cases/${CASE_ID}/record`]}>
          <Routes>
            <Route path="/patient/cases/:caseId/record" element={<PatientMedicalRecord />} />
            <Route path="/patient/cases/:caseId/clarify" element={<p>继续补问页面</p>} />
          </Routes>
        </MemoryRouter>
      </ServiceProvider>,
    )

    expect(await screen.findByText('当前信息尚未通过充分性核查，请先回答病例助手的补充问题。')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '提交进入诊断' })).toBeDisabled()
    expect(screen.getByRole('link', { name: '继续完善主诉' })).toHaveAttribute(
      'href',
      `/patient/cases/${CASE_ID}/clarify`,
    )
  })

  it('shows the disabled-mode notice while allowing manual submission', async () => {
    const disabledAssessment: ApiCriticalAssessment = {
      ...SUFFICIENT,
      mode: 'disabled',
      agentVersion: 'gastromas-critical-disabled',
      notice: '未启用信息充分性核查，当前信息可能不足以支撑准确诊断，建议尽量描述详细。',
    }
    const service = Object.assign(
      new MockTriageService(new LocalCaseRepository(window.localStorage), { delayMs: 0 }),
      {
        getPatientMedicalRecord: vi.fn(async () => RECORD),
        getLatestCriticalAssessment: vi.fn(async () => disabledAssessment),
        assessCriticalCase: vi.fn(async () => disabledAssessment),
      },
    )
    render(
      <ServiceProvider service={service}>
        <MemoryRouter initialEntries={[`/patient/cases/${CASE_ID}/record`]}>
          <Routes>
            <Route path="/patient/cases/:caseId/record" element={<PatientMedicalRecord />} />
          </Routes>
        </MemoryRouter>
      </ServiceProvider>,
    )

    expect(await screen.findByText(disabledAssessment.notice!)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '提交进入诊断' })).toBeEnabled()
  })

  it('sends an empty legacy case to complaint entry instead of a questionnaire', async () => {
    const service = Object.assign(
      new MockTriageService(new LocalCaseRepository(window.localStorage), { delayMs: 0 }),
      {
        getPatientMedicalRecord: vi.fn(async () => {
          throw new ApiProblemError(404, {
            code: 'RESOURCE_NOT_FOUND',
            message: 'raw backend text',
            retryable: false,
            requestId: 'missing-record',
          })
        }),
        getLatestCriticalAssessment: vi.fn(async () => null),
        assessCriticalCase: vi.fn(async () => SUFFICIENT),
      },
    )
    render(
      <ServiceProvider service={service}>
        <MemoryRouter initialEntries={[`/patient/cases/${CASE_ID}/record`]}>
          <Routes>
            <Route path="/patient/cases/:caseId/record" element={<PatientMedicalRecord />} />
            <Route path="/patient/complaint/:caseId" element={<p>主诉录入页面</p>} />
          </Routes>
        </MemoryRouter>
      </ServiceProvider>,
    )

    expect(await screen.findByText('该病例还没有主诉内容，请先录入主诉。')).toBeInTheDocument()
    expect(screen.queryByText('raw backend text')).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: '录入主诉' })).toHaveAttribute(
      'href',
      `/patient/complaint/${CASE_ID}`,
    )
    expect(screen.queryByText(/问卷|继续完整导诊/)).not.toBeInTheDocument()
  })
})
