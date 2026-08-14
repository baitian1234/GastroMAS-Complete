import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { makeSyntheticCase } from '../../test/fixtures/scenarios'
import { toDoctorView } from '../../domain/triage/projections'
import { EvidenceDrawer } from './EvidenceDrawer'

describe('EvidenceDrawer', () => {
  it('shows a truthful empty state and restores focus after closing', async () => {
    const user = userEvent.setup()
    render(<EvidenceDrawer caseData={toDoctorView(makeSyntheticCase('missing-evidence'))} />)

    const trigger = screen.getByRole('button', { name: '查看证据与推理路径' })
    await user.click(trigger)

    expect(screen.getByText('暂未找到可核对的医学依据')).toBeInTheDocument()
    expect(screen.getByText('系统不会为了填满页面而生成依据。')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '关闭分析来源' }))
    expect(trigger).toHaveFocus()
  })
})
