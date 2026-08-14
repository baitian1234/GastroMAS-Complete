const { caseEtag } = require('./opaque-resume')

function createApiTriageService({ client, resume, createOperationId }) {
  if (!client || typeof client.request !== 'function') throw new TypeError('缺少 API 客户端')
  if (!resume || typeof resume.readPatient !== 'function') throw new TypeError('缺少恢复仓库')
  if (typeof createOperationId !== 'function') throw new TypeError('缺少操作标识生成器')

  const credentials = { patient: '', doctor: '' }
  const questionnaires = new Map()
  const doctorDetails = new Map()
  const doctorOperationIds = new Map()

  async function createSession() {
    const operationId = resume.getOrCreatePendingCreate(createOperationId)
    const payload = await requestAuthorized('patient', {
      method: 'POST',
      path: '/patient/cases',
      body: {},
      idempotencyKey: operationId,
      validate: isMiniPatientBootstrap,
    })
    credentials.patient = payload.accessToken
    credentials.doctor = ''
    questionnaires.set(payload.case.id, clone(payload.questionnaire))
    resume.completeCreate(payload.case.id, payload.case.revision)
    rememberPatientCase(payload.case)
    return payload.case.id
  }

  async function registerPatient(input) {
    const payload = await client.request({
      method: 'POST', path: '/auth/patients/register', body: clone(input),
      validate: isAccountIdentity,
    })
    credentials.patient = payload.accessToken
    return clone(payload)
  }

  async function loginPatient(username, password) {
    const payload = await client.request({
      method: 'POST', path: '/auth/patients/login', body: { username, password },
      validate: isAccountIdentity,
    })
    credentials.patient = payload.accessToken
    return clone(payload)
  }

  async function getPatientProfile() {
    return clone(await requestAuthorized('patient', {
      method: 'GET', path: '/patient/me', token: requireCredential('patient'),
      validate: isPatientProfile,
    }))
  }

  async function updatePatientProfile(input) {
    return clone(await requestAuthorized('patient', {
      method: 'PATCH', path: '/patient/me', body: clone(input),
      token: requireCredential('patient'), validate: isPatientProfile,
    }))
  }

  async function changePatientPassword(currentPassword, newPassword) {
    await requestAuthorized('patient', {
      method: 'PUT', path: '/patient/me/password',
      body: { currentPassword, newPassword }, token: requireCredential('patient'),
      validate: (value) => value === undefined,
    })
  }

  async function listPatientCases() {
    const payload = await requestAuthorized('patient', {
      method: 'GET', path: '/patient/me/cases', token: requireCredential('patient'),
      validate: isPatientCaseList,
    })
    return clone(payload.items)
  }

  async function createOwnedSession() {
    const payload = await requestAuthorized('patient', {
      method: 'POST', path: '/patient/me/cases', body: {},
      token: requireCredential('patient'), idempotencyKey: createOperationId(),
      validate: isPatientCase,
    })
    rememberPatientCase(payload)
    return payload.id
  }

  async function getCaseAssignment(caseId) {
    return clone(await requestAuthorized('patient', {
      method: 'GET', path: `/patient/cases/${encodeURIComponent(caseId)}/assignment`,
      token: requireCredential('patient'), validate: isCaseAssignment,
    }))
  }

  async function getPatientCase(caseId) {
    const payload = await requestAuthorized('patient', {
      method: 'GET',
      path: `/patient/cases/${encodeURIComponent(caseId)}`,
      token: requireCredential('patient'),
      validate: isPatientCase,
    })
    rememberPatientCase(payload)
    return clone(payload)
  }

  async function ensurePatientSession(expectedCaseId) {
    if (credentials.patient) return expectedCaseId || requirePatientState().caseId
    const caseId = await createSession()
    if (expectedCaseId && caseId !== expectedCaseId) {
      credentials.patient = ''
      const error = new Error('无法恢复患者病例。')
      error.code = 'RESOURCE_NOT_FOUND'
      throw error
    }
    return caseId
  }

  async function getQuestionnaire(caseId) {
    const value = questionnaires.get(caseId)
    if (value) return clone(value)
    const meta = await client.request({
      method: 'GET',
      path: '/meta',
      validate: isMeta,
    })
    questionnaires.set(caseId, clone(meta.questionnaire))
    return clone(meta.questionnaire)
  }

  async function getAnswers(caseId) {
    const payload = await requestAuthorized('patient', {
      method: 'GET',
      path: `/patient/cases/${encodeURIComponent(caseId)}/answers`,
      token: requireCredential('patient'),
      validate: isAnswersView,
    })
    rememberPatientRevision(caseId, payload.revision)
    return clone(payload.answers)
  }

  async function saveAnswers(caseId, answers) {
    const state = requirePatientState(caseId)
    const payload = await requestAuthorized('patient', {
      method: 'PUT',
      path: `/patient/cases/${encodeURIComponent(caseId)}/answers`,
      token: requireCredential('patient'),
      body: { answers: clone(answers), expectedRevision: state.revision },
      idempotencyKey: patientOperation(caseId, `answers:${state.revision}`),
      ifMatch: state.etag || caseEtag(caseId, state.revision),
      validate: isAnswersView,
    })
    rememberPatientRevision(caseId, payload.revision)
    return clone(payload)
  }

  async function submitTriage(caseId) {
    const state = requirePatientState(caseId)
    const payload = await requestAuthorized('patient', {
      method: 'POST',
      path: `/patient/cases/${encodeURIComponent(caseId)}/submit`,
      token: requireCredential('patient'),
      body: { expectedRevision: state.revision },
      idempotencyKey: patientOperation(caseId, `submit:${state.revision}`),
      ifMatch: state.etag || caseEtag(caseId, state.revision),
      validate: isAnalysisAccepted,
    })
    rememberPatientCase(payload.case, payload.job.id)
    return clone(payload.case)
  }

  async function getAnalysisJob(jobId) {
    return clone(await requestAuthorized('patient', {
      method: 'GET',
      path: `/patient/analysis-jobs/${encodeURIComponent(jobId)}`,
      token: requireCredential('patient'),
      validate: isPatientJob,
    }))
  }

  async function retryAnalysis(jobId) {
    const state = requirePatientState()
    const payload = await requestAuthorized('patient', {
      method: 'POST',
      path: `/patient/analysis-jobs/${encodeURIComponent(jobId)}/retry`,
      token: requireCredential('patient'),
      body: { expectedRevision: state.revision },
      idempotencyKey: patientOperation(
        state.caseId,
        `retry:${state.revision}:${jobId}`,
      ),
      ifMatch: state.etag || caseEtag(state.caseId, state.revision),
      validate: isAnalysisAccepted,
    })
    rememberPatientCase(payload.case, payload.job.id)
    return clone(payload.case)
  }

  async function logoutPatient() {
    const token = credentials.patient
    try {
      if (token) {
        await client.request({
          method: 'DELETE',
          path: '/patient/sessions/current',
          token,
          validate: (value) => value === undefined,
        })
      }
    } finally {
      credentials.patient = ''
      questionnaires.clear()
      resume.clearPatient()
    }
  }

  async function loginDoctor(accessCode) {
    const payload = await requestAuthorized('doctor', {
      method: 'POST',
      path: '/doctor/sessions',
      body: { accessCode },
      validate: isMiniDoctorIdentity,
    })
    credentials.doctor = payload.accessToken
    doctorDetails.clear()
    doctorOperationIds.clear()
    return {
      doctorId: payload.doctorId,
      displayName: payload.displayName,
      expiresAt: payload.expiresAt,
    }
  }

  async function registerDoctor(input) {
    const payload = await client.request({
      method: 'POST', path: '/auth/doctors/register', body: clone(input),
      validate: isAccountIdentity,
    })
    credentials.doctor = payload.accessToken
    doctorDetails.clear()
    return clone(payload)
  }

  async function loginDoctorAccount(username, password) {
    const payload = await client.request({
      method: 'POST', path: '/auth/doctors/login', body: { username, password },
      validate: isAccountIdentity,
    })
    credentials.doctor = payload.accessToken
    doctorDetails.clear()
    doctorOperationIds.clear()
    return clone(payload)
  }

  async function getDoctorProfile() {
    return clone(await requestAuthorized('doctor', {
      method: 'GET', path: '/doctor/me', token: requireCredential('doctor'),
      validate: isDoctorProfile,
    }))
  }

  async function updateDoctorProfile(input) {
    return clone(await requestAuthorized('doctor', {
      method: 'PATCH', path: '/doctor/me', body: clone(input),
      token: requireCredential('doctor'), validate: isDoctorProfile,
    }))
  }

  async function changeDoctorPassword(currentPassword, newPassword) {
    await requestAuthorized('doctor', {
      method: 'PUT', path: '/doctor/me/password',
      body: { currentPassword, newPassword }, token: requireCredential('doctor'),
      validate: (value) => value === undefined,
    })
  }

  async function declineCase(caseId, reason) {
    await requestAuthorized('doctor', {
      method: 'POST', path: `/doctor/cases/${encodeURIComponent(caseId)}/decline`,
      body: { reason }, token: requireCredential('doctor'), validate: isDoctorQueue,
    })
    doctorDetails.delete(caseId)
  }

  function hasDoctorSession() {
    return Boolean(credentials.doctor)
  }

  async function logoutDoctor() {
    const token = credentials.doctor
    try {
      if (token) {
        await client.request({
          method: 'DELETE',
          path: '/doctor/sessions/current',
          token,
          validate: (value) => value === undefined,
        })
      }
    } finally {
      credentials.doctor = ''
      doctorDetails.clear()
      doctorOperationIds.clear()
    }
  }

  async function listDoctorCases(filters = {}) {
    const query = []
    if (filters.status) query.push(`status=${encodeURIComponent(filters.status)}`)
    if (filters.urgency) query.push(`urgency=${encodeURIComponent(filters.urgency)}`)
    const payload = await requestAuthorized('doctor', {
      method: 'GET',
      path: `/doctor/cases${query.length ? `?${query.join('&')}` : ''}`,
      token: requireCredential('doctor'),
      validate: isDoctorQueue,
    })
    return payload.items.map(toDoctorQueueView)
  }

  async function getDoctorCase(caseId) {
    const detail = await fetchDoctorDetail(caseId)
    return toDoctorCaseView(detail)
  }

  async function startConsultation(caseId) {
    const current = await ensureDoctorDetail(caseId)
    const revision = current.case.revision
    const detail = await requestAuthorized('doctor', {
      method: 'POST',
      path: `/doctor/cases/${encodeURIComponent(caseId)}/start`,
      token: requireCredential('doctor'),
      body: { expectedRevision: revision },
      ...doctorMutation('start', caseId, revision),
      validate: isDoctorDetail,
    })
    return rememberDoctorDetail(detail)
  }

  async function saveConsultation(caseId, patch) {
    const current = await ensureDoctorDetail(caseId)
    const revision = current.case.revision
    const draft = consultationDraft(current.case.consultation, patch)
    const detail = await requestAuthorized('doctor', {
      method: 'PUT',
      path: `/doctor/cases/${encodeURIComponent(caseId)}/consultation`,
      token: requireCredential('doctor'),
      body: { expectedRevision: revision, draft },
      ...doctorMutation('consultation', caseId, revision),
      validate: isDoctorDetail,
    })
    return rememberDoctorDetail(detail)
  }

  async function completeConsultation(caseId, patch) {
    const current = await ensureDoctorDetail(caseId)
    const revision = current.case.revision
    const finalDraft = consultationDraft(current.case.consultation, patch)
    const detail = await requestAuthorized('doctor', {
      method: 'POST',
      path: `/doctor/cases/${encodeURIComponent(caseId)}/complete`,
      token: requireCredential('doctor'),
      body: { expectedRevision: revision, finalDraft },
      ...doctorMutation('complete', caseId, revision),
      validate: isDoctorDetail,
    })
    return rememberDoctorDetail(detail)
  }

  async function saveRevision(caseId, field, nextValue, reason = '医生修订') {
    const current = await ensureDoctorDetail(caseId)
    const revision = current.case.revision
    await requestAuthorized('doctor', {
      method: 'POST',
      path: `/doctor/cases/${encodeURIComponent(caseId)}/revisions`,
      token: requireCredential('doctor'),
      body: { expectedRevision: revision, field, nextValue, reason },
      ...doctorMutation('revision', caseId, revision),
      validate: isRevision,
    })
    return toDoctorCaseView(await fetchDoctorDetail(caseId))
  }

  async function submitFeedback(caseId, input) {
    const current = await ensureDoctorDetail(caseId)
    const revision = current.case.revision
    const payload = await requestAuthorized('doctor', {
      method: 'POST',
      path: `/doctor/cases/${encodeURIComponent(caseId)}/feedback`,
      token: requireCredential('doctor'),
      body: { expectedRevision: revision, ...clone(input) },
      ...doctorMutation('feedback', caseId, revision),
      validate: isFeedback,
    })
    doctorDetails.set(caseId, {
      ...current,
      case: { ...current.case, revision: payload.revision },
    })
    return clone(payload)
  }

  function rememberPatientCase(value, jobId) {
    const current = resume.readPatient()
    resume.savePatient({
      ...(current && current.caseId === value.id ? current : { caseId: value.id, revision: value.revision }),
      caseId: value.id,
      revision: value.revision,
      etag: caseEtag(value.id, value.revision),
      ...(jobId || (value.job && value.job.id) || (current && current.jobId)
        ? { jobId: jobId || (value.job && value.job.id) || current.jobId }
        : {}),
    })
  }

  function rememberPatientRevision(caseId, revision) {
    resume.updatePatient(caseId, {
      revision,
      etag: caseEtag(caseId, revision),
    })
  }

  function requirePatientState(caseId) {
    const state = resume.readPatient()
    if (!state || (caseId && state.caseId !== caseId)) {
      const error = new Error('无法恢复患者病例。')
      error.code = 'RESOURCE_NOT_FOUND'
      throw error
    }
    return state
  }

  function patientOperation(caseId, operation) {
    return resume.getOrCreateOperation(caseId, operation, createOperationId)
  }

  async function fetchDoctorDetail(caseId) {
    const detail = await requestAuthorized('doctor', {
      method: 'GET',
      path: `/doctor/cases/${encodeURIComponent(caseId)}`,
      token: requireCredential('doctor'),
      validate: isDoctorDetail,
    })
    doctorDetails.set(caseId, clone(detail))
    return detail
  }

  async function ensureDoctorDetail(caseId) {
    return doctorDetails.get(caseId) || fetchDoctorDetail(caseId)
  }

  async function refreshDoctorCase(caseId) {
    doctorDetails.delete(caseId)
    return toDoctorCaseView(await fetchDoctorDetail(caseId))
  }

  function rememberDoctorDetail(detail) {
    doctorDetails.set(detail.case.id, clone(detail))
    return toDoctorCaseView(detail)
  }

  function doctorMutation(operation, caseId, revision) {
    const key = `${operation}:${caseId}:${revision}`
    let idempotencyKey = doctorOperationIds.get(key)
    if (!idempotencyKey) {
      idempotencyKey = createOperationId()
      if (doctorOperationIds.size >= 64) {
        doctorOperationIds.delete(doctorOperationIds.keys().next().value)
      }
      doctorOperationIds.set(key, idempotencyKey)
    }
    return { idempotencyKey, ifMatch: caseEtag(caseId, revision) }
  }

  function requireCredential(role) {
    const value = credentials[role]
    if (!value) {
      const error = new Error('登录状态已失效，请重新进入。')
      error.code = 'AUTHENTICATION_REQUIRED'
      throw error
    }
    return value
  }

  async function requestAuthorized(role, input) {
    try {
      return await client.request(input)
    } catch (error) {
      const code = error && error.code
      if (code === 'AUTHENTICATION_REQUIRED' || code === 'AUTHENTICATION_FAILED') {
        credentials[role] = ''
        if (role === 'doctor') {
          doctorDetails.clear()
          doctorOperationIds.clear()
        }
      }
      if (
        role === 'doctor'
        && (code === 'VERSION_CONFLICT' || code === 'PRECONDITION_FAILED')
      ) {
        const match = typeof input.path === 'string' && input.path.match(/^\/doctor\/cases\/([^/?]+)/)
        if (match) doctorDetails.delete(decodeURIComponent(match[1]))
      }
      throw error
    }
  }

  function getPatientResume() {
    return clone(resume.readPatient())
  }

  function setCurrentQuestion(caseId, currentQuestionId) {
    resume.updatePatient(caseId, { currentQuestionId })
  }

  async function resetLocalData() {
    credentials.patient = ''
    credentials.doctor = ''
    questionnaires.clear()
    doctorDetails.clear()
    doctorOperationIds.clear()
    resume.clearPatient()
  }

  return {
    completeConsultation,
    createSession,
    createOwnedSession,
    registerPatient,
    loginPatient,
    getPatientProfile,
    updatePatientProfile,
    changePatientPassword,
    listPatientCases,
    getCaseAssignment,
    ensurePatientSession,
    getAnalysisJob,
    getAnswers,
    getDoctorCase,
    getPatientCase,
    getPatientResume,
    getQuestionnaire,
    hasDoctorSession,
    listDoctorCases,
    loginDoctor,
    registerDoctor,
    loginDoctorAccount,
    getDoctorProfile,
    updateDoctorProfile,
    changeDoctorPassword,
    declineCase,
    logoutDoctor,
    logoutPatient,
    retryAnalysis,
    refreshDoctorCase,
    resetLocalData,
    saveAnswers,
    saveConsultation,
    saveRevision,
    setCurrentQuestion,
    startConsultation,
    submitFeedback,
    submitTriage,
  }
}

