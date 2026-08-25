import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import type { ApiAppointment, ApiAppointmentOptions } from '../../api/contracts'
import { ApiProblemError } from '../../api/problem'
import { ServiceProvider } from '../../app/providers'
import { LocalCaseRepository } from '../../test/fixtures/localCaseRepository'
import { MockTriageService } from '../../test/fixtures/MockTriageService'
import { PatientAppointmentPanel } from './PatientAppointmentPanel'

const appointment: ApiAppointment = {
  id: '123e4567-e89b-42d3-a456-426614174099',
  caseId: 'case-patient-test',
  doctorCode: 'fyyy-peds-lin-hai',
  doctorName: '林海',
  departmentCode: 'pediatrics',
  departmentName: '小儿科',
  startsAt: '2026-08-25T01:30:00Z',
  endsAt: '2026-08-25T02:00:00Z',
  createdAt: '2026-08-24T12:00:00Z',
  timezone: 'Asia/Shanghai',
}

const options: ApiAppointmentOptions = {
  caseId: 'case-patient-test',
  date: '2026-08-25',
  timezone: 'Asia/Shanghai',
  department: { code: 'pediatrics', name: '小儿科' },
  visitDirection: '儿童消化系统疾病',
  appointment: null,
  doctors: [{
    doctorCode: 'fyyy-peds-lin-hai',
    displayName: '林海',
    title: '主任医师',
    departmentName: '儿科',
    bio: '擅长儿童消化系统疾病的诊治。',
    specialtyTags: ['儿童消化', '腹痛'],
    matchReason: '擅长方向与本次就诊方向相符。',
    sourceUrl: 'https://example.test/doctor/lin-hai',
    slots: [
      { startsAt: '2026-08-25T01:30:00Z', endsAt: '2026-08-25T02:00:00Z', displayTime: '09:30' },
      { startsAt: '2026-08-25T06:20:00Z', endsAt: '2026-08-25T06:50:00Z', displayTime: '14:20' },
    ],
  }],
}

const recommendedOptions: ApiAppointmentOptions = {
  ...options,
  doctors: [
    options.doctors[0],
    ...['叶红', '王世彪', '钱亨强', '陈曦'].map((displayName, index) => ({
      ...options.doctors[0],
      doctorCode: `doctor-${index + 2}`,
      displayName,
      slots: [
        {
          startsAt: `2026-08-${26 + (index % 2)}T01:30:00Z`,
          endsAt: `2026-08-${26 + (index % 2)}T02:00:00Z`,
          displayTime: '09:30',
        },
      ],
    })),
  ],
}

function renderPanel(configure: (service: MockTriageService) => void) {
  const service = new MockTriageService(new LocalCaseRepository(window.localStorage), { delayMs: 0 })
  configure(service)
  render(
    <ServiceProvider service={service}>
      <MemoryRouter><PatientAppointmentPanel caseId="case-patient-test" /></MemoryRouter>
    </ServiceProvider>,
  )
  return service
}

