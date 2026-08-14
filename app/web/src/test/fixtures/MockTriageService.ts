import { makeSyntheticCase, type ScenarioId } from './scenarios'
import { triageQuestions } from './questions'
import type {
  ApiDoctorIdentity,
  ApiFeedback,
  ApiPatientAnalysisJob,
  ApiQuestionnaire,
  DoctorCaseFilters,
  FeedbackInput,
  RevisionInput,
} from '../../api/contracts'
import { toDoctorView, toPatientView } from '../../domain/triage/projections'
import { transitionCase } from '../../domain/triage/stateMachine'
import type {
  ConsultationRecord,
  DoctorCaseView,
  DoctorQueueCaseView,
  PatientCaseView,
  TriageAnswer,
  TriageCase,
} from '../../domain/triage/types'
import type { PatientResumeView, RemoteTriageService } from '../../services/TriageService'
import { LocalCaseRepository, type StoredState } from './localCaseRepository'

interface MockOptions {
  delayMs: number
}

const urgencyOrder = { emergency: 0, priority: 1, routine: 2 } as const

export class MockTriageService implements RemoteTriageService {
  private readonly repository: LocalCaseRepository
  private readonly options: MockOptions
  private patientResume: PatientResumeView | null = null

  constructor(repository: LocalCaseRepository, options: MockOptions = { delayMs: 450 }) {
    this.repository = repository
    this.options = options
  }

  async loadScenario(id: ScenarioId): Promise<void> {
    await this.delay()
    this.repository.write({
      version: 1,
      scenarioId: id,
      cases: [makeSyntheticCase(id)],
      attemptCount: 0,
      nextSessionNumber: 1,
    })
  }

  async resetDemo(): Promise<void> {
    this.repository.reset()
    await this.loadScenario('routine-digestive')
  }

  async createSession(): Promise<string> {
    const state = this.readOrSeed()
    const template = makeSyntheticCase(state.scenarioId)
    const sessionId = `case-session-${state.nextSessionNumber}`
    const draft: TriageCase = {
      ...template,
      id: sessionId,
      status: 'draft',
      answers: [],
      createdAt: `2026-07-10T10:${String(state.nextSessionNumber).padStart(2, '0')}:00+08:00`,
    }
    state.nextSessionNumber += 1
    state.cases.push(draft)
    this.repository.write(state)
    this.patientResume = { caseId: sessionId }
    await this.delay()
    return sessionId
  }

  async getAnswers(sessionId: string): Promise<TriageAnswer[]> {
    await this.delay()
    return structuredClone(this.findCase(this.readOrSeed(), sessionId).answers)
  }

  async getQuestionnaire(_caseId: string): Promise<ApiQuestionnaire> {
    return {
      schemaVersion: 'mock-test-v1',
      questions: triageQuestions.map((question) => ({
        id: question.id,
        title: question.title,
        label: question.label,
        type: question.type,
        required: question.required,
        options: (question.options ?? []).map((label) => ({
          code: label,
          label,
          exclusive: label === '以上均无',
          emergency: ['呕血或大量便血', '晕厥或无法站立', '胸痛或明显呼吸困难', '持续高热'].includes(label),
        })),
        placeholder: question.placeholder ?? null,
      })),
    }
  }

  getPatientResume(): PatientResumeView | null {
    return this.patientResume ? { ...this.patientResume } : null
  }

  setCurrentQuestion(caseId: string, questionId: string): void {
    this.patientResume = {
      ...(this.patientResume?.caseId === caseId ? this.patientResume : { caseId }),
      currentQuestionId: questionId,
    }
  }

  async getAnalysisJob(jobId: string, signal?: AbortSignal): Promise<ApiPatientAnalysisJob> {
    if (signal?.aborted) throw signal.reason ?? new DOMException('aborted', 'AbortError')
    return {
      id: jobId,
      status: 'succeeded',
      stage: 'succeeded',
      progress: 100,
      error: null,
      createdAt: '2026-07-10T10:00:00+08:00',
      updatedAt: '2026-07-10T10:00:01+08:00',
    }
  }

  async retryAnalysis(_jobId: string): Promise<PatientCaseView> {
    const current = this.patientResume
    if (!current) throw new Error('无法恢复患者病例')
    const state = this.readOrSeed()
    const item = this.findCase(state, current.caseId)
    item.status = 'submitted'
    this.repository.write(state)
    return await this.submitTriage(current.caseId)
  }

  async logoutPatient(): Promise<void> {
    this.patientResume = null
  }

  async loginDoctor(_accessCode: string): Promise<ApiDoctorIdentity> {
    return {
      doctorId: 'mock-doctor',
      displayName: '测试医生',
      expiresAt: '2099-01-01T00:00:00Z',
    }
  }

  async logoutDoctor(): Promise<void> {}

