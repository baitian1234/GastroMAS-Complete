import { useState } from 'react'
import { Link } from 'react-router-dom'
import { safeErrorNotice, type SafeErrorNotice } from '../../api/safeError'
import { Button } from '../../ui/Button'

export function DoctorLogin({ onLogin }: { onLogin: (accessCode: string) => Promise<void> }) {
  const [accessCode, setAccessCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<SafeErrorNotice | null>(null)

  const submit = async () => {
    if (!accessCode.trim()) {
      setError({ code: 'VALIDATION_ERROR', message: '请输入医生访问码。', requestId: '', retryable: false })
      return
    }
    setBusy(true)
    setError(null)
    try {
      await onLogin(accessCode)
      setAccessCode('')
    } catch (reason) {
      setError(safeErrorNotice(reason))
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="doctor-app">
      <header className="doctor-appbar">
        <Link className="doctor-brand" to="/"><span aria-hidden="true">十</span><strong>GastroMAS<small>消化诊疗工作台</small></strong></Link>
      </header>
      <section className="doctor-login">
        <p className="eyebrow">医生身份验证</p>
        <h1>进入消化诊疗工作台</h1>
        <label htmlFor="doctor-access-code">医生访问码</label>
        <input
          autoComplete="current-password"
          id="doctor-access-code"
          onChange={(event) => { setAccessCode(event.target.value); setError(null) }}
          type="password"
          value={accessCode}
        />
        {error && (
          <p className="field-error" role="alert">
            {error.message}{error.requestId ? `（请求编号：${error.requestId}）` : ''}
          </p>
        )}
        <Button disabled={busy} variant="primary" onClick={submit}>
          {busy ? '正在验证…' : '进入工作台'}
        </Button>
      </section>
    </main>
  )
}