function consultationDraft(current, patch) {
  const selected = patch || current
  return {
    transcript: Array.isArray(current.transcript) ? [...current.transcript] : [],
    doctorNotes: String(selected.doctorNotes || ''),
    assessment: String(selected.assessment || ''),
    plan: String(selected.plan || ''),
  }
}

function toDoctorQueueView(value) {
  return {
    id: value.id,
    status: value.status,
    analysisStatus: value.analysisStatus,
    urgency: value.urgency,
    displayName: value.displayName,
    age: value.age,
    sex: value.sex,
    chiefComplaint: value.chiefComplaint,
    createdAt: value.updatedAt,
    updatedAt: value.updatedAt,
    revision: value.revision,
  }
}

function toDoctorCaseView(detail) {
  const value = detail.case
  return {
    ...toDoctorQueueView(value),
    answers: clone(value.answers),
    patientResult: {
      department: value.department,
      action: value.action,
      preparation: clone(value.preparation),
      safetyNotice: value.safetyNotice,
    },
    clinicalAnalysis: {
      patientStory: clone(value.patientStory),
      evidence: value.evidence.map(({ id, label, kind, source }) => ({ id, label, kind, source })),
      mechanisms: value.mechanisms.map(({ id, label, explanation }) => ({ id, label, explanation })),
      decisions: value.decisions.map(({ id, label, detail: decisionDetail }) => ({
        id,
        label,
        detail: decisionDetail,
      })),
      candidateDirections: clone(value.candidateDirections),
      criticGaps: clone(value.criticGaps),
      reviewRecommendations: clone(value.reviewRecommendations),
      provenance: value.provenance ? clone(value.provenance) : null,
      knowledgeCitations: clone(value.knowledgeCitations),
      sourceCount: {
        answers: value.answers.length,
        history: value.patientStory.length,
        knowledge: value.knowledgeCitations.length,
      },
    },
    consultation: {
      transcript: clone(value.consultation.transcript),
      doctorNotes: value.consultation.doctorNotes,
      assessment: value.consultation.assessment,
      plan: value.consultation.plan,
      revisions: detail.revisions.map((item) => ({
        id: item.id,
        field: item.field,
        previous: item.previousValue,
        next: item.nextValue,
        reason: item.reason,
        createdAt: item.createdAt,
      })),
      ...(value.consultation.savedAt ? { savedAt: value.consultation.savedAt } : {}),
      ...(value.consultation.completedAt ? { completedAt: value.consultation.completedAt } : {}),
    },
    priorityQuestions: clone(value.priorityQuestions),
    job: value.job ? clone(value.job) : null,
    generatedAt: value.generatedAt,
  }
}

