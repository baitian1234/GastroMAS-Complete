import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ApiPatientAnalysisJob } from '../../api/contracts'
import { ApiProblemError } from '../../api/problem'
import { ServiceProvider } from '../../app/providers'
import type { PatientCaseView } from '../../domain/triage/types'
import { LocalCaseRepository } from '../../test/fixtures/localCaseRepository'
import { MockTriageService } from '../../test/fixtures/MockTriageService'
import { PatientResult, PatientResultPage } from './PatientResult'

const readyResult: PatientCaseView = {
  id: 'case-patient-test',
  status: 'waiting',
  analysisStatus: 'succeeded',
  department: '消化内科',
  departmentCode: 'gastroenterology',
  urgency: 'priority',
  action: '建议尽快前往医院就诊',
  possibleDirections: ['消化系统炎症性疾病', '功能性胃肠病'],
  recommendedExams: ['血常规', '腹部超声'],
  management: ['请由接诊医生结合病史、查体和必要检查确认后续处理方案。'],
  preparation: ['携带已有检查结果'],
  safetyNotice: '如出现晕厥或生命体征不稳，请立即急诊处理。',
  job: null,
  updatedAt: '2026-07-12T10:00:00+08:00',
  revision: 3,
}

const queuedJob: ApiPatientAnalysisJob = {
  id: 'job-patient-test',
  status: 'queued',
  stage: 'queued',
  progress: 10,
  error: null,
  createdAt: '2026-07-12T10:00:00+08:00',
  updatedAt: '2026-07-12T10:00:00+08:00',
}

const pendingResult: PatientCaseView = {
  ...readyResult,
  status: 'analyzing',
  analysisStatus: 'running',
  department: null,
  action: null,
  possibleDirections: [],
  recommendedExams: [],
  management: [],
  preparation: [],
  safetyNotice: '',
  job: queuedJob,
}

const failedResult: PatientCaseView = {
  ...pendingResult,
  status: 'analysis_failed',
  analysisStatus: 'failed',
  job: {
    ...queuedJob,
    status: 'failed',
    stage: 'failed',
    error: 'ANALYSIS_FAILED',
  },
}

function renderPatientResult(overrides: Partial<PatientCaseView> = {}) {
  return render(
    <MemoryRouter>
      <PatientResult result={{ ...readyResult, ...overrides }} />
    </MemoryRouter>,
  )
}

function renderPatientResultPage(
  configure: (service: MockTriageService) => void,
) {
  const service = new MockTriageService(
    new LocalCaseRepository(window.localStorage),
    { delayMs: 0 },
  )
  configure(service)
  const rendered = render(
    <ServiceProvider service={service}>
      <MemoryRouter initialEntries={['/patient/result/case-patient-test']}>
        <Routes>
          <Route path="/patient/result/:caseId" element={<PatientResultPage />} />
          <Route path="/patient/triage/:sessionId" element={<p>新病例问卷</p>} />
        </Routes>
      </MemoryRouter>
    </ServiceProvider>,
  )
  return { service, ...rendered }
}

async function flushPromises() {
  await act(async () => {
    await Promise.resolve()
    await Promise.resolve()
  })
}

