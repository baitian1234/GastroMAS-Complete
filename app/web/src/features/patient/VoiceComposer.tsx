import type { PatientIntakeSource } from '../../services/TriageService'
import { Button } from '../../ui/Button'
import type { VoiceRecorderController } from './useVoiceRecorder'

interface VoiceComposerProps {
  value: string
  source: PatientIntakeSource
  recorder: VoiceRecorderController
  transcribing: boolean
  saving: boolean
  onChange: (value: string) => void
  onSourceChange: (source: PatientIntakeSource) => void
  onSend: () => void
}

export function VoiceComposer({
  value,
  source,
  recorder,
  transcribing,
  saving,
  onChange,
  onSourceChange,
  onSend,
}: VoiceComposerProps) {
  const busy = transcribing || saving || recorder.status === 'requesting_permission'
  const recording = recorder.status === 'recording'

  return (
    <section className="voice-composer" aria-label="主诉输入">
      <div className="voice-composer__modes" role="group" aria-label="选择输入方式">
        <button
          aria-pressed={source === 'text'}
          className={source === 'text' ? 'is-active' : ''}
          disabled={saving}
          onClick={() => {
            if (recording || recorder.status === 'requesting_permission') recorder.cancel()
            onSourceChange('text')
          }}
          type="button"
        >
          文字输入
        </button>
        <button
          aria-pressed={source === 'voice'}
          className={source === 'voice' ? 'is-active' : ''}
          disabled={saving}
          onClick={() => onSourceChange('voice')}
          type="button"
        >
          语音输入
        </button>
      </div>

      {source === 'voice' && (
        <div className="voice-recorder">
          <button
            aria-label={recording ? '停止录音' : '开始录音'}
            aria-pressed={recording}
            className={`voice-recorder__button${recording ? ' is-recording' : ''}`}
            disabled={(busy && !recording) || !recorder.supported}
            onClick={() => {
              if (recording) recorder.stop()
              else void recorder.start()
            }}
            type="button"
          >
            <span aria-hidden="true">{recording ? '■' : '●'}</span>
            {recording ? '停止录音' : '点击录音'}
          </button>
          <p className="voice-recorder__status" aria-live="polite">
            {voiceStatusText(recorder, transcribing)}
          </p>
          {(recording || recorder.status === 'requesting_permission') && (
            <button className="voice-recorder__cancel" onClick={recorder.cancel} type="button">
              取消
            </button>
          )}
        </div>
      )}

      {recorder.error && source === 'voice' && (
        <p className="patient-error" role="alert">{recorder.error}</p>
      )}

      <label className="voice-composer__field">
        <span>{source === 'voice' ? '转写文字（可修改）' : '主诉症状'}</span>
        <textarea
          aria-label="主诉文字"
          disabled={saving}
          maxLength={500}
          onChange={(event) => onChange(event.target.value)}
          placeholder="例如：我从昨晚开始右下腹疼痛，还有一点恶心"
          rows={4}
          value={value}
        />
      </label>
      {value.length > 500 && (
        <p className="patient-error" role="alert">转写文字超过 500 字，请精简后再发送。</p>
      )}

      <div className="voice-composer__footer">
        <span className={value.length > 500 ? 'is-over-limit' : ''}>{value.length}/500</span>
        <Button
          disabled={busy || recording || !value.trim() || value.length > 500}
          variant="primary"
          onClick={onSend}
        >
          {saving ? '正在保存…' : '发送主诉'}
        </Button>
      </div>
    </section>
  )
}

function voiceStatusText(
  recorder: VoiceRecorderController,
  transcribing: boolean,
): string {
  if (transcribing) return '正在将语音转换为文字…'
  if (recorder.status === 'requesting_permission') return '正在请求麦克风权限…'
  if (recorder.status === 'recording') {
    return `正在录音 ${formatDuration(recorder.durationMs)}，最多 01:00`
  }
  if (!recorder.supported) return '当前浏览器不支持录音，仍可直接输入文字。'
  if (recorder.status === 'ready') return '本段转写已追加，可继续录音补充；确认后点击发送。'
  return '录音不会被长期保存，最长 60 秒。'
}

function formatDuration(durationMs: number): string {
  const totalSeconds = Math.max(0, Math.floor(durationMs / 1_000))
  const minutes = Math.floor(totalSeconds / 60).toString().padStart(2, '0')
  const seconds = (totalSeconds % 60).toString().padStart(2, '0')
  return `${minutes}:${seconds}`
}