function isAccountIdentity(value) {
  return isRecord(value)
    && hasOnlyKeys(value, ['accountId', 'role', 'displayName', 'expiresAt', 'accessToken'])
    && isUuid(value.accountId)
    && ['patient', 'doctor'].includes(value.role)
    && typeof value.displayName === 'string'
    && typeof value.expiresAt === 'string'
    && typeof value.accessToken === 'string'
    && value.accessToken.length >= 32
}

function isPatientProfile(value) {
  return isRecord(value)
    && hasOnlyKeys(value, [
      'accountId', 'username', 'displayName', 'phone', 'birthDate', 'sex',
      'emergencyContactName', 'emergencyContactPhone',
    ])
    && isUuid(value.accountId)
    && ['username', 'displayName', 'phone'].every((key) => typeof value[key] === 'string')
    && (value.birthDate === null || typeof value.birthDate === 'string')
    && ['男', '女', '未知'].includes(value.sex)
    && (value.emergencyContactName === null || typeof value.emergencyContactName === 'string')
    && (value.emergencyContactPhone === null || typeof value.emergencyContactPhone === 'string')
}

function isDoctorProfile(value) {
  return isRecord(value)
    && hasOnlyKeys(value, [
      'accountId', 'username', 'displayName', 'phone', 'licenseNumber',
      'departmentCode', 'title', 'specialties', 'bio', 'verificationStatus',
      'acceptingCases', 'maxActiveCases',
    ])
    && isUuid(value.accountId)
    && ['username', 'displayName', 'phone', 'licenseNumber', 'departmentCode', 'title', 'bio']
      .every((key) => typeof value[key] === 'string')
    && isStringArray(value.specialties)
    && ['pending', 'approved', 'rejected'].includes(value.verificationStatus)
    && typeof value.acceptingCases === 'boolean'
    && Number.isSafeInteger(value.maxActiveCases)
}

