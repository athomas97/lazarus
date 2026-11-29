// Which leads Clippy may contact, and which are going cold. Mirrors the orchestrator's pulse rules.
const AT_RISK = ['flatlining', 'dead']

export const canContact = (customer) =>
  Boolean(customer) && !customer.opted_out && customer.contact_preference !== 'do_not_contact'

export const isAtRisk = (lead) => AT_RISK.includes(lead.pulse) && canContact(lead.customer)
