import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { makeSyntheticCase } from '../../test/fixtures/scenarios'
import { toDoctorView } from '../../domain/triage/projections'
import { ConsultationWorkspace } from './ConsultationWorkspace'
import { createSaveCoordinator } from './consultationSaveCoordinator'

function makeConsultationCase() {
  const item = makeSyntheticCase('bleeding-risk')
  item.status = 'in_consultation'
  return toDoctorView(item)
}

describe('ConsultationWorkspace', () => {
  it('does not repeat the patient routing department in the consultation header', () => {
    render(
      <ConsultationWorkspace
        caseData={makeConsultationCase()}
        onComplete={vi.fn().mockResolvedValue(undefined)}
        onSave={vi.fn().mockResolvedValue(undefined)}
      />,
    )

    const consultationHeader = screen.getByRole('heading', {
      name: '黑便 2 天，伴头晕乏力',
    }).closest('header')
    expect(consultationHeader).not.toHaveTextContent('消化内科')
  })

  it('serializes autosaves and sends only the latest queued draft after an in-flight save', async () => {
    let releaseFirst!: () => void
    const first = new Promise<void>((resolve) => { releaseFirst = resolve })
    const save = vi.fn()
      .mockImplementationOnce(async () => { await first; return makeConsultationCase() })
      .mockResolvedValue(makeConsultationCase())
    const coordinator = createSaveCoordinator(save)
    const firstDraft = { doctorNotes: '旧记录', assessment: '', plan: '' }
    const latestDraft = { doctorNotes: '最新记录', assessment: '判断', plan: '计划' }

    const saving = coordinator.enqueue(firstDraft)
    void coordinator.enqueue(latestDraft)
    expect(save).toHaveBeenCalledTimes(1)

    releaseFirst()
    await saving

    expect(save).toHaveBeenCalledTimes(2)
    expect(save).toHaveBeenNthCalledWith(2, latestDraft)
  })

  it('requires an assessment and plan before completing the consultation', async () => {
    const user = userEvent.setup()
    const onComplete = vi.fn().mockResolvedValue(undefined)

    render(
      <ConsultationWorkspace
        caseData={makeConsultationCase()}
        onComplete={onComplete}
        onSave={vi.fn().mockResolvedValue(undefined)}
      />,
    )

    await user.click(screen.getByRole('button', { name: '完成接诊' }))

    expect(screen.getByText('请填写初步判断')).toBeInTheDocument()
    expect(screen.getByText('请填写处置计划')).toBeInTheDocument()
    expect(onComplete).not.toHaveBeenCalled()
  })

  it('autosaves changed notes and reports the saved state', async () => {
    const onSave = vi.fn().mockResolvedValue(undefined)
    render(
      <ConsultationWorkspace
        caseData={makeConsultationCase()}
        onComplete={vi.fn().mockResolvedValue(undefined)}
        onSave={onSave}
      />,
    )

    fireEvent.change(screen.getByLabelText('接诊记录'), { target: { value: '患者自述今日头晕加重。' } })

    await waitFor(() => expect(onSave).toHaveBeenCalled(), { timeout: 1600 })
    expect(await screen.findByText('已自动保存')).toBeInTheDocument()
  })

  it('cancels the pending autosave when the doctor completes immediately', async () => {
    const user = userEvent.setup()
    const onSave = vi.fn().mockResolvedValue(undefined)
    const onComplete = vi.fn().mockResolvedValue(undefined)
    render(
      <ConsultationWorkspace
        caseData={makeConsultationCase()}
        onComplete={onComplete}
        onSave={onSave}
      />,
    )

    fireEvent.change(screen.getByLabelText('初步判断'), { target: { value: '上消化道出血可能。' } })
    fireEvent.change(screen.getByLabelText('处置计划'), { target: { value: '完善血常规并评估内镜检查。' } })
    await user.click(screen.getByRole('button', { name: '完成接诊' }))
    await new Promise((resolve) => window.setTimeout(resolve, 750))

    expect(onSave).toHaveBeenCalledOnce()
    expect(onComplete).toHaveBeenCalledOnce()
  })

  it('flushes the latest draft when leaving before the debounce fires', async () => {
    const onSave = vi.fn().mockResolvedValue(makeConsultationCase())
    const view = render(
      <ConsultationWorkspace
        caseData={makeConsultationCase()}
        onComplete={vi.fn().mockResolvedValue(undefined)}
        onSave={onSave}
      />,
    )

    fireEvent.change(screen.getByLabelText('接诊记录'), { target: { value: '离开前的最新记录' } })
    view.unmount()

    await waitFor(() => expect(onSave).toHaveBeenCalledWith(
      'case-bleeding-risk',
      expect.objectContaining({ doctorNotes: '离开前的最新记录' }),
    ))
  })

  it('flushes a newer draft on leave when an older in-flight save finishes first', async () => {
    vi.useFakeTimers()
    let releaseFirst!: () => void
    const firstSave = new Promise<ReturnType<typeof makeConsultationCase>>((resolve) => {
      releaseFirst = () => resolve(makeConsultationCase())
    })
    const onSave = vi.fn()
      .mockImplementationOnce(() => firstSave)
      .mockResolvedValue(makeConsultationCase())
    const view = render(
      <ConsultationWorkspace
        caseData={makeConsultationCase()}
        onComplete={vi.fn().mockResolvedValue(undefined)}
        onSave={onSave}
      />,
    )

    fireEvent.change(screen.getByLabelText('接诊记录'), { target: { value: '旧记录 A' } })
    await act(async () => { await vi.advanceTimersByTimeAsync(650) })
    expect(onSave).toHaveBeenCalledTimes(1)

    fireEvent.change(screen.getByLabelText('接诊记录'), { target: { value: '最新记录 B' } })
    await act(async () => {
      releaseFirst()
      await Promise.resolve()
    })
    view.unmount()
    await act(async () => { await Promise.resolve() })

    expect(onSave).toHaveBeenCalledTimes(2)
    expect(onSave).toHaveBeenLastCalledWith(
      'case-bleeding-risk',
      expect.objectContaining({ doctorNotes: '最新记录 B' }),
    )
    vi.useRealTimers()
  })

  it('locks every consultation field after capturing the final completion draft', async () => {
    const user = userEvent.setup()
    let resolveComplete!: () => void
    const completion = new Promise<void>((resolve) => { resolveComplete = resolve })
    const onComplete = vi.fn().mockImplementation(async () => await completion)

    render(
      <ConsultationWorkspace
        caseData={makeConsultationCase()}
        onComplete={onComplete}
        onSave={vi.fn().mockResolvedValue(makeConsultationCase())}
      />,
    )

    fireEvent.change(screen.getByLabelText('接诊记录'), { target: { value: '完成前记录' } })
    fireEvent.change(screen.getByLabelText('初步判断'), { target: { value: '完成前判断' } })
    fireEvent.change(screen.getByLabelText('处置计划'), { target: { value: '完成前计划' } })
    await user.click(screen.getByRole('button', { name: '完成接诊' }))
    await waitFor(() => expect(onComplete).toHaveBeenCalledWith('case-bleeding-risk'))

    expect(screen.getByLabelText('接诊记录')).toBeDisabled()
    expect(screen.getByLabelText('初步判断')).toBeDisabled()
    expect(screen.getByLabelText('处置计划')).toBeDisabled()

    await act(async () => resolveComplete())
  })
})
