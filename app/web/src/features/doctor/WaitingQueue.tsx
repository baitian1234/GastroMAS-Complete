import { useState } from 'react'
import type { DoctorCaseFilters } from '../../api/contracts'
import type { DoctorQueueCaseView } from '../../domain/triage/types'
import { Button } from '../../ui/Button'

export interface WaitingQueueProps {
  cases: DoctorQueueCaseView[]
  currentCaseId: string
  onSelect: (caseId: string) => void
  onFilterChange?: (filters: DoctorCaseFilters) => void
  onRefresh?: () => void
  loading?: boolean
  error?: string
}

const statusLabel = {
  waiting: '待接诊',
  in_consultation: '接诊中',
  completed: '已完成',
  draft: '草稿',
  submitted: '分析中',
  analyzing: '分析中',
  analysis_failed: '分析失败',
  needs_clinician_review: '需医生复核',
} as const

export function WaitingQueue({
  cases,
  currentCaseId,
  onSelect,
  onFilterChange,
  onRefresh,
  loading = false,
  error,
}: WaitingQueueProps) {
  const [filter, setFilter] = useState<'all' | 'priority'>('all')
  const changeFilter = (next: 'all' | 'priority') => {
    setFilter(next)
    onFilterChange?.(next === 'priority' ? { urgency: 'priority' } : {})
  }

  return (
    <aside className="doctor-queue" aria-label="今日患者">
      <header className="doctor-queue__header">
        <div><h2>今日患者</h2><span>{cases.length.toString().padStart(2, '0')} 人</span></div>
        <nav aria-label="候诊筛选">
          <button aria-pressed={filter === 'all'} onClick={() => changeFilter('all')} type="button">全部</button>
          <button aria-pressed={filter === 'priority'} onClick={() => changeFilter('priority')} type="button">优先处理</button>
        </nav>
      </header>

      {error ? (
        <div className="doctor-queue__empty"><p role="alert">{error}</p>{onRefresh && <Button variant="text" onClick={onRefresh}>重新加载</Button>}</div>
      ) : loading ? (
        <div className="doctor-queue__empty"><p aria-live="polite">正在加载队列…</p></div>
      ) : cases.length === 0 ? (
        <div className="doctor-queue__empty">
          <p>当前没有待接诊病例</p>
          {onRefresh && <Button variant="text" onClick={onRefresh}>刷新队列</Button>}
        </div>
      ) : (
        <div className="doctor-queue__list">
          {cases.map((item) => (
            <button
              aria-current={item.id === currentCaseId ? 'page' : undefined}
              className={`doctor-queue__row ${item.id === currentCaseId ? 'is-current' : ''}`}
              key={item.id}
              onClick={() => onSelect(item.id)}
              type="button"
            >
              <span className="doctor-queue__name"><strong>{item.displayName}</strong><time>{item.updatedAt.slice(11, 16)}</time></span>
              <span className="doctor-queue__complaint">{item.chiefComplaint}</span>
              <span className="doctor-queue__meta">
                <span>{item.age === null ? item.sex : `${item.age} 岁 · ${item.sex}`}</span>
                <span className={`doctor-status doctor-status--${item.urgency}`}>
                  {item.urgency === 'emergency' ? '紧急' : item.urgency === 'priority' ? '优先' : statusLabel[item.status]}
                </span>
              </span>
            </button>
          ))}
        </div>
      )}
    </aside>
  )
}
