import { useId, useRef, useState } from 'react'
import { safeErrorNotice } from '../../api/safeError'
import { Button } from '../../ui/Button'

export function FeedbackDialog({ onSubmit }: { onSubmit: (message: string) => Promise<unknown> }) {
  const titleId = useId()
  const inputId = useId()
  const dialogRef = useRef<HTMLDialogElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [submitted, setSubmitted] = useState(false)
  const [busy, setBusy] = useState(false)

  const close = () => dialogRef.current?.close()
  const submit = async () => {
    const cleaned = message.trim()
    if (!cleaned) {
      setError('请填写需要反馈的具体问题')
      return
    }
    setBusy(true)
    try {
      await onSubmit(cleaned)
      setSubmitted(true)
      setMessage('')
      setError('')
      close()
    } catch (reason) {
      const notice = safeErrorNotice(reason)
      setSubmitted(false)
      setError(`提交失败。${notice.message}${notice.requestId ? `（请求编号：${notice.requestId}）` : ''}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <Button ref={triggerRef} variant="text" onClick={() => { setSubmitted(false); dialogRef.current?.showModal() }}>反馈问题</Button>
      <dialog
        aria-labelledby={titleId}
        className="dialog feedback-dialog"
        onClose={() => triggerRef.current?.focus()}
        ref={dialogRef}
      >
        <h2 id={titleId}>反馈导诊问题</h2>
        <p>请说明哪条信息不准确、不完整或容易误导，用于后续优化。</p>
        <label htmlFor={inputId}>反馈内容</label>
        <textarea id={inputId} rows={5} value={message} onChange={(event) => setMessage(event.target.value)} />
        {error && <p className="field-error" role="alert">{error}</p>}
        <div className="dialog__actions">
          <Button variant="text" onClick={close}>取消</Button>
          <Button disabled={busy} variant="primary" onClick={submit}>{busy ? '正在提交…' : '提交反馈'}</Button>
        </div>
      </dialog>
      <span className="feedback-status" aria-live="polite">{submitted ? '反馈已记录' : ''}</span>
    </>
  )
}
