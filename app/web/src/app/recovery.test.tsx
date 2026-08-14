import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it } from 'vitest'
import App from '../App'

describe('real API runtime storage boundary', () => {
  beforeEach(() => {
    localStorage.clear()
    window.history.replaceState({}, '', '/')
  })

  it('does not load or rewrite the legacy clinical mock repository', () => {
    const legacyClinicalState = '{"version":1,"cases":[{"answers":["黑便"]}]}'
    localStorage.setItem('gastromas-web:v1', legacyClinicalState)

    render(<App />)

    expect(screen.getByRole('heading', { name: '让就医，从被理解开始' })).toBeInTheDocument()
    expect(screen.queryByText('本地数据版本不兼容')).not.toBeInTheDocument()
    expect(localStorage.getItem('gastromas-web:v1')).toBe(legacyClinicalState)
  })
})
