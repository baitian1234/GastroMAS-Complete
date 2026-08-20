import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import type { ApiCaseAssignment, ApiPatientAnalysisJob } from '../../api/contracts'
import { safeErrorNotice, type SafeErrorNotice } from '../../api/safeError'
import { useTriageService } from '../../app/serviceContext'
import type { PatientCaseView } from '../../domain/triage/types'
import { Button } from '../../ui/Button'
import { InlineNotice } from '../../ui/InlineNotice'
import { noticeToneForUrgency } from '../../ui/noticeTone'

const urgencyLabel = {
  routine: '建议下一步',
  priority: '建议尽快就医',
  emergency: '请尽快寻求紧急医疗帮助',
} as const

const POLL_DELAYS_MS = [0, 750, 1_500, 3_000] as const
const POLL_TIMEOUT_MS = 10 * 60 * 1_000

type PagePhase =
  | 'loading'
  | 'polling'
  | 'ready'
  | 'failed'
  | 'timeout'
  | 'unknown'
  | 'unsubmitted'

export function PatientResult({
  result,
  onRestart,
  restarting = false,
  assignment,
}: {
  result: PatientCaseView
  onRestart?: () => void
  restarting?: boolean
  assignment?: ApiCaseAssignment | null
}) {
  const urgent = result.urgency !== 'routine'
  const noticeTone = noticeToneForUrgency(result.urgency)
  const needsAdviceReview = result.status === 'needs_clinician_review'
  const showAiAdvice = result.urgency !== 'emergency' && (
    result.possibleDirections.length > 0 ||
    result.recommendedExams.length > 0 ||
    result.management.length > 0
  )
  return (
    <main className={`patient-page patient-result patient-result--${result.urgency}`}>
      <header className="patient-brand"><Link to="/">GastroMAS</Link><span>导诊结果</span></header>
      <section className="patient-result__body">
        <p className="patient-kicker">导诊已完成</p>
        <h1>{urgencyLabel[result.urgency]}</h1>
        {result.action && <p className="patient-result__action">{result.action}</p>}
        {result.safetyNotice && (
          <InlineNotice tone={noticeTone} title={urgent ? '请先注意' : '安全提醒'}>
            {result.safetyNotice}
          </InlineNotice>
        )}
        {showAiAdvice && (
          <section
            className={`patient-ai-advice${needsAdviceReview ? ' patient-ai-advice--review' : ''}`}
            aria-labelledby="patient-ai-advice-title"
          >
            <div className="patient-ai-advice__heading">
              <span>AI 辅助分析</span>
              <h2 id="patient-ai-advice-title">
                {needsAdviceReview
                  ? 'AI 初步排查方向 · 等待医生复核'
                  : '供就医沟通参考'}
              </h2>
            </div>
            {needsAdviceReview ? (
              <InlineNotice tone="warning" title="当前结果需要医生复核">
                当前信息不足或存在需要医生核对的内容。以下仅用于帮助医生确定排查方向，
                不是诊断结论；顺序不代表可能性，请勿据此自行用药、停药或安排检查。
              </InlineNotice>
            ) : (
              <p className="patient-ai-advice__notice">
                以下内容不是确诊结论，请勿据此自行用药、停药或延误就医。
              </p>
            )}
            {result.possibleDirections.length > 0 && (
              <AdviceList
                title={needsAdviceReview ? '可能需要排查的方向' : '可能方向'}
                items={result.possibleDirections}
              />
            )}
            {result.recommendedExams.length > 0 && (
              <AdviceList title="建议与医生讨论的检查" items={result.recommendedExams} />
            )}
            {result.management.length > 0 && (
              <AdviceList title="下一步建议" items={result.management} />
            )}
          </section>
        )}
        {result.department && (
          <section className="result-line">
            <span>建议科室</span>
            <strong>{result.department}</strong>
          </section>
        )}
        {assignment && <section className="result-assignment">
          <span>接诊安排</span>
          <strong>{assignment.doctorName ?? (assignment.status === 'waiting' ? '正在匹配医生' : '已分配接诊医生')}</strong>
          <p>{assignment.status === 'accepted' ? '医生已开始接诊，可留意后续处置记录。' : assignment.status === 'completed' ? '本次接诊已完成。' : assignment.status === 'assigned' ? '病例已进入医生工作台，请耐心等待医生接诊。' : '系统会按建议科室和医生当前负载自动分配。'}</p>
        </section>}
        {result.preparation.length > 0 && (
          <section className="result-preparation">
            <h2>就诊前可以先准备</h2>
            <ol>
              {result.preparation.map((item) => <li key={item}>{item}</li>)}
            </ol>
          </section>
        )}
        {onRestart && (
          <Button disabled={restarting} variant="primary" onClick={onRestart}>
            {restarting ? '正在创建新病例…' : '重新导诊'}
          </Button>
        )}
        <Link className="patient-finish-link" to="/">返回首页</Link>
        <p className="patient-footnote">本结果用于就医辅助，不能代替医生诊断。</p>
      </section>
    </main>
  )
}

