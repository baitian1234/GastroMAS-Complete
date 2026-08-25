import type { AnswerValue } from '../domain/triage/types'

export type ApiCaseStatus =
  | 'draft'
  | 'submitted'
  | 'analyzing'
  | 'waiting'
  | 'analysis_failed'
  | 'needs_clinician_review'
  | 'in_consultation'
  | 'completed'
export type ApiAnalysisStatus =
  | 'not_started'
  | 'queued'
  | 'running'
  | 'succeeded'
  | 'failed'
  | 'cancelled'
export type ApiUrgency = 'routine' | 'priority' | 'emergency'
export type ApiJobStatus = 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled'

export interface ApiQuestionnaireOption {
  code: string
  label: string
  exclusive: boolean
  emergency: boolean
}

export interface ApiQuestionnaireQuestion {
  id: string
  title: string
  label: string
  type: 'text' | 'integer' | 'single' | 'multi' | 'duration'
  required: boolean
  options: ApiQuestionnaireOption[]
  placeholder: string | null
}

export interface ApiQuestionnaire {
  schemaVersion: string
  questions: ApiQuestionnaireQuestion[]
}

export interface ApiAnswer {
  questionId: string
  value: AnswerValue
}

export interface ApiPatientAnalysisJob {
  id: string
  status: ApiJobStatus
  stage: 'queued' | 'analyzing' | 'finalizing' | 'succeeded' | 'failed' | 'cancelled'
  progress: number
  error: 'ANALYSIS_UNAVAILABLE' | 'ANALYSIS_FAILED' | 'ANALYSIS_CANCELLED' | null
  createdAt: string
  updatedAt: string
}

export interface ApiPatientCase {
  id: string
  status: ApiCaseStatus
  analysisStatus: ApiAnalysisStatus
  urgency: ApiUrgency
  department: string | null
  departmentCode: string | null
  action: string | null
  possibleDirections: string[]
  recommendedExams: string[]
  management: string[]
  preparation: string[]
  safetyNotice: string
  job: ApiPatientAnalysisJob | null
  updatedAt: string
  revision: number
}

export interface ApiPatientBootstrap {
  case: ApiPatientCase
  expiresAt: string
  questionnaire: ApiQuestionnaire
}

export interface ApiMeta {
  apiVersion: 'v1'
  agentMode: 'agents' | 'kg_only'
  questionnaire: ApiQuestionnaire
  runtime: ApiRuntimeVersion | null
}

export interface ApiRuntimeVersion {
  agentVersion: string
  kgVersion: string
  indexVersion: string
  embedderVersion: string
}

export interface ApiAnswersView {
  answers: ApiAnswer[]
  revision: number
  updatedAt: string
}

export interface ApiAnalysisAccepted {
  case: ApiPatientCase
  job: ApiPatientAnalysisJob
}

export interface ApiAccountIdentity {
  accountId: string
  role: 'patient' | 'doctor'
  displayName: string
  expiresAt: string
  accessToken?: string
}

export interface ApiPatientProfile {
  accountId: string
  username: string
  displayName: string
  phone: string
  birthDate: string | null
  sex: '男' | '女' | '未知'
  emergencyContactName: string | null
  emergencyContactPhone: string | null
}

export interface ApiDoctorProfile {
  accountId: string
  username: string
  displayName: string
  phone: string
  licenseNumber: string
  departmentCode: string
  title: string
  specialties: string[]
  bio: string
  verificationStatus: 'pending' | 'approved' | 'rejected'
  acceptingCases: boolean
  maxActiveCases: number
}

export interface ApiPatientCaseList {
  items: ApiPatientCase[]
}

export interface ApiSpeechTranscription {
  transcriptionId: string
  text: string
  language: string
  durationMs: number
  status: 'completed'
}

export interface ApiPatientMedicalRecord {
  caseId: string
  patientName: string
  age: number
  sex: '男' | '女'
  chiefComplaint: string
  /** Accumulated 现病史 (decision B); optional for backward compatibility. */
  presentIllness?: string
  updatedAt: string
  revision: number
}

export type ApiCriticalAssessmentMode = 'stub' | 'rules' | 'llm' | 'disabled'

export interface ApiMissingDimension {
  dimension: string
  reason: string
}

export interface ApiFollowUpPrompt {
  id: string
  dimension: string
  promptText: string
  expects: 'free_text' | 'single' | 'multi'
  options: string[]
}

export interface ApiCriticalAssessment {
  caseId: string
  mode: ApiCriticalAssessmentMode
  sufficient: boolean
  missingDimensions: ApiMissingDimension[]
  followUpPrompts: ApiFollowUpPrompt[]
  confidence: number
  agentVersion: string
  assessedAt: string
  round: number
  maxRounds: number
  notice: string | null
}

export interface ApiClarificationAnswer {
  promptId: string
  value: string
}