describe('PatientResult', () => {
  beforeEach(() => window.localStorage.clear())
  afterEach(() => vi.useRealTimers())

  it('shows bounded patient advice without doctor-only analysis', () => {
    renderPatientResult()

    expect(screen.getByRole('heading', { name: '供就医沟通参考' })).toBeInTheDocument()
    expect(screen.getByText('消化系统炎症性疾病')).toBeInTheDocument()
    expect(screen.getByText('血常规')).toBeInTheDocument()
    expect(screen.getByText('请由接诊医生结合病史、查体和必要检查确认后续处理方案。')).toBeInTheDocument()
    expect(screen.getByText(/不是确诊结论.*请勿据此自行用药/)).toBeInTheDocument()
    expect(screen.getByText('建议科室')).toBeInTheDocument()
    expect(screen.getByText('消化内科')).toBeInTheDocument()
    expect(screen.queryByText('候选诊断')).not.toBeInTheDocument()
    expect(screen.queryByText('Evidence')).not.toBeInTheDocument()
    expect(screen.queryByText('上消化道出血可能')).not.toBeInTheDocument()
    expect(screen.queryByText(/reasoning|confidence|provenance/i)).not.toBeInTheDocument()
  })

  it('shows provisional directions with a strong warning while awaiting doctor review', () => {
    renderPatientResult({ status: 'needs_clinician_review' })

    expect(screen.getByRole('heading', {
      name: 'AI 初步排查方向 · 等待医生复核',
    })).toBeInTheDocument()
    expect(screen.getByText('当前结果需要医生复核')).toBeInTheDocument()
    expect(screen.getByText(/当前信息不足或存在需要医生核对的内容/)).toBeInTheDocument()
    expect(screen.getByText(/顺序不代表可能性/)).toBeInTheDocument()
    expect(screen.getByText('可能需要排查的方向')).toBeInTheDocument()
    expect(screen.getByText('消化系统炎症性疾病')).toBeInTheDocument()
    expect(screen.getByText('建议与医生讨论的检查')).toBeInTheDocument()
    expect(screen.getByText('血常规')).toBeInTheDocument()
    expect(screen.queryByText(/reasoning|confidence|provenance/i)).not.toBeInTheDocument()
  })

  it('uses explicit emergency language and an alert role', () => {
    renderPatientResult({
      urgency: 'emergency',
      department: '急诊科',
      action: '请尽快寻求紧急医疗帮助',
    })

    expect(screen.getByRole('heading', { name: '请尽快寻求紧急医疗帮助' })).toBeInTheDocument()
    expect(screen.getByRole('alert')).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: '供就医沟通参考' })).not.toBeInTheDocument()
  })

  it.each([
    ['routine', 'inline-notice--info'],
    ['priority', 'inline-notice--warning'],
    ['emergency', 'inline-notice--danger'],
  ] as const)('maps %s urgency to its semantic notice tone', (urgency, expectedClass) => {
    const { container } = renderPatientResult({ urgency })

    expect(container.querySelector('.inline-notice')).toHaveClass(expectedClass)
  })

  it('omits nullable routing sections instead of inventing unfinished result text', () => {
    renderPatientResult({ department: null, action: null, preparation: [] })

    expect(screen.queryByText('建议科室')).not.toBeInTheDocument()
    expect(screen.queryByText('就诊前可以先准备')).not.toBeInTheDocument()
    expect(screen.queryByText(/暂无|待定|未知/)).not.toBeInTheDocument()
  })

  it('polls a real analysis job and loads the completed case', async () => {
    vi.useFakeTimers()
    const succeededJob: ApiPatientAnalysisJob = {
      ...queuedJob,
      status: 'succeeded',
      stage: 'succeeded',
      progress: 100,
    }
    renderPatientResultPage((service) => {
      vi.spyOn(service, 'getPatientCase')
        .mockResolvedValueOnce(pendingResult)
        .mockResolvedValue(readyResult)
      vi.spyOn(service, 'getAnalysisJob')
        .mockResolvedValueOnce(queuedJob)
        .mockResolvedValue(succeededJob)
    })
    await flushPromises()

    expect(screen.getByRole('heading', { name: '正在整理导诊结果' })).toBeInTheDocument()
    expect(screen.getByText(/10%/)).toBeInTheDocument()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2_000)
    })
    expect(screen.getByRole('heading', { name: '建议尽快就医' })).toBeInTheDocument()
  })

  it('keeps the completed analysis visible when assignment lookup fails', async () => {
    const getCaseAssignment = vi.fn()
    renderPatientResultPage((service) => {
      vi.spyOn(service, 'getPatientCase').mockResolvedValue(readyResult)
      Object.assign(service, {
        getCaseAssignment,
        getAppointmentOptions: vi.fn().mockResolvedValue({
          caseId: readyResult.id,
          date: '2026-08-25',
          timezone: 'Asia/Shanghai',
          department: { code: 'gastroenterology', name: '消化内科' },
          visitDirection: '消化系统炎症性疾病',
          doctors: [],
          appointment: null,
        }),
      })
    })

    expect(await screen.findByRole('heading', { name: '建议尽快就医' })).toBeInTheDocument()
    expect(screen.getByText('消化系统炎症性疾病')).toBeInTheDocument()
    expect(getCaseAssignment).not.toHaveBeenCalled()
    expect(screen.queryByText('接诊安排')).not.toBeInTheDocument()
  })

  it('keeps the analysis summary before the independent appointment area', async () => {
    renderPatientResultPage((service) => {
      vi.spyOn(service, 'getPatientCase').mockResolvedValue(readyResult)
      Object.assign(service, {
        getAppointmentOptions: vi.fn().mockResolvedValue({
          caseId: readyResult.id,
          date: '2026-08-25',
          timezone: 'Asia/Shanghai',
          department: { code: 'gastroenterology', name: '消化内科' },
          visitDirection: '消化系统炎症性疾病',
          doctors: [],
          appointment: null,
        }),
      })
    })

    const advice = await screen.findByRole('heading', { name: '供就医沟通参考' })
    const booking = await screen.findByRole('heading', { name: '今天可选择的医生' })
    expect(advice.compareDocumentPosition(booking) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(document.body.textContent).not.toMatch(/Demo|demo|演示|模拟|非医院真实号源|真实挂号|不是真实号源|不会进入真实挂号系统/)
  })

  it('aborts in-flight polling when the result page unmounts', async () => {
    let receivedSignal: AbortSignal | undefined
    const { unmount } = renderPatientResultPage((service) => {
      vi.spyOn(service, 'getPatientCase').mockResolvedValue(pendingResult)
      vi.spyOn(service, 'getAnalysisJob').mockImplementation((_jobId, signal) => {
        receivedSignal = signal
        return new Promise(() => undefined)
      })
    })
    await flushPromises()

    expect(receivedSignal?.aborted).toBe(false)
    unmount()
    expect(receivedSignal?.aborted).toBe(true)
  })

  it('offers a real retry after terminal analysis failure', async () => {
    const retryAnalysis = vi.fn().mockResolvedValue(pendingResult)
    renderPatientResultPage((service) => {
      vi.spyOn(service, 'getPatientCase')
        .mockResolvedValueOnce(failedResult)
        .mockResolvedValueOnce(pendingResult)
        .mockResolvedValue(readyResult)
      vi.spyOn(service, 'retryAnalysis').mockImplementation(retryAnalysis)
      vi.spyOn(service, 'getAnalysisJob').mockResolvedValue({
        ...queuedJob,
        status: 'succeeded',
        stage: 'succeeded',
        progress: 100,
      })
    })

    expect(await screen.findByRole('heading', { name: '分析未能完成' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '重新分析' }))

    await waitFor(() => expect(retryAnalysis).toHaveBeenCalledWith('job-patient-test'))
    expect(await screen.findByRole('heading', { name: '建议尽快就医' })).toBeInTheDocument()
  })

  it('keeps polling with a three-second cap until the ten-minute client deadline', async () => {
    vi.useFakeTimers()
    const pollTimes: number[] = []
    const getAnalysisJob = vi.fn().mockImplementation(async () => {
      pollTimes.push(Date.now())
      return queuedJob
    })
    renderPatientResultPage((service) => {
      vi.spyOn(service, 'getPatientCase').mockResolvedValue(pendingResult)
      vi.spyOn(service, 'getAnalysisJob').mockImplementation(getAnalysisJob)
    })
    await flushPromises()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(40_000)
    })

    expect(screen.getByRole('heading', { name: '正在整理导诊结果' })).toBeInTheDocument()
    expect(getAnalysisJob.mock.calls.length).toBeGreaterThan(8)
    expect(pollTimes.slice(1).every((time, index) => time - pollTimes[index] <= 3_000)).toBe(true)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(561_000)
    })

    expect(screen.getByRole('heading', { name: '分析仍在进行' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '重新检查状态' })).toBeInTheDocument()
  })

  it('shows only registered safe text for an outcome-unknown request and can reload', async () => {
    renderPatientResultPage((service) => {
      vi.spyOn(service, 'getPatientCase')
        .mockRejectedValueOnce(new ApiProblemError(504, {
          code: 'REQUEST_TIMEOUT',
          message: 'raw upstream timeout and token',
          retryable: true,
          requestId: 'req-result-unknown',
        }))
        .mockResolvedValue(readyResult)
    })

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('请求超时，请检查网络后重试。')
    expect(alert).toHaveTextContent('req-result-unknown')
    expect(screen.queryByText(/raw upstream timeout and token/)).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '重新加载状态' }))
    expect(await screen.findByRole('heading', { name: '建议尽快就医' })).toBeInTheDocument()
  })

  it('creates a fresh owned case without logging out or downgrading an authenticated patient', async () => {
    const logout = vi.fn().mockResolvedValue(undefined)
    const create = vi.fn().mockResolvedValue('must-not-create')
    const createOwned = vi.fn().mockResolvedValue('fresh-case')
    renderPatientResultPage((service) => {
      vi.spyOn(service, 'getPatientCase').mockResolvedValue(readyResult)
      vi.spyOn(service, 'logoutPatient').mockImplementation(logout)
      vi.spyOn(service, 'createSession').mockImplementation(create)
      Object.assign(service, { createOwnedSession: createOwned })
    })

    expect(await screen.findByRole('heading', { name: '建议尽快就医' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '重新导诊' }))

    expect(await screen.findByText('新病例问卷')).toBeInTheDocument()
    expect(createOwned).toHaveBeenCalledOnce()
    expect(logout).not.toHaveBeenCalled()
    expect(create).not.toHaveBeenCalled()
  })
})