function AdviceList({ title, items }: { title: string; items: string[] }) {
  return (
    <section className="patient-ai-advice__group">
      <h3>{title}</h3>
      <ul>{items.map((item) => <li key={item}>{item}</li>)}</ul>
    </section>
  )
}

const LOCAL_EMERGENCY_ACTION = '请立即联系120急救或前往最近急诊，不要自行驾车。'
const LOCAL_EMERGENCY_NOTICE = '请优先处理当前危险情况，不要等待智能分析结果。'

export function EmergencySafetyPreview({
  result,
  error,
  saving,
  onContinue,
}: {
  result: PatientCaseView | null
  error: SafeErrorNotice | null
  saving: boolean
  onContinue: () => void
}) {
  const action = result?.action ?? LOCAL_EMERGENCY_ACTION
  const safetyNotice = result?.safetyNotice || LOCAL_EMERGENCY_NOTICE
  return (
    <main className="patient-page patient-result patient-result--emergency">
      <header className="patient-brand"><Link to="/">GastroMAS</Link><span>即时安全提醒</span></header>
      <section className="patient-result__body">
        <p className="patient-kicker">危险信号提醒</p>
        <h1>请尽快寻求紧急医疗帮助</h1>
        <p className="patient-result__action">{action}</p>
        <InlineNotice tone="danger" title="请先注意">{safetyNotice}</InlineNotice>
        {result?.department && (
          <section className="result-line">
            <span>建议科室</span>
            <strong>{result.department}</strong>
          </section>
        )}
        {error && (
          <InlineNotice tone="warning" title="导诊信息暂未同步">
            <p>{error.message}</p>
            {error.requestId && <p>请求编号：{error.requestId}</p>}
          </InlineNotice>
        )}
        <p className="patient-footnote">
          当前问卷尚未提交，后台分析尚未启动。请优先按上述建议处理；情况允许时再继续填写。
        </p>
        <Button disabled={saving} variant="primary" onClick={onContinue}>
          {saving ? '正在保存危险信号…' : '情况允许，继续填写'}
        </Button>
        <Link className="patient-finish-link" to="/">返回首页</Link>
        <p className="patient-footnote">本提醒用于就医安全辅助，不能代替医生诊断。</p>
      </section>
    </main>
  )
}

function PatientStatus({
  title,
  message,
  tone = 'info',
  actionLabel,
  actionDisabled = false,
  onAction,
  requestId,
}: {
  title: string
  message: string
  tone?: 'info' | 'warning' | 'danger'
  actionLabel?: string
  actionDisabled?: boolean
  onAction?: () => void
  requestId?: string
}) {
  return (
    <main className="patient-page patient-result">
      <header className="patient-brand"><Link to="/">GastroMAS</Link><span>导诊结果</span></header>
      <section className="patient-result__body">
        <p className="patient-kicker">导诊处理中</p>
        <h1>{title}</h1>
        <InlineNotice tone={tone} title={tone === 'danger' ? '请稍后重试' : '请稍候'}>
          <p>{message}</p>
          {requestId && <p>请求编号：{requestId}</p>}
        </InlineNotice>
        {actionLabel && onAction && (
          <Button disabled={actionDisabled} variant="primary" onClick={onAction}>
            {actionLabel}
          </Button>
        )}
        <p className="patient-footnote">导诊只用于就医辅助，不能代替医生诊断。</p>
      </section>
    </main>
  )
}