export interface ApiClarificationExchange {
  id: string
  caseId: string
  round: number
  prompts: ApiFollowUpPrompt[]
  answers: ApiClarificationAnswer[]
  appendedPresentIllness: string
  createdAt: string
}

export interface ClarificationAnswerInput {
  promptId: string
  value: string
}

export interface ApiCaseAssignment {
  caseId: string
  status: 'waiting' | 'assigned' | 'accepted' | 'completed'
  doctorId?: string
  doctorName?: string
  departmentCode?: string
  assignedAt?: string
}

export interface ApiDoctorIdentity {
  doctorId: string
  displayName: string
  expiresAt: string
}

export interface ApiDoctorQueueItem {
  id: string
  status: ApiCaseStatus
  analysisStatus: ApiAnalysisStatus
  urgency: ApiUrgency
  displayName: string
  age: number | null
  sex: '男' | '女' | '未知'
  chiefComplaint: string
  updatedAt: string
  revision: number
}

export interface ApiDoctorQueue {
  items: ApiDoctorQueueItem[]
}

export interface ApiCitation {
  id: string
  title: string
  source: string
  snippet: string
}

export interface ApiKnowledgeCitation extends ApiCitation {
  kind: 'text_unit' | 'entity' | 'mechanism_community'
  score: number
}

export interface ApiEvidence {
  id: string
  label: string
  kind: 'positive' | 'negative' | 'risk'
  source: 'patient' | 'triage' | 'doctor' | 'doctor_revision' | 'knowledge'
  citations: ApiCitation[]
}

export interface ApiMechanism {
  id: string
  label: string
  explanation: string
  evidenceIds: string[]
}

export interface ApiDecision {
  id: string
  label: string
  detail: string
  mechanismIds: string[]
}

export interface ApiAnalysisProvenance {
  agentVersion: string
  promptVersion: string
  provider: string
  providerModel: string
  providerApiVersion: string
  kgVersion: string
  indexVersion: string
  embedderVersion: string
  retrievalUsed: boolean
}

export interface ApiConsultation {
  transcript: string[]
  doctorNotes: string
  assessment: string
  plan: string
  savedAt: string | null
  completedAt: string | null
}

export interface ApiAnalysisJob {
  id: string
  status: ApiJobStatus
  stage:
    | 'queued'
    | 'redacting'
    | 'retrieving'
    | 'evidence'
    | 'mechanism'
    | 'diagnosis'
    | 'critic'
    | 'finalizing'
    | 'succeeded'
    | 'failed'
    | 'cancelled'
  progress: number
  error: string | null
  createdAt: string
  updatedAt: string
}

export interface ApiDoctorCase extends ApiDoctorQueueItem {
  department: string | null
  action: string | null
  preparation: string[]
  safetyNotice: string
  answers: ApiAnswer[]
  patientStory: string[]
  evidence: ApiEvidence[]
  mechanisms: ApiMechanism[]
  decisions: ApiDecision[]
  candidateDirections: string[]
  criticGaps: string[]
  priorityQuestions: string[]
  reviewRecommendations: string[]
  provenance: ApiAnalysisProvenance | null
  knowledgeCitations: ApiKnowledgeCitation[]
  generatedAt: string | null
  consultation: ApiConsultation
  job: ApiAnalysisJob | null
}

export interface ApiRevision {
  id: string
  field: 'doctor_notes' | 'assessment' | 'plan'
  previousValue: string
  nextValue: string
  reason: string
  createdAt: string
}

export interface RevisionInput {
  field: 'doctor_notes' | 'assessment' | 'plan'
  nextValue: string
  reason: string
}

export interface ApiDoctorCaseDetail {
  case: ApiDoctorCase
  patientName: string | null
  presentIllness: string
  clarificationHistory: ApiDoctorClarificationHistory[]
  revisions: ApiRevision[]
}

export interface ApiDoctorClarificationPromptAnswer {
  promptId: string
  promptText: string
  answerText: string | null
}

export interface ApiDoctorClarificationHistory {
  round: number
  promptAnswers: ApiDoctorClarificationPromptAnswer[]
}

export interface ApiAppointmentDepartment {
  code: string
  name: string
}

export interface ApiAppointmentSlot {
  startsAt: string
  endsAt: string
  displayTime: string
}

export interface ApiAppointmentDoctor {
  doctorCode: string
  displayName: string
  title: string
  departmentName: string
  bio: string
  specialtyTags: string[]
  matchReason: string
  sourceUrl: string
  slots: ApiAppointmentSlot[]
}

export interface ApiAppointment {
  id: string
  caseId: string
  doctorCode: string
  doctorName: string
  departmentCode: string
  departmentName: string
  startsAt: string
  endsAt: string
  createdAt: string
  timezone: 'Asia/Shanghai'
}

export interface ApiAppointmentOptions {
  caseId: string
  date: string
  timezone: 'Asia/Shanghai'
  department: ApiAppointmentDepartment
  visitDirection: string | null
  doctors: ApiAppointmentDoctor[]
  appointment: ApiAppointment | null
}

