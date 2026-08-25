import type {
  ApiDoctorIdentity,
  ApiAccountIdentity,
  ApiPatientProfile,
  ApiPatientMedicalRecord,
  ApiSpeechTranscription,
  ApiDoctorProfile,
  ApiCaseAssignment,
  ApiFeedback,
  ApiPatientAnalysisJob,
  ApiQuestionnaire,
  ApiCriticalAssessment,
  ApiClarificationExchange,
  ApiAppointment,
  ApiAppointmentOptions,
  ClarificationAnswerInput,
  DoctorCaseFilters,
  FeedbackInput,
  RevisionInput,
} from '../api/contracts'
import type {
  ConsultationRecord,
  DoctorCaseView,
  DoctorQueueCaseView,
  PatientCaseView,
  TriageAnswer,
} from '../domain/triage/types'

export interface TriageService {
  createSession(): Promise<string>
  getAnswers(sessionId: string): Promise<TriageAnswer[]>
  saveAnswers(sessionId: string, answers: TriageAnswer[]): Promise<void>
  submitTriage(sessionId: string): Promise<PatientCaseView>
  getPatientCase(caseId: string): Promise<PatientCaseView>
  listDoctorCases(filters?: DoctorCaseFilters): Promise<DoctorQueueCaseView[]>
  getDoctorCase(caseId: string): Promise<DoctorCaseView>
  startConsultation(caseId: string): Promise<DoctorCaseView>
  saveConsultation(
    caseId: string,
    patch: Pick<ConsultationRecord, 'doctorNotes' | 'assessment' | 'plan'>,
  ): Promise<DoctorCaseView>
  completeConsultation(caseId: string): Promise<DoctorCaseView>
  saveRevision(
    caseId: string,
    field: 'assessment' | 'plan',
    next: string,
  ): Promise<DoctorCaseView>
}

export interface RemoteTriageService extends TriageService {
  getQuestionnaire(caseId: string): Promise<ApiQuestionnaire>
  getPatientResume(): PatientResumeView | null
  setCurrentQuestion(caseId: string, questionId: string): void
  getAnalysisJob(jobId: string, signal?: AbortSignal): Promise<ApiPatientAnalysisJob>
  retryAnalysis(jobId: string): Promise<PatientCaseView>
  logoutPatient(): Promise<void>
  loginDoctor(accessCode: string): Promise<ApiDoctorIdentity>
  logoutDoctor(): Promise<void>
  submitFeedback(caseId: string, input: FeedbackInput): Promise<ApiFeedback>
  createRevision(caseId: string, input: RevisionInput): Promise<DoctorCaseView>
  registerPatient?(input: PatientRegistrationInput): Promise<ApiAccountIdentity>
  loginPatient?(username: string, password: string): Promise<ApiAccountIdentity>
  getPatientProfile?(): Promise<ApiPatientProfile>
  updatePatientProfile?(input: PatientProfileUpdateInput): Promise<ApiPatientProfile>
  changePatientPassword?(currentPassword: string, newPassword: string): Promise<void>
  listPatientCases?(): Promise<PatientCaseView[]>
  createOwnedSession?(): Promise<string>
  transcribePatientSpeech?(
    caseId: string,
    recording: PatientSpeechRecording,
  ): Promise<ApiSpeechTranscription>
  savePatientIntake?(
    caseId: string,
    input: PatientIntakeInput,
  ): Promise<ApiPatientMedicalRecord>
  getPatientMedicalRecord?(caseId: string): Promise<ApiPatientMedicalRecord>
  assessCriticalCase?(
    caseId: string,
    signal?: AbortSignal,
  ): Promise<ApiCriticalAssessment>
  getLatestCriticalAssessment?(
    caseId: string,
    signal?: AbortSignal,
  ): Promise<ApiCriticalAssessment | null>
  saveClarification?(
    caseId: string,
    input: ClarificationInput,
  ): Promise<ApiClarificationExchange>
  getCaseAssignment?(caseId: string): Promise<ApiCaseAssignment>
  getAppointmentOptions?(caseId: string): Promise<ApiAppointmentOptions>
  createAppointment?(
    caseId: string,
    doctorCode: string,
    startsAt: string,
  ): Promise<ApiAppointment>
  registerDoctor?(input: DoctorRegistrationInput): Promise<ApiAccountIdentity>
  loginDoctorAccount?(username: string, password: string): Promise<ApiAccountIdentity>
  getDoctorProfile?(): Promise<ApiDoctorProfile>
  updateDoctorProfile?(input: DoctorProfileUpdateInput): Promise<ApiDoctorProfile>
  changeDoctorPassword?(currentPassword: string, newPassword: string): Promise<void>
  declineCase?(caseId: string, reason: string): Promise<void>
}

export type PatientIntakeSource = 'voice' | 'text'

export interface PatientIntakeInput {
  chiefComplaint: string
  source: PatientIntakeSource
  transcriptionId?: string | null
}

export interface ClarificationInput {
  answers: ClarificationAnswerInput[]
}

export interface PatientSpeechRecording {
  audio: Blob
  language: string
  durationMs: number
}

export interface PatientRegistrationInput {
  username: string
  password: string
  displayName: string
  phone: string
  birthDate?: string
  sex: '男' | '女' | '未知'
}

export interface PatientProfileUpdateInput {
  displayName: string
  phone: string
  birthDate?: string
  sex: '男' | '女' | '未知'
  emergencyContactName?: string
  emergencyContactPhone?: string
}

export interface DoctorRegistrationInput {
  username: string
  password: string
  displayName: string
  phone: string
  licenseNumber: string
  departmentCode: 'gastroenterology' | 'general_surgery' | 'pediatric_surgery' | 'emergency' | 'general_medicine'
  title: string
  specialties: string[]
  bio: string
  registrationCode: string
}

export interface DoctorProfileUpdateInput {
  displayName: string
  phone: string
  title: string
  specialties: string[]
  bio: string
  acceptingCases: boolean
  maxActiveCases: number
}

export interface PatientResumeView {
  caseId: string
  currentQuestionId?: string
  jobId?: string
}
