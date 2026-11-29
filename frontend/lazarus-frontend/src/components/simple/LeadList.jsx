import { useState } from 'react'
import { api } from '../../api.js'
import { vehicleName } from '../../format.js'
import { AsyncButton, Pill, PulsePill } from '../common.jsx'
import { canContact, isAtRisk } from './leadRules.js'

function ReplyForm({ lead, onChange, onError }) {
  const [text, setText] = useState('')
  return (
    <form className="simple-inline" onSubmit={(e) => e.preventDefault()}>
      <input
        aria-label={`Reply from ${lead.customer?.name}`}
        placeholder='What did they say? e.g. "Saturday?"'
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
        Log reply
      </AsyncButton>
    </form>
  )
}

/** Leads as one simple list: the ones going cold first, one obvious button each. */
export default function LeadList({ leads, inventory, onChange, onError }) {
  const sorted = [...leads].sort((a, b) => Number(isAtRisk(b)) - Number(isAtRisk(a)) || b.days_since_contact - a.days_since_contact)
  return (
    <div className="simple-list">
      {sorted.map((lead) => {
        const car = inventory[lead.interested_vehicle_id]
        const risk = isAtRisk(lead)
        const blocked = !canContact(lead.customer)
        return (
          <article key={lead.lead_id} id={`leads-${lead.lead_id}`} tabIndex={-1} className={`card simple-row${risk ? ' is-risk' : ''}`}>
            <div className="simple-row-main">
              <div>
                <h3>
                  {lead.customer?.name ?? lead.lead_id}{' '}
                  {lead.tag && <Pill tone={lead.tag === 'hot' ? 'alert' : 'neutral'}>{lead.tag}</Pill>}
                </h3>
                <p className="sub">
                  {car ? vehicleName(car) : 'No car picked yet'}
                  {car && car.status !== 'available' && <> · <Pill tone="alert">{car.status}</Pill></>}
                  {' · '}last contact {lead.days_since_contact} {lead.days_since_contact === 1 ? 'day' : 'days'} ago
                </p>
              </div>
              <div className="simple-row-side">
                <PulsePill pulse={lead.pulse} />
                {blocked && <Pill tone="muted">opted out: never contacted</Pill>}
                {risk && (
                  <AsyncButton
                    variant="primary"
                    title="Clippy drafts a follow-up for you to approve"
                    onError={onError}
                    onClick={async () => {
                      await api.revive(lead.lead_id)
                      await onChange()
                    }}
                  >
                    Draft follow-up
                  </AsyncButton>
                )}
              </div>
            </div>
            {!blocked && (
              <details className="simple-more">
                <summary>Customer replied?</summary>
                <ReplyForm lead={lead} onChange={onChange} onError={onError} />
              </details>
            )}
          </article>
        )
      })}
    </div>
  )
}
