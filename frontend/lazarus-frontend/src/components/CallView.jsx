import { useEffect, useRef, useState } from 'react'
import { api } from '../api.js'
import { ACTION_LABELS } from '../format.js'
import { AsyncButton, Empty, Pill } from './common.jsx'

const OPENER = (s) =>
  `Hi, this is ${s?.customer?.name ?? 'a customer'}. Is there any news on my ${s?.vehicle?.make ?? ''} ${
    s?.vehicle?.model ?? ''
  }? My service number is ${s?.service_id}.`

/**
 * Text-mode service call: messages go to the voice agent's session as text input,
 * and its spoken replies come back as transcripts. (Audio streaming uses the WebSocket API.)
 */
export default function CallView({ services, serviceId, setServiceId, onChange, onError, calls, onCallChange }) {
  const [localCall, setLocalCall] = useState(null)
  const [text, setText] = useState('')
  const [waiting, setWaiting] = useState(false)
  const endRef = useRef(null)
  const service = services.find((s) => s.service_id === serviceId) ?? services[0]
  const call = calls ? calls[service?.service_id] : localCall
  const updateCall = onCallChange ?? ((_, value) => setLocalCall(value))
  const name = service?.customer?.name ?? 'Customer'

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  }, [call, waiting])

  async function say(message) {
    setWaiting(true)
    const id = service.service_id
    updateCall(id, { ...call, transcript: [...call.transcript, { role: 'user', text: message }] })
    try {
      updateCall(id, await api.sayToCall(call.call_id, message))
    } catch (e) {
      onError(e.message)
    } finally {
      setWaiting(false)
    }
  }

  const live = call && !call.ended

  return (
    <section className="call">
      <div className="toolbar">
        <label className="field">
          <span>Service request</span>
          <select
            value={service?.service_id ?? ''}
            disabled={live}
            onChange={(e) => { setServiceId(e.target.value); setText(''); setLocalCall(null) }}
          >
            {services.map((s) => (
              <option key={s.service_id} value={s.service_id}>
                {s.service_id} · {s.customer?.name} · {s.vehicle.make} {s.vehicle.model}
              </option>
            ))}
          </select>
        </label>
        {live ? (
          <AsyncButton
            variant="danger"
            onError={onError}
            onClick={async () => {
              updateCall(service.service_id, await api.endCall(call.call_id))
              await onChange()
            }}
          >
            End call
          </AsyncButton>
        ) : (
          <AsyncButton
            variant="primary"
            disabled={!service}
            onError={onError}
            onClick={async () => {
              const started = await api.startCall(service.service_id)
              updateCall(service.service_id, started)
              setText(OPENER(service))
            }}
          >
            {call ? 'Start another simulated call' : 'Start simulated call'}
          </AsyncButton>
        )}
      </div>

      {service && <p role="status">
        {name} · {live ? 'Simulated call in progress' : call?.ended ? 'Simulated call ended' : 'Ready to simulate a call'}
      </p>}
      <div className="card chat" aria-live="polite">
        {!call && (
          <Empty>
            Start a call to talk to the voice agent as the customer would. It identifies itself as an AI assistant,
            looks up the part with the same tools as the text agents, and never promises fitment.
          </Empty>
        )}
        {call?.transcript.map((m, i) => (
          <div key={i} className={`bubble bubble-${m.role}`}>
            <span className="bubble-role">{m.role === 'user' ? 'Customer' : 'Voice agent'}</span>
            {m.text}
          </div>
        ))}
        {waiting && (
          <div className="bubble bubble-assistant typing" aria-label="Voice agent is responding">
            <span />
            <span />
            <span />
          </div>
        )}
        {call?.ended && (
          <div className="call-summary">
            <h4>Call ended</h4>
            {call.violations.length ? (
              <ul className="violations">
                {call.violations.map((v) => (
                  <li key={v}>⚠ {v}</li>
                ))}
              </ul>
            ) : (
              <p>
                <Pill tone="good">Transcript check passed</Pill>
              </p>
            )}
            <p className="muted small">
              {call.actions.length
                ? `Created ${call.actions.map((a) => `${ACTION_LABELS[a.type]} ${a.action_id}`).join(', ')}. See Approvals.`
                : 'No new actions from this call.'}
            </p>
          </div>
        )}
        <div ref={endRef} />
      </div>

      {live && (
        <form
          className="inline-form composer"
          onSubmit={(e) => {
            e.preventDefault()
            if (text.trim() && !waiting) {
              say(text.trim())
              setText('')
            }
          }}
        >
          <input
            aria-label="Say to the voice agent"
            placeholder="Say something as the customer…"
            value={text}
            onChange={(e) => setText(e.target.value)}
            disabled={waiting}
          />
          <button className="btn btn-primary" disabled={!text.trim() || waiting}>
            Send
          </button>
        </form>
      )}
    </section>
  )
}
