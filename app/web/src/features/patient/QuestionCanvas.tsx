import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import type { ApiQuestionnaireQuestion } from '../../api/contracts'
import { safeErrorNotice, type SafeErrorNotice } from '../../api/safeError'
import { useTriageService } from '../../app/serviceContext'
import type { AnswerValue, PatientCaseView } from '../../domain/triage/types'
import { validateAnswer } from '../../domain/triage/validation'
import { Button } from '../../ui/Button'
import { EmergencySafetyPreview } from './PatientResult'
import { TriageProgress } from './TriageProgress'

type AnswerMap = Record<string, AnswerValue>

function QuestionInput({
  question,
  value,
  onChange,
}: {
  question: ApiQuestionnaireQuestion
  value: AnswerValue | undefined
  onChange: (value: AnswerValue) => void
}) {
  if (question.type === 'text') {
    return (
      <textarea
        id={question.id}
        aria-label={question.label}
        autoFocus
        className="patient-textarea"
        onChange={(event) => onChange(event.target.value)}
        placeholder={question.placeholder ?? undefined}
        rows={5}
        value={typeof value === 'string' ? value : ''}
      />
    )
  }

  if (question.type === 'integer') {
    return (
      <input
        id={question.id}
        aria-label={question.label}
        autoFocus
        className="patient-textarea"
        inputMode="numeric"
        onChange={(event) => {
          const next = event.target.value
          onChange(next === '' ? '' : Number(next))
        }}
        placeholder={question.placeholder ?? undefined}
        type="number"
        value={typeof value === 'number' || typeof value === 'string' ? value : ''}
      />
    )
  }

  if (question.type === 'multi') {
    const selected = Array.isArray(value) ? value : []
    return (
      <div className="patient-choices" aria-label={question.label} role="group">
        {question.options.map((option) => (
          <label className="patient-choice" key={option.code}>
            <input
              checked={selected.includes(option.code)}
              name={question.id}
              onChange={(event) => {
                if (!event.target.checked) {
                  onChange(selected.filter((code) => code !== option.code))
                  return
                }
                if (option.exclusive) {
                  onChange([option.code])
                  return
                }
                const withoutExclusive = selected.filter((code) => {
                  return !question.options.some((candidate) => {
                    return candidate.code === code && candidate.exclusive
                  })
                })
                onChange([...withoutExclusive.filter((code) => code !== option.code), option.code])
              }}
              type="checkbox"
            />
            <span>{option.label}</span>
          </label>
        ))}
      </div>
    )
  }

  return (
    <div className="patient-choices" aria-label={question.label} role="radiogroup">
      {question.options.map((option) => (
        <label className="patient-choice" key={option.code}>
          <input
            checked={value === option.code}
            name={question.id}
            onChange={() => onChange(option.code)}
            type="radio"
          />
          <span>{option.label}</span>
        </label>
      ))}
    </div>
  )
}

function requestIdText(notice: SafeErrorNotice): string {
  return notice.requestId ? ` 请求编号：${notice.requestId}` : ''
}

function hasEmergencyAnswer(question: ApiQuestionnaireQuestion, value: AnswerValue | undefined) {
  const codes = Array.isArray(value) ? value : typeof value === 'string' ? [value] : []
  return question.options.some((option) => option.emergency && codes.includes(option.code))
}

