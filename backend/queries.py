
"""
The queries the agents need. Run:  python queries.py   (after seeds.py)
"""
from datetime import datetime, timedelta

from sqlalchemy import select

from models import (
    SessionLocal, utcnow, Lead, LeadStatus, Vehicle, InventoryStatus, Part, ServiceRequest,
    AgentAction, ApprovalStatus, Employee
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
    return db.scalars(
        select(Part).where(
            Part.part_number == sr.required_part_number,
            Part.fits_make == car.make, Part.fits_model == car.model,
            Part.fits_year_from <= car.year, Part.fits_year_to >= car.year,
            Part.available.is_(True),
            Part.safety_critical.is_(False),   # safety agent rule
            Part.open_recall.is_(False),
        ).order_by(Part.lead_time_days)
    ).all()


# "Similar" car rule (business decision): same model, within YEAR_RANGE years, within PRICE_RANGE of the price
YEAR_RANGE = 2
PRICE_RANGE = 0.15   # +/- 15 %


def is_similar(car: Vehicle, wanted: Vehicle) -> bool:
    if car.make != wanted.make or car.model != wanted.model:
        return False
    if abs(car.year - wanted.year) > YEAR_RANGE:
        return False
    if car.price is None or wanted.price is None:
        return False
    return abs(float(car.price) - float(wanted.price)) <= PRICE_RANGE * float(wanted.price)


def new_arrival_matches(db, since_days: int = 1):
    """Cars that arrived recently and the leads (new / interested / closed) who wanted something similar."""
    cutoff = utcnow() - timedelta(days=since_days)
    arrivals = db.scalars(select(Vehicle).where(
        Vehicle.inventory_status == InventoryStatus.for_sale, Vehicle.arrived_at >= cutoff)).all()
    leads = db.scalars(select(Lead).where(
        Lead.status.in_([LeadStatus.new, LeadStatus.interested, LeadStatus.closed]),
        Lead.vehicle_interest_id.is_not(None))).all()
    return [(car, lead) for car in arrivals for lead in leads
            if lead.vehicle_interest_id != car.id and is_similar(car, lead.vehicle_interest)]


def employee_todo(db, employee_number: str):
    """Pending agent drafts waiting for this employee's approval."""
    return db.scalars(
        select(AgentAction).join(Employee, AgentAction.assigned_employee_id == Employee.id).where(
            Employee.employee_number == employee_number,
            AgentAction.approval_status == ApprovalStatus.pending,
        ).order_by(AgentAction.created_at)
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

        print("New arrivals matching a lead:")
        for car, lead in new_arrival_matches(db):
            print(f"   {car.year} {car.model} ${car.price:,.0f} -> {lead.customer.name} "
                  f"(wanted {lead.vehicle_interest.year} {lead.vehicle_interest.model} "
                  f"${lead.vehicle_interest.price:,.0f}, lead {lead.status.value})")

        print("Alex's to-do (E001):")
        for a in employee_todo(db, "E001"):
            print(f"   [{a.approval_status.value}] {a.action_type}: {a.recommendation[:60]}...")
