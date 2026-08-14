const test = require('node:test')
const assert = require('node:assert/strict')

let appDefinition
global.App = (definition) => {
  appDefinition = definition
}
global.wx = {}
require('../miniprogram/app')

test('版本重置后不重试已经失效的旧会话操作', async () => {
  let taskCalls = 0
  let resetCalls = 0
  let relaunched = ''
  const toasts = []
  global.wx = {
    showModal(options) {
      options.success({ confirm: true })
    },
    showToast(options) {
      toasts.push(options.title)
    },
    reLaunch(options) {
      relaunched = options.url
    },
  }
  const context = {
    globalData: {
      triageService: {
        async resetLocalData() {
          resetCalls += 1
        },
      },
    },
  }
  const error = Object.assign(new Error('本地数据版本不兼容'), {
    code: 'STORAGE_VERSION_MISMATCH',
  })

  const result = await appDefinition.runSafely.call(context, async () => {
    taskCalls += 1
    throw error
  })

  assert.equal(result, null)
  assert.equal(taskCalls, 1)
  assert.equal(resetCalls, 1)
  assert.equal(relaunched, '/pages/home/index')
  assert.deepEqual(toasts, ['本地数据已重置'])
})

test('用户取消版本重置时保留原数据且不重试', async () => {
  let taskCalls = 0
  let resetCalls = 0
  global.wx = {
    showModal(options) {
      options.success({ confirm: false })
    },
    showToast() {},
    reLaunch() {
      assert.fail('取消重置后不应跳转')
    },
  }
  const context = {
    globalData: {
      triageService: {
        async resetLocalData() {
          resetCalls += 1
        },
      },
    },
  }
  const error = Object.assign(new Error('本地数据版本不兼容'), {
    code: 'STORAGE_VERSION_MISMATCH',
  })

  await appDefinition.runSafely.call(context, async () => {
    taskCalls += 1
    throw error
  })

  assert.equal(taskCalls, 1)
  assert.equal(resetCalls, 0)
})