function isPatientCaseList(value) {
  return isRecord(value) && hasOnlyKeys(value, ['items'])
    && Array.isArray(value.items) && value.items.every(isPatientCase)
}

function isCaseAssignment(value) {
  if (!isRecord(value) || !isUuid(value.caseId)
    || !['waiting', 'assigned', 'accepted', 'completed'].includes(value.status)) return false
  const allowed = ['caseId', 'status', 'doctorId', 'doctorName', 'departmentCode', 'assignedAt']
  return Object.keys(value).every((key) => allowed.includes(key))
}

function isMiniPatientBootstrap(value) {
  return isRecord(value)
    && hasOnlyKeys(value, ['case', 'expiresAt', 'questionnaire', 'accessToken'])
    && isPatientCase(value.case)
    && typeof value.expiresAt === 'string'
    && isQuestionnaire(value.questionnaire)
    && typeof value.accessToken === 'string'
    && value.accessToken.length >= 32
    && value.accessToken.length <= 512
}

function isMeta(value) {
  return isRecord(value)
    && hasOnlyKeys(value, ['apiVersion', 'agentMode', 'questionnaire', 'runtime'])
    && value.apiVersion === 'v1'
    && ['agents', 'kg_only'].includes(value.agentMode)
    && isQuestionnaire(value.questionnaire)
    && (value.runtime === null || (
      isRecord(value.runtime)
      && hasOnlyKeys(value.runtime, [
        'agentVersion', 'kgVersion', 'indexVersion', 'embedderVersion',
      ])
      && Object.values(value.runtime).every((item) => typeof item === 'string')
    ))
}

