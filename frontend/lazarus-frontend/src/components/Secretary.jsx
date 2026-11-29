import { useCallback, useEffect, useState } from 'react'
import { Alert, Button, Group, Modal, Stack, Text } from '@mantine/core'
import { smsBudget, smsBudgetLabel } from '../sms.js'
import DemoCallButton from './DemoCallButton.jsx'
import { api } from '../api.js'
import { AsyncButton, Empty, Pill } from './common.jsx'
import './Secretary.css'

const DAYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']
const DEPARTMENTS = ['management', 'sales', 'service', 'parts']
const STATUS_TONE = { blocked: 'alert', in_progress: 'good', todo: 'neutral', done: 'muted' }
const OUTCOME_TONE = { completed: 'good', simulated: 'warn', no_answer: 'alert', failed: 'alert' }

const when = (iso) =>
  new Date(iso).toLocaleString([], { weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })

/**
 * The voice secretary: who gets a briefing call and when, what the agent would say, what each team is working
 * on, the callbacks it scheduled, and every call it made. `tick` changes whenever the activity log moves,
 * so this view refreshes while a call is in progress.
 */
export default function Secretary({ smsEnabled, tick, telephony, onError }) {
  const [employees, setEmployees] = useState([])
  const [who, setWho] = useState('priya')
  const [briefing, setBriefing] = useState(null)
  const [team, setTeam] = useState(null)
  const [callbacks, setCallbacks] = useState([])
  const [logs, setLogs] = useState([])

  const load = useCallback(async () => {
    try {
      const [e, t, c, l] = await Promise.all([api.employees(), api.teamStatus(), api.callbacks(), api.callLogs()])
      setEmployees(e)
      setTeam(t)
      setCallbacks(c)
      setLogs(l)
    } catch (err) {
      onError(err.message)
    }
  }, [onError])

  useEffect(() => {
    load()
  }, [load, tick])

  useEffect(() => {
    if (!who) return
    api.briefing(who).then(setBriefing).catch(() => setBriefing(null))
  }, [who, tick])

  const employee = employees.find((e) => e.employee_id === who) ?? employees[0]
  const names = Object.fromEntries(employees.map((e) => [e.employee_id, e.name]))

  return (
    <section className="secretary">
      <div className="card">
        <h2 className="sec-title">Secretary briefing</h2>
        <Group align="start" mt="sm">
        {telephony && <DemoCallButton telephony={telephony}
          recipient={employees.find((item) => item.employee_id === 'priya')}
          onError={onError} onOpenCalls={() => {
            const history = document.getElementById('secretary-call-log')
            if (history) { history.open = true; history.scrollIntoView({ block: 'nearest' }) }
          }} />}
          {smsEnabled && <BriefingSms />}
        </Group>
      </div>
      <details className="secretary-options">
        <summary>Call another employee</summary>
      <div className="toolbar">
        <label className="field">
          <span>Employee</span>
          <select value={employee?.employee_id ?? ''} onChange={(e) => setWho(e.target.value)}>
            {employees.map((e) => (
              <option key={e.employee_id} value={e.employee_id}>
                {e.name} · {e.role}
              </option>
            ))}
          </select>
        </label>
        {telephony && (
          <span className="small muted">
            Quiet hours {telephony.quiet_hours[0]}–{telephony.quiet_hours[1]}
          </span>
        )}
        {employee && (
          <AsyncButton
            variant="primary"
            onError={onError}
            title="Phone this employee with their briefing right now"
            onClick={async () => {
              await api.callNow(employee.employee_id)
              await load()
            }}
          >
            Call {employee.name.split(' ')[0]} now
          </AsyncButton>
        )}
      </div>

      <div className="secretary-grid">
        {employee && <PreferenceCard key={employee.employee_id} employee={employee} onSaved={load} onError={onError} />}
        <BriefingCard briefing={briefing} />
      </div>

      </details>
      <details className="secretary-options">
        <summary>Teams and scheduled callbacks</summary>
      <h2 className="sec-title">What each team is working on</h2>
      <div className="team-grid">
        {team &&
          DEPARTMENTS.map((d) => <TeamCard key={d} department={d} info={team[d]} />)}
      </div>

      <h2 className="sec-title">Scheduled callbacks</h2>
      {callbacks.length === 0 ? (
        <Empty>No callbacks yet. Ask the secretary on a call: “Have Sam call Jake tomorrow at 10.”</Empty>
      ) : (
        <ul className="sec-list">
          {callbacks.map((c) => (
            <li key={c.callback_id} className="card">
              <div className="sec-row">
                <strong>{when(c.scheduled_for)}</strong>
                <Pill tone={c.kind === 'call_me_back' ? 'accent' : 'neutral'}>
                  {c.kind === 'call_me_back' ? 'Lazarus calls back' : 'Customer callback task'}
                </Pill>
                <Pill tone={c.status === 'scheduled' ? 'good' : 'muted'}>{c.status}</Pill>
              </div>
              <p>
                {c.kind === 'call_me_back'
                  ? `Lazarus phones ${c.assigned_to_name}`
                  : `${c.assigned_to_name} calls ${c.customer_name ?? 'the customer'}`}
                {' — '}
                {c.reason}
              </p>
              <p className="small muted">
                {c.callback_id} · created by {c.created_by === 'agent' ? 'the secretary' : names[c.created_by]}
                {c.source_call_id ? ` on ${c.source_call_id}` : ''}
              </p>
            </li>
          ))}
        </ul>
      )}

      </details>
      <details className="secretary-history" id="secretary-call-log">
        <summary>Call history{logs[0] ? ' · Latest: ' + logs[0].employee_name + ' (' + logs[0].outcome.replace('_', ' ') + ')' : ''}</summary>
      {logs.length === 0 ? (
        <Empty>No calls yet. Press “Call … now”.</Empty>
      ) : (
        <ul className="sec-list">
          {logs.map((l) => (
            <li key={l.call_id} className="card">
              <div className="sec-row">
                <strong>{l.employee_name}</strong>
                <span className="small muted">{when(l.started_at)}</span>
                <Pill tone={OUTCOME_TONE[l.outcome] ?? 'neutral'}>{l.outcome.replace('_', ' ')}</Pill>
                {l.callbacks_created.length > 0 && <Pill tone="accent">{l.callbacks_created.length} callbacks created</Pill>}
              </div>
              <p className="small muted mono">
                {l.call_id}
                {l.tools_used.length ? ` · tools: ${[...new Set(l.tools_used)].join(', ')}` : ''}
              </p>
              {l.transcript.length > 0 && (
                <details>
                  <summary>Transcript</summary>
                  <ul className="transcript">
                    {l.transcript.map((t, i) => (
                      <li key={i} className={`line line-${t.role}`}>
                        <span className="who">{t.role === 'assistant' ? 'Lazarus' : l.employee_name.split(' ')[0]}</span>
                        {t.text}
                      </li>
                    ))}
                  </ul>
                </details>
              )}
            </li>
          ))}
        </ul>
      )}
      </details>
    </section>
  )
}

