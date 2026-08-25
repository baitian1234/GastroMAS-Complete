import type {
  ApiAnalysisAccepted,
  ApiAccountIdentity,
  ApiPatientProfile,
  ApiPatientMedicalRecord,
  ApiSpeechTranscription,
  ApiDoctorProfile,
  ApiPatientCaseList,
  ApiCaseAssignment,
  ApiAnswersView,
  ApiConsultation,
  ApiDoctorCaseDetail,
  ApiDoctorIdentity,
  ApiDoctorQueue,
  ApiDoctorQueueItem,
  ApiFeedback,
  ApiMeta,
  ApiPatientAnalysisJob,
  ApiPatientBootstrap,
  ApiPatientCase,
  ApiQuestionnaire,
  ApiRevision,
  ApiCriticalAssessment,
  ApiClarificationExchange,
  ApiAppointment,
  ApiAppointmentOptions,
  DoctorCaseFilters,
  FeedbackInput,
  RevisionInput,
} from '../api/contracts'
import {
  isApiAnalysisAccepted,
  isApiAccountIdentity,
  isApiPatientProfile,
  isApiPatientMedicalRecord,
  isApiSpeechTranscription,
  isApiDoctorProfile,
  isApiPatientCaseList,
  isApiCaseAssignment,
  isApiAnswersView,
  isApiDoctorCaseDetail,
  isApiDoctorIdentity,
  isApiDoctorQueue,
  isApiFeedback,
  isApiMeta,
  isApiPatientAnalysisJob,
  isApiPatientBootstrap,
  isApiPatientCase,
  isApiRevision,
  isApiCriticalAssessment,
  isApiClarificationExchange,
  isApiAppointment,
  isApiAppointmentOptions,
} from '../api/contracts'
import { ApiProblemError } from '../api/problem'
import type {
  ConsultationRecord,
  DoctorCaseView,
  DoctorQueueCaseView,
  PatientCaseView,
  TriageAnswer,
} from '../domain/triage/types'
import type {
  ClarificationInput,
  DoctorProfileUpdateInput,
  DoctorRegistrationInput,
  PatientIntakeInput,
  PatientProfileUpdateInput,
  PatientRegistrationInput,
  PatientSpeechRecording,
  RemoteTriageService,
} from './TriageService'
import { HttpClient } from './httpClient'
import { PatientResumeRepository, type PatientResume } from './patientResumeRepository'

interface ApiTriageServiceOptions {
  createOperationId?: () => string
}

export class ApiTriageService implements RemoteTriageService {
  private readonly client: HttpClient
  private readonly resume: PatientResumeRepository
  private readonly createOperationId: () => string
  private readonly questionnaires = new Map<string, ApiQuestionnaire>()
  private readonly doctorDetails = new Map<string, ApiDoctorCaseDetail>()
  private readonly doctorOperationIds = new Map<string, string>()

  constructor(
    client: HttpClient,
    resume: PatientResumeRepository,
    options: ApiTriageServiceOptions = {},
  ) {
    this.client = client
    this.resume = resume
    this.createOperationId = options.createOperationId ?? (() => crypto.randomUUID())
  }

  async createSession(): Promise<string> {
    const operationId = this.resume.getOrCreatePendingCreateOperationId(
      this.createOperationId,
    )
    const bootstrap = await this.client.post<ApiPatientBootstrap>(
      '/patient/cases',
      {},
      { idempotencyKey: operationId, validate: isApiPatientBootstrap },
    )
    this.questionnaires.set(bootstrap.case.id, structuredClone(bootstrap.questionnaire))
    this.resume.completePendingCreate(bootstrap.case.id, bootstrap.case.revision)
    this.rememberPatientCase(bootstrap.case)
    return bootstrap.case.id
  }

  async registerPatient(input: PatientRegistrationInput): Promise<ApiAccountIdentity> {
    return await this.client.post<ApiAccountIdentity>(
      '/auth/patients/register', input, { validate: isApiAccountIdentity },
    )
  }

