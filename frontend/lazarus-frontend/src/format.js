// Display helpers shared by components.

export const money = (n) =>
  n == null ? '—' : `$${Number(n).toLocaleString('en-CA', { maximumFractionDigits: 2 })}`

export const time = (iso) =>
  new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })

export const vehicleName = (v) => (v ? `${v.year} ${v.make} ${v.model} ${v.trim ?? ''}`.trim() : '')

export const ACTION_LABELS = {
  lead_followup: 'Lead follow-up',
  parts_recovery: 'Parts recovery',
  customer_update: 'Customer update',
  tradein_alert: 'Trade-in alert',
}
