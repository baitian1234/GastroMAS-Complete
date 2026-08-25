import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiProblemError } from '../../api/problem'
import { ServiceProvider } from '../../app/providers'
import { LocalCaseRepository } from '../../test/fixtures/localCaseRepository'
import { MockTriageService } from '../../test/fixtures/MockTriageService'
import { PatientWelcome } from './PatientWelcome'

function renderWelcome(configure: (service: MockTriageService) => void) {
  const service = new MockTriageService(
    new LocalCaseRepository(window.localStorage),
    { delayMs: 0 },
  )
  configure(service)
  render(
    <ServiceProvider service={service}>
      <MemoryRouter initialEntries={['/patient']}>
        <Routes>
          <Route path="/patient" element={<PatientWelcome />} />
          <Route path="/patient/complaint/:caseId" element={<p>语音主诉页面</p>} />
          <Route path="/patient/cases/:caseId/record" element={<p>电子病例页面</p>} />
          <Route path="/patient/result/:caseId" element={<p>诊断结果页面</p>} />
        </Routes>
      </MemoryRouter>
    </ServiceProvider>,
  )
}

describe('PatientWelcome', () => {
  beforeEach(() => window.localStorage.clear())

  it('uses neutral loading copy while checking the patient session', () => {
    renderWelcome((service) => {
      Object.assign(service, {
        getPatientProfile: vi.fn(() => new Promise(() => undefined)),
      })
    })

    expect(screen.getByRole('status')).toHaveTextContent('正在加载…')
    expect(screen.queryByText(/恢复患者账号/)).not.toBeInTheDocument()
  })

  it('keeps the create action loading until the real case is ready', async () => {
    let resolveCreate: ((value: string) => void) | undefined
    renderWelcome((service) => {
      vi.spyOn(service, 'createSession').mockReturnValue(new Promise((resolve) => {
        resolveCreate = resolve
      }))
    })

    fireEvent.click(screen.getByRole('button', { name: '新建电子病例' }))
    expect(screen.getByRole('button', { name: '正在创建病例…' })).toBeDisabled()

    resolveCreate?.('real-case-id')
    expect(await screen.findByText('语音主诉页面')).toBeInTheDocument()
  })

  it('never renders a raw create error and includes the safe request id', async () => {
    renderWelcome((service) => {
      vi.spyOn(service, 'createSession').mockRejectedValue(new ApiProblemError(503, {
        code: 'DATABASE_UNAVAILABLE',
        message: 'secret database host and token',
        retryable: true,
        requestId: 'req-create-patient',
      }))
    })

    fireEvent.click(screen.getByRole('button', { name: '新建电子病例' }))

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('数据服务暂时不可用，请稍后重试。')
    expect(alert).toHaveTextContent('req-create-patient')
    expect(screen.queryByText(/secret database host and token/)).not.toBeInTheDocument()
  })

  it('asks an authenticated patient to complete demographics before creating a voice case', async () => {
    const createOwnedSession = vi.fn(async () => 'must-not-create')
    renderWelcome((service) => {
      Object.assign(service, {
        getPatientProfile: vi.fn(async () => ({
          accountId: '123e4567-e89b-42d3-a456-426614174000',
          username: 'patient-lin',
          displayName: '林女士',
          phone: '13800000000',
          birthDate: null,
          sex: '未知' as const,
          emergencyContactName: null,
          emergencyContactPhone: null,
        })),
        listPatientCases: vi.fn(async () => []),
        createOwnedSession,
        updatePatientProfile: vi.fn(),
        changePatientPassword: vi.fn(),
      })
    })

    fireEvent.click(await screen.findByRole('button', { name: '新建电子病例' }))

    expect(await screen.findByRole('dialog', { name: '个人资料与安全' })).toBeInTheDocument()
    expect(screen.getByText('请先完善姓名、出生日期和性别后再继续。')).toBeInTheDocument()
    expect(createOwnedSession).not.toHaveBeenCalled()
  })

  it('opens a saved voice case as an electronic record instead of a questionnaire', async () => {
    renderWelcome((service) => {
      Object.assign(service, {
        getPatientProfile: vi.fn(async () => ({
          accountId: '123e4567-e89b-42d3-a456-426614174000',
          username: 'patient-lin',
          displayName: '林女士',
          phone: '13800000000',
          birthDate: '1990-01-01',
          sex: '女' as const,
          emergencyContactName: null,
          emergencyContactPhone: null,
        })),
        listPatientCases: vi.fn(async () => [{
          id: '123e4567-e89b-42d3-a456-426614174001',
          status: 'draft' as const,
          analysisStatus: 'not_started' as const,
          urgency: 'routine' as const,
          department: null,
          action: null,
          preparation: [],
          safetyNotice: '',
          job: null,
          updatedAt: '2026-08-16T08:00:00Z',
          revision: 1,
        }]),
        updatePatientProfile: vi.fn(),
        changePatientPassword: vi.fn(),
      })
    })

    const history = await screen.findByRole('region', { name: '历史病例' })
    fireEvent.click(within(history).getByRole('button'))

    expect(await screen.findByText('电子病例页面')).toBeInTheDocument()
    expect(screen.queryByText(/问卷|继续导诊/)).not.toBeInTheDocument()
  })

  it('opens a submitted or analyzed history item on the result page', async () => {
    renderWelcome((service) => {
      Object.assign(service, {
        getPatientProfile: vi.fn(async () => ({
          accountId: '123e4567-e89b-42d3-a456-426614174000',
          username: 'patient-lin',
          displayName: '林女士',
          phone: '13800000000',
          birthDate: '1990-01-01',
          sex: '女' as const,
          emergencyContactName: null,
          emergencyContactPhone: null,
        })),
        listPatientCases: vi.fn(async () => [{
          id: '123e4567-e89b-42d3-a456-426614174020',
          status: 'waiting' as const,
          analysisStatus: 'succeeded' as const,
          urgency: 'routine' as const,
          department: '消化内科',
          action: '建议门诊复核',
          preparation: [],
          safetyNotice: '',
          job: null,
          updatedAt: '2026-08-20T08:00:00Z',
          revision: 3,
        }]),
        updatePatientProfile: vi.fn(),
        changePatientPassword: vi.fn(),
      })
    })

    const history = await screen.findByRole('region', { name: '历史病例' })
    fireEvent.click(within(history).getByRole('button'))

    expect(await screen.findByText('诊断结果页面')).toBeInTheDocument()
  })
})
