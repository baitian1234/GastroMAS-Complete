import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { FeedbackDialog } from './FeedbackDialog'

describe('FeedbackDialog', () => {
  it('submits a specific doctor feedback note', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn().mockResolvedValue(undefined)
    render(<FeedbackDialog onSubmit={onSubmit} />)

    await user.click(screen.getByRole('button', { name: '反馈问题' }))
    await user.type(screen.getByLabelText('反馈内容'), '建议将用药史的缺口提前。')
    await user.click(screen.getByRole('button', { name: '提交反馈' }))

    expect(onSubmit).toHaveBeenCalledWith('建议将用药史的缺口提前。')
    expect(screen.getByText('反馈已记录')).toBeInTheDocument()
  })

  it('does not announce success when the real feedback request fails', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn().mockRejectedValue(new Error('raw provider response'))
    render(<FeedbackDialog onSubmit={onSubmit} />)

    await user.click(screen.getByRole('button', { name: '反馈问题' }))
    await user.type(screen.getByLabelText('反馈内容'), '这条建议需要核对。')
    await user.click(screen.getByRole('button', { name: '提交反馈' }))

    expect(screen.getByRole('alert')).toHaveTextContent('提交失败')
    expect(screen.queryByText('反馈已记录')).not.toBeInTheDocument()
    expect(screen.queryByText(/provider response/)).not.toBeInTheDocument()
  })
})
