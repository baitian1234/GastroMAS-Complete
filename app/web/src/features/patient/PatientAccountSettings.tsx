import { useState } from 'react'
import type { ApiPatientProfile } from '../../api/contracts'
import { safeErrorNotice } from '../../api/safeError'
import type { PatientProfileUpdateInput } from '../../services/TriageService'
import { Button } from '../../ui/Button'
import { InlineNotice } from '../../ui/InlineNotice'

interface Props {
  profile: ApiPatientProfile
  onClose: () => void
  onPassword: (currentPassword: string, newPassword: string) => Promise<void>
  onSave: (input: PatientProfileUpdateInput) => Promise<void>
}

export function PatientAccountSettings({ profile, onClose, onPassword, onSave }: Props) {
  const [form, setForm] = useState({
    displayName: profile.displayName,
    phone: profile.phone,
    birthDate: profile.birthDate ?? '',
    sex: profile.sex,
    emergencyContactName: profile.emergencyContactName ?? '',
    emergencyContactPhone: profile.emergencyContactPhone ?? '',
  })
  const [password, setPassword] = useState({ current: '', next: '', confirm: '' })
  const [saving, setSaving] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')

  const saveProfile = async () => {
    setSaving(true); setError(''); setMessage('')
    try {
      await onSave({
        displayName: form.displayName,
        phone: form.phone,
        ...(form.birthDate ? { birthDate: form.birthDate } : {}),
        sex: form.sex,
        ...(form.emergencyContactName ? { emergencyContactName: form.emergencyContactName } : {}),
        ...(form.emergencyContactPhone ? { emergencyContactPhone: form.emergencyContactPhone } : {}),
      })
      setMessage('个人资料已保存。')
    } catch (reason) { setError(safeErrorNotice(reason).message) }
    finally { setSaving(false) }
  }

  const savePassword = async () => {
    if (!password.current || !password.next || password.next !== password.confirm) {
      setError(password.next !== password.confirm ? '两次输入的新密码不一致。' : '请完整填写密码。')
      return
    }
    setSaving(true); setError(''); setMessage('')
    try {
      await onPassword(password.current, password.next)
      setPassword({ current: '', next: '', confirm: '' })
      setMessage('密码已更新。')
    } catch (reason) { setError(safeErrorNotice(reason).message) }
    finally { setSaving(false) }
  }

  return <div className="account-settings-backdrop" role="presentation">
    <section className="account-settings" role="dialog" aria-modal="true" aria-labelledby="patient-settings-title">
      <header><div><p>患者账号</p><h2 id="patient-settings-title">个人资料与安全</h2></div><button aria-label="关闭账号设置" onClick={onClose}>×</button></header>
      <div className="account-settings__section">
        <h3>基本资料</h3>
        <p className="account-settings__readonly">用户名：{profile.username}</p>
        <div className="account-settings__grid">
          <label>姓名<input value={form.displayName} onChange={(e) => setForm({ ...form, displayName: e.target.value })} /></label>
          <label>手机号<input inputMode="tel" value={form.phone} onChange={(e) => setForm({ ...form, phone: e.target.value })} /></label>
          <label>出生日期<input type="date" value={form.birthDate} onChange={(e) => setForm({ ...form, birthDate: e.target.value })} /></label>
          <label>性别<select value={form.sex} onChange={(e) => setForm({ ...form, sex: e.target.value as typeof form.sex })}><option>未知</option><option>女</option><option>男</option></select></label>
          <label>紧急联系人<input value={form.emergencyContactName} onChange={(e) => setForm({ ...form, emergencyContactName: e.target.value })} /></label>
          <label>紧急联系人电话<input inputMode="tel" value={form.emergencyContactPhone} onChange={(e) => setForm({ ...form, emergencyContactPhone: e.target.value })} /></label>
        </div>
        <Button variant="secondary" disabled={saving} onClick={saveProfile}>保存个人资料</Button>
      </div>
      <div className="account-settings__section">
        <h3>修改密码</h3>
        <div className="account-settings__grid">
          <label>当前密码<input type="password" autoComplete="current-password" value={password.current} onChange={(e) => setPassword({ ...password, current: e.target.value })} /></label>
          <label>新密码<input type="password" autoComplete="new-password" value={password.next} onChange={(e) => setPassword({ ...password, next: e.target.value })} /></label>
          <label>确认新密码<input type="password" autoComplete="new-password" value={password.confirm} onChange={(e) => setPassword({ ...password, confirm: e.target.value })} /></label>
        </div>
        <Button variant="secondary" disabled={saving} onClick={savePassword}>更新密码</Button>
      </div>
      {error && <InlineNotice tone="danger" title="保存失败"><p>{error}</p></InlineNotice>}
      {message && <p className="account-settings__success" role="status">{message}</p>}
    </section>
  </div>
}