  async loginPatient(username: string, password: string): Promise<ApiAccountIdentity> {
    return await this.client.post<ApiAccountIdentity>(
      '/auth/patients/login', { username, password }, { validate: isApiAccountIdentity },
    )
  }

  async getPatientProfile(): Promise<ApiPatientProfile> {
    return await this.client.get<ApiPatientProfile>(
      '/patient/me', { validate: isApiPatientProfile },
    )
  }

  async updatePatientProfile(input: PatientProfileUpdateInput): Promise<ApiPatientProfile> {
    return await this.client.patch<ApiPatientProfile>(
      '/patient/me', input, { validate: isApiPatientProfile },
    )
  }

  async changePatientPassword(currentPassword: string, newPassword: string): Promise<void> {
    await this.client.put<void>(
      '/patient/me/password', { currentPassword, newPassword },
      { validate: (value): value is void => value === undefined },
    )
  }

  async listPatientCases(): Promise<PatientCaseView[]> {
    const response = await this.client.get<ApiPatientCaseList>(
      '/patient/me/cases', { validate: isApiPatientCaseList },
    )
    return response.items.map(toPatientCaseView)
  }

  async createOwnedSession(): Promise<string> {
    const operationId = this.createOperationId()
    const patientCase = await this.client.post<ApiPatientCase>(
      '/patient/me/cases', {}, { idempotencyKey: operationId, validate: isApiPatientCase },
    )
    this.rememberPatientCase(patientCase)
    return patientCase.id
  }

  async transcribePatientSpeech(
    caseId: string,
    recording: PatientSpeechRecording,
  ): Promise<ApiSpeechTranscription> {
    const form = new FormData()
    form.append('audio', recording.audio, recordingFilename(recording.audio.type))
    form.append('language', recording.language)
    form.append('durationMs', String(recording.durationMs))
    return await this.client.postForm<ApiSpeechTranscription>(
      `/patient/cases/${encodeURIComponent(caseId)}/speech/transcriptions`,
      form,
      {
        idempotencyKey: this.createOperationId(),
        timeoutMs: 120_000,
        validate: isApiSpeechTranscription,
      },
    )
  }

  async savePatientIntake(
    caseId: string,
    input: PatientIntakeInput,
  ): Promise<ApiPatientMedicalRecord> {
    const state = await this.ensurePatientResume(caseId)
    const operationId = this.patientOperationId(caseId, `intake:${state.revision}`)
    const record = await this.client.put<ApiPatientMedicalRecord>(
      `/patient/cases/${encodeURIComponent(caseId)}/intake`,
      { ...input, expectedRevision: state.revision },
      {
        idempotencyKey: operationId,
        ifMatch: state.etag ?? caseEtag(caseId, state.revision),
        validate: isApiPatientMedicalRecord,
      },
    )
    this.rememberPatientRevision(caseId, record.revision)
    return structuredClone(record)
  }

  async getPatientMedicalRecord(caseId: string): Promise<ApiPatientMedicalRecord> {
    const record = await this.client.get<ApiPatientMedicalRecord>(
      `/patient/cases/${encodeURIComponent(caseId)}/medical-record`,
      { validate: isApiPatientMedicalRecord },
    )
    this.rememberPatientRevision(caseId, record.revision)
    return structuredClone(record)
  }

  async assessCriticalCase(
    caseId: string,
    signal?: AbortSignal,
  ): Promise<ApiCriticalAssessment> {
    const state = await this.ensurePatientResume(caseId)
    const operationId = this.patientOperationId(caseId, `assess:${state.revision}`)
    const assessment = await this.client.post<ApiCriticalAssessment>(
      `/patient/cases/${encodeURIComponent(caseId)}/critical-assessment`,
      {},
      {
        idempotencyKey: operationId,
        signal,
        timeoutMs: 90_000,
        validate: isApiCriticalAssessment,
      },
    )
    return structuredClone(assessment)
  }

