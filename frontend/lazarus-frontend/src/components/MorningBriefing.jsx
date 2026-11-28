import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../api.js'

const DEMO_MANAGER_ID = 'E001'

function BriefingMetrics({ report }) {
  return (
    <dl className="morning-briefing-metrics">
      <div><dt>Lead follow-ups</dt><dd>{report.lead_ids.length}</dd></div>
      <div><dt>Repairs waiting on parts</dt><dd>{report.service_ids.length}</dd></div>
      <div><dt>Pending approvals</dt><dd>{report.pending_action_ids.length}</dd></div>
    </dl>
  )
}

export default function MorningBriefing() {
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
                <p className="briefing-excerpt">{report.summary}</p>
              </>
            )}
            {!report && <p className="muted">{error || 'Loading briefing…'}</p>}
            <button
              className="briefing-open"
              aria-haspopup="dialog"
              aria-controls="morning-briefing"
              onClick={() => dialog.current.showModal()}
            >
              Open full briefing <span aria-hidden="true">↗</span>
            </button>
          </div>
        </div>
      </section>
      <dialog ref={dialog} id="morning-briefing" className="morning-briefing" aria-labelledby="morning-briefing-heading">
        <header className="morning-briefing-header">
          <h2 id="morning-briefing-heading">{report?.headline ?? 'Morning briefing'}</h2>
          <button className="btn btn-ghost" onClick={() => dialog.current.close()} aria-label="Close briefing">
            ✕
          </button>
        </header>
        <div className="morning-briefing-body" aria-live="polite" aria-busy={loading}>
          {loading && !report && <p className="muted">Loading briefing…</p>}
          {report && (
            <>
              <BriefingMetrics report={report} />
              <p className="morning-briefing-summary">{report.summary}</p>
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
