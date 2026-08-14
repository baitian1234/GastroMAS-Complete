const { validOperationId } = require('./http-client')

const OPAQUE_STORAGE_KEY = 'gastromas-mini:opaque:v2'
const VERSION = 2
const UUID_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/
const QUESTION_ID = /^[a-z][a-z0-9_]{0,63}$/
const OPERATION_KEY = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,255}$/
const ROOT_KEYS = new Set(['version', 'pendingCreateOperationId', 'patient'])
const PATIENT_KEYS = new Set([
  'caseId',
  'jobId',
  'revision',
  'etag',
  'currentQuestionId',
  'operationIds',
])

function createOpaqueResume(wxLike) {
  if (
    !wxLike
    || typeof wxLike.getStorageSync !== 'function'
    || typeof wxLike.setStorageSync !== 'function'
    || typeof wxLike.removeStorageSync !== 'function'
  ) throw new TypeError('缺少可用的微信本地存储接口')

  function readRoot() {
    const raw = wxLike.getStorageSync(OPAQUE_STORAGE_KEY)
    if (raw === undefined || raw === null || raw === '') return { version: VERSION }
    let value = raw
    if (typeof raw === 'string') {
      try {
        value = JSON.parse(raw)
      } catch {
        throw invalidResume()
      }
    }
    if (!validRoot(value)) throw invalidResume()
    return clone(value)
  }

  function writeRoot(value) {
    if (!validRoot(value)) throw invalidResume()
    wxLike.setStorageSync(OPAQUE_STORAGE_KEY, clone(value))
  }

  function readPatient() {
    const patient = readRoot().patient
    return patient ? clone(patient) : null
  }

  function savePatient(patient) {
    if (!validPatient(patient)) throw invalidResume()
    const root = readRoot()
    writeRoot({ ...root, patient: clone(patient) })
    return clone(patient)
  }

  function updatePatient(caseId, patch) {
    const current = readPatient()
    const next = {
      ...(current && current.caseId === caseId ? current : { caseId, revision: 0 }),
      ...patch,
      caseId,
    }
    return savePatient(next)
  }

  function getOrCreatePendingCreate(create) {
    const root = readRoot()
    if (root.pendingCreateOperationId) return root.pendingCreateOperationId
    const operationId = create()
    if (!validOperationId(operationId)) throw invalidResume()
    writeRoot({ ...root, pendingCreateOperationId: operationId })
    return operationId
  }

  function completeCreate(caseId, revision) {
    const root = readRoot()
    if (!root.pendingCreateOperationId) throw invalidResume()
    const current = root.patient && root.patient.caseId === caseId ? root.patient : null
    const effectiveRevision = current ? Math.max(current.revision, revision) : revision
    const patient = {
      ...(current || {}),
      caseId,
      revision: effectiveRevision,
      etag: caseEtag(caseId, effectiveRevision),
      operationIds: current ? current.operationIds || {} : {},
    }
    if (!validPatient(patient)) throw invalidResume()
    writeRoot({ ...root, patient })
    return clone(patient)
  }

  function getOrCreateOperation(caseId, operation, create) {
    if (typeof operation !== 'string' || !OPERATION_KEY.test(operation)) throw invalidResume()
    const patient = readPatient()
    if (!patient || patient.caseId !== caseId) throw invalidResume()
    const found = patient.operationIds && patient.operationIds[operation]
    if (found) return found
    const operationId = create()
    if (!validOperationId(operationId)) throw invalidResume()
    const entries = Object.entries(patient.operationIds || {}).slice(-15)
    savePatient({
      ...patient,
      operationIds: Object.fromEntries([...entries, [operation, operationId]]),
    })
    return operationId
  }

  function clearPatient() {
    wxLike.removeStorageSync(OPAQUE_STORAGE_KEY)
  }

  return {
    clearPatient,
    completeCreate,
    getOrCreateOperation,
    getOrCreatePendingCreate,
    readPatient,
    savePatient,
    updatePatient,
  }
}

function validRoot(value) {
  if (!isRecord(value) || value.version !== VERSION) return false
  if (Object.keys(value).some((key) => !ROOT_KEYS.has(key))) return false
  if (
    value.pendingCreateOperationId !== undefined
    && !validOperationId(value.pendingCreateOperationId)
  ) return false
  if (value.patient !== undefined && !validPatient(value.patient)) return false
  return value.pendingCreateOperationId !== undefined || value.patient !== undefined
}

function validPatient(value) {
  if (!isRecord(value) || Object.keys(value).some((key) => !PATIENT_KEYS.has(key))) return false
  if (!UUID_V4.test(value.caseId)) return false
  if (!Number.isSafeInteger(value.revision) || value.revision < 0) return false
  if (value.etag !== undefined && value.etag !== caseEtag(value.caseId, value.revision)) return false
  if (value.jobId !== undefined && !UUID_V4.test(value.jobId)) return false
  if (value.currentQuestionId !== undefined && !QUESTION_ID.test(value.currentQuestionId)) return false
  if (value.operationIds !== undefined) {
    if (!isRecord(value.operationIds)) return false
    const entries = Object.entries(value.operationIds)
    if (entries.length > 16) return false
    if (entries.some(([key, id]) => !OPERATION_KEY.test(key) || !validOperationId(id))) return false
  }
  return true
}

function caseEtag(caseId, revision) {
  return `"case-${caseId}-r${revision}"`
}

function invalidResume() {
  const error = new Error('本地恢复信息无效')
  error.code = 'STORAGE_VERSION_MISMATCH'
  return error
}

function isRecord(value) {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function clone(value) {
  return JSON.parse(JSON.stringify(value))
}

module.exports = {
  OPAQUE_STORAGE_KEY,
  caseEtag,
  createOpaqueResume,
}
