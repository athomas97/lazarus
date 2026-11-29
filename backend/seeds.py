"""
Fill the database with the demo story and a few extra records.
Run:  python seeds.py     (deletes and recreates lazarus.db each time)

Demo story
----------
- Jake: asked about a 2022 F-150 that sold an hour ago -> self-check swaps in the 2021 F-150.
- Maria: car in the shop 19 days, waiting on a part from Italy -> donor part on our lot, trade-in alert.
- Dana: browsed a 2023 Bronco Sport (since sold). A similar 2022 Bronco Sport arrived today
  (same model, within 2 years, within 15% of the price) -> new-arrival email, waiting for approval.
All prices, VINs, phones and part numbers are made up for the demo.
"""
from datetime import timedelta

from models import (
    Base, engine, utcnow, SessionLocal, create_tables,
    Customer, Employee, EmployeeRole, Vehicle, Lead, Message, ServiceRequest, ServiceStatusChange,
    Part, AgentAction,
    InventoryStatus, LeadStatus, LeadClass, LeadSource, PartSource, ServiceStatus, ApprovalStatus,
    MessageType,
)

now = utcnow()
days_ago = lambda d: now - timedelta(days=d)

Base.metadata.drop_all(engine)
create_tables()

with SessionLocal() as db:
    # ---------- employees ----------
    alex = Employee(employee_number="E001", name="Alex Chen", role=EmployeeRole.sales)
    db.add(alex)

    # ---------- customers ----------
    jake = Customer(name="Jake Morrison", phone="555-0101", sms_opt_in=True)
    priya = Customer(name="Priya Shah", phone="555-0102", sms_opt_in=True)
    dana = Customer(name="Dana Lee", email="dana@example.com", contact_preferences="email", sms_opt_in=False)
    luis = Customer(name="Luis Ortega", phone="555-0104", sms_opt_in=True)
    maria = Customer(name="Maria Rossi", phone="555-0105", sms_opt_in=True)
    ken = Customer(name="Ken Ito", phone="555-0106", sms_opt_in=True)
    db.add_all([jake, priya, dana, luis, maria, ken])

    # ---------- vehicles: the 5 cars for sale ----------
    f150_2021 = Vehicle(vin="DEMO0000000000002", make="Ford", model="F-150", trim="XLT", year=2021,
                        mileage_km=52000, price=42900, arrived_at=days_ago(30),
                        inventory_status=InventoryStatus.for_sale)
    escape = Vehicle(vin="DEMO0000000000003", make="Ford", model="Escape", trim="SE", year=2024,
                     mileage_km=9000, price=33500, arrived_at=days_ago(12),
                     inventory_status=InventoryStatus.for_sale)
    mustang = Vehicle(vin="DEMO0000000000005", make="Ford", model="Mustang", trim="EcoBoost", year=2020,
                      mileage_km=61000, price=31900, arrived_at=days_ago(70),
                      inventory_status=InventoryStatus.for_sale)
    edge = Vehicle(vin="DEMO0000000000009", make="Ford", model="Edge", trim="SEL", year=2021,
                   mileage_km=74000, price=29900, arrived_at=days_ago(20),
                   inventory_status=InventoryStatus.for_sale)
    bronco_new = Vehicle(vin="DEMO0000000000010", make="Ford", model="Bronco Sport", trim="Big Bend", year=2022,
                         mileage_km=30000, price=34500, arrived_at=now - timedelta(hours=3),   # arrived today
                         inventory_status=InventoryStatus.for_sale)

    # ---------- vehicles: not for sale (needed by the story) ----------
    f150_2022 = Vehicle(vin="DEMO0000000000001", make="Ford", model="F-150", trim="XLT", year=2022,
                        mileage_km=38000, price=45500, arrived_at=days_ago(40),
                        inventory_status=InventoryStatus.sold,
                        status_changed_at=now - timedelta(hours=1))       # sold 1 hour ago -> bait-and-switch catch
    bronco_sold = Vehicle(vin="DEMO0000000000004", make="Ford", model="Bronco Sport", trim="Big Bend", year=2023,
                          mileage_km=21000, price=36800, arrived_at=days_ago(35),
                          inventory_status=InventoryStatus.sold, status_changed_at=days_ago(3))
    marias_car = Vehicle(vin="DEMO0000000000006", make="Alfa Romeo", model="Giulia", year=2017,
                         mileage_km=142000, inventory_status=InventoryStatus.customer_owned, owner=maria)
    donor = Vehicle(vin="DEMO0000000000007", make="Alfa Romeo", model="Giulia", year=2018,
                    mileage_km=168000, inventory_status=InventoryStatus.donor)   # trade-in headed to auction
    kens_car = Vehicle(vin="DEMO0000000000008", make="Ford", model="Edge", year=2019,
                       mileage_km=98000, inventory_status=InventoryStatus.customer_owned, owner=ken)
    db.add_all([f150_2021, escape, mustang, edge, bronco_new,
                f150_2022, bronco_sold, marias_car, donor, kens_car])

    # ---------- leads (all owned by Alex for now) ----------
    jake_lead = Lead(customer=jake, vehicle_interest=f150_2022, lead_class=LeadClass.purchase,
                     source=LeadSource.website, status=LeadStatus.interested, assigned_employee=alex,
                     created_at=days_ago(16), last_contact_at=days_ago(6))
    dana_lead = Lead(customer=dana, vehicle_interest=bronco_sold, lead_class=LeadClass.browsing,
                     source=LeadSource.walk_in, status=LeadStatus.closed, assigned_employee=alex,   # one-time browse
                     created_at=days_ago(9), last_contact_at=days_ago(9))
    db.add_all([
        jake_lead,
        dana_lead,
        Lead(customer=priya, vehicle_interest=escape, lead_class=LeadClass.test_drive,
             source=LeadSource.phone, status=LeadStatus.new, assigned_employee=alex,
             created_at=days_ago(2), last_contact_at=now - timedelta(hours=2)),
        Lead(customer=luis, vehicle_interest=mustang, lead_class=LeadClass.purchase,
             source=LeadSource.phone, status=LeadStatus.interested, assigned_employee=alex,
             created_at=days_ago(60), last_contact_at=days_ago(41)),
    ])

    db.add_all([
        Message(customer=jake, lead=jake_lead, message_type=MessageType.other, direction="inbound",
                channel="sms", body="Is the 2022 F-150 XLT still available?", sent_at=days_ago(16)),
        Message(customer=jake, lead=jake_lead, message_type=MessageType.follow_up, direction="outbound",
                channel="sms", body="Yes it is! When can you come in?", sent_at=days_ago(15)),
        Message(customer=jake, lead=jake_lead, message_type=MessageType.other, direction="inbound",
                channel="sms", body="Busy this week, will get back to you.", sent_at=days_ago(6)),
    ])

    # ---------- parts (each part says which cars it fits) ----------
    pn = "WR-GIULIA-DRV"   # demo part number: driver window regulator
    giulia_fit = dict(fits_make="Alfa Romeo", fits_model="Giulia", fits_year_from=2017, fits_year_to=2019)
    db.add_all([
        Part(part_number=pn, name="Driver window regulator", source=PartSource.donor_vehicle,
             donor_vehicle=donor, location="Our lot", condition="used-good", lead_time_days=0, cost=120,
             **giulia_fit),
        Part(part_number=pn, name="Driver window regulator", source=PartSource.salvage_yard,
             location="Calgary, AB", condition="used-good", lead_time_days=2, cost=180, **giulia_fit),
        Part(part_number=pn, name="Driver window regulator", source=PartSource.new_oem,
             location="Italy", condition="new", lead_time_days=21, cost=410, **giulia_fit),
        # a safety-critical part the safety agent must never reuse
        Part(part_number="AIRBAG-GIULIA-DRV", name="Driver airbag module", source=PartSource.donor_vehicle,
             donor_vehicle=donor, location="Our lot", condition="used-good", lead_time_days=0,
             safety_critical=True, **giulia_fit),
    ])

    # ---------- service requests + status history ----------
    maria_sr = ServiceRequest(customer=maria, vehicle=marias_car, description="Window regulator + scheduled service",
                              required_part_number=pn, repair_cost=3400, status=ServiceStatus.waiting_parts,
                              opened_at=days_ago(19))
    ken_sr = ServiceRequest(customer=ken, vehicle=kens_car, description="Brake service",
                            repair_cost=650, status=ServiceStatus.in_progress, opened_at=days_ago(1))
    db.add_all([maria_sr, ken_sr])
    db.add_all([
        ServiceStatusChange(service_request=maria_sr, status=ServiceStatus.dropped_off, changed_at=days_ago(19)),
        ServiceStatusChange(service_request=maria_sr, status=ServiceStatus.waiting_parts, changed_at=days_ago(18),
                            note="Window regulator backordered from Italy, ETA 21 days"),
        ServiceStatusChange(service_request=ken_sr, status=ServiceStatus.dropped_off, changed_at=days_ago(1)),
        ServiceStatusChange(service_request=ken_sr, status=ServiceStatus.in_progress,
                            changed_at=now - timedelta(hours=20)),
    ])
    maria_lead = Lead(customer=maria, service_request=maria_sr, lead_class=LeadClass.repair,
                      source=LeadSource.walk_in, status=LeadStatus.interested, assigned_employee=alex,
                      created_at=days_ago(19), last_contact_at=days_ago(19))
    db.add(maria_lead)

    # ---------- agent actions: drafts waiting for Alex's approval ----------
    db.add_all([
        AgentAction(agent_name="customer", action_type="draft_service_update", service_request=maria_sr,
                    lead=maria_lead, assigned_employee=alex, approval_status=ApprovalStatus.pending,
                    recommendation="SMS to Maria: Your Giulia is waiting on a part. We found one locally, "
                                   "so it can be ready Thursday. We'll text you when it's done."),
        AgentAction(agent_name="sales", action_type="draft_new_arrival",
                    lead=dana_lead, assigned_employee=alex, approval_status=ApprovalStatus.pending,
                    recommendation="EMAIL to Dana (no SMS consent): A 2022 Bronco Sport Big Bend just arrived, "
                                   "similar to the one you looked at. Want to see it?"),
    ])
    db.commit()

print("Seeded lazarus.db")
