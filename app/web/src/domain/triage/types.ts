export type CaseStatus =
  | 'draft'
  | 'submitted'
  | 'analyzing'
  | 'analysis_failed'
  | 'needs_clinician_review'
  | 'waiting'
  | 'in_consultation'
  | 'completed'
export type AnalysisStatus = 'not_started' | 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled'
export type Urgency = 'routine' | 'priority' | 'emergency'
export type SourceKind =
  | 'patient'
  | 'triage'
  | 'doctor'
  | 'doctor_revision'
  | 'knowledge'
export type AnswerValue = string | number | string[]

export interface TriageAnswer {
  questionId: string
  value: AnswerValue
}

export interface EvidenceItem {
  id: string
  label: string
  kind: 'positive' | 'negative' | 'risk'
  source: SourceKind
}

export interface MechanismItem {
  id: string
  label: string
  explanation: string
}

export interface DecisionItem {
  id: string
  label: string
  detail: string
}

export interface Revision {
  id: string
  field: 'doctorNotes' | 'assessment' | 'plan'
  previous: string
  next: string
  createdAt: string
}

export interface ConsultationRecord {
  transcript: string[]
  doctorNotes: string
  assessment: string
  plan: string
  revisions: Revision[]
  savedAt?: string
  completedAt?: string
}

export interface TriageCase {
  id: string
  scenarioId: string
  displayName: string
  age: number | null
  sex: '男' | '女' | '未知'
  createdAt: string
  status: CaseStatus
  urgency: Urgency
  chiefComplaint: string
  answers: TriageAnswer[]
  patientResult: {
    department: string | null
    action: string | null
    preparation: string[]
    safetyNotice: string
  }
  clinicalAnalysis: {
    patientStory: string[]
    evidence: EvidenceItem[]
    mechanisms: MechanismItem[]
    decisions: DecisionItem[]
    candidateDirections: string[]
    criticGaps: string[]
    sourceCount: {
      answers: number
      history: number
      knowledge: number
    }
    provenance?: {
      agentVersion: string
      kgVersion: string
      indexVersion: string
      embedderVersion: string
      retrievalUsed: boolean
    } | null
  }
  consultation: ConsultationRecord
}

export interface PatientCaseView {
  id: string
  status: CaseStatus
  analysisStatus: AnalysisStatus
  department: string | null
  departmentCode: string | null
  urgency: Urgency
  action: string | null
  possibleDirections: string[]
  recommendedExams: string[]
  management: string[]
  preparation: string[]
  safetyNotice: string
  job: PatientAnalysisJob | null
  updatedAt: string
  revision: number
}

export interface PatientAnalysisJob {
  id: string
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled'
  stage: 'queued' | 'analyzing' | 'finalizing' | 'succeeded' | 'failed' | 'cancelled'
  progress: number
  error: 'ANALYSIS_UNAVAILABLE' | 'ANALYSIS_FAILED' | 'ANALYSIS_CANCELLED' | null
  createdAt: string
  updatedAt: string
}

export interface DoctorQueueCaseView {
  id: string
  status: CaseStatus
  analysisStatus: AnalysisStatus
  urgency: Urgency
  displayName: string
  age: number | null
  sex: '男' | '女' | '未知'
  chiefComplaint: string
  updatedAt: string
  revision: number
}

export interface DoctorCaseView extends TriageCase {
  analysisStatus: AnalysisStatus
  updatedAt: string
  revision: number
  priorityQuestions: string[]
  patientName: string | null
  presentIllness: string
  clarificationHistory: DoctorClarificationHistory[]
}

export interface DoctorClarificationHistory {
  round: number
  promptAnswers: Array<{
    promptId: string
    promptText: string
    answerText: string | null
  }>
}
