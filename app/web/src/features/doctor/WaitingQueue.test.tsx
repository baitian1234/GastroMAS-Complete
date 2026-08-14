import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { makeSyntheticCase } from '../../test/fixtures/scenarios'
import { toDoctorView } from '../../domain/triage/projections'
import { WaitingQueue } from './WaitingQueue'

describe('WaitingQueue', () => {
  it('requests priority cases from the server without locally inventing results', async () => {
    const user = userEvent.setup()
    const cases = [
      toDoctorView(makeSyntheticCase('routine-digestive')),
      toDoctorView(makeSyntheticCase('bleeding-risk')),
      toDoctorView(makeSyntheticCase('emergency-red-flag')),
    ]
    const onFilterChange = vi.fn()
    render(<WaitingQueue cases={cases} currentCaseId="case-bleeding-risk" onFilterChange={onFilterChange} onRefresh={vi.fn()} onSelect={vi.fn()} />)

    await user.click(screen.getByRole('button', { name: '优先处理' }))
    expect(onFilterChange).toHaveBeenCalledWith({ urgency: 'priority' })
    expect(screen.getByText('反复上腹胀满')).toBeInTheDocument()
    expect(screen.queryByText('KPI')).not.toBeInTheDocument()
  })

  it('offers a real refresh when the queue is empty', async () => {
    const user = userEvent.setup()
    const onRefresh = vi.fn()
    render(<WaitingQueue cases={[]} currentCaseId="" onFilterChange={vi.fn()} onRefresh={onRefresh} onSelect={vi.fn()} />)

    expect(screen.getByText('当前没有待接诊病例')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '刷新队列' }))
    expect(onRefresh).toHaveBeenCalledOnce()
  })
})