export function QuestionCanvas() {
  const { sessionId = '' } = useParams()
  const [searchParams] = useSearchParams()
  const requestedStepValue = searchParams.get('step')
  const service = useTriageService()
  const navigate = useNavigate()
  const [questions, setQuestions] = useState<ApiQuestionnaireQuestion[]>([])
  const [questionIndex, setQuestionIndex] = useState(0)
  const [answers, setAnswers] = useState<AnswerMap>({})
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [validationError, setValidationError] = useState<string | null>(null)
  const [requestError, setRequestError] = useState<SafeErrorNotice | null>(null)
  const [showEmergencyPreview, setShowEmergencyPreview] = useState(false)
  const [emergencyResult, setEmergencyResult] = useState<PatientCaseView | null>(null)
  const [emergencySavePending, setEmergencySavePending] = useState(false)
  const errorRef = useRef<HTMLParagraphElement>(null)

  useEffect(() => {
    let active = true
    setLoading(true)
    setRequestError(null)
    Promise.all([service.getQuestionnaire(sessionId), service.getAnswers(sessionId)])
      .then(([questionnaire, saved]) => {
        if (!active) return
        if (questionnaire.questions.length === 0) {
          setRequestError(safeErrorNotice({ code: 'INVALID_RESPONSE' }))
          setLoading(false)
          return
        }
        const requestedStep = requestedStepValue === null
          ? Number.NaN
          : Number(requestedStepValue)
        const resume = service.getPatientResume()
        const resumedIndex = resume?.caseId === sessionId && resume.currentQuestionId
          ? questionnaire.questions.findIndex((item) => item.id === resume.currentQuestionId)
          : -1
        const nextIndex = Number.isInteger(requestedStep) && requestedStep >= 0 &&
          requestedStep < questionnaire.questions.length
          ? requestedStep
          : Math.max(0, resumedIndex)
        setQuestions(questionnaire.questions)
        setAnswers(Object.fromEntries(saved.map((answer) => [answer.questionId, answer.value])))
        setQuestionIndex(nextIndex)
        setEmergencySavePending(false)
        service.setCurrentQuestion(sessionId, questionnaire.questions[nextIndex].id)
        setLoading(false)
      })
      .catch((reason: unknown) => {
        if (!active) return
        setRequestError(safeErrorNotice(reason))
        setLoading(false)
      })
    return () => {
      active = false
    }
  }, [requestedStepValue, service, sessionId])

  if (loading) {
    return <main className="patient-page patient-loading" aria-live="polite">正在恢复导诊进度…</main>
  }

  const question = questions[questionIndex]
  if (!question) {
    const notice = requestError ?? safeErrorNotice({ code: 'INVALID_RESPONSE' })
    return (
      <main className="patient-page patient-loading" role="alert">
        {notice.message}{requestIdText(notice)}
      </main>
    )
  }

  const answerArray = () => Object.entries(answers).map(([questionId, value]) => ({ questionId, value }))
  const moveToQuestion = (index: number) => {
    const nextQuestion = questions[index]
    if (!nextQuestion) return
    setQuestionIndex(index)
    service.setCurrentQuestion(sessionId, nextQuestion.id)
    navigate(`/patient/triage/${sessionId}?step=${index}`, { replace: true })
  }
  const continueAfterEmergency = async () => {
    if (emergencySavePending) {
      setSaving(true)
      setRequestError(null)
      try {
        await service.saveAnswers(sessionId, answerArray())
        setEmergencySavePending(false)
      } catch (reason) {
        setRequestError(safeErrorNotice(reason))
        return
      } finally {
        setSaving(false)
      }
    }
    setShowEmergencyPreview(false)
    setEmergencyResult(null)
    setRequestError(null)
    if (questionIndex === questions.length - 1) {
      navigate(`/patient/review/${sessionId}`)
    } else {
      moveToQuestion(questionIndex + 1)
    }
  }

  if (showEmergencyPreview) {
    return (
      <EmergencySafetyPreview
        error={requestError}
        onContinue={() => { void continueAfterEmergency() }}
        result={emergencyResult}
        saving={saving}
      />
    )
  }

  const continueFlow = async () => {
    const message = validateAnswer(question.required, answers[question.id])
    if (message) {
      setValidationError(message)
      requestAnimationFrame(() => errorRef.current?.focus())
      return
    }

    const emergencySelected = hasEmergencyAnswer(question, answers[question.id])
    if (emergencySelected) {
      setShowEmergencyPreview(true)
      setEmergencyResult(null)
    }
    setSaving(true)
    setValidationError(null)
    setRequestError(null)
    let answersSaved = false
    try {
      await service.saveAnswers(sessionId, answerArray())
      answersSaved = true
      if (emergencySelected) setEmergencySavePending(false)
      if (emergencySelected) {
        const hasIncompleteRequiredAnswer = questions.some((candidate) => {
          return validateAnswer(candidate.required, answers[candidate.id]) !== null
        })
        if (hasIncompleteRequiredAnswer) {
          const safetyResult = await service.getPatientCase(sessionId)
          if (safetyResult.urgency !== 'emergency') {
            throw { code: 'INVALID_RESPONSE' }
          }
          setEmergencyResult(safetyResult)
          return
        }
        const result = await service.submitTriage(sessionId)
        navigate(`/patient/result/${result.id}`)
        return
      }
      if (questionIndex === questions.length - 1) {
        navigate(`/patient/review/${sessionId}`)
      } else {
        moveToQuestion(questionIndex + 1)
      }
    } catch (reason) {
      if (emergencySelected && !answersSaved) setEmergencySavePending(true)
      setRequestError(safeErrorNotice(reason))
      requestAnimationFrame(() => errorRef.current?.focus())
    } finally {
      setSaving(false)
    }
  }

  const visibleError = validationError ?? requestError?.message ?? null
  return (
    <main className="patient-page patient-question-page">
      <header className="patient-brand">
        <Link to="/patient" aria-label="返回患者导诊首页">GastroMAS</Link>
        <span>患者导诊</span>
      </header>
      <div className="patient-question-shell" key={question.id}>
        <TriageProgress current={questionIndex + 1} total={questions.length} />
        <p className="patient-question-number">第 {questionIndex + 1} 题</p>
        <h1>{question.title}</h1>
        <QuestionInput
          question={question}
          value={answers[question.id]}
          onChange={(value) => {
            setAnswers((current) => ({ ...current, [question.id]: value }))
            setValidationError(null)
            setRequestError(null)
          }}
        />
        {visibleError && (
          <p className="patient-error" ref={errorRef} role="alert" tabIndex={-1}>
            {visibleError}
            {requestError ? requestIdText(requestError) : ''}
          </p>
        )}
        <div className="patient-question-actions">
          {questionIndex > 0 ? (
            <Button variant="text" onClick={() => moveToQuestion(questionIndex - 1)}>
              上一步
            </Button>
          ) : (
            <span />
          )}
          <Button disabled={saving} variant="primary" onClick={continueFlow}>
            {saving ? '正在保存…' : '继续'}
          </Button>
        </div>
      </div>
    </main>
  )
}
