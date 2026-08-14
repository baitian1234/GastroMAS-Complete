import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import type { ApiAccountIdentity, ApiDoctorIdentity, ApiDoctorProfile, DoctorCaseFilters, FeedbackTarget, RevisionInput } from '../../api/contracts'
import { safeErrorNotice, type SafeErrorNotice } from '../../api/safeError'
import { useTriageService } from '../../app/serviceContext'
import type { DoctorCaseView, DoctorQueueCaseView } from '../../domain/triage/types'
import { Button } from '../../ui/Button'
import { AssessmentPlan } from './AssessmentPlan'
import { ConsultationWorkspace } from './ConsultationWorkspace'
import { DoctorLogin } from './DoctorLogin'
import { DoctorAccountAccess } from './DoctorAccountAccess'
import { DoctorAccountSettings } from './DoctorAccountSettings'
import { DoctorQueueDrawer } from './DoctorQueueDrawer'
import { IntakeCanvas } from './IntakeCanvas'
import { WaitingQueue } from './WaitingQueue'

type AuthState = 'checking' | 'authenticated' | 'unauthenticated'

export function DoctorShell() {
  const { caseId } = useParams()
  const service = useTriageService()
  const navigate = useNavigate()
  const [authState, setAuthState] = useState<AuthState>('checking')
  const [identity, setIdentity] = useState<ApiDoctorIdentity | ApiAccountIdentity | null>(null)
  const [doctorProfile, setDoctorProfile] = useState<ApiDoctorProfile | null>(null)
  const [showSettings, setShowSettings] = useState(false)
  const [filters, setFilters] = useState<DoctorCaseFilters>({})
  const [cases, setCases] = useState<DoctorQueueCaseView[]>([])
  const [current, setCurrent] = useState<DoctorCaseView | null>(null)
  const [loading, setLoading] = useState(true)
  const [queueError, setQueueError] = useState<SafeErrorNotice | null>(null)
  const [operationError, setOperationError] = useState<SafeErrorNotice | null>(null)
  const authStateRef = useRef<AuthState>(authState)
  const selectedCaseIdRef = useRef(caseId ?? '')
  const loadGenerationRef = useRef(0)
  authStateRef.current = authState
  if (caseId) selectedCaseIdRef.current = caseId

  const returnToLogin = useCallback(() => {
    loadGenerationRef.current += 1
    selectedCaseIdRef.current = ''
    setIdentity(null)
    setCases([])
    setCurrent(null)
    authStateRef.current = 'unauthenticated'
    setAuthState('unauthenticated')
    setLoading(false)
    setQueueError(null)
    setOperationError(null)
    setShowSettings(false)
    navigate('/doctor', { replace: true })
  }, [navigate])

  const load = useCallback(async () => {
    const generation = loadGenerationRef.current + 1
    loadGenerationRef.current = generation
    setLoading(true)
    setQueueError(null)
    setCurrent(null)
    try {
      const listedCases = await service.listDoctorCases(toApiFilters(filters))
      if (generation !== loadGenerationRef.current) return
      const nextCases = listedCases.filter((item) => matchesSemanticFilters(item, filters))
      authStateRef.current = 'authenticated'
      setAuthState('authenticated')
      setCases(nextCases)
      if (service.getDoctorProfile) setDoctorProfile(await service.getDoctorProfile())
      const selectedId = caseId ?? nextCases[0]?.id
      if (!selectedId) {
        selectedCaseIdRef.current = ''
        setCurrent(null)
        return
      }
      const selected = await service.getDoctorCase(selectedId)
      if (generation !== loadGenerationRef.current) return
      selectedCaseIdRef.current = selected.id
      setCurrent(selected)
      if (!caseId) navigate(`/doctor/cases/${selected.id}`, { replace: true })
    } catch (reason) {
      if (generation !== loadGenerationRef.current) return
      const notice = safeErrorNotice(reason)
      if (notice.code === 'AUTHENTICATION_REQUIRED' || notice.code === 'AUTHENTICATION_FAILED') {
        returnToLogin()
      } else {
        authStateRef.current = 'authenticated'
        setAuthState('authenticated')
        setQueueError(notice)
      }
    } finally {
      if (generation === loadGenerationRef.current) setLoading(false)
    }
  }, [caseId, filters, navigate, returnToLogin, service])

  useEffect(() => {
    if (authStateRef.current !== 'unauthenticated') void load()
  }, [load])

  const login = async (accessCode: string) => {
    const nextIdentity = await service.loginDoctor(accessCode)
    setIdentity(nextIdentity)
    authStateRef.current = 'authenticated'
    setAuthState('authenticated')
    await load()
  }

  const loginAccount = async (username: string, password: string) => {
    if (!service.loginDoctorAccount) throw new Error('医生账号登录不可用')
    const nextIdentity = await service.loginDoctorAccount(username, password)
    setIdentity(nextIdentity)
    authStateRef.current = 'authenticated'
    setAuthState('authenticated')
    await load()
  }

  const registerAccount = async (input: Parameters<NonNullable<typeof service.registerDoctor>>[0]) => {
    if (!service.registerDoctor) throw new Error('医生注册不可用')
    const nextIdentity = await service.registerDoctor(input)
    setIdentity(nextIdentity)
    authStateRef.current = 'authenticated'
    setAuthState('authenticated')
    await load()
  }

  const logout = async () => {
    loadGenerationRef.current += 1
    try {
      await service.logoutDoctor()
      returnToLogin()
    } catch (reason) {
      const notice = safeErrorNotice(reason)
      if (notice.code === 'AUTHENTICATION_REQUIRED' || notice.code === 'AUTHENTICATION_FAILED') {
        returnToLogin()
        return
      }
      setLoading(false)
      setOperationError(notice)
    }
  }

  const selectCase = (id: string) => {
    loadGenerationRef.current += 1
    selectedCaseIdRef.current = id
    setLoading(true)
    setCurrent(null)
    setOperationError(null)
    navigate(`/doctor/cases/${id}`)
  }
  const deferCase = (id: string) => {
    const currentIndex = cases.findIndex((item) => item.id === id)
    const ordered = [...cases.slice(currentIndex + 1), ...cases.slice(0, currentIndex)]
    const next = ordered.find((item) => ['waiting', 'needs_clinician_review'].includes(item.status) && item.id !== id)
    if (next) selectCase(next.id)
  }
  const updateCase = (updated: DoctorCaseView) => {
    if (selectedCaseIdRef.current === updated.id) {
      setCurrent(updated)
      setOperationError(null)
    }
    setCases((items) => items.map((item) => item.id === updated.id ? queueFromDetail(updated) : item))
    return updated
  }
  const failOperation = (id: string, reason: unknown) => {
    const notice = safeErrorNotice(reason)
    if (notice.code === 'AUTHENTICATION_REQUIRED' || notice.code === 'AUTHENTICATION_FAILED') {
      returnToLogin()
      return
    }
    if (selectedCaseIdRef.current === id) setOperationError(notice)
  }
  const handleLocalOperationFailure = (reason: unknown) => {
    const notice = safeErrorNotice(reason)
    if (notice.code === 'AUTHENTICATION_REQUIRED' || notice.code === 'AUTHENTICATION_FAILED') {
      returnToLogin()
    }
  }
  const start = async (id: string) => {
    try {
      updateCase(await service.startConsultation(id))
    } catch (reason) {
      failOperation(id, reason)
      throw reason
    }
  }
  const saveConsultation = async (
    id: string,
    patch: Pick<DoctorCaseView['consultation'], 'doctorNotes' | 'assessment' | 'plan'>,
  ) => {
    try {
      return updateCase(await service.saveConsultation(id, patch))
    } catch (reason) {
      handleLocalOperationFailure(reason)
      throw reason
    }
  }
  const completeConsultation = async (id: string) => {
    try {
      return updateCase(await service.completeConsultation(id))
    } catch (reason) {
      handleLocalOperationFailure(reason)
      throw reason
    }
  }
  const revise = async (field: RevisionInput['field'], nextValue: string) => {
    if (!current) return
    const id = current.id
    try {
      updateCase(await service.createRevision(id, {
        field,
        nextValue,
        reason: '医生完成后修订',
      }))
    } catch (reason) {
      handleLocalOperationFailure(reason)
      throw reason
    }
  }
  const feedback = async (id: string, target: FeedbackTarget, comment: string) => {
    try {
      await service.submitFeedback(id, { category: 'other', target, comment })
    } catch (reason) {
      handleLocalOperationFailure(reason)
      throw reason
    }
  }
  const resolveConsultationConflict = async (
    id: string,
    patch: Pick<DoctorCaseView['consultation'], 'doctorNotes' | 'assessment' | 'plan'>,
  ) => {
    try {
      updateCase(await service.getDoctorCase(id))
      return updateCase(await service.saveConsultation(id, patch))
    } catch (reason) {
      handleLocalOperationFailure(reason)
      throw reason
    }
  }
  const reloadCurrent = async () => {
    setOperationError(null)
    await load()
  }
  const filterUrgency = (next: DoctorCaseFilters) => {
    loadGenerationRef.current += 1
    selectedCaseIdRef.current = ''
    setLoading(true)
    setCurrent(null)
    setOperationError(null)
    setFilters((currentFilters) => {
      const { urgency: _oldUrgency, ...rest } = currentFilters
      return next.urgency ? { ...rest, urgency: next.urgency } : rest
    })
    navigate('/doctor')
  }
  const filterStatus = (status?: DoctorCaseFilters['status']) => {
    loadGenerationRef.current += 1
    selectedCaseIdRef.current = ''
    setLoading(true)
    setCurrent(null)
    setOperationError(null)
    setFilters(status ? { status } : {})
    navigate('/doctor')
  }
  const toggleAvailability = async () => {
    if (!doctorProfile || !service.updateDoctorProfile) return
    try {
      const updated = await service.updateDoctorProfile({
        displayName: doctorProfile.displayName, phone: doctorProfile.phone,
        title: doctorProfile.title, specialties: doctorProfile.specialties,
        bio: doctorProfile.bio, acceptingCases: !doctorProfile.acceptingCases,
        maxActiveCases: doctorProfile.maxActiveCases,
      })
      setDoctorProfile(updated)
      await load()
    } catch (reason) { setOperationError(safeErrorNotice(reason)) }
  }

  if (authState === 'unauthenticated') return service.loginDoctorAccount && service.registerDoctor
    ? <DoctorAccountAccess onLogin={loginAccount} onRegister={registerAccount} />
    : <DoctorLogin onLogin={login} />
  if (authState === 'checking') {
    return <main className="doctor-app"><section className="doctor-empty" aria-live="polite">正在验证医生会话…</section></main>
  }

  const visibleName = doctorProfile?.displayName ?? identity?.displayName ?? '医生'
  const errorText = (notice: SafeErrorNotice) => `${notice.message}${notice.requestId ? `（请求编号：${notice.requestId}）` : ''}`

  return (
    <main className="doctor-app">
      <header className="doctor-appbar">
        <Link className="doctor-brand" to="/"><span aria-hidden="true">十</span><strong>GastroMAS<small>消化诊疗工作台</small></strong></Link>
        <nav aria-label="医生工作台状态">
          <Link className={filters.status === 'waiting' ? 'is-active' : ''} to="/doctor" onClick={() => filterStatus('waiting')}>待接诊 <b>{cases.filter((item) => ['waiting', 'needs_clinician_review'].includes(item.status)).length}</b></Link>
          <Link className={filters.status === 'in_consultation' ? 'is-active' : ''} to="/doctor" onClick={() => filterStatus('in_consultation')}>接诊中</Link>
          <Link className={filters.status === 'completed' ? 'is-active' : ''} to="/doctor" onClick={() => filterStatus('completed')}>今日已完成</Link>
        </nav>
        <div className="doctor-user">
          {doctorProfile && <span className={`doctor-verification doctor-verification--${doctorProfile.verificationStatus}`}>{doctorProfile.verificationStatus === 'approved' ? (doctorProfile.acceptingCases ? '接诊中' : '暂停接诊') : doctorProfile.verificationStatus === 'pending' ? '资料审核中' : '审核未通过'}</span>}
          {doctorProfile?.verificationStatus === 'approved' && service.updateDoctorProfile && <Button variant="text" onClick={toggleAvailability}>{doctorProfile.acceptingCases ? '暂停接诊' : '开始接诊'}</Button>}
          <DoctorQueueDrawer
            cases={cases}
            currentCaseId={current?.id ?? ''}
            error={queueError ? errorText(queueError) : undefined}
            loading={loading}
            onFilterChange={filterUrgency}
            onRefresh={load}
            onSelect={selectCase}
          />
          <i>{visibleName.slice(0, 1)}</i><strong>{visibleName}</strong>
          {doctorProfile && service.updateDoctorProfile && service.changeDoctorPassword && <Button variant="text" onClick={() => setShowSettings(true)}>账号资料</Button>}
          <Button variant="text" onClick={logout}>退出</Button>
        </div>
      </header>
      <div className="doctor-workspace">
        <WaitingQueue
          cases={cases}
          currentCaseId={current?.id ?? ''}
          error={queueError ? errorText(queueError) : undefined}
          loading={loading}
          onFilterChange={filterUrgency}
          onRefresh={load}
          onSelect={selectCase}
        />
        {operationError ? (
          <section className="doctor-empty" role="alert">
            <p>{errorText(operationError)}</p>
            <Button variant="secondary" onClick={reloadCurrent}>重新加载病例</Button>
          </section>
        ) : loading ? (
            <section className="doctor-empty">正在打开接诊稿…</section>
          ) : queueError ? (
            <section className="doctor-empty" role="alert">
              <p>{errorText(queueError)}</p>
              <Button variant="secondary" onClick={load}>重新加载病例</Button>
            </section>
          ) : !current ? (
            <section className="doctor-empty"><h1>{doctorProfile?.verificationStatus === 'pending' ? '医生资料正在审核' : doctorProfile && !doctorProfile.acceptingCases ? '当前已暂停接收新病例' : '当前没有待接诊病例'}</h1><p>{doctorProfile?.verificationStatus === 'pending' ? '审核通过后，系统会按科室和当前负载自动分配患者。' : '新病例完成导诊分析后会自动进入你的队列。'}</p><Button variant="text" onClick={load}>刷新队列</Button></section>
          ) : current.status === 'waiting' || current.status === 'needs_clinician_review' ? (
            <IntakeCanvas
              caseData={current}
              onDefer={cases.some((item) => ['waiting', 'needs_clinician_review'].includes(item.status) && item.id !== current.id) ? deferCase : undefined}
              onFeedback={(message) => feedback(current.id, 'analysis', message)}
              onStart={start}
            />
          ) : current.status === 'in_consultation' ? (
            <ConsultationWorkspace
              key={current.id}
              caseData={current}
              onComplete={completeConsultation}
              onFeedback={(message) => feedback(current.id, 'consultation', message)}
              onResolveConflict={resolveConsultationConflict}
              onSave={saveConsultation}
            />
          ) : current.status === 'completed' ? (
            <AssessmentPlan
              caseData={current}
              onFeedback={(message) => feedback(current.id, 'consultation', message)}
              onRevise={revise}
            />
          ) : (
            <section className="doctor-empty doctor-pending">
              <p className="eyebrow">当前不可接诊</p>
              <h1>该病例尚未进入医生队列</h1>
              <p>请稍后刷新队列查看最新状态。</p>
            </section>
          )}
      </div>
      {showSettings && doctorProfile && service.updateDoctorProfile && service.changeDoctorPassword && <DoctorAccountSettings
        profile={doctorProfile}
        onClose={() => setShowSettings(false)}
        onSave={async (input) => { const updated = await service.updateDoctorProfile!(input); setDoctorProfile(updated) }}
        onPassword={(currentPassword, newPassword) => service.changeDoctorPassword!(currentPassword, newPassword)}
      />}
    </main>
  )
}

function queueFromDetail(value: DoctorCaseView): DoctorQueueCaseView {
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

function toApiFilters(filters: DoctorCaseFilters): DoctorCaseFilters {
  const request = { ...filters }
  if (request.urgency === 'priority') delete request.urgency
  if (request.status === 'waiting') delete request.status
  return request
}

function matchesSemanticFilters(item: DoctorQueueCaseView, filters: DoctorCaseFilters): boolean {
  const matchesUrgency = !filters.urgency || (
    filters.urgency === 'priority'
      ? item.urgency === 'priority' || item.urgency === 'emergency'
      : item.urgency === filters.urgency
  )
  const matchesStatus = !filters.status || (
    filters.status === 'waiting'
      ? item.status === 'waiting' || item.status === 'needs_clinician_review'
      : item.status === filters.status
  )
  return matchesUrgency && matchesStatus
}
