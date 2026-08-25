import { useState } from 'react'
import type { DoctorCaseView } from '../../domain/triage/types'
import { Button } from '../../ui/Button'
import { Drawer } from '../../ui/Drawer'
import { InlineNotice } from '../../ui/InlineNotice'
import { noticeToneForUrgency } from '../../ui/noticeTone'
import { DoctorMedicalRecord } from './DoctorMedicalRecord'
import { EvidenceDrawer } from './EvidenceDrawer'
import { FeedbackDialog } from './FeedbackDialog'

export interface IntakeCanvasProps {
  caseData: DoctorCaseView
  onStart: (caseId: string) => Promise<unknown>
  onDefer?: (caseId: string) => void
  onFeedback?: (message: string) => Promise<unknown>
}

export function IntakeCanvas({ caseData, onStart, onDefer, onFeedback }: IntakeCanvasProps) {
  const [starting, setStarting] = useState(false)
  const start = async () => {
    setStarting(true)
    try {
      await onStart(caseData.id)
    } catch {
      // The application shell owns the registered safe error and reload action.
    } finally {
      setStarting(false)
    }
  }

  return (
    <article className="intake-canvas" data-testid="intake-canvas">
      <div className="intake-scroll">
        <h1 className="doctor-emr__intake-heading">{caseData.chiefComplaint}</h1>
        <div className="intake-topline">
          <span>待接诊 / 导诊单 {caseData.id.replace('case-', '').toUpperCase()}</span>
          <div>
            <Drawer triggerLabel="原始导诊" title="原始导诊回答">
              {caseData.answers.length > 0 ? (
                <dl className="raw-triage-list">{caseData.answers.map((answer) => <div key={answer.questionId}><dt>{answer.questionId}</dt><dd>{Array.isArray(answer.value) ? answer.value.join('、') : answer.value}</dd></div>)}</dl>
              ) : <p className="raw-triage-empty">当前病例没有可展示的原始回答。</p>}
            </Drawer>
            <EvidenceDrawer caseData={caseData} />
            <FeedbackDialog onSubmit={onFeedback ?? (async () => undefined)} />
          </div>
        </div>
        {caseData.patientResult.safetyNotice && <InlineNotice tone={noticeToneForUrgency(caseData.urgency)} title="接诊前先确认">
          {caseData.patientResult.safetyNotice}
        </InlineNotice>}
        <DoctorMedicalRecord caseData={caseData} />
      </div>

      <footer className="intake-action">
        <p>导诊分析用于接诊辅助，最终判断与处置由医生确认。</p>
        <div>{onDefer && <Button variant="text" onClick={() => onDefer(caseData.id)}>稍后处理</Button>}<Button disabled={starting} variant="primary" onClick={start}>{starting ? '正在进入接诊…' : '接诊并记录'}</Button></div>
      </footer>
    </article>
  )
}
