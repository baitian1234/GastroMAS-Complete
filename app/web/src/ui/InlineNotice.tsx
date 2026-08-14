import type { ReactNode } from 'react'
import type { NoticeTone } from './noticeTone'

export type { NoticeTone } from './noticeTone'

const icons: Record<NoticeTone, string> = {
  info: 'i',
  warning: '!',
  danger: '!',
  success: '✓',
}

export function InlineNotice({
  tone,
  title,
  children,
}: {
  tone: NoticeTone
  title: string
  children: ReactNode
}) {
  const urgent = tone === 'warning' || tone === 'danger'
  return (
    <section className={`inline-notice inline-notice--${tone}`} role={urgent ? 'alert' : 'status'}>
      <span aria-hidden="true" className="inline-notice__icon">
        {icons[tone]}
      </span>
      <div>
        <strong>{title}</strong>
        <div className="inline-notice__body">{children}</div>
      </div>
    </section>
  )
}
