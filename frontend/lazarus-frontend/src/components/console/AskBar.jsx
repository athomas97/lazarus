import { useState } from 'react'
import { SUGGESTED_QUESTION } from '../../mock/demoData.js'

// Demo only: any question runs the Maria parts-recovery story.
export default function AskBar({ onAsk }) {
  const [q, setQ] = useState('')

  return (
    <form
      className="lz-ask lz-card"
      onSubmit={(e) => {
        e.preventDefault()
        onAsk(q)
      }}
    >
      <svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="#FF6B5E" strokeWidth="2" strokeLinecap="round">
        <rect x="9" y="3" width="6" height="11" rx="3" />
        <path d="M5 11a7 7 0 0 0 14 0M12 18v3" />
      </svg>
      <label htmlFor="askbox" className="lz-ask-label">
        Ask Lazarus
      </label>
      <input
        id="askbox"
        className="lz-input"
        value={q}
        onChange={(e) => setQ(e.target.value)}
        placeholder={`e.g. ${SUGGESTED_QUESTION}`}
      />
      <button type="button" className="lz-btn lz-btn-dashed" onClick={() => setQ(SUGGESTED_QUESTION)}>
        Try the Maria question
      </button>
      <button type="submit" className="lz-btn lz-btn-primary">
        Ask
      </button>
    </form>
  )
}