  async getLatestCriticalAssessment(
    caseId: string,
    signal?: AbortSignal,
  ): Promise<ApiCriticalAssessment | null> {
    try {
      const assessment = await this.client.get<ApiCriticalAssessment>(
        `/patient/cases/${encodeURIComponent(caseId)}/critical-assessment`,
        { signal, validate: isApiCriticalAssessment },
      )
      return structuredClone(assessment)
    } catch (error) {
      // No assessment stored yet (and not disabled-mode, which is synthesised
      // server-side) — treat as "no verdict" rather than a hard failure.
      if (error instanceof ApiProblemError && error.status === 404) return null
      throw error
    }
  }

  async saveClarification(
    caseId: string,
    input: ClarificationInput,
  ): Promise<ApiClarificationExchange> {
    const state = await this.ensurePatientResume(caseId)
    const operationId = this.patientOperationId(caseId, `clarify:${state.revision}`)
    const exchange = await this.client.put<ApiClarificationExchange>(
      `/patient/cases/${encodeURIComponent(caseId)}/clarification`,
      { expectedRevision: state.revision, answers: input.answers },
      {
        idempotencyKey: operationId,
        ifMatch: state.etag ?? caseEtag(caseId, state.revision),
        validate: isApiClarificationExchange,
      },
    )
    // The exchange body carries no case revision; refresh the resume from the
    // medical record so the next mutation's If-Match is current (the case
    // revision advanced when the present illness was appended, decision B).
    await this.getPatientMedicalRecord(caseId)
    return structuredClone(exchange)
  }

  async getCaseAssignment(caseId: string): Promise<ApiCaseAssignment> {
    return await this.client.get<ApiCaseAssignment>(
      `/patient/cases/${encodeURIComponent(caseId)}/assignment`,
      { validate: isApiCaseAssignment },
    )
  }

  async getAppointmentOptions(caseId: string): Promise<ApiAppointmentOptions> {
    return await this.client.get<ApiAppointmentOptions>(
      `/patient/cases/${encodeURIComponent(caseId)}/appointment-options`,
      { validate: isApiAppointmentOptions },
    )
  }

  async createAppointment(
    caseId: string,
    doctorCode: string,
    startsAt: string,
  ): Promise<ApiAppointment> {
    return await this.client.post<ApiAppointment>(
      `/patient/cases/${encodeURIComponent(caseId)}/appointment`,
      { doctorCode, startsAt },
      {
        idempotencyKey: this.createOperationId(),
        validate: isApiAppointment,
      },
    )
  }

  async registerDoctor(input: DoctorRegistrationInput): Promise<ApiAccountIdentity> {
    return await this.client.post<ApiAccountIdentity>(
      '/auth/doctors/register', input, { validate: isApiAccountIdentity },
    )
  }

  async loginDoctorAccount(username: string, password: string): Promise<ApiAccountIdentity> {
    this.doctorDetails.clear()
    this.doctorOperationIds.clear()
    return await this.client.post<ApiAccountIdentity>(
      '/auth/doctors/login', { username, password }, { validate: isApiAccountIdentity },
    )
  }

  async getDoctorProfile(): Promise<ApiDoctorProfile> {
    return await this.client.get<ApiDoctorProfile>(
      '/doctor/me', { validate: isApiDoctorProfile },
    )
  }

  async updateDoctorProfile(input: DoctorProfileUpdateInput): Promise<ApiDoctorProfile> {
    return await this.client.patch<ApiDoctorProfile>(
      '/doctor/me', input, { validate: isApiDoctorProfile },
    )
  }

  async changeDoctorPassword(currentPassword: string, newPassword: string): Promise<void> {
    await this.client.put<void>(
      '/doctor/me/password', { currentPassword, newPassword },
      { validate: (value): value is void => value === undefined },
    )
  }

  async declineCase(caseId: string, reason: string): Promise<void> {
    await this.client.post<ApiDoctorQueue>(
      `/doctor/cases/${encodeURIComponent(caseId)}/decline`,
      { reason }, { validate: isApiDoctorQueue },
    )
    this.doctorDetails.delete(caseId)
  }

