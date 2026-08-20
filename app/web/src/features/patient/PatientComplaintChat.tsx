import { useCallback, useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { safeErrorNotice, type SafeErrorNotice } from '../../api/safeError'
import { useTriageService } from '../../app/serviceContext'
import type { PatientIntakeSource } from '../../services/TriageService'
import { InlineNotice } from '../../ui/InlineNotice'
import { appendVoiceTranscript } from './appendVoiceTranscript'
import { VoiceComposer } from './VoiceComposer'
import { useVoiceRecorder, type RecordedAudio } from './useVoiceRecorder'

export function PatientComplaintChat() {
  const { caseId = '' } = useParams()
  const service = useTriageService()
  const navigate = useNavigate()
  const [text, setText] = useState('')
  const [source, setSource] = useState<PatientIntakeSource>('voice')
  const [transcriptionId, setTranscriptionId] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [transcribing, setTranscribing] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<SafeErrorNotice | null>(null)

  useEffect(() => {
    let active = true
    const load = async () => {
      if (!service.getPatientMedicalRecord) {
        if (active) {
          setError(safeErrorNotice({ code: 'INVALID_RESPONSE' }))
          setLoading(false)
        }
        return
      }
      try {
        const record = await service.getPatientMedicalRecord(caseId)
        if (!active) return
        setText(record.chiefComplaint)
        if (record.chiefComplaint) setSource('text')
      } catch (reason) {
        if (!active) return
        const notice = safeErrorNotice(reason)
        if (!['INVALID_STATE_TRANSITION', 'RESOURCE_NOT_FOUND'].includes(notice.code)) {
          setError(notice)
        }
      } finally {
        if (active) setLoading(false)
      }
    }
    void load()
    return () => { active = false }
  }, [caseId, service])

  const transcribe = useCallback(async ({ audio, durationMs }: RecordedAudio) => {
    if (!service.transcribePatientSpeech) {
      setError(safeErrorNotice({ code: 'INVALID_RESPONSE' }))
      return
    }
    setTranscribing(true)
    setError(null)
    try {
      const result = await service.transcribePatientSpeech(caseId, {
        audio,
        durationMs,
        language: 'zh-CN',
      })
      setText((current) => appendVoiceTranscript(current, result.text))
      setTranscriptionId(result.transcriptionId)
      setSource('voice')
    } catch (reason) {
      setError(safeErrorNotice(reason))
    } finally {
      setTranscribing(false)
    }
  }, [caseId, service])

  const recorder = useVoiceRecorder({ onRecordingComplete: (recording) => void transcribe(recording) })

  const save = async () => {
    const chiefComplaint = text.trim()
    if (!chiefComplaint) {
      setError({
        code: 'VALIDATION_ERROR',
        message: '请先输入或录制您的主诉症状。',
        requestId: '',
        retryable: false,
      })
      return
    }
    if (chiefComplaint.length > 500) {
      setError({
        code: 'VALIDATION_ERROR',
        message: '主诉症状最多 500 字，请精简后再发送。',
        requestId: '',
        retryable: false,
      })
      return
    }
    if (!service.savePatientIntake || !service.assessCriticalCase) {
      setError(safeErrorNotice({ code: 'INVALID_RESPONSE' }))
      return
    }
    setSaving(true)
    setError(null)
    const confirmedSource: PatientIntakeSource = source === 'voice' && transcriptionId
      ? 'voice'
      : 'text'
    try {
      const record = await service.savePatientIntake(caseId, {
        chiefComplaint,
        source: confirmedSource,
        ...(confirmedSource === 'voice' ? { transcriptionId } : {}),
      })
      const assessment = await service.assessCriticalCase(record.caseId)
      navigate(assessment.sufficient
        ? `/patient/cases/${record.caseId}/record`
        : `/patient/cases/${record.caseId}/clarify`)
    } catch (reason) {
      setError(safeErrorNotice(reason))
    } finally {
      setSaving(false)
    }
  }

  return (
    <main className="patient-page patient-complaint-page">
      <header className="patient-brand">
        <Link to="/patient" aria-label="返回患者首页">GastroMAS</Link>
        <span>患者主诉</span>
      </header>
      <section className="patient-chat-shell">
        <div className="patient-chat__heading">
          <p className="patient-kicker">新建电子病例</p>
          <h1>请说说您的不舒服</h1>
          <p>您可以录一段语音，也可以直接打字。语音转成文字后，还能修改再发送。</p>
        </div>

        <div className="patient-chat" aria-label="主诉对话">
          <div className="chat-message chat-message--system">
            <span>病例助手</span>
            <p>您好，请说说您现在哪里不舒服，以及大概从什么时候开始。</p>
          </div>
        </div>

        {loading ? (
          <p className="patient-chat__loading" aria-live="polite">正在恢复病例草稿…</p>
        ) : (
          <VoiceComposer
            onChange={(value) => {
              setText(value)
              setError(null)
            }}
            onSend={() => void save()}
            onSourceChange={(nextSource) => {
              setSource(nextSource)
              if (nextSource === 'text') setTranscriptionId(null)
              setError(null)
            }}
            recorder={recorder}
            saving={saving}
            source={source}
            transcribing={transcribing}
            value={text}
          />
        )}

        {error && (
          <InlineNotice tone="danger" title={error.code === 'PROFILE_INCOMPLETE' ? '请先完善个人资料' : '暂时无法完成当前操作'}>
            <p>{error.message}</p>
            {error.requestId && <p>请求编号：{error.requestId}</p>}
            {error.code === 'PROFILE_INCOMPLETE' && <Link to="/patient">返回患者首页完善资料</Link>}
          </InlineNotice>
        )}
        <p className="patient-footnote">主诉将保存为病例草稿，不会在此步骤自动生成诊断或替代医生判断。</p>
      </section>
    </main>
  )
}
