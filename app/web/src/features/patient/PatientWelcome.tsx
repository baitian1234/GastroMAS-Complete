import { useCallback, useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import type { ApiPatientProfile } from '../../api/contracts'
import { safeErrorNotice, type SafeErrorNotice } from '../../api/safeError'
import { useTriageService } from '../../app/serviceContext'
import { Button } from '../../ui/Button'
import { InlineNotice } from '../../ui/InlineNotice'
import { PatientAccountSettings } from './PatientAccountSettings'

export function PatientWelcome() {
  const service = useTriageService()
  const navigate = useNavigate()
  const [starting, setStarting] = useState(false)
  const [error, setError] = useState<SafeErrorNotice | null>(null)
  const [checking, setChecking] = useState(Boolean(service.getPatientProfile))
  const [authenticated, setAuthenticated] = useState(!service.getPatientProfile)
  const [profile, setProfile] = useState<ApiPatientProfile | null>(null)
  const [showSettings, setShowSettings] = useState(false)
  const [history, setHistory] = useState<Array<{ id: string; status: string; updatedAt: string }>>([])
  const [mode, setMode] = useState<'login' | 'register'>('login')
  const [form, setForm] = useState({
    username: '', password: '', displayName: '', phone: '', birthDate: '', sex: '未知' as '男' | '女' | '未知',
  })

  const loadAccount = useCallback(async () => {
    if (!service.getPatientProfile) return
    try {
      const profile = await service.getPatientProfile()
      setProfile(profile)
      setAuthenticated(true)
      setHistory(await service.listPatientCases?.() ?? [])
    } catch {
      setAuthenticated(false)
    } finally {
      setChecking(false)
    }
  }, [service])

  useEffect(() => { void loadAccount() }, [loadAccount])

  const start = async () => {
    setStarting(true)
    setError(null)
    try {
      const sessionId = service.createOwnedSession
        ? await service.createOwnedSession()
        : await service.createSession()
      navigate(`/patient/triage/${sessionId}`)
    } catch (reason) {
      setError(safeErrorNotice(reason))
    } finally {
      setStarting(false)
    }
  }

  const submitAccount = async () => {
    if (!form.username.trim() || !form.password) {
      setError({ code: 'VALIDATION_ERROR', message: '请输入用户名和密码。', requestId: '', retryable: false })
      return
    }
    setStarting(true)
    setError(null)
    try {
      if (mode === 'register') {
        if (!service.registerPatient) throw new Error('暂不支持注册')
        await service.registerPatient({
          username: form.username, password: form.password,
          displayName: form.displayName, phone: form.phone,
          ...(form.birthDate ? { birthDate: form.birthDate } : {}), sex: form.sex,
        })
      } else {
        if (!service.loginPatient) throw new Error('暂不支持登录')
        await service.loginPatient(form.username, form.password)
      }
      await loadAccount()
    } catch (reason) {
      setError(safeErrorNotice(reason))
    } finally {
      setStarting(false)
    }
  }

  const logout = async () => {
    setStarting(true)
    try {
      await service.logoutPatient()
      setProfile(null); setHistory([]); setAuthenticated(false); setShowSettings(false)
    } catch (reason) { setError(safeErrorNotice(reason)) }
    finally { setStarting(false) }
  }

  if (checking) {
    return <main className="patient-page"><section className="patient-account-card">正在恢复患者账号…</section></main>
  }

  if (!authenticated) {
    return (
      <main className="patient-page patient-welcome">
        <header className="patient-brand"><Link to="/">GastroMAS</Link><span>患者导诊</span></header>
        <section className="patient-account-card">
          <p className="patient-kicker">患者账号</p>
          <h1>{mode === 'login' ? '继续你的导诊与就诊记录' : '建立个人导诊档案'}</h1>
          <div className="account-switch" role="tablist">
            <button className={mode === 'login' ? 'is-active' : ''} onClick={() => setMode('login')}>登录</button>
            <button className={mode === 'register' ? 'is-active' : ''} onClick={() => setMode('register')}>注册</button>
          </div>
          <label>用户名<input autoComplete="username" value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} /></label>
          <label>密码<input autoComplete={mode === 'login' ? 'current-password' : 'new-password'} type="password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} /></label>
          {mode === 'register' && <>
            <label>姓名<input value={form.displayName} onChange={(e) => setForm({ ...form, displayName: e.target.value })} /></label>
            <label>手机号<input inputMode="tel" value={form.phone} onChange={(e) => setForm({ ...form, phone: e.target.value })} /></label>
            <div className="account-row">
              <label>出生日期<input type="date" value={form.birthDate} onChange={(e) => setForm({ ...form, birthDate: e.target.value })} /></label>
              <label>性别<select value={form.sex} onChange={(e) => setForm({ ...form, sex: e.target.value as typeof form.sex })}><option>未知</option><option>女</option><option>男</option></select></label>
            </div>
          </>}
          {error && <InlineNotice tone="danger" title="暂时无法继续"><p>{error.message}</p></InlineNotice>}
          <Button disabled={starting} variant="primary" onClick={submitAccount}>{starting ? '请稍候…' : mode === 'login' ? '登录患者端' : '注册并进入'}</Button>
          <p className="patient-footnote">账号只用于保存你的导诊进度与就诊记录。</p>
        </section>
      </main>
    )
  }

  return (
    <main className="patient-page patient-welcome">
      <header className="patient-brand">
        <Link to="/" aria-label="返回角色选择">GastroMAS</Link>
        <div className="patient-account-actions"><span>患者导诊</span>{profile && <><button onClick={() => setShowSettings(true)}>个人资料</button><button onClick={logout}>退出</button></>}</div>
      </header>
      <section className="patient-welcome__body">
        <p className="patient-kicker">{profile ? `${profile.displayName}，欢迎回来` : '大约 3–5 分钟'}</p>
        <h1>先说说，现在最不舒服的是什么</h1>
        <p className="patient-lead">
          我们会一次只问一个问题，帮你整理就诊所需的关键信息。
        </p>
        {error && (
          <InlineNotice tone="danger" title="暂时无法开始导诊">
            <p>{error.message}</p>
            {error.requestId && <p>请求编号：{error.requestId}</p>}
          </InlineNotice>
        )}
        <Button disabled={starting} variant="primary" onClick={start}>
          {starting ? '正在准备导诊…' : '开始导诊'}
        </Button>
        {history.length > 0 && <section className="patient-history" aria-label="历史导诊">
          <h2>最近导诊</h2>
          {history.slice(0, 3).map((item) => <button key={item.id} onClick={() => navigate(`/patient/result/${item.id}`)}>
            <span>{item.status === 'completed' ? '已完成接诊' : item.status === 'waiting' ? '等待医生接诊' : '导诊处理中'}</span>
            <time>{new Date(item.updatedAt).toLocaleDateString('zh-CN')}</time>
          </button>)}
        </section>}
        <p className="patient-footnote">
          导诊只用于就医辅助，不能代替医生诊断。
        </p>
      </section>
      {showSettings && profile && service.updatePatientProfile && service.changePatientPassword && <PatientAccountSettings
        profile={profile}
        onClose={() => setShowSettings(false)}
        onSave={async (input) => { const updated = await service.updatePatientProfile!(input); setProfile(updated) }}
        onPassword={(currentPassword, newPassword) => service.changePatientPassword!(currentPassword, newPassword)}
      />}
    </main>
  )
}