  async getQuestionnaire(caseId: string): Promise<ApiQuestionnaire> {
    const questionnaire = this.questionnaires.get(caseId)
    if (questionnaire) return structuredClone(questionnaire)
    const meta = await this.client.get<ApiMeta>('/meta', { validate: isApiMeta })
    this.questionnaires.set(caseId, structuredClone(meta.questionnaire))
    return structuredClone(meta.questionnaire)
  }

  getPatientResume() {
    const value = this.resume.read()
    if (!value) return null
    return {
      caseId: value.caseId,
      ...(value.currentQuestionId ? { currentQuestionId: value.currentQuestionId } : {}),
      ...(value.jobId ? { jobId: value.jobId } : {}),
    }
  }

  setCurrentQuestion(caseId: string, questionId: string): void {
    this.resume.update(caseId, { currentQuestionId: questionId })
  }

  async getAnswers(caseId: string): Promise<TriageAnswer[]> {
    const response = await this.client.get<ApiAnswersView>(
      `/patient/cases/${encodeURIComponent(caseId)}/answers`,
      { validate: isApiAnswersView },
    )
    this.rememberPatientRevision(caseId, response.revision)
    return structuredClone(response.answers)
  }

  async saveAnswers(caseId: string, answers: TriageAnswer[]): Promise<void> {
    const state = await this.ensurePatientResume(caseId)
    const operationId = this.patientOperationId(caseId, `answers:${state.revision}`)
    const response = await this.client.put<ApiAnswersView>(
      `/patient/cases/${encodeURIComponent(caseId)}/answers`,
      { answers, expectedRevision: state.revision },
      {
        idempotencyKey: operationId,
        ifMatch: state.etag ?? caseEtag(caseId, state.revision),
        validate: isApiAnswersView,
      },
    )
    this.rememberPatientRevision(caseId, response.revision)
  }

  async submitTriage(caseId: string): Promise<PatientCaseView> {
    const state = await this.ensurePatientResume(caseId)
    const operationId = this.patientOperationId(caseId, `submit:${state.revision}`)
    const response = await this.client.post<ApiAnalysisAccepted>(
      `/patient/cases/${encodeURIComponent(caseId)}/submit`,
      { expectedRevision: state.revision },
      {
        idempotencyKey: operationId,
        ifMatch: state.etag ?? caseEtag(caseId, state.revision),
        validate: isApiAnalysisAccepted,
      },
    )
    this.rememberPatientCase(response.case, response.job.id)
    return toPatientCaseView(response.case)
  }

  async getPatientCase(caseId: string): Promise<PatientCaseView> {
    const response = await this.client.get<ApiPatientCase>(
      `/patient/cases/${encodeURIComponent(caseId)}`,
      { validate: isApiPatientCase },
    )
    this.rememberPatientCase(response)
    return toPatientCaseView(response)
  }

  async getAnalysisJob(jobId: string, signal?: AbortSignal): Promise<ApiPatientAnalysisJob> {
    return await this.client.get<ApiPatientAnalysisJob>(
      `/patient/analysis-jobs/${encodeURIComponent(jobId)}`,
      { signal, validate: isApiPatientAnalysisJob },
    )
  }

  async retryAnalysis(jobId: string): Promise<PatientCaseView> {
    const state = this.requireCurrentPatientResume()
    const operationId = this.patientOperationId(
      state.caseId,
      `retry:${state.revision}:${jobId}`,
    )
    const response = await this.client.post<ApiAnalysisAccepted>(
      `/patient/analysis-jobs/${encodeURIComponent(jobId)}/retry`,
      { expectedRevision: state.revision },
      {
        idempotencyKey: operationId,
        ifMatch: state.etag ?? caseEtag(state.caseId, state.revision),
        validate: isApiAnalysisAccepted,
      },
    )
    this.rememberPatientCase(response.case, response.job.id)
    return toPatientCaseView(response.case)
  }

