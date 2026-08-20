import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import type { ApiCriticalAssessment, ApiPatientMedicalRecord } from '../../api/contracts'
import { safeErrorNotice, type SafeErrorNotice } from '../../api/safeError'
import { useTriageService } from '../../app/serviceContext'
import { Button } from '../../ui/Button'
import { InlineNotice } from '../../ui/InlineNotice'

export function PatientMedicalRecord() {
  const { caseId = '' } = useParams()
  const service = useTriageService()
  const navigate = useNavigate()
  const [record, setRecord] = useState<ApiPatientMedicalRecord | null>(null)
  const [assessment, setAssessment] = useState<ApiCriticalAssessment | null>(null)
  const [error, setError] = useState<SafeErrorNotice | null>(null)
  const [reloadToken, setReloadToken] = useState(0)
  const [loading, setLoading] = useState(true)
  const [submitting, setSubmitting] = useState(false)

  useEffect(() => {
    let active = true
    setRecord(null)
    setAssessment(null)
    setError(null)
    setLoading(true)
    if (
      !service.getPatientMedicalRecord ||
      !service.getLatestCriticalAssessment ||
      !service.assessCriticalCase
    ) {
      setError(safeErrorNotice({ code: 'INVALID_RESPONSE' }))
      setLoading(false)
      return () => { active = false }
    }

    const controller = new AbortController()
    const load = async () => {
      try {
        const nextRecord = await service.getPatientMedicalRecord!(caseId)
        if (!active) return
        setRecord(nextRecord)
        const latest = await service.getLatestCriticalAssessment!(caseId, controller.signal)
        const nextAssessment = latest ?? await service.assessCriticalCase!(caseId, controller.signal)
        if (active) setAssessment(nextAssessment)
      } catch (reason) {
        if (active && !controller.signal.aborted) setError(safeErrorNotice(reason))
      } finally {
        if (active) setLoading(false)
      }
    }

    void load()
    return () => {
      active = false
      controller.abort()
    }
  }, [caseId, reloadToken, service])

  const submit = async () => {
    if (!assessment?.sufficient) return
    setSubmitting(true)
    setError(null)
    try {
      const result = await service.submitTriage(caseId)
      navigate(`/patient/result/${result.id}`)
    } catch (reason) {
      const notice = safeErrorNotice(reason)
      if (notice.code === 'REQUEST_TIMEOUT') {
        navigate(`/patient/result/${caseId}`)
      } else {
        setError(notice)
      }
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <main className="patient-page patient-medical-record-page">
      <header className="patient-brand">
        <Link to="/patient" aria-label="返回患者首页">GastroMAS</Link>
        <span>电子病例</span>
      </header>
      <section className="patient-medical-record-shell">
        {record ? (
          <>
            <div className="patient-record__heading">
              <p className="patient-kicker">病例待确认</p>
              <h1>电子病例</h1>
              <p>请核对以下内容。信息核查通过后，由您确认提交进入诊断。</p>
            </div>
            <article className="patient-record-card" aria-label="电子病例内容">
              <header>
                <div>
                  <span>GastroMAS · 患者主诉记录</span>
                  <strong>病例编号 {shortCaseId(record.caseId)}</strong>
                </div>
                <time dateTime={record.updatedAt}>{formatUpdatedAt(record.updatedAt)}</time>
              </header>
              <dl>
                <div><dt>患者姓名</dt><dd>{record.patientName}</dd></div>
                <div><dt>年龄</dt><dd>{record.age} 岁</dd></div>
                <div><dt>性别</dt><dd>{record.sex}</dd></div>
                <div className="patient-record-card__complaint">
                  <dt>主诉症状</dt>
                  <dd>{record.chiefComplaint}</dd>
                </div>
                {record.presentIllness && (
                  <div className="patient-record-card__complaint">
                    <dt>现病史</dt>
                    <dd>{record.presentIllness}</dd>
                  </div>
                )}
              </dl>
            </article>
            {assessment?.notice && (
              <InlineNotice tone="warning" title="信息核查提示">
                <p>{assessment.notice}</p>
              </InlineNotice>
            )}
            {assessment && !assessment.sufficient && (
              <InlineNotice tone="warning" title="还需要补充病情信息">
                <p>当前信息尚未通过充分性核查，请先回答病例助手的补充问题。</p>
              </InlineNotice>
            )}
            {error && (
              <InlineNotice tone="danger" title="暂时无法完成当前操作">
                <p>{error.message}</p>
                {error.requestId && <p>请求编号：{error.requestId}</p>}
              </InlineNotice>
            )}
            <div className="patient-record__actions">
              <Link className="button button--secondary" to={`/patient/complaint/${record.caseId}`}>
                修改主诉
              </Link>
              {assessment && !assessment.sufficient && (
                <Link className="button button--primary" to={`/patient/cases/${record.caseId}/clarify`}>
                  继续完善主诉
                </Link>
              )}
              <Button
                disabled={!assessment?.sufficient || submitting}
                onClick={() => void submit()}
                variant="primary"
              >
                {submitting ? '正在提交…' : '提交进入诊断'}
              </Button>
            </div>
            {!assessment && error && (
              <Button variant="secondary" onClick={() => setReloadToken((value) => value + 1)}>
                重新核查
              </Button>
            )}
            <p className="patient-footnote">提交后系统会整理诊断辅助结果；本系统不能代替医生面诊。</p>
          </>
        ) : error ? (
          <div className="patient-record__state">
            <InlineNotice
              tone={error.code === 'RESOURCE_NOT_FOUND' ? 'info' : 'danger'}
              title={error.code === 'RESOURCE_NOT_FOUND' ? '尚未生成电子病例' : '暂时无法打开电子病例'}
            >
              <p>{error.code === 'RESOURCE_NOT_FOUND' ? '该病例还没有主诉内容，请先录入主诉。' : error.message}</p>
              {error.code !== 'RESOURCE_NOT_FOUND' && error.requestId && <p>请求编号：{error.requestId}</p>}
            </InlineNotice>
            {error.code === 'RESOURCE_NOT_FOUND' ? (
              <Link className="button button--primary" to={`/patient/complaint/${caseId}`}>
                录入主诉
              </Link>
            ) : (
              <Button variant="secondary" onClick={() => setReloadToken((value) => value + 1)}>
                重新加载
              </Button>
            )}
          </div>
        ) : loading ? (
          <p className="patient-record__state" aria-live="polite">正在打开电子病例…</p>
        ) : (
          <div className="patient-record__state">
            <InlineNotice tone="danger" title="暂时无法打开电子病例">
              <p>服务响应异常，请稍后重试。</p>
            </InlineNotice>
            <Button variant="secondary" onClick={() => setReloadToken((value) => value + 1)}>
              重新加载
            </Button>
          </div>
        )}
      </section>
    </main>
  )
}

function shortCaseId(caseId: string): string {
  return caseId.slice(0, 8).toUpperCase()
}

function formatUpdatedAt(value: string): string {
  const timestamp = new Date(value)
  if (Number.isNaN(timestamp.getTime())) return '刚刚更新'
  return timestamp.toLocaleString('zh-CN', {
    year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit',
  })
}
