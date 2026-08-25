import type { ReactNode } from 'react'
import type { DoctorCaseView } from '../../domain/triage/types'
import { doctorMedicalRecordPresentation } from './doctorMedicalRecordPresentation'

export function DoctorMedicalRecord({
  caseData,
  doctorArea,
}: {
  caseData: DoctorCaseView
  doctorArea?: ReactNode
}) {
  const presentation = doctorMedicalRecordPresentation(caseData)
  const patientName = caseData.patientName ?? caseData.displayName

  return (
    <div className="doctor-emr" aria-label="电子病历">
      <h1 className="doctor-emr__title">电子病历</h1>
      <dl className="doctor-emr__patient" aria-label="患者信息">
        <div><dt>姓名</dt><dd>{patientName}</dd></div>
        <div><dt>年龄</dt><dd>{caseData.age === null ? '未记录' : `${caseData.age} 岁`}</dd></div>
        <div><dt>性别</dt><dd>{caseData.sex}</dd></div>
        <div><dt>就诊状态</dt><dd>{statusLabel(caseData.status)}</dd></div>
      </dl>

      <RecordRow title="主诉">
        <p>{caseData.chiefComplaint || '暂未记录'}</p>
      </RecordRow>
      <RecordRow title="现病史">
        <p className="doctor-emr__prose">{caseData.presentIllness || '暂未记录'}</p>
      </RecordRow>
      <RecordRow title="问诊记录">
        {caseData.clarificationHistory.length > 0 ? (
          <ol className="doctor-emr__history">
            {caseData.clarificationHistory.map((exchange) => (
              <li key={exchange.round}>
                <strong>第 {exchange.round} 轮</strong>
                <dl>{exchange.promptAnswers.map((item) => (
                  <div key={item.promptId}>
                    <dt><span>问</span>{item.promptText}</dt>
                    <dd><span>答</span>{item.answerText ?? '未回答'}</dd>
                  </div>
                ))}</dl>
              </li>
            ))}
          </ol>
        ) : <p className="doctor-emr__empty">暂未记录</p>}
      </RecordRow>
      <RecordRow title="系统拟诊">
        {presentation.primaryDiagnosis ? (
          <div className="doctor-emr__diagnosis" aria-label="系统拟诊结果">
            <small>首要拟诊 · 系统辅助结果，待医生确认</small>
            <strong>{presentation.primaryDiagnosis}</strong>
            {presentation.secondaryDiagnoses.length > 0 && (
              <ul>{presentation.secondaryDiagnoses.map((item) => <li key={item}>{item}</li>)}</ul>
            )}
            {presentation.differentialDirections.length > 0 && (
              <div><span>鉴别方向</span>{presentation.differentialDirections.map((item) => <b key={item}>{item}</b>)}</div>
            )}
          </div>
        ) : <p className="doctor-emr__empty">暂未形成系统拟诊</p>}
      </RecordRow>
      <RecordRow title="建议诊疗项目">
        <div className="doctor-emr__recommendations">
          <Recommendation title="建议检查" values={presentation.recommendedExams} />
          <Recommendation title="建议措施" values={presentation.recommendedMeasures} />
        </div>
      </RecordRow>
      {doctorArea && <section className="doctor-emr__doctor-area" aria-label="医生诊疗区">{doctorArea}</section>}
    </div>
  )
}

function RecordRow({ title, children }: { title: string; children: ReactNode }) {
  return <section className="doctor-emr__row"><h2>{title}</h2><div>{children}</div></section>
}

function Recommendation({ title, values }: { title: string; values: string[] }) {
  return <section><h3>{title}</h3>{values.length > 0
    ? <ul>{values.map((value) => <li key={value}>{value}</li>)}</ul>
    : <p className="doctor-emr__empty">暂未记录</p>}</section>
}

function statusLabel(status: DoctorCaseView['status']): string {
  if (status === 'in_consultation') return '接诊中'
  if (status === 'completed') return '已完成'
  if (status === 'needs_clinician_review') return '需医生复核'
  return '待接诊'
}