  async saveAnswers(sessionId: string, answers: TriageAnswer[]): Promise<void> {
    const state = this.readOrSeed()
    const item = this.findCase(state, sessionId)
    if (item.status !== 'draft' && item.status !== 'submitted') {
      throw new Error('当前病例已不能修改导诊回答')
    }
    item.answers = structuredClone(answers)
    this.repository.write(state)
    await this.delay()
  }

  async submitTriage(sessionId: string): Promise<PatientCaseView> {
    const state = this.readOrSeed()
    const item = this.findCase(state, sessionId)
    this.applyAnswersToAnalysis(item)
    this.applyEmergencyAnswer(item)

    if (item.status === 'draft') {
      item.status = transitionCase(item.status, 'SUBMIT')
      this.repository.write(state)
    }

    if (item.status === 'analysis_failed' && item.scenarioId === 'analysis-retry') {
      item.status = transitionCase(item.status, 'RETRY_ANALYSIS')
      this.repository.write(state)
    }

    if (item.status !== 'submitted' && item.status !== 'analyzing') {
      if (item.status === 'waiting') return toPatientView(item)
      throw new Error('当前病例无法提交导诊')
    }

    if (item.scenarioId === 'analysis-retry' && state.attemptCount === 0) {
      state.attemptCount += 1
      item.status = transitionCase(item.status, 'ANALYSIS_FAILED')
      this.repository.write(state)
      await this.delay()
      throw new Error('暂时无法生成导诊结果')
    }

    item.status = transitionCase(item.status, 'ANALYSIS_SUCCEEDED')
    this.repository.write(state)
    await this.delay()
    return toPatientView(item)
  }

  async getPatientCase(caseId: string): Promise<PatientCaseView> {
    await this.delay()
    const item = structuredClone(this.findCase(this.readOrSeed(), caseId))
    this.applyEmergencyAnswer(item)
    return toPatientView(item)
  }

  async listDoctorCases(filters: DoctorCaseFilters = {}): Promise<DoctorQueueCaseView[]> {
    await this.delay()
    return this.readOrSeed()
      .cases.filter((item) => ['waiting', 'needs_clinician_review', 'in_consultation', 'completed'].includes(item.status))
      .filter((item) => !filters.status || item.status === filters.status)
      .filter((item) => !filters.urgency || item.urgency === filters.urgency)
      .sort((left, right) => {
        const priority = urgencyOrder[left.urgency] - urgencyOrder[right.urgency]
        return priority === 0 ? left.createdAt.localeCompare(right.createdAt) : priority
      })
      .map(toDoctorView)
  }

  async getDoctorCase(caseId: string): Promise<DoctorCaseView> {
    await this.delay()
    return toDoctorView(this.findCase(this.readOrSeed(), caseId))
  }

  async startConsultation(caseId: string): Promise<DoctorCaseView> {
    const state = this.readOrSeed()
    const item = this.findCase(state, caseId)
    item.status = transitionCase(item.status, 'START_CONSULTATION')
    this.repository.write(state)
    await this.delay()
    return toDoctorView(item)
  }

  async saveConsultation(
    caseId: string,
    patch: Pick<ConsultationRecord, 'doctorNotes' | 'assessment' | 'plan'>,
  ): Promise<DoctorCaseView> {
    const state = this.readOrSeed()
    const item = this.findCase(state, caseId)
    item.status = transitionCase(item.status, 'SAVE_DRAFT')
    item.consultation = {
      ...item.consultation,
      ...structuredClone(patch),
      savedAt: new Date().toISOString(),
    }
    this.repository.write(state)
    await this.delay()
    return toDoctorView(item)
  }

  async completeConsultation(caseId: string): Promise<DoctorCaseView> {
    const state = this.readOrSeed()
    const item = this.findCase(state, caseId)
    if (!item.consultation.assessment.trim() || !item.consultation.plan.trim()) {
      throw new Error('请先填写初步判断和处置计划')
    }
    item.status = transitionCase(item.status, 'COMPLETE_CONSULTATION')
    item.consultation.completedAt = new Date().toISOString()
    this.repository.write(state)
    await this.delay()
    return toDoctorView(item)
  }

  async saveRevision(
    caseId: string,
    field: 'assessment' | 'plan',
    next: string,
  ): Promise<DoctorCaseView> {
    const state = this.readOrSeed()
    const item = this.findCase(state, caseId)
    item.status = transitionCase(item.status, 'SAVE_REVISION')
    const previous = item.consultation[field]
    item.consultation[field] = next
    item.consultation.revisions.push({
      id: `revision-${item.consultation.revisions.length + 1}`,
      field,
      previous,
      next,
      createdAt: new Date().toISOString(),
    })
    this.repository.write(state)
    await this.delay()
    return toDoctorView(item)
  }

