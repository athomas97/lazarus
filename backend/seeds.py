"""
Fill the database with the demo story (Jake + Maria) and a few extra records.
Run:  python seeds.py     (deletes and recreates lazarus.db each time)
"""
from datetime import timedelta

from models import (
    Base, engine, utcnow, SessionLocal, create_tables,
    Customer, Employee, EmployeeRole, Vehicle, Lead, Message, ServiceRequest, Part, PartFitment, AgentAction,
    InventoryStatus, LeadStatus, LeadClass, LeadSource, PartSource, ServiceStatus, ApprovalStatus,
)

now = utcnow()
days_ago = lambda d: now - timedelta(days=d)

Base.metadata.drop_all(engine)
create_tables()

with SessionLocal() as db:
    # ---------- customers ----------
    jake = Customer(name="Jake Morrison", phone="555-0101", sms_opt_in=True)
    priya = Customer(name="Priya Shah", phone="555-0102", sms_opt_in=True)
    dana = Customer(name="Dana Lee", email="dana@example.com", contact_preferences="email", sms_opt_in=False)
    luis = Customer(name="Luis Ortega", phone="555-0104", sms_opt_in=True)
    maria = Customer(name="Maria Rossi", phone="555-0105", sms_opt_in=True)
    ken = Customer(name="Ken Ito", phone="555-0106", sms_opt_in=True)
    db.add_all([jake, priya, dana, luis, maria, ken])
    db.add(Employee(employee_number="E001", name="Alex Chen", role=EmployeeRole.sales))
    # ---------- vehicles ----------
    f150_2022 = Vehicle(vin="DEMO0000000000001", make="Ford", model="F-150", trim="XLT", year=2022,
                        mileage_km=38000, inventory_status=InventoryStatus.sold,
                        status_changed_at=now - timedelta(hours=1))       # sold 1 hour ago -> bait-and-switch catch
    f150_2021 = Vehicle(vin="DEMO0000000000002", make="Ford", model="F-150", trim="XLT", year=2021,
                        mileage_km=52000, inventory_status=InventoryStatus.for_sale)
    escape = Vehicle(vin="DEMO0000000000003", make="Ford", model="Escape", year=2024,
                     mileage_km=9000, inventory_status=InventoryStatus.for_sale)
    bronco = Vehicle(vin="DEMO0000000000004", make="Ford", model="Bronco Sport", year=2023,
                     mileage_km=21000, inventory_status=InventoryStatus.for_sale)
    mustang = Vehicle(vin="DEMO0000000000005", make="Ford", model="Mustang", year=2020,
                      mileage_km=61000, inventory_status=InventoryStatus.for_sale)
    marias_car = Vehicle(vin="DEMO0000000000006", make="Alfa Romeo", model="Giulia", year=2017,
                         mileage_km=142000, inventory_status=InventoryStatus.customer_owned, owner=maria)
    donor = Vehicle(vin="DEMO0000000000007", make="Alfa Romeo", model="Giulia", year=2018,
                    mileage_km=168000, inventory_status=InventoryStatus.donor)   # trade-in headed to auction
    kens_car = Vehicle(vin="DEMO0000000000008", make="Ford", model="Edge", year=2019,
                       mileage_km=98000, inventory_status=InventoryStatus.customer_owned, owner=ken)
    db.add_all([f150_2022, f150_2021, escape, bronco, mustang, marias_car, donor, kens_car])

    # ---------- leads + messages ----------
    jake_lead = Lead(customer=jake, vehicle_interest=f150_2022, lead_class=LeadClass.purchase,
                     source=LeadSource.website, status=LeadStatus.interested,
                     created_at=days_ago(16), last_contact_at=days_ago(6))
    db.add_all([
        jake_lead,
        Lead(customer=priya, vehicle_interest=escape, lead_class=LeadClass.test_drive,
             source=LeadSource.phone, status=LeadStatus.new,
             created_at=days_ago(2), last_contact_at=now - timedelta(hours=2)),
        Lead(customer=dana, vehicle_interest=bronco, lead_class=LeadClass.browsing,
             source=LeadSource.walk_in, status=LeadStatus.closed,          # one-time browse
             created_at=days_ago(9), last_contact_at=days_ago(9)),
        Lead(customer=luis, vehicle_interest=mustang, lead_class=LeadClass.purchase,
             source=LeadSource.phone, status=LeadStatus.interested,
             created_at=days_ago(60), last_contact_at=days_ago(41)),
    ])

    db.add_all([
        Message(customer=jake, lead=jake_lead, direction="inbound", channel="sms",
                body="Is the 2022 F-150 XLT still available?", sent_at=days_ago(16)),
        Message(customer=jake, lead=jake_lead, direction="outbound", channel="sms",
                body="Yes it is! When can you come in?", sent_at=days_ago(15)),
        Message(customer=jake, lead=jake_lead, direction="inbound", channel="sms",
                body="Busy this week, will get back to you.", sent_at=days_ago(6)),
    ])

    # ---------- parts + reusability index ----------
    pn = "WR-GIULIA-DRV"   # demo part number: driver window regulator
    db.add_all([
        PartFitment(part_number=pn, make="Alfa Romeo", model="Giulia", year_from=2017, year_to=2019),
        Part(part_number=pn, name="Driver window regulator", source=PartSource.donor_vehicle,
             donor_vehicle=donor, location="Our lot", condition="used-good", lead_time_days=0, cost=120),
        Part(part_number=pn, name="Driver window regulator", source=PartSource.salvage_yard,
             location="Calgary, AB", condition="used-good", lead_time_days=2, cost=180),
        Part(part_number=pn, name="Driver window regulator", source=PartSource.new_oem,
             location="Italy", condition="new", lead_time_days=21, cost=410),
        # a safety-critical part the safety agent must never reuse
        Part(part_number="AIRBAG-GIULIA-DRV", name="Driver airbag module", source=PartSource.donor_vehicle,
             donor_vehicle=donor, location="Our lot", condition="used-good", lead_time_days=0,
             safety_critical=True),
    ])

    # ---------- service requests ----------
    maria_sr = ServiceRequest(customer=maria, vehicle=marias_car, description="Window regulator + scheduled service",
                              required_part_number=pn, repair_cost=3400, status=ServiceStatus.waiting_parts,
                              opened_at=days_ago(19))
    db.add(Lead(customer=maria, service_request=maria_sr, lead_class=LeadClass.repair,
                source=LeadSource.walk_in, status=LeadStatus.interested,
                created_at=days_ago(19), last_contact_at=days_ago(19)))
    db.add_all([
        maria_sr,
        ServiceRequest(customer=ken, vehicle=kens_car, description="Brake service",
                       repair_cost=650, status=ServiceStatus.in_progress, opened_at=days_ago(1)),
    ])

    db.add(AgentAction(agent_name="pulse", action_type="flag_lead",
                       recommendation="Demo seeded. Agents idle.", approval_status=ApprovalStatus.auto))
    db.commit()

print("Seeded lazarus.db")
