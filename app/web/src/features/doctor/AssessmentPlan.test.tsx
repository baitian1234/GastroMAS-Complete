import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { makeSyntheticCase } from '../../test/fixtures/scenarios'
import { toDoctorView } from '../../domain/triage/projections'
import { AssessmentPlan } from './AssessmentPlan'

function makeCompletedCase() {
  const item = makeSyntheticCase('routine-digestive')
  item.status = 'completed'
  item.consultation.assessment = '考虑功能性消化不良。'
  item.consultation.plan = '完善幽门螺杆菌检查并评估饮食诱因。'
  item.consultation.completedAt = '2026-07-10T10:30:00+08:00'
  return toDoctorView(item)
}

describe('AssessmentPlan', () => {
  it('copies the finalized record and saves an explicit revision', async () => {
    const user = userEvent.setup()
    const onRevise = vi.fn().mockResolvedValue(undefined)
    render(<AssessmentPlan caseData={makeCompletedCase()} onRevise={onRevise} />)

    await user.click(screen.getByRole('button', { name: '复制接诊结论' }))
    expect(screen.getByText('已复制')).toHaveClass('assessment-copy__status--copied')

    await user.click(screen.getByRole('button', { name: '修订初步判断' }))
    const editor = screen.getByLabelText('修订后的初步判断')
    await user.clear(editor)
    await user.type(editor, '结合面诊，优先考虑功能性消化不良。')
    await user.click(screen.getByRole('button', { name: '保存修订' }))

    expect(onRevise).toHaveBeenCalledWith('assessment', '结合面诊，优先考虑功能性消化不良。')
  })

  it('allows a completed doctor note to be revised with audit history semantics', async () => {
    const user = userEvent.setup()
    const onRevise = vi.fn().mockResolvedValue(undefined)
    const caseData = makeCompletedCase()
    caseData.consultation.doctorNotes = '原接诊记录'
    render(<AssessmentPlan caseData={caseData} onRevise={onRevise} />)

    await user.click(screen.getByRole('button', { name: '修订接诊记录' }))
    const editor = screen.getByLabelText('修订后的接诊记录')
    await user.clear(editor)
    await user.type(editor, '复核后的接诊记录')
    await user.click(screen.getByRole('button', { name: '保存修订' }))

    expect(onRevise).toHaveBeenCalledWith('doctor_notes', '复核后的接诊记录')
  })

  it('can add a doctor-note revision when the completed note was initially empty', () => {
    render(<AssessmentPlan caseData={makeCompletedCase()} onRevise={vi.fn().mockResolvedValue(undefined)} />)

    expect(screen.getByRole('button', { name: '修订接诊记录' })).toBeInTheDocument()
  })

  it('falls back to selection copy when clipboard permission is denied', async () => {
    const user = userEvent.setup()
    const clipboard = vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValue(new Error('权限被拒绝'))
    const fallback = vi.fn().mockReturnValue(true)
    Object.defineProperty(document, 'execCommand', { configurable: true, value: fallback })
    render(<AssessmentPlan caseData={makeCompletedCase()} onRevise={vi.fn().mockResolvedValue(undefined)} />)

    await user.click(screen.getByRole('button', { name: '复制接诊结论' }))

    expect(fallback).toHaveBeenCalledWith('copy')
    expect(screen.getByText('已复制')).toBeInTheDocument()
    clipboard.mockRestore()
  })

  it('marks a failed copy with a danger status class', async () => {
    const user = userEvent.setup()
    const clipboard = vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValue(new Error('权限被拒绝'))
    Object.defineProperty(document, 'execCommand', { configurable: true, value: vi.fn().mockReturnValue(false) })
    render(<AssessmentPlan caseData={makeCompletedCase()} onRevise={vi.fn().mockResolvedValue(undefined)} />)

    await user.click(screen.getByRole('button', { name: '复制接诊结论' }))

    expect(screen.getByText('复制失败，请手动选择文字')).toHaveClass('assessment-copy__status--failed')
    clipboard.mockRestore()
  })
})
