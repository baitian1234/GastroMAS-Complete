import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { makeSyntheticCase } from '../../test/fixtures/scenarios'
import { toDoctorView } from '../../domain/triage/projections'
import { DoctorQueueDrawer } from './DoctorQueueDrawer'

describe('DoctorQueueDrawer', () => {
  it('makes the candidate queue available on narrow screens', async () => {
    const user = userEvent.setup()
    render(
      <DoctorQueueDrawer
        cases={[toDoctorView(makeSyntheticCase('bleeding-risk'))]}
        currentCaseId="case-bleeding-risk"
        onSelect={vi.fn()}
      />,
    )

    const trigger = screen.getByRole('button', { name: '打开候诊队列' })
    await user.click(trigger)
    expect(screen.getByRole('dialog', { name: '今日患者' })).toHaveAttribute('open')
    expect(screen.getByText('黑便 2 天，伴头晕乏力')).toBeInTheDocument()
  })
})
