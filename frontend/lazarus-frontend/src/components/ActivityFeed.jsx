import { useState } from 'react'
import { time } from '../format.js'

const KIND_LABEL = {
  event_received: 'event',
  llm_call: 'AI call',
  tool_call: 'tool',
  guardrail: 'guardrail',
  fallback: 'fallback',
  action_created: 'action',
  voice_session: 'voice',
  transcript: 'transcript',
  error: 'error',
}

export default function ActivityFeed({ events, connected }) {
  const [hideOrchestrator, setHideOrchestrator] = useState(false)
  const shown = [...events].reverse().filter((e) => !hideOrchestrator || e.agent !== 'orchestrator')
  return (
    <aside className="feed" aria-label="Agent activity">
      <header className="feed-head">
        <h2>
          Agent activity <span className={`live-dot ${connected ? 'on' : 'off'}`} aria-hidden="true" />
        </h2>
        <label className="toggle small">
          <input type="checkbox" checked={hideOrchestrator} onChange={(e) => setHideOrchestrator(e.target.checked)} />
          Hide orchestrator events
        </label>
      </header>
      {shown.length === 0 ? (
        <p className="empty">Every AI call, tool call and guardrail check shows up here as it happens.</p>
      ) : (
        <ol className="feed-list">
          {shown.map((e) => (
            <li key={e.id} className={`feed-item kind-${e.kind}`}>
              <div className="feed-meta">
                <span className="kind">{KIND_LABEL[e.kind] ?? e.kind}</span>
                <span className="agent">{e.agent}</span>
                <span className="muted">{time(e.ts)}</span>
              </div>
              <p className="feed-summary">{e.summary}</p>
              {(e.backend || e.duration_ms != null || Object.keys(e.entity).length > 0) && (
                <div className="feed-extra muted">
                  {Object.values(e.entity).join(' · ')}
                  {e.backend && <span> · {e.backend}</span>}
                  {e.duration_ms != null && <span> · {e.duration_ms} ms</span>}
                </div>
              )}
            </li>
          ))}
        </ol>
      )}
    </aside>
  )
}