export type FeedbackCategory = 'helpful' | 'incorrect' | 'unsafe' | 'missing_information' | 'other'
export type FeedbackTarget = 'analysis' | 'triage' | 'consultation'

export interface FeedbackInput {
  category: FeedbackCategory
  target: FeedbackTarget
  comment: string
}

export interface ApiFeedback extends FeedbackInput {
  id: string
  createdAt: string
  revision: number
}

export interface DoctorCaseFilters {
  status?: ApiCaseStatus
  urgency?: ApiUrgency
}

const UUID_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/
const CASE_STATUSES = new Set<ApiCaseStatus>([
  'draft', 'submitted', 'analyzing', 'waiting', 'analysis_failed',
  'needs_clinician_review', 'in_consultation', 'completed',
])
const ANALYSIS_STATUSES = new Set<ApiAnalysisStatus>([
  'not_started', 'queued', 'running', 'succeeded', 'failed', 'cancelled',
])
const URGENCIES = new Set<ApiUrgency>(['routine', 'priority', 'emergency'])
const JOB_STATUSES = new Set<ApiJobStatus>(['queued', 'running', 'succeeded', 'failed', 'cancelled'])

export function isApiAccountIdentity(value: unknown): value is ApiAccountIdentity {
  if (!isRecord(value)) return false
  const allowed = ['accountId', 'role', 'displayName', 'expiresAt', 'accessToken']
  const keys = Object.keys(value)
  return keys.every((key) => allowed.includes(key)) &&
    keys.length >= 4 && isUuid(value.accountId) &&
    isOneOf(value.role, ['patient', 'doctor']) && isString(value.displayName) &&
    isString(value.expiresAt) && (value.accessToken === undefined || isString(value.accessToken))
}

export function isApiPatientProfile(value: unknown): value is ApiPatientProfile {
  return isRecord(value) && hasOnlyKeys(value, [
    'accountId', 'username', 'displayName', 'phone', 'birthDate', 'sex',
    'emergencyContactName', 'emergencyContactPhone',
  ]) && isUuid(value.accountId) && isString(value.username) &&
    isString(value.displayName) && isString(value.phone) &&
    isNullableString(value.birthDate) && isOneOf(value.sex, ['男', '女', '未知']) &&
    isNullableString(value.emergencyContactName) && isNullableString(value.emergencyContactPhone)
}

export function isApiDoctorProfile(value: unknown): value is ApiDoctorProfile {
  return isRecord(value) && hasOnlyKeys(value, [
    'accountId', 'username', 'displayName', 'phone', 'licenseNumber',
    'departmentCode', 'title', 'specialties', 'bio', 'verificationStatus',
    'acceptingCases', 'maxActiveCases',
  ]) && isUuid(value.accountId) && ['username', 'displayName', 'phone', 'licenseNumber',
    'departmentCode', 'title', 'bio'].every((key) => isString(value[key])) &&
    isStringArray(value.specialties) &&
    isOneOf(value.verificationStatus, ['pending', 'approved', 'rejected']) &&
    typeof value.acceptingCases === 'boolean' && Number.isSafeInteger(value.maxActiveCases)
}

export function isApiPatientCaseList(value: unknown): value is ApiPatientCaseList {
  return isRecord(value) && hasOnlyKeys(value, ['items']) &&
    isArrayOf(value.items, isApiPatientCase)
}

export function isApiSpeechTranscription(value: unknown): value is ApiSpeechTranscription {
  return isRecord(value) && hasOnlyKeys(value, [
    'transcriptionId', 'text', 'language', 'durationMs', 'status',
  ]) && isUuid(value.transcriptionId) && isString(value.text) &&
    value.text.trim().length > 0 && value.text.length <= 2_000 &&
    isString(value.language) && value.language.length >= 2 && value.language.length <= 16 &&
    Number.isSafeInteger(value.durationMs) &&
    Number(value.durationMs) >= 0 && Number(value.durationMs) <= 300_000 &&
    value.status === 'completed'
}

export function isApiPatientMedicalRecord(value: unknown): value is ApiPatientMedicalRecord {
  return isRecord(value) &&
    hasKeysWithin(value, [
      'caseId', 'patientName', 'age', 'sex', 'chiefComplaint',
      'presentIllness', 'revision', 'updatedAt',
    ]) && isUuid(value.caseId) && isString(value.patientName) &&
    value.patientName.trim().length > 0 && value.patientName.length <= 120 &&
    Number.isSafeInteger(value.age) && Number(value.age) >= 0 && Number(value.age) <= 150 &&
    isOneOf(value.sex, ['男', '女']) && isString(value.chiefComplaint) &&
    value.chiefComplaint.trim().length > 0 && value.chiefComplaint.length <= 500 &&
    (value.presentIllness === undefined || (
      isString(value.presentIllness) && value.presentIllness.length <= 8_000
    )) &&
    isRevision(value.revision) && isString(value.updatedAt)
}

