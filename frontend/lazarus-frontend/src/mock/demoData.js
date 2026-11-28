// Mock data for the Lazarus Console demo. Nothing here talks to the backend.
// `j` is the step of the Jake (lead revival) story, `m` the step of the Maria (parts) story.

export const AGENT_COLORS = {
  pulse: '#FF6B5E',
  inventory: '#8AB4F8',
  check: '#3CC6B0',
  parts: '#C3A6FF',
  safety: '#7FE0D0',
  customer: '#F2C14E',
  sales: '#FF9A90',
}

export const STATUS_COLORS = {
  healthy: '#3CC6B0',
  weak: '#F2C14E',
  critical: '#FF6B5E',
  dead: '#8A929C',
}

export const TABS = [
  { id: 'pulse', label: 'Lead pulse' },
  { id: 'service', label: 'Service bay' },
  { id: 'dash', label: 'Dashboard' },
]

export const SUGGESTED_QUESTION = "Maria's part is 3 weeks from Italy. What can we do?"

export function getLeads(j) {
  const jakeRevived = j >= 5
  return [
    { id: 'priya', name: 'Priya Shah', car: '2024 Escape', last: 'replied 2 hrs ago', status: 'Healthy', color: STATUS_COLORS.healthy },
    {
      id: 'jake',
      name: 'Jake Morrison',
      car: '2022 F-150 XLT',
      last: jakeRevived ? 'replied just now' : 'no reply in 6 days',
      status: jakeRevived ? 'Healthy' : 'Flatlining',
      color: jakeRevived ? STATUS_COLORS.healthy : STATUS_COLORS.critical,
      canRevive: j === 0,
    },
    { id: 'dana', name: 'Dana Lee', car: '2023 Bronco Sport', last: 'no reply in 3 days', status: 'Weak pulse', color: STATUS_COLORS.weak },
    { id: 'tom', name: 'Tom Becker', car: '2021 Explorer', last: 'opened email, no reply', status: 'Weak pulse', color: STATUS_COLORS.weak },
    { id: 'luis', name: 'Luis Ortega', car: '2020 Mustang', last: 'no contact in 41 days', status: 'Dead', color: STATUS_COLORS.dead },
  ]
}

export function getBay(m) {
  const fixed = m >= 3
  return [
    {
      id: 'maria',
      name: 'Maria Rossi',
      car: '2017 Giulia',
      job: 'window regulator + service, est. $3,400',
      wait: fixed ? 'Ready Thursday' : 'Waiting 19 days · Italy',
      color: fixed ? STATUS_COLORS.healthy : STATUS_COLORS.critical,
      canFind: m === 0,
    },
    { id: 'ken', name: 'Ken Ito', car: '2019 Edge', job: 'brake service', wait: 'In progress', color: STATUS_COLORS.healthy },
    { id: 'sara', name: 'Sara Kim', car: '2021 Escape', job: 'sensor replacement', wait: 'Part arrives tomorrow', color: STATUS_COLORS.weak },
  ]
}

export const PART_OPTIONS = [
  { id: 'donor', option: 'Donor car on our lot', source: '2018 Giulia trade-in, going to auction', ready: 'Today', readyTone: 'good', cost: '$180', safety: 'Cleared', best: true },
  { id: 'salvage', option: 'Salvage yard', source: 'Calgary, AB', ready: '2 days', readyTone: 'neutral', cost: '$265', safety: 'Cleared' },
  { id: 'oem', option: 'New from manufacturer', source: 'Italy, backordered', ready: '3 weeks', readyTone: 'bad', cost: '$612', safety: 'Cleared' },
]

export const TRADE_IN = {
  rep: 'Alex Chen',
  summary: 'Maria Rossi · 2017 Giulia · 142,000 km · repair estimate $3,400 · waited 19 days on parts',
  why: 'Why: repair cost is above the point where many owners start weighing a trade-in (Cox Automotive puts it near $3,195), and a long wait makes the conversation timely.',
  draft:
    'Draft for the rep: "Hi Maria, while your Giulia is with us, would it help to see what it is worth as a trade-in? No pressure, just so you have the option before the repair."',
}

export const JAKE_COPY = {
  firstDraft: 'Hi Jake, the 2022 F-150 XLT you asked about is still here. Want to come see it this week?',
  caughtTitle: 'Self-check caught a problem',
  caughtBody:
    'The 2022 F-150 XLT sold 1 hour ago. Sending this would be a bait and switch. Replaced with a similar truck that is on the lot.',
  fixedDraft:
    'Hi Jake, the 2022 F-150 you asked about just sold, sorry about that. We do have a 2021 F-150 XLT on the lot right now, very similar spec. Want to take it for a drive this week?',
  checks: ['In stock, VIN verified', 'No made-up price', 'Opted in to texts', 'Tone: no pressure'],
  reply: 'Oh nice. Can I see it Saturday morning?',
}

export const MARIA_TEXT =
  'Hi Maria, good news. We found the part you need locally, so your Giulia can be ready Thursday instead of in 3 weeks. We will text you when it is done.'

export function getStats(j, m) {
  return [
    { label: 'Leads revived', value: j >= 5 ? '1' : '0', note: 'Jake: flatlining to test drive' },
    { label: 'Days of waiting saved', value: m >= 3 ? '19' : '0', note: 'Donor part vs 3-week backorder' },
    { label: 'Donor parts reused', value: m >= 3 ? '1' : '0', note: 'From cars headed to auction' },
    { label: 'Trade-in alerts', value: m >= 4 ? '1' : '0', note: 'Service to sales handoff' },
  ]
}

// Scripted agent steps. `set` advances the story when that step lands.
const step = (agent, msg, color, set) => ({ agent, msg, color, set })
const C = AGENT_COLORS

export const SCRIPTS = {
  reviveJake: [
    step('Pulse agent', 'Jake Morrison is flatlining: 6 days with no reply.', C.pulse),
    step('Inventory agent', 'Jake asked about a 2022 F-150 XLT on Nov 12.', C.inventory),
    step('Writer agent', 'Drafted a personal follow-up.', C.inventory, { j: 2 }),
    step('Self-check', 'Blocked: that 2022 F-150 XLT sold 1 hour ago.', C.check),
    step('Self-check', 'Swapped in a 2021 F-150 XLT on the lot. VIN verified, opt-in OK, tone OK.', C.check, { j: 3 }),
  ],
  approveJake: [
    step('Customer agent', 'Text sent to Jake (simulated).', C.customer),
    step('Customer agent', 'Jake replied: "Can I see it Saturday morning?"', C.customer, { j: 5 }),
    step('Pulse agent', 'Tagged HOT. Jake is back to healthy.', C.pulse),
  ],
  findParts: [
    step('Parts agent', 'Maria Rossi needs a driver window regulator. Manufacturer: 3 weeks from Italy.', C.parts),
    step('Parts agent', 'Searched our lot, salvage yards and suppliers. 3 options found.', C.parts),
    step('Safety agent', 'Window regulator is not safety-critical. No open recall. All options cleared.', C.safety, { m: 2 }),
  ],
  reserveDonor: [
    step('Parts agent', 'Reserved part from the 2018 Giulia trade-in headed to auction.', C.parts),
    step('Customer agent', 'Texted Maria: ready Thursday instead of in 3 weeks.', C.customer),
    step('Sales agent', 'Older car, $3,400 repair, 19-day wait: trade-in alert sent to sales.', C.sales, { m: 4 }),
  ],
}