  async logoutPatient(): Promise<void> {
    await this.client.delete<void>('/patient/sessions/current')
    this.resume.clear()
    this.questionnaires.clear()
  }

  async loginDoctor(accessCode: string): Promise<ApiDoctorIdentity> {
    const identity = await this.client.post<ApiDoctorIdentity>(
      '/doctor/sessions',
      { accessCode },
      { validate: isApiDoctorIdentity },
    )
    this.doctorDetails.clear()
    this.doctorOperationIds.clear()
    return identity
  }

  async logoutDoctor(): Promise<void> {
    await this.client.delete<void>('/doctor/sessions/current')
    this.doctorDetails.clear()
    this.doctorOperationIds.clear()
  }

  async listDoctorCases(filters: DoctorCaseFilters = {}): Promise<DoctorQueueCaseView[]> {
    const query = new URLSearchParams()
    if (filters.status) query.set('status', filters.status)
    if (filters.urgency) query.set('urgency', filters.urgency)
    const suffix = query.size > 0 ? `?${query.toString()}` : ''
    const response = await this.client.get<ApiDoctorQueue>(
      `/doctor/cases${suffix}`,
      { validate: isApiDoctorQueue },
    )
    return response.items.map(toDoctorQueueView)
  }

  async getDoctorCase(caseId: string): Promise<DoctorCaseView> {
    const detail = await this.fetchDoctorDetail(caseId)
    return toDoctorCaseView(detail)
  }

  async startConsultation(caseId: string): Promise<DoctorCaseView> {
    const current = await this.ensureDoctorDetail(caseId)
    const revision = current.case.revision
    const detail = await this.client.post<ApiDoctorCaseDetail>(
      `/doctor/cases/${encodeURIComponent(caseId)}/start`,
      { expectedRevision: revision },
      { ...this.doctorMutationOptions('start', caseId, revision), validate: isApiDoctorCaseDetail },
    )
    return this.rememberDoctorDetail(detail)
  }

  async saveConsultation(
    caseId: string,
    patch: Pick<ConsultationRecord, 'doctorNotes' | 'assessment' | 'plan'>,
  ): Promise<DoctorCaseView> {
    const current = await this.ensureDoctorDetail(caseId)
    const revision = current.case.revision
    const draft = consultationDraft(current.case.consultation, patch)
    const detail = await this.client.put<ApiDoctorCaseDetail>(
      `/doctor/cases/${encodeURIComponent(caseId)}/consultation`,
      { expectedRevision: revision, draft },
      { ...this.doctorMutationOptions('consultation', caseId, revision), validate: isApiDoctorCaseDetail },
    )
    return this.rememberDoctorDetail(detail)
  }

  async completeConsultation(caseId: string): Promise<DoctorCaseView> {
    const current = await this.ensureDoctorDetail(caseId)
    const revision = current.case.revision
    const finalDraft = consultationDraft(current.case.consultation)
    const detail = await this.client.post<ApiDoctorCaseDetail>(
      `/doctor/cases/${encodeURIComponent(caseId)}/complete`,
      { expectedRevision: revision, finalDraft },
      { ...this.doctorMutationOptions('complete', caseId, revision), validate: isApiDoctorCaseDetail },
    )
    return this.rememberDoctorDetail(detail)
  }

  async saveRevision(
    caseId: string,
    field: 'assessment' | 'plan',
    next: string,
  ): Promise<DoctorCaseView> {
    return await this.createRevision(caseId, {
      field,
      nextValue: next,
      reason: '医生修订',
    })
  }

  async createRevision(
    caseId: string,
    input: RevisionInput,
  ): Promise<DoctorCaseView> {
    const current = await this.ensureDoctorDetail(caseId)
    const revision = current.case.revision
    await this.client.post<ApiRevision>(
      `/doctor/cases/${encodeURIComponent(caseId)}/revisions`,
      {
        expectedRevision: revision,
        ...input,
      },
      { ...this.doctorMutationOptions('revision', caseId, revision), validate: isApiRevision },
    )
    return toDoctorCaseView(await this.fetchDoctorDetail(caseId))
  }