const CRITICAL_ASSESSMENT_MODES = new Set<ApiCriticalAssessmentMode>([
  'stub', 'rules', 'llm', 'disabled',
])
const FOLLOW_UP_EXPECTS = new Set<ApiFollowUpPrompt['expects']>([
  'free_text', 'single', 'multi',
])
const MAX_CRITICAL_FOLLOW_UP_PROMPTS = 3

export function isApiMissingDimension(value: unknown): value is ApiMissingDimension {
  return isRecord(value) && hasOnlyKeys(value, ['dimension', 'reason']) &&
    isString(value.dimension) && value.dimension.length >= 1 && value.dimension.length <= 64 &&
    isString(value.reason) && value.reason.length >= 1 && value.reason.length <= 300
}

export function isApiFollowUpPrompt(value: unknown): value is ApiFollowUpPrompt {
  return isRecord(value) && hasOnlyKeys(value, [
    'id', 'dimension', 'promptText', 'expects', 'options',
  ]) && isString(value.id) && /^[a-z][a-z0-9_]{0,63}$/.test(value.id) &&
    isString(value.dimension) && value.dimension.length >= 1 && value.dimension.length <= 64 &&
    isString(value.promptText) && value.promptText.length >= 1 && value.promptText.length <= 500 &&
    isSetMember(value.expects, FOLLOW_UP_EXPECTS) &&
    isStringArray(value.options) && value.options.length <= 12
}

export function isApiCriticalAssessment(value: unknown): value is ApiCriticalAssessment {
  return isRecord(value) && hasOnlyKeys(value, [
    'caseId', 'mode', 'sufficient', 'missingDimensions', 'followUpPrompts',
    'confidence', 'agentVersion', 'assessedAt', 'round', 'maxRounds', 'notice',
  ]) && isUuid(value.caseId) && isSetMember(value.mode, CRITICAL_ASSESSMENT_MODES) &&
    typeof value.sufficient === 'boolean' &&
    isArrayOf(value.missingDimensions, isApiMissingDimension) &&
    value.missingDimensions.length <= MAX_CRITICAL_FOLLOW_UP_PROMPTS &&
    isArrayOf(value.followUpPrompts, isApiFollowUpPrompt) &&
    value.followUpPrompts.length <= MAX_CRITICAL_FOLLOW_UP_PROMPTS &&
    (value.sufficient ? value.followUpPrompts.length === 0 : value.followUpPrompts.length > 0) &&
    typeof value.confidence === 'number' && Number.isFinite(value.confidence) &&
    Number(value.confidence) >= 0 && Number(value.confidence) <= 1 &&
    isString(value.agentVersion) && value.agentVersion.length >= 1 &&
    isString(value.assessedAt) &&
    Number.isSafeInteger(value.round) && Number(value.round) >= 0 &&
    Number.isSafeInteger(value.maxRounds) && Number(value.maxRounds) >= 0 &&
    (value.notice === null || isString(value.notice))
}

export function isApiClarificationExchange(value: unknown): value is ApiClarificationExchange {
  return isRecord(value) && hasOnlyKeys(value, [
    'id', 'caseId', 'round', 'prompts', 'answers',
    'appendedPresentIllness', 'createdAt',
  ]) && isUuid(value.id) && isUuid(value.caseId) &&
    Number.isSafeInteger(value.round) && Number(value.round) >= 1 &&
    isArrayOf(value.prompts, isApiFollowUpPrompt) &&
    value.prompts.length <= MAX_CRITICAL_FOLLOW_UP_PROMPTS &&
    isArrayOf(value.answers, isApiClarificationAnswer) &&
    value.answers.length <= MAX_CRITICAL_FOLLOW_UP_PROMPTS &&
    isString(value.appendedPresentIllness) && value.appendedPresentIllness.length <= 8_000 &&
    isString(value.createdAt)
}

function isApiClarificationAnswer(value: unknown): value is ApiClarificationAnswer {
  return isRecord(value) && hasOnlyKeys(value, ['promptId', 'value']) &&
    isString(value.promptId) && /^[a-z][a-z0-9_]{0,63}$/.test(value.promptId) &&
    isString(value.value) && value.value.length >= 1 && value.value.length <= 2_000
}

export function isApiCaseAssignment(value: unknown): value is ApiCaseAssignment {
  if (!isRecord(value)) return false
  const allowed = ['caseId', 'status', 'doctorId', 'doctorName', 'departmentCode', 'assignedAt']
  return Object.keys(value).every((key) => allowed.includes(key)) &&
    isUuid(value.caseId) && isOneOf(value.status, ['waiting', 'assigned', 'accepted', 'completed']) &&
    (value.doctorId === undefined || isUuid(value.doctorId)) &&
    (value.doctorName === undefined || isString(value.doctorName)) &&
    (value.departmentCode === undefined || isString(value.departmentCode)) &&
    (value.assignedAt === undefined || isString(value.assignedAt))
}

