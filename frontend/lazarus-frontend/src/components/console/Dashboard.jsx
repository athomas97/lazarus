export default function Dashboard({ stats }) {
  return (
    <section className="lz-card lz-section lz-section-roomy">
      <h2 className="lz-h2">Today, automatically</h2>
      <div className="lz-stats">
        {stats.map((s) => (
          <div key={s.label} className="lz-stat">
            <div className="lz-muted lz-small">{s.label}</div>
            <div className="lz-stat-value">{s.value}</div>
            {s.note && <div className="lz-muted lz-xsmall">{s.note}</div>}
          </div>
        ))}
      </div>
    </section>
  )
}
