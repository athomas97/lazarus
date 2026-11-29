import { useState } from 'react'

const KEY = 'lazarus-guide'

/** Small corner card that walks a first-time user (or a judge) through the demo, one step at a time. */
const GUIDE_STEPS = [
  { tab: 'today', title: 'Start with today', text: 'The morning briefing lists what needs you. Ask Clippy a question, e.g. the Giulia window regulator.' },
  { tab: 'leads', title: 'Win back cold leads', text: 'Press "Check all leads". Jake is going cold, so Clippy drafts a follow-up. The car he wanted is sold, so the guardrail makes it offer an available truck. Sam opted out and is never contacted.' },
  { tab: 'leads', title: 'Log a reply', text: 'Open "Customer replied?" under Jake and type "Saturday?". His lead is tagged hot.' },
  { tab: 'repairs', title: 'Unstick a repair', text: 'Maria\'s repair waits on a part. Press "Parts delayed: find a faster part". Clippy finds a donor part that is sooner and cheaper, and flags a trade-in.' },
  { tab: 'approve', title: 'You approve every step', text: 'Nothing goes out on its own. Read each draft and its checks, then approve or reject it. Sending is simulated.' },
  { tab: 'phone', title: 'Clippy calls your staff', text: 'Press "Demo phone call". Clippy phones the manager with the briefing (simulated unless phone calls are turned on).' },
  { tab: 'repairs', title: 'Reuse parts from trade-ins', text: 'Open the parts reuse app: take in a trade-in, find a used part first, and share parts with other dealerships.' },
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
        <button type="button" className="btn btn-secondary" onClick={() => onGo(step.tab)}>Take me there</button>
        {state.step > 0 && (
          <button type="button" className="btn btn-ghost" onClick={() => save({ ...state, step: state.step - 1 })}>Back</button>
        )}
        <button
          type="button"
          className="btn btn-primary"
          onClick={() => {
            const next = last ? 0 : state.step + 1
            save({ ...state, step: next })
            onGo(GUIDE_STEPS[next].tab)
          }}
        >
          {last ? 'Start over' : 'Next'}
        </button>
      </div>
    </aside>
  )
}