function isAnswersView(value) {
  return isRecord(value)
    && hasOnlyKeys(value, ['answers', 'revision', 'updatedAt'])
    && Array.isArray(value.answers)
    && value.answers.every(isAnswer)
    && Number.isSafeInteger(value.revision)
    && value.revision >= 0
    && typeof value.updatedAt === 'string'
}

function isAnalysisAccepted(value) {
  return isRecord(value)
    && hasOnlyKeys(value, ['case', 'job'])
    && isPatientCase(value.case)
    && isPatientJob(value.job)
    && value.case.job !== null
    && value.case.job.id === value.job.id
}

function isPatientCase(value) {
  return isRecord(value)
    && hasOnlyKeys(value, [
      'id', 'status', 'analysisStatus', 'urgency', 'department', 'action',
      'preparation', 'safetyNotice', 'job', 'updatedAt', 'revision',
    ])
    && isUuid(value.id)
    && [
      'draft', 'submitted', 'analyzing', 'waiting', 'analysis_failed',
      'needs_clinician_review', 'in_consultation', 'completed',
    ].includes(value.status)
    && ['not_started', 'queued', 'running', 'succeeded', 'failed', 'cancelled']
      .includes(value.analysisStatus)
    && ['routine', 'priority', 'emergency'].includes(value.urgency)
    && (value.department === null || typeof value.department === 'string')
    && (value.action === null || typeof value.action === 'string')
    && Array.isArray(value.preparation)
    && value.preparation.every((item) => typeof item === 'string')
    && typeof value.safetyNotice === 'string'
    && (value.job === null || isPatientJob(value.job))
    && typeof value.updatedAt === 'string'
    && Number.isSafeInteger(value.revision)
    && value.revision >= 0
}

