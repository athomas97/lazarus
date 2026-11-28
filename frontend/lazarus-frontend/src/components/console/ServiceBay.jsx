import { MARIA_TEXT, PART_OPTIONS, TRADE_IN, getBay } from '../../mock/demoData.js'

export default function ServiceBay({ m, onFindParts, onUseDonor }) {
  return (
    <>
      <section className="lz-card lz-section">
        <div className="lz-section-head">
          <h2 className="lz-h2">Service bay</h2>
          <div className="lz-muted lz-small">Cars in the shop and what they are waiting on</div>
        </div>
        {getBay(m).map((b) => (
          <div key={b.id} className="lz-row">
            <div className="lz-row-main lz-row-main-wide">
              <div className="lz-strong">{b.name}</div>
              <div className="lz-muted lz-small">
                {b.car} · {b.job}
              </div>
            </div>
            <div className="lz-status lz-status-wide" style={{ color: b.color }}>
              {b.wait}
            </div>
            {b.canFind && (
              <button type="button" className="lz-btn lz-btn-primary" onClick={onFindParts}>
                Find faster part
              </button>
            )}
          </div>
        ))}
      </section>

      {m === 1 && (
        <section className="lz-card lz-section">
          <div className="lz-muted lz-small">Parts and safety agents are searching…</div>
        </section>
      )}

      {m >= 2 && <PartsIndex m={m} onUseDonor={onUseDonor} />}

      {m >= 4 && <TradeInAlert />}
    </>
  )
}

function PartsIndex({ m, onUseDonor }) {
  return (
    <section className="lz-card lz-section">
      <h2 className="lz-h3">Reusability index · driver window regulator</h2>
      <div className="lz-muted lz-small">Ranked by how fast Maria gets her car back. Safety agent has checked every option.</div>
      <div className="lz-table-wrap">
        <table className="lz-table">
          <thead>
            <tr>
              <th scope="col">Option</th>
              <th scope="col">Source</th>
              <th scope="col">Ready</th>
              <th scope="col">Cost</th>
              <th scope="col">Safety</th>
              <th scope="col">
                <span className="lz-sr-only">Action</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {PART_OPTIONS.map((p) => (
              <tr key={p.id} className={p.best ? 'is-best' : undefined}>
                <td className="lz-strong">{p.option}</td>
                <td className="lz-soft">{p.source}</td>
                <td className={`lz-ready-${p.readyTone}`}>{p.ready}</td>
                <td>{p.cost}</td>
                <td className="lz-ok">{p.safety}</td>
                <td>
                  {p.best && m === 2 && (
                    <button type="button" className="lz-btn lz-btn-teal lz-btn-sm" onClick={onUseDonor}>
                      Use this
                    </button>
                  )}
                  {p.best && m >= 3 && <span className="lz-ok lz-strong">Reserved</span>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {m >= 3 && (
        <div className="lz-outbound">
          <div className="lz-muted lz-xsmall">Text to Maria (simulated)</div>
          <div className="lz-bubble-out">{MARIA_TEXT}</div>
        </div>
      )}
    </section>
  )
}

function TradeInAlert() {
  return (
    <section className="lz-card lz-section lz-trade">
      <div className="lz-section-head">
        <h2 className="lz-h3 lz-trade-title">Trade-in alert sent to sales</h2>
        <div className="lz-soft lz-small">Assigned to: {TRADE_IN.rep}</div>
      </div>
      <div className="lz-lh">{TRADE_IN.summary}</div>
      <div className="lz-soft lz-small lz-lh">{TRADE_IN.why}</div>
      <div className="lz-message">{TRADE_IN.draft}</div>
    </section>
  )
}
