import { useId, useRef, type ReactNode } from 'react'
import { Button } from './Button'

export interface DrawerProps {
  triggerLabel: string
  title: string
  children: ReactNode
  side?: 'left' | 'right'
}

export function Drawer({ triggerLabel, title, children, side = 'right' }: DrawerProps) {
  const titleId = useId()
  const dialogRef = useRef<HTMLDialogElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)

  const open = () => dialogRef.current?.showModal()
  const close = () => dialogRef.current?.close()

  return (
    <>
      <Button ref={triggerRef} variant="text" onClick={open}>
        {triggerLabel}
      </Button>
      <dialog
        aria-labelledby={titleId}
        className={`drawer drawer--${side}`}
        onClose={() => triggerRef.current?.focus()}
        ref={dialogRef}
      >
        <header className="drawer__header">
          <h2 id={titleId}>{title}</h2>
          <Button aria-label={`关闭${title}`} variant="text" onClick={close}>
            关闭
          </Button>
        </header>
        <div className="drawer__content">{children}</div>
      </dialog>
    </>
  )
}
