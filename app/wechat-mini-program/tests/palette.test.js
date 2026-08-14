const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')

const root = path.join(__dirname, '..')

function read(relativePath) {
  return fs.readFileSync(path.join(root, relativePath), 'utf8')
}

function walk(directory) {
  return fs.readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const fullPath = path.join(directory, entry.name)
    return entry.isDirectory() ? walk(fullPath) : [fullPath]
  })
}

function rule(styles, selector) {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const match = styles.match(new RegExp(`${escaped}\\s*\\{([^}]*)\\}`, 'i'))
  assert.ok(match, `缺少样式规则：${selector}`)
  return match[1]
}

function luminance(hex) {
  const channels = hex.match(/[a-f\d]{2}/gi).map((value) => parseInt(value, 16) / 255)
  const linear = channels.map((value) => (
    value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4
  ))
  return linear[0] * 0.2126 + linear[1] * 0.7152 + linear[2] * 0.0722
}

function contrast(foreground, background) {
  const light = Math.max(luminance(foreground), luminance(background))
  const dark = Math.min(luminance(foreground), luminance(background))
  return (light + 0.05) / (dark + 0.05)
}

test('全局视觉使用医院提供的青蓝与中性色', () => {
  const appConfig = JSON.parse(read('miniprogram/app.json'))
  const styles = read('miniprogram/app.wxss').toLowerCase()

  assert.equal(appConfig.window.backgroundColor, '#F7FAFD')
  assert.equal(appConfig.window.navigationBarBackgroundColor, '#1677C9')
  assert.equal(appConfig.window.navigationBarTextStyle, 'white')
  assert.match(styles, /background:\s*#f7fafd/)
  assert.match(styles, /color:\s*#333333/)
  assert.match(rule(styles, '.primary-button'), /background:\s*#1677c9/)
  assert.match(rule(styles, '.primary-button[disabled]'), /background:\s*#e2e8f0/)
  assert.match(styles, /border-(?:top|bottom):\s*1rpx solid #e2e8f0/)
})

test('成功提醒危急三类状态使用各自语义色', () => {
  const noticeStyles = read('miniprogram/components/notice/index.wxss').toLowerCase()
  const noticeLogic = read('miniprogram/components/notice/index.js')
  const queueStyles = read('miniprogram/pages/doctor-queue/index.wxss').toLowerCase()
  const queueMarkup = read('miniprogram/pages/doctor-queue/index.wxml')
  const consultationStyles = read('miniprogram/pages/doctor-consultation/index.wxss').toLowerCase()
  const doctorResultStyles = read('miniprogram/pages/doctor-result/index.wxss').toLowerCase()
  const doctorResultMarkup = read('miniprogram/pages/doctor-result/index.wxml')
  const patientResultLogic = read('miniprogram/pages/patient-result/index.js')
  const intakeMarkup = read('miniprogram/pages/doctor-intake/index.wxml')

  assert.match(rule(noticeStyles, '.notice--success'), /border-top-color:\s*#36b37e/)
  assert.match(rule(noticeStyles, '.notice--warning'), /border-top-color:\s*#ff8c38/)
  assert.match(rule(noticeStyles, '.notice--risk'), /border-top-color:\s*#e53935/)
  assert.match(noticeLogic, /warning:\s*'!'/)

  assert.match(rule(queueStyles, '.queue-row__urgency--priority'), /#ff8c38/)
  assert.match(rule(queueStyles, '.queue-row__urgency--emergency'), /#e53935/)
  assert.match(rule(queueStyles, '.queue-row__status--completed'), /#36b37e/)
  assert.match(queueMarkup, /queue-row__status--\{\{item\.status\}\}/)

  assert.match(rule(consultationStyles, '.save-state--saved'), /#36b37e/)
  assert.match(rule(consultationStyles, '.save-state--pending'), /#ff8c38/)
  assert.match(rule(consultationStyles, '.save-state--failed'), /#e53935/)
  assert.match(doctorResultMarkup, /class="eyebrow doctor-result__completed"/)
  assert.match(rule(doctorResultStyles, '.doctor-result__completed'), /#36b37e/)
  assert.match(patientResultLogic, /priority:\s*\{[^}]*tone:\s*'warning'/)
  assert.match(intakeMarkup, /tone="\{\{caseData\.urgency === 'emergency' \? 'risk' : 'warning'\}\}"/)
})

test('旧暖色主题颜色不再残留', () => {
  const extensions = new Set(['.wxss', '.wxml', '.js', '.json'])
  const source = walk(path.join(root, 'miniprogram'))
    .filter((file) => extensions.has(path.extname(file)))
    .map((file) => fs.readFileSync(file, 'utf8'))
    .join('\n')
    .toLowerCase()
  const legacyColors = [
    '#faf6ee', '#20231f', '#74756d', '#d7d0c5', '#355b51', '#b9553d',
    '#8e3028', '#f8f4ec', '#f2ece2', '#caaea3', '#f7eee9', '#4f514b',
    '#aaa69b', '#8d8b83', '#929087', '#c8c0b5', '#353833',
  ]

  legacyColors.forEach((color) => assert.equal(source.includes(color), false, `仍存在旧颜色 ${color}`))
})

test('正文与主按钮达到高对比度要求', () => {
  assert.ok(contrast('333333', 'f7fafd') >= 7)
  assert.ok(contrast('ffffff', '1677c9') >= 4.5)
})
