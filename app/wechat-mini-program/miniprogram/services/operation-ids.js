const DEFAULT_POOL_SIZE = 256
const BYTES_PER_ID = 32

function createOperationIdPool(wxLike, poolSize = DEFAULT_POOL_SIZE) {
  if (!Number.isInteger(poolSize) || poolSize < 32 || poolSize > 1024) {
    return Promise.reject(new Error('安全随机池配置无效'))
  }
  if (!wxLike || typeof wxLike.getUserCryptoManager !== 'function') {
    return Promise.reject(safeRandomError())
  }
  let manager
  try {
    manager = wxLike.getUserCryptoManager()
  } catch {
    return Promise.reject(safeRandomError())
  }
  if (!manager || typeof manager.getRandomValues !== 'function') {
    return Promise.reject(safeRandomError())
  }
  return new Promise((resolve, reject) => {
    manager.getRandomValues({
      length: poolSize * BYTES_PER_ID,
      success(result) {
        const buffer = result && result.randomValues
        const bytes = toRandomBytes(buffer, poolSize * BYTES_PER_ID)
        if (!bytes) {
          reject(safeRandomError())
          return
        }
        const ids = []
        for (let index = 0; index < poolSize; index += 1) {
          const start = index * BYTES_PER_ID
          let hex = ''
          for (let offset = 0; offset < BYTES_PER_ID; offset += 1) {
            hex += bytes[start + offset].toString(16).padStart(2, '0')
          }
          ids.push(`op_${hex}_${index.toString(16).padStart(4, '0')}`)
        }
        resolve(() => {
          const next = ids.shift()
          if (!next) throw safeRandomError()
          return next
        })
      },
      fail() {
        reject(safeRandomError())
      },
    })
  })
}

function toRandomBytes(value, expectedLength) {
  if (!value || value.byteLength !== expectedLength) return null
  try {
    if (ArrayBuffer.isView(value)) {
      return new Uint8Array(value.buffer, value.byteOffset, value.byteLength)
    }
    if (Object.prototype.toString.call(value) === '[object ArrayBuffer]') {
      return new Uint8Array(value)
    }
  } catch {
    return null
  }
  return null
}

function safeRandomError() {
  const error = new Error('安全随机源暂时不可用，请重新打开小程序。')
  error.code = 'SECURE_RANDOM_UNAVAILABLE'
  return error
}

module.exports = {
  createOperationIdPool,
}