export function isApiPatientBootstrap(value: unknown): value is ApiPatientBootstrap {
  return isRecord(value) && hasOnlyKeys(value, ['case', 'expiresAt', 'questionnaire']) &&
    isApiPatientCase(value.case) &&
    isString(value.expiresAt) && isApiQuestionnaire(value.questionnaire)
}

export function isApiMeta(value: unknown): value is ApiMeta {
  return isRecord(value) && hasOnlyKeys(value, [
    'apiVersion', 'agentMode', 'questionnaire', 'runtime',
  ]) &&
    value.apiVersion === 'v1' && isOneOf(value.agentMode, ['agents', 'kg_only']) &&
    isApiQuestionnaire(value.questionnaire) &&
    (value.runtime === null || isApiRuntimeVersion(value.runtime))
}

export function isApiAnswersView(value: unknown): value is ApiAnswersView {
  return isRecord(value) && hasOnlyKeys(value, ['answers', 'revision', 'updatedAt']) &&
    isArrayOf(value.answers, isApiAnswer) &&
    isRevision(value.revision) && isString(value.updatedAt)
}

export function isApiAnalysisAccepted(value: unknown): value is ApiAnalysisAccepted {
  return isRecord(value) && hasOnlyKeys(value, ['case', 'job']) &&
    isApiPatientCase(value.case) &&
    isApiPatientAnalysisJob(value.job) && value.case.id.length > 0
}

export function isApiPatientCase(value: unknown): value is ApiPatientCase {
  return isRecord(value) && hasOnlyKeys(value, [
    'id', 'status', 'analysisStatus', 'urgency', 'department', 'departmentCode', 'action',
    'possibleDirections', 'recommendedExams', 'management', 'preparation',
    'safetyNotice', 'job', 'updatedAt', 'revision',
  ]) && isUuid(value.id) && isSetMember(value.status, CASE_STATUSES) &&
    isSetMember(value.analysisStatus, ANALYSIS_STATUSES) &&
    isSetMember(value.urgency, URGENCIES) && isNullableString(value.department) &&
    isNullableString(value.departmentCode) &&
    isNullableString(value.action) && isPatientAdviceArray(value.possibleDirections) &&
    isPatientAdviceArray(value.recommendedExams) && isPatientAdviceArray(value.management) &&
    isStringArray(value.preparation) &&
    isString(value.safetyNotice) &&
    (value.job === null || isApiPatientAnalysisJob(value.job)) &&
    isString(value.updatedAt) && isRevision(value.revision)
}

export function isApiPatientAnalysisJob(value: unknown): value is ApiPatientAnalysisJob {
  return isRecord(value) && hasOnlyKeys(value, [
    'id', 'status', 'stage', 'progress', 'error', 'createdAt', 'updatedAt',
  ]) && isUuid(value.id) && isSetMember(value.status, JOB_STATUSES) &&
    isOneOf(value.stage, ['queued', 'analyzing', 'finalizing', 'succeeded', 'failed', 'cancelled']) &&
    isProgress(value.progress) && (value.error === null || isOneOf(value.error, [
      'ANALYSIS_UNAVAILABLE', 'ANALYSIS_FAILED', 'ANALYSIS_CANCELLED',
    ])) &&
    isString(value.createdAt) && isString(value.updatedAt)
}

export function isApiDoctorIdentity(value: unknown): value is ApiDoctorIdentity {
  return isRecord(value) && hasOnlyKeys(value, ['doctorId', 'displayName', 'expiresAt']) &&
    isString(value.doctorId) &&
    isString(value.displayName) && isString(value.expiresAt)
}

export function isApiDoctorQueue(value: unknown): value is ApiDoctorQueue {
  return isRecord(value) && hasOnlyKeys(value, ['items']) &&
    isArrayOf(value.items, isApiDoctorQueueItem)
}

export function isApiDoctorCaseDetail(value: unknown): value is ApiDoctorCaseDetail {
  return isRecord(value) && hasOnlyKeys(value, [
    'case', 'patientName', 'presentIllness', 'clarificationHistory', 'revisions',
  ]) &&
    isApiDoctorCase(value.case) &&
    isNullableString(value.patientName) && isString(value.presentIllness) &&
    value.presentIllness.length <= 8_000 &&
    isArrayOf(value.clarificationHistory, isApiDoctorClarificationHistory) &&
    isArrayOf(value.revisions, isApiRevision)
}

