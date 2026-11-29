
"""
The queries the agents need. Run:  python queries.py   (after seed.py)
"""
from datetime import datetime

from sqlalchemy import select

from models import (
    SessionLocal, utcnow, Lead, LeadStatus, Vehicle, InventoryStatus, Part, PartFitment, ServiceRequest
)


def pulse(lead: Lead, now: datetime | None = None) -> str:
    """healthy / weak / flatlining / dead, from days since last contact."""
    now = now or utcnow()
    days = (now - (lead.last_contact_at or lead.created_at)).days
    if days <= 2:
        return "healthy"
    if days <= 4:
        return "weak"
    if days <= 14:
        return "flatlining"
    return "dead"


def leads_with_pulse(db):
    active = [LeadStatus.new, LeadStatus.interested]   # closed/won/lost leads have no pulse
    leads = db.scalars(select(Lead).where(Lead.status.in_(active))).all()
    return [(l.customer.name, l.lead_class.value, pulse(l)) for l in leads]


def self_check_vehicle(db, vehicle_id: int):
    """Bait-and-switch guard: is the car still for sale? If not, suggest a similar one."""
    car = db.get(Vehicle, vehicle_id)
    if car.inventory_status == InventoryStatus.for_sale:
        return "ok", car
    similar = db.scalars(
        select(Vehicle).where(
            Vehicle.make == car.make, Vehicle.model == car.model,
            Vehicle.inventory_status == InventoryStatus.for_sale,
        ).order_by(Vehicle.year.desc())
    ).first()
    return "sold", similar


def parts_options(db, service_request_id: int):
    """Reusability index: every safe, available part that fits this car, fastest first."""
    sr = db.get(ServiceRequest, service_request_id)
    car = sr.vehicle
    fits = db.scalars(
        select(PartFitment.part_number).where(
            PartFitment.make == car.make, PartFitment.model == car.model,
            PartFitment.year_from <= car.year, PartFitment.year_to >= car.year,
        )
    ).all()
    return db.scalars(
        select(Part).where(
            Part.part_number == sr.required_part_number,
            Part.part_number.in_(fits),
            Part.available.is_(True),
            Part.safety_critical.is_(False),   # safety agent rule
            Part.open_recall.is_(False),
        ).order_by(Part.lead_time_days)
    ).all()


def trade_in_candidates(db, min_cost: float = 3000, min_wait_days: int = 14):
    """Service customers with a big repair OR a long wait."""
    now = utcnow()
    out = []
    for sr in db.scalars(select(ServiceRequest)).all():
        wait = (now - sr.opened_at).days
        if (sr.repair_cost or 0) >= min_cost or wait >= min_wait_days:
            out.append((sr.customer.name, float(sr.repair_cost or 0), wait))
    return out


if __name__ == "__main__":
    with SessionLocal() as db:
        print("Lead pulse:", leads_with_pulse(db))

        jake_lead = db.scalars(select(Lead).join(Lead.customer).where(Lead.customer.has(name="Jake Morrison"))).one()
        status, car = self_check_vehicle(db, jake_lead.vehicle_interest_id)
        print("Self-check on Jake's truck:", status, "-> suggest", car.year, car.make, car.model, car.trim)

        maria_sr = db.scalars(select(ServiceRequest).where(ServiceRequest.required_part_number.is_not(None))).first()
        print("Parts for Maria:")
        for p in parts_options(db, maria_sr.id):
            print(f"   {p.source.value:14} {p.location:12} {p.lead_time_days:>2} days  ${p.cost}")

        print("Trade-in candidates:", trade_in_candidates(db))
