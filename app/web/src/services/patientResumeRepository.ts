const STORAGE_KEY = 'gastromas-web:resume:v2'
const UUID_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/
const QUESTION_ID = /^[a-z][a-z0-9_]{0,63}$/
const OPERATION_KEY = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,255}$/
const OPERATION_ID = /^[A-Za-z0-9][A-Za-z0-9._:-]{31,127}$/
const ALLOWED_KEYS = new Set([
  'version',
  'pendingCreateOperationId',
  'caseId',
  'currentQuestionId',
  'jobId',
  'revision',
  'etag',
  'operationIds',
])

export interface PatientResume {
  caseId: string
  currentQuestionId?: string
  jobId?: string
  revision: number
  etag?: string
  operationIds?: Record<string, string>
}

interface StoredPatientResume extends PatientResume {
  version: 2
  pendingCreateOperationId?: string
}

export class PatientResumeRepository {
  private readonly storage: Storage

  constructor(storage: Storage) {
    this.storage = storage
  }

  read(): PatientResume | null {
    const value = this.readStored()
    if (!value || typeof value.caseId !== 'string' || typeof value.revision !== 'number') return null
    return withoutVersion({ ...value, caseId: value.caseId, revision: value.revision })
  }

  private readStored(): Partial<StoredPatientResume> & { version: 2 } | null {
    const raw = this.storage.getItem(STORAGE_KEY)
    if (!raw) return null
    let value: unknown
    try {
      value = JSON.parse(raw)
    } catch {
      throw invalidResume()
    }
    if (!isValidStoredResume(value)) throw invalidResume()
    return value
  }

  save(value: PatientResume): void {
    const safe: StoredPatientResume = {
      version: 2,
      caseId: value.caseId,
      revision: value.revision,
      ...(value.currentQuestionId === undefined ? {} : { currentQuestionId: value.currentQuestionId }),
      ...(value.jobId === undefined ? {} : { jobId: value.jobId }),
      ...(value.etag === undefined ? {} : { etag: value.etag }),
      ...(value.operationIds === undefined ? {} : { operationIds: { ...value.operationIds } }),
    }
    if (!isValidStoredResume(safe)) throw invalidResume()
    this.storage.setItem(STORAGE_KEY, JSON.stringify(safe))
  }

  update(caseId: string, patch: Partial<Omit<PatientResume, 'caseId'>>): PatientResume {
    const existing = this.read()
    const next: PatientResume = {
      ...(existing?.caseId === caseId ? existing : { caseId, revision: 0 }),
      ...patch,
      caseId,
    }
    this.save(next)
    return next
  }

  getOrCreateOperationId(
    caseId: string,
    operation: string,
    create: () => string,
  ): string {
    if (!OPERATION_KEY.test(operation)) throw invalidResume()
    const existing = this.read()
    if (!existing || existing.caseId !== caseId) throw invalidResume()
    const found = existing.operationIds?.[operation]
    if (found) return found
    const created = create()
    if (!OPERATION_ID.test(created)) throw invalidResume()
    const entries = Object.entries(existing.operationIds ?? {})
    const bounded = entries.slice(-15)
    const operationIds = Object.fromEntries([...bounded, [operation, created]])
    this.save({ ...existing, operationIds })
    return created
  }

  getOrCreatePendingCreateOperationId(create: () => string): string {
    const existing = this.readStored()
    if (existing?.pendingCreateOperationId) return existing.pendingCreateOperationId
    const created = create()
    if (!OPERATION_ID.test(created)) throw invalidResume()
    const next = { ...(existing ?? { version: 2 as const }), pendingCreateOperationId: created }
    if (!isValidStoredResume(next)) throw invalidResume()
    this.storage.setItem(STORAGE_KEY, JSON.stringify(next))
    return created
  }

  completePendingCreate(caseId: string, revision: number): void {
    const pending = this.readStored()?.pendingCreateOperationId
    if (!pending) throw invalidResume()
    this.save({
      caseId,
      revision,
      etag: caseEtag(caseId, revision),
      operationIds: { [`create:${revision}`]: pending },
    })
  }

  clear(): void {
    this.storage.removeItem(STORAGE_KEY)
  }
}

function isValidStoredResume(
  value: unknown,
): value is Partial<StoredPatientResume> & { version: 2 } {
  if (!isRecord(value) || Object.keys(value).some((key) => !ALLOWED_KEYS.has(key))) return false
  if (value.version !== 2) return false
  if (
    value.pendingCreateOperationId !== undefined &&
    (typeof value.pendingCreateOperationId !== 'string' || !OPERATION_ID.test(value.pendingCreateOperationId))
  ) return false

  if (value.caseId === undefined) {
    return value.pendingCreateOperationId !== undefined &&
      !Object.keys(value).some((key) => !['version', 'pendingCreateOperationId'].includes(key))
  }
  if (
    typeof value.caseId !== 'string' ||
    !UUID_V4.test(value.caseId) ||
    !Number.isSafeInteger(value.revision) ||
    Number(value.revision) < 0
  ) return false
  if (
    value.currentQuestionId !== undefined &&
    (typeof value.currentQuestionId !== 'string' || !QUESTION_ID.test(value.currentQuestionId))
  ) return false
  if (
    value.jobId !== undefined &&
    (typeof value.jobId !== 'string' || !UUID_V4.test(value.jobId))
  ) return false
  if (
    value.etag !== undefined &&
    (typeof value.etag !== 'string' || value.etag !== caseEtag(value.caseId, Number(value.revision)))
  ) return false
  if (value.operationIds !== undefined) {
    if (!isRecord(value.operationIds)) return false
    const entries = Object.entries(value.operationIds)
    if (entries.length > 16) return false
    if (entries.some(([key, id]) => !OPERATION_KEY.test(key) || typeof id !== 'string' || !OPERATION_ID.test(id))) {
      return false
    }
  }
  return true
}

function withoutVersion(
  value: Partial<StoredPatientResume> & { version: 2; caseId: string; revision: number },
): PatientResume {
  return {
    caseId: value.caseId,
    revision: value.revision,
    ...(value.currentQuestionId === undefined ? {} : { currentQuestionId: value.currentQuestionId }),
    ...(value.jobId === undefined ? {} : { jobId: value.jobId }),
    ...(value.etag === undefined ? {} : { etag: value.etag }),
    ...(value.operationIds === undefined ? {} : { operationIds: { ...value.operationIds } }),
  }
}

function caseEtag(caseId: string, revision: number): string {
  return `"case-${caseId}-r${revision}"`
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function invalidResume(): Error {
  return new Error('本地恢复信息无效')
}