export function isApiAppointmentOptions(value: unknown): value is ApiAppointmentOptions {
  return isRecord(value) && hasOnlyKeys(value, [
    'caseId', 'date', 'timezone', 'department', 'visitDirection', 'doctors', 'appointment',
  ]) && isUuid(value.caseId) && isIsoDate(value.date) && value.timezone === 'Asia/Shanghai' &&
    isApiAppointmentDepartment(value.department) && isNullableString(value.visitDirection) &&
    isArrayOf(value.doctors, isApiAppointmentDoctor) &&
    (value.appointment === null || isApiAppointment(value.appointment))
}

export function isApiAppointment(value: unknown): value is ApiAppointment {
  return isRecord(value) && hasOnlyKeys(value, [
    'id', 'caseId', 'doctorCode', 'doctorName', 'departmentCode', 'departmentName',
    'startsAt', 'endsAt', 'createdAt', 'timezone',
  ]) && isUuid(value.id) && isUuid(value.caseId) && isString(value.doctorCode) &&
    isString(value.doctorName) && isString(value.departmentCode) &&
    isString(value.departmentName) && isIsoDateTime(value.startsAt) &&
    isIsoDateTime(value.endsAt) && isIsoDateTime(value.createdAt) &&
    value.timezone === 'Asia/Shanghai'
}

export function isApiRevision(value: unknown): value is ApiRevision {
  return isRecord(value) && hasOnlyKeys(value, [
    'id', 'field', 'previousValue', 'nextValue', 'reason', 'createdAt',
  ]) && isString(value.id) &&
    isOneOf(value.field, ['doctor_notes', 'assessment', 'plan']) &&
    isString(value.previousValue) && isString(value.nextValue) &&
    isString(value.reason) && isString(value.createdAt)
}

export function isApiFeedback(value: unknown): value is ApiFeedback {
  return isRecord(value) && hasOnlyKeys(value, [
    'id', 'category', 'target', 'comment', 'createdAt', 'revision',
  ]) && isString(value.id) &&
    isOneOf(value.category, ['helpful', 'incorrect', 'unsafe', 'missing_information', 'other']) &&
    isOneOf(value.target, ['analysis', 'triage', 'consultation']) &&
    isString(value.comment) && isString(value.createdAt) && isRevision(value.revision)
}

function isApiQuestionnaire(value: unknown): value is ApiQuestionnaire {
  return isRecord(value) && hasOnlyKeys(value, ['schemaVersion', 'questions']) &&
    isString(value.schemaVersion) &&
    isArrayOf(value.questions, isApiQuestionnaireQuestion)
}

function isApiQuestionnaireQuestion(value: unknown): value is ApiQuestionnaireQuestion {
  return isRecord(value) && hasOnlyKeys(value, [
    'id', 'title', 'label', 'type', 'required', 'options', 'placeholder',
  ]) && isString(value.id) && isString(value.title) &&
    isString(value.label) &&
    isOneOf(value.type, ['text', 'integer', 'single', 'multi', 'duration']) &&
    typeof value.required === 'boolean' &&
    isArrayOf(value.options, isApiQuestionnaireOption) &&
    isNullableString(value.placeholder)
}

function isApiQuestionnaireOption(value: unknown): value is ApiQuestionnaireOption {
  return isRecord(value) && hasOnlyKeys(value, ['code', 'label', 'exclusive', 'emergency']) &&
    isString(value.code) && isString(value.label) &&
    typeof value.exclusive === 'boolean' && typeof value.emergency === 'boolean'
}

function isApiAnswer(value: unknown): value is ApiAnswer {
  return isRecord(value) && hasOnlyKeys(value, ['questionId', 'value']) &&
    isString(value.questionId) && isAnswerValue(value.value)
}

function isApiDoctorQueueItem(value: unknown): value is ApiDoctorQueueItem {
  return isRecord(value) && hasOnlyKeys(value, [
    'id', 'status', 'analysisStatus', 'urgency', 'displayName', 'age', 'sex',
    'chiefComplaint', 'updatedAt', 'revision',
  ]) && hasDoctorQueueFields(value)
}

function hasDoctorQueueFields(value: Record<string, unknown>): boolean {
  return isUuid(value.id) && isSetMember(value.status, CASE_STATUSES) &&
    isSetMember(value.analysisStatus, ANALYSIS_STATUSES) &&
    isSetMember(value.urgency, URGENCIES) && isString(value.displayName) &&
    (value.age === null || (Number.isSafeInteger(value.age) && Number(value.age) >= 0)) &&
    isOneOf(value.sex, ['男', '女', '未知']) && isString(value.chiefComplaint) &&
    isString(value.updatedAt) && isRevision(value.revision)
}

