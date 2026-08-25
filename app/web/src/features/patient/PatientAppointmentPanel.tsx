import { useCallback, useEffect, useState } from 'react'
import type { ApiAppointment, ApiAppointmentDoctor, ApiAppointmentOptions, ApiAppointmentSlot } from '../../api/contracts'
import { safeErrorNotice, type SafeErrorNotice } from '../../api/safeError'
import { useTriageService } from '../../app/serviceContext'
import { Button } from '../../ui/Button'
import { InlineNotice } from '../../ui/InlineNotice'
import { formatShanghaiAppointmentDate, formatShanghaiAppointmentTime } from './appointmentFormatting'

type Selection = { doctor: ApiAppointmentDoctor; slot: ApiAppointmentSlot }
type LoadPhase = 'loading' | 'ready' | 'error' | 'unavailable'
const INITIAL_DOCTOR_COUNT = 4

export function PatientAppointmentPanel({ caseId }: { caseId: string }) {
  const service = useTriageService()
  const [phase, setPhase] = useState<LoadPhase>('loading')
  const [options, setOptions] = useState<ApiAppointmentOptions | null>(null)
  const [appointment, setAppointment] = useState<ApiAppointment | null>(null)
  const [selection, setSelection] = useState<Selection | null>(null)
  const [error, setError] = useState<SafeErrorNotice | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [showAllDoctors, setShowAllDoctors] = useState(false)
  const [expandedDoctorCode, setExpandedDoctorCode] = useState<string | null>(null)

  const load = useCallback(async (preserveError = false) => {
    if (!service.getAppointmentOptions) {
      setPhase('unavailable')
      return null
    }
    setPhase('loading')
    if (!preserveError) setError(null)
    try {
      const next = await service.getAppointmentOptions(caseId)
      setOptions(next)
      setAppointment(next.appointment)
      setSelection(null)
      setShowAllDoctors(false)
      setExpandedDoctorCode(null)
      setPhase('ready')
      return next
    } catch (reason) {
      const notice = safeErrorNotice(reason)
      setError(notice)
      setPhase(notice.code === 'APPOINTMENT_NOT_AVAILABLE' ? 'unavailable' : 'error')
      return null
    }
  }, [caseId, service])

  useEffect(() => { void load() }, [load])

  const confirm = async () => {
    if (!selection || !service.createAppointment || submitting) return
    setSubmitting(true)
    setError(null)
    try {
      setAppointment(await service.createAppointment(
        caseId,
        selection.doctor.doctorCode,
        selection.slot.startsAt,
      ))
    } catch (reason) {
      const notice = safeErrorNotice(reason)
      if (notice.code === 'REQUEST_TIMEOUT' || notice.code === 'APPOINTMENT_ALREADY_CONFIRMED') {
        const recovered = await load(true)
        if (!recovered?.appointment) setError(notice)
      } else if (notice.code === 'APPOINTMENT_SLOT_UNAVAILABLE') {
        setError(notice)
        await load(true)
      } else {
        setError(notice)
      }
    } finally {
      setSubmitting(false)
    }
  }

  if (phase === 'unavailable') return null

  return (
    <section className="patient-appointment" aria-labelledby="patient-appointment-title">
      <header className="patient-appointment__header">
        <div>
          <p>{options?.department.name ?? '医生预约'}</p>
          <h2 id="patient-appointment-title">推荐预约医生名单</h2>
          {options?.visitDirection && <span>按擅长方向与本次就诊方向的匹配程度排列</span>}
        </div>
        {options && <strong>{formatOptionRange(options.date)}</strong>}
      </header>

      {phase === 'loading' && <p className="patient-appointment__status" aria-live="polite">正在获取未来三天可预约医生…</p>}
      {phase === 'error' && <div className="patient-appointment__status">
        <InlineNotice tone="warning" title="暂时无法获取号源"><p>{error?.message}</p></InlineNotice>
        <Button variant="secondary" onClick={() => void load()}>重新获取号源</Button>
      </div>}

      {phase === 'ready' && appointment && <ConfirmedAppointment appointment={appointment} />}

      {phase === 'ready' && !appointment && options && <>
        {options.doctors.length > 0 ? (
          <div className="patient-appointment__doctors">
            {(showAllDoctors ? options.doctors : options.doctors.slice(0, INITIAL_DOCTOR_COUNT)).map((doctor, index) => <DoctorCard
              key={doctor.doctorCode}
              doctor={doctor}
              startDate={options.date}
              preferred={index === 0}
              expanded={expandedDoctorCode === doctor.doctorCode}
              selection={selection}
              onToggle={() => setExpandedDoctorCode((current) => current === doctor.doctorCode ? null : doctor.doctorCode)}
              onSelect={(slot) => { setSelection({ doctor, slot }); setError(null) }}
            />)}
          </div>
        ) : <p className="patient-appointment__empty">未来三天暂无可选择的医生号源。</p>}

        {options.doctors.length > INITIAL_DOCTOR_COUNT && <div className="patient-appointment__more">
          <Button variant="secondary" onClick={() => setShowAllDoctors((current) => !current)}>
            {showAllDoctors ? '收起推荐医生' : `查看全部推荐医生（共 ${options.doctors.length} 位）`}
          </Button>
        </div>}

        {error && <InlineNotice tone="warning" title="请重新选择"><p>{error.message}</p></InlineNotice>}
        {selection && <div className="patient-appointment__confirmation">
          <div><span aria-hidden="true">✓</span><p><strong>已选择：{selection.doctor.displayName}医生</strong><small>{formatShanghaiAppointmentDate(selection.slot.startsAt)} {selection.slot.displayTime}</small></p></div>
          <Button disabled={submitting} variant="primary" onClick={() => void confirm()}>{submitting ? '正在确认…' : '确认预约'}</Button>
        </div>}
      </>}
    </section>
  )
}