function isPatientJob(value) {
  return isRecord(value)
    && hasOnlyKeys(value, [
      'id', 'status', 'stage', 'progress', 'error', 'createdAt', 'updatedAt',
    ])
    && isUuid(value.id)
    && ['queued', 'running', 'succeeded', 'failed', 'cancelled'].includes(value.status)
    && ['queued', 'analyzing', 'finalizing', 'succeeded', 'failed', 'cancelled']
      .includes(value.stage)
    && Number.isSafeInteger(value.progress)
    && value.progress >= 0
    && value.progress <= 100
    && (value.error === null || [
      'ANALYSIS_UNAVAILABLE', 'ANALYSIS_FAILED', 'ANALYSIS_CANCELLED',
    ].includes(value.error))
    && typeof value.createdAt === 'string'
    && typeof value.updatedAt === 'string'
}

function isMiniDoctorIdentity(value) {
  return isRecord(value)
    && hasOnlyKeys(value, ['doctorId', 'displayName', 'expiresAt', 'accessToken'])
    && typeof value.doctorId === 'string'
    && typeof value.displayName === 'string'
    && typeof value.expiresAt === 'string'
    && typeof value.accessToken === 'string'
    && value.accessToken.length >= 32
    && value.accessToken.length <= 512
}

function isDoctorQueue(value) {
  return isRecord(value)
    && hasOnlyKeys(value, ['items'])
    && Array.isArray(value.items)
    && value.items.every(isDoctorQueueItem)
}

function isDoctorQueueItem(value) {
  return isRecord(value)
    && hasOnlyKeys(value, [
      'id', 'status', 'analysisStatus', 'urgency', 'displayName', 'age', 'sex',
      'chiefComplaint', 'updatedAt', 'revision',
    ])
    && isUuid(value.id)
    && [
      'draft', 'submitted', 'analyzing', 'waiting', 'analysis_failed',
      'needs_clinician_review', 'in_consultation', 'completed',
    ].includes(value.status)
    && ['not_started', 'queued', 'running', 'succeeded', 'failed', 'cancelled']
      .includes(value.analysisStatus)
    && ['routine', 'priority', 'emergency'].includes(value.urgency)
    && typeof value.displayName === 'string'
    && (value.age === null || (Number.isSafeInteger(value.age) && value.age >= 0 && value.age <= 150))
    && ['男', '女', '未知'].includes(value.sex)
    && typeof value.chiefComplaint === 'string'
    && typeof value.updatedAt === 'string'
    && Number.isSafeInteger(value.revision)
    && value.revision >= 0
}

