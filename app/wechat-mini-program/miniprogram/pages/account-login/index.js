Page({
  data: {
    role: 'patient', mode: 'login', busy: false,
    username: '', password: '', displayName: '', phone: '', birthDate: '', sex: '未知',
    licenseNumber: '', departmentCode: 'gastroenterology', title: '',
    specialties: '', bio: '', registrationCode: '',
    sexes: ['未知', '女', '男'],
    departments: [
      { code: 'gastroenterology', label: '消化内科' }, { code: 'general_surgery', label: '普通外科' },
      { code: 'pediatric_surgery', label: '小儿外科' }, { code: 'emergency', label: '急诊科' },
      { code: 'general_medicine', label: '全科医学' },
    ],
  },
  onLoad(query) {
    const role = query && query.role === 'doctor' ? 'doctor' : 'patient'
    wx.setNavigationBarTitle({ title: role === 'doctor' ? '医生账号' : '患者账号' })
    this.setData({ role })
  },
  setMode(event) { this.setData({ mode: event.currentTarget.dataset.mode }) },
  input(event) { this.setData({ [event.currentTarget.dataset.field]: event.detail.value }) },
  chooseSex(event) { this.setData({ sex: this.data.sexes[Number(event.detail.value)] || '未知' }) },
  chooseDepartment(event) {
    const selected = this.data.departments[Number(event.detail.value)]
    if (selected) this.setData({ departmentCode: selected.code })
  },
  async submit() {
    if (this.data.busy) return
    this.setData({ busy: true })
    const app = getApp()
    const result = await app.runSafely(async () => {
      const service = await app.ensureReady()
      if (this.data.role === 'patient') {
        if (this.data.mode === 'register') await service.registerPatient({
          username: this.data.username, password: this.data.password,
          displayName: this.data.displayName, phone: this.data.phone,
          birthDate: this.data.birthDate || null, sex: this.data.sex,
        })
        else await service.loginPatient(this.data.username, this.data.password)
        await service.getPatientProfile()
        return '/pages/patient-account/index'
      }
      if (this.data.mode === 'register') await service.registerDoctor({
        username: this.data.username, password: this.data.password,
        displayName: this.data.displayName, phone: this.data.phone,
        licenseNumber: this.data.licenseNumber, departmentCode: this.data.departmentCode,
        title: this.data.title,
        specialties: this.data.specialties.split(/[，,]/).map((item) => item.trim()).filter(Boolean),
        bio: this.data.bio, registrationCode: this.data.registrationCode,
      })
      else await service.loginDoctorAccount(this.data.username, this.data.password)
      await service.getDoctorProfile()
      return '/pages/doctor-queue/index'
    }, '账号信息有误，请检查后重试。')
    this.setData({ busy: false })
    if (result) wx.redirectTo({ url: result })
  },
})
