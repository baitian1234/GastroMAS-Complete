function displayValue(question, value) {
  if (value === undefined || value === '' || (Array.isArray(value) && value.length === 0)) return '未填写'
  const labels = new Map(question.options.map((option) => [option.code, option.label]))
  if (Array.isArray(value)) return value.map((item) => labels.get(item) || item).join('、')
  return labels.get(value) || String(value)
}

Page({
  data: {
    rows: [],
    ready: false,
    busy: false,
    error: '',
    submitLabel: '生成导诊建议',
    canSubmit: false,
    missingRequiredStep: -1,
  },

  onLoad(options) {
    this.sessionId = options.sessionId || ''
  },

  onShow() {
    this.loadAnswers()
  },

  async loadAnswers() {
    const app = getApp()
    const loaded = await app.runSafely(async () => {
      const service = await app.ensureReady()
      await service.ensurePatientSession(this.sessionId)
      return Promise.all([
        service.getQuestionnaire(this.sessionId),
        service.getAnswers(this.sessionId),
      ])
    })
    if (!loaded) return
    const [questionnaire, answers] = loaded
    const answerMap = {}
    answers.forEach((answer) => { answerMap[answer.questionId] = answer.value })
    const questions = questionnaire.questions
    const missingRequiredStep = questions.findIndex((question) => {
      if (!question.required) return false
      const value = answerMap[question.id]
      return value === undefined
        || value === null
        || (typeof value === 'string' && !value.trim())
        || (Array.isArray(value) && value.length === 0)
    })
    this.setData({
      ready: true,
      canSubmit: missingRequiredStep === -1,
      missingRequiredStep,
      rows: questions.map((question, index) => ({
        id: question.id,
        index,
        label: question.label,
        value: displayValue(question, answerMap[question.id]),
        empty: answerMap[question.id] === undefined || answerMap[question.id] === '',
      })),
    })
  },

  editAnswer(event) {
    const step = event.currentTarget.dataset.step
    wx.redirectTo({
      url: `/pages/patient-triage/index?sessionId=${encodeURIComponent(this.sessionId)}&step=${step}`,
    })
  },

  async submit() {
    if (this.data.busy) return
    if (!this.data.canSubmit) {
      wx.redirectTo({
        url: `/pages/patient-triage/index?sessionId=${encodeURIComponent(this.sessionId)}&step=${this.data.missingRequiredStep}`,
      })
      return
    }
    this.setData({ busy: true, error: '' })
    const app = getApp()
    const submitted = await app.runSafely(async () => {
      const service = await app.ensureReady()
      return service.submitTriage(this.sessionId)
    }, '暂时无法生成导诊建议，你的回答已经保留。')
    if (submitted) {
      wx.redirectTo({ url: `/pages/patient-result/index?caseId=${encodeURIComponent(this.sessionId)}` })
      return
    }
    this.setData({
      busy: false,
      error: '服务暂时没有完成请求，请稍后再试。',
      submitLabel: '再试一次',
    })
  },
})
