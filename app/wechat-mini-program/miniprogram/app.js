const { resolveRuntimeConfig } = require('./config/runtime')
const { createApiTriageService } = require('./services/api-triage-service')
const { createHttpClient } = require('./services/http-client')
const { createOpaqueResume } = require('./services/opaque-resume')
const { createOperationIdPool } = require('./services/operation-ids')

const SAFE_MESSAGES = Object.freeze({
  NETWORK_UNAVAILABLE: '网络暂时不可用，请稍后重试。',
  REQUEST_TIMEOUT: '请求等待时间较长，请检查当前状态后再操作。',
  INVALID_RESPONSE: '服务响应异常，请稍后重试。',
  AUTHENTICATION_REQUIRED: '登录状态已失效，请重新进入。',
  AUTHENTICATION_FAILED: '登录信息无效，请重新登录。',
  RESOURCE_NOT_FOUND: '未找到对应记录，或当前账号无权查看。',
  VERSION_CONFLICT: '记录已在其他位置更新，请刷新后重试。',
  PRECONDITION_FAILED: '记录版本已变化，请刷新后重试。',
  RATE_LIMITED: '操作过于频繁，请稍后再试。',
  WORKER_UNAVAILABLE: '分析服务暂时不可用，请稍后重试。',
  SECURE_RANDOM_UNAVAILABLE: '安全随机源暂时不可用，请重新打开小程序。',
  RUNTIME_CONFIG_INVALID: '小程序服务地址尚未安全配置。',
})

App({
  globalData: {
    triageService: null,
    readyPromise: null,
  },

  onLaunch() {
    this.globalData.readyPromise = Promise.resolve().then(async () => {
      const runtimeConfig = resolveRuntimeConfig(wx)
      const createOperationId = await createOperationIdPool(wx)
      const resume = createOpaqueResume(wx)
      const client = createHttpClient(wx, {
        baseUrl: runtimeConfig.apiBaseUrl,
        timeoutMs: runtimeConfig.requestTimeoutMs,
        getRetries: runtimeConfig.getRetries,
      })
      const service = createApiTriageService({ client, resume, createOperationId })
      this.globalData.triageService = service
      return service
    })
  },

  async ensureReady() {
    if (this.globalData.triageService) return this.globalData.triageService
    if (!this.globalData.readyPromise) this.onLaunch()
    return this.globalData.readyPromise
  },

  async runSafely(task, fallbackMessage = '暂时无法完成，请稍后重试。') {
    try {
      if (!this.globalData.triageService && typeof this.ensureReady === 'function') {
        await this.ensureReady()
      }
      return await task()
    } catch (error) {
      if (error && error.code === 'STORAGE_VERSION_MISMATCH') {
        const shouldReset = await confirmStorageReset()
        if (shouldReset) {
          try {
            if (this.globalData.triageService) {
              await this.globalData.triageService.resetLocalData()
            }
            wx.showToast({ title: '本地数据已重置', icon: 'success' })
            wx.reLaunch({ url: '/pages/home/index' })
          } catch {
            wx.showToast({ title: '重置失败，请稍后重试。', icon: 'none' })
          }
        }
        return null
      }
      if (
        error
        && (error.code === 'AUTHENTICATION_REQUIRED' || error.code === 'AUTHENTICATION_FAILED')
      ) {
        wx.showToast({ title: safeMessage(error, fallbackMessage), icon: 'none', duration: 2400 })
        wx.reLaunch({ url: '/pages/home/index' })
        return null
      }
      wx.showToast({
        title: safeMessage(error, fallbackMessage),
        icon: 'none',
        duration: 2400,
      })
      return null
    }
  },
})

function confirmStorageReset() {
  return new Promise((resolve) => {
    wx.showModal({
      title: '需要更新本地恢复信息',
      content: '本机保存的病例恢复标识来自其他版本。重置后可以继续使用，其他微信数据不受影响。',
      confirmText: '重置并继续',
      confirmColor: '#1677c9',
      success: (result) => resolve(Boolean(result.confirm)),
      fail: () => resolve(false),
    })
  })
}

function safeMessage(error, fallback) {
  if (
    error
    && error.code === 'RATE_LIMITED'
    && Number.isInteger(error.retryAfterSeconds)
    && error.retryAfterSeconds >= 1
    && error.retryAfterSeconds <= 86400
  ) {
    return `操作过于频繁，请在 ${error.retryAfterSeconds} 秒后再试。`
  }
  if (error && typeof error.code === 'string' && SAFE_MESSAGES[error.code]) {
    return SAFE_MESSAGES[error.code]
  }
  return typeof fallback === 'string' && fallback ? fallback : '暂时无法完成，请稍后重试。'
}