function isDoctorDetail(value) {
  return isRecord(value)
    && hasOnlyKeys(value, ['case', 'revisions'])
    && isDoctorCase(value.case)
    && Array.isArray(value.revisions)
    && value.revisions.every(isRevision)
}

function isDoctorCase(value) {
  const queue = {}
  for (const key of [
    'id', 'status', 'analysisStatus', 'urgency', 'displayName', 'age', 'sex',
    'chiefComplaint', 'updatedAt', 'revision',
  ]) queue[key] = value && value[key]
  return isRecord(value)
    && hasOnlyKeys(value, [
      'id', 'status', 'analysisStatus', 'urgency', 'displayName', 'age', 'sex',
      'chiefComplaint', 'updatedAt', 'revision', 'department', 'action',
      'preparation', 'safetyNotice', 'answers', 'patientStory', 'evidence',
      'mechanisms', 'decisions', 'candidateDirections', 'criticGaps',
      'priorityQuestions', 'reviewRecommendations', 'provenance',
      'knowledgeCitations', 'generatedAt', 'consultation', 'job',
    ])
    && isDoctorQueueItem(queue)
    && (value.department === null || typeof value.department === 'string')
    && (value.action === null || typeof value.action === 'string')
    && isStringArray(value.preparation)
    && typeof value.safetyNotice === 'string'
    && Array.isArray(value.answers)
    && value.answers.every(isAnswer)
    && isStringArray(value.patientStory)
    && Array.isArray(value.evidence)
    && value.evidence.every(isEvidence)
    && Array.isArray(value.mechanisms)
    && value.mechanisms.every(isMechanism)
    && Array.isArray(value.decisions)
    && value.decisions.every(isDecision)
    && isStringArray(value.candidateDirections)
    && isStringArray(value.criticGaps)
    && isStringArray(value.priorityQuestions)
    && isStringArray(value.reviewRecommendations)
    && (value.provenance === null || isProvenance(value.provenance))
    && Array.isArray(value.knowledgeCitations)
    && value.knowledgeCitations.every(isKnowledgeCitation)
    && (value.generatedAt === null || typeof value.generatedAt === 'string')
    && isConsultation(value.consultation)
    && (value.job === null || isDoctorJob(value.job))
}

function isAnswer(value) {
  return isRecord(value)
    && hasOnlyKeys(value, ['questionId', 'value'])
    && typeof value.questionId === 'string'
    && (
      typeof value.value === 'string'
      || Number.isSafeInteger(value.value)
      || (Array.isArray(value.value) && value.value.every((item) => typeof item === 'string'))
    )
}

function isEvidence(value) {
  return isRecord(value)
    && hasOnlyKeys(value, ['id', 'label', 'kind', 'source', 'citations'])
    && typeof value.id === 'string'
    && typeof value.label === 'string'
    && ['positive', 'negative', 'risk'].includes(value.kind)
    && ['patient', 'triage', 'doctor', 'doctor_revision', 'knowledge'].includes(value.source)
    && Array.isArray(value.citations)
    && value.citations.every(isCitation)
}

function isCitation(value) {
  return isRecord(value)
    && hasOnlyKeys(value, ['id', 'title', 'source', 'snippet'])
    && ['id', 'title', 'source', 'snippet'].every((key) => typeof value[key] === 'string')
}

function isKnowledgeCitation(value) {
  return isRecord(value)
    && hasOnlyKeys(value, ['id', 'title', 'source', 'snippet', 'kind', 'score'])
    && ['id', 'title', 'source', 'snippet'].every((key) => typeof value[key] === 'string')
    && ['text_unit', 'entity', 'mechanism_community'].includes(value.kind)
    && typeof value.score === 'number'
    && Number.isFinite(value.score)
}

function isMechanism(value) {
  return isRecord(value)
    && hasOnlyKeys(value, ['id', 'label', 'explanation', 'evidenceIds'])
    && typeof value.id === 'string'
    && typeof value.label === 'string'
    && typeof value.explanation === 'string'
    && isStringArray(value.evidenceIds)
}

function isDecision(value) {
  return isRecord(value)
    && hasOnlyKeys(value, ['id', 'label', 'detail', 'mechanismIds'])
    && typeof value.id === 'string'
    && typeof value.label === 'string'
    && typeof value.detail === 'string'
    && isStringArray(value.mechanismIds)
}