function BriefingSms() {
  const [preview, setPreview] = useState(null)
  const [loading, setLoading] = useState(false)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  const [queued, setQueued] = useState(false)

  async function loadPreview() {
    setLoading(true)
    setError('')
    setQueued(false)
    try { setPreview(await api.previewBriefingSms()) }
    catch (err) { setError(err.message) }
    finally { setLoading(false) }
  }

  async function send() {
    setSending(true)
    setError('')
    try {
      await api.sendBriefingSms(preview.token)
      setPreview(null)
      setQueued(true)
    } catch (err) {
      setPreview(null)
      setError(err.message)
    } finally {
      setSending(false)
    }
  }

  return (
    <Stack gap={4}>
      <Button variant="default" loading={loading} onClick={loadPreview}>Text me the briefing</Button>
      {error && <Text size="sm" c="red" role="alert">{error}</Text>}
      {queued && <Text size="sm" role="status">SMS queued by Twilio.</Text>}
      <Modal opened={Boolean(preview)} onClose={() => { if (!sending) setPreview(null) }} title="Send briefing SMS"
        withCloseButton={!sending} closeOnClickOutside={!sending} closeOnEscape={!sending}>
        {preview && <Stack gap="sm">
          <Text size="sm">To the demo phone ending in {preview.recipient_last4}</Text>
          <Text>{preview.text}</Text>
          <Text size="sm" c="dimmed">{smsBudgetLabel(smsBudget(preview.text))}</Text>
          <Alert variant="light">Sends one real text through Twilio.</Alert>
          <Group justify="flex-end">
            <Button variant="default" disabled={sending} onClick={() => setPreview(null)}>Cancel</Button>
            <Button loading={sending} disabled={smsBudget(preview.text).over} onClick={send}>Send SMS</Button>
          </Group>
        </Stack>}
      </Modal>
    </Stack>
  )
}

