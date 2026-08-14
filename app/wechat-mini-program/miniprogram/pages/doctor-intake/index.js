const urgencyLabels = {
  routine: '常规接诊',
  priority: '建议优先处理',
  emergency: '紧急优先处理',
}

function navigateWithRecovery(page, url) {
  wx.navigateTo({
    url,
    fail: () => {
      page.setData({ busy: false })
      wx.showToast({ title: '页面暂时无法打开，请重试', icon: 'none' })
    },
  })
}

Page({
  data: {
    ready: false,
    caseData: {},
    urgencyLabel: '',
    primaryLabel: '开始接诊',
    evidenceOpen: false,
    hasEvidence: false,
    busy: false,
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
    const primaryLabels = {
      waiting: '开始接诊',
      needs_clinician_review: '开始复核接诊',
      in_consultation: '继续接诊',
      completed: '查看接诊结论',
    }
    const analysis = caseData.clinicalAnalysis
    this.setData({
      ready: true,
      caseData,
      urgencyLabel: urgencyLabels[caseData.urgency] || urgencyLabels.routine,
      primaryLabel: primaryLabels[caseData.status] || '开始接诊',
      busy: false,
      hasEvidence: Boolean(
        analysis.evidence.length || analysis.mechanisms.length || analysis.decisions.length,
      ),
    })
  },

  showEvidence() {
    this.setData({ evidenceOpen: true })
  },

  closeEvidence() {
    this.setData({ evidenceOpen: false })
  },

  backToQueue() {
    wx.navigateBack({ delta: 1 })
  },

  async primaryAction() {
    if (this.data.busy) return
    const status = this.data.caseData.status
    this.setData({ busy: true })
    if (status === 'completed') {
      navigateWithRecovery(
        this,
        `/pages/doctor-result/index?caseId=${encodeURIComponent(this.caseId)}`,
      )
      return
    }
    const app = getApp()
    if (status === 'waiting' || status === 'needs_clinician_review') {
      const started = await app.runSafely(() =>
        app.globalData.triageService.startConsultation(this.caseId),
      )
      if (!started) {
        this.setData({ busy: false })
        return
      }
    }
    navigateWithRecovery(
      this,
      `/pages/doctor-consultation/index?caseId=${encodeURIComponent(this.caseId)}`,
    )
  },
  async decline() {
    if (this.data.busy) return
    const confirmed = await new Promise((resolve) => wx.showModal({
      title: '无法接诊这位患者？', content: '确认后系统会尝试改派给其他符合条件的医生。',
      confirmText: '确认改派', confirmColor: '#e53935',
      success: (result) => resolve(Boolean(result.confirm)), fail: () => resolve(false),
    }))
    if (!confirmed) return
    this.setData({ busy: true })
    const app = getApp()
    const done = await app.runSafely(async () => {
      await app.globalData.triageService.declineCase(this.caseId, '当前排班无法接诊')
      return true
    })
    this.setData({ busy: false })
    if (done) wx.navigateBack({ delta: 1 })
  },
})
