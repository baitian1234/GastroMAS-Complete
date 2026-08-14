const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const { createOperationIdPool } = require('../miniprogram/services/operation-ids')
const { resolveRuntimeConfig } = require('../miniprogram/config/runtime')

function loadApp(wxLike) {
  let definition
  global.App = (value) => { definition = value }
  global.wx = wxLike
  const target = require.resolve('../miniprogram/app')
  delete require.cache[target]
  require(target)
  return definition
}

function runtimeWx() {
  const store = new Map()
  return {
    getStorageSync(key) { return store.get(key) },
    setStorageSync(key, value) { store.set(key, value) },
    removeStorageSync(key) { store.delete(key) },
    request() { throw new Error('not used during launch') },
    getAccountInfoSync() { return { miniProgram: { envVersion: 'develop' } } },
    getUserCryptoManager() {
      return {
        getRandomValues(options) {
          const bytes = new Uint8Array(options.length)
          for (let index = 0; index < bytes.length; index += 1) bytes[index] = index % 251
          queueMicrotask(() => options.success({ randomValues: bytes.buffer }))
        },
      }
    },
  }
}

test('App launch builds the real API service after cryptographic operation ids are ready', async () => {
  const app = loadApp(runtimeWx())
  const context = { globalData: { triageService: null, readyPromise: null } }

  app.onLaunch.call(context)
  await app.ensureReady.call(context)

  assert.equal(typeof context.globalData.triageService.createSession, 'function')
  assert.equal(typeof context.globalData.triageService.loginDoctor, 'function')
  assert.equal('loadScenario' in context.globalData.triageService, false)
})

test('operation id pool accepts the cross-realm ArrayBuffer returned by Developer Tools', async () => {
  const foreign = vm.runInNewContext('new ArrayBuffer(32 * 32)')
  const wxLike = {
    getUserCryptoManager() {
      return { getRandomValues: ({ success }) => success({ randomValues: foreign }) }
    },
  }
  const createId = await createOperationIdPool(wxLike, 32)
  assert.match(createId(), /^op_[0-9a-f]{64}_[0-9a-f]{4}$/)
})

test('release runtime requires an explicit HTTPS API while develop stays loopback-only', () => {
  const releaseWx = {
    getAccountInfoSync: () => ({ miniProgram: { envVersion: 'release' } }),
    getExtConfigSync: () => ({ gastromasApiBaseUrl: 'https://medical.example/api/v1/' }),
  }
  assert.equal(resolveRuntimeConfig(releaseWx).apiBaseUrl, 'https://medical.example/api/v1')
  assert.throws(
    () => resolveRuntimeConfig({
      getAccountInfoSync: () => ({ miniProgram: { envVersion: 'release' } }),
      getExtConfigSync: () => ({ gastromasApiBaseUrl: 'http://127.0.0.1:8000/api/v1' }),
    }),
    (error) => error.code === 'RUNTIME_CONFIG_INVALID',
  )
})

test('production App and pages do not import scenario or local clinical services', () => {
  const root = path.join(__dirname, '..', 'miniprogram')
  const productionFiles = [
    path.join(root, 'app.js'),
    ...fs.readdirSync(path.join(root, 'pages'), { withFileTypes: true })
      .filter((entry) => entry.isDirectory() && entry.name !== 'scenarios')
      .map((entry) => path.join(root, 'pages', entry.name, 'index.js')),
  ]
  const source = productionFiles.map((file) => fs.readFileSync(file, 'utf8')).join('\n')

  assert.doesNotMatch(source, /data\/scenarios|services\/triage-service|services\/storage/)
  assert.doesNotMatch(source, /Math\.random/)
})

test('runSafely renders registered safe copy instead of arbitrary exception text', async () => {
  const wxLike = runtimeWx()
  const shown = []
  wxLike.showToast = (options) => shown.push(options.title)
  const app = loadApp(wxLike)
  const context = { globalData: { triageService: null, readyPromise: null } }
  app.onLaunch.call(context)
  await app.ensureReady.call(context)

  const error = Object.assign(new Error('Bearer secret 呕血 住院号A123'), {
    code: 'NETWORK_UNAVAILABLE',
    requestId: 'request-safe-1',
  })
  const result = await app.runSafely.call(context, async () => { throw error })

  assert.equal(result, null)
  assert.equal(shown.length, 1)
  assert.match(shown[0], /网络暂时不可用/)
  assert.doesNotMatch(shown[0], /Bearer|呕血|住院号/)
})

test('runSafely returns expired sessions to the role entry instead of looping 401', async () => {
  const wxLike = runtimeWx()
  const routes = []
  wxLike.showToast = () => {}
  wxLike.reLaunch = ({ url }) => routes.push(url)
  const app = loadApp(wxLike)
  const context = { globalData: { triageService: {}, readyPromise: null } }
  const error = Object.assign(new Error('expired private token'), {
    code: 'AUTHENTICATION_REQUIRED',
  })
  await app.runSafely.call(context, async () => { throw error })
  assert.deepEqual(routes, ['/pages/home/index'])
})

test('runSafely gives the bounded server retry time without exposing raw text', async () => {
  const wxLike = runtimeWx()
  const shown = []
  wxLike.showToast = ({ title }) => shown.push(title)
  const app = loadApp(wxLike)
  const context = { globalData: { triageService: {}, readyPromise: null } }
  const error = Object.assign(new Error('raw server text'), {
    code: 'RATE_LIMITED',
    retryAfterSeconds: 12,
  })
  await app.runSafely.call(context, async () => { throw error })
  assert.deepEqual(shown, ['操作过于频繁，请在 12 秒后再试。'])
})
