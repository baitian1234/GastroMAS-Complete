import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useVoiceRecorder } from './useVoiceRecorder'

class FakeMediaRecorder {
  static isTypeSupported() { return true }

  readonly mimeType = 'audio/webm;codecs=opus'
  state: RecordingState = 'inactive'
  ondataavailable: ((event: BlobEvent) => void) | null = null
  onerror: (() => void) | null = null
  onstop: (() => void) | null = null

  start() {
    this.state = 'recording'
  }

  stop() {
    if (this.state !== 'recording') return
    this.state = 'inactive'
    this.ondataavailable?.({
      data: new Blob(['recorded voice'], { type: this.mimeType }),
    } as BlobEvent)
    this.onstop?.()
  }
}

describe('useVoiceRecorder', () => {
  const stopTrack = vi.fn()
  const getUserMedia = vi.fn(async () => ({
    getTracks: () => [{ stop: stopTrack }],
  } as unknown as MediaStream))

  beforeEach(() => {
    stopTrack.mockClear()
    getUserMedia.mockClear()
    vi.stubGlobal('MediaRecorder', FakeMediaRecorder)
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: { getUserMedia },
    })
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: undefined,
    })
  })

  it('records an in-memory blob and releases the microphone after stopping', async () => {
    const complete = vi.fn()
    const { result } = renderHook(() => useVoiceRecorder({ onRecordingComplete: complete }))

    await act(async () => { await result.current.start() })
    expect(result.current.status).toBe('recording')
    expect(getUserMedia).toHaveBeenCalledWith({ audio: true })

    act(() => result.current.stop())

    expect(result.current.status).toBe('ready')
    expect(stopTrack).toHaveBeenCalledTimes(1)
    expect(complete).toHaveBeenCalledWith(expect.objectContaining({
      audio: expect.any(Blob),
      durationMs: expect.any(Number),
    }))
  })

  it('releases the microphone when the page unmounts during recording', async () => {
    const { result, unmount } = renderHook(() => useVoiceRecorder({
      onRecordingComplete: vi.fn(),
    }))
    await act(async () => { await result.current.start() })

    unmount()

    expect(stopTrack).toHaveBeenCalled()
  })
})
