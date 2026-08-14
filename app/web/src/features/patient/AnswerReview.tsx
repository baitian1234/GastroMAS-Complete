import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import type { ApiQuestionnaireQuestion } from '../../api/contracts'
import { safeErrorNotice, type SafeErrorNotice } from '../../api/safeError'
import { useTriageService } from '../../app/serviceContext'
import type { TriageAnswer } from '../../domain/triage/types'
import { validateAnswer } from '../../domain/triage/validation'
import { Button } from '../../ui/Button'
import { InlineNotice } from '../../ui/InlineNotice'

function answerText(question: ApiQuestionnaireQuestion, answer: TriageAnswer | undefined) {
  if (!answer) return '未填写'
  const labels = new Map(question.options.map((option) => [option.code, option.label]))
  if (Array.isArray(answer.value)) {
    return answer.value.map((value) => labels.get(value) ?? value).join('、')
  }
  if (typeof answer.value === 'string') return labels.get(answer.value) ?? answer.value
  return String(answer.value)
}

function requestIdText(error: SafeErrorNotice): string {
  return error.requestId ? `请求编号：${error.requestId}` : ''
}

export function AnswerReview() {
  const { sessionId = '' } = useParams()
  const service = useTriageService()
  const navigate = useNavigate()
  const [questions, setQuestions] = useState<ApiQuestionnaireQuestion[]>([])
  const [answers, setAnswers] = useState<TriageAnswer[]>([])
  const [loading, setLoading] = useState(true)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<SafeErrorNotice | null>(null)

  const answersByQuestionId = new Map(answers.map((answer) => [answer.questionId, answer.value]))
  const missingRequiredQuestionIndex = questions.findIndex((question) => {
    return validateAnswer(question.required, answersByQuestionId.get(question.id)) !== null
  })
  const missingRequiredQuestion = questions[missingRequiredQuestionIndex]

  useEffect(() => {
    let active = true
    setLoading(true)
    Promise.all([service.getQuestionnaire(sessionId), service.getAnswers(sessionId)])
      .then(([questionnaire, saved]) => {
        if (!active) return
        setQuestions(questionnaire.questions)
        setAnswers(saved)
        setLoading(false)
      })
      .catch((reason: unknown) => {
        if (!active) return
        setError(safeErrorNotice(reason))
        setLoading(false)
      })
    return () => {
      active = false
    }
  }, [service, sessionId])

  const submit = async () => {
    if (questions.length === 0 || missingRequiredQuestion) return
    setSubmitting(true)
    setError(null)
    try {
      const result = await service.submitTriage(sessionId)
      navigate(`/patient/result/${result.id}`)
    } catch (reason) {
      const notice = safeErrorNotice(reason)
      if (notice.code === 'REQUEST_TIMEOUT') {
        navigate(`/patient/result/${sessionId}`)
        return
      }
      setError(notice)
    } finally {
      setSubmitting(false)
    }
  }

  if (loading) {
    return <main className="patient-page patient-loading" aria-live="polite">正在恢复已填写的信息…</main>
  }

  return (
    <main className="patient-page patient-review">
      <header className="patient-brand"><Link to="/patient">GastroMAS</Link><span>提交前检查</span></header>
      <section className="patient-review__body">
        <p className="patient-kicker">最后一步</p>
        <h1>确认一下，我们有没有理解错</h1>
        <div className="answer-list">
          {questions.map((question, index) => {
            const answer = answers.find((item) => item.questionId === question.id)
            return (
              <div className="answer-row" key={question.id}>
                <div><span>{question.label}</span><p>{answerText(question, answer)}</p></div>
                <Link to={`/patient/triage/${sessionId}?step=${index}`}>修改</Link>
              </div>
            )
          })}
        </div>
        {missingRequiredQuestion && (
          <InlineNotice tone="warning" title="还有必填信息未完成">
            <p>请先补充“{missingRequiredQuestion.label}”，再确认提交。</p>
            <Link to={`/patient/triage/${sessionId}?step=${missingRequiredQuestionIndex}`}>前往修改</Link>
          </InlineNotice>
        )}
        {error && (
          <InlineNotice tone="danger" title="未能完成当前操作">
            <p>{error.message}</p>
            {error.requestId && <p>{requestIdText(error)}</p>}
          </InlineNotice>
        )}
        <Button
          disabled={submitting || questions.length === 0 || Boolean(missingRequiredQuestion)}
          variant="primary"
          onClick={submit}
        >
          {submitting ? '正在整理信息…' : error ? '重试' : '确认并提交'}
        </Button>
      </section>
    </main>
  )
}
