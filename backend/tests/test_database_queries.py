from datetime import datetime, timedelta, timezone

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from models import (
    AgentAction, ApiCredential, ApprovalStatus, Base, CredentialType, Customer, Employee, EmployeeRole, InventoryStatus,
    Part, PartSource, ServiceRequest, ServiceStatus, Vehicle,
)
from queries import employee_todo, is_similar, parts_options


@pytest.fixture
def db(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'rules.db').as_posix()}")
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            yield session
    finally:
        engine.dispose()


@pytest.mark.parametrize(("year", "price", "model", "expected"), [
    (2024, 23000, "F-150", True),
    (2020, 17000, "F-150", True),
    (2025, 20000, "F-150", False),
    (2022, 23001, "F-150", False),
    (2022, 16999, "F-150", False),
    (2022, None, "F-150", False),
    (2022, 20000, "Ranger", False),
])
def test_similar_vehicle_rules(year, price, model, expected):
    wanted = Vehicle(make="Ford", model="F-150", year=2022, price=20000)
    candidate = Vehicle(make="Ford", model=model, year=year, price=price)
    assert is_similar(candidate, wanted) is expected


def test_parts_options_filter_unsafe_or_incompatible_stock_and_sort_by_eta(db):
    customer = Customer(name="Test Customer")
    vehicle = Vehicle(vin="TEST0000000000001", make="Subaru", model="Outback", year=2018,
                      inventory_status=InventoryStatus.customer_owned)
    service = ServiceRequest(customer=customer, vehicle=vehicle, description="Replace alternator",
                             required_part_number="ALT-1", status=ServiceStatus.waiting_parts)
    db.add(service)

    def part(location, days, **overrides):
        values = dict(part_number="ALT-1", name="Alternator", source=PartSource.salvage_yard,
                      location=location, condition="used-good", lead_time_days=days, available=True,
                      fits_make="Subaru", fits_model="Outback", fits_year_from=2017, fits_year_to=2019)
        return Part(**(values | overrides))

    db.add_all([
        part("Supplier", 5), part("Partner lot", 2),
        part("Recalled", 0, open_recall=True), part("Safety critical", 0, safety_critical=True),
        part("Unavailable", 0, available=False), part("Wrong year", 0, fits_year_to=2017),
        part("Wrong model", 0, fits_model="Forester"), part("Wrong part", 0, part_number="ALT-2"),
    ])
    db.commit()
    assert [(p.location, p.lead_time_days) for p in parts_options(db, service.id)] == [
        ("Partner lot", 2), ("Supplier", 5),
    ]


def test_employee_todo_is_scoped_and_orders_pending_actions(db):
    alex = Employee(employee_number="TEST-1", name="Alex", role=EmployeeRole.sales)
    dana = Employee(employee_number="TEST-2", name="Dana", role=EmployeeRole.service)
    now = datetime(2026, 11, 28, tzinfo=timezone.utc)

    def action(employee, label, status=ApprovalStatus.pending, minutes_ago=0):
        return AgentAction(assigned_employee=employee, agent_name="demo", action_type="draft",
                           recommendation=label, approval_status=status,
                           created_at=now - timedelta(minutes=minutes_ago))

    db.add_all([
        action(alex, "later"), action(dana, "other employee"),
        action(alex, "approved", ApprovalStatus.approved),
        action(alex, "rejected", ApprovalStatus.rejected),
        action(alex, "earlier", minutes_ago=2),
    ])
    db.commit()
    assert [a.recommendation for a in employee_todo(db, alex.employee_number)] == ["earlier", "later"]
    assert employee_todo(db, "unknown") == []


def test_database_stores_api_key_encrypted(db, monkeypatch):
    monkeypatch.setenv("LAZARUS_SECRET_KEY", Fernet.generate_key().decode())
    dummy_key = "dummy-provider-secret-for-tests"
    credential = ApiCredential(name="Test provider", credential_type=CredentialType.text,
                               model_name="test-model", base_url="https://example.invalid/v1", api_key=dummy_key)
    db.add(credential)
    db.commit()
    stored = db.execute(text("SELECT api_key FROM api_credentials")).scalar_one()
    assert dummy_key not in stored
    assert credential.api_key == dummy_key
