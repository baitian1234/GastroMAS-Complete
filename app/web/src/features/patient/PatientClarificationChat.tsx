import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import type { ApiCriticalAssessment, ApiFollowUpPrompt } from '../../api/contracts'
import { safeErrorNotice, type SafeErrorNotice } from '../../api/safeError'
import { useTriageService } from '../../app/serviceContext'
import { Button } from '../../ui/Button'
import { InlineNotice } from '../../ui/InlineNotice'
import { appendVoiceTranscript } from './appendVoiceTranscript'
import { useVoiceRecorder, type RecordedAudio } from './useVoiceRecorder'

type AnswerValue = string | string[]
type AnswerDraft = Record<string, AnswerValue>

export function PatientClarificationChat() {
  const { caseId = '' } = useParams()
  const service = useTriageService()
  const navigate = useNavigate()
  const [assessment, setAssessment] = useState<ApiCriticalAssessment | null>(null)
  const [answers, setAnswers] = useState<AnswerDraft>({})
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [clarificationSaved, setClarificationSaved] = useState(false)
  const [voicePromptId, setVoicePromptId] = useState<string | null>(null)
  const [transcribingPromptId, setTranscribingPromptId] = useState<string | null>(null)
  const [error, setError] = useState<SafeErrorNotice | null>(null)
  const voiceTargetRef = useRef<string | null>(null)

  const transcribe = useCallback(async ({ audio, durationMs }: RecordedAudio) => {
    const promptId = voiceTargetRef.current
    if (!promptId) return
    if (!service.transcribePatientSpeech) {
      setError(safeErrorNotice({ code: 'INVALID_RESPONSE' }))
      return
    }
    setTranscribingPromptId(promptId)
    setError(null)
    try {
      const result = await service.transcribePatientSpeech(caseId, {
        audio,
        durationMs,
        language: 'zh-CN',
      })
      setAnswers((current) => {
        const existing = typeof current[promptId] === 'string' ? current[promptId] : ''
        return { ...current, [promptId]: appendVoiceTranscript(existing, result.text) }
      })
    } catch (reason) {
      setError(safeErrorNotice(reason))
    } finally {
      setTranscribingPromptId(null)
    }
  }, [caseId, service])

  const recorder = useVoiceRecorder({
    onRecordingComplete: (recording) => void transcribe(recording),
  })

  useEffect(() => {
    let active = true
    const controller = new AbortController()

    const load = async () => {
      if (!service.getLatestCriticalAssessment || !service.assessCriticalCase) {
        if (active) {
          setError(safeErrorNotice({ code: 'INVALID_RESPONSE' }))
          setLoading(false)
        }
        return
      }
      try {
        const latest = await service.getLatestCriticalAssessment(caseId, controller.signal)
        const next = latest ?? await service.assessCriticalCase(caseId, controller.signal)
        if (!active) return
        if (next.sufficient) {
          navigate(`/patient/cases/${caseId}/record`, { replace: true })
          return
        }
        setAssessment(next)
      } catch (reason) {
        if (!active || controller.signal.aborted) return
        setError(safeErrorNotice(reason))
      } finally {
        if (active) setLoading(false)
      }
    }

    void load()
    return () => {
      active = false
      controller.abort()
    }
  }, [caseId, navigate, service])

  const completedAnswers = useMemo(
    () => assessment ? buildAnswers(assessment.followUpPrompts, answers) : null,
    [answers, assessment],
  )
  const voiceBusy = recorder.status === 'recording' ||
    recorder.status === 'requesting_permission' || transcribingPromptId !== null

  const updateAnswer = (promptId: string, value: AnswerValue) => {
    setAnswers((current) => ({ ...current, [promptId]: value }))
    setError(null)
  }

  const toggleMultiAnswer = (promptId: string, option: string, checked: boolean) => {
    setAnswers((current) => {
      const selected = Array.isArray(current[promptId]) ? current[promptId] : []
      const next = checked
        ? [...selected.filter((item) => item !== option), option]
        : selected.filter((item) => item !== option)
      return { ...current, [promptId]: next }
    })
    setError(null)
  }

  const save = async () => {
    if (!assessment || !service.saveClarification || !service.assessCriticalCase) {
      setError(safeErrorNotice({ code: 'INVALID_RESPONSE' }))
      return
    }
    if (!clarificationSaved && !completedAnswers) {
      setError({
        code: 'VALIDATION_ERROR',
        message: '请完成本轮所有补充问题后再继续。',
        requestId: '',
        retryable: false,
      })
      return
    }

    setSaving(true)
    setError(null)
    try {
      if (!clarificationSaved) {
        await service.saveClarification(caseId, { answers: completedAnswers ?? [] })
        setClarificationSaved(true)
      }
      const next = await service.assessCriticalCase(caseId)
      if (next.sufficient) {
        navigate(`/patient/cases/${caseId}/record`)
        return
      }
      setAssessment(next)
      setAnswers({})
      setClarificationSaved(false)
    } catch (reason) {
      setError(safeErrorNotice(reason))
    } finally {
      setSaving(false)
    }
  }

  return (
    <main className="patient-page patient-clarification-page">
      <header className="patient-brand">
        <Link to={`/patient/cases/${caseId}/record`} aria-label="返回电子病例">GastroMAS</Link>
        <span>补充病情</span>
      </header>
      <section className="patient-chat-shell">
        <div className="patient-chat__heading">
          <p className="patient-kicker">病例信息核查</p>
          <h1>再补充一点病情信息</h1>
          <p>病例助手会针对尚不清楚的内容继续询问。回答会追加到现病史中。</p>
        </div>

        {loading ? (
          <p className="patient-chat__loading" aria-live="polite">正在恢复补充问题…</p>
        ) : assessment ? (
          <form className="patient-clarification" onSubmit={(event) => {
            event.preventDefault()
            void save()
          }}>
            <div className="patient-clarification__round" aria-live="polite">
              第 {assessment.round + 1} 轮补充
              {assessment.maxRounds > 0 && <span> · 最多 {assessment.maxRounds} 轮</span>}
            </div>
            {assessment.followUpPrompts.map((prompt) => (
              <section className="patient-clarification__item" key={prompt.id}>
                <div className="chat-message chat-message--system">
                  <span>病例助手</span>
                  <p>{prompt.promptText}</p>
                </div>
                <PromptAnswer
                  disabled={saving || clarificationSaved}
                  onChange={(value) => updateAnswer(prompt.id, value)}
                  onToggle={(option, checked) => toggleMultiAnswer(prompt.id, option, checked)}
                  prompt={prompt}
                  value={answers[prompt.id]}
                />
                {(prompt.expects === 'free_text' || prompt.options.length === 0) && (
                  <div className="patient-clarification__voice">
                    <button
                      aria-label={`为“${prompt.promptText}”语音补充`}
                      className={voicePromptId === prompt.id && recorder.status === 'recording'
                        ? 'is-recording'
                        : ''}
                      disabled={
                        saving || clarificationSaved || transcribingPromptId !== null ||
                        (voiceBusy && voicePromptId !== prompt.id)
                      }
                      onClick={() => {
                        voiceTargetRef.current = prompt.id
                        setVoicePromptId(prompt.id)
                        if (recorder.status === 'recording') recorder.stop()
                        else void recorder.start()
                      }}
                      type="button"
                    >
                      {voicePromptId === prompt.id && recorder.status === 'recording'
                        ? '停止录音'
                        : '语音补充这项'}
                    </button>
                    {voicePromptId === prompt.id && (
                      <span aria-live="polite">
                        {transcribingPromptId === prompt.id
                          ? '正在转写并追加到本题…'
                          : recorder.status === 'recording'
                            ? '正在录音，完成后请点击停止'
                            : recorder.error || '转写文字会追加到本题回答，仍可手工修改。'}
                      </span>
                    )}
                    {voicePromptId === prompt.id && (
                      recorder.status === 'recording' || recorder.status === 'requesting_permission'
                    ) && (
                      <button
                        className="patient-clarification__voice-cancel"
                        onClick={() => {
                          recorder.cancel()
                          voiceTargetRef.current = null
                          setVoicePromptId(null)
                        }}
                        type="button"
                      >
                        取消
                      </button>
                    )}
                  </div>
                )}
              </section>
            ))}
            {assessment.notice && (
              <InlineNotice tone="warning" title="信息核查提示">
                <p>{assessment.notice}</p>
              </InlineNotice>
            )}
            {error && (
              <InlineNotice tone="danger" title="暂时无法完成当前操作">
                <p>{error.message}</p>
                {error.requestId && <p>请求编号：{error.requestId}</p>}
              </InlineNotice>
            )}
            <div className="patient-clarification__actions">
              <Link className="button button--secondary" to={`/patient/complaint/${caseId}`}>
                修改原始主诉
              </Link>
              <Button disabled={saving || voiceBusy} variant="primary" type="submit">
                {saving ? '正在核查…' : clarificationSaved ? '重新核查' : '提交补充信息'}
              </Button>
            </div>
          </form>
        ) : error ? (
          <div className="patient-record__state">
            <InlineNotice tone="danger" title="暂时无法恢复补充问题">
              <p>{error.message}</p>
              {error.requestId && <p>请求编号：{error.requestId}</p>}
            </InlineNotice>
            <Button variant="secondary" onClick={() => window.location.reload()}>重新加载</Button>
          </div>
        ) : null}
        <p className="patient-footnote">补充内容用于完善电子病例，不能代替医生问诊与诊断。</p>
      </section>
    </main>
  )
}