export function PatientResultPage() {
  const { caseId = '' } = useParams()
  const service = useTriageService()
  const navigate = useNavigate()
  const [phase, setPhase] = useState<PagePhase>('loading')
  const [result, setResult] = useState<PatientCaseView | null>(null)
  const [job, setJob] = useState<ApiPatientAnalysisJob | null>(null)
  const [error, setError] = useState<SafeErrorNotice | null>(null)
  const [reloadToken, setReloadToken] = useState(0)
  const [retrying, setRetrying] = useState(false)
  const [resubmitting, setResubmitting] = useState(false)
  const [restarting, setRestarting] = useState(false)
  const [assignment, setAssignment] = useState<ApiCaseAssignment | null>(null)
  const resubmitInFlight = useRef(false)

  useEffect(() => {
    let active = true
    const controller = new AbortController()

    const loadAssignmentBestEffort = async () => {
      if (!service.getCaseAssignment) return
      try {
        const nextAssignment = await service.getCaseAssignment(caseId)
        if (active) setAssignment(nextAssignment)
      } catch {
        if (active) setAssignment(null)
      }
    }

    const showUnknown = (reason: unknown) => {
      if (!active || controller.signal.aborted) return
      setError(safeErrorNotice(reason))
      setPhase('unknown')
    }

    const run = async () => {
      setPhase('loading')
      setError(null)
      setAssignment(null)
      try {
        let latest = await service.getPatientCase(caseId)
        if (!active) return
        setResult(latest)
        if (isClearlyUnsubmitted(latest)) {
          setJob(null)
          setPhase('unsubmitted')
          return
        }
        if (isReady(latest)) {
          setPhase('ready')
          void loadAssignmentBestEffort()
          return
        }
        if (isFailed(latest)) {
          setJob(latest.job)
          setPhase('failed')
          return
        }

        let jobId = latest.job?.id
        const resume = service.getPatientResume()
        if (!jobId && resume?.caseId === caseId) jobId = resume.jobId
        if (!jobId) {
          showUnknown({ code: 'INVALID_RESPONSE' })
          return
        }

        setJob(latest.job)
        setPhase('polling')
        const pollDeadline = Date.now() + POLL_TIMEOUT_MS
        let pollAttempt = 0
        while (active && Date.now() < pollDeadline) {
          const configuredDelay = POLL_DELAYS_MS[Math.min(pollAttempt, POLL_DELAYS_MS.length - 1)]
          const delayMs = Math.min(configuredDelay, Math.max(0, pollDeadline - Date.now()))
          await waitForPoll(delayMs, controller.signal)
          if (Date.now() >= pollDeadline) break
          const nextJob = await service.getAnalysisJob(jobId, controller.signal)
          if (!active) return
          setJob(nextJob)
          pollAttempt += 1
          if (nextJob.status === 'failed' || nextJob.status === 'cancelled') {
            setPhase('failed')
            return
          }
          if (nextJob.status !== 'succeeded') continue

          latest = await service.getPatientCase(caseId)
          if (!active) return
          setResult(latest)
          if (isReady(latest)) {
            setPhase('ready')
            void loadAssignmentBestEffort()
            return
          }
          if (isFailed(latest)) {
            setJob(latest.job ?? nextJob)
            setPhase('failed')
            return
          }
        }
        if (active) setPhase('timeout')
      } catch (reason) {
        if (isAbort(reason) || controller.signal.aborted) return
        showUnknown(reason)
      }
    }

    void run()
    return () => {
      active = false
      controller.abort()
    }
  }, [caseId, reloadToken, service])

  const reload = () => setReloadToken((value) => value + 1)

  const resubmit = async () => {
    if (resubmitInFlight.current) return
    resubmitInFlight.current = true
    setResubmitting(true)
    setError(null)
    try {
      await service.submitTriage(caseId)
      reload()
    } catch (reason) {
      const notice = safeErrorNotice(reason)
      if (notice.code === 'REQUEST_TIMEOUT') {
        reload()
      } else {
        setError(notice)
        setPhase('unsubmitted')
      }
    } finally {
      resubmitInFlight.current = false
      setResubmitting(false)
    }
  }

  const retry = async () => {
    const jobId = job?.id ?? result?.job?.id ?? service.getPatientResume()?.jobId
    if (!jobId) {
      setError(safeErrorNotice({ code: 'INVALID_RESPONSE' }))
      setPhase('unknown')
      return
    }
    setRetrying(true)
    setError(null)
    try {
      await service.retryAnalysis(jobId)
      reload()
    } catch (reason) {
      const notice = safeErrorNotice(reason)
      if (notice.code === 'REQUEST_TIMEOUT') {
        reload()
      } else {
        setError(notice)
        setPhase('unknown')
      }
    } finally {
      setRetrying(false)
    }
  }

  const restart = async () => {
    setRestarting(true)
    setError(null)
    try {
      await service.logoutPatient()
      const newCaseId = await service.createSession()
      navigate(`/patient/triage/${newCaseId}`)
    } catch (reason) {
      setError(safeErrorNotice(reason))
      setPhase('unknown')
    } finally {
      setRestarting(false)
    }
  }

  if (phase === 'ready' && result) {
    return <PatientResult result={result} assignment={assignment} onRestart={() => void restart()} restarting={restarting} />
  }
  if (phase === 'failed') {
    return (
      <PatientStatus
        title="分析未能完成"
        message={failureMessage(job)}
        tone="danger"
        actionLabel={retrying ? '正在重新分析…' : '重新分析'}
        actionDisabled={retrying}
        onAction={() => void retry()}
      />
    )
  }
  if (phase === 'timeout') {
    return (
      <PatientStatus
        title="分析仍在进行"
        message="本次分析用时较长，稍后可以继续检查当前病例的真实状态。"
        tone="warning"
        actionLabel="重新检查状态"
        onAction={reload}
      />
    )
  }
  if (phase === 'unsubmitted') {
    const emergency = result?.urgency === 'emergency'
    const message = error?.message ?? (emergency
      ? `${result.action ?? result.safetyNotice} 当前问卷尚未提交，后台分析尚未启动。`
      : '服务器确认病例仍未提交，后台分析尚未启动。可以重试同一次提交。')
    return (
      <PatientStatus
        title={emergency ? '请尽快寻求紧急医疗帮助' : '导诊尚未提交'}
        message={message}
        tone={error || emergency ? 'danger' : 'warning'}
        requestId={error?.requestId}
        actionLabel={resubmitting ? '正在重试提交…' : '重试提交'}
        actionDisabled={resubmitting}
        onAction={() => void resubmit()}
      />
    )
  }
  if (phase === 'unknown') {
    const notice = error ?? safeErrorNotice({ code: 'INVALID_RESPONSE' })
    return (
      <PatientStatus
        title="暂时无法确认导诊状态"
        message={notice.message}
        tone="danger"
        requestId={notice.requestId}
        actionLabel="重新加载状态"
        onAction={reload}
      />
    )
  }
  if (phase === 'polling') {
    return (
      <PatientStatus
        title="正在整理导诊结果"
        message={`分析进度 ${job?.progress ?? 0}%`}
      />
    )
  }
  return <main className="patient-page patient-loading" aria-live="polite">正在打开导诊结果…</main>
}

