import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../api.js'

const DEMO_MANAGER_ID = 'E001'

const PULSE_STATES = ['Healthy', 'Weak', 'Flatlining', 'Dead']
const PRIORITY_LINKS = {
  Approvals: ['approvals', 'Review approval'],
  Service: ['service', 'View repair'],
  Leads: ['leads', 'View lead'],
}

function BriefingMetrics({ report }) {
  return (
    <dl className="morning-briefing-metrics">
      <div><dt>Lead follow-ups</dt><dd>{report.lead_ids.length}</dd></div>
      <div><dt>Repairs waiting on parts</dt><dd>{report.service_ids.length}</dd></div>
      <div><dt>Pending approvals</dt><dd>{report.pending_action_ids.length}</dd></div>
    </dl>
  )
}

function DealershipPulse({ leads }) {
  if (!leads.length) return null

  let start = 0
  const segments = PULSE_STATES.map((label, index) => {
    const count = leads.filter(({ pulse }) => pulse === label.toLowerCase()).length
    const end = start + count / leads.length * 100
    const segment = { label, count, color: `var(--briefing-pulse-${index})`, start, end }
    start = end
    return segment
  })
  const gradient = segments
    .map(({ color, start, end }) => `${color} ${start}% ${end}%`)
    .join(', ')

  return (
    <section className="briefing-pulse" aria-labelledby="briefing-pulse-heading">
      <h3 id="briefing-pulse-heading">Dealership pulse</h3>
      <div className="briefing-pulse-content">
        <div className="briefing-pulse-chart" style={{ backgroundImage: `conic-gradient(${gradient})` }}>
          <span><strong>{leads.length}</strong>Leads</span>
        </div>
        <dl>
          {segments.map(({ label, count, color }) => (
            <div key={label} style={{ '--pulse-color': color }}>
              <dt>{label}</dt><dd>{count}</dd>
            </div>
          ))}
        </dl>
      </div>
    </section>
  )
}

function AttentionList({ items, onNavigate }) {
  return (
    <section className="briefing-attention" aria-labelledby="briefing-attention-heading">
      <h3 id="briefing-attention-heading">Today’s priorities</h3>
      {items.length ? (
        <ol>
          {items.map(({ category, record_id, title, detail }) => {
            const [tab, label] = PRIORITY_LINKS[category]
            return (
              <li key={`${category}-${record_id}`}>
                <div>
                  <span className="briefing-attention-category" data-category={category}>{category}</span>
                  <strong>{title}</strong>
                  <p className="small muted">{detail}</p>
                </div>
                <button className="btn btn-secondary" onClick={() => onNavigate(tab, record_id)} aria-label={`${label} ${record_id}`}>
                  {label} <span aria-hidden="true">↗</span>
                </button>
              </li>
            )
          })}
        </ol>
      ) : (
        <p className="small muted">Nothing needs attention right now.</p>
      )}
    </section>
  )
}

export default function MorningBriefing({ leads, onNavigate }) {
  const dialog = useRef(null)
  const requestInProgress = useRef(false)
  const [minimized, setMinimized] = useState(false)
  const [report, setReport] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  const refreshBriefing = useCallback(async () => {
    if (requestInProgress.current) return
    requestInProgress.current = true
    setLoading(true)
    setError('')
    try {
      setReport(await api.morningReport(DEMO_MANAGER_ID))
    } catch {
      setError('Could not load the latest briefing. Try refreshing.')
    } finally {
      requestInProgress.current = false
      setLoading(false)
    }
  }, [])

  useEffect(() => { void refreshBriefing() }, [refreshBriefing])

  const priorities = report?.attention_items ?? []
  const firstPriority = priorities[0]

  function openBriefing() {
    dialog.current.showModal()
    void refreshBriefing()
  }

  return (
    <>
      <section className="card briefing-preview" aria-labelledby="briefing-preview-heading">
        <header className="briefing-preview-header">
          <h2 id="briefing-preview-heading">Morning briefing</h2>
          <button
            className="btn btn-ghost briefing-size-toggle"
            aria-expanded={!minimized}
            aria-controls="briefing-preview-content"
            onClick={() => setMinimized((current) => !current)}
          >
            {minimized ? 'Show briefing' : 'Minimize'}
          </button>
        </header>
        <div id="briefing-preview-content" hidden={minimized}>
          <div className="briefing-preview-content">
            {report && (
              <>
                <BriefingMetrics report={report} />
                <p className="briefing-excerpt">
                  {firstPriority ? <><strong>{firstPriority.title}.</strong> {firstPriority.detail}</> : report.summary}
                </p>
              </>
            )}
            {!report && <p className="muted">{error || 'Loading briefing…'}</p>}
            <button
              className="briefing-open"
              aria-haspopup="dialog"
              aria-controls="morning-briefing"
              onClick={openBriefing}
            >
              Open full briefing <span aria-hidden="true">↗</span>
            </button>
          </div>
        </div>
      </section>
      <dialog ref={dialog} id="morning-briefing" className="morning-briefing" aria-labelledby="morning-briefing-heading">
        <header className="morning-briefing-header">
          <div>
            <p className="briefing-kicker">Morning briefing</p>
            <h2 id="morning-briefing-heading">{report?.headline ?? 'Your dealership this morning'}</h2>
          </div>
          <button className="btn briefing-close" onClick={() => dialog.current.close()} aria-label="Close briefing">
            ✕
          </button>
        </header>
        <div className="morning-briefing-body" aria-live="polite" aria-busy={loading}>
          {loading && !report && <p className="muted">Loading briefing…</p>}
          {report && (
            <>
              <BriefingMetrics report={report} />
              {report.attention_items ? (
                <AttentionList items={priorities} onNavigate={(tab, id) => {
                  dialog.current.close()
                  onNavigate(tab, id)
                }} />
              ) : <p>{report.summary}</p>}
              <DealershipPulse leads={leads} />
            </>
          )}
          {error && <p className="muted" role="status">{error}</p>}
        </div>
        <footer className="morning-briefing-footer">
          <button className="btn btn-secondary" onClick={refreshBriefing} disabled={loading}>
            {loading ? 'Refreshing…' : 'Refresh briefing'}
          </button>
        </footer>
      </dialog>
    </>
  )
}