function PreferenceCard({ employee, onSaved, onError }) {
  const p = employee.preference
  const [form, setForm] = useState({ enabled: p.enabled, slot: p.slot, time: p.time, days: p.days })
  const consented = Boolean(p.consent_recorded_at)
  const [consent, setConsent] = useState(false)
  const slotTimes = { morning: '08:00', afternoon: '13:00', evening: '17:30' }

  return (
    <div className="card pref">
      <h3>Call preference</h3>
      <label className="check">
        <input type="checkbox" checked={form.enabled} onChange={(e) => setForm({ ...form, enabled: e.target.checked })} />
        Phone {employee.name.split(' ')[0]} with a briefing
      </label>
      <div className="pref-row">
        <label className="field">
          <span>When</span>
          <select
            value={form.slot}
            onChange={(e) => {
              const slot = e.target.value
              setForm({ ...form, slot, time: slotTimes[slot] ?? form.time })
            }}
          >
            <option value="morning">Morning</option>
            <option value="afternoon">Afternoon</option>
            <option value="evening">Evening</option>
            <option value="custom">Custom time</option>
          </select>
        </label>
        <label className="field">
          <span>Local time ({employee.timezone})</span>
          <input type="time" value={form.time} onChange={(e) => setForm({ ...form, time: e.target.value, slot: 'custom' })} />
        </label>
      </div>
      <div className="days" role="group" aria-label="Days">
        {DAYS.map((d) => (
          <label key={d} className={form.days.includes(d) ? 'day on' : 'day'}>
            <input
              type="checkbox"
              checked={form.days.includes(d)}
              onChange={(e) =>
                setForm({ ...form, days: e.target.checked ? DAYS.filter((x) => x === d || form.days.includes(x)) : form.days.filter((x) => x !== d) })
              }
            />
            {d}
          </label>
        ))}
      </div>
      {consented ? (
        <p className="small muted">Consent recorded {new Date(p.consent_recorded_at).toLocaleDateString()}. Calls only go to people who opted in.</p>
      ) : (
        <label className="check small">
          <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} />
          {employee.name.split(' ')[0]} agrees to receive these calls (required before calls can be turned on)
        </label>
      )}
      {!employee.has_phone && telephonyNote}
      <AsyncButton
        variant="secondary"
        onError={onError}
        onClick={async () => {
          await api.setCallPreference(employee.employee_id, { ...form, ...(consent ? { consent: true } : {}) })
          await onSaved()
        }}
      >
        Save preference
      </AsyncButton>
    </div>
  )
}

const telephonyNote = (
  <p className="small muted">No phone number on file (set DEMO_MANAGER_PHONE in .env). Simulated calls still work.</p>
)

function BriefingCard({ briefing }) {
  if (!briefing) return <div className="card"><h3>What the briefing says</h3><Empty>Loading…</Empty></div>
  const c = briefing.counts
  const stats = [
    ['Hot leads', c.hot_leads],
    ['Parts orders delayed', c.parts_orders_delayed],
    ['Waiting for approval', c.actions_waiting_for_approval],
    ['Blocked work items', c.blocked_work_items],
    ["Today's callbacks", c.todays_callbacks],
  ]
  return (
    <div className="card">
      <h3>What the briefing says</h3>
      <div className="stat-row">
        {stats.map(([label, value]) => (
          <div key={label} className="stat">
            <strong>{value}</strong>
            <span className="small muted">{label}</span>
          </div>
        ))}
      </div>
      <p className="small muted">
        Leads: {Object.entries(c.leads_by_pulse).map(([k, v]) => `${v} ${k}`).join(', ')}
      </p>
      {briefing.top_attention.length === 0 ? (
        <p className="muted">Nothing needs attention.</p>
      ) : (
        <ol className="attention">
          {briefing.top_attention.map((t) => (
            <li key={t}>{t}</li>
          ))}
        </ol>
      )}
    </div>
  )
}

function TeamCard({ department, info }) {
  return (
    <div className="card team">
      <h3>
        {department} <span className="small muted">{info.open_items} open</span>
      </h3>
      {info.owners.length === 0 && <p className="small muted">No work items.</p>}
      {info.owners.map((o) => (
        <div key={o.owner_id} className="owner">
          <strong className="small">{o.owner}</strong>
          <ul>
            {o.items.map((i) => (
              <li key={i.work_id}>
                <Pill tone={STATUS_TONE[i.status]}>{i.status.replace('_', ' ')}</Pill> {i.title}
              </li>
            ))}
          </ul>
        </div>
      ))}
      {info.pending_approvals.length > 0 && (
        <div className="owner">
          <strong className="small">Waiting for approval</strong>
          <ul>
            {info.pending_approvals.map((p) => (
              <li key={p.action_id}>{p.summary}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}
