import { useEffect, useRef, useState } from 'react'
import PartsChat from '../PartsChat.jsx'

/**
 * Ask Clippy as a pop-up chat, reachable from anywhere on the page. The chat stays mounted while closed,
 * so the conversation is still there when the employee opens it again.
 */
export default function ChatPopup({ onReview }) {
  const [open, setOpen] = useState(false)
  const panel = useRef(null)

  useEffect(() => {
    if (!open) return undefined
    panel.current?.querySelector('input')?.focus()
    const onKey = (e) => e.key === 'Escape' && setOpen(false)
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open])

  return (
    <>
      <div ref={panel} id="chat-popup" className="chat-popup" hidden={!open} role="dialog" aria-label="Ask Clippy">
        <button type="button" className="chat-popup-close" aria-label="Close chat" onClick={() => setOpen(false)}>
          ✕
        </button>
        <PartsChat
          onReview={(id) => {
            setOpen(false)
            onReview(id)
          }}
        />
      </div>
      <button
        type="button"
        className="chat-fab"
        aria-expanded={open}
        aria-controls="chat-popup"
        onClick={() => setOpen((o) => !o)}
      >
        {open ? 'Close chat' : '💬 Ask Clippy'}
      </button>
    </>
  )
}