function isApiDoctorCase(value: unknown): value is ApiDoctorCase {
  return isRecord(value) && hasOnlyKeys(value, [
    'id', 'status', 'analysisStatus', 'urgency', 'displayName', 'age', 'sex',
    'chiefComplaint', 'updatedAt', 'revision', 'department', 'action',
    'preparation', 'safetyNotice', 'answers', 'patientStory',
    'evidence', 'mechanisms', 'decisions', 'candidateDirections', 'criticGaps',
    'priorityQuestions', 'reviewRecommendations', 'provenance', 'knowledgeCitations',
    'generatedAt', 'consultation', 'job',
  ]) && hasDoctorQueueFields(value) && isNullableString(value.department) &&
    isNullableString(value.action) && isStringArray(value.preparation) &&
    isString(value.safetyNotice) && isArrayOf(value.answers, isApiAnswer) &&
    isStringArray(value.patientStory) && isArrayOf(value.evidence, isApiEvidence) &&
    isArrayOf(value.mechanisms, isApiMechanism) &&
    isArrayOf(value.decisions, isApiDecision) &&
    isStringArray(value.candidateDirections) && isStringArray(value.criticGaps) &&
    isStringArray(value.priorityQuestions) && isStringArray(value.reviewRecommendations) &&
    (value.provenance === null || isApiProvenance(value.provenance)) &&
    isArrayOf(value.knowledgeCitations, isApiKnowledgeCitation) &&
    isNullableString(value.generatedAt) && isApiConsultation(value.consultation) &&
    (value.job === null || isApiAnalysisJob(value.job))
}

function isApiEvidence(value: unknown): value is ApiEvidence {
  return isRecord(value) && hasOnlyKeys(value, ['id', 'label', 'kind', 'source', 'citations']) &&
    isString(value.id) && isString(value.label) &&
    isOneOf(value.kind, ['positive', 'negative', 'risk']) &&
    isOneOf(value.source, ['patient', 'triage', 'doctor', 'doctor_revision', 'knowledge']) &&
    isArrayOf(value.citations, isApiCitation)
}

function isApiCitation(value: unknown): value is ApiCitation {
  return isRecord(value) && hasOnlyKeys(value, ['id', 'title', 'source', 'snippet']) &&
    hasCitationFields(value)
}

function hasCitationFields(value: Record<string, unknown>): boolean {
  return isString(value.id) && isString(value.title) &&
    isString(value.source) && isString(value.snippet)
}

function isApiKnowledgeCitation(value: unknown): value is ApiKnowledgeCitation {
  return isRecord(value) && hasOnlyKeys(value, [
    'id', 'title', 'source', 'snippet', 'kind', 'score',
  ]) && hasCitationFields(value) &&
    isOneOf(value.kind, ['text_unit', 'entity', 'mechanism_community']) &&
    typeof value.score === 'number' && Number.isFinite(value.score)
}

function isApiMechanism(value: unknown): value is ApiMechanism {
  return isRecord(value) && hasOnlyKeys(value, ['id', 'label', 'explanation', 'evidenceIds']) &&
    isString(value.id) && isString(value.label) &&
    isString(value.explanation) && isStringArray(value.evidenceIds)
}

function isApiDecision(value: unknown): value is ApiDecision {
  return isRecord(value) && hasOnlyKeys(value, ['id', 'label', 'detail', 'mechanismIds']) &&
    isString(value.id) && isString(value.label) &&
    isString(value.detail) && isStringArray(value.mechanismIds)
}

function isApiProvenance(value: unknown): value is ApiAnalysisProvenance {
  return isRecord(value) && hasOnlyKeys(value, [
    'agentVersion', 'promptVersion', 'provider', 'providerModel', 'providerApiVersion',
    'kgVersion', 'indexVersion', 'embedderVersion', 'retrievalUsed',
  ]) &&
    ['agentVersion', 'promptVersion', 'provider', 'providerModel', 'providerApiVersion',
      'kgVersion', 'indexVersion', 'embedderVersion'].every((key) => isString(value[key])) &&
    typeof value.retrievalUsed === 'boolean'
}

function isApiRuntimeVersion(value: unknown): value is ApiRuntimeVersion {
  return isRecord(value) && hasOnlyKeys(value, [
    'agentVersion', 'kgVersion', 'indexVersion', 'embedderVersion',
  ]) && isString(value.agentVersion) && isString(value.kgVersion) &&
    isString(value.indexVersion) && isString(value.embedderVersion)
}

function isApiConsultation(value: unknown): value is ApiConsultation {
  return isRecord(value) && hasOnlyKeys(value, [
    'transcript', 'doctorNotes', 'assessment', 'plan', 'savedAt', 'completedAt',
  ]) && isStringArray(value.transcript) &&
    isString(value.doctorNotes) && isString(value.assessment) && isString(value.plan) &&
    isNullableString(value.savedAt) && isNullableString(value.completedAt)
}

