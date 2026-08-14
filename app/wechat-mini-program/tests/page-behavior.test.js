const test = require('node:test')
const assert = require('node:assert/strict')

function loadPage(relativePath) {
  let definition
  global.Page = (value) => {
    definition = value
  }
  const resolved = require.resolve(relativePath)
  delete require.cache[resolved]
  require(relativePath)
  return definition
}

test('首次开始接诊时保留接诊稿页面用于返回', async () => {
  const page = loadPage('../miniprogram/pages/doctor-intake/index')
  let navigateUrl = ''
  let redirectCalls = 0
  let startCalls = 0
  global.getApp = () => ({
    globalData: {
      triageService: {
        async startConsultation() {
          startCalls += 1
          return { status: 'in_consultation' }
        },
      },
    },
    async runSafely(task) {
      return task()
    },
  })
  global.wx = {
    navigateTo(options) {
      navigateUrl = options.url
    },
    redirectTo() {
      redirectCalls += 1
    },
  }
  const context = {
    caseId: 'case-1',
    data: { busy: false, caseData: { status: 'waiting' } },
    setData() {},
  }

  await page.primaryAction.call(context)
  assert.equal(navigateUrl, '/pages/doctor-consultation/index?caseId=case-1')
  assert.equal(redirectCalls, 0)
  assert.equal(startCalls, 1)
})

test('继续接诊时仍使用普通入栈导航并保留接诊稿', async () => {
  const page = loadPage('../miniprogram/pages/doctor-intake/index')
  let navigateUrl = ''
  let redirectCalls = 0
  global.getApp = () => ({ globalData: { triageService: {} } })
  global.wx = {
    navigateTo(options) {
      navigateUrl = options.url
    },
    redirectTo() {
      redirectCalls += 1
    },
  }
  const context = {
    caseId: 'case-resume',
    data: { busy: false, caseData: { status: 'in_consultation' } },
    setData() {},
  }

  await page.primaryAction.call(context)

  assert.equal(navigateUrl, '/pages/doctor-consultation/index?caseId=case-resume')
  assert.equal(redirectCalls, 0)
})

test('接诊页返回动作使用标准页面回退', () => {
  const page = loadPage('../miniprogram/pages/doctor-consultation/index')
  let delta = 0
  global.wx = {
    navigateBack(options) {
      delta = options.delta
    },
  }

  page.backToIntake.call({})

  assert.equal(delta, 1)
})

test('从接诊页返回接诊稿后恢复可操作状态', async () => {
  const page = loadPage('../miniprogram/pages/doctor-intake/index')
  global.getApp = () => ({
    globalData: {
      triageService: {
        async getDoctorCase() {
          return {
            id: 'case-back',
            status: 'in_consultation',
            urgency: 'routine',
            clinicalAnalysis: { evidence: [], mechanisms: [], decisions: [] },
          }
        },
      },
    },
    async runSafely(task) {
      return task()
    },
  })
  const context = {
    caseId: 'case-back',
    data: { busy: true },
    setData(patch) {
      Object.assign(this.data, patch)
    },
  }

  await page.loadCase.call(context)

  assert.equal(context.data.busy, false)
  assert.equal(context.data.primaryLabel, '继续接诊')
})

test('完成接诊期间忽略迟到的输入事件', () => {
  const page = loadPage('../miniprogram/pages/doctor-consultation/index')
  let updates = 0
  let schedules = 0
  const context = {
    completing: true,
    data: { completing: true },
    setData() {
      updates += 1
    },
    scheduleSave() {
      schedules += 1
    },
  }

  page.onFieldInput.call(context, {
    currentTarget: { dataset: { field: 'assessment' } },
    detail: { value: '不应写入的新内容' },
  })

  assert.equal(updates, 0)
  assert.equal(schedules, 0)
})

test('接诊页隐藏时立即保存尚未落盘的草稿', async () => {
  const page = loadPage('../miniprogram/pages/doctor-consultation/index')
  let savedCaseId = ''
  let savedPatch = null
  global.getApp = () => ({
    globalData: {
      triageService: {
        async saveConsultation(caseId, patch) {
          savedCaseId = caseId
          savedPatch = patch
          return { id: caseId, consultation: patch }
        },
      },
    },
  })
  const context = {
    ...page,
    caseId: 'case-hide',
    saveTimer: setTimeout(() => {}, 10000),
    completing: false,
    dirty: true,
    data: {
      ready: true,
      completing: false,
      doctorNotes: '补充病史',
      assessment: '初步判断',
      plan: '处置计划',
    },
    setData(patch) {
      Object.assign(this.data, patch)
    },
  }

  page.onHide.call(context)
  await context.flushPromise

  assert.equal(savedCaseId, 'case-hide')
  assert.deepEqual(savedPatch, {
    doctorNotes: '补充病史',
    assessment: '初步判断',
    plan: '处置计划',
  })
  assert.equal(context.saveTimer, null)
  assert.equal(context.dirty, false)
})

test('修订保存期间锁定编辑，且提交使用点击瞬间的内容快照', async () => {
  const page = loadPage('../miniprogram/pages/doctor-result/index')
  let saved = null
  global.wx = { showToast() {} }
  global.getApp = () => ({
    globalData: {
      triageService: {
        async saveRevision(caseId, field, next) {
          saved = { caseId, field, next }
          return { id: caseId }
        },
      },
    },
    async runSafely(task) {
      return task()
    },
  })
  const context = {
    caseId: 'case-revision',
    data: {
      saving: false,
      editingField: 'assessment',
      revisionText: '  点击时的初步判断  ',
    },
    setData(patch) {
      Object.assign(this.data, patch)
      if (patch.saving === true) {
        this.data.editingField = 'plan'
        this.data.revisionText = '保存过程中发生的迟到输入'
      }
    },
    async loadCase() {},
  }

  await page.saveRevision.call(context)

  assert.deepEqual(saved, {
    caseId: 'case-revision',
    field: 'assessment',
    next: '点击时的初步判断',
  })

  let updates = 0
  page.onRevisionInput.call({
    data: { saving: true },
    setData() {
      updates += 1
    },
  }, { detail: { value: '不应写入' } })
  assert.equal(updates, 0)
})