  async submitFeedback(caseId: string, input: FeedbackInput): Promise<ApiFeedback> {
    const current = await this.ensureDoctorDetail(caseId)
    const revision = current.case.revision
    const feedback = await this.client.post<ApiFeedback>(
      `/doctor/cases/${encodeURIComponent(caseId)}/feedback`,
      { expectedRevision: revision, ...input },
      { ...this.doctorMutationOptions('feedback', caseId, revision), validate: isApiFeedback },
    )
    this.doctorDetails.set(caseId, {
      ...current,
      case: { ...current.case, revision: feedback.revision },
    })
    return feedback
  }

  private async ensurePatientResume(caseId: string): Promise<PatientResume> {
    const state = this.resume.read()
    if (state?.caseId === caseId) return state
    await this.getPatientCase(caseId)
    const restored = this.resume.read()
    if (!restored || restored.caseId !== caseId) throw new Error('无法恢复患者病例')
    return restored
  }

  private requireCurrentPatientResume(): PatientResume {
    const state = this.resume.read()
    if (!state) throw new Error('无法恢复患者病例')
    return state
  }

  private patientOperationId(caseId: string, operation: string): string {
    return this.resume.getOrCreateOperationId(caseId, operation, this.createOperationId)
  }

  private rememberPatientRevision(caseId: string, revision: number): void {
    const current = this.resume.read()
    this.resume.save({
      ...(current?.caseId === caseId ? current : { caseId, revision }),
      caseId,
      revision,
      etag: caseEtag(caseId, revision),
    })
  }

  private rememberPatientCase(patientCase: ApiPatientCase, jobId?: string): void {
    const current = this.resume.read()
    this.resume.save({
      ...(current?.caseId === patientCase.id ? current : { caseId: patientCase.id, revision: patientCase.revision }),
      caseId: patientCase.id,
      revision: patientCase.revision,
      etag: caseEtag(patientCase.id, patientCase.revision),
      ...(jobId ?? patientCase.job?.id ?? current?.jobId
        ? { jobId: jobId ?? patientCase.job?.id ?? current?.jobId }
        : {}),
    })
  }

  private async fetchDoctorDetail(caseId: string): Promise<ApiDoctorCaseDetail> {
    const detail = await this.client.get<ApiDoctorCaseDetail>(
      `/doctor/cases/${encodeURIComponent(caseId)}`,
      { validate: isApiDoctorCaseDetail },
    )
    this.doctorDetails.set(caseId, detail)
    return detail
  }

  private async ensureDoctorDetail(caseId: string): Promise<ApiDoctorCaseDetail> {
    return this.doctorDetails.get(caseId) ?? await this.fetchDoctorDetail(caseId)
  }

  private rememberDoctorDetail(detail: ApiDoctorCaseDetail): DoctorCaseView {
    this.doctorDetails.set(detail.case.id, detail)
    return toDoctorCaseView(detail)
  }

  private doctorMutationOptions(operation: string, caseId: string, revision: number) {
    const key = `${operation}:${caseId}:${revision}`
    let operationId = this.doctorOperationIds.get(key)
    if (!operationId) {
      operationId = this.createOperationId()
      if (this.doctorOperationIds.size >= 64) {
        const oldest = this.doctorOperationIds.keys().next().value
        if (oldest) this.doctorOperationIds.delete(oldest)
      }
      this.doctorOperationIds.set(key, operationId)
    }
    return { idempotencyKey: operationId, ifMatch: caseEtag(caseId, revision) }
  }
}

export function caseEtag(caseId: string, revision: number): string {
  return `"case-${caseId}-r${revision}"`
}

function consultationDraft(
  current: ApiConsultation,
  patch: Pick<ConsultationRecord, 'doctorNotes' | 'assessment' | 'plan'> = current,
) {
  return {
    transcript: [...current.transcript],
    doctorNotes: patch.doctorNotes,
    assessment: patch.assessment,
    plan: patch.plan,
  }
}