function isApiAnalysisJob(value: unknown): value is ApiAnalysisJob {
  return isRecord(value) && hasOnlyKeys(value, [
    'id', 'status', 'stage', 'progress', 'error', 'createdAt', 'updatedAt',
  ]) && isUuid(value.id) && isSetMember(value.status, JOB_STATUSES) &&
    isOneOf(value.stage, [
      'queued', 'redacting', 'retrieving', 'evidence', 'mechanism', 'diagnosis',
      'critic', 'finalizing', 'succeeded', 'failed', 'cancelled',
    ]) && isProgress(value.progress) && (value.error === null || isOneOf(value.error, [
      'RAG_UNAVAILABLE', 'MODEL_PROVIDER_UNAVAILABLE', 'MODEL_PROVIDER_NOT_CONFIGURED',
      'MODEL_REQUEST_REJECTED', 'MODEL_RESPONSE_INVALID', 'ANALYSIS_FAILED',
      'ANALYSIS_CANCELLED',
    ])) &&
    isString(value.createdAt) && isString(value.updatedAt)
}

function isApiDoctorClarificationHistory(
  value: unknown,
): value is ApiDoctorClarificationHistory {
  return isRecord(value) && hasOnlyKeys(value, ['round', 'promptAnswers']) &&
    Number.isSafeInteger(value.round) && Number(value.round) >= 1 &&
    isArrayOf(value.promptAnswers, isApiDoctorClarificationPromptAnswer) &&
    value.promptAnswers.length <= 3
}

function isApiDoctorClarificationPromptAnswer(
  value: unknown,
): value is ApiDoctorClarificationPromptAnswer {
  return isRecord(value) && hasOnlyKeys(value, [
    'promptId', 'promptText', 'answerText',
  ]) && isString(value.promptId) && isString(value.promptText) &&
    isNullableString(value.answerText)
}

function isApiAppointmentDepartment(value: unknown): value is ApiAppointmentDepartment {
  return isRecord(value) && hasOnlyKeys(value, ['code', 'name']) &&
    isString(value.code) && isString(value.name)
}

function isApiAppointmentDoctor(value: unknown): value is ApiAppointmentDoctor {
  return isRecord(value) && hasOnlyKeys(value, [
    'doctorCode', 'displayName', 'title', 'departmentName', 'bio',
    'specialtyTags', 'matchReason', 'sourceUrl', 'slots',
  ]) && isString(value.doctorCode) && isString(value.displayName) &&
    isString(value.title) && isString(value.departmentName) && isString(value.bio) &&
    isStringArray(value.specialtyTags) && isString(value.matchReason) &&
    isString(value.sourceUrl) && isArrayOf(value.slots, isApiAppointmentSlot)
}

function isApiAppointmentSlot(value: unknown): value is ApiAppointmentSlot {
  return isRecord(value) && hasOnlyKeys(value, [
    'startsAt', 'endsAt', 'displayTime',
  ]) && isIsoDateTime(value.startsAt) && isIsoDateTime(value.endsAt) &&
    isString(value.displayTime)
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function hasOnlyKeys(value: Record<string, unknown>, allowed: readonly string[]): boolean {
  const keys = Object.keys(value)
  return keys.length === allowed.length && keys.every((key) => allowed.includes(key))
}

function hasKeysWithin(value: Record<string, unknown>, allowed: readonly string[]): boolean {
  return Object.keys(value).every((key) => allowed.includes(key))
}

function isString(value: unknown): value is string {
  return typeof value === 'string'
}

function isNullableString(value: unknown): value is string | null {
  return value === null || isString(value)
}

function isStringArray(value: unknown): value is string[] {
  return Array.isArray(value) && value.every(isString)
}

function isPatientAdviceArray(value: unknown): value is string[] {
  return Array.isArray(value) && value.length <= 10 && value.every((item) =>
    isString(item) && item.length >= 1 && item.length <= 300 && item.trim() === item
  )
}

function isArrayOf<T>(value: unknown, guard: (item: unknown) => item is T): value is T[] {
  return Array.isArray(value) && value.every(guard)
}

function isOneOf<T extends string>(value: unknown, values: readonly T[]): value is T {
  return typeof value === 'string' && values.includes(value as T)
}

function isSetMember<T>(value: unknown, values: ReadonlySet<T>): value is T {
  return values.has(value as T)
}

function isUuid(value: unknown): value is string {
  return typeof value === 'string' && UUID_V4.test(value)
}

function isIsoDate(value: unknown): value is string {
  return typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value) &&
    !Number.isNaN(Date.parse(`${value}T00:00:00Z`))
}

function isIsoDateTime(value: unknown): value is string {
  return typeof value === 'string' && /(?:Z|[+-]\d{2}:\d{2})$/.test(value) &&
    !Number.isNaN(Date.parse(value))
}

function isRevision(value: unknown): value is number {
  return Number.isSafeInteger(value) && Number(value) >= 0
}

function isProgress(value: unknown): value is number {
  return Number.isSafeInteger(value) && Number(value) >= 0 && Number(value) <= 100
}

function isAnswerValue(value: unknown): value is AnswerValue {
  return typeof value === 'string' || (typeof value === 'number' && Number.isFinite(value)) ||
    (Array.isArray(value) && value.every(isString))
}
