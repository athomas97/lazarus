
import { lazy, Suspense, useEffect, useState } from 'react'
import { Badge, Box, Button, Group, Modal, Paper, SimpleGrid, Skeleton, Stack, Text, Title } from '@mantine/core'
import { IconArrowRight, IconChevronRight, IconClipboardCheck, IconClockHour4, IconHeartbeat, IconTool } from '@tabler/icons-react'
import { api } from '../api.js'

const PULSE = [
  { name: 'Healthy', color: 'var(--pulse-healthy)' },
  { name: 'Weak', color: 'var(--pulse-weak)' },
  { name: 'Flatlining', color: 'var(--pulse-flatlining)' },
  { name: 'Dead', color: 'var(--pulse-dead)' },
]

const DonutChart = lazy(() => import('@mantine/charts').then((charts) => ({ default: charts.DonutChart })))

const LineChart = lazy(() => import('@mantine/charts').then((charts) => ({ default: charts.LineChart })))

function RevivalTrend({ days, reducedMotion }) {
  if (days.length < 2) return null
  return (
    <Paper p="md" withBorder component="section" aria-labelledby="revival-title">
      <Title order={3} id="revival-title">Lead revival performance</Title>
      <Box aria-hidden="true" mt="md">
        <Suspense fallback={<Skeleton h={180} animate={!reducedMotion} />}>
          <LineChart h={180} data={days} dataKey="date" withLegend allowDecimals={false}
            xAxisProps={{ tickFormatter: (value) => value.slice(5) }}
            series={[{ name: 'revived', label: 'Leads revived', color: 'brand' },
              { name: 'positive_replies', label: 'Positive replies', color: 'violet.5' }]} />
        </Suspense>
      </Box>
      <details>
        <summary>View daily counts</summary>
        <Text size="sm" c="dimmed">Leads revived counts approved follow-ups. Positive replies counts leads tagged hot each day.</Text>
        <ul>{days.map((day) => <li key={day.date}>{day.date} · {day.revived} leads revived · {day.positive_replies} positive replies</li>)}</ul>
      </details>
    </Paper>
  )
}

const DESTINATIONS = {
  Approvals: { page: 'approvals', label: 'Review approval', Icon: IconClipboardCheck },
  Service: { page: 'service', label: 'Review repair', Icon: IconTool },
  Leads: { page: 'leads', label: 'View lead', Icon: IconHeartbeat },
}

function fallbackPriorities(actions, services) {
  const oldest = actions.filter((item) => item.status === 'pending_approval')
    .sort((a, b) => a.created_at.localeCompare(b.created_at) || a.action_id.localeCompare(b.action_id))[0]
  const repair = services.filter((row) => row.status === 'waiting_on_parts')
    .sort((a, b) => b.days_waiting - a.days_waiting || a.service_id.localeCompare(b.service_id))[0]
  return [
    oldest && { category: 'Approvals', record_id: oldest.action_id, title: 'Review a pending approval', detail: oldest.action_id + ' is ready for review.' },
    repair && { category: 'Service', record_id: repair.service_id, title: 'Review ' + (repair.customer?.name ?? repair.service_id) + '’s repair', detail: 'Waiting on parts for ' + repair.days_waiting + ' days.' },
  ].filter(Boolean)
}

function PulseChart({ leads }) {
  const values = PULSE.map(({ name, color }) => ({
    name, color, value: leads.filter((lead) => lead.pulse === name.toLowerCase()).length,
  }))
  const total = values.reduce((sum, item) => sum + item.value, 0)
  return (
    <Paper p="lg" withBorder className="console-panel" component="section" aria-labelledby="pulse-title">
      <Group gap="xs" mb="md"><IconHeartbeat size={20} aria-hidden="true" /><Title id="pulse-title" order={2}>Lead health</Title></Group>
      {total > 0 ? (
        <Group gap="lg" className="pulse-chart">
          <Box aria-hidden="true" inert pos="relative">
            <Suspense fallback={<Box w={124} h={124} />}>
              <DonutChart data={values.filter((item) => item.value)} size={124} thickness={14} paddingAngle={3} withTooltip={false} chartLabel={String(total)} />
            </Suspense>
          </Box>
          <Box component="dl" className="pulse-legend">
            {values.map(({ name, color, value }) => (
              <Group key={name} justify="space-between" wrap="nowrap" gap="md">
                <Text component="dt" size="sm"><span aria-hidden="true" className="pulse-key" style={{ background: color }} />{name}</Text>
                <Text component="dd" size="sm" fw={650}>{value}</Text>
              </Group>
            ))}
          </Box>
        </Group>
      ) : <Text c="dimmed">No leads to display.</Text>}
    </Paper>
  )
}

function FeaturedPriority({ item, repair, onOpen }) {
  const { page, label, Icon } = DESTINATIONS[item.category]
  const displayTitle = item.title
  const detail = item.detail
  return (
    <Paper className="console-feature" withBorder p={{ base: 'lg', sm: 'xl' }}>
      <Group className="feature-layout" justify="space-between" gap="xl" align="center">
        <Stack gap="sm" className="feature-content">
          <Group gap={8}><Icon size={17} aria-hidden="true" /><Text size="sm" fw={650}>{item.category === 'Service' ? 'Service priority' : item.category}</Text></Group>
          <Title order={2} className="feature-title">{displayTitle}</Title>
          <Text c="dimmed">{detail}</Text>
          <Button size="md" w="fit-content" rightSection={<IconArrowRight size={17} aria-hidden="true" />} onClick={() => onOpen(page, item.record_id)}>{label}</Button>
        </Stack>
        {repair && (
          <Box className="feature-wait" aria-hidden="true">
            <IconClockHour4 size={22} />
            <Text component="span" fw={700} className="feature-value">{repair.days_waiting}</Text>
            <Text size="sm">Days waiting</Text>
          </Box>
        )}
      </Group>
    </Paper>
  )
}

