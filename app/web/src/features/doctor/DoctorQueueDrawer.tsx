import { useId, useRef } from 'react'
import type { DoctorCaseFilters } from '../../api/contracts'
import type { DoctorQueueCaseView } from '../../domain/triage/types'
import { Button } from '../../ui/Button'
import { WaitingQueue } from './WaitingQueue'

export interface DoctorQueueDrawerProps {
  cases: DoctorQueueCaseView[]
  currentCaseId: string
  onSelect: (caseId: string) => void
  onFilterChange?: (filters: DoctorCaseFilters) => void
  onRefresh?: () => void
  loading?: boolean
  error?: string
}

export function DoctorQueueDrawer({ cases, currentCaseId, onSelect, onFilterChange, onRefresh, loading, error }: DoctorQueueDrawerProps) {
  const titleId = useId()
  const dialogRef = useRef<HTMLDialogElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const close = () => dialogRef.current?.close()
  const select = (caseId: string) => {
    onSelect(caseId)
    close()
  }

  return (
    <div className="doctor-queue-trigger">
      <Button aria-label="打开候诊队列" ref={triggerRef} variant="text" onClick={() => dialogRef.current?.showModal()}>今日患者</Button>
      <dialog aria-labelledby={titleId} className="drawer drawer--left doctor-queue-drawer" onClose={() => triggerRef.current?.focus()} ref={dialogRef}>
        <header className="drawer__header"><h2 id={titleId}>今日患者</h2><Button aria-label="关闭今日患者" variant="text" onClick={close}>关闭</Button></header>
        <div className="doctor-queue-drawer__content"><WaitingQueue cases={cases} currentCaseId={currentCaseId} error={error} loading={loading} onFilterChange={onFilterChange} onRefresh={onRefresh} onSelect={select} /></div>
      </dialog>
    </div>
  )
}
