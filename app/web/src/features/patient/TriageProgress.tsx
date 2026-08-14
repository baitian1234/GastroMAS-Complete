export function TriageProgress({ current, total }: { current: number; total: number }) {
  const percentage = Math.round((current / total) * 100)
  return (
    <div className="triage-progress" aria-label={`导诊进度 ${current} / ${total}`}>
      <div className="triage-progress__meta">
        <span>导诊进度</span>
        <span>{current} / {total}</span>
      </div>
      <div className="triage-progress__track" aria-hidden="true">
        <span style={{ width: `${percentage}%` }} />
      </div>
    </div>
  )
}