function PromptAnswer({
  prompt,
  value,
  disabled,
  onChange,
  onToggle,
}: {
  prompt: ApiFollowUpPrompt
  value: AnswerValue | undefined
  disabled: boolean
  onChange: (value: AnswerValue) => void
  onToggle: (option: string, checked: boolean) => void
}) {
  if (prompt.expects === 'free_text' || prompt.options.length === 0) {
    return (
      <label className="patient-clarification__field">
        <span>您的回答</span>
        <textarea
          aria-label={`${prompt.promptText}的回答`}
          disabled={disabled}
          maxLength={2_000}
          onChange={(event) => onChange(event.target.value)}
          placeholder="请尽量具体地描述"
          rows={3}
          value={typeof value === 'string' ? value : ''}
        />
      </label>
    )
  }

  if (prompt.expects === 'single') {
    return (
      <fieldset className="patient-clarification__options" disabled={disabled}>
        <legend>请选择一项</legend>
        {prompt.options.map((option) => (
          <label key={option}>
            <input
              checked={value === option}
              name={prompt.id}
              onChange={() => onChange(option)}
              type="radio"
              value={option}
            />
            <span>{option}</span>
          </label>
        ))}
      </fieldset>
    )
  }

  const selected = Array.isArray(value) ? value : []
  return (
    <fieldset className="patient-clarification__options" disabled={disabled}>
      <legend>可选择多项</legend>
      {prompt.options.map((option) => (
        <label key={option}>
          <input
            checked={selected.includes(option)}
            onChange={(event) => onToggle(option, event.target.checked)}
            type="checkbox"
            value={option}
          />
          <span>{option}</span>
        </label>
      ))}
    </fieldset>
  )
}

function buildAnswers(prompts: ApiFollowUpPrompt[], draft: AnswerDraft) {
  const answers = prompts.map((prompt) => {
    const value = draft[prompt.id]
    const normalized = Array.isArray(value)
      ? value.map((item) => item.trim()).filter(Boolean).join('、')
      : typeof value === 'string' ? value.trim() : ''
    return { promptId: prompt.id, value: normalized }
  })
  return answers.length > 0 && answers.every((answer) => answer.value.length > 0)
    ? answers
    : null
}
