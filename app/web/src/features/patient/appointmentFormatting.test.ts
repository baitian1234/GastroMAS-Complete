import { describe, expect, it } from 'vitest'
import { formatShanghaiAppointmentDate, formatShanghaiAppointmentTime } from './appointmentFormatting'

describe('appointmentFormatting', () => {
  it('formats the hospital date in Asia/Shanghai across a UTC date boundary', () => {
    expect(formatShanghaiAppointmentDate('2026-08-24T16:30:00Z')).toBe('8月25日 周二')
  })

  it('formats the hospital time independently from the browser timezone', () => {
    expect(formatShanghaiAppointmentTime('2026-08-24T16:30:00Z')).toBe('00:30')
  })
})
