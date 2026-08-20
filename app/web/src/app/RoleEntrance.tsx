import { Link } from 'react-router-dom'

export function RoleEntrance() {
  return (
    <main className="role-entrance">
      <p className="eyebrow">GastroMAS · 消化健康病例助手</p>
      <h1>让就医，从被理解开始</h1>
      <p className="role-intro">
        患者可以用语音或文字生成电子病例，医生可以查看整理后的接诊稿。
      </p>
      <div className="role-actions" aria-label="选择使用身份">
        <Link className="role-link role-link--primary" to="/patient">
          我是患者
        </Link>
        <Link className="role-link" to="/doctor">
          我是医生
        </Link>
      </div>
    </main>
  )
}
