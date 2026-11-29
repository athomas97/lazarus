import { smsBudget, smsBudgetLabel } from '../sms.js'
import { useState } from 'react'
import { ACTION_LABELS, money, time, vehicleName } from '../format.js'
import { AsyncButton, Pill } from './common.jsx'

const STATUS_TONE = { pending_approval: 'accent', approved: 'good', rejected: 'muted' }
const STATUS_LABEL = { pending_approval: 'Awaiting approval', approved: 'Approved', rejected: 'Rejected' }

function Vehicles({ ids, inventory }) {
  if (!ids?.length) return null
  return (
    <ul className="vehicle-list">
      {ids.map((id) => {
        const v = inventory[id]
        return (
          <li key={id}>
            <span className="mono">{id}</span> {v ? `${vehicleName(v)} · ${money(v.price)}` : '(not in inventory)'}
          </li>
        )
      })}
    </ul>
  )
}

function Recommendation({ action, inventory }) {
  const r = action.recommendation
  if (!r || r.recipients) return null
  switch (action.type) {
    case 'parts_recovery': {
      const source =
        r.source_type === 'donor_vehicle'
          ? `Donor vehicle ${r.donor_vehicle_id}`
          : `Supplier ${r.supplier_id} (${r.source_type === 'supplier_aftermarket' ? 'aftermarket' : 'new OEM'})`
      return (
        <div className="rec">
          <div className="stats">
            <div className="stat">
              <span className="stat-value">{r.estimated_days_saved}</span>
              <span className="stat-label">days sooner</span>
            </div>
            <div className="stat">
              <span className="stat-value">{money(r.estimated_savings)}</span>
              <span className="stat-label">saved on the part</span>
            </div>
            <div className="stat">
              <span className="stat-value">{r.eta_days}d</span>
              <span className="stat-label">ETA · {money(r.cost)}</span>
            </div>
          </div>
          <p className="rec-line">
            <strong>{source}</strong> in {r.location?.city}, {r.location?.region} · part{' '}
            <span className="mono">{r.part_id}</span> · {r.condition} · basis{' '}
            <span className="mono">{r.compatibility_basis}</span>
          </p>
          <div className="flags">
            {r.requires_technician_verification && <Pill tone="warn">Technician must verify fitment</Pill>}
            {r.requires_customer_disclosure && <Pill tone="warn">Disclose used part to customer</Pill>}
          </div>
        </div>
      )
    }
    case 'lead_followup':
      return (
        <div className="rec">
          <p className="rec-line">
            Send by <strong>{r.channel}</strong> · lead is <strong>{r.pulse}</strong>
          </p>
          <Vehicles ids={r.vehicle_ids} inventory={inventory} />
        </div>
      )
    case 'tradein_alert':
      return (
        <div className="rec">
          <ul className="reasons">
            {r.trigger_reasons?.map((x) => (
              <li key={x}>{x}</li>
            ))}
          </ul>
          <Vehicles ids={r.vehicle_ids} inventory={inventory} />
        </div>
      )
    case 'customer_update':
      return (
        <div className="rec">
          <p className="rec-line">
            Send by <strong>{r.channel}</strong>{r.related_action_id && (
              <> · goes with <span className="mono">{r.related_action_id}</span></>
            )}
          </p>
        </div>
      )
    default:
      return <pre className="mono small">{JSON.stringify(r, null, 2)}</pre>
  }
}

function GuardrailReport({ report, collapsed }) {
  if (!report?.length) return null
  const checks = (
      <ol>
        {report.map((a) => (
          <li key={a.attempt} className={a.passed ? 'gr-pass' : 'gr-fail'}>
            <span className="gr-head">
              <span aria-hidden="true">{a.passed ? '✓' : '✕'}</span> Attempt {a.attempt}:{' '}
              {a.passed ? 'passed' : `caught ${a.caught.length}`}
            </span>
            {a.caught.length > 0 && (
              <ul>
                {a.caught.map((c) => (
                  <li key={c}>{c}</li>
                ))}
              </ul>
            )}
          </li>
        ))}
      </ol>
  )
  return collapsed
    ? <details className="guardrails"><summary>Guardrail checks</summary>{checks}</details>
    : <div className="guardrails"><h4>Guardrail checks</h4>{checks}</div>
}

