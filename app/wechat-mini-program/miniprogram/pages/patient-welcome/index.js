Page({
  data: {
    sessionId: '',
  },

  onLoad(options) {
    this.setData({ sessionId: options.sessionId || '' })
  },

  start() {
    if (!this.data.sessionId) {
      wx.showToast({ title: '未找到本次导诊', icon: 'none' })
      return
    }
    wx.redirectTo({
      url: `/pages/patient-triage/index?sessionId=${encodeURIComponent(this.data.sessionId)}&step=0`,
    })
  },
})
