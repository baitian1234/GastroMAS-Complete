import { useId, useRef, useState, type ReactNode } from 'react'
import { Button } from './Button'

export interface DialogProps {
  triggerLabel: string
  title: string
  children: ReactNode
  confirmLabel?: string
  onConfirm?: () => void | Promise<void>
}

export function Dialog({
  triggerLabel,
  title,
  children,
  confirmLabel = '确认',
  onConfirm,
}: DialogProps) {
  const titleId = useId()
  const dialogRef = useRef<HTMLDialogElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const [busy, setBusy] = useState(false)

  const close = () => dialogRef.current?.close()
  const confirm = async () => {
    setBusy(true)
    try {
      await onConfirm?.()
      close()
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <Button ref={triggerRef} variant="text" onClick={() => dialogRef.current?.showModal()}>
        {triggerLabel}
      </Button>
      <dialog
        aria-labelledby={titleId}
        className="dialog"
        onClose={() => triggerRef.current?.focus()}
        ref={dialogRef}
      >
        <h2 id={titleId}>{title}</h2>
        <div className="dialog__content">{children}</div>
        <div className="dialog__actions">
          <Button variant="text" onClick={close}>
            取消
          </Button>
          <Button disabled={busy} variant="primary" onClick={confirm}>
            {busy ? '处理中…' : confirmLabel}
          </Button>
        </div>
      </dialog>
    </>
  )
}
