const LOCAL_DEVELOPMENT_API = 'http://127.0.0.1:8000/api/v1'

function resolveRuntimeConfig(wxLike) {
  let envVersion = ''
  try {
    const account = wxLike.getAccountInfoSync()
    envVersion = account && account.miniProgram && account.miniProgram.envVersion
  } catch {}

  if (envVersion === 'develop') {
    return Object.freeze({
      apiBaseUrl: LOCAL_DEVELOPMENT_API,
      requestTimeoutMs: 15000,
      getRetries: 1,
    })
  }

  let extConfig = {}
  try {
    extConfig = wxLike.getExtConfigSync() || {}
  } catch {}
  const apiBaseUrl = extConfig.gastromasApiBaseUrl
  if (typeof apiBaseUrl !== 'string' || !/^https:\/\/[^\s]+\/api\/v1\/?$/.test(apiBaseUrl)) {
    const error = new Error('发布环境 API 配置无效。')
    error.code = 'RUNTIME_CONFIG_INVALID'
    throw error
  }
  return Object.freeze({
    apiBaseUrl: apiBaseUrl.replace(/\/+$/, ''),
    requestTimeoutMs: 15000,
    getRetries: 1,
  })
}

module.exports = { resolveRuntimeConfig }