function toPatientCaseView(value: ApiPatientCase): PatientCaseView {
  return {
    id: value.id,
    status: value.status,
    analysisStatus: value.analysisStatus,
    department: value.department,
    departmentCode: value.departmentCode,
    urgency: value.urgency,
    action: value.action,
    possibleDirections: [...value.possibleDirections],
    recommendedExams: [...value.recommendedExams],
    management: [...value.management],
    preparation: [...value.preparation],
    safetyNotice: value.safetyNotice,
    job: value.job ? structuredClone(value.job) : null,
    updatedAt: value.updatedAt,
    revision: value.revision,
  }
}

function toDoctorQueueView(value: ApiDoctorQueueItem): DoctorQueueCaseView {
  return {
    id: value.id,
    status: value.status,
    analysisStatus: value.analysisStatus,
    urgency: value.urgency,
    displayName: value.displayName,
    age: value.age,
    sex: value.sex,
    chiefComplaint: value.chiefComplaint,
    updatedAt: value.updatedAt,
    revision: value.revision,
  }
}

function toDoctorCaseView(detail: ApiDoctorCaseDetail): DoctorCaseView {
  const value = detail.case
  return {
    id: value.id,
    scenarioId: 'remote-api',
    displayName: value.displayName,
    age: value.age,
    sex: value.sex,
    createdAt: value.updatedAt,
    status: value.status,
    analysisStatus: value.analysisStatus,
    urgency: value.urgency,
    chiefComplaint: value.chiefComplaint,
    answers: structuredClone(value.answers),
    patientResult: {
      department: value.department,
      action: value.action,
      preparation: [...value.preparation],
      safetyNotice: value.safetyNotice,
    },
    clinicalAnalysis: {
      patientStory: [...value.patientStory],
      evidence: value.evidence.map(({ id, label, kind, source }) => ({ id, label, kind, source })),
      mechanisms: value.mechanisms.map(({ id, label, explanation }) => ({ id, label, explanation })),
      decisions: value.decisions.map(({ id, label, detail: decisionDetail }) => ({
        id,
        label,
        detail: decisionDetail,
      })),
      candidateDirections: [...value.candidateDirections],
      criticGaps: [...value.criticGaps],
      sourceCount: {
        answers: value.answers.length,
        history: value.patientStory.length,
        knowledge: value.knowledgeCitations.length,
      },
      provenance: value.provenance ? {
        agentVersion: value.provenance.agentVersion,
        kgVersion: value.provenance.kgVersion,
        indexVersion: value.provenance.indexVersion,
        embedderVersion: value.provenance.embedderVersion,
        retrievalUsed: value.provenance.retrievalUsed,
      } : null,
    },
    consultation: {
      transcript: [...value.consultation.transcript],
      doctorNotes: value.consultation.doctorNotes,
      assessment: value.consultation.assessment,
      plan: value.consultation.plan,
      revisions: detail.revisions
        .filter((revision) => ['doctor_notes', 'assessment', 'plan'].includes(revision.field))
        .map((revision) => ({
          id: revision.id,
          field: revision.field === 'doctor_notes' ? 'doctorNotes' as const : revision.field,
          previous: revision.previousValue,
          next: revision.nextValue,
          createdAt: revision.createdAt,
        })),
      ...(value.consultation.savedAt ? { savedAt: value.consultation.savedAt } : {}),
      ...(value.consultation.completedAt ? { completedAt: value.consultation.completedAt } : {}),
    },
    priorityQuestions: [...value.priorityQuestions],
    patientName: detail.patientName,
    presentIllness: detail.presentIllness,
    clarificationHistory: structuredClone(detail.clarificationHistory),
    updatedAt: value.updatedAt,
    revision: value.revision,
  }
}

function recordingFilename(mimeType: string): string {
  if (mimeType.includes('mp4')) return 'complaint.m4a'
  if (mimeType.includes('ogg')) return 'complaint.ogg'
  if (mimeType.includes('wav')) return 'complaint.wav'
  return 'complaint.webm'
}
