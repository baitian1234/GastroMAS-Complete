import { useState } from 'react'
import type { RevisionInput } from '../../api/contracts'
import { safeErrorNotice } from '../../api/safeError'
import type { DoctorCaseView } from '../../domain/triage/types'
import { Button } from '../../ui/Button'
import { EvidenceDrawer } from './EvidenceDrawer'
import { FeedbackDialog } from './FeedbackDialog'
import { DoctorMedicalRecord } from './DoctorMedicalRecord'

function copyBySelection(text: string): boolean {
  const field = document.createElement('textarea')
  field.value = text
  field.setAttribute('aria-hidden', 'true')
  field.style.position = 'fixed'
  field.style.opacity = '0'
  document.body.append(field)
  field.focus()
  field.select()
  try {
    return (document as Document & { execCommand?: (command: string) => boolean }).execCommand?.('copy') ?? false
  } finally {
    field.remove()
  }
}

export function AssessmentPlan({
  caseData,
  onRevise,
  onFeedback,
}: {
  caseData: DoctorCaseView
  onRevise: (field: RevisionInput['field'], next: string) => Promise<unknown>
  onFeedback?: (message: string) => Promise<unknown>
}) {
  const [editing, setEditing] = useState<RevisionInput['field'] | null>(null)
  const [draft, setDraft] = useState('')
  const [copyStatus, setCopyStatus] = useState<'idle' | 'copied' | 'failed'>('idle')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  const beginRevision = (field: RevisionInput['field']) => {
    setEditing(field)
    setDraft(caseData.consultation[field === 'doctor_notes' ? 'doctorNotes' : field])
    setError('')
  }
  const saveRevision = async () => {
    if (!editing || !draft.trim()) return
    setSaving(true)
    try {
      await onRevise(editing, draft.trim())
      setEditing(null)
    } catch (reason) {
      const notice = safeErrorNotice(reason)
      setError(`${notice.message}${notice.requestId ? `（请求编号：${notice.requestId}）` : ''}`)
    } finally {
      setSaving(false)
    }
  }
  const copy = async () => {
    const text = `初步判断\n${caseData.consultation.assessment}\n\n处置计划\n${caseData.consultation.plan}`
    let successful = false
    if (navigator.clipboard?.writeText) {
      try {
        await navigator.clipboard.writeText(text)
        successful = true
      } catch {
        successful = copyBySelection(text)
      }
    } else {
      successful = copyBySelection(text)
    }
    setCopyStatus(successful ? 'copied' : 'failed')
  }

  return (
    <article className="assessment-canvas">
      <div className="assessment-scroll">
        <div className="consultation-topline">
          <span>今日已完成 / {caseData.displayName} / {caseData.id}</span>
          <div><EvidenceDrawer caseData={caseData} /><FeedbackDialog onSubmit={onFeedback ?? (async () => undefined)} /></div>
        </div>
        <header className="assessment-header">
          <div><span>接诊结论</span><h1>{caseData.chiefComplaint}</h1></div>
          <div className="assessment-copy"><Button variant="secondary" onClick={copy}>复制接诊结论</Button><small aria-live="polite" className={`assessment-copy__status assessment-copy__status--${copyStatus}`}>{copyStatus === 'copied' ? '已复制' : copyStatus === 'failed' ? '复制失败，请手动选择文字' : ''}</small></div>
        </header>

        <DoctorMedicalRecord caseData={caseData} />

        <div className="assessment-document doctor-emr__completed-area" aria-label="医生最终诊疗结论">
          <section>
            <header><span>01</span><h2>医生最终诊疗结论</h2><Button variant="text" onClick={() => beginRevision('assessment')}>修订初步判断</Button></header>
            <p>{caseData.consultation.assessment}</p>
          </section>
          <section>
            <header><span>02</span><h2>处置计划</h2><Button variant="text" onClick={() => beginRevision('plan')}>修订处置计划</Button></header>
            <p>{caseData.consultation.plan}</p>
          </section>
          <section><header><span>03</span><h2>接诊记录</h2><Button variant="text" onClick={() => beginRevision('doctor_notes')}>修订接诊记录</Button></header>{caseData.consultation.doctorNotes && <p>{caseData.consultation.doctorNotes}</p>}</section>
        </div>

        {editing && (
          <section className="revision-editor" aria-label="修订接诊结论">
            <label htmlFor="revision-draft">修订后的{editing === 'assessment' ? '初步判断' : editing === 'plan' ? '处置计划' : '接诊记录'}</label>
            <textarea autoFocus id="revision-draft" rows={5} value={draft} onChange={(event) => setDraft(event.target.value)} />
            <p>保存后会保留原内容、修订内容和时间，便于追溯。</p>
            {error && <p className="field-error" role="alert">{error}</p>}
            <div><Button variant="text" onClick={() => setEditing(null)}>取消</Button><Button disabled={saving} variant="primary" onClick={saveRevision}>{saving ? '正在保存…' : '保存修订'}</Button></div>
          </section>
        )}

        {caseData.consultation.revisions.length > 0 && (
          <section className="revision-history">
            <h2>修订记录</h2>
            <ol>{caseData.consultation.revisions.map((revision) => <li key={revision.id}><time>{revision.createdAt.slice(0, 16).replace('T', ' ')}</time><strong>{revision.field === 'assessment' ? '初步判断' : revision.field === 'plan' ? '处置计划' : '接诊记录'}</strong><p>{revision.next}</p></li>)}</ol>
          </section>
        )}
      </div>
    </article>
  )
}
