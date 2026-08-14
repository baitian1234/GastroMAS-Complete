import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { Link, MemoryRouter, Route, Routes } from 'react-router-dom'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiProblemError } from '../../api/problem'
import { ServiceProvider } from '../../app/providers'
import { makeSyntheticCase } from '../../test/fixtures/scenarios'
import { toDoctorView } from '../../domain/triage/projections'
import { LocalCaseRepository } from '../../test/fixtures/localCaseRepository'
import { MockTriageService } from '../../test/fixtures/MockTriageService'
import { DoctorShell } from './DoctorShell'

describe('DoctorShell', () => {
  beforeEach(() => localStorage.clear())

  it('does not present an unfinished patient draft as a completed assessment', async () => {
    const service = new MockTriageService(new LocalCaseRepository(localStorage), { delayMs: 0 })
    await service.loadScenario('analysis-retry')
    render(
      <ServiceProvider service={service}>
        <MemoryRouter initialEntries={['/doctor/cases/case-analysis-retry']}>
          <Routes><Route path="/doctor/cases/:caseId" element={<DoctorShell />} /></Routes>
        </MemoryRouter>
      </ServiceProvider>,
    )

    expect(await screen.findByRole('heading', { name: '该病例尚未进入医生队列' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: '继续患者导诊' })).not.toBeInTheDocument()
    expect(screen.queryByText('接诊结论')).not.toBeInTheDocument()
  })

  it('shows access-code login after a real queue request returns 401', async () => {
    const user = userEvent.setup()
    const service = new MockTriageService(new LocalCaseRepository(localStorage), { delayMs: 0 })
    const list = vi.spyOn(service, 'listDoctorCases')
      .mockRejectedValueOnce(new ApiProblemError(401, {
        code: 'AUTHENTICATION_REQUIRED',
        message: 'raw session details',
        retryable: false,
        requestId: 'doctor-auth-1',
      }))
      .mockResolvedValueOnce([])
    const login = vi.spyOn(service, 'loginDoctor')

    render(
      <ServiceProvider service={service}>
        <MemoryRouter initialEntries={['/doctor']}>
          <Routes><Route path="/doctor" element={<DoctorShell />} /></Routes>
        </MemoryRouter>
      </ServiceProvider>,
    )

    expect(await screen.findByRole('heading', { name: '进入消化诊疗工作台' })).toBeInTheDocument()
    await user.type(screen.getByLabelText('医生访问码'), 'doctor-code')
    await user.click(screen.getByRole('button', { name: '进入工作台' }))

    expect(login).toHaveBeenCalledWith('doctor-code')
    expect(await screen.findByRole('heading', { name: '当前没有待接诊病例' })).toBeInTheDocument()
    expect(list).toHaveBeenCalledTimes(2)
  })

  it('offers a safe reload when starting a case hits a 409 version conflict', async () => {
    const user = userEvent.setup()
    const service = new MockTriageService(new LocalCaseRepository(localStorage), { delayMs: 0 })
    await service.loadScenario('bleeding-risk')
    vi.spyOn(service, 'startConsultation').mockRejectedValueOnce(new ApiProblemError(409, {
      code: 'VERSION_CONFLICT',
      message: 'raw revision values',
      retryable: false,
      requestId: 'doctor-conflict-1',
    }))
    const detail = vi.spyOn(service, 'getDoctorCase')

    render(
      <ServiceProvider service={service}>
        <MemoryRouter initialEntries={['/doctor/cases/case-bleeding-risk']}>
          <Routes><Route path="/doctor/cases/:caseId" element={<DoctorShell />} /></Routes>
        </MemoryRouter>
      </ServiceProvider>,
    )

    await user.click(await screen.findByRole('button', { name: '接诊并记录' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('病例已被更新')
    expect(screen.getByRole('alert')).toHaveTextContent('doctor-conflict-1')
    expect(screen.queryByText(/raw revision/)).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '重新加载病例' }))
    expect(detail.mock.calls.length).toBeGreaterThanOrEqual(2)
  })

  it('keeps case B selected when case A unmount save resolves after B loads', async () => {
    const user = userEvent.setup()
    const repository = new LocalCaseRepository(localStorage)
    const caseA = makeSyntheticCase('bleeding-risk')
    const caseB = makeSyntheticCase('routine-digestive')
    caseA.status = 'in_consultation'
    caseB.status = 'in_consultation'
    repository.write({
      version: 1,
      scenarioId: 'bleeding-risk',
      cases: [caseA, caseB],
      attemptCount: 0,
      nextSessionNumber: 1,
    })
    const service = new MockTriageService(repository, { delayMs: 0 })
    let resolveCaseASave!: (value: ReturnType<typeof toDoctorView>) => void
    const caseASave = new Promise<ReturnType<typeof toDoctorView>>((resolve) => {
      resolveCaseASave = resolve
    })
    const save = vi.spyOn(service, 'saveConsultation').mockImplementation(async (caseId) => {
      if (caseId === caseA.id) return await caseASave
      return toDoctorView(caseB)
    })

    render(
      <ServiceProvider service={service}>
        <MemoryRouter initialEntries={[`/doctor/cases/${caseA.id}`]}>
          <Routes><Route path="/doctor/cases/:caseId" element={<DoctorShell />} /></Routes>
        </MemoryRouter>
      </ServiceProvider>,
    )

    expect(await screen.findByRole('heading', { name: caseA.chiefComplaint })).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('接诊记录'), { target: { value: '病例 A 离开前记录' } })
    await user.click(screen.getByRole('button', { name: new RegExp(caseB.chiefComplaint) }))

    expect(await screen.findByRole('heading', { name: caseB.chiefComplaint })).toBeInTheDocument()
    await waitFor(() => expect(save).toHaveBeenCalledWith(
      caseA.id,
      expect.objectContaining({ doctorNotes: '病例 A 离开前记录' }),
    ))

    await act(async () => {
      resolveCaseASave(toDoctorView({
        ...caseA,
        consultation: { ...caseA.consultation, doctorNotes: '病例 A 离开前记录' },
      }))
      await Promise.resolve()
    })

    expect(screen.getByRole('heading', { name: caseB.chiefComplaint })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: caseA.chiefComplaint })).not.toBeInTheDocument()
  })

  it('does not let a late case A save failure cover the selected case B', async () => {
    const user = userEvent.setup()
    const repository = new LocalCaseRepository(localStorage)
    const caseA = makeSyntheticCase('bleeding-risk')
    const caseB = makeSyntheticCase('routine-digestive')
    caseA.status = 'in_consultation'
    caseB.status = 'in_consultation'
    repository.write({
      version: 1,
      scenarioId: 'bleeding-risk',
      cases: [caseA, caseB],
      attemptCount: 0,
      nextSessionNumber: 1,
    })
    const service = new MockTriageService(repository, { delayMs: 0 })
    let rejectCaseASave!: (reason: unknown) => void
    const caseASave = new Promise<never>((_resolve, reject) => { rejectCaseASave = reject })
    const save = vi.spyOn(service, 'saveConsultation').mockImplementation(async (caseId) => {
      if (caseId === caseA.id) return await caseASave
      return toDoctorView(caseB)
    })

    render(
      <ServiceProvider service={service}>
        <MemoryRouter initialEntries={[`/doctor/cases/${caseA.id}`]}>
          <Routes><Route path="/doctor/cases/:caseId" element={<DoctorShell />} /></Routes>
        </MemoryRouter>
      </ServiceProvider>,
    )

    expect(await screen.findByRole('heading', { name: caseA.chiefComplaint })).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('接诊记录'), { target: { value: '病例 A 未保存记录' } })
    await user.click(screen.getByRole('button', { name: new RegExp(caseB.chiefComplaint) }))
    expect(await screen.findByRole('heading', { name: caseB.chiefComplaint })).toBeInTheDocument()
    await waitFor(() => expect(save).toHaveBeenCalledWith(
      caseA.id,
      expect.objectContaining({ doctorNotes: '病例 A 未保存记录' }),
    ))

    await act(async () => {
      rejectCaseASave(new ApiProblemError(409, {
        code: 'VERSION_CONFLICT',
        message: 'raw stale A revision',
        retryable: false,
        requestId: 'late-case-a-failure',
      }))
      await Promise.resolve()
    })

    expect(screen.getByRole('heading', { name: caseB.chiefComplaint })).toBeInTheDocument()
    expect(screen.queryByText(/病例已被更新/)).not.toBeInTheDocument()
    expect(screen.queryByText(/late-case-a-failure/)).not.toBeInTheDocument()
  })

  it('does not let an older case A reload start after case B was selected', async () => {
    const user = userEvent.setup()
    const repository = new LocalCaseRepository(localStorage)
    const caseA = makeSyntheticCase('bleeding-risk')
    const caseB = makeSyntheticCase('routine-digestive')
    caseB.status = 'in_consultation'
    repository.write({
      version: 1,
      scenarioId: 'bleeding-risk',
      cases: [caseA, caseB],
      attemptCount: 0,
      nextSessionNumber: 1,
    })
    const service = new MockTriageService(repository, { delayMs: 0 })
    vi.spyOn(service, 'startConsultation').mockRejectedValueOnce(new ApiProblemError(409, {
      code: 'VERSION_CONFLICT',
      message: 'raw initial conflict',
      retryable: false,
      requestId: 'reload-case-a',
    }))
    let resolveReloadA!: (value: ReturnType<typeof toDoctorView>) => void
    const reloadA = new Promise<ReturnType<typeof toDoctorView>>((resolve) => {
      resolveReloadA = resolve
    })
    const realGetDoctorCase = service.getDoctorCase.bind(service)
    let caseAReads = 0
    const getDoctorCase = vi.spyOn(service, 'getDoctorCase').mockImplementation(async (caseId) => {
      if (caseId !== caseA.id) return await realGetDoctorCase(caseId)
      caseAReads += 1
      if (caseAReads === 2) return await reloadA
      return await realGetDoctorCase(caseId)
    })

    render(
      <ServiceProvider service={service}>
        <MemoryRouter initialEntries={[`/doctor/cases/${caseA.id}`]}>
          <Link to={`/doctor/cases/${caseB.id}`}>直接打开病例 B</Link>
          <Routes><Route path="/doctor/cases/:caseId" element={<DoctorShell />} /></Routes>
        </MemoryRouter>
      </ServiceProvider>,
    )

    await user.click(await screen.findByRole('button', { name: '接诊并记录' }))
    await user.click(await screen.findByRole('button', { name: '重新加载病例' }))
    await waitFor(() => expect(caseAReads).toBe(2))
    await user.click(screen.getByRole('link', { name: '直接打开病例 B' }))
    expect(await screen.findByRole('heading', { name: caseB.chiefComplaint })).toBeInTheDocument()

    await act(async () => {
      resolveReloadA(toDoctorView(caseA))
      await Promise.resolve()
      await Promise.resolve()
      await Promise.resolve()
    })

    expect(getDoctorCase).toHaveBeenCalled()
    expect(caseAReads).toBe(2)
    expect(screen.getByRole('heading', { name: caseB.chiefComplaint })).toBeInTheDocument()
  })

  it('keeps the doctor logged out when an earlier queue load returns late', async () => {
    const user = userEvent.setup()
    const repository = new LocalCaseRepository(localStorage)
    const caseA = makeSyntheticCase('bleeding-risk')
    const caseB = makeSyntheticCase('routine-digestive')
    repository.write({
      version: 1,
      scenarioId: 'bleeding-risk',
      cases: [caseA, caseB],
      attemptCount: 0,
      nextSessionNumber: 1,
    })
    const service = new MockTriageService(repository, { delayMs: 0 })
    const realListDoctorCases = service.listDoctorCases.bind(service)
    let resolveLateQueue!: (value: Awaited<ReturnType<typeof realListDoctorCases>>) => void
    const lateQueue = new Promise<Awaited<ReturnType<typeof realListDoctorCases>>>((resolve) => {
      resolveLateQueue = resolve
    })
    let holdQueueLoads = false
    let markLateQueueStarted!: () => void
    const lateQueueStarted = new Promise<void>((resolve) => {
      markLateQueueStarted = resolve
    })
    vi.spyOn(service, 'listDoctorCases').mockImplementation(async (filters) => {
      if (holdQueueLoads) {
        markLateQueueStarted()
        return await lateQueue
      }
      return await realListDoctorCases(filters)
    })

    render(
      <ServiceProvider service={service}>
        <MemoryRouter initialEntries={[`/doctor/cases/${caseA.id}`]}>
          <Routes>
            <Route path="/doctor" element={<DoctorShell />} />
            <Route path="/doctor/cases/:caseId" element={<DoctorShell />} />
          </Routes>
        </MemoryRouter>
      </ServiceProvider>,
    )

    expect(await screen.findByRole('button', { name: '接诊并记录' })).toBeInTheDocument()
    holdQueueLoads = true
    await user.click(screen.getByRole('button', { name: '优先处理' }))
    await lateQueueStarted
    await user.click(screen.getByRole('button', { name: '退出' }))
    expect(await screen.findByRole('heading', { name: '进入消化诊疗工作台' })).toBeInTheDocument()

    await act(async () => {
      holdQueueLoads = false
      resolveLateQueue(await realListDoctorCases({ urgency: 'priority' }))
      await new Promise((resolve) => setTimeout(resolve, 0))
    })

    expect(screen.getByRole('heading', { name: '进入消化诊疗工作台' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '退出' })).not.toBeInTheDocument()
  })

  it('never renders case A after the selected case B detail request fails', async () => {
    const user = userEvent.setup()
    const repository = new LocalCaseRepository(localStorage)
    const caseA = makeSyntheticCase('bleeding-risk')
    const caseB = makeSyntheticCase('routine-digestive')
    caseA.status = 'in_consultation'
    caseB.status = 'in_consultation'
    repository.write({
      version: 1,
      scenarioId: 'bleeding-risk',
      cases: [caseA, caseB],
      attemptCount: 0,
      nextSessionNumber: 1,
    })
    const service = new MockTriageService(repository, { delayMs: 0 })
    const realGetDoctorCase = service.getDoctorCase.bind(service)
    vi.spyOn(service, 'getDoctorCase').mockImplementation(async (caseId) => {
      if (caseId === caseB.id) {
        throw new ApiProblemError(503, {
          code: 'WORKER_UNAVAILABLE',
          message: 'raw case B detail failure',
          retryable: true,
          requestId: 'case-b-detail-failure',
        })
      }
      return await realGetDoctorCase(caseId)
    })

    render(
      <ServiceProvider service={service}>
        <MemoryRouter initialEntries={[`/doctor/cases/${caseA.id}`]}>
          <Routes><Route path="/doctor/cases/:caseId" element={<DoctorShell />} /></Routes>
        </MemoryRouter>
      </ServiceProvider>,
    )

    expect(await screen.findByRole('heading', { name: caseA.chiefComplaint })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: new RegExp(caseB.chiefComplaint) }))
    await screen.findAllByText(/case-b-detail-failure/)

    expect(screen.queryByRole('heading', { name: caseA.chiefComplaint })).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: caseB.chiefComplaint })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '重新加载病例' })).toBeInTheDocument()
  })

  it('clears all doctor data and returns to login when a case mutation returns 401', async () => {
    const user = userEvent.setup()
    const service = new MockTriageService(new LocalCaseRepository(localStorage), { delayMs: 0 })
    await service.loadScenario('bleeding-risk')
    vi.spyOn(service, 'startConsultation').mockRejectedValueOnce(new ApiProblemError(401, {
      code: 'AUTHENTICATION_REQUIRED',
      message: 'raw expired doctor bearer',
      retryable: false,
      requestId: 'doctor-start-expired',
    }))

    render(
      <ServiceProvider service={service}>
        <MemoryRouter initialEntries={['/doctor/cases/case-bleeding-risk']}>
          <Routes>
            <Route path="/doctor" element={<DoctorShell />} />
            <Route path="/doctor/cases/:caseId" element={<DoctorShell />} />
          </Routes>
        </MemoryRouter>
      </ServiceProvider>,
    )

    await user.click(await screen.findByRole('button', { name: '接诊并记录' }))

    expect(await screen.findByRole('heading', { name: '进入消化诊疗工作台' })).toBeInTheDocument()
    expect(screen.queryByText(/黑便 2 天/)).not.toBeInTheDocument()
    expect(screen.queryByText(/doctor-start-expired/)).not.toBeInTheDocument()
  })

  it('returns to login when feedback discovers an expired doctor session', async () => {
    const user = userEvent.setup()
    const service = new MockTriageService(new LocalCaseRepository(localStorage), { delayMs: 0 })
    await service.loadScenario('bleeding-risk')
    vi.spyOn(service, 'submitFeedback').mockRejectedValueOnce(new ApiProblemError(401, {
      code: 'AUTHENTICATION_REQUIRED',
      message: 'raw expired feedback bearer',
      retryable: false,
      requestId: 'doctor-feedback-expired',
    }))

    render(
      <ServiceProvider service={service}>
        <MemoryRouter initialEntries={['/doctor/cases/case-bleeding-risk']}>
          <Routes>
            <Route path="/doctor" element={<DoctorShell />} />
            <Route path="/doctor/cases/:caseId" element={<DoctorShell />} />
          </Routes>
        </MemoryRouter>
      </ServiceProvider>,
    )

    expect(await screen.findByRole('heading', { name: '黑便 2 天，伴头晕乏力' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '反馈问题' }))
    await user.type(screen.getByLabelText('反馈内容'), '此病例的分析需要重新核对')
    await user.click(screen.getByRole('button', { name: '提交反馈' }))

    expect(await screen.findByRole('heading', { name: '进入消化诊疗工作台' })).toBeInTheDocument()
    expect(screen.queryByText(/黑便 2 天/)).not.toBeInTheDocument()
    expect(screen.queryByText(/doctor-feedback-expired/)).not.toBeInTheDocument()
  })

  it('clears cached doctor data when logout discovers an already expired session', async () => {
    const user = userEvent.setup()
    const service = new MockTriageService(new LocalCaseRepository(localStorage), { delayMs: 0 })
    await service.loadScenario('bleeding-risk')
    vi.spyOn(service, 'logoutDoctor').mockRejectedValueOnce(new ApiProblemError(401, {
      code: 'AUTHENTICATION_REQUIRED',
      message: 'raw expired logout session',
      retryable: false,
      requestId: 'doctor-logout-expired',
    }))

    render(
      <ServiceProvider service={service}>
        <MemoryRouter initialEntries={['/doctor/cases/case-bleeding-risk']}>
          <Routes>
            <Route path="/doctor" element={<DoctorShell />} />
            <Route path="/doctor/cases/:caseId" element={<DoctorShell />} />
          </Routes>
        </MemoryRouter>
      </ServiceProvider>,
    )

    expect(await screen.findByRole('heading', { name: '黑便 2 天，伴头晕乏力' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '退出' }))

    expect(await screen.findByRole('heading', { name: '进入消化诊疗工作台' })).toBeInTheDocument()
    expect(screen.queryByText(/黑便 2 天/)).not.toBeInTheDocument()
    expect(screen.queryByText(/doctor-logout-expired/)).not.toBeInTheDocument()
  })

  it('preserves a conflicted consultation draft and can explicitly sync then save it', async () => {
    const user = userEvent.setup()
    const repository = new LocalCaseRepository(localStorage)
    const item = makeSyntheticCase('bleeding-risk')
    item.status = 'in_consultation'
    repository.write({
      version: 1,
      scenarioId: 'bleeding-risk',
      cases: [item],
      attemptCount: 0,
      nextSessionNumber: 1,
    })
    const service = new MockTriageService(repository, { delayMs: 0 })
    const realSave = service.saveConsultation.bind(service)
    const save = vi.spyOn(service, 'saveConsultation')
      .mockRejectedValueOnce(new ApiProblemError(409, {
        code: 'VERSION_CONFLICT',
        message: 'raw stale consultation revision',
        retryable: false,
        requestId: 'doctor-draft-conflict',
      }))
      .mockImplementation(realSave)
    const detail = vi.spyOn(service, 'getDoctorCase')

    render(
      <ServiceProvider service={service}>
        <MemoryRouter initialEntries={[`/doctor/cases/${item.id}`]}>
          <Routes><Route path="/doctor/cases/:caseId" element={<DoctorShell />} /></Routes>
        </MemoryRouter>
      </ServiceProvider>,
    )

    const notes = await screen.findByLabelText('接诊记录')
    fireEvent.change(notes, { target: { value: '冲突后仍必须保留的本地接诊记录' } })
    expect(await screen.findByText('病例已被更新')).toBeInTheDocument()

    expect(screen.getByDisplayValue('冲突后仍必须保留的本地接诊记录')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '保留草稿并同步最新版本' }))

    await waitFor(() => expect(save).toHaveBeenCalledTimes(2))
    expect(detail.mock.calls.length).toBeGreaterThanOrEqual(2)
    expect(screen.getByDisplayValue('冲突后仍必须保留的本地接诊记录')).toBeInTheDocument()
    expect(await screen.findByText('已自动保存')).toBeInTheDocument()
  })

  it('keeps emergency cases in the priority queue view', async () => {
    const user = userEvent.setup()
    const repository = new LocalCaseRepository(localStorage)
    const emergency = makeSyntheticCase('bleeding-risk')
    const priority = makeSyntheticCase('routine-digestive')
    const routine = makeSyntheticCase('analysis-retry')
    emergency.status = 'waiting'
    emergency.urgency = 'emergency'
    priority.status = 'waiting'
    priority.urgency = 'priority'
    routine.status = 'waiting'
    routine.urgency = 'routine'
    repository.write({
      version: 1,
      scenarioId: 'bleeding-risk',
      cases: [emergency, priority, routine],
      attemptCount: 0,
      nextSessionNumber: 1,
    })
    const service = new MockTriageService(repository, { delayMs: 0 })

    render(
      <ServiceProvider service={service}>
        <MemoryRouter initialEntries={[`/doctor/cases/${emergency.id}`]}>
          <Routes>
            <Route path="/doctor" element={<DoctorShell />} />
            <Route path="/doctor/cases/:caseId" element={<DoctorShell />} />
          </Routes>
        </MemoryRouter>
      </ServiceProvider>,
    )

    expect(await screen.findByRole('heading', { name: emergency.chiefComplaint })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '优先处理' }))

    expect(await screen.findByRole('button', { name: new RegExp(emergency.chiefComplaint) })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: new RegExp(priority.chiefComplaint) })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: new RegExp(routine.chiefComplaint) })).not.toBeInTheDocument()
  })

  it('keeps review-required cases in the waiting queue view', async () => {
    const user = userEvent.setup()
    const repository = new LocalCaseRepository(localStorage)
    const waiting = makeSyntheticCase('bleeding-risk')
    const reviewRequired = makeSyntheticCase('routine-digestive')
    waiting.status = 'waiting'
    reviewRequired.status = 'needs_clinician_review'
    repository.write({
      version: 1,
      scenarioId: 'bleeding-risk',
      cases: [waiting, reviewRequired],
      attemptCount: 0,
      nextSessionNumber: 1,
    })
    const service = new MockTriageService(repository, { delayMs: 0 })

    render(
      <ServiceProvider service={service}>
        <MemoryRouter initialEntries={[`/doctor/cases/${waiting.id}`]}>
          <Routes>
            <Route path="/doctor" element={<DoctorShell />} />
            <Route path="/doctor/cases/:caseId" element={<DoctorShell />} />
          </Routes>
        </MemoryRouter>
      </ServiceProvider>,
    )

    expect(await screen.findByRole('heading', { name: waiting.chiefComplaint })).toBeInTheDocument()
    await user.click(screen.getByRole('link', { name: /待接诊 2/ }))

    expect(await screen.findByRole('button', { name: new RegExp(waiting.chiefComplaint) })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: new RegExp(reviewRequired.chiefComplaint) })).toBeInTheDocument()
  })

})