export default function Today({ loads, reportRevision, leads, services, actions, onOpen, onShowApprovals }) {
  const [briefingOpen, setBriefingOpen] = useState(false)
  const [report, setReport] = useState(null)
  const [reportError, setReportError] = useState(false)
  const [request, setRequest] = useState(0)
  // The briefing reads the demo records, so it works with demo and live AI alike.
  const canBrief = true
  const isReady = loads.ready
  const { connected } = loads

  useEffect(() => {
    if (!canBrief || !isReady || !connected) return
    let active = true
    api.morningReport('E001').then((result) => {
      if (active) { setReport(result); setReportError(false) }
    }).catch(() => {
      if (active) { setReport(null); setReportError(true) }
    })
    return () => { active = false }
  }, [canBrief, isReady, connected, reportRevision, request])

  const reportItems = canBrief ? report?.attention_items : null
  const source = reportItems ?? fallbackPriorities(actions, services)
  const seen = new Set()
  const priorities = source.filter((item) => {
    if (!DESTINATIONS[item.category] || seen.has(item.record_id)) return false
    seen.add(item.record_id)
    return true
  }).slice(0, 3)
  const [first, ...rest] = priorities
  const repair = first?.category === 'Service' ? services.find((item) => item.service_id === first.record_id) : null


  return (
    <Stack gap="lg">
      <Group justify="space-between" gap="xs">
        <Title order={1}>Today</Title>
        {canBrief && <Button variant="subtle" size="md" onClick={() => { setBriefingOpen(true); setRequest((n) => n + 1) }}>Morning briefing</Button>}
      </Group>
      {!loads.ready ? (
        <Stack gap="lg" aria-label="Loading today’s priorities" aria-busy="true">
          <Skeleton height={224} animate={!loads.reducedMotion} />
          <SimpleGrid cols={{ base: 1, sm: 2 }}><Skeleton height={164} animate={!loads.reducedMotion} /><Skeleton height={164} animate={!loads.reducedMotion} /></SimpleGrid>
        </Stack>
      ) : (
        <>
          {first ? <FeaturedPriority item={first} repair={repair} onOpen={onOpen} /> : (
            <Paper p="xl" withBorder className="console-panel">
              <Title order={2}>{loads.connected ? 'You’re caught up' : 'Priorities unavailable'}</Title>
            </Paper>
          )}
          <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="lg" className="today-lower">
            {rest.length > 0 && (
              <Paper p="lg" withBorder className="console-panel" component="section" aria-labelledby="more-priorities">
                <Title order={2} id="more-priorities" mb="md">Also needs attention</Title>
                <Stack gap={0}>
                  {rest.map((item) => {
                    const { page, Icon } = DESTINATIONS[item.category]
                    return (
                      <Button key={item.record_id} className="priority-row" variant="subtle" fullWidth leftSection={<Icon size={19} aria-hidden="true" />} rightSection={<IconChevronRight size={18} aria-hidden="true" />} onClick={() => onOpen(page, item.record_id)}>
                        <span><Text component="span" fw={650}>{item.title}</Text><Text component="span" size="sm" c="dimmed">{item.detail}</Text></span>
                      </Button>
                    )
                  })}
                </Stack>
              </Paper>
            )}
            <PulseChart leads={leads} />
          </SimpleGrid>
        </>
      )}
      <Modal opened={briefingOpen} onClose={() => setBriefingOpen(false)} title="Morning briefing" size="lg"
        closeButtonProps={{ 'aria-label': 'Close morning briefing' }} transitionProps={{ duration: loads.reducedMotion ? 0 : 170 }}>
        <Stack gap="md">
          {report && <Text>{report.summary}</Text>}
          {!report && !reportError && <Skeleton height={80} animate={!loads.reducedMotion} aria-label="Loading morning briefing" />}
          {reportError && <Text c="dimmed" role="status">Could not load the morning briefing.</Text>}
          {report && priorities.map((item) => (
            <Paper key={item.record_id} p="md" withBorder>
              <Group justify="space-between">
                <Stack gap={4}><Badge variant="light" w="fit-content">{item.category}</Badge><Text fw={650}>{item.title}</Text><Text size="sm" c="dimmed">{item.detail}</Text></Stack>
                <Button variant="default" onClick={() => { setBriefingOpen(false); onOpen(DESTINATIONS[item.category].page, item.record_id) }}>{DESTINATIONS[item.category].label}</Button>
              </Group>
            </Paper>
          ))}
          {report && (report.recent_drafts > 0 || report.recent_donor_matches > 0) && (
            <Group gap="xs">
              <Text fw={650} size="sm">Since yesterday</Text>
              {report.recent_drafts > 0 && <Button variant="subtle" size="compact-sm" onClick={() => {
                setBriefingOpen(false)
                onShowApprovals()
              }}>{report.recent_drafts} {report.recent_drafts === 1 ? 'draft prepared' : 'drafts prepared'}</Button>}
              {report.recent_donor_matches > 0 && <Text size="sm">{report.recent_donor_matches} {report.recent_donor_matches === 1 ? 'donor match found' : 'donor matches found'}</Text>}
            </Group>
          )}
          {report && <RevivalTrend days={report.revival_trend ?? []} reducedMotion={loads.reducedMotion} />}
          <Button variant="subtle" w="fit-content" onClick={() => setRequest((n) => n + 1)}>{reportError ? 'Retry briefing' : 'Refresh briefing'}</Button>
        </Stack>
      </Modal>
    </Stack>
  )
}
