import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { Drawer } from './Drawer'

describe('Drawer', () => {
  it('labels the drawer and returns focus to its trigger after close', async () => {
    const user = userEvent.setup()
    render(
      <Drawer triggerLabel="查看证据与推理路径" title="分析来源">
        <p>来源内容</p>
      </Drawer>,
    )

    const trigger = screen.getByRole('button', { name: '查看证据与推理路径' })
    await user.click(trigger)
    expect(screen.getByRole('dialog', { name: '分析来源' })).toHaveAttribute('open')

    await user.click(screen.getByRole('button', { name: '关闭分析来源' }))
    expect(trigger).toHaveFocus()
  })
})