function isProvenance(value) {
  return isRecord(value)
    && hasOnlyKeys(value, [
      'agentVersion', 'promptVersion', 'provider', 'providerModel',
      'providerApiVersion', 'kgVersion', 'indexVersion', 'embedderVersion',
      'retrievalUsed',
    ])
    && [
      'agentVersion', 'promptVersion', 'provider', 'providerModel',
      'providerApiVersion', 'kgVersion', 'indexVersion', 'embedderVersion',
    ].every((key) => typeof value[key] === 'string')
    && typeof value.retrievalUsed === 'boolean'
}

function isConsultation(value) {
  return isRecord(value)
    && hasOnlyKeys(value, [
      'transcript', 'doctorNotes', 'assessment', 'plan', 'savedAt', 'completedAt',
    ])
    && isStringArray(value.transcript)
    && typeof value.doctorNotes === 'string'
    && typeof value.assessment === 'string'
    && typeof value.plan === 'string'
    && (value.savedAt === null || typeof value.savedAt === 'string')
    && (value.completedAt === null || typeof value.completedAt === 'string')
}

function isDoctorJob(value) {
  return isRecord(value)
    && hasOnlyKeys(value, [
      'id', 'status', 'stage', 'progress', 'error', 'createdAt', 'updatedAt',
    ])
    && isUuid(value.id)
    && ['queued', 'running', 'succeeded', 'failed', 'cancelled'].includes(value.status)
    && [
      'queued', 'redacting', 'retrieving', 'evidence', 'mechanism', 'diagnosis',
      'critic', 'finalizing', 'succeeded', 'failed', 'cancelled',
    ].includes(value.stage)
    && Number.isSafeInteger(value.progress)
    && value.progress >= 0
    && value.progress <= 100
    && (value.error === null || typeof value.error === 'string')
    && typeof value.createdAt === 'string'
    && typeof value.updatedAt === 'string'
}

function isRevision(value) {
  return isRecord(value)
    && hasOnlyKeys(value, [
      'id', 'field', 'previousValue', 'nextValue', 'reason', 'createdAt',
    ])
    && typeof value.id === 'string'
    && ['doctor_notes', 'assessment', 'plan'].includes(value.field)
    && typeof value.previousValue === 'string'
    && typeof value.nextValue === 'string'
    && typeof value.reason === 'string'
    && typeof value.createdAt === 'string'
}

function isFeedback(value) {
  return isRecord(value)
    && hasOnlyKeys(value, [
      'id', 'category', 'target', 'comment', 'createdAt', 'revision',
    ])
    && typeof value.id === 'string'
    && ['helpful', 'incorrect', 'unsafe', 'missing_information', 'other']
      .includes(value.category)
    && ['analysis', 'triage', 'consultation'].includes(value.target)
    && typeof value.comment === 'string'
    && typeof value.createdAt === 'string'
    && Number.isSafeInteger(value.revision)
    && value.revision >= 0
}

function isQuestionnaire(value) {
  return isRecord(value)
    && hasOnlyKeys(value, ['schemaVersion', 'questions'])
    && typeof value.schemaVersion === 'string'
    && Array.isArray(value.questions)
    && value.questions.length > 0
    && value.questions.every(isQuestion)
}

function isQuestion(value) {
  return isRecord(value)
    && hasOnlyKeys(value, [
      'id', 'title', 'label', 'type', 'required', 'options', 'placeholder',
    ])
    && typeof value.id === 'string'
    && typeof value.title === 'string'
    && typeof value.label === 'string'
    && ['text', 'integer', 'single', 'multi', 'duration'].includes(value.type)
    && typeof value.required === 'boolean'
    && Array.isArray(value.options)
    && value.options.every(isOption)
    && (value.placeholder === null || typeof value.placeholder === 'string')
}

function isOption(value) {
  return isRecord(value)
    && hasOnlyKeys(value, ['code', 'label', 'exclusive', 'emergency'])
    && typeof value.code === 'string'
    && typeof value.label === 'string'
    && typeof value.exclusive === 'boolean'
    && typeof value.emergency === 'boolean'
}

function hasOnlyKeys(value, expected) {
  const keys = Object.keys(value)
  return keys.length === expected.length && keys.every((key) => expected.includes(key))
}

function isUuid(value) {
  return typeof value === 'string'
    && /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(value)
}

function isRecord(value) {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isStringArray(value) {
  return Array.isArray(value) && value.every((item) => typeof item === 'string')
}

function clone(value) {
  return JSON.parse(JSON.stringify(value))
}

module.exports = {
  createApiTriageService,
  isMiniPatientBootstrap,
  isPatientCase,
}
