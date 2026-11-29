import { money, vehicleName } from '../../format.js'
import { Pill } from '../common.jsx'

/** Cars in stock, read from /api/inventory. */
export function StockTable({ inventory }) {
  if (!inventory.length) return <p className="muted">No cars loaded.</p>
  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr><th>Car</th><th>Price</th><th>Km</th><th>Where</th><th>Status</th></tr>
        </thead>
        <tbody>
          {inventory.map((v) => (
            <tr key={v.vehicle_id}>
              <td>{vehicleName(v)} <span className="muted small mono">{v.vehicle_id}</span></td>
              <td>{money(v.price)}</td>
              <td>{v.mileage_km?.toLocaleString('en-CA') ?? '—'}</td>
              <td>{v.location ?? '—'}</td>
              <td><Pill tone={v.status === 'available' ? 'good' : 'alert'}>{v.status}</Pill></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** Everyone the dealership is talking to, gathered from leads and open repairs. */
export function CustomerTable({ leads, services }) {
  const byId = new Map()
  for (const lead of leads) {
    if (!lead.customer) continue
    const row = byId.get(lead.customer.customer_id) ?? { customer: lead.customer, about: [] }
    row.about.push(`Lead ${lead.lead_id}`)
    byId.set(lead.customer.customer_id, row)
  }
  for (const s of services) {
    if (!s.customer) continue
    const row = byId.get(s.customer.customer_id) ?? { customer: s.customer, about: [] }
    row.about.push(`Repair ${s.service_id}`)
    byId.set(s.customer.customer_id, row)
  }
  const rows = [...byId.values()]
  if (!rows.length) return <p className="muted">No customers loaded.</p>
  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr><th>Customer</th><th>Contact by</th><th>Open items</th></tr>
        </thead>
        <tbody>
          {rows.map(({ customer, about }) => (
            <tr key={customer.customer_id}>
              <td>{customer.name}</td>
              <td>{customer.opted_out ? <Pill tone="muted">opted out</Pill> : customer.contact_preference}</td>
              <td className="small">{about.join(', ')}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
