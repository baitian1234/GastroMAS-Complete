import { render, screen, within } from '@testing-library/react'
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
    expect(content.indexOf('优先补问')).toBeLessThan(content.indexOf('分析依据与机制'))
    expect(content.indexOf('分析依据与机制')).toBeLessThan(content.indexOf('初步鉴别方向'))
    expect(content.indexOf('初步鉴别方向')).toBeLessThan(content.indexOf('下一步临床建议'))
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

  it('keeps patient routing out of the clinical brief and separates analysis categories', () => {
    const caseData = toDoctorView(makeSyntheticCase('routine-digestive'))
    caseData.clinicalAnalysis.decisions.push({
      id: 'route-pediatric-gastroenterology',
      label: '小儿消化科',
      detail: '导诊科室',
    })

    render(
      <MemoryRouter>
        <IntakeCanvas caseData={caseData} onStart={vi.fn()} />
      </MemoryRouter>,
    )

    const content = screen.getByTestId('intake-canvas').textContent ?? ''
    expect(screen.queryByText('建议接诊科室')).not.toBeInTheDocument()
    expect(screen.queryByText('小儿消化科')).not.toBeInTheDocument()
    expect(screen.getByText('关键线索')).toBeInTheDocument()
    expect(screen.getByText('机制解释')).toBeInTheDocument()
    expect(content.indexOf('优先补问')).toBeLessThan(content.indexOf('分析依据与机制'))
    expect(content.indexOf('分析依据与机制')).toBeLessThan(content.indexOf('初步鉴别方向'))
    expect(content.indexOf('初步鉴别方向')).toBeLessThan(content.indexOf('下一步临床建议'))
  })

  it('keeps diagnosis labels and reasoning paths out of next-step clinical recommendations', () => {
    const caseData = toDoctorView(makeSyntheticCase('routine-digestive'))
    caseData.clinicalAnalysis.decisions.push(
      { id: 'diagnosis-candidate', label: '急性胃炎', detail: '诊断候选' },
      { id: 'differential', label: '食物过敏/不耐受', detail: '鉴别方向' },
      { id: 'reasoning-path', label: '海鲜饮食史 → 胃黏膜刺激', detail: '推理路径' },
      { id: 'exam', label: '血常规', detail: '推荐检查' },
      { id: 'plan', label: '补液并观察尿量', detail: '处置建议' },
    )

    render(
      <MemoryRouter>
        <IntakeCanvas caseData={caseData} onStart={vi.fn()} />
      </MemoryRouter>,
    )

    const recommendationSection = screen.getByRole('heading', {
      name: '下一步临床建议',
    }).closest('.intake-section')
    expect(recommendationSection).not.toBeNull()
    const recommendations = within(recommendationSection as HTMLElement)
    expect(recommendations.queryByText('急性胃炎')).not.toBeInTheDocument()
    expect(recommendations.queryByText('食物过敏/不耐受')).not.toBeInTheDocument()
    expect(recommendations.queryByText('海鲜饮食史 → 胃黏膜刺激')).not.toBeInTheDocument()
    expect(recommendations.getByText('血常规')).toBeInTheDocument()
    expect(recommendations.getByText('补液并观察尿量')).toBeInTheDocument()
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
