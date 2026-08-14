import { useState } from 'react'
import { Link } from 'react-router-dom'
import type { DoctorRegistrationInput } from '../../services/TriageService'
import { safeErrorNotice, type SafeErrorNotice } from '../../api/safeError'
import { Button } from '../../ui/Button'

export function DoctorAccountAccess({
  onLogin,
  onRegister,
}: {
  onLogin: (username: string, password: string) => Promise<void>
  onRegister: (input: DoctorRegistrationInput) => Promise<void>
}) {
  const [mode, setMode] = useState<'login' | 'register'>('login')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<SafeErrorNotice | null>(null)
  const [form, setForm] = useState({
    username: '', password: '', displayName: '', phone: '', licenseNumber: '',
    departmentCode: 'gastroenterology' as DoctorRegistrationInput['departmentCode'],
    title: '', specialties: '', bio: '', registrationCode: '',
  })

  const submit = async () => {
    setBusy(true)
    setError(null)
    try {
      if (mode === 'login') {
        await onLogin(form.username, form.password)
      } else {
        await onRegister({
          username: form.username, password: form.password,
          displayName: form.displayName, phone: form.phone,
          licenseNumber: form.licenseNumber, departmentCode: form.departmentCode,
          title: form.title,
          specialties: form.specialties.split(/[，,]/).map((item) => item.trim()).filter(Boolean),
          bio: form.bio, registrationCode: form.registrationCode,
        })
      }
    } catch (reason) {
      setError(safeErrorNotice(reason))
    } finally {
      setBusy(false)
    }
  }

  const field = (key: keyof typeof form, value: string) => setForm({ ...form, [key]: value })

  return <main className="doctor-app">
    <header className="doctor-appbar"><Link className="doctor-brand" to="/"><span aria-hidden="true">十</span><strong>GastroMAS<small>消化诊疗工作台</small></strong></Link></header>
    <section className="doctor-account-access">
      <p className="eyebrow">医生账号</p>
      <h1>{mode === 'login' ? '进入你的接诊工作台' : '登记医生执业信息'}</h1>
      <div className="doctor-account-tabs"><button className={mode === 'login' ? 'is-active' : ''} onClick={() => setMode('login')}>登录</button><button className={mode === 'register' ? 'is-active' : ''} onClick={() => setMode('register')}>注册</button></div>
      <div className="doctor-account-fields">
        <label>用户名<input autoComplete="username" value={form.username} onChange={(e) => field('username', e.target.value)} /></label>
        <label>密码<input autoComplete={mode === 'login' ? 'current-password' : 'new-password'} type="password" value={form.password} onChange={(e) => field('password', e.target.value)} /></label>
        {mode === 'register' && <>
          <label>姓名<input value={form.displayName} onChange={(e) => field('displayName', e.target.value)} /></label>
          <label>手机号<input inputMode="tel" value={form.phone} onChange={(e) => field('phone', e.target.value)} /></label>
          <label>执业证号<input value={form.licenseNumber} onChange={(e) => field('licenseNumber', e.target.value)} /></label>
          <label>科室<select value={form.departmentCode} onChange={(e) => field('departmentCode', e.target.value)}><option value="gastroenterology">消化内科</option><option value="general_surgery">普通外科</option><option value="pediatric_surgery">小儿外科</option><option value="emergency">急诊科</option><option value="general_medicine">全科医学</option></select></label>
          <label>职称<input value={form.title} onChange={(e) => field('title', e.target.value)} /></label>
          <label>专业方向<input placeholder="用逗号分隔，如：腹痛，消化道出血" value={form.specialties} onChange={(e) => field('specialties', e.target.value)} /></label>
          <label className="is-wide">专业简介<textarea value={form.bio} onChange={(e) => field('bio', e.target.value)} /></label>
          <label className="is-wide">医院注册码<input type="password" value={form.registrationCode} onChange={(e) => field('registrationCode', e.target.value)} /></label>
        </>}
      </div>
      {error && <p className="field-error" role="alert">{error.message}{error.requestId ? `（请求编号：${error.requestId}）` : ''}</p>}
      <Button disabled={busy} variant="primary" onClick={submit}>{busy ? '正在处理…' : mode === 'login' ? '进入工作台' : '提交注册'}</Button>
      {mode === 'register' && <p className="doctor-account-note">注册资料将进入医院审核；审核通过后才能接收新病例。</p>}
    </section>
  </main>
}
