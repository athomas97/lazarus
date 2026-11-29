import { useEffect, useRef, useState } from 'react'
import { api } from '../api.js'

const DEMO_EMPLOYEE = 'priya' // the general manager: DEMO_MANAGER_PHONE is her number
const POLL_MS = 1500
const GIVE_UP_MS = 12 * 60 * 1000 // longer than LAZARUS_CALL_MAX_MINUTES

const OUTCOME = {
  completed: { text: 'Call finished', tone: 'good' },
  simulated: { text: 'Simulated call finished', tone: 'good' },
  no_answer: { text: 'No answer', tone: 'warn' },
  failed: { text: 'Call failed', tone: 'alert' },
}

/**
 * One click rings the demo manager's phone with her briefing (a simulated call when telephony is simulated).
 * The call runs in the background; this polls the call log for its result.
 */
export default function DemoCallButton({ telephony, recipient, onError, onOpenCalls }) {
  const [call, setCall] = useState(null) // { id, name, startedAt }
  const [result, setResult] = useState(null) // { text, tone }
  const [starting, setStarting] = useState(false)
  const alive = useRef(true)

  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])

  useEffect(() => {
    if (!call) return undefined
    let timer
    async function check() {
      try {
        const log = (await api.callLogs()).find((l) => l.call_id === call.id)
        if (!alive.current) return
        if (log) {
          setResult(OUTCOME[log.outcome] ?? { text: `Call ${log.outcome}`, tone: 'warn' })
          setCall(null)
          return
        }
        if (Date.now() - call.startedAt > GIVE_UP_MS) {
          setResult({ text: 'No result yet: check the Secretary tab', tone: 'warn' })
          setCall(null)
          return
        }
      } catch {
        /* the API may be restarting; keep polling */
      }
      timer = setTimeout(check, POLL_MS)
    }
    timer = setTimeout(check, POLL_MS)
    return () => clearTimeout(timer)
  }, [call])

  async function start() {
    setStarting(true)
    setResult(null)
    try {
      const employees = await api.employees()
      const who = employees.find((e) => e.employee_id === DEMO_EMPLOYEE)
      if (!who) throw new Error('No employees to call')
      if (telephony?.mode === 'twilio' && !who.has_phone) {
        throw new Error(`No phone number on file for ${who.name}. Set DEMO_MANAGER_PHONE in orchestrator/.env.`)
      }
      if (!who.preference?.consent_recorded_at) throw new Error('The demo manager has not opted into calls.')
      const started = await api.startCallNow(who.employee_id)
      setCall({ id: started.call_id, name: who.name.split(' ')[0], startedAt: Date.now() })
    } catch (e) {
      onError?.(e.message)
    } finally {
      setStarting(false)
    }
  }

  const live = telephony?.mode === 'twilio'
  const busy = starting || call !== null
  const unavailable = !recipient ? 'Waiting for the demo manager’s call settings.'
    : !recipient.preference?.consent_recorded_at ? 'The demo manager has not opted into calls.'
    : live && !recipient.has_phone ? 'No phone number is configured for the demo manager.' : ''
  return (
    <span className="demo-call">
      <button
        type="button"
        className="btn btn-primary"
        onClick={start}
        disabled={busy || Boolean(unavailable)}
        title={live ? 'Rings the demo manager’s phone with her briefing' : 'Simulated: runs the call without ringing a phone'}
      >
        {busy ? <span className="spinner" aria-hidden="true" /> : <span aria-hidden="true">☎</span>}
        {call ? `Calling ${call.name}…` : starting ? 'Starting…' : live ? 'Call me' : 'Simulate briefing call'}
      </button>
      <span className="small muted" aria-live="polite">
        {unavailable || (call
          ? live
            ? 'Pick up your phone'
            : 'Simulated call in progress'
          : result
            ? (
              <>
                <span className={`demo-call-${result.tone}`}>{result.text}</span>
                {onOpenCalls && (
                  <>
                    {' · '}
                    <button type="button" className="link-btn" onClick={onOpenCalls}>
                      View call
                    </button>
                  </>
                )}
              </>
            )
            : live
              ? 'Calls the configured number for ' + recipient.name
              : 'No phone rings (simulated)')}
      </span>
    </span>
  )
}
