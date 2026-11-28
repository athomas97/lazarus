export default function AgentActivity({ log }) {
  return (
    <aside className="lz-card lz-activity" aria-label="Agent activity">
      <div className="lz-activity-head">
        <h2 className="lz-h4">Agent activity</h2>
        <span className="lz-muted lz-xsmall">{log.length} steps</span>
      </div>

      {log.length === 0 && (
        <div className="lz-muted lz-small lz-lh">Agents are idle. Click Revive on Jake, or ask Lazarus about Maria's part.</div>
      )}

      <ol className="lz-log" aria-live="polite">
        {log.map((e) => (
          <li key={e.id} className="lz-log-item">
            <span className="lz-dot lz-dot-sm" style={{ background: e.color }} aria-hidden="true" />
            <div className="lz-log-body">
              <div className="lz-log-agent" style={{ color: e.color }}>
                {e.agent}
              </div>
              <div className="lz-log-msg">{e.msg}</div>
            </div>
          </li>
        ))}
      </ol>
    </aside>
  )
}
