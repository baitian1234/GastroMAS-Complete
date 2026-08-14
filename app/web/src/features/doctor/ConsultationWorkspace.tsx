import { useEffect, useId, useRef, useState } from 'react'
import { safeErrorNotice, type SafeErrorNotice } from '../../api/safeError'
import type { DoctorCaseView } from '../../domain/triage/types'
import { Button } from '../../ui/Button'
import { InlineNotice } from '../../ui/InlineNotice'
import { noticeToneForUrgency } from '../../ui/noticeTone'
import { EvidenceDrawer } from './EvidenceDrawer'
import { FeedbackDialog } from './FeedbackDialog'
import {
  createSaveCoordinator,
  type ConsultationPatch,
  type SaveCoordinator,
} from './consultationSaveCoordinator'
type SaveState = 'idle' | 'saving' | 'saved' | 'error'

export interface ConsultationWorkspaceProps {
  caseData: DoctorCaseView
  onSave: (caseId: string, patch: ConsultationPatch) => Promise<unknown>
  onComplete: (caseId: string) => Promise<unknown>
  onResolveConflict?: (caseId: string, patch: ConsultationPatch) => Promise<unknown>
  onFeedback?: (message: string) => Promise<unknown>
}

export function ConsultationWorkspace({ caseData, onSave, onComplete, onResolveConflict, onFeedback }: ConsultationWorkspaceProps) {
  const notesId = useId()
  const assessmentId = useId()
  const planId = useId()
  const assessmentRef = useRef<HTMLTextAreaElement>(null)
  const planRef = useRef<HTMLTextAreaElement>(null)
  const onSaveRef = useRef(onSave)
  const autoSaveTimeoutRef = useRef<number | null>(null)
  const isInitialRender = useRef(true)
  const mountedRef = useRef(true)
  const editVersionRef = useRef(0)
  const persistedVersionRef = useRef(0)
  const conflictRef = useRef(false)
  const [doctorNotes, setDoctorNotes] = useState(caseData.consultation.doctorNotes)
  const [assessment, setAssessment] = useState(caseData.consultation.assessment)
  const [plan, setPlan] = useState(caseData.consultation.plan)
  const [saveState, setSaveState] = useState<SaveState>(caseData.consultation.savedAt ? 'saved' : 'idle')
  const [errors, setErrors] = useState({ assessment: '', plan: '' })
  const [completing, setCompleting] = useState(false)
  const [resolvingConflict, setResolvingConflict] = useState(false)
  const [saveError, setSaveError] = useState<SafeErrorNotice | null>(null)
  const latestPatchRef = useRef<ConsultationPatch>({ doctorNotes, assessment, plan })
  const coordinatorRef = useRef<SaveCoordinator<unknown> | null>(null)
  if (!coordinatorRef.current) {
    coordinatorRef.current = createSaveCoordinator(
      (patch) => onSaveRef.current(caseData.id, patch),
    )
  }

  useEffect(() => {
    onSaveRef.current = onSave
  }, [onSave])

  useEffect(() => {
    return () => {
      mountedRef.current = false
      if (autoSaveTimeoutRef.current !== null) window.clearTimeout(autoSaveTimeoutRef.current)
      if (persistedVersionRef.current < editVersionRef.current) {
        void coordinatorRef.current?.flush(latestPatchRef.current).catch(() => undefined)
      }
    }
  }, [])

  useEffect(() => {
    if (isInitialRender.current) {
      isInitialRender.current = false
      return
    }
    const patch = { doctorNotes, assessment, plan }
    const editVersion = editVersionRef.current + 1
    editVersionRef.current = editVersion
    latestPatchRef.current = patch
    if (conflictRef.current) {
      setSaveState('error')
      return
    }
    setSaveState('saving')
    const timeout = window.setTimeout(() => {
      autoSaveTimeoutRef.current = null
      void coordinatorRef.current?.enqueue(patch).then(
        () => {
          persistedVersionRef.current = Math.max(persistedVersionRef.current, editVersion)
          if (mountedRef.current && persistedVersionRef.current >= editVersionRef.current) {
            setSaveState('saved')
            setSaveError(null)
          }
        },
        (reason) => {
          if (!mountedRef.current || editVersion !== editVersionRef.current) return
          const notice = safeErrorNotice(reason)
          conflictRef.current = isRevisionConflict(notice)
          setSaveError(notice)
          setSaveState('error')
        },
      )
    }, 650)
    autoSaveTimeoutRef.current = timeout
    return () => {
      window.clearTimeout(timeout)
      if (autoSaveTimeoutRef.current === timeout) autoSaveTimeoutRef.current = null
    }
  }, [assessment, caseData.id, doctorNotes, plan])

  const complete = async () => {
    const nextErrors = {
      assessment: assessment.trim() ? '' : '请填写初步判断',
      plan: plan.trim() ? '' : '请填写处置计划',
    }
    setErrors(nextErrors)
    if (nextErrors.assessment || nextErrors.plan) {
      window.setTimeout(() => (nextErrors.assessment ? assessmentRef.current : planRef.current)?.focus())
      return
    }

    if (autoSaveTimeoutRef.current !== null) {
      window.clearTimeout(autoSaveTimeoutRef.current)
      autoSaveTimeoutRef.current = null
    }

    setCompleting(true)
    try {
      const patch = { doctorNotes, assessment, plan }
      const editVersion = editVersionRef.current
      latestPatchRef.current = patch
      await coordinatorRef.current?.flush(patch)
      persistedVersionRef.current = Math.max(persistedVersionRef.current, editVersion)
      setSaveError(null)
      await onComplete(caseData.id)
    } catch (reason) {
      if (mountedRef.current) {
        const notice = safeErrorNotice(reason)
        conflictRef.current = isRevisionConflict(notice)
        setSaveError(notice)
        setSaveState('error')
      }
    } finally {
      setCompleting(false)
    }
  }

  const resolveConflict = async () => {
    if (!onResolveConflict || resolvingConflict) return
    setResolvingConflict(true)
    try {
      await onResolveConflict(caseData.id, latestPatchRef.current)
      conflictRef.current = false
      persistedVersionRef.current = editVersionRef.current
      setSaveError(null)
      setSaveState('saved')
    } catch (reason) {
      const notice = safeErrorNotice(reason)
      conflictRef.current = isRevisionConflict(notice)
      setSaveError(notice)
      setSaveState('error')
    } finally {
      setResolvingConflict(false)
    }
  }

  const saveLabel = {
    idle: '开始记录后将自动保存',
    saving: '正在自动保存…',
    saved: '已自动保存',
    error: '自动保存失败，请稍后继续编辑',
  }[saveState]
  const fieldsLocked = completing || resolvingConflict

  return (
    <article className="consultation-canvas">
      <div className="consultation-scroll">
        <div className="consultation-topline">
          <span>接诊中 / {caseData.displayName} / {caseData.id}</span>
          <div>
            <EvidenceDrawer caseData={caseData} />
            <FeedbackDialog onSubmit={onFeedback ?? (async () => undefined)} />
          </div>
        </div>
        <header className="consultation-header">
          <div><span>正在接诊</span><h1>{caseData.chiefComplaint}</h1></div>
          <p>{[
            caseData.sex,
            caseData.age === null ? null : `${caseData.age} 岁`,
            caseData.patientResult.department,
          ].filter(Boolean).join(' · ')}</p>
        </header>
        {caseData.patientResult.safetyNotice && <InlineNotice tone={noticeToneForUrgency(caseData.urgency)} title="安全提示">
          {caseData.patientResult.safetyNotice}
        </InlineNotice>}
        {saveError && (
          <InlineNotice
            tone={isRevisionConflict(saveError) ? 'warning' : 'danger'}
            title={isRevisionConflict(saveError) ? '病例已被更新' : '接诊稿尚未保存'}
          >
            <p>{saveError.message}{saveError.requestId ? `（请求编号：${saveError.requestId}）` : ''}</p>
            {isRevisionConflict(saveError) && onResolveConflict && (
              <Button disabled={resolvingConflict} variant="secondary" onClick={() => void resolveConflict()}>
                {resolvingConflict ? '正在同步最新版本…' : '保留草稿并同步最新版本'}
              </Button>
            )}
          </InlineNotice>
        )}

        <div className="consultation-document">
          <aside className="consultation-brief" aria-label="导诊摘要">
            <section>
              <span>01 / 导诊摘要</span>
              {caseData.clinicalAnalysis.patientStory.map((paragraph) => <p key={paragraph}>{paragraph}</p>)}
            </section>
            <section>
              <span>02 / 优先补问</span>
              <ol>{caseData.priorityQuestions.map((question) => <li key={question}>{question}</li>)}</ol>
            </section>
          </aside>

          <form className="consultation-form" onSubmit={(event) => { event.preventDefault(); void complete() }}>
            <section className="consultation-field consultation-field--notes">
              <div><label htmlFor={notesId}>接诊记录</label><small>记录患者补充的症状、体征和既往史</small></div>
              <textarea disabled={fieldsLocked} id={notesId} rows={7} value={doctorNotes} placeholder="例：患者补充近 2 天每日黑便约 3 次…" onChange={(event) => setDoctorNotes(event.target.value)} />
            </section>
            <section className="consultation-field">
              <div><label htmlFor={assessmentId}>初步判断</label><small>需要医生确认</small></div>
              <textarea disabled={fieldsLocked} aria-describedby={errors.assessment ? `${assessmentId}-error` : undefined} aria-invalid={Boolean(errors.assessment)} id={assessmentId} ref={assessmentRef} rows={4} value={assessment} onChange={(event) => { setAssessment(event.target.value); setErrors((current) => ({ ...current, assessment: '' })) }} />
              {errors.assessment && <p className="field-error" id={`${assessmentId}-error`} role="alert">{errors.assessment}</p>}
            </section>
            <section className="consultation-field">
              <div><label htmlFor={planId}>处置计划</label><small>检查、用药与随访均由医生确认</small></div>
              <textarea disabled={fieldsLocked} aria-describedby={errors.plan ? `${planId}-error` : undefined} aria-invalid={Boolean(errors.plan)} id={planId} ref={planRef} rows={5} value={plan} onChange={(event) => { setPlan(event.target.value); setErrors((current) => ({ ...current, plan: '' })) }} />
              {errors.plan && <p className="field-error" id={`${planId}-error`} role="alert">{errors.plan}</p>}
            </section>
          </form>
        </div>
      </div>
      <footer className="consultation-action">
        <p className={`save-state save-state--${saveState}`} aria-live="polite">{saveLabel}</p>
        <Button disabled={completing} variant="primary" onClick={complete}>{completing ? '正在完成…' : '完成接诊'}</Button>
      </footer>
    </article>
  )
}

function isRevisionConflict(notice: SafeErrorNotice): boolean {
  return notice.code === 'VERSION_CONFLICT' || notice.code === 'PRECONDITION_FAILED'
}