function isReady(result: PatientCaseView): boolean {
  return result.analysisStatus === 'succeeded'
}

function isFailed(result: PatientCaseView): boolean {
  return result.status === 'analysis_failed' ||
    result.analysisStatus === 'failed' ||
    result.analysisStatus === 'cancelled' ||
    result.job?.status === 'failed' ||
    result.job?.status === 'cancelled'
}

function isClearlyUnsubmitted(result: PatientCaseView): boolean {
  return result.status === 'draft' &&
    result.analysisStatus === 'not_started' &&
    result.job === null
}

function failureMessage(job: ApiPatientAnalysisJob | null): string {
  if (job?.error === 'ANALYSIS_CANCELLED' || job?.status === 'cancelled') {
    return '分析已取消，可以重新发起分析。'
  }
  if (job?.error === 'ANALYSIS_UNAVAILABLE') {
    return '分析服务暂时不可用，可以稍后重新分析。'
  }
  return '本次分析没有完成，可以重新发起分析。'
}

function isAbort(reason: unknown): boolean {
  return reason instanceof DOMException && reason.name === 'AbortError' ||
    typeof reason === 'object' && reason !== null && 'name' in reason &&
    (reason as { name?: unknown }).name === 'AbortError'
}

function waitForPoll(delayMs: number, signal: AbortSignal): Promise<void> {
  if (signal.aborted) return Promise.reject(new DOMException('Aborted', 'AbortError'))
  if (delayMs === 0) return Promise.resolve()
  return new Promise((resolve, reject) => {
    const timeoutId = window.setTimeout(() => {
      signal.removeEventListener('abort', abort)
      resolve()
    }, delayMs)
    const abort = () => {
      window.clearTimeout(timeoutId)
      reject(new DOMException('Aborted', 'AbortError'))
    }
    signal.addEventListener('abort', abort, { once: true })
  })
}
