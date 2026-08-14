import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { makeSyntheticCase } from '../../test/fixtures/scenarios'
import { toDoctorView } from '../../domain/triage/projections'
import { IntakeCanvas } from './IntakeCanvas'

describe('IntakeCanvas', () => {
  it('renders the approved clinical reading order with one primary action', () => {
    render(
      <MemoryRouter>
        <IntakeCanvas
          caseData={toDoctorView(makeSyntheticCase('bleeding-risk'))}
          onStart={vi.fn()}
        />
      </MemoryRouter>,
    )

    const content = screen.getByTestId('intake-canvas').textContent ?? ''
    expect(content.indexOf('接诊前先确认')).toBeLessThan(content.indexOf('患者故事'))
    expect(content.indexOf('患者故事')).toBeLessThan(content.indexOf('优先补问'))
    expect(content.indexOf('优先补问')).toBeLessThan(content.indexOf('初步分析与计划'))
    expect(screen.getAllByRole('button', { name: '接诊并记录' })).toHaveLength(1)
    expect(screen.queryByText('数据大屏')).not.toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveClass('inline-notice--warning')
  })

  it('uses an informational notice for routine cases', () => {
    render(
      <MemoryRouter>
        <IntakeCanvas
          caseData={toDoctorView(makeSyntheticCase('routine-digestive'))}
          onStart={vi.fn()}
        />
      </MemoryRouter>,
    )

    expect(screen.getByRole('status')).toHaveClass('inline-notice--info')
  })

  it('starts consultation through the supplied application action', async () => {
    const user = userEvent.setup()
    const startConsultation = vi.fn().mockResolvedValue(undefined)
    render(
      <MemoryRouter>
        <IntakeCanvas
          caseData={toDoctorView(makeSyntheticCase('bleeding-risk'))}
          onStart={startConsultation}
        />
      </MemoryRouter>,
    )

    await user.click(screen.getByRole('button', { name: '接诊并记录' }))
    expect(startConsultation).toHaveBeenCalledWith('case-bleeding-risk')
  })

  it('moves a deferred case through the supplied queue action', async () => {
    const user = userEvent.setup()
    const defer = vi.fn()
    render(
      <MemoryRouter>
        <IntakeCanvas caseData={toDoctorView(makeSyntheticCase('bleeding-risk'))} onDefer={defer} onStart={vi.fn()} />
      </MemoryRouter>,
    )

    await user.click(screen.getByRole('button', { name: '稍后处理' }))
    expect(defer).toHaveBeenCalledWith('case-bleeding-risk')
  })

  it('omits nullable age and routing fields instead of inventing doctor detail text', () => {
    const caseData = toDoctorView(makeSyntheticCase('routine-digestive'))
    caseData.age = null
    caseData.patientResult.department = null
    caseData.patientResult.safetyNotice = ''
    const { container } = render(
      <MemoryRouter><IntakeCanvas caseData={caseData} onStart={vi.fn()} /></MemoryRouter>,
    )

    expect(screen.queryByText('建议接诊科室')).not.toBeInTheDocument()
    expect(container).not.toHaveTextContent('null')
    expect(container).not.toHaveTextContent('岁 · 初诊')
  })
})
