export function appendVoiceTranscript(current: string, transcript: string): string {
  const next = transcript.trim()
  if (!next) return current
  if (!current.trim()) return next
  const hasBoundary = /[\s，。！？；：、,.!?;:]$/u.test(current) ||
    /^[，。！？；：、,.!?;:]/u.test(next)
  return `${current}${hasBoundary ? '' : '，'}${next}`
}