  async createRevision(caseId: string, input: RevisionInput): Promise<DoctorCaseView> {
    const field = input.field === 'doctor_notes' ? 'doctorNotes' : input.field
    if (field === 'doctorNotes') {
      const state = this.readOrSeed()
      const item = this.findCase(state, caseId)
      const previous = item.consultation.doctorNotes
      item.consultation.doctorNotes = input.nextValue
      item.consultation.revisions.push({
        id: `revision-${item.consultation.revisions.length + 1}`,
        field: 'doctorNotes',
        previous,
        next: input.nextValue,
        createdAt: new Date().toISOString(),
      })
      this.repository.write(state)
      return toDoctorView(item)
    }
    return await this.saveRevision(caseId, field, input.nextValue)
  }

  async submitFeedback(_caseId: string, input: FeedbackInput): Promise<ApiFeedback> {
    return {
      id: 'mock-feedback',
      ...input,
      createdAt: '2026-07-10T10:00:00+08:00',
      revision: 1,
    }
  }

  private readOrSeed(): StoredState {
    const existing = this.repository.read()
    if (existing) return existing
    const seeded: StoredState = {
      version: 1,
      scenarioId: 'routine-digestive',
      cases: [makeSyntheticCase('routine-digestive')],
      attemptCount: 0,
      nextSessionNumber: 1,
    }
    this.repository.write(seeded)
    return seeded
  }

  private findCase(state: StoredState, caseId: string): TriageCase {
    const item = state.cases.find((candidate) => candidate.id === caseId)
    if (!item) throw new Error('未找到对应病例')
    return item
  }

  private applyEmergencyAnswer(item: TriageCase): void {
    const redFlags = item.answers.find((answer) => answer.questionId === 'red-flags')?.value
    const hasEmergencyFlag =
      Array.isArray(redFlags) && redFlags.some((flag) => flag !== '以上均无')
    if (!hasEmergencyFlag) return

    item.urgency = 'emergency'
    item.patientResult.department = '急诊科'
    item.patientResult.action = '请尽快寻求紧急医疗帮助'
    item.patientResult.safetyNotice = '请立即联系急救或前往最近急诊，不要自行驾车。'
    item.clinicalAnalysis.candidateDirections = ['存在需紧急线下评估的危险信号']
  }

  private applyAnswersToAnalysis(item: TriageCase): void {
    if (item.answers.length === 0) return

    const textAnswer = (questionId: string) => {
      const value = item.answers.find((answer) => answer.questionId === questionId)?.value
      return typeof value === 'string' ? value.trim() : ''
    }
    const chiefComplaint = textAnswer('chief-complaint')
    const duration = textAnswer('duration')
    const medication = textAnswer('medication')
    const additional = textAnswer('additional-description')
    const redFlagsValue = item.answers.find((answer) => answer.questionId === 'red-flags')?.value
    const redFlags = Array.isArray(redFlagsValue) ? redFlagsValue : []
    const activeRedFlags = redFlags.filter((flag) => flag !== '以上均无')

    if (chiefComplaint) item.chiefComplaint = chiefComplaint

    const story: string[] = []
    if (chiefComplaint) {
      story.push(`${chiefComplaint}${duration ? `，患者回答症状已持续${duration}` : ''}。`)
    }
    if (activeRedFlags.length > 0) {
      story.push(`患者回答中提到：${activeRedFlags.join('、')}。`)
    } else if (redFlags.includes('以上均无')) {
      story.push('患者回答暂未出现导诊所列危险信号。')
    }
    if (medication) story.push(`长期用药情况：${medication}。`)
    if (additional) story.push(`患者补充：${additional}。`)
    if (story.length > 0) item.clinicalAnalysis.patientStory = story

    const nonPatientEvidence = item.clinicalAnalysis.evidence.filter((evidence) => evidence.source !== 'patient')
    const answerEvidence = []
    if (chiefComplaint) {
      answerEvidence.push({
        id: `${item.id}-answer-chief`,
        label: chiefComplaint,
        kind: 'positive' as const,
        source: 'patient' as const,
      })
    }
    if (redFlags.length > 0) {
      answerEvidence.push({
        id: `${item.id}-answer-safety`,
        label: activeRedFlags.length > 0 ? activeRedFlags.join('、') : '患者回答暂未出现所列危险信号',
        kind: activeRedFlags.length > 0 ? 'risk' as const : 'negative' as const,
        source: 'patient' as const,
      })
    }
    item.clinicalAnalysis.evidence = [...answerEvidence, ...nonPatientEvidence]
    item.clinicalAnalysis.sourceCount.answers = item.answers.filter((answer) => {
      if (typeof answer.value === 'string') return answer.value.trim().length > 0
      if (Array.isArray(answer.value)) return answer.value.length > 0
      return true
    }).length
  }

  private async delay(): Promise<void> {
    if (this.options.delayMs <= 0) return
    await new Promise((resolve) => window.setTimeout(resolve, this.options.delayMs))
  }
}
