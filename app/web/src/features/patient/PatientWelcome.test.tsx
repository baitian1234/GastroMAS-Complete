import { fireEvent, render, screen } from '@testing-library/react'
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
          <Route path="/patient/triage/:sessionId" element={<p>真实病例问卷</p>} />
        </Routes>
      </MemoryRouter>
    </ServiceProvider>,
  )
}

describe('PatientWelcome', () => {
  beforeEach(() => window.localStorage.clear())

  it('keeps the create action loading until the real case is ready', async () => {
    let resolveCreate: ((value: string) => void) | undefined
    renderWelcome((service) => {
      vi.spyOn(service, 'createSession').mockReturnValue(new Promise((resolve) => {
        resolveCreate = resolve
      }))
    })

    fireEvent.click(screen.getByRole('button', { name: '开始导诊' }))
    expect(screen.getByRole('button', { name: '正在准备导诊…' })).toBeDisabled()

    resolveCreate?.('real-case-id')
    expect(await screen.findByText('真实病例问卷')).toBeInTheDocument()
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

    fireEvent.click(screen.getByRole('button', { name: '开始导诊' }))

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('数据服务暂时不可用，请稍后重试。')
    expect(alert).toHaveTextContent('req-create-patient')
    expect(screen.queryByText(/secret database host and token/)).not.toBeInTheDocument()
  })
})
