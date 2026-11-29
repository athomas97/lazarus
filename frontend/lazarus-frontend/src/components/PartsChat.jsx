import { useEffect, useRef, useState } from 'react'
import { api } from '../api.js'

const EXAMPLE = 'Need a driver-side window regulator for a Giulia.'

export default function PartsChat({ onReview }) {
  const [question, setQuestion] = useState('')
  const [messages, setMessages] = useState([])
  const [loading, setLoading] = useState(false)
  const [context, setContext] = useState(null)
  const feed = useRef(null)

  useEffect(() => {
    if (feed.current) feed.current.scrollTop = feed.current.scrollHeight
  }, [messages, loading])

  async function ask(text) {
    if (loading || !text.trim()) return
    setQuestion('')
    setLoading(true)
    setMessages((previous) => [...previous, { role: 'You', text: text.trim() }])
    try {
      const result = await api.askParts(text.trim(), context)
      setContext(result.context)
      setMessages((previous) => [...previous, {
        role: 'Lazarus', text: result.answer, source: result.interpreted_by, actionId: result.action_id,
      }])
    } catch {
      setMessages((previous) => [...previous, { role: 'Lazarus', text: 'I couldn’t check inventory. Try again in a moment.' }])
    } finally {
      setLoading(false)
    }
  }

  return (
    <section className="card parts-chat" aria-labelledby="parts-chat-heading">
      <div className="parts-chat-heading">
        <h2 id="parts-chat-heading">Ask Lazarus</h2>
        {!!messages.length && (
          <button className="btn btn-ghost" disabled={loading} onClick={() => {
            setMessages([])
            setContext(null)
            setQuestion('')
          }}>
            New chat
          </button>
        )}
      </div>
      {messages.length ? (
        <div className="parts-chat-messages" ref={feed} role="log" aria-label="Parts conversation">
          {messages.map(({ role, text, source, actionId }, index) => (
            <div className={role === 'You' ? 'parts-chat-question' : 'parts-chat-answer'} key={index}>
              <strong className="small">{role}</strong>
              {source && <span className="parts-chat-source small muted">{actionId ? 'Draft' : source === 'nemotron' ? 'Nemotron' : 'Local lookup'}</span>}
              <p>{text}</p>
              {actionId && <button className="btn btn-ghost" onClick={() => onReview(actionId)}>Review {actionId}</button>}
            </div>
          ))}
          {loading && <p className="small muted" role="status">Checking inventory…</p>}
        </div>
      ) : (
        <>
          <p className="small muted">Ask about parts, vehicles, leads, repairs, or approvals.</p>
          <button className="btn btn-secondary parts-chat-example" onClick={() => void ask(EXAMPLE)}>
            {EXAMPLE}
          </button>
          <button className="btn btn-secondary parts-chat-example" onClick={() => void ask('Draft a message for S102. The part will arrive in 2 days.')}>
            Draft a two-day part update for S102
          </button>
        </>
      )}
      <form className="parts-chat-form" onSubmit={(event) => { event.preventDefault(); void ask(question) }}>
        <input
          aria-label="Ask a dealership question"
          placeholder="Ask a dealership question…"
          value={question}
          maxLength={300}
          onChange={(event) => setQuestion(event.target.value)}
        />
        <button type="submit" className="btn btn-primary" disabled={loading || !question.trim()}>Ask</button>
      </form>
    </section>
  )
}
