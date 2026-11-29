
import { lazy, Suspense, useState } from 'react'
import { Alert, Badge, Box, Button, Group, Paper, SegmentedControl, Stack, Text, TextInput, Title } from '@mantine/core'
import { IconChevronRight, IconPhone } from '@tabler/icons-react'
import { api } from '../api.js'
import { ACTION_LABELS, money, vehicleName } from '../format.js'
import ActionCard from './ActionCard.jsx'
import { AsyncButton, PulsePill } from './common.jsx'

const APPROVAL_FILTERS = [
  { value: 'pending_approval', label: 'Pending' },
  { value: 'approved', label: 'Approved' },
  { value: 'rejected', label: 'Rejected' },
  { value: 'all', label: 'All' },
]

const BarsList = lazy(() => import('@mantine/charts').then((charts) => ({ default: charts.BarsList })))

function RecordRow({ title, context, label, tone, onOpen, children, recordId }) {
  return (
    <Group className="record-row" justify="space-between" wrap="wrap" gap="xs">
      <button id={recordId} className="record-link" onClick={onOpen}>
        <span>
          <Text component="span" fw={650}>{title}</Text>
          {context && <Text component="span" size="sm" c="dimmed">{context}</Text>}
        </span>
        <IconChevronRight size={18} aria-hidden="true" />
      </button>
      <Group gap="xs">
        {label && <Badge color={tone} variant="light">{label}</Badge>}
        {children}
      </Group>
    </Group>
  )
}

function PendingAction({ recordId, onClick, ...rest }) {
  return <AsyncButton {...rest} onClick={() => onClick(recordId)} />
}

function isContactable(customer) {
  return customer && !customer.opted_out && customer.contact_preference !== 'do_not_contact'
}

export function LeadsWorkspace({ leads, inventory, onOpen, refresh, onError }) {
  return (
    <Stack gap="lg">
      <Group justify="space-between"><Title order={1}>Leads</Title><AsyncButton variant="primary" onError={onError} onClick={async () => { await api.scanLeads(); await refresh() }}>Run pulse scan</AsyncButton></Group>
      <Paper withBorder className="console-panel">
        {leads.length ? leads.map((lead) => {
          const customer = lead.customer
          const vehicle = inventory[lead.interested_vehicle_id]
          const title = customer?.name ?? lead.lead_id
          const contactable = isContactable(customer)
          const canRevive = contactable && ['flatlining', 'dead'].includes(lead.pulse)
          return (
            <RecordRow key={lead.lead_id} recordId={'leads-' + lead.lead_id} title={title}
              context={[vehicleName(vehicle), lead.days_since_contact + ' days since contact'].filter(Boolean).join(' · ')}
              onOpen={() => onOpen('leads', lead.lead_id)} label={lead.tag || (!contactable ? 'Opted out' : undefined)} tone={lead.tag === 'hot' ? 'green' : 'gray'}>
              <PulsePill pulse={lead.pulse} />
              {canRevive && <PendingAction recordId={lead.lead_id} onError={onError} onClick={async (id) => { await api.revive(id); await refresh() }}>Revive</PendingAction>}
            </RecordRow>
          )
        }) : <Text p="lg" c="dimmed">No leads yet.</Text>}
      </Paper>
    </Stack>
  )
}

export function LeadDetail({ lead, inventory, refresh, onError }) {
  const [reply, setReply] = useState('')
  const [sent, setSent] = useState(false)
  const vehicle = inventory[lead.interested_vehicle_id]
  const canContact = isContactable(lead.customer)
  const canRevive = canContact && ['flatlining', 'dead'].includes(lead.pulse)
  return (
    <Stack gap="lg">
      <Group gap="xs"><Badge variant="light" color="gray">{lead.lead_id}</Badge><PulsePill pulse={lead.pulse} />{lead.tag && <Badge color="green" variant="light">{lead.tag}</Badge>}</Group>
      {vehicle && <Group gap="xs"><Text fw={600}>{vehicleName(vehicle)}</Text>{vehicle.status !== 'available' && <Badge variant="light" color="red">{vehicle.status}</Badge>}</Group>}
      <Text c="dimmed">{lead.days_since_contact} days since contact{canContact ? ' · Prefers ' + lead.customer.contact_preference : ' · Do not contact'}</Text>
      {lead.notes && <Text>{lead.notes}</Text>}
      {canRevive && <AsyncButton variant="primary" onError={onError} onClick={async () => { await api.revive(lead.lead_id); await refresh() }}>Revive lead</AsyncButton>}
      <Stack gap="sm">
        <TextInput label="Customer reply" placeholder="Saturday?" value={reply} onChange={(event) => { setReply(event.currentTarget.value); setSent(false) }} />
        <AsyncButton disabled={!reply.trim()} onError={onError} onClick={async () => { await api.reply(lead.lead_id, reply.trim()); setReply(''); setSent(true); await refresh() }}>Send reply</AsyncButton>
        {sent && <Text role="status" size="sm" c="dimmed">Reply recorded.</Text>}
      </Stack>
    </Stack>
  )
}

export function ServiceWorkspace({ services, onOpen }) {
  return (
    <Stack gap="lg">
      <Title order={1}>Service</Title>
      <Paper withBorder className="console-panel">
        {services.length ? services.map((service) => (
          <RecordRow key={service.service_id} recordId={'service-' + service.service_id}
            title={service.customer?.name ?? service.service_id} context={vehicleName(service.vehicle) + ' · ' + service.description}
            label={service.days_waiting + ' days waiting'} tone={service.days_waiting >= 14 ? 'orange' : 'gray'}
            onOpen={() => onOpen('service', service.service_id)} />
        )) : <Text p="lg" c="dimmed">No service requests.</Text>}
      </Paper>
    </Stack>
  )
}

