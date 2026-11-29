
import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import {
  ActionIcon, Alert, AppShell, Box, Burger, Button, Drawer, Group, MantineProvider,
  Menu, Modal, NavLink, SegmentedControl, Skeleton, Stack, Text, Title,
} from '@mantine/core'
import { useReducedMotion } from '@mantine/hooks'
import {
  IconActivity, IconClipboardCheck, IconDots, IconHeartbeat, IconLayoutDashboard,
  IconMessageChatbot, IconPalette, IconPhone, IconRecycle, IconTool,
} from '@tabler/icons-react'
import './App.css'
import './Workspace.css'
import { api } from './api.js'
import { ACTION_LABELS } from './format.js'
import { APPEARANCES, consoleTheme, savedAppearance, THEME_KEY } from './consoleTheme.js'
import PartsChat, { Clippy } from './components/PartsChat.jsx'
import Today from './components/Today.jsx'
import {
  ApprovalDetail, ApprovalsWorkspace, LeadDetail, LeadsWorkspace, ServiceDetail, ServiceWorkspace,
} from './components/ConsoleRecords.jsx'

const POLL_MS = 1000
const CallView = lazy(() => import('./components/CallView.jsx'))
const Secretary = lazy(() => import('./components/Secretary.jsx'))
const NAV = [
  { id: 'today', label: 'Today', Icon: IconLayoutDashboard },
  { id: 'leads', label: 'Leads', Icon: IconActivity },
  { id: 'service', label: 'Service', Icon: IconTool },
  { id: 'approvals', label: 'Approvals', Icon: IconClipboardCheck },
  { id: 'calls', label: 'Calls', Icon: IconPhone },
  { id: 'parts', label: 'Parts reuse', Icon: IconRecycle },
]

// The parts reuse app runs as its own service (compose.demo: :8090, compose.dev: :8002) and keeps its own
// three steps (take in a car, find a part, inbox). ?embed=1 hides its brand header.
const PARTS_REUSE_URL =
  import.meta.env.VITE_PARTS_REUSE_URL || `${window.location.protocol}//${window.location.hostname}:8090`

const emptyData = { actions: [], leads: [], services: [], inventoryList: [] }

function pageFromUrl() {
  const path = window.location.pathname.replace(/\/+$/, '')
  const value = path ? path.slice(1) : new URLSearchParams(window.location.search).get('page')
  return NAV.find(({ id }) => id === value)?.id ?? 'today'
}

function writePageUrl(page, method) {
  const url = new URL(window.location.href)
  const path = '/' + page
  if (url.pathname === path && !url.searchParams.has('page')) return
  url.pathname = path
  url.searchParams.delete('page')
  window.history[method](window.history.state, '', url)
}

