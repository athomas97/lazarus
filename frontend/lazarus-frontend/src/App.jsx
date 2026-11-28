import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import './App.css'
import { api } from './api.js'
import ActivityFeed from './components/ActivityFeed.jsx'
import CallView from './components/CallView.jsx'
import MorningBriefing from './components/MorningBriefing.jsx'
import { ApprovalsView, LeadsView, ServiceView } from './components/Views.jsx'
import { AsyncButton, Pill } from './components/common.jsx'

const POLL_MS = 1000

function App() {
  const [tab, setTab] = useState('approvals')
  const [health, setHealth] = useState(null)
  const [config, setConfig] = useState(null)
  const [actions, setActions] = useState([])
  const [leads, setLeads] = useState([])
  const [services, setServices] = useState([])
  const [inventoryList, setInventoryList] = useState([])
  const [activity, setActivity] = useState([])
  const [connected, setConnected] = useState(true)
  const [error, setError] = useState(null)
  const [callServiceId, setCallServiceId] = useState(null)
  const [demoRevision, setDemoRevision] = useState(0)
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
          setActivity((prev) => [...prev, ...events].slice(-400))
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
  const tabs = [
    ['approvals', 'Approvals', pending],
    ['leads', 'Leads', null],
    ['service', 'Service', null],
    ['call', 'Service call', null],
  ]

  const onChange = useCallback(() => refresh().catch((e) => setError(e.message)), [refresh])

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <svg viewBox="0 0 32 32" className="logo" aria-hidden="true">
            <path d="M2 17h7l3-8 5 15 4-11 2 4h7" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          <div>
            <h1>Lazarus</h1>
            <p className="tagline">Reviving the deals your dealership forgot</p>
          </div>
        </div>
        <div className="status">
          {!connected && <Pill tone="alert">API unreachable</Pill>}
          {health && (
            <>
              <Pill tone={health.fake ? 'warn' : 'good'} title="AI backends">
                {health.fake ? 'Fake AI backends' : 'Live AI backends'}
              </Pill>
              <Pill tone={health.parts_mcp_connected ? 'good' : 'alert'}>
                Parts MCP {health.parts_mcp_connected ? 'connected' : 'offline'}
              </Pill>
            </>
          )}
          {config && (
            <span className="backends small muted" title="Backends and their routes">
              {config.backends.map((b) => `${b.name} (${b.kind})`).join(' · ')}
            </span>
          )}
          <AsyncButton
            variant="ghost"
            onError={setError}
            title="Reload fixtures and clear actions and activity"
            onClick={async () => {
              await api.reset()
              lastId.current = 0
              setActivity([])
              setDemoRevision((revision) => revision + 1)
              await Promise.all([refresh(), loadStatus()])
            }}
          >
            Reset demo
          </AsyncButton>
        </div>
      </header>

      {error && (
        <div className="banner" role="alert">
          <span>{error}</span>
          <button className="btn btn-ghost" onClick={() => setError(null)} aria-label="Dismiss">
            ✕
          </button>
        </div>
      )}

      <div className="layout">
        <main className="main">
          <nav className="tabs" role="tablist">
            {tabs.map(([key, label, count]) => (
              <button
                key={key}
                role="tab"
                aria-selected={tab === key}
                className={tab === key ? 'active' : ''}
                onClick={() => setTab(key)}
              >
                {label}
                {count ? <span className="count">{count}</span> : null}
              </button>
            ))}
          </nav>
          {tab === 'approvals' && (
            <ApprovalsView actions={actions} inventory={inventory} onChange={onChange} onError={setError} />
          )}
          {tab === 'leads' && <LeadsView leads={leads} inventory={inventory} onChange={onChange} onError={setError} />}
          {tab === 'service' && (
            <ServiceView
              services={services}
              onChange={onChange}
              onError={setError}
              onCall={(id) => {
                setCallServiceId(id)
                setTab('call')
              }}
            />
          )}
          {tab === 'call' && (
            <CallView
              services={services}
              serviceId={callServiceId}
              setServiceId={setCallServiceId}
              onChange={onChange}
              onError={setError}
            />
          )}
        </main>
        <div className="dashboard-sidebar">
          {health?.fake && <MorningBriefing key={demoRevision} />}
          <ActivityFeed events={activity} connected={connected} />
        </div>
      </div>
    </div>
  )
}

export default App
