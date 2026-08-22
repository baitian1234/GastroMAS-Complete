import type { DoctorCaseView, SourceKind } from '../../domain/triage/types'
import { Drawer } from '../../ui/Drawer'
import { isPatientRoutingDecision } from './clinicalDecisionPresentation'

const sourceLabels: Record<SourceKind, string> = {
  patient: '患者回答',
  triage: '导诊分析',
  doctor: '医生记录',
  doctor_revision: '医生修订',
  knowledge: '医学知识',
}

export function EvidenceDrawer({ caseData }: { caseData: DoctorCaseView }) {
  const { evidence, mechanisms, decisions, criticGaps } = caseData.clinicalAnalysis
  const clinicalDecisions = decisions.filter((decision) => !isPatientRoutingDecision(decision))
  const isEmpty = evidence.length === 0 && mechanisms.length === 0 && clinicalDecisions.length === 0

  return (
    <Drawer triggerLabel="查看证据与推理路径" title="分析来源">
      <div className="evidence-drawer">
        <p className="evidence-drawer__lead">这里展示导诊结果的可核对来源，不代替医生的临床判断。</p>
        {isEmpty ? (
          <section className="evidence-empty" aria-live="polite">
            <span aria-hidden="true">—</span>
            <h3>暂未找到可核对的医学依据</h3>
            <p>系统不会为了填满页面而生成依据。</p>
            <p>请先补充症状细节，再由医生结合面诊与检查判断。</p>
          </section>
        ) : (
          <div className="evidence-path" aria-label="证据到决策路径">
            <section>
              <header><span>01</span><h3>可核对线索</h3></header>
              <ul>
                {evidence.map((item) => (
                  <li key={item.id}>
                    <strong>{item.label}</strong>
                    <small>{sourceLabels[item.source]}</small>
                  </li>
                ))}
              </ul>
            </section>
            <section>
              <header><span>02</span><h3>可能机制</h3></header>
              <ul>
                {mechanisms.map((item) => <li key={item.id}><strong>{item.label}</strong><p>{item.explanation}</p></li>)}
              </ul>
            </section>
            {clinicalDecisions.length > 0 && (
              <section>
                <header><span>03</span><h3>下一步临床建议</h3></header>
                <ul>
                  {clinicalDecisions.map((item) => <li key={item.id}><strong>{item.label}</strong><p>{item.detail}</p></li>)}
                </ul>
              </section>
            )}
          </div>
        )}
        {criticGaps.length > 0 && (
          <section className="evidence-gaps">
            <h3>尚待医生确认</h3>
            <ol>{criticGaps.map((gap) => <li key={gap}>{gap}</li>)}</ol>
          </section>
        )}
      </div>
    </Drawer>
  )
}
