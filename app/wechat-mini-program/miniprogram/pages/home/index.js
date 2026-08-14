Page({
  data: {
    loadingRole: '',
  },

  async enterPatient() {
    if (this.data.loadingRole) return
    wx.navigateTo({ url: '/pages/account-login/index?role=patient' })
  },

  async enterDoctor() {
    if (this.data.loadingRole) return
    wx.navigateTo({ url: '/pages/account-login/index?role=doctor' })
  },
})
