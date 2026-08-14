import { useState } from 'react'
import type { ApiDoctorProfile } from '../../api/contracts'
import { safeErrorNotice } from '../../api/safeError'
import type { DoctorProfileUpdateInput } from '../../services/TriageService'
import { Button } from '../../ui/Button'
import { InlineNotice } from '../../ui/InlineNotice'

interface Props {
  profile: ApiDoctorProfile
  onClose: () => void
  onPassword: (currentPassword: string, newPassword: string) => Promise<void>
  onSave: (input: DoctorProfileUpdateInput) => Promise<void>
}

export function DoctorAccountSettings({ profile, onClose, onPassword, onSave }: Props) {
  const [form, setForm] = useState({
    displayName: profile.displayName, phone: profile.phone, title: profile.title,
    specialties: profile.specialties.join('、'), bio: profile.bio,
    acceptingCases: profile.acceptingCases, maxActiveCases: profile.maxActiveCases,
  })
  const [password, setPassword] = useState({ current: '', next: '', confirm: '' })
  const [saving, setSaving] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')

  const saveProfile = async () => {
    setSaving(true); setError(''); setMessage('')
    try {
      await onSave({
        ...form,
        specialties: form.specialties.split(/[、,，]/).map((item) => item.trim()).filter(Boolean),
      })
      setMessage('医生资料已保存。')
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

  return <div className="doctor-settings-backdrop" role="presentation"><section className="doctor-settings" role="dialog" aria-modal="true" aria-labelledby="doctor-settings-title">
    <header><div><p>医生账号</p><h2 id="doctor-settings-title">执业资料与安全</h2></div><button aria-label="关闭账号设置" onClick={onClose}>×</button></header>
    <div className="doctor-settings__meta"><span>用户名：{profile.username}</span><span>执业证号：{profile.licenseNumber}</span><span>科室：{departmentName(profile.departmentCode)}</span><span>审核：{profile.verificationStatus === 'approved' ? '已通过' : profile.verificationStatus === 'pending' ? '审核中' : '未通过'}</span></div>
    <div className="doctor-settings__section"><h3>可维护资料</h3><div className="doctor-settings__grid">
      <label>姓名<input value={form.displayName} onChange={(e) => setForm({ ...form, displayName: e.target.value })} /></label>
      <label>手机号<input inputMode="tel" value={form.phone} onChange={(e) => setForm({ ...form, phone: e.target.value })} /></label>
      <label>职称<input value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} /></label>
      <label>最大在诊病例数<input type="number" min="1" max="100" value={form.maxActiveCases} onChange={(e) => setForm({ ...form, maxActiveCases: Number(e.target.value) })} /></label>
      <label className="doctor-settings__wide">擅长方向<input value={form.specialties} onChange={(e) => setForm({ ...form, specialties: e.target.value })} placeholder="用顿号或逗号分隔" /></label>
      <label className="doctor-settings__wide">个人简介<textarea value={form.bio} onChange={(e) => setForm({ ...form, bio: e.target.value })} /></label>
    </div><Button variant="secondary" disabled={saving} onClick={saveProfile}>保存医生资料</Button></div>
    <div className="doctor-settings__section"><h3>修改密码</h3><div className="doctor-settings__grid">
      <label>当前密码<input type="password" autoComplete="current-password" value={password.current} onChange={(e) => setPassword({ ...password, current: e.target.value })} /></label>
      <label>新密码<input type="password" autoComplete="new-password" value={password.next} onChange={(e) => setPassword({ ...password, next: e.target.value })} /></label>
      <label>确认新密码<input type="password" autoComplete="new-password" value={password.confirm} onChange={(e) => setPassword({ ...password, confirm: e.target.value })} /></label>
    </div><Button variant="secondary" disabled={saving} onClick={savePassword}>更新密码</Button></div>
    {error && <InlineNotice tone="danger" title="保存失败"><p>{error}</p></InlineNotice>}
    {message && <p className="doctor-settings__success" role="status">{message}</p>}
  </section></div>
}

function departmentName(code: string) {
  return ({ gastroenterology: '消化内科', general_surgery: '普通外科', pediatric_surgery: '小儿外科', emergency: '急诊科', general_medicine: '全科医学' } as Record<string, string>)[code] ?? code
}
