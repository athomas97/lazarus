import { useState } from 'react'
import { api } from '../api.js'
import ActionCard from './ActionCard.jsx'
import { money, vehicleName } from '../format.js'
import { AsyncButton, Empty, Pill, PulsePill } from './common.jsx'

const FILTERS = [
  ['pending_approval', 'Pending'],
  ['approved', 'Approved'],
  ['rejected', 'Rejected'],
  ['all', 'All'],
]

export function ApprovalsView({ actions, inventory, onChange, onError, initialFilter = 'pending_approval' }) {
  const [filter, setFilter] = useState(initialFilter)
  const shown = [...actions]
    .filter((a) => filter === 'all' || a.status === filter)
    .sort((a, b) => b.created_at.localeCompare(a.created_at))
  return (
    <section>
      <div className="toolbar">
        <div className="segmented" role="tablist" aria-label="Filter actions">
          {FILTERS.map(([key, label]) => (
            <button
              key={key}
              role="tab"
              aria-selected={filter === key}
              className={filter === key ? 'active' : ''}
              onClick={() => setFilter(key)}
            >
              {label}
              <span className="count">
                {key === 'all' ? actions.length : actions.filter((a) => a.status === key).length}
              </span>
            </button>
          ))}
        </div>
      </div>
      {shown.length === 0 ? (
        <Empty>
          {filter === 'pending_approval'
            ? 'Nothing waiting. Revive a lead or flag a delayed parts order to put the agents to work.'
            : 'No actions here yet.'}
        </Empty>
      ) : (
        <div className="stack">
          {shown.map((a) => (
            <ActionCard
              key={a.action_id}
              action={a}
              inventory={inventory}
              onError={onError}
              onApprove={async (id, revision) => {
                await api.approve(id, revision)
                await onChange()
              }}
              onEdit={async (id, revision, text, regenerate) => {
                await api.editDraft(id, revision, text, regenerate)
                await onChange()
              }}
              onSend={async (id, revision) => {
                await api.sendDraft(id, revision)
                await onChange()
              }}
              onReject={async (id, reason) => {
                await api.reject(id, reason)
                await onChange()
              }}
            />
          ))}
        </div>
      )}
    </section>
  )
}

function ReplyBox({ lead, onChange, onError }) {
  const [text, setText] = useState('')
  return (
    <form className="inline-form" onSubmit={(e) => e.preventDefault()}>
      <input
        aria-label={`Reply from ${lead.customer?.name}`}
        placeholder='Customer replies… e.g. "Saturday?"'
        value={text}
        onChange={(e) => setText(e.target.value)}
      />
      <AsyncButton
        disabled={!text.trim()}
        onError={onError}
        onClick={async () => {
          await api.reply(lead.lead_id, text.trim())
          setText('')
          await onChange()
        }}
      >
        Send reply
      </AsyncButton>
    </form>
  )
}

export function LeadsView({ leads, inventory, onChange, onError }) {
  return (
    <section className="lz-card lz-section" aria-labelledby="lead-pulse-title">
      <div className="lz-section-head">
        <div>
          <h2 id="lead-pulse-title" className="lz-h2">Lead pulse</h2>
          <p className="small muted">Lead health by time since last contact</p>
        </div>
        <AsyncButton
          variant="primary"
          onError={onError}
          onClick={async () => {
            await api.scanLeads()
            await onChange()
          }}
        >
          Run pulse scan
        </AsyncButton>
      </div>
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th>Lead</th>
              <th>Customer</th>
              <th>Pulse</th>
              <th>Last contact</th>
              <th>Interested in</th>
              <th>Tag</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {leads.map((l) => {
              const v = inventory[l.interested_vehicle_id]
              const canRevive = ['flatlining', 'dead'].includes(l.pulse)
              return (
                <tr key={l.lead_id} id={`leads-${l.lead_id}`} tabIndex={-1}>
                  <td className="mono">{l.lead_id}</td>
                  <td>
                    <div>{l.customer?.name}</div>
                    <div className="muted small">
                      {l.customer?.opted_out ? (
                        <Pill tone="muted">opted out</Pill>
                      ) : (
                        `prefers ${l.customer?.contact_preference}`
                      )}
                    </div>
                  </td>
                  <td>
                    <PulsePill pulse={l.pulse} />
                  </td>
                  <td>{l.days_since_contact} days ago</td>
                  <td>
                    {v ? (
                      <>
                        {vehicleName(v)}{' '}
                        {v.status !== 'available' && <Pill tone="alert">{v.status}</Pill>}
                      </>
                    ) : (
                      <span className="muted">—</span>
                    )}
                  </td>
                  <td>{l.tag ? <Pill tone={l.tag === 'hot' ? 'alert' : 'neutral'}>{l.tag}</Pill> : <span className="muted">—</span>}</td>
                  <td className="row-actions">
                    <AsyncButton
                      disabled={!canRevive}
                      title={canRevive ? 'Draft a follow-up' : 'Only flatlining or dead leads are revived'}
                      onError={onError}
                      onClick={async () => {
                        await api.revive(l.lead_id)
                        await onChange()
                      }}
                    >
                      Revive
                    </AsyncButton>
                    <ReplyBox lead={l} onChange={onChange} onError={onError} />
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}

export function ServiceView({ services, onChange, onError, onCall }) {
  return (
    <section className="stack">
      {services.map((s) => (
        <article key={s.service_id} id={`service-${s.service_id}`} tabIndex={-1} className="card service">
          <header className="action-head">
            <div className="action-title">
              <span className="mono action-id">{s.service_id}</span>
              <h3>
                {s.vehicle.year} {s.vehicle.make} {s.vehicle.model}
              </h3>
              <span className="chip">{s.customer?.name}</span>
            </div>
            <Pill tone={s.days_waiting >= 14 ? 'alert' : 'warn'}>waiting {s.days_waiting} days</Pill>
          </header>
          <p className="summary">
            {s.description} · part <span className="mono">{s.part_number}</span> · repair quote{' '}
            {money(s.repair_quote_total)} · contact by {s.customer?.contact_preference}
          </p>
          <footer className="action-foot">
            <AsyncButton
              variant="primary"
              onError={onError}
              onClick={async () => {
                await api.partsDelayed(s.service_id)
                await onChange()
              }}
            >
              Parts delayed: find a faster part
            </AsyncButton>
            <button className="btn btn-secondary" onClick={() => onCall(s.service_id)}>
              Take a customer call
            </button>
          </footer>
        </article>
      ))}
    </section>
  )
}
