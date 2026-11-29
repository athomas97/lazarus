import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import './App.css'
import './ConsoleDemo.css'
import { api } from './api.js'
import CallView from './components/CallView.jsx'
import MorningBriefing from './components/MorningBriefing.jsx'
import PartsChat from './components/PartsChat.jsx'
import Secretary from './components/Secretary.jsx'
import { ApprovalsView, LeadsView, ServiceView } from './components/Views.jsx'
import { AsyncButton, Pill } from './components/common.jsx'
import Dashboard from './components/console/Dashboard.jsx'
import Header from './components/console/Header.jsx'
import DemoCallButton from './components/DemoCallButton.jsx'

const POLL_MS = 1000

function App() {
  const [tab, setTab] = useState('leads')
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
  const atRisk = leads.filter(({ pulse, customer }) =>
    ['flatlining', 'dead'].includes(pulse) && customer && !customer.opted_out && customer.contact_preference !== 'do_not_contact'
  )
  const tabs = [
    { id: 'leads', label: 'Lead pulse' },
    { id: 'service', label: 'Service bay' },
    { id: 'dashboard', label: 'Dashboard' },
    { id: 'approvals', label: 'Approvals', count: pending },
    { id: 'call', label: 'Service call' },
    { id: 'secretary', label: 'Secretary' },
  ]
  const stats = [
    { label: 'Leads at risk', value: atRisk.length },
    { label: 'Repairs waiting on parts', value: services.filter((service) => service.status === 'waiting_on_parts').length },
    { label: 'Pending approvals', value: pending },
  ]

  const onChange = useCallback(() => refresh().catch((e) => setError(e.message)), [refresh])

  function openRecord(targetTab, id) {
    setTab(targetTab)
    setBriefingTarget((target) => ({ tab: targetTab, id, revision: (target?.revision ?? 0) + 1 }))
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
    const destination = record ?? document.getElementById(`tab-${briefingTarget.tab}`)
    destination?.focus({ preventScroll: true })
    destination?.scrollIntoView({ block: 'nearest' })
  }, [briefingTarget])

  return (
    <div className="lz-app live-console">
      <Header tab={tab} onTab={setTab} tabs={tabs} demo={health?.fake ?? false}>
        <DemoCallButton telephony={config?.telephony} onError={setError} onOpenCalls={() => setTab('secretary')} />
        <AsyncButton
          variant="secondary"
          onError={setError}
          title="Reload fixtures and clear actions and activity"
          onClick={async () => {
            await api.reset()
            lastId.current = 0
            setDemoRevision((revision) => revision + 1)
            await Promise.all([refresh(), loadStatus()])
          }}
        >
          Reset demo
        </AsyncButton>
      </Header>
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
      </div>

      {error && (
        <div className="banner" role="alert">
          <span>{error}</span>
          <button className="btn btn-ghost" onClick={() => setError(null)} aria-label="Dismiss">
            ✕
          </button>
        </div>
      )}

      <div className={health?.fake ? 'layout' : 'layout layout-wide'}>
        <main className="console-workspace">
          {tab === 'approvals' && (
            <ApprovalsView
              key={briefingTarget?.revision}
              initialFilter={briefingTarget?.tab === 'approvals' ? actions.find((a) => a.action_id === briefingTarget.id)?.status : undefined}
              actions={actions}
              inventory={inventory}
              onChange={onChange}
              onError={setError}
            />
          )}
          {tab === 'leads' && <LeadsView leads={leads} inventory={inventory} onChange={onChange} onError={setError} />}
          {tab === 'dashboard' && <Dashboard stats={stats} />}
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
          {tab === 'secretary' && <Secretary tick={activityTick} telephony={config?.telephony} onError={setError} />}
        </main>
        {health?.fake && (
          <div className="dashboard-sidebar" key={demoRevision}>
            <MorningBriefing leads={leads} onNavigate={openRecord} />
            <PartsChat onReview={reviewDraft} />
          </div>
        )}
      </div>
    </div>
  )
}

export default App
