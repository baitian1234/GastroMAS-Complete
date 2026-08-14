function answersToMap(answers) {
  const result = {}
  answers.forEach((answer) => { result[answer.questionId] = answer.value })
  return result
}

function answerError(question, value) {
  const missing = value === undefined
    || value === null
    || (typeof value === 'string' && !value.trim())
    || (Array.isArray(value) && value.length === 0)
  if (question.required && missing) return '请先完成这一项'
  if (question.type === 'integer' && !missing) {
    const parsed = Number(value)
    if (!Number.isSafeInteger(parsed) || parsed < 0 || parsed > 150) return '请输入 0–150 之间的周岁年龄'
  }
  return ''
}

Page({
  data: {
    ready: false,
    question: {},
    step: 0,
    total: 0,
    progressPercent: 0,
    currentValue: '',
    options: [],
    error: '',
    busy: false,
    focusText: false,
    nextLabel: '继续',
    emergencyActive: false,
  },

  onLoad(options) {
    this.sessionId = options.sessionId || ''
    this.requestedStep = Number.parseInt(options.step || '0', 10)
    this.answersMap = {}
    this.questions = []
    this.finalized = false
    this.loadQuestionnaireAndAnswers()
  },

  async loadQuestionnaireAndAnswers() {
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
    this.questions = questionnaire.questions
    this.answersMap = answersToMap(answers)
    const maximum = Math.max(0, this.questions.length - 1)
    const requested = Number.isFinite(this.requestedStep) ? this.requestedStep : 0
    this.renderStep(Math.max(0, Math.min(maximum, requested)))
  },

  renderStep(step) {
    this.currentStep = step
    const question = this.questions[step]
    if (!question) return
    const fallback = question.type === 'multi' ? [] : ''
    const value = this.answersMap[question.id] === undefined ? fallback : this.answersMap[question.id]
    const selectedValues = Array.isArray(value) ? value : []
    const options = question.options.map((option) => ({
      ...option,
      selected: question.type === 'multi'
        ? selectedValues.includes(option.code)
        : value === option.code,
    }))
    this.setData({
      ready: true,
      question,
      step,
      total: this.questions.length,
      progressPercent: Math.round(((step + 1) / this.questions.length) * 100),
      currentValue: value,
      options,
      error: '',
      focusText: false,
      nextLabel: step === this.questions.length - 1 ? '检查回答' : '继续',
    })
    getApp().ensureReady().then((service) => {
      service.setCurrentQuestion(this.sessionId, question.id)
    }).catch(() => {})
    wx.pageScrollTo({ scrollTop: 0, duration: 0 })
  },

  onTextInput(event) {
    const value = event.detail.value
    this.answersMap[this.data.question.id] = value
    this.setData({ currentValue: value, error: '' })
  },

  onIntegerInput(event) {
    const raw = String(event.detail.value || '').replace(/\D/g, '').slice(0, 3)
    this.answersMap[this.data.question.id] = raw
    this.setData({ currentValue: raw, error: '' })
  },

  selectSingle(event) {
    const code = event.currentTarget.dataset.code
    this.answersMap[this.data.question.id] = code
    this.setData({
      currentValue: code,
      options: this.data.options.map((item) => ({ ...item, selected: item.code === code })),
      error: '',
    })
  },

  toggleMulti(event) {
    const code = event.currentTarget.dataset.code
    const selected = this.data.options.find((option) => option.code === code)
    const current = Array.isArray(this.data.currentValue) ? this.data.currentValue.slice() : []
    const exclusiveCodes = this.data.options.filter((option) => option.exclusive).map((option) => option.code)
    let next
    if (selected && selected.exclusive) {
      next = current.includes(code) ? [] : [code]
    } else {
      const ordinary = current.filter((item) => !exclusiveCodes.includes(item))
      next = ordinary.includes(code)
        ? ordinary.filter((item) => item !== code)
        : ordinary.concat(code)
    }
    this.answersMap[this.data.question.id] = next
    this.setData({
      currentValue: next,
      options: this.data.options.map((item) => ({ ...item, selected: next.includes(item.code) })),
      error: '',
    })
  },

  buildAnswers() {
    return this.questions.reduce((result, question) => {
      let value = this.answersMap[question.id]
      const missing = value === undefined
        || (typeof value === 'string' && !value.trim())
        || (Array.isArray(value) && value.length === 0)
      if (missing && !question.required) return result
      if (question.type === 'integer' && !missing) value = Number(value)
      result.push({ questionId: question.id, value })
      return result
    }, [])
  },

  async persistAnswers() {
    const service = await getApp().ensureReady()
    return service.saveAnswers(this.sessionId, this.buildAnswers())
  },

  async next() {
    if (this.data.busy) return
    const question = this.data.question
    const value = this.answersMap[question.id]
    const message = answerError(question, value)
    if (message) {
      this.setData({ error: message, focusText: question.type === 'text' || question.type === 'integer' })
      return
    }
    const optionByCode = new Map(question.options.map((option) => [option.code, option]))
    const hasEmergency = Array.isArray(value)
      && value.some((code) => optionByCode.get(code) && optionByCode.get(code).emergency)
    if (question.options.some((option) => option.emergency)) {
      this.setData({ emergencyActive: hasEmergency })
    }
    if (hasEmergency) showEmergencyNotice()
    this.setData({ busy: true, error: '' })
    const app = getApp()
    const saved = await app.runSafely(() => this.persistAnswers())
    if (!saved) {
      this.setData({ busy: false })
      return
    }
    if (this.currentStep === this.questions.length - 1) {
      this.finalized = true
      wx.redirectTo({ url: `/pages/patient-review/index?sessionId=${encodeURIComponent(this.sessionId)}` })
      return
    }
    this.renderStep(this.currentStep + 1)
    this.setData({ busy: false })
  },

  async back() {
    if (this.data.busy) return
    if (this.currentStep === 0) {
      wx.navigateBack({ delta: 1 })
      return
    }
    await getApp().runSafely(() => this.persistAnswers())
    this.renderStep(this.currentStep - 1)
  },

  onHide() {
    if (!this.data.ready || this.finalized || !this.sessionId) return
    this.persistAnswers().catch(() => {})
  },
})

function showEmergencyNotice() {
  return new Promise((resolve) => {
    wx.showModal({
      title: '请立即关注安全',
      content: '你选择了需要紧急处理的信号。如症状正在持续或加重，请立即呼叫急救或前往急诊；页面会继续补充必要信息供医生查看。',
      showCancel: false,
      confirmText: '继续补充',
      confirmColor: '#e53935',
      complete: resolve,
    })
  })
}
