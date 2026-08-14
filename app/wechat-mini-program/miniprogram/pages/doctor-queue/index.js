const { formatLocalTime } = require('../../domain/formatters')

const urgencyLabels = {
  routine: '常规',
  priority: '优先',
  emergency: '紧急',
}

const statusLabels = {
  waiting: '待接诊',
  needs_clinician_review: '需医生复核',
  in_consultation: '接诊中',
  completed: '已完成',
}

Page({
  data: {
    allCases: [],
    visibleCases: [],
    filter: 'all',
    ready: false,
    currentCaseId: '',
    profile: null,
    editingProfile: false,
    savingProfile: false,
    profileForm: {},
    passwordForm: { currentPassword: '', newPassword: '', confirmPassword: '' },
  },

  onShow() {
    this.loadQueue()
  },

  async loadQueue() {
    const app = getApp()
    const service = await app.ensureReady()
    if (!service.hasDoctorSession()) {
      wx.reLaunch({ url: '/pages/home/index' })
      return
    }
    const payload = await app.runSafely(async () => ({
      profile: await service.getDoctorProfile(),
      cases: await service.listDoctorCases(),
    }))
    if (!payload) return
    const { cases, profile } = payload
    const allCases = cases.map((item) => ({
      ...item,
      time: formatLocalTime(item.createdAt),
      urgencyLabel: urgencyLabels[item.urgency] || '常规',
      statusLabel: statusLabels[item.status] || item.status,
      isPriority: item.urgency === 'priority' || item.urgency === 'emergency',
    }))
    this.setData({ allCases, profile, ready: true })
    this.applyFilter(this.data.filter, allCases)
  },

  setFilter(event) {
    const filter = event.currentTarget.dataset.filter
    this.applyFilter(filter, this.data.allCases)
  },

  applyFilter(filter, allCases) {
    const visibleCases = filter === 'priority'
      ? allCases.filter((item) => item.isPriority)
      : allCases
    this.setData({ filter, visibleCases })
  },

  openCase(event) {
    const caseId = event.currentTarget.dataset.id
    const status = event.currentTarget.dataset.status
    this.setData({ currentCaseId: caseId })
    const target = status === 'completed' ? 'doctor-result' : 'doctor-intake'
    wx.navigateTo({ url: `/pages/${target}/index?caseId=${encodeURIComponent(caseId)}` })
  },

  async backHome() {
    const app = getApp()
    await app.runSafely(() => app.globalData.triageService.logoutDoctor())
    wx.reLaunch({ url: '/pages/home/index' })
  },
  async toggleAvailability() {
    const profile = this.data.profile
    if (!profile || profile.verificationStatus !== 'approved') return
    const app = getApp()
    const updated = await app.runSafely(async () => {
      const service = await app.ensureReady()
      return service.updateDoctorProfile({
        displayName: profile.displayName, phone: profile.phone, title: profile.title,
        specialties: profile.specialties, bio: profile.bio,
        acceptingCases: !profile.acceptingCases, maxActiveCases: profile.maxActiveCases,
      })
    })
    if (updated) { this.setData({ profile: updated }); await this.loadQueue() }
  },
  openProfile() {
    const profile = this.data.profile
    if (!profile) return
    this.setData({
      editingProfile: true,
      profileForm: {
        displayName: profile.displayName, phone: profile.phone, title: profile.title,
        specialties: profile.specialties.join('、'), bio: profile.bio,
        maxActiveCases: String(profile.maxActiveCases),
      },
      passwordForm: { currentPassword: '', newPassword: '', confirmPassword: '' },
    })
  },
  closeProfile() { this.setData({ editingProfile: false }) },
  updateProfileField(event) {
    this.setData({ [`profileForm.${event.currentTarget.dataset.field}`]: event.detail.value })
  },
  updatePasswordField(event) {
    this.setData({ [`passwordForm.${event.currentTarget.dataset.field}`]: event.detail.value })
  },
  async saveProfile() {
    const profile = this.data.profile
    if (!profile || this.data.savingProfile) return
    this.setData({ savingProfile: true })
    const updated = await getApp().runSafely(async () => {
      const service = await getApp().ensureReady()
      const form = this.data.profileForm
      return service.updateDoctorProfile({
        displayName: form.displayName, phone: form.phone, title: form.title,
        specialties: form.specialties.split(/[、,，]/).map((item) => item.trim()).filter(Boolean),
        bio: form.bio, acceptingCases: profile.acceptingCases,
        maxActiveCases: Number(form.maxActiveCases),
      })
    })
    this.setData({ savingProfile: false, ...(updated ? { profile: updated } : {}) })
    if (updated) wx.showToast({ title: '资料已保存', icon: 'success' })
  },
  async changePassword() {
    const form = this.data.passwordForm
    if (!form.currentPassword || !form.newPassword || form.newPassword !== form.confirmPassword) {
      wx.showToast({ title: form.newPassword !== form.confirmPassword ? '两次密码不一致' : '请完整填写密码', icon: 'none' })
      return
    }
    this.setData({ savingProfile: true })
    const changed = await getApp().runSafely(async () => {
      const service = await getApp().ensureReady()
      await service.changeDoctorPassword(form.currentPassword, form.newPassword)
      return true
    })
    this.setData({ savingProfile: false })
    if (changed) {
      this.setData({ passwordForm: { currentPassword: '', newPassword: '', confirmPassword: '' } })
      wx.showToast({ title: '密码已更新', icon: 'success' })
    }
  },
})
