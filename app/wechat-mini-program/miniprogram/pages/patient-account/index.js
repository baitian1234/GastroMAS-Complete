Page({
  data: {
    loading: true, starting: false, saving: false, profile: null, cases: [],
    editing: false, sexOptions: ['未知', '女', '男'], sexIndex: 0,
    editForm: {}, passwordForm: { currentPassword: '', newPassword: '', confirmPassword: '' },
  },
  onShow() { void this.load() },
  async load() {
    const app = getApp()
    const payload = await app.runSafely(async () => {
      const service = await app.ensureReady()
      const [profile, cases] = await Promise.all([
        service.getPatientProfile(), service.listPatientCases(),
      ])
      return { profile, cases: cases.map((item) => ({
        ...item,
        statusLabel: item.status === 'completed' ? '已完成接诊' : item.status === 'waiting' || item.status === 'needs_clinician_review' ? '等待医生接诊' : item.status === 'draft' ? '尚未提交' : '导诊处理中',
      })) }
    })
    this.setData({ loading: false, ...(payload || {}) })
  },
  openSettings() {
    const profile = this.data.profile
    if (!profile) return
    this.setData({
      editing: true,
      sexIndex: Math.max(0, this.data.sexOptions.indexOf(profile.sex)),
      editForm: {
        displayName: profile.displayName, phone: profile.phone,
        birthDate: profile.birthDate || '',
        emergencyContactName: profile.emergencyContactName || '',
        emergencyContactPhone: profile.emergencyContactPhone || '',
      },
      passwordForm: { currentPassword: '', newPassword: '', confirmPassword: '' },
    })
  },
  closeSettings() { this.setData({ editing: false }) },
  updateEditField(event) {
    this.setData({ [`editForm.${event.currentTarget.dataset.field}`]: event.detail.value })
  },
  updatePasswordField(event) {
    this.setData({ [`passwordForm.${event.currentTarget.dataset.field}`]: event.detail.value })
  },
  changeSex(event) { this.setData({ sexIndex: Number(event.detail.value) }) },
  async saveProfile() {
    if (this.data.saving) return
    this.setData({ saving: true })
    const updated = await getApp().runSafely(async () => {
      const service = await getApp().ensureReady()
      const form = this.data.editForm
      return service.updatePatientProfile({
        displayName: form.displayName, phone: form.phone,
        birthDate: form.birthDate || null,
        sex: this.data.sexOptions[this.data.sexIndex],
        emergencyContactName: form.emergencyContactName || null,
        emergencyContactPhone: form.emergencyContactPhone || null,
      })
    })
    this.setData({ saving: false, ...(updated ? { profile: updated } : {}) })
    if (updated) wx.showToast({ title: '资料已保存', icon: 'success' })
  },
  async changePassword() {
    const form = this.data.passwordForm
    if (!form.currentPassword || !form.newPassword || form.newPassword !== form.confirmPassword) {
      wx.showToast({ title: form.newPassword !== form.confirmPassword ? '两次密码不一致' : '请完整填写密码', icon: 'none' })
      return
    }
    this.setData({ saving: true })
    const changed = await getApp().runSafely(async () => {
      const service = await getApp().ensureReady()
      await service.changePatientPassword(form.currentPassword, form.newPassword)
      return true
    })
    this.setData({ saving: false })
    if (changed) {
      this.setData({ passwordForm: { currentPassword: '', newPassword: '', confirmPassword: '' } })
      wx.showToast({ title: '密码已更新', icon: 'success' })
    }
  },
  async start() {
    if (this.data.starting) return
    this.setData({ starting: true })
    const app = getApp()
    const caseId = await app.runSafely(async () => {
      const service = await app.ensureReady()
      return service.createOwnedSession()
    })
    this.setData({ starting: false })
    if (caseId) wx.navigateTo({ url: `/pages/patient-welcome/index?sessionId=${encodeURIComponent(caseId)}` })
  },
  async openCase(event) {
    const caseId = event.currentTarget.dataset.id
    const status = event.currentTarget.dataset.status
    if (status !== 'draft') {
      wx.navigateTo({ url: `/pages/patient-result/index?caseId=${encodeURIComponent(caseId)}` })
      return
    }
    const service = await getApp().ensureReady()
    const resume = service.getPatientResume()
    if (resume && resume.caseId === caseId && resume.currentQuestionId) {
      const questionnaire = await service.getQuestionnaire(caseId)
      const step = Math.max(0, questionnaire.questions.findIndex(
        (question) => question.id === resume.currentQuestionId,
      ))
      wx.navigateTo({ url: `/pages/patient-triage/index?sessionId=${encodeURIComponent(caseId)}&step=${step}` })
      return
    }
    wx.navigateTo({ url: `/pages/patient-welcome/index?sessionId=${encodeURIComponent(caseId)}` })
  },
  async logout() {
    const service = await getApp().ensureReady()
    await service.logoutPatient()
    wx.reLaunch({ url: '/pages/home/index' })
  },
})
