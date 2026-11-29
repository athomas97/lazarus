import { useState } from 'react'

const KEY = 'lazarus-guide-v2'

/** Small corner card that walks a first-time user (or a judge) through the demo, one step at a time. */
const GUIDE_STEPS = [
  { go: 'today', title: 'Start with today', text: 'The morning briefing lists what needs you. Open "Ask Clippy" (bottom right) and try the Giulia window regulator question.' },
  { go: 'leads', title: 'Win back cold leads', text: 'Press "Check all leads". Jake is going cold, so Clippy drafts a follow-up. The truck he wanted is sold, so the guardrail makes it offer an available one. Sam opted out and is never contacted.' },
  { go: 'leads', title: 'Log a reply', text: 'Open "Customer replied?" under Jake and type "Saturday?". His lead is tagged hot.' },
  { go: 'repairs', title: 'Unstick a repair', text: 'Maria\'s repair waits on a part. Press "Parts delayed: find a faster part". Clippy finds a donor part that is sooner and cheaper, and flags a trade-in.' },
  { go: 'approve', title: 'You approve every step', text: 'Nothing goes out on its own. Read each draft and its checks, then approve or reject it. Sending is simulated.' },
  { go: 'phone', title: 'Clippy calls you', text: 'Press "Demo phone call". Clippy phones the manager with the briefing (simulated unless phone calls are turned on).' },
  { go: 'parts', title: 'Reuse parts from trade-ins', text: 'Open the Parts reuse tab: 1 take in a car, 2 find a used part for a repair, 3 inbox for requests from other dealerships.' },
]

function load() {
  try {
    return JSON.parse(localStorage.getItem(KEY)) ?? { step: 0, open: true }
  } catch {
    return { step: 0, open: true }
  }
}

export default function Guide({ onGo }) {
  const [state, setState] = useState(load)
  const save = (next) => {
    setState(next)
    try {
      localStorage.setItem(KEY, JSON.stringify(next))
    } catch {
      /* private mode: the guide still works for this visit */
    }
  }
  if (!state.open) {
    return (
      <button type="button" className="guide-pill" onClick={() => save({ ...state, open: true })}>
        Show guide
      </button>
    )
  }
  const step = GUIDE_STEPS[state.step]
  const last = state.step === GUIDE_STEPS.length - 1
  return (
    <aside className="guide" aria-label="Guided demo">
      <div className="top">
        <span>Guide · step {state.step + 1} of {GUIDE_STEPS.length}</span>
        <button type="button" className="link" onClick={() => save({ ...state, open: false })}>Hide</button>
      </div>
      <div className="bar"><i style={{ width: `${((state.step + 1) / GUIDE_STEPS.length) * 100}%` }} /></div>
      <b className="title">{step.title}</b>
      <p>{step.text}</p>
      <div className="row">
        <button type="button" className="btn btn-secondary" onClick={() => onGo(step.go)}>Take me there</button>
        {state.step > 0 && (
          <button type="button" className="btn btn-ghost" onClick={() => save({ ...state, step: state.step - 1 })}>Back</button>
        )}
        <button
          type="button"
          className="btn btn-primary"
          onClick={() => {
            const next = last ? 0 : state.step + 1
            save({ ...state, step: next })
            onGo(GUIDE_STEPS[next].go)
          }}
        >
          {last ? 'Start over' : 'Next'}
        </button>
      </div>
    </aside>
  )
}
