import { useCallback, useEffect, useRef, useState } from 'react'

const MIME_TYPES = [
  'audio/webm;codecs=opus',
  'audio/webm',
  'audio/mp4',
  'audio/ogg;codecs=opus',
] as const

export type VoiceRecorderStatus =
  | 'idle'
  | 'requesting_permission'
  | 'recording'
  | 'ready'
  | 'error'

export interface RecordedAudio {
  audio: Blob
  durationMs: number
}

interface UseVoiceRecorderOptions {
  maxDurationMs?: number
  onRecordingComplete: (recording: RecordedAudio) => void
}

export interface VoiceRecorderController {
  status: VoiceRecorderStatus
  durationMs: number
  error: string
  supported: boolean
  start: () => Promise<void>
  stop: () => void
  cancel: () => void
  reset: () => void
}

export function useVoiceRecorder({
  maxDurationMs = 60_000,
  onRecordingComplete,
}: UseVoiceRecorderOptions): VoiceRecorderController {
  const [status, setStatus] = useState<VoiceRecorderStatus>('idle')
  const [durationMs, setDurationMs] = useState(0)
  const [error, setError] = useState('')
  const recorderRef = useRef<MediaRecorder | null>(null)
  const streamRef = useRef<MediaStream | null>(null)
  const chunksRef = useRef<Blob[]>([])
  const startedAtRef = useRef(0)
  const durationRef = useRef(0)
  const intervalRef = useRef<number | null>(null)
  const timeoutRef = useRef<number | null>(null)
  const discardRef = useRef(false)
  const requestRef = useRef(0)
  const mountedRef = useRef(true)
  const completeRef = useRef(onRecordingComplete)
  completeRef.current = onRecordingComplete

  const supported = typeof navigator !== 'undefined' &&
    Boolean(navigator.mediaDevices?.getUserMedia) &&
    typeof MediaRecorder !== 'undefined'

  const clearTimers = useCallback(() => {
    if (intervalRef.current !== null) window.clearInterval(intervalRef.current)
    if (timeoutRef.current !== null) window.clearTimeout(timeoutRef.current)
    intervalRef.current = null
    timeoutRef.current = null
  }, [])

  const releaseStream = useCallback(() => {
    streamRef.current?.getTracks().forEach((track) => track.stop())
    streamRef.current = null
  }, [])

  const stop = useCallback(() => {
    const recorder = recorderRef.current
    if (!recorder || recorder.state !== 'recording') return
    durationRef.current = Math.min(maxDurationMs, Math.max(0, Date.now() - startedAtRef.current))
    setDurationMs(durationRef.current)
    clearTimers()
    recorder.stop()
  }, [clearTimers, maxDurationMs])

  const cancel = useCallback(() => {
    requestRef.current += 1
    discardRef.current = true
    clearTimers()
    const recorder = recorderRef.current
    if (recorder?.state === 'recording') {
      recorder.stop()
    } else {
      recorderRef.current = null
      releaseStream()
    }
    if (mountedRef.current) {
      setDurationMs(0)
      setError('')
      setStatus('idle')
    }
  }, [clearTimers, releaseStream])

  const reset = useCallback(() => {
    if (recorderRef.current?.state === 'recording') return
    setDurationMs(0)
    setError('')
    setStatus('idle')
  }, [])

  const start = useCallback(async () => {
    if (!supported) {
      setError('当前浏览器不支持录音，请使用文字输入。')
      setStatus('error')
      return
    }
    if (recorderRef.current?.state === 'recording') return

    const requestId = requestRef.current + 1
    requestRef.current = requestId
    discardRef.current = false
    setError('')
    setDurationMs(0)
    setStatus('requesting_permission')

    let stream: MediaStream
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    } catch {
      if (requestId !== requestRef.current || !mountedRef.current) return
      setError('无法使用麦克风，请检查浏览器权限，或改用文字输入。')
      setStatus('error')
      return
    }

    if (requestId !== requestRef.current || !mountedRef.current) {
      stream.getTracks().forEach((track) => track.stop())
      return
    }

    try {
      const mimeType = MIME_TYPES.find((candidate) => MediaRecorder.isTypeSupported(candidate))
      const recorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined)
      streamRef.current = stream
      recorderRef.current = recorder
      chunksRef.current = []
      recorder.ondataavailable = (event) => {
        if (event.data.size > 0) chunksRef.current.push(event.data)
      }
      recorder.onerror = () => {
        discardRef.current = true
        clearTimers()
        releaseStream()
        recorderRef.current = null
        if (mountedRef.current) {
          setError('录音过程中出现问题，请重试或改用文字输入。')
          setStatus('error')
        }
      }
      recorder.onstop = () => {
        clearTimers()
        const finalDuration = durationRef.current ||
          Math.min(maxDurationMs, Math.max(0, Date.now() - startedAtRef.current))
        const audio = new Blob(chunksRef.current, {
          type: recorder.mimeType || mimeType || 'audio/webm',
        })
        chunksRef.current = []
        recorderRef.current = null
        releaseStream()
        const discarded = discardRef.current
        discardRef.current = false
        if (!mountedRef.current || discarded) return
        if (audio.size === 0) {
          setError('没有录到有效声音，请重试或改用文字输入。')
          setStatus('error')
          return
        }
        setDurationMs(finalDuration)
        setStatus('ready')
        completeRef.current({ audio, durationMs: finalDuration })
      }

      durationRef.current = 0
      startedAtRef.current = Date.now()
      recorder.start(250)
      setStatus('recording')
      intervalRef.current = window.setInterval(() => {
        const elapsed = Math.min(maxDurationMs, Date.now() - startedAtRef.current)
        durationRef.current = elapsed
        setDurationMs(elapsed)
      }, 200)
      timeoutRef.current = window.setTimeout(() => {
        if (recorder.state === 'recording') {
          durationRef.current = maxDurationMs
          recorder.stop()
        }
      }, maxDurationMs)
    } catch {
      stream.getTracks().forEach((track) => track.stop())
      recorderRef.current = null
      streamRef.current = null
      if (mountedRef.current) {
        setError('无法开始录音，请重试或改用文字输入。')
        setStatus('error')
      }
    }
  }, [clearTimers, maxDurationMs, releaseStream, supported])

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      requestRef.current += 1
      discardRef.current = true
      clearTimers()
      const recorder = recorderRef.current
      if (recorder?.state === 'recording') recorder.stop()
      recorderRef.current = null
      releaseStream()
    }
  }, [clearTimers, releaseStream])

  return { status, durationMs, error, supported, start, stop, cancel, reset }
}
