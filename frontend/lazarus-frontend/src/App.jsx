import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import './App.css'
import './Simple.css'
import { api } from './api.js'
import CallView from './components/CallView.jsx'
import DemoCallButton from './components/DemoCallButton.jsx'
import MorningBriefing from './components/MorningBriefing.jsx'
import Secretary from './components/Secretary.jsx'
import { ApprovalsView, ServiceView } from './components/Views.jsx'
import { AsyncButton, Pill } from './components/common.jsx'
import ChatPopup from './components/simple/ChatPopup.jsx'
import Guide from './components/simple/Guide.jsx'
import LeadList from './components/simple/LeadList.jsx'
import { isAtRisk } from './components/simple/leadRules.js'
import { CustomerTable, StockTable } from './components/simple/Records.jsx'

const POLL_MS = 1000

// The parts reuse app runs as its own service (compose.demo: :8090, compose.dev: :8002) and is shown in the
// Parts reuse tab. ?embed=1 hides its own brand header.
const PARTS_REUSE_URL =
  import.meta.env.VITE_PARTS_REUSE_URL || `${window.location.protocol}//${window.location.hostname}:8090`

// Record links from the morning briefing use the API's names; map them to the sections of the page.
const BRIEFING_SECTION = { approvals: 'approve', service: 'repairs', leads: 'leads' }

