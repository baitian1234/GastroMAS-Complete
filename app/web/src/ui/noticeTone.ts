export type NoticeTone = 'info' | 'warning' | 'danger' | 'success'

export function noticeToneForUrgency(urgency: 'routine' | 'priority' | 'emergency'): NoticeTone {
  if (urgency === 'emergency') return 'danger'
  if (urgency === 'priority') return 'warning'
  return 'info'
}
