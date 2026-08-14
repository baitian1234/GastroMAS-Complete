import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { Dialog } from './Dialog'

describe('Dialog', () => {
  it('confirms an explicit destructive action and closes', async () => {
    const user = userEvent.setup()
    const onConfirm = vi.fn()
    render(
      <Dialog
        triggerLabel="重置本地数据"
        title="确认重置本地数据"
        confirmLabel="确认重置"
        onConfirm={onConfirm}
      >
        <p>将清除当前导诊进度和医生草稿。</p>
      </Dialog>,
    )

    await user.click(screen.getByRole('button', { name: '重置本地数据' }))
    await user.click(screen.getByRole('button', { name: '确认重置' }))

    expect(onConfirm).toHaveBeenCalledOnce()
    expect(screen.getByRole('dialog', { hidden: true })).not.toHaveAttribute('open')
  })
})
