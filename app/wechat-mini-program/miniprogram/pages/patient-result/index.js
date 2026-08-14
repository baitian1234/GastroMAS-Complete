const urgencyCopy = {
  routine: { label: '常规安排', tone: 'info', noticeTitle: '请留意症状变化' },
  priority: { label: '建议优先', tone: 'warning', noticeTitle: '建议尽快就医' },
  emergency: { label: '紧急处理', tone: 'risk', noticeTitle: '请立即行动' },
}

const stageLabels = {
  queued: '已进入分析队列',
  analyzing: '正在整理患者信息',
  finalizing: '正在生成导诊建议',
  succeeded: '分析已完成',
  failed: '分析未完成',
  cancelled: '分析已取消',
}

Page({
  data: {
    ready: false,
    result: {},
    urgencyLabel: '',
    tone: 'info',
    noticeTitle: '',
    busy: false,
    analyzing: true,
    analysisLabel: '正在读取分析进度',
    progress: 0,
    canRetry: false,
    assignment: null,
  },

  onLoad(options) {
    this.caseId = options.caseId || ''
    this.pollTimer = null
    this.pollAttempt = 0
    this.closed = false
    this.visible = true
    this.loadResult()
  },

  async loadResult() {
    const app = getApp()
    const result = await app.runSafely(async () => {
      const service = await app.ensureReady()
      await service.ensurePatientSession(this.caseId)
      return service.getPatientCase(this.caseId)
    })
    if (!result || this.closed) return
    this.renderCase(result)
    if (result.analysisStatus === 'succeeded') {
      const service = await app.ensureReady()
      const assignment = await app.runSafely(() => service.getCaseAssignment(this.caseId))
      if (assignment) this.setData({ assignment })
    }
    if (result.job && ['queued', 'running'].includes(result.job.status)) {
      this.schedulePoll(result.job.id, 0)
    }
  },

  renderCase(result) {
    const copy = urgencyCopy[result.urgency] || urgencyCopy.routine
    const hasRouting = Boolean(result.action && result.department)
    const failed = result.analysisStatus === 'failed' || result.analysisStatus === 'cancelled'
    this.setData({
      ready: hasRouting,
      result,
      urgencyLabel: copy.label,
      tone: copy.tone,
      noticeTitle: copy.noticeTitle,
      analyzing: ['queued', 'running'].includes(result.analysisStatus),
      analysisLabel: failed ? '本次分析没有完成' : this.data.analysisLabel,
      progress: result.job ? result.job.progress : this.data.progress,
      canRetry: failed && Boolean(result.job),
    })
  },

  schedulePoll(jobId, delay) {
    this.cancelPoll()
    if (this.closed || !this.visible) return
    this.pollTimer = setTimeout(() => this.pollJob(jobId), delay)
  },

  async pollJob(jobId) {
    if (this.closed) return
    const app = getApp()
    const job = await app.runSafely(async () => {
      const service = await app.ensureReady()
      return service.getAnalysisJob(jobId)
    }, '暂时无法刷新分析进度，请稍后重试。')
    if (!job || this.closed) {
      if (!this.closed && this.visible) {
        const delay = Math.min(4000, 1000 * (this.pollAttempt + 1))
        this.pollAttempt += 1
        this.schedulePoll(jobId, delay)
      }
      return
    }
    this.setData({
      analysisLabel: stageLabels[job.stage] || '正在分析',
      progress: job.progress,
      analyzing: ['queued', 'running'].includes(job.status),
      canRetry: ['failed', 'cancelled'].includes(job.status),
    })
    if (job.status === 'succeeded') {
      this.pollAttempt = 0
      await this.loadResult()
      return
    }
    if (['failed', 'cancelled'].includes(job.status)) return
    const delays = [800, 1200, 1800, 2500, 4000]
    const delay = delays[Math.min(this.pollAttempt, delays.length - 1)]
    this.pollAttempt += 1
    this.schedulePoll(jobId, delay)
  },

  async retry() {
    if (this.data.busy || !this.data.result.job) return
    this.setData({ busy: true, canRetry: false, analysisLabel: '正在重新提交分析' })
    const app = getApp()
    const result = await app.runSafely(async () => {
      const service = await app.ensureReady()
      return service.retryAnalysis(this.data.result.job.id)
    }, '暂时无法重新提交，请先刷新状态后再试。')
    this.setData({ busy: false })
    if (!result) {
      this.setData({ canRetry: true })
      return
    }
    this.pollAttempt = 0
    this.renderCase(result)
    if (result.job) this.schedulePoll(result.job.id, 0)
  },

  async finish() {
    this.cancelPoll()
    wx.redirectTo({ url: '/pages/patient-account/index' })
  },

  async startAgain() {
    if (this.data.busy) return
    this.cancelPoll()
    this.setData({ busy: true })
    const app = getApp()
    const sessionId = await app.runSafely(async () => {
      const service = await app.ensureReady()
      return service.createOwnedSession()
    })
    if (sessionId) {
      wx.redirectTo({ url: `/pages/patient-welcome/index?sessionId=${encodeURIComponent(sessionId)}` })
    }
    this.setData({ busy: false })
  },

  cancelPoll() {
    if (this.pollTimer) clearTimeout(this.pollTimer)
    this.pollTimer = null
  },

  onShow() {
    this.visible = true
    const job = this.data.result && this.data.result.job
    if (job && ['queued', 'running'].includes(job.status)) {
      this.schedulePoll(job.id, 0)
    }
  },

  onHide() {
    this.visible = false
    this.cancelPoll()
  },

  onUnload() {
    this.closed = true
    this.visible = false
    this.cancelPoll()
  },
})
