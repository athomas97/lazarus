import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import './App.css'
import './Simple.css'
import { api } from './api.js'
import CallView from './components/CallView.jsx'
import DemoCallButton from './components/DemoCallButton.jsx'
import MorningBriefing from './components/MorningBriefing.jsx'
import PartsChat from './components/PartsChat.jsx'
import Secretary from './components/Secretary.jsx'
import { ApprovalsView, ServiceView } from './components/Views.jsx'
import { AsyncButton, Pill } from './components/common.jsx'
import Guide from './components/simple/Guide.jsx'
import LeadList from './components/simple/LeadList.jsx'
import { isAtRisk } from './components/simple/leadRules.js'
import { CustomerTable, StockTable } from './components/simple/Records.jsx'

const POLL_MS = 1000

// The parts reuse app runs as its own service (compose.demo: :8090, compose.dev: :8002).
const PARTS_REUSE_URL =
  import.meta.env.VITE_PARTS_REUSE_URL || `${window.location.protocol}//${window.location.hostname}:8090`

// Record links from the morning briefing use the API's names; map them to the numbered steps.
const BRIEFING_TAB = { approvals: 'approve', service: 'repairs', leads: 'leads' }

function App() {
  const [tab, setTab] = useState('today')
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
  const [briefingTarget, setBriefingTarget] = useState(null)
  const [activityTick, setActivityTick] = useState(0)
  const lastId = useRef(0)

  const inventory = useMemo(() => Object.fromEntries(inventoryList.map((v) => [v.vehicle_id, v])), [inventoryList])

  const refresh = useCallback(async () => {
    const [a, l, s, i] = await Promise.all([api.actions(), api.leads(), api.services(), api.inventory()])
    setActions(a)
    setLeads(l)
    setServices(s)
    setInventoryList(i)
  }, [])

  const loadStatus = useCallback(async () => {
    const [h, c] = await Promise.all([api.health(), api.config()])
    setHealth(h)
    setConfig(c)
  }, [])

  // Poll the activity log; when something new happens, refresh the data views too.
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

  const steps = [
    { id: 'today', label: 'Today' },
    { id: 'leads', label: 'Leads', count: atRisk },
    { id: 'repairs', label: 'Repairs & parts', count: stuck },
    { id: 'approve', label: 'Approve', count: pending },
    { id: 'phone', label: 'Phone' },
  ]

  const onChange = useCallback(() => refresh().catch((e) => setError(e.message)), [refresh])

  function openRecord(apiTab, id) {
    const target = BRIEFING_TAB[apiTab] ?? apiTab
    setTab(target)
    setBriefingTarget((t) => ({ tab: apiTab, id, revision: (t?.revision ?? 0) + 1 }))
  }

  async function reviewDraft(id) {
    try {
      await refresh()
      openRecord('approvals', id)
    } catch (e) {
      setError(e.message)
    }
  }

  useEffect(() => {
    if (!briefingTarget) return
    const record = document.getElementById(`${briefingTarget.tab}-${briefingTarget.id}`)
    record?.focus({ preventScroll: true })
    record?.scrollIntoView({ block: 'nearest' })
  }, [briefingTarget, tab])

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

      <nav className="simple-tabs" aria-label="Steps">
        {steps.map((s, i) => (
          <button
            key={s.id}
            id={`tab-${s.id}`}
            type="button"
            className={tab === s.id ? 'active' : ''}
            aria-current={tab === s.id ? 'page' : undefined}
            onClick={() => setTab(s.id)}
          >
            <span className="num">{i + 1}</span> {s.label}
            {s.count > 0 && <span className="badge">{s.count}</span>}
          </button>
        ))}
      </nav>

      {error && (
        <div className="simple-banner" role="alert">
          <span>{error}</span>
          <button type="button" className="link" onClick={() => setError(null)} aria-label="Dismiss">
            Dismiss
          </button>
        </div>
      )}

      <main className="simple-main">
        {tab === 'today' && (
          <section key={demoRevision}>
            <h1>Good morning. Here is what needs you.</h1>
            <MorningBriefing leads={leads} onNavigate={openRecord} />
            <PartsChat onReview={reviewDraft} />
            <details className="more">
              <summary>Cars in stock ({inventoryList.length})</summary>
              <StockTable inventory={inventoryList} />
            </details>
            <details className="more">
              <summary>Customers</summary>
              <CustomerTable leads={leads} services={services} />
            </details>
          </section>
        )}

        {tab === 'leads' && (
          <section>
            <h1>Leads going cold. Win them back.</h1>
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
        )}

        {tab === 'repairs' && (
          <section>
            <h1>A repair is waiting on a part. Find a faster one.</h1>
            <ServiceView
              services={services}
              onChange={onChange}
              onError={setError}
              onCall={(id) => {
                setCallServiceId(id)
                document.getElementById('call-simulator')?.setAttribute('open', '')
              }}
            />
            <div className="card simple-callout">
              <div>
                <h3>Reuse parts from trade-ins</h3>
                <p className="sub">Take in a trade-in, find a used part before buying new, and share parts with other dealerships.</p>
              </div>
              <a className="btn btn-primary" href={PARTS_REUSE_URL} target="_blank" rel="noreferrer">
                Open parts reuse
              </a>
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
        )}

        {tab === 'approve' && (
          <section>
            <h1>Nothing goes out until you approve it.</h1>
            <ApprovalsView
              key={briefingTarget?.revision}
              initialFilter={
                briefingTarget?.tab === 'approvals'
                  ? actions.find((a) => a.action_id === briefingTarget.id)?.status
                  : undefined
              }
              actions={actions}
              inventory={inventory}
              onChange={onChange}
              onError={setError}
            />
          </section>
        )}

        {tab === 'phone' && (
          <section>
            <h1>Clippy calls your staff with their briefing.</h1>
            <div className="hero">
              <DemoCallButton
                telephony={config?.telephony}
                onError={setError}
                onOpenCalls={() => document.getElementById('call-details')?.setAttribute('open', '')}
              />
            </div>
            <details className="more" id="call-details">
              <summary>Who gets called, when, and every call so far</summary>
              <Secretary tick={activityTick} telephony={config?.telephony} onError={setError} />
            </details>
          </section>
        )}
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

      <Guide onGo={setTab} />
    </div>
  )
}

export default App
