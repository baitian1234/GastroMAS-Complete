function validateAnswer(required, value) {
  if (!required) return null
  if (value === undefined || value === null) return '请完成当前问题'
  if (typeof value === 'string' && value.trim() === '') return '请完成当前问题'
  if (Array.isArray(value) && value.length === 0) return '请完成当前问题'
  return null
}

function validateConsultation(record) {
  if (!record || !String(record.assessment || '').trim() || !String(record.plan || '').trim()) {
    return '请先填写初步判断和处置计划'
  }
  return null
}

module.exports = {
  validateAnswer,
  validateConsultation,
}