export default function ActionCard({ action, inventory, onApprove, onReject, onEdit, onSend, onError, inDrawer, onCall, serviceCalls = {} }) {
  const [rejecting, setRejecting] = useState(false)
  const [reason, setReason] = useState('')
  const [editMode, setEditMode] = useState(null)
  const [draftText, setDraftText] = useState('')
  const pending = action.status === 'pending_approval'
  const staffDraft = action.agent === 'staff_message_draft'
  const recipients = action.recommendation?.recipients
  const callContacts = action.recommendation?.call_contacts
  const isSms = staffDraft && (action.recommendation?.channel === 'sms' || recipients?.some((item) => item.channel === 'sms'))
  const budget = isSms ? smsBudget(action.draft_message ?? '') : null
  const editBudget = isSms && editMode === 'direct' ? smsBudget(draftText) : null
  return (
    <article id={inDrawer ? undefined : `approvals-${action.action_id}`} tabIndex={-1} className={`card action action-${action.type}${inDrawer ? ' drawer-action' : ''}`}>
      <header className="action-head">
        <div className="action-title">
          <span className="mono action-id">{action.action_id}</span>
          {!inDrawer && <h3>{ACTION_LABELS[action.type] ?? action.type}</h3>}
          {Object.entries(action.entity).map(([k, v]) => (
            <span key={k} className="chip mono" title={k}>
              {v}
            </span>
          ))}
        </div>
        <div className="action-meta">
          <Pill tone={STATUS_TONE[action.status]}>{STATUS_LABEL[action.status]}</Pill>
          {!inDrawer && <span className="muted small">
            {action.agent} · {time(action.created_at)}
          </span>}
        </div>
      </header>

      {action.reasoning_summary && <p className="summary">{action.reasoning_summary}</p>}
      {recipients && (
        <section aria-label="Message recipients">
          <strong>Send to · {recipients.length}</strong>
          <ul>{recipients.map((recipient) => (
            <li key={recipient.kind + ':' + recipient.id}>{recipient.name} · {recipient.channel}</li>
          ))}</ul>
        </section>
      )}
      {callContacts?.length > 0 && (
        <section aria-label="Separate calls">
          <strong>Call separately · {callContacts.length}</strong>
          <ul>{callContacts.map((contact) => {
            const call = serviceCalls[contact.service_id]
            return <li key={contact.customer_id}>
              {contact.name} · {call ? (call.ended ? 'Simulated call ended' : 'Simulated call in progress') : 'Call not started'}
              {contact.service_id && onCall && <button className="btn btn-ghost" onClick={() => onCall(contact.service_id)}>
                Open service call
              </button>}
            </li>
          })}</ul>
        </section>
      )}
      {action.draft_message && <blockquote className="draft">{action.draft_message}</blockquote>}
      {budget && <p className="small">{smsBudgetLabel(budget)}</p>}
      <Recommendation action={action} inventory={inventory} />
      <GuardrailReport report={action.guardrail_report} collapsed={inDrawer} />

      {action.decision_reason && <p className="muted small">Reason: {action.decision_reason}</p>}

      {pending && editMode && (
        <div className="stack">
          <textarea
            aria-label={editMode === 'rewrite' ? 'Requested revisions' : 'Customer message'}
            placeholder={editMode === 'rewrite' ? 'Example: make it shorter or change ETA to 3 days' : undefined}
            rows={4}
            maxLength={1000}
            value={draftText}
            onChange={(event) => setDraftText(event.target.value)}
          />
          {editBudget && <p className="small">{smsBudgetLabel(editBudget)}</p>}
          <footer className="action-foot">
            <AsyncButton variant="primary" onError={onError} disabled={!draftText.trim() || editBudget?.over} onClick={async () => {
              await onEdit(action.action_id, action.draft_revision, draftText.trim(), editMode === 'rewrite')
              setEditMode(null)
            }}>
              {editMode === 'rewrite' ? 'Revise draft' : 'Save edits'}
            </AsyncButton>
            <button className="btn btn-ghost" onClick={() => setEditMode(null)}>Cancel</button>
          </footer>
        </div>
      )}
      {pending && !editMode && (
        <footer className="action-foot">
          {rejecting ? (
            <form
              className="reject-form"
              onSubmit={(e) => {
                e.preventDefault()
              }}
            >
              <input
                autoFocus
                placeholder="Why reject this?"
                value={reason}
                onChange={(e) => setReason(e.target.value)}
              />
              <AsyncButton
                variant="danger"
                disabled={!reason.trim()}
                onError={onError}
                onClick={() => onReject(action.action_id, reason.trim())}
              >
                Reject
              </AsyncButton>
              <button type="button" className="btn btn-ghost" onClick={() => setRejecting(false)}>
                Cancel
              </button>
            </form>
          ) : (
            <>
              <AsyncButton variant="primary" onError={onError} disabled={budget?.over} onClick={() => onApprove(action.action_id, action.draft_revision)}>
                Approve
              </AsyncButton>
              {staffDraft && (
                <>
                  <button className="btn btn-ghost" onClick={() => { setDraftText(action.draft_message); setEditMode('direct') }}>
                    Edit message
                  </button>
                  {!recipients && <button className="btn btn-ghost" onClick={() => { setDraftText(''); setEditMode('rewrite') }}>Ask for edits</button>}
                </>
              )}
              <button className="btn btn-ghost" onClick={() => setRejecting(true)}>
                Reject…
              </button>
              <span className="muted small">Sending is simulated.</span>
            </>
          )}
        </footer>
      )}
      {action.sent_at && <footer className="action-foot">
        <Pill tone="good">Sent (simulated) · {new Date(action.sent_at).toLocaleString()}</Pill>
      </footer>}
      {staffDraft && action.status === 'approved' && !action.sent_at && (
        <footer className="action-foot">
          <AsyncButton variant="primary" onError={onError} disabled={budget?.over} onClick={() => onSend(action.action_id, action.draft_revision)}>
            Send (simulated)
          </AsyncButton>
        </footer>
      )}
    </article>
  )
}
