import { describe, expect, it } from 'vitest'
import componentStyles from './components.css?raw'
import globalStyles from './global.css?raw'
import tokenStyles from './tokens.css?raw'
import doctorStyles from '../features/doctor/doctor.css?raw'
import patientStyles from '../features/patient/patient.css?raw'

const activeStyles = [
  tokenStyles,
  globalStyles,
  componentStyles,
  patientStyles,
  doctorStyles,
].join('\n').toLowerCase()

function luminance(hex: string) {
  const channels = hex.match(/[0-9a-f]{2}/gi)?.map((value) => Number.parseInt(value, 16) / 255) ?? []
  return channels.reduce((total, value, index) => {
    const linear = value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4
    return total + linear * [0.2126, 0.7152, 0.0722][index]
  }, 0)
}

function contrast(foreground: string, background: string) {
  const first = luminance(foreground)
  const second = luminance(background)
  return (Math.max(first, second) + 0.05) / (Math.min(first, second) + 0.05)
}

describe('医院网页配色', () => {
  it('声明医院确认的青蓝与语义色令牌', () => {
    const styles = tokenStyles.toLowerCase()

    expect(styles).toMatch(/--color-canvas:\s*#f7fafd/)
    expect(styles).toMatch(/--color-ink:\s*#333333/)
    expect(styles).toMatch(/--color-muted:\s*#666666/)
    expect(styles).toMatch(/--color-hairline:\s*#e2e8f0/)
    expect(styles).toMatch(/--color-disabled:\s*#e2e8f0/)
    expect(styles).toMatch(/--color-primary:\s*#1677c9/)
    expect(styles).toMatch(/--color-success:\s*#36b37e/)
    expect(styles).toMatch(/--color-warning:\s*#ff8c38/)
    expect(styles).toMatch(/--color-danger:\s*#e53935/)
  })

  it('把提醒、危急、成功和信息状态映射到各自语义色', () => {
    expect(componentStyles).toMatch(/\.inline-notice--warning\s*\{[^}]*color:\s*var\(--color-warning-text\)/s)
    expect(componentStyles).toMatch(/\.inline-notice--danger\s*\{[^}]*color:\s*var\(--color-danger-text\)/s)
    expect(componentStyles).toMatch(/\.inline-notice--success\s*\{[^}]*color:\s*var\(--color-success-text\)/s)
    expect(componentStyles).toMatch(/\.inline-notice--info\s*\{[^}]*color:\s*var\(--color-primary\)/s)
    expect(doctorStyles).toMatch(/\.doctor-status--priority\s*\{[^}]*color:\s*var\(--color-warning-text\)/s)
    expect(doctorStyles).toMatch(/\.doctor-status--emergency\s*\{[^}]*color:\s*var\(--color-danger-text\)/s)
    expect(doctorStyles).toMatch(/\.feedback-status\s*\{[^}]*color:\s*var\(--color-success-text\)/s)
    expect(doctorStyles).toMatch(/\.save-state--saved\s*\{[^}]*color:\s*var\(--color-success-text\)/s)
    expect(doctorStyles).toMatch(/\.doctor-appbar\s*\{[^}]*background:\s*var\(--color-primary\)/s)
  })

  it('活动样式中不再残留旧暖色主题', () => {
    const legacyColors = [
      '#e9e3d9', '#faf6ee', '#f2ece2', '#20231f', '#74756d', '#d7d0c5',
      '#355b51', '#dfe8e2', '#b9553d', '#f0dfd5', '#8e3028', '#f8f4ec',
      '#e7dfd4', '#a5a79f', '#38443f', '#3d413b', '#918f86', '#f2e9df',
      '#5e5a52', '#fbf8f2', '#5f5d57', '#f1e8dc', '#929087', '#aaa69b',
    ]

    for (const color of legacyColors) expect(activeStyles).not.toContain(color)
  })

  it('正文与主按钮达到可读对比度', () => {
    expect(contrast('333333', 'f7fafd')).toBeGreaterThanOrEqual(7)
    expect(contrast('ffffff', '1677c9')).toBeGreaterThanOrEqual(4.5)
  })
})