function Workspace({ appearance, onAppearance }) {
  const reducedMotion = useReducedMotion()
  const transitionProps = { transition: 'fade', duration: reducedMotion ? 0 : 140 }
  const [page, setPage] = useState(pageFromUrl)
  const [mobileNav, setMobileNav] = useState(false)
  const [chatOpen, setChatOpen] = useState(false)
  const [record, setRecord] = useState(null)
  const [approvalFilter, setApprovalFilter] = useState('pending_approval')
  const [callPanel, setCallPanel] = useState('secretary')
  const [serviceCalls, setServiceCalls] = useState({})
  const [callServiceId, setCallServiceId] = useState(null)
  const [resetOpen, setResetOpen] = useState(false)
  const [resetting, setResetting] = useState(false)
  const [diagnosticsOpen, setDiagnosticsOpen] = useState(false)
  const [demoRevision, setDemoRevision] = useState(0)
  const [health, setHealth] = useState(null)
  const [config, setConfig] = useState(null)
  const [data, setData] = useState(emptyData)
  const [ready, setReady] = useState(false)
  const [connected, setConnected] = useState(true)
  const [error, setError] = useState('')
  const [activityTick, setActivityTick] = useState(0)
  const lastId = useRef(0)
  const restoringRecord = useRef(null)
  const { actions, leads, services, inventoryList } = data
  const pending = actions.filter((action) => action.status === 'pending_approval').length
  const inventory = useMemo(() => Object.fromEntries(inventoryList.map((vehicle) => [vehicle.vehicle_id, vehicle])), [inventoryList])

  const refresh = useCallback(async () => {
    const [actions, leads, services, inventoryList] = await Promise.all([api.actions(), api.leads(), api.services(), api.inventory()])
    setData({ actions, leads, services, inventoryList })
    setReady(true)
    return actions
  }, [])

  const loadStatus = useCallback(async () => {
    const [nextHealth, nextConfig] = await Promise.all([api.health(), api.config()])
    setHealth(nextHealth)
    setConfig(nextConfig)
  }, [])

  useEffect(() => {
    let stopped = false
    let timer
    let needsFullLoad = true
    async function tick() {
      try {
        if (needsFullLoad) {
          await Promise.all([loadStatus(), refresh()])
          needsFullLoad = false
          if (!stopped) setConnected(true)
        }
        const events = await api.activity(lastId.current)
        if (!stopped && events.length) {
          lastId.current = events.at(-1).id
          setActivityTick((tick) => tick + 1)
          await refresh()
        }
      } catch {
        needsFullLoad = true
        if (!stopped) setConnected(false)
      }
      if (!stopped) timer = setTimeout(tick, POLL_MS)
    }
    void tick()
    return () => { stopped = true; clearTimeout(timer) }
  }, [refresh, loadStatus])

  useEffect(() => {
    writePageUrl(pageFromUrl(), 'replaceState')
    function restorePage() {
      const nextPage = pageFromUrl()
      setPage(nextPage)
      setMobileNav(false)
      setRecord(null)
      setChatOpen(false)
      setError('')
    }
    window.addEventListener('popstate', restorePage)
    return () => window.removeEventListener('popstate', restorePage)
  }, [])

  function goTo(nextPage) {
    writePageUrl(nextPage, 'pushState')
    setPage(nextPage)
    setMobileNav(false)
    setError('')
  }

  function openRecord(nextPage, id, status) {
    if (nextPage === 'approvals') {
      const action = actions.find((item) => item.action_id === id)
      setApprovalFilter(action?.sent_at ? 'sent' : status ?? action?.status ?? 'pending_approval')
    }
    goTo(nextPage)
    setRecord({ page: nextPage, id })
  }

  function closeRecord() {
    restoringRecord.current = record
    setError('')
    setRecord(null)
  }

  function restoreRecordFocus() {
    const target = restoringRecord.current
    restoringRecord.current = null
    if (!target) return
    const element = document.getElementById(target.page + '-' + target.id)
      ?? document.getElementById('nav-' + target.page)
    const fallback = document.getElementById('workspace-menu-toggle')
    const destination = element?.getClientRects().length ? element : fallback
    destination?.focus({ preventScroll: true })
  }

  async function reviewDraft(id) {
    try {
      const list = await refresh()
      const draft = list.find((item) => item.action_id === id)
      if (!draft) { setError('This draft is no longer available.'); return }
      setChatOpen(false)
      openRecord('approvals', id, draft.status)
    } catch (e) {
      setError(e.message)
    }
  }

  async function refreshApproval(id) {
    const updated = (await refresh()).find((item) => item.action_id === id)
    if (updated) setApprovalFilter(updated.sent_at ? 'sent' : updated.status)
  }

  function startServiceCall(id) {
    setRecord(null)
    setCallServiceId(id)
    setCallPanel('service')
    goTo('calls')
    requestAnimationFrame(() => document.getElementById('calls-title')?.focus())
  }

  async function resetDemo() {
    setResetting(true)
    setError('')
    try {
      await api.reset()
      lastId.current = 0
      setServiceCalls({})
      setDemoRevision((n) => n + 1)
      await Promise.all([refresh(), loadStatus()])
      setResetOpen(false)
      goTo('today')
    } catch (e) {
      setError(e.message)
    } finally {
      setResetting(false)
    }
  }

  const selectedLead = record?.page === 'leads' ? leads.find((lead) => lead.lead_id === record.id) : null
  const selectedService = record?.page === 'service' ? services.find((service) => service.service_id === record.id) : null
  const selectedApproval = record?.page === 'approvals' ? actions.find((action) => action.action_id === record.id) : null
  const drawerTitle = selectedLead?.customer?.name ?? selectedService?.customer?.name
    ?? ACTION_LABELS[selectedApproval?.type] ?? 'Record details'
  const errorAlert = error && <Alert color="red" role="alert" withCloseButton closeButtonLabel="Dismiss error" onClose={() => setError('')}>{error}</Alert>

  return (
    <AppShell padding={{ base: 'md', sm: 'xl' }} header={{ height: 68 }}
      navbar={{ width: 210, breakpoint: 'md', collapsed: { mobile: !mobileNav } }} className="work-console" transitionDuration={reducedMotion ? 0 : 170}>
      <AppShell.Header className="workspace-header">
        <Group h="100%" justify="space-between" px={{ base: 'md', sm: 'xl' }} gap={6} wrap="nowrap">
          <Group gap="xs" wrap="nowrap">
            <Burger id="workspace-menu-toggle" opened={mobileNav} onClick={() => setMobileNav((shown) => !shown)} hiddenFrom="md" size="sm" aria-label={mobileNav ? 'Close navigation' : 'Open navigation'} aria-controls="workspace-nav" />
            <button className="brand-home" type="button" onClick={() => goTo('today')} aria-label="Lazarus home">
              <span className="brand-mark"><IconHeartbeat size={22} aria-hidden="true" /></span>
              <span className="brand-copy">
                <span>Lazarus</span>
                <span className="brand-subtitle">Professional Smart Customer Service</span>
              </span>
            </button>
          </Group>
          <Group gap={6} wrap="nowrap">
            <Button className="ask-trigger" aria-label="Ask Clippy" variant="default" leftSection={<Clippy />} onClick={() => { setError(''); setChatOpen(true) }}>Ask Clippy</Button>
            <Menu position="bottom-end" withinPortal>
              <Menu.Target><ActionIcon className="header-tool" variant="subtle" aria-label={'Theme: ' + APPEARANCES[appearance].label}><IconPalette size={21} aria-hidden="true" /></ActionIcon></Menu.Target>
              <Menu.Dropdown>
                <Menu.Label>Appearance</Menu.Label>
                {Object.entries(APPEARANCES).map(([id, option]) => (
                  <Menu.Item key={id} leftSection={<span className="theme-swatch" style={{ background: option.accent }} aria-hidden="true" />}
                    aria-label={option.label + (id === appearance ? ', selected' : '')} onClick={() => onAppearance(id)}>{option.label}{id === appearance && <span className="theme-check" aria-hidden="true">✓</span>}</Menu.Item>
                ))}
              </Menu.Dropdown>
            </Menu>
            <Menu position="bottom-end" withinPortal>
              <Menu.Target><ActionIcon className="header-tool" variant="subtle" aria-label="Workspace menu"><IconDots size={21} aria-hidden="true" /></ActionIcon></Menu.Target>
              <Menu.Dropdown>
                <Menu.Item onClick={() => setDiagnosticsOpen(true)}>System status</Menu.Item>
                <Menu.Item color="red" onClick={() => { setError(''); setResetOpen(true) }}>Reset demo</Menu.Item>
              </Menu.Dropdown>
            </Menu>
          </Group>
        </Group>
      </AppShell.Header>

      <AppShell.Navbar id="workspace-nav" p="md" className="workspace-nav" aria-label="Workspace">
        <Stack gap={5}>
          {NAV.map(({ id, label, Icon }) => (
            <NavLink key={id} id={'nav-' + id} className={id === 'today' ? 'today-nav' : undefined} component="button" type="button" active={page === id}
              aria-current={page === id ? 'page' : undefined} label={label} leftSection={<Icon size={20} aria-hidden="true" />}
              rightSection={id === 'approvals' && pending > 0 ? <span className="approval-count" aria-label={pending + ' pending approvals'}>{pending}</span> : null}
              onClick={() => goTo(id)} />
          ))}
        </Stack>
        {health?.fake && <Text className="workspace-demo" size="sm" c="dimmed">Demo workspace</Text>}
      </AppShell.Navbar>

      <AppShell.Main className="workspace-main" inert={mobileNav || undefined}>
        <Box className="workspace-content">
          <Stack gap="lg">
            {!connected && <Alert color="yellow" title="Connection interrupted" role="status">{ready ? 'Showing the last loaded records. Reconnecting…' : 'Waiting for the workspace to reconnect…'}</Alert>}
            {!record && !chatOpen && !resetOpen && errorAlert}
            {page === 'today' && <Today key={demoRevision} loads={{ ready, connected, fake: health?.fake, reducedMotion }} reportRevision={activityTick} leads={leads} services={services} actions={actions} onOpen={openRecord}
              onShowApprovals={() => { setApprovalFilter('all'); goTo('approvals') }} />}
            {page !== 'today' && page !== 'calls' && !ready && <Skeleton h={300} animate={!reducedMotion} aria-label="Loading page" />}
            {ready && page === 'leads' && <LeadsWorkspace actions={actions} leads={leads} inventory={inventory} onOpen={openRecord} refresh={refresh} onError={setError} />}
            {ready && page === 'service' && <ServiceWorkspace services={services} onOpen={openRecord} />}
            {ready && page === 'approvals' && <ApprovalsWorkspace actions={actions} filter={approvalFilter} onFilter={setApprovalFilter} onOpen={openRecord} leads={leads} services={services} />}
            {page === 'parts' && (
              <Stack gap="sm">
                <Title order={1}>Parts reuse</Title>
                <iframe title="Parts reuse" className="parts-frame" src={PARTS_REUSE_URL + '/?embed=1'} />
                <Text size="sm" c="dimmed">
                  Not loading? Start the parts reuse service, or <a href={PARTS_REUSE_URL} target="_blank" rel="noreferrer">open it in a new window</a>.
                </Text>
              </Stack>
            )}
            {page === 'calls' && (
              <Stack gap="lg">
                <Title order={1} id="calls-title" tabIndex={-1}>Calls</Title>
                <Group justify="space-between" align="start" gap="sm">
                  <SegmentedControl value={callPanel} onChange={setCallPanel} data={[{ value: 'secretary', label: 'Secretary' }, { value: 'service', label: 'Service call' }]} aria-label="Call workspace" />
                </Group>
                <Suspense fallback={<Skeleton h={240} animate={!reducedMotion} aria-label="Loading calls" />}>
                  {callPanel === 'secretary' && <Secretary smsEnabled={health?.briefing_sms} tick={activityTick} telephony={config?.telephony} onError={setError} />}
                  {callPanel === 'service' && <CallView services={services} serviceId={callServiceId} setServiceId={setCallServiceId}
                    calls={serviceCalls} onCallChange={(id, call) => setServiceCalls((current) => ({ ...current, [id]: call }))}
                    onChange={refresh} onError={setError} />}
                </Suspense>
              </Stack>
            )}
          </Stack>
        </Box>
      </AppShell.Main>

      <Drawer opened={Boolean(record)} onClose={closeRecord} onExitTransitionEnd={restoreRecordFocus} returnFocus={false}
        position="right" size="min(100vw, 560px)" title={drawerTitle} transitionProps={transitionProps} zIndex={220}
        closeButtonProps={{ 'aria-label': 'Close record' }}
        overlayProps={{ style: { pointerEvents: record ? undefined : 'none' } }}>
        <Stack gap="lg">
          {errorAlert}
          {selectedLead && <LeadDetail key={selectedLead.lead_id} lead={selectedLead} actions={actions} inventory={inventory} refresh={refresh} onError={setError} />}
          {selectedService && <ServiceDetail key={selectedService.service_id} service={selectedService} actions={actions} refresh={refresh} onError={setError} onOpen={openRecord} onCall={startServiceCall} onDraftSaved={(draft) => {
            setData((current) => ({
              ...current, actions: [...current.actions.filter((item) => item.action_id !== draft.action_id), draft],
            }))
            openRecord('approvals', draft.action_id, draft.status)
          }} />}
          {selectedApproval && <ApprovalDetail key={selectedApproval.action_id} action={selectedApproval} inventory={inventory} onCall={startServiceCall} serviceCalls={serviceCalls} refresh={() => refreshApproval(selectedApproval.action_id)} onError={setError} />}
          {record && !selectedLead && !selectedService && !selectedApproval && <Text c="dimmed">This record is no longer available.</Text>}
        </Stack>
      </Drawer>

      <PartsChat key={demoRevision} audienceEnabled={health?.message_audience} opened={chatOpen} onClose={() => { setChatOpen(false); setError('') }}
        onCall={(id) => { setChatOpen(false); startServiceCall(id) }} onReview={reviewDraft} reducedMotion={reducedMotion} returnFocus={!record} errorAlert={chatOpen ? errorAlert : null} />
      {!chatOpen && (
        <button type="button" className="clippy-fab" aria-label="Ask Clippy" onClick={() => { setError(''); setChatOpen(true) }}>
          <IconMessageChatbot size={22} aria-hidden="true" /> Ask Clippy
        </button>
      )}
      <Modal opened={diagnosticsOpen} onClose={() => setDiagnosticsOpen(false)} title="System status"
        closeButtonProps={{ 'aria-label': 'Close system status' }} transitionProps={transitionProps}>
        <Stack gap="sm">
          <Text>API: {connected && ready ? 'Connected' : 'Connecting'}</Text>
          <Text>Workspace: {health?.fake ? 'Demo' : 'Live'}</Text>
          <Text>Parts MCP: {health?.parts_mcp_connected ? 'Connected' : 'Offline'}</Text>
          {config && <Text c="dimmed" size="sm">{config.backends.map((backend) => backend.name + ' (' + backend.kind + ')').join(' · ')}</Text>}
        </Stack>
      </Modal>
      <Modal opened={resetOpen} onClose={() => { if (!resetting) setResetOpen(false) }} title="Reset demo?"
        closeButtonProps={{ 'aria-label': 'Close reset confirmation', disabled: resetting }} transitionProps={transitionProps}>
        <Stack gap="lg">
          <Text>This clears the demo’s actions and activity and reloads the sample records.</Text>
          {errorAlert}
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setResetOpen(false)} disabled={resetting}>Cancel</Button>
            <Button color="red" loading={resetting} onClick={resetDemo}>Reset demo</Button>
          </Group>
        </Stack>
      </Modal>
    </AppShell>
  )
}

export default function App() {
  const [appearance, setAppearance] = useState(savedAppearance)
  const theme = useMemo(() => consoleTheme(appearance), [appearance])
  useLayoutEffect(() => {
    document.documentElement.dataset.lazarusTheme = appearance
    return () => { delete document.documentElement.dataset.lazarusTheme }
  }, [appearance])

  function changeAppearance(value) {
    setAppearance(value)
    try { localStorage.setItem(THEME_KEY, value) } catch { /* The selection still applies for this visit. */ }
  }

  return (
    <MantineProvider theme={theme} forceColorScheme={APPEARANCES[appearance].scheme}>
      <Workspace appearance={appearance} onAppearance={changeAppearance} />
    </MantineProvider>
  )
}
