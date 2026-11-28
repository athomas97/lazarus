import { useState } from 'react'

export function Pill({ tone = 'neutral', children, title }) {
  return (
    <span className={`pill pill-${tone}`} title={title}>
      {children}
    </span>
  )
}

const PULSE_TONE = { healthy: 'good', weak: 'warn', flatlining: 'alert', dead: 'muted' }

export function PulsePill({ pulse }) {
  return (
    <Pill tone={PULSE_TONE[pulse] ?? 'neutral'}>
      <span className={`pulse-dot pulse-${pulse}`} aria-hidden="true" />
      {pulse}
    </Pill>
  )
}

/** A button that runs an async handler, shows progress, and reports errors via onError. */
export function AsyncButton({ onClick, onError, children, variant = 'secondary', disabled, title }) {
  const [busy, setBusy] = useState(false)
  async function handle() {
    setBusy(true)
    try {
      await onClick()
    } catch (e) {
      onError?.(e.message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <button className={`btn btn-${variant}`} onClick={handle} disabled={busy || disabled} title={title}>
      {busy && <span className="spinner" aria-hidden="true" />}
      {children}
    </button>
  )
}

export function Empty({ children }) {
  return <p className="empty">{children}</p>
}
