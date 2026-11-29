import { JAKE_COPY, getLeads } from '../../mock/demoData.js'

export default function LeadPulse({ j, onRevive, onApprove }) {
  return (
    <>
      <section className="lz-card lz-section">
        <div className="lz-section-head">
          <h2 className="lz-h2">Lead pulse</h2>
          <div className="lz-muted lz-small">Tracked automatically from every call, text and email</div>
        </div>
        {getLeads(j).map((l) => (
          <div key={l.id} className="lz-row">
            <span className="lz-dot" style={{ background: l.color }} aria-hidden="true" />
            <div className="lz-row-main">
              <div className="lz-strong">{l.name}</div>
              <div className="lz-muted lz-small">
                {l.car} · {l.last}
              </div>
            </div>
            <div className="lz-status" style={{ color: l.color }}>
              {l.status}
            </div>
            {l.canRevive && (
              <button type="button" className="lz-btn lz-btn-primary" onClick={onRevive}>
                Revive
              </button>
            )}
          </div>
        ))}
      </section>

      {j >= 1 && <JakeFollowUp j={j} onApprove={onApprove} />}
    </>
  )
}

function JakeFollowUp({ j, onApprove }) {
  return (
    <section className="lz-card lz-section">
      <h2 className="lz-h3">Follow-up for Jake Morrison</h2>

      {j === 1 && <div className="lz-muted lz-small">Agents are working on a draft…</div>}

      {j === 2 && <div className="lz-message">{JAKE_COPY.firstDraft}</div>}

      {j >= 3 && (
        <>
          <div className="lz-alert-box">
            <div className="lz-alert-title">{JAKE_COPY.caughtTitle}</div>
            <div className="lz-small">{JAKE_COPY.caughtBody}</div>
          </div>
          <div className="lz-message lz-message-ok">{JAKE_COPY.fixedDraft}</div>
          <div className="lz-chips">
            {JAKE_COPY.checks.map((c) => (
              <span key={c} className="lz-chip">
                {c}
              </span>
            ))}
          </div>
        </>
      )}

      {j === 3 && (
        <div>
          <button type="button" className="lz-btn lz-btn-teal lz-btn-lg" onClick={onApprove}>
            Approve and send
          </button>
        </div>
      )}

      {j >= 4 && <div className="lz-muted lz-small">Sent by text (simulated in this demo)</div>}

      {j >= 5 && (
        <div className="lz-reply">
          <div className="lz-bubble-in">{JAKE_COPY.reply}</div>
          <span className="lz-hot">HOT · test drive</span>
        </div>
      )}
    </section>
  )
}