function App() {
  const [view, setView] = useState('dealership')
  const [health, setHealth] = useState(null)
  const [config, setConfig] = useState(null)
  const [actions, setActions] = useState([])
  const [leads, setLeads] = useState([])
  const [services, setServices] = useState([])
  const [inventoryList, setInventoryList] = useState([])
  const [connected, setConnected] = useState(true)
  const [error, setError] = useState(null)
  const [callServiceId, setCallServiceId] = useState(null)
  const [demoRevision, setDemoRevision] = useState(0)
  const [approvalsKey, setApprovalsKey] = useState(0)
  const [approvalFilter, setApprovalFilter] = useState(undefined)
  const [activityTick, setActivityTick] = useState(0)
  const lastId = useRef(0)

  const inventory = useMemo(() => Object.fromEntries(inventoryList.map((v) => [v.vehicle_id, v])), [inventoryList])

  const refresh = useCallback(async () => {
    const [a, l, s, i] = await Promise.all([api.actions(), api.leads(), api.services(), api.inventory()])
    setActions(a)
    setLeads(l)
    setServices(s)
    setInventoryList(i)
    return a
  }, [])

  const loadStatus = useCallback(async () => {
    const [h, c] = await Promise.all([api.health(), api.config()])
    setHealth(h)
    setConfig(c)
  }, [])

  // Poll the activity log; when something new happens, refresh the data too.
  // The first tick (and the first after an outage) also loads status and data.
  useEffect(() => {
    let stopped = false
    let timer
    let needsFullLoad = true
    async function tick() {
      try {
        if (needsFullLoad) {
          await Promise.all([loadStatus(), refresh()])
          needsFullLoad = false
          setConnected(true)
        }
        const events = await api.activity(lastId.current)
        if (events.length) {
          lastId.current = events.at(-1).id
          setActivityTick((t) => t + 1)
          await refresh()
        }
      } catch {
        needsFullLoad = true
        setConnected(false)
      }
      if (!stopped) timer = setTimeout(tick, POLL_MS)
    }
    tick()
    return () => {
      stopped = true
      clearTimeout(timer)
    }
  }, [refresh, loadStatus])

  const pending = actions.filter((a) => a.status === 'pending_approval').length
  const atRisk = leads.filter(isAtRisk).length
  const stuck = services.filter((s) => s.status === 'waiting_on_parts').length
  const needsYou = pending + atRisk + stuck

  const sections = [
    { id: 'today', label: 'Today' },
    { id: 'leads', label: 'Leads', count: atRisk },
    { id: 'repairs', label: 'Repairs', count: stuck },
    { id: 'approve', label: 'Approve', count: pending },
    { id: 'phone', label: 'Phone' },
  ]

  const onChange = useCallback(() => refresh().catch((e) => setError(e.message)), [refresh])

  // Scroll to a section (or a record inside it) on the one-page dealership view.
  const go = useCallback((target, recordId) => {
    if (target === 'parts') {
      setView('parts')
      return
    }
    setView('dealership')
    requestAnimationFrame(() => {
      const record = recordId && document.getElementById(recordId)
      const el = record || document.getElementById(`section-${target}`)
      el?.scrollIntoView({ behavior: 'smooth', block: record ? 'center' : 'start' })
      record?.focus({ preventScroll: true })
    })
  }, [])

  function openRecord(apiTab, id) {
    if (apiTab === 'approvals') {
      setApprovalFilter(actions.find((a) => a.action_id === id)?.status)
      setApprovalsKey((k) => k + 1)
    }
    go(BRIEFING_SECTION[apiTab] ?? apiTab, `${apiTab}-${id}`)
  }

  async function reviewDraft(id) {
    try {
      const list = await refresh()
      setApprovalFilter(list.find((a) => a.action_id === id)?.status)
      setApprovalsKey((k) => k + 1)
      go('approve', `approvals-${id}`)
    } catch (e) {
      setError(e.message)
    }
  }

  async function resetDemo() {
    await api.reset()
    lastId.current = 0
    setDemoRevision((r) => r + 1)
    await Promise.all([refresh(), loadStatus()])
  }

  return (
    <div className="simple-app">
      <header className="simple-header">
        <div>
          <div className="brand">Lazarus</div>
          <div className="tagline">Clippy keeps every lead, repair and part moving. You approve every step.</div>
        </div>
        <div className="needs-you" aria-live="polite">
          {connected ? (
            needsYou > 0 ? `${needsYou} ${needsYou === 1 ? 'thing needs' : 'things need'} you today` : 'All caught up'
          ) : (
            <span className="error">Can't reach the server</span>
          )}
        </div>
      </header>

      <nav className="simple-tabs" aria-label="Pages">
        <button
          type="button"
          id="view-dealership"
          className={view === 'dealership' ? 'active' : ''}
          aria-current={view === 'dealership' ? 'page' : undefined}
          onClick={() => setView('dealership')}
        >
          Dealership
          {needsYou > 0 && <span className="badge">{needsYou}</span>}
        </button>
        <button
          type="button"
          id="view-parts"
          className={view === 'parts' ? 'active' : ''}
          aria-current={view === 'parts' ? 'page' : undefined}
          onClick={() => setView('parts')}
        >
          Parts reuse
        </button>
      </nav>

      {error && (
        <div className="simple-banner" role="alert">
          <span>{error}</span>
          <button type="button" className="link" onClick={() => setError(null)} aria-label="Dismiss">
            Dismiss
          </button>
        </div>
      )}

      {/* ---------------- Dealership: everything on one page, in workflow order ---------------- */}
      <div hidden={view !== 'dealership'}>
        <nav className="step-strip" aria-label="Jump to a step">
          {sections.map((s, i) => (
            <button key={s.id} type="button" id={`tab-${s.id}`} onClick={() => go(s.id)}>
              <span className="num">{i + 1}</span> {s.label}
              {s.count > 0 && <span className="badge">{s.count}</span>}
            </button>
          ))}
        </nav>

        <main className="simple-main">
          <section id="section-today" className="page-section" key={demoRevision}>
            <h2><span className="num">1</span> Good morning. Here is what needs you.</h2>
            <MorningBriefing leads={leads} onNavigate={openRecord} />
            <details className="more">
              <summary>Cars in stock ({inventoryList.length})</summary>
              <StockTable inventory={inventoryList} />
            </details>
            <details className="more">
              <summary>Customers</summary>
              <CustomerTable leads={leads} services={services} />
            </details>
          </section>

          <section id="section-leads" className="page-section">
            <h2><span className="num">2</span> Leads going cold. Win them back.</h2>
            <div className="hero">
              <AsyncButton
                variant="primary"
                onError={setError}
                onClick={async () => {
                  await api.scanLeads()
                  await onChange()
                }}
              >
                Check all leads
              </AsyncButton>
              <span className="hint">Clippy drafts a follow-up for every lead going cold. You approve each one in step 4.</span>
            </div>
            <LeadList leads={leads} inventory={inventory} onChange={onChange} onError={setError} />
          </section>

          <section id="section-repairs" className="page-section">
            <h2><span className="num">3</span> A repair is waiting on a part. Find a faster one.</h2>
            <ServiceView
              services={services}
              onChange={onChange}
              onError={setError}
              onCall={(id) => {
                setCallServiceId(id)
                const sim = document.getElementById('call-simulator')
                sim?.setAttribute('open', '')
                sim?.scrollIntoView({ behavior: 'smooth', block: 'start' })
              }}
            />
            <div className="card simple-callout">
              <div>
                <h3>Reuse parts from trade-ins</h3>
                <p className="sub">Take in a trade-in, find a used part before buying new, and share parts with other dealerships.</p>
              </div>
              <button type="button" className="btn btn-primary" onClick={() => go('parts')}>
                Open parts reuse
              </button>
            </div>
            <details className="more" id="call-simulator">
              <summary>Call simulator (practice a repair call by typing)</summary>
              <CallView
                services={services}
                serviceId={callServiceId}
                setServiceId={setCallServiceId}
                onChange={onChange}
                onError={setError}
              />
            </details>
          </section>

          <section id="section-approve" className="page-section">
            <h2><span className="num">4</span> Nothing goes out until you approve it.</h2>
            <ApprovalsView
              key={approvalsKey}
              initialFilter={approvalFilter}
              actions={actions}
              inventory={inventory}
              onChange={onChange}
              onError={setError}
            />
          </section>

          <section id="section-phone" className="page-section">
            <h2><span className="num">5</span> Clippy calls you with your briefing.</h2>
            <div className="hero">
              <DemoCallButton
                telephony={config?.telephony}
                onError={setError}
                onOpenCalls={() => {
                  const details = document.getElementById('call-details')
                  details?.setAttribute('open', '')
                  document.getElementById('secretary-call-log')?.scrollIntoView({ behavior: 'smooth' })
                }}
              />
            </div>
            <details className="more" id="call-details">
              <summary>When Clippy calls, what it says, and every call so far</summary>
              <Secretary tick={activityTick} telephony={config?.telephony} onError={setError} />
            </details>
          </section>
        </main>

        <footer className="simple-footer">
          {health && (
            <>
              <Pill tone={health.fake ? 'warn' : 'good'} title="AI backends">
                {health.fake ? 'Demo AI (no keys)' : 'Live AI'}
              </Pill>{' '}
              <Pill tone={health.parts_mcp_connected ? 'good' : 'alert'}>
                Parts data {health.parts_mcp_connected ? 'connected' : 'offline'}
              </Pill>
              {config && (
                <span className="small muted" title="Backends and their routes">
                  {' '}
                  {config.backends.map((b) => `${b.name} (${b.kind})`).join(' · ')}
                </span>
              )}
              {' · '}
            </>
          )}
          <AsyncButton variant="ghost" onError={setError} title="Reload fixtures and clear actions and activity" onClick={resetDemo}>
            Reset demo data
          </AsyncButton>
        </footer>
      </div>

      {/* ---------------- Parts reuse: its own app with its three steps ---------------- */}
      <div hidden={view !== 'parts'} className="parts-view">
        <iframe
          title="Parts reuse"
          className="parts-frame"
          src={`${PARTS_REUSE_URL}/?embed=1`}
          loading="lazy"
        />
        <p className="small muted parts-frame-note">
          Not loading? Start the parts reuse service, or <a href={PARTS_REUSE_URL} target="_blank" rel="noreferrer">open it in a new window</a>.
        </p>
      </div>

      {/* Parts reuse has its own tour, so the dealership guide steps aside there. */}
      {view === 'dealership' && <Guide onGo={go} />}
      <ChatPopup onReview={reviewDraft} />
    </div>
  )
}

export default App
