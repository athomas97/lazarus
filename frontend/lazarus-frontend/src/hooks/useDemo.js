import { useCallback, useEffect, useRef, useState } from 'react'
import { SCRIPTS } from '../mock/demoData.js'

const STEP_MS = 700
const INITIAL = { tab: 'pulse', j: 0, m: 0, log: [], resets: 0 }

// Drives the scripted demo: plays agent steps into the activity log on a timer
// and advances the Jake (`j`) and Maria (`m`) stories.
export function useDemo() {
  const [state, setState] = useState(INITIAL)
  const timers = useRef([])
  const nextId = useRef(0)

  useEffect(() => () => timers.current.forEach(clearTimeout), [])

  const play = useCallback((steps) => {
    steps.forEach((s, i) => {
      const t = setTimeout(() => {
        setState((st) => ({ ...st, ...s.set, log: [...st.log, { ...s, id: nextId.current++ }] }))
      }, STEP_MS * (i + 1))
      timers.current.push(t)
    })
  }, [])

  const { j, m } = state

  const setTab = useCallback((tab) => setState((st) => ({ ...st, tab })), [])

  const reviveJake = () => {
    if (j > 0) return
    setState((st) => ({ ...st, j: 1 }))
    play(SCRIPTS.reviveJake)
  }

  const approveJake = () => {
    if (j !== 3) return
    setState((st) => ({ ...st, j: 4 }))
    play(SCRIPTS.approveJake)
  }

  const findParts = () => {
    setState((st) => ({ ...st, tab: 'service' }))
    if (m > 0) return
    setState((st) => ({ ...st, m: 1 }))
    play(SCRIPTS.findParts)
  }

  const reserveDonor = () => {
    if (m !== 2) return
    setState((st) => ({ ...st, m: 3 }))
    play(SCRIPTS.reserveDonor)
  }

  const reset = () => {
    timers.current.forEach(clearTimeout)
    timers.current = []
    // Bumping `resets` lets components keyed on it (e.g. the ask box) start fresh.
    setState((st) => ({ ...INITIAL, resets: st.resets + 1 }))
  }

  return { ...state, setTab, reviveJake, approveJake, findParts, reserveDonor, reset }
}
