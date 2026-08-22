import { useState } from 'react'
import type { DoctorCaseView, SourceKind } from '../../domain/triage/types'
import { Button } from '../../ui/Button'
import { Drawer } from '../../ui/Drawer'
import { InlineNotice } from '../../ui/InlineNotice'
import { noticeToneForUrgency } from '../../ui/noticeTone'
import { EvidenceDrawer } from './EvidenceDrawer'
import { FeedbackDialog } from './FeedbackDialog'
import { isPatientRoutingDecision } from './clinicalDecisionPresentation'

const evidenceSourceLabels: Record<SourceKind, string> = {
  patient: '患者陈述',
  triage: '导诊归纳',
  doctor: '医生记录',
  doctor_revision: '医生修订',
  knowledge: '医学知识',
}

export interface IntakeCanvasProps {
  caseData: DoctorCaseView
  onStart: (caseId: string) => Promise<unknown>
  onDefer?: (caseId: string) => void
  onFeedback?: (message: string) => Promise<unknown>
}

export function IntakeCanvas({ caseData, onStart, onDefer, onFeedback }: IntakeCanvasProps) {
  const [starting, setStarting] = useState(false)
  const clinicalDecisions = caseData.clinicalAnalysis.decisions.filter(
    (decision) => !isPatientRoutingDecision(decision),
  )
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
        <div className="intake-topline">
          <span>待接诊 / 导诊单 {caseData.id.replace('case-', '').toUpperCase()}</span>
          <div>
            <Drawer triggerLabel="原始导诊" title="原始导诊回答">
              {caseData.answers.length > 0 ? (
                <dl className="raw-triage-list">{caseData.answers.map((answer) => <div key={answer.questionId}><dt>{answer.questionId}</dt><dd>{Array.isArray(answer.value) ? answer.value.join('、') : answer.value}</dd></div>)}</dl>
              ) : <p className="raw-triage-empty">当前病例没有可展示的原始回答。</p>}
            </Drawer>
            <FeedbackDialog onSubmit={onFeedback ?? (async () => undefined)} />
          </div>
        </div>
        <header className="intake-header">
          <div>
            <h1>{caseData.chiefComplaint}</h1>
            <p><span>{caseData.sex}</span>{caseData.age !== null && <span>{caseData.age} 岁</span>}<span>初诊</span><span>导诊更新于 {caseData.updatedAt.slice(11, 16)}</span></p>
          </div>
        </header>

        {caseData.patientResult.safetyNotice && <InlineNotice tone={noticeToneForUrgency(caseData.urgency)} title="接诊前先确认">
          {caseData.patientResult.safetyNotice}
        </InlineNotice>}

        <div className="intake-document">
          <div className="intake-document__main">
            <section className="intake-section">
              <div className="intake-section__label"><span>01</span><h2>患者故事</h2></div>
              <div className="intake-section__body">
                {caseData.clinicalAnalysis.patientStory.map((paragraph, index) => <p key={paragraph}>{paragraph}<sup>{index + 1}</sup></p>)}
              </div>
            </section>

            <section className="intake-section">
              <div className="intake-section__label"><span>02</span><h2>优先补问</h2></div>
              <ol className="intake-questions">
                {caseData.priorityQuestions.map((question, index) => (
                  <li key={question}><span>{String(index + 1).padStart(2, '0')}</span><p>{question}</p></li>
                ))}
              </ol>
            </section>

            <section className="intake-section">
              <div className="intake-section__label"><span>03</span><h2>分析依据与机制</h2></div>
              <div className="intake-analysis-stack">
                <section className="intake-analysis-group">
                  <h3>关键线索</h3>
                  {caseData.clinicalAnalysis.evidence.length > 0 ? (
                    <ul className="intake-evidence-list">
                      {caseData.clinicalAnalysis.evidence.map((evidence) => (
                        <li key={evidence.id}>
                          <strong>{evidence.label}</strong>
                          <span>{evidenceSourceLabels[evidence.source]}</span>
                        </li>
                      ))}
                    </ul>
                  ) : <p className="intake-analysis-empty">当前暂无可核对的关键线索。</p>}
                </section>
                <section className="intake-analysis-group">
                  <h3>机制解释</h3>
                  {caseData.clinicalAnalysis.mechanisms.length > 0 ? (
                    <ul className="intake-mechanism-list">
                      {caseData.clinicalAnalysis.mechanisms.map((mechanism) => (
                        <li key={mechanism.id}><strong>{mechanism.label}</strong><p>{mechanism.explanation}</p></li>
                      ))}
                    </ul>
                  ) : <p className="intake-analysis-empty">当前暂无可核对的机制解释。</p>}
                </section>
              </div>
            </section>

            <section className="intake-section">
              <div className="intake-section__label"><span>04</span><h2>初步鉴别方向</h2></div>
              <div className="intake-section__body">
                {caseData.clinicalAnalysis.candidateDirections.length > 0 ? (
                  <ol className="intake-directions">
                    {caseData.clinicalAnalysis.candidateDirections.map((direction) => <li key={direction}>{direction}</li>)}
                  </ol>
                ) : <p className="intake-analysis-empty">当前暂无可展示的鉴别方向。</p>}
              </div>
            </section>

            {clinicalDecisions.length > 0 && (
              <section className="intake-section">
                <div className="intake-section__label"><span>05</span><h2>下一步临床建议</h2></div>
                <div className="intake-section__body">
                  <ul className="intake-clinical-decisions">
                    {clinicalDecisions.map((decision) => (
                      <li key={decision.id}><strong>{decision.label}</strong><span>{decision.detail}</span></li>
                    ))}
                  </ul>
                </div>
              </section>
            )}
          </div>

          <aside className="intake-margin" aria-label="接诊稿来源说明">
            <section><span>这份接诊稿</span><strong>整理自 {caseData.clinicalAnalysis.sourceCount.answers} 条患者回答</strong><p>合并了 {caseData.clinicalAnalysis.sourceCount.history} 条历史资料与 {caseData.clinicalAnalysis.sourceCount.knowledge} 条医学依据。</p></section>
            {caseData.clinicalAnalysis.provenance && (
              <section className="intake-margin__provenance">
                <span>分析来源</span>
                <strong>Agent {caseData.clinicalAnalysis.provenance.agentVersion}</strong>
                <p>
                  KG {caseData.clinicalAnalysis.provenance.kgVersion}<br />
                  Index {caseData.clinicalAnalysis.provenance.indexVersion}
                </p>
              </section>
            )}
            <section className="intake-margin__critic"><span>系统复核</span><strong>{caseData.priorityQuestions.length} 项信息缺口</strong><p>已合并到优先补问，不额外弹出警告。</p></section>
            <EvidenceDrawer caseData={caseData} />
          </aside>
        </div>
      </div>

      <footer className="intake-action">
        <p>导诊分析用于接诊辅助，最终判断与处置由医生确认。</p>
        <div>{onDefer && <Button variant="text" onClick={() => onDefer(caseData.id)}>稍后处理</Button>}<Button disabled={starting} variant="primary" onClick={start}>{starting ? '正在进入接诊…' : '接诊并记录'}</Button></div>
      </footer>
    </article>
  )
}
