const { validateConsultation } = require('../../domain/validation')

Page({
  data: {
    ready: false,
    caseData: {},
    doctorNotes: '',
    assessment: '',
    plan: '',
    saveState: '尚未修改',
    saveTone: 'idle',
    error: '',
    completing: false,
  },

  onLoad(options) {
    this.caseId = options.caseId || ''
    this.saveTimer = null
    this.savePromise = Promise.resolve()
    this.completing = false
    this.dirty = false
    this.loadCase()
  },

  async loadCase() {
    const app = getApp()
    let caseData = await app.runSafely(() =>
      app.globalData.triageService.getDoctorCase(this.caseId),
    )
    if (!caseData) return
    if (caseData.status === 'waiting' || caseData.status === 'needs_clinician_review') {
      caseData = await app.runSafely(() =>
        app.globalData.triageService.startConsultation(this.caseId),
      )
    }
    if (!caseData) return
    if (caseData.status === 'completed') {
      wx.redirectTo({ url: `/pages/doctor-result/index?caseId=${encodeURIComponent(this.caseId)}` })
      return
    }
    this.dirty = false
    this.setData({
      ready: true,
      caseData,
      doctorNotes: caseData.consultation.doctorNotes,
      assessment: caseData.consultation.assessment,
      plan: caseData.consultation.plan,
      saveState: caseData.consultation.savedAt ? '已保存' : '尚未修改',
      saveTone: caseData.consultation.savedAt ? 'saved' : 'idle',
    })
  },

  onFieldInput(event) {
    if (this.completing || this.data.completing) return
    const field = event.currentTarget.dataset.field
    const value = event.detail.value
    this.dirty = true
    this.setData({ [field]: value, error: '', saveState: '等待保存', saveTone: 'pending' })
    this.scheduleSave()
  },

  scheduleSave() {
    if (this.saveTimer) clearTimeout(this.saveTimer)
    this.saveTimer = setTimeout(() => {
      this.saveTimer = null
      this.persistDraft()
    }, 650)
  },

  currentPatch() {
    return {
      doctorNotes: this.data.doctorNotes,
      assessment: this.data.assessment,
      plan: this.data.plan,
    }
  },

  async persistDraft(silent = false) {
    if (!this.data.ready || this.completing || !this.dirty) return null
    const patch = this.currentPatch()
    this.dirty = false
    if (!silent) this.setData({ saveState: '正在保存', saveTone: 'saving' })
    this.savePromise = (this.savePromise || Promise.resolve()).then(async () => {
      try {
        const app = getApp()
        const service = typeof app.ensureReady === 'function'
          ? await app.ensureReady()
          : app.globalData.triageService
        let saved
        try {
          saved = await service.saveConsultation(this.caseId, patch)
        } catch (error) {
          if (!error || !['VERSION_CONFLICT', 'PRECONDITION_FAILED'].includes(error.code)) {
            throw error
          }
          await service.refreshDoctorCase(this.caseId)
          saved = await service.saveConsultation(this.caseId, patch)
        }
        if (!silent) {
          if (this.dirty) {
            this.setData({ caseData: saved, saveState: '等待保存', saveTone: 'pending' })
          } else {
            this.setData({ caseData: saved, saveState: '已保存', saveTone: 'saved' })
          }
        }
        return saved
      } catch (error) {
        this.dirty = true
        if (error && ['AUTHENTICATION_REQUIRED', 'AUTHENTICATION_FAILED'].includes(error.code)) {
          await getApp().runSafely(() => Promise.reject(error))
          return null
        }
        if (!silent) this.setData({ saveState: '保存失败', saveTone: 'failed' })
        return null
      }
    })
    return this.savePromise
  },

  flushPendingDraft() {
    if (this.saveTimer) {
      clearTimeout(this.saveTimer)
      this.saveTimer = null
    }
    return this.persistDraft(true)
  },

  async complete() {
    if (this.completing || this.data.completing) return
    const patch = this.currentPatch()
    const message = validateConsultation(patch)
    if (message) {
      this.setData({ error: message })
      return
    }

    if (this.saveTimer) {
      clearTimeout(this.saveTimer)
      this.saveTimer = null
    }
    this.completing = true
    this.dirty = false
    this.setData({ completing: true, error: '', saveState: '正在保存', saveTone: 'saving' })
    const app = getApp()
    try {
      await this.savePromise
      const service = await app.ensureReady()
      await service.completeConsultation(this.caseId, patch)
      wx.redirectTo({ url: `/pages/doctor-result/index?caseId=${encodeURIComponent(this.caseId)}` })
    } catch (error) {
      this.completing = false
      if (error && ['AUTHENTICATION_REQUIRED', 'AUTHENTICATION_FAILED'].includes(error.code)) {
        await app.runSafely(() => Promise.reject(error))
        this.setData({ completing: false })
        return
      }
      if (error && ['VERSION_CONFLICT', 'PRECONDITION_FAILED'].includes(error.code)) {
        const service = await app.ensureReady()
        await app.runSafely(() => service.refreshDoctorCase(this.caseId))
      }
      this.setData({
        completing: false,
        saveState: '保存失败',
        saveTone: 'failed',
        error: '暂时无法完成接诊，请检查网络与病例状态后再试。',
      })
    }
  },

  backToIntake() {
    wx.navigateBack({ delta: 1 })
  },

  onHide() {
    this.flushPromise = this.flushPendingDraft()
  },

  onUnload() {
    this.flushPendingDraft()
  },
})
