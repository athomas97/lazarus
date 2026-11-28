import { getStats } from '../../mock/demoData.js'

export default function Dashboard({ j, m }) {
  return (
    <section className="lz-card lz-section lz-section-roomy">
      <h2 className="lz-h2">Today, automatically</h2>
      <div className="lz-stats">
        {getStats(j, m).map((s) => (
          <div key={s.label} className="lz-stat">
            <div className="lz-muted lz-small">{s.label}</div>
            <div className="lz-stat-value">{s.value}</div>
            <div className="lz-muted lz-xsmall">{s.note}</div>
          </div>
        ))}
      </div>
      <div className="lz-muted lz-small">Numbers update as the demo runs. Nobody built this report by hand.</div>
    </section>
  )
}