export function ServiceDetail({ service, actions, refresh, onError, onOpen, onCall }) {
  const [searched, setSearched] = useState(false)
  const action = actions.find((item) => item.type === 'parts_recovery' && item.entity.service_id === service.service_id && item.status !== 'rejected')
  const recommendation = action?.recommendation
  const proposed = recommendation?.eta_days
  const saved = recommendation?.estimated_days_saved
  const comparison = Number.isFinite(proposed) && Number.isFinite(saved) && proposed >= 0 && proposed + saved >= 0
  return (
    <Stack gap="lg">
      <Stack gap={6}>
        <Group gap="xs"><Badge variant="light" color="gray">{service.service_id}</Badge><Badge variant="light" color="orange">{service.days_waiting} days waiting</Badge></Group>
        <Text fw={650}>{vehicleName(service.vehicle)}</Text>
        <Text>{service.description}</Text>
        <Text size="sm" c="dimmed">Part {service.part_number} · Repair quote {money(service.repair_quote_total)}</Text>
      </Stack>
      {recommendation ? (
        <Paper withBorder p="lg" className="console-panel recovery-panel">
          <Stack gap="md">
            <Title order={3}>Parts recommendation</Title>
            <Group gap="lg">
              {Number.isFinite(saved) && saved > 0 && <Text fw={700} size="xl">{saved} days sooner</Text>}
              {Number.isFinite(recommendation.estimated_savings) && recommendation.estimated_savings > 0 && <Text fw={650}>{money(recommendation.estimated_savings)} estimated savings</Text>}
            </Group>
            {comparison && (
              <Box component="figure" m={0} aria-label={'Current estimated arrival ' + (proposed + saved) + ' days; recommended arrival ' + proposed + ' days'}>
                <Suspense fallback={<Text size="sm">Current order: {proposed + saved} days · Recommended part: {proposed} days</Text>}>
                  <BarsList data={[
                    { name: 'Current order', value: proposed + saved, color: 'var(--pulse-dead)' },
                    { name: 'Recommended part', value: proposed, color: 'brand' },
                  ]} valueFormatter={(value) => value + ' days'} />
                </Suspense>
              </Box>
            )}
            <Text size="sm" c="dimmed">{[recommendation.location?.city, recommendation.location?.region].filter(Boolean).join(', ')}{recommendation.donor_vehicle_id && ' · Donor ' + recommendation.donor_vehicle_id}</Text>
            {(recommendation.requires_technician_verification || recommendation.requires_customer_disclosure) && (
              <Alert color="yellow" variant="light">
                <Stack gap={4}>
                  {recommendation.requires_technician_verification && <Text size="sm">Technician must verify fitment.</Text>}
                  {recommendation.requires_customer_disclosure && <Text size="sm">Disclose the used part to the customer.</Text>}
                </Stack>
              </Alert>
            )}
            <Button w="fit-content" onClick={() => onOpen('approvals', action.action_id)}>Review recommendation</Button>
          </Stack>
        </Paper>
      ) : (
        <Stack gap="sm">
          <AsyncButton variant="primary" onError={onError} onClick={async () => {
            await api.partsDelayed(service.service_id)
            await refresh()
            setSearched(true)
          }}>Find a faster part</AsyncButton>
          {searched && <Text role="status" c="dimmed">No recommendation was queued.</Text>}
        </Stack>
      )}
      <Button variant="default" w="fit-content" leftSection={<IconPhone size={17} aria-hidden="true" />} onClick={() => onCall(service.service_id)}>Take a customer call</Button>
    </Stack>
  )
}

function approvalStatus(action) {
  if (action.sent_at) return 'Sent (simulated)'
  return action.status === 'pending_approval' ? 'Pending' : action.status === 'approved' ? 'Approved' : 'Rejected'
}

export function ApprovalsWorkspace({ actions, filter, onFilter, onOpen, leads, services }) {
  const shown = actions.filter((action) => filter === 'all' || action.status === filter)
    .sort((a, b) => b.created_at.localeCompare(a.created_at))

  return (
    <Stack gap="lg">
      <Title order={1}>Approvals</Title>
      <SegmentedControl className="queue-filters" value={filter} onChange={onFilter} data={APPROVAL_FILTERS} aria-label="Filter approvals" />
      <Paper withBorder className="console-panel">
        {shown.length ? shown.map((action) => {
          const person = leads.find((item) => item.lead_id === action.entity.lead_id)?.customer
            ?? services.find((item) => item.service_id === action.entity.service_id)?.customer
          return (
            <RecordRow key={action.action_id} recordId={'approvals-' + action.action_id}
              title={ACTION_LABELS[action.type] ?? action.type}
              context={[person?.name, action.action_id].filter(Boolean).join(' · ')}
              label={approvalStatus(action)} tone={action.status === 'approved' ? 'green' : 'gray'}
              onOpen={() => onOpen('approvals', action.action_id)} />
          )
        }) : <Text p="lg" c="dimmed">{filter === 'pending_approval' ? 'No approvals waiting.' : 'No matching approvals.'}</Text>}
      </Paper>
    </Stack>
  )
}

export function ApprovalDetail({ action, inventory, refresh, onError }) {
  return (
    <ActionCard
      action={action} inventory={inventory} onError={onError} inDrawer
      onApprove={async (id, revision) => { await api.approve(id, revision); await refresh() }}
      onEdit={async (id, revision, text, regenerate) => { await api.editDraft(id, revision, text, regenerate); await refresh() }}
      onSend={async (id, revision) => { await api.sendDraft(id, revision); await refresh() }}
      onReject={async (id, reason) => { await api.reject(id, reason); await refresh() }}
    />
  )
}