function DoctorCard({
  doctor,
  startDate,
  preferred,
  expanded,
  selection,
  onToggle,
  onSelect,
}: {
  doctor: ApiAppointmentDoctor
  startDate: string
  preferred: boolean
  expanded: boolean
  selection: Selection | null
  onToggle: () => void
  onSelect: (slot: ApiAppointmentSlot) => void
}) {
  const slotGroups = groupSlotsByDate(startDate, doctor.slots)
  return <article className={`appointment-doctor${selection?.doctor.doctorCode === doctor.doctorCode ? ' is-selected' : ''}`}>
    <header><span aria-hidden="true">{doctor.displayName.slice(0, 1)}</span><div><h3>{doctor.displayName}</h3><p>{doctor.title} · {doctor.departmentName}</p></div>{preferred && <strong>优先推荐</strong>}</header>
    <p className="appointment-doctor__bio">{doctor.bio}</p>
    <div className="appointment-doctor__tags">{doctor.specialtyTags.map((tag) => <span key={tag}>{tag}</span>)}</div>
    <p className="appointment-doctor__reason"><strong>匹配理由：</strong>{doctor.matchReason}</p>
    <div className="appointment-doctor__actions">
      <a href={doctor.sourceUrl} target="_blank" rel="noreferrer">查看医生公开资料</a>
      <button aria-expanded={expanded} type="button" onClick={onToggle}>
        <span>未来三天排班</span>
        <span className="appointment-doctor__chevron" aria-hidden="true" />
      </button>
    </div>
    {expanded && <div className="appointment-doctor__schedule" aria-label={`${doctor.displayName}未来三天排班`}>
      {slotGroups.map(([dateLabel, slots]) => <section key={dateLabel}>
        <h4>{dateLabel}</h4>
        <div className="appointment-doctor__slots">
          {slots.length > 0 ? slots.map((slot) => <button
            aria-pressed={selection?.doctor.doctorCode === doctor.doctorCode && selection.slot.startsAt === slot.startsAt}
            key={slot.startsAt}
            type="button"
            onClick={() => onSelect(slot)}
          >{slot.displayTime}</button>) : <span className="appointment-doctor__no-slots">暂无号源</span>}
        </div>
      </section>)}
    </div>}
  </article>
}

function ConfirmedAppointment({ appointment }: { appointment: ApiAppointment }) {
  return <section className="patient-appointment__confirmed" aria-label="已确认预约">
    <span aria-hidden="true">✓</span>
    <div><strong>已确认：{appointment.doctorName}医生</strong><p>{appointment.departmentName} · {formatShanghaiAppointmentDate(appointment.startsAt)} {formatShanghaiAppointmentTime(appointment.startsAt)}</p></div>
  </section>
}

function formatOptionDate(date: string): string {
  return formatShanghaiAppointmentDate(`${date}T12:00:00+08:00`)
}

function formatOptionRange(date: string): string {
  const start = `${date}T12:00:00+08:00`
  const end = new Date(new Date(start).getTime() + 2 * 24 * 60 * 60 * 1_000).toISOString()
  return `${formatOptionDate(date).split(' ')[0]}—${formatShanghaiAppointmentDate(end).split(' ')[0]}`
}

function groupSlotsByDate(startDate: string, slots: ApiAppointmentSlot[]): Array<[string, ApiAppointmentSlot[]]> {
  const slotsByLabel = new Map<string, ApiAppointmentSlot[]>()
  for (const slot of slots) {
    const label = formatShanghaiAppointmentDate(slot.startsAt)
    slotsByLabel.set(label, [...(slotsByLabel.get(label) ?? []), slot])
  }
  return Array.from({ length: 3 }, (_, offset) => {
    const date = new Date(`${startDate}T12:00:00+08:00`)
    date.setUTCDate(date.getUTCDate() + offset)
    const label = formatShanghaiAppointmentDate(date.toISOString())
    return [label, slotsByLabel.get(label) ?? []]
  })
}
