const { formatLocalTimestamp } = require('../../domain/formatters')

const revisionLabels = {
  doctor_notes: '接诊记录',
  assessment: '初步判断',
  plan: '处置计划',
}

const consultationKeys = {
  doctor_notes: 'doctorNotes',
  assessment: 'assessment',
  plan: 'plan',
}

Page({
  data: {
    ready: false,
    caseData: {},
    revisions: [],
    editingField: '',
    editingLabel: '',
    revisionText: '',
    saving: false,
    error: '',
    feedbackCategory: 'helpful',
    feedbackTarget: 'analysis',
    feedbackComment: '',
    submittingFeedback: false,
    feedbackSent: false,
  },

  onLoad(options) {
    this.caseId = options.caseId || ''
  },

  onShow() {
    this.loadCase()
  },

  async loadCase() {
    const app = getApp()
    const caseData = await app.runSafely(() =>
      app.globalData.triageService.getDoctorCase(this.caseId),
    )
    if (!caseData) return
    const revisions = caseData.consultation.revisions.slice().reverse().map((item) => ({
      ...item,
      fieldLabel: revisionLabels[item.field] || item.field,
      time: formatLocalTimestamp(item.createdAt),
    }))
    this.setData({ ready: true, caseData, revisions })
  },

  copyResult() {
    const item = this.data.caseData
    const text = [
      `患者：${item.displayName}，${item.age} 岁，${item.sex}`,
      `主诉：${item.chiefComplaint}`,
      `初步判断：${item.consultation.assessment}`,
      `处置计划：${item.consultation.plan}`,
      item.consultation.doctorNotes ? `接诊记录：${item.consultation.doctorNotes}` : '',
    ].filter(Boolean).join('\n')
    wx.setClipboardData({
      data: text,
      success: () => wx.showToast({ title: '已复制', icon: 'success' }),
    })
  },

  beginRevision(event) {
    if (this.data.saving) return
    const field = event.currentTarget.dataset.field
    const label = revisionLabels[field] || '接诊内容'
    const key = consultationKeys[field]
    this.setData({
      editingField: field,
      editingLabel: label,
      revisionText: this.data.caseData.consultation[key] || '',
      error: '',
    })
  },

  onRevisionInput(event) {
    if (this.data.saving) return
    this.setData({ revisionText: event.detail.value, error: '' })
  },

  cancelRevision() {
    if (this.data.saving) return
    this.setData({ editingField: '', editingLabel: '', revisionText: '', error: '' })
  },

  async saveRevision() {
    if (this.data.saving) return
    const field = this.data.editingField
    const next = this.data.revisionText.trim()
    if (!next) {
      this.setData({ error: '修订内容不能为空' })
      return
    }
    this.setData({ saving: true, error: '' })
    const app = getApp()
    const updated = await app.runSafely(() =>
      app.globalData.triageService.saveRevision(
        this.caseId,
        field,
        next,
      ),
    )
    if (updated) {
      this.setData({ editingField: '', editingLabel: '', revisionText: '', saving: false })
      await this.loadCase()
      wx.showToast({ title: '修订已保存', icon: 'success' })
      return
    }
    this.setData({ saving: false })
  },

  selectFeedbackCategory(event) {
    if (this.data.submittingFeedback) return
    this.setData({ feedbackCategory: event.currentTarget.dataset.category, feedbackSent: false })
  },

  selectFeedbackTarget(event) {
    if (this.data.submittingFeedback) return
    this.setData({ feedbackTarget: event.currentTarget.dataset.target, feedbackSent: false })
  },

  onFeedbackInput(event) {
    if (this.data.submittingFeedback) return
    this.setData({ feedbackComment: event.detail.value, feedbackSent: false })
  },

  async submitFeedback() {
    if (this.data.submittingFeedback) return
    const comment = this.data.feedbackComment.trim()
    if (!comment) {
      wx.showToast({ title: '请补充一句反馈说明', icon: 'none' })
      return
    }
    this.setData({ submittingFeedback: true })
    const app = getApp()
    const saved = await app.runSafely(async () => {
      const service = await app.ensureReady()
      return service.submitFeedback(this.caseId, {
        category: this.data.feedbackCategory,
        target: this.data.feedbackTarget,
        comment,
      })
    }, '反馈暂时没有提交成功，请稍后再试。')
    this.setData({
      submittingFeedback: false,
      feedbackSent: Boolean(saved),
      feedbackComment: saved ? '' : this.data.feedbackComment,
    })
    if (saved) wx.showToast({ title: '反馈已记录', icon: 'success' })
  },

  backToQueue() {
    wx.reLaunch({ url: '/pages/doctor-queue/index' })
  },
})
