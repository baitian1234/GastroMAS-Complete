const test = require('node:test')
const assert = require('node:assert/strict')

const { validateAnswer, validateConsultation } = require('../miniprogram/domain/validation')
const { formatLocalTime, formatLocalTimestamp } = require('../miniprogram/domain/formatters')

test('必答问题拒绝空值，可选问题允许留空', () => {
  assert.equal(validateAnswer(true, undefined), '请完成当前问题')
  assert.equal(validateAnswer(true, '   '), '请完成当前问题')
  assert.equal(validateAnswer(true, []), '请完成当前问题')
  assert.equal(validateAnswer(false, ''), null)
  assert.equal(validateAnswer(true, ['以上均无']), null)
})

test('完成接诊前必须有初步判断和处置计划', () => {
  assert.equal(
    validateConsultation({ assessment: '', plan: '复诊', doctorNotes: '' }),
    '请先填写初步判断和处置计划',
  )
  assert.equal(
    validateConsultation({ assessment: '功能性消化不良可能', plan: '完善检查', doctorNotes: '' }),
    null,
  )
})

test('UTC 时间按设备本地时区展示，不直接截取 ISO 字符串', () => {
  const value = formatLocalTimestamp('2026-07-11T03:12:00.000Z')
  const expected = new Date('2026-07-11T03:12:00.000Z')
  const pad = (number) => String(number).padStart(2, '0')
  assert.equal(
    value,
    `${expected.getFullYear()}-${pad(expected.getMonth() + 1)}-${pad(expected.getDate())} ${pad(expected.getHours())}:${pad(expected.getMinutes())}`,
  )
  assert.equal(formatLocalTimestamp('not-a-date'), '')
  assert.equal(
    formatLocalTime('2026-07-11T03:12:00.000Z'),
    `${pad(expected.getHours())}:${pad(expected.getMinutes())}`,
  )
})
