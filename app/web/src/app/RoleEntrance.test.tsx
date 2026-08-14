import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { RoleEntrance } from './RoleEntrance'

describe('RoleEntrance', () => {
  it('offers exactly the patient and doctor entrances in Chinese', () => {
    render(
      <MemoryRouter>
        <RoleEntrance />
      </MemoryRouter>,
    )

    expect(
      screen.getByRole('heading', { name: '让就医，从被理解开始' }),
    ).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '我是患者' })).toHaveAttribute('href', '/patient')
    expect(screen.getByRole('link', { name: '我是医生' })).toHaveAttribute('href', '/doctor')
    expect(screen.queryByRole('link', { name: '查看场景示例' })).not.toBeInTheDocument()
    expect(screen.queryByText('运营大屏')).not.toBeInTheDocument()
  })
})