describe('PatientAppointmentPanel', () => {
  it('shows four recommended doctors first and reveals every additional match on request', async () => {
    renderPanel((service) => Object.assign(service, {
      getAppointmentOptions: vi.fn().mockResolvedValue(recommendedOptions),
    }))

    expect(await screen.findByRole('heading', { name: '推荐预约医生名单' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '钱亨强' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: '陈曦' })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '查看全部推荐医生（共 5 位）' }))

    expect(screen.getByRole('heading', { name: '陈曦' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '收起推荐医生' })).toBeInTheDocument()
  })

  it('reveals a clicked doctor schedule grouped across the next three days', async () => {
    renderPanel((service) => Object.assign(service, {
      getAppointmentOptions: vi.fn().mockResolvedValue(options),
    }))

    expect(await screen.findByRole('button', { name: '未来三天排班' })).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByRole('button', { name: '09:30' })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '未来三天排班' }))

    expect(screen.getByRole('button', { name: '未来三天排班' })).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('heading', { name: '8月25日 周二' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '8月26日 周三' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '8月27日 周四' })).toBeInTheDocument()
    expect(screen.getAllByText('暂无号源')).toHaveLength(2)
    expect(screen.getByRole('button', { name: '09:30' })).toBeInTheDocument()
  })

  it('renders public doctor data and slots without a match-reason block', async () => {
    let resolve!: (value: ApiAppointmentOptions) => void
    renderPanel((service) => Object.assign(service, {
      getAppointmentOptions: vi.fn(() => new Promise<ApiAppointmentOptions>((next) => { resolve = next })),
    }))

    expect(screen.getByText('正在获取未来三天可预约医生…')).toBeInTheDocument()
    await act(async () => resolve(options))

    expect(await screen.findByRole('heading', { name: '推荐预约医生名单' })).toBeInTheDocument()
    expect(screen.getByText('小儿科')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '林海' })).toBeInTheDocument()
    expect(screen.getByText('主任医师 · 儿科')).toBeInTheDocument()
    expect(screen.getByText('儿童消化')).toBeInTheDocument()
    expect(screen.queryByText('匹配理由：')).not.toBeInTheDocument()
    expect(screen.queryByText('擅长方向与本次就诊方向相符。')).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: '查看医生公开资料' })).toHaveAttribute('href', options.doctors[0].sourceUrl)
    fireEvent.click(screen.getByRole('button', { name: '未来三天排班' }))
    expect(screen.getByRole('button', { name: '09:30' })).toBeInTheDocument()
  })

  it('selects a slot, confirms it, and renders the server appointment snapshot', async () => {
    const createAppointment = vi.fn().mockResolvedValue(appointment)
    renderPanel((service) => Object.assign(service, {
      getAppointmentOptions: vi.fn().mockResolvedValue(options),
      createAppointment,
    }))

    fireEvent.click(await screen.findByRole('button', { name: '未来三天排班' }))
    fireEvent.click(screen.getByRole('button', { name: '09:30' }))
    fireEvent.click(screen.getByRole('button', { name: '确认预约' }))

    await waitFor(() => expect(createAppointment).toHaveBeenCalledWith(
      'case-patient-test', 'fyyy-peds-lin-hai', '2026-08-25T01:30:00Z',
    ))
    expect(await screen.findByText('已确认：林海医生')).toBeInTheDocument()
    expect(screen.getByText(/8月25日 周二.*09:30/)).toBeInTheDocument()
  })

  it('refreshes available slots after a slot conflict', async () => {
    const refreshed = { ...options, doctors: [{ ...options.doctors[0], slots: [options.doctors[0].slots[1]] }] }
    const getAppointmentOptions = vi.fn()
      .mockResolvedValueOnce(options)
      .mockResolvedValueOnce(refreshed)
    renderPanel((service) => Object.assign(service, {
      getAppointmentOptions,
      createAppointment: vi.fn().mockRejectedValue(new ApiProblemError(409, {
        code: 'APPOINTMENT_SLOT_UNAVAILABLE', message: 'private slot state', retryable: false, requestId: 'slot-conflict',
      })),
    }))

    fireEvent.click(await screen.findByRole('button', { name: '未来三天排班' }))
    fireEvent.click(screen.getByRole('button', { name: '09:30' }))
    fireEvent.click(screen.getByRole('button', { name: '确认预约' }))

    expect(await screen.findByText('该时段刚刚已被预约，请重新选择。')).toBeInTheDocument()
    expect(getAppointmentOptions).toHaveBeenCalledTimes(2)
    expect(screen.queryByRole('button', { name: '09:30' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '未来三天排班' }))
    expect(screen.getByRole('button', { name: '14:20' })).toBeInTheDocument()
  })

  it('recovers a persisted appointment with GET after a POST timeout', async () => {
    const getAppointmentOptions = vi.fn()
      .mockResolvedValueOnce(options)
      .mockResolvedValueOnce({ ...options, doctors: [], appointment })
    renderPanel((service) => Object.assign(service, {
      getAppointmentOptions,
      createAppointment: vi.fn().mockRejectedValue(new ApiProblemError(504, {
        code: 'REQUEST_TIMEOUT', message: 'private timeout', retryable: true, requestId: 'appointment-timeout',
      })),
    }))

    fireEvent.click(await screen.findByRole('button', { name: '未来三天排班' }))
    fireEvent.click(screen.getByRole('button', { name: '09:30' }))
    fireEvent.click(screen.getByRole('button', { name: '确认预约' }))

    expect(await screen.findByText('已确认：林海医生')).toBeInTheDocument()
    expect(getAppointmentOptions).toHaveBeenCalledTimes(2)
    expect(screen.queryByText(/private timeout/)).not.toBeInTheDocument()
  })

  it('offers retry after loading fails and has a stable empty state', async () => {
    const getAppointmentOptions = vi.fn()
      .mockRejectedValueOnce(new Error('private failure'))
      .mockResolvedValueOnce({ ...options, doctors: [] })
    renderPanel((service) => Object.assign(service, { getAppointmentOptions }))

    fireEvent.click(await screen.findByRole('button', { name: '重新获取号源' }))

    expect(await screen.findByText('未来三天暂无可选择的医生号源。')).toBeInTheDocument()
    expect(getAppointmentOptions).toHaveBeenCalledTimes(2)
    expect(screen.queryByText(/private failure/)).not.toBeInTheDocument()
  })

  it('does not display ordinary doctors when the server says appointments are unavailable', async () => {
    renderPanel((service) => Object.assign(service, {
      getAppointmentOptions: vi.fn().mockRejectedValue(new ApiProblemError(409, {
        code: 'APPOINTMENT_NOT_AVAILABLE', message: 'private routing facts', retryable: false, requestId: 'not-bookable',
      })),
    }))

    await waitFor(() => expect(screen.queryByText('正在获取今日可预约医生…')).not.toBeInTheDocument())
    expect(screen.queryByRole('heading', { name: '林海' })).not.toBeInTheDocument()
    expect(screen.queryByText(/private routing facts/)).not.toBeInTheDocument()
  })
})
