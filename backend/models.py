
"""
Lazarus database models (SQLAlchemy 2.0).

Tables
------
customers        people the dealership talks to
vehicles         every car: for sale, sold, customer-owned, or a donor headed to auction
leads            a person who contacted us (call, walk-in, website): what they want + where they are
messages         every text/email/call with a timestamp and type (powers pulse + metrics)
employees        dealership staff; leads and agent actions are assigned to them
service_requests a car in the shop and what it is waiting on
service_status_changes  history of each service status change (drives customer updates)
parts            parts we could use (donor car, salvage yard or supplier) + which cars they fit
agent_actions    every step an AI agent took, and whether a human approved it
api_credentials  AI provider settings (voice + text), with the API key encrypted
"""
from __future__ import annotations

import enum
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from sqlalchemy import (
    Boolean, DateTime, Enum, ForeignKey, Integer, Numeric, String, Text, create_engine
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from crypto import EncryptedString


def utcnow() -> datetime:
    """Current UTC time (naive, as SQLite stores it)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


# ---------- enums (fixed lists of allowed values) ----------

class InventoryStatus(str, enum.Enum):
    for_sale = "for_sale"
    sold = "sold"
    customer_owned = "customer_owned"   # a customer's own car (e.g. in for service)
    donor = "donor"                     # trade-in headed to auction, can give parts


class LeadClass(str, enum.Enum):        # WHAT the customer wants
    browsing = "browsing"
    test_drive = "test_drive"
    purchase = "purchase"
    repair = "repair"
    trade_in = "trade_in"


class LeadStatus(str, enum.Enum):       # WHERE the lead is
    new = "new"                         # just contacted us
    interested = "interested"           # showed interest -> keep following up
    closed = "closed"                   # one-time browsing, nothing to follow up
    won = "won"                         # bought / booked / traded in
    lost = "lost"                       # said no or bought elsewhere


class LeadSource(str, enum.Enum):       # HOW they contacted us
    phone = "phone"
    walk_in = "walk_in"
    website = "website"                 # only once they leave contact details

class EmployeeRole(str, enum.Enum):
    sales = "sales"
    service = "service"
    parts = "parts"
    manager = "manager"

class PartSource(str, enum.Enum):
    donor_vehicle = "donor_vehicle"     # pulled from a car on our lot
    salvage_yard = "salvage_yard"
    new_oem = "new_oem"                 # new from the manufacturer


class ServiceStatus(str, enum.Enum):     # the car's journey through the shop
    dropped_off = "dropped_off"
    waiting_parts = "waiting_parts"
    in_progress = "in_progress"
    ready = "ready"
    picked_up = "picked_up"


class MessageType(str, enum.Enum):      # what a customer message is about
    service_update = "service_update"   # status of their car in the shop
    follow_up = "follow_up"             # lead gone quiet
    trade_in = "trade_in"               # trade-in offer
    new_arrival = "new_arrival"         # a similar car just arrived
    other = "other"


class ApprovalStatus(str, enum.Enum):
    pending = "pending"
    approved = "approved"
    rejected = "rejected"
    auto = "auto"                       # no approval needed (e.g. a lookup)


# ---------- tables ----------

class Customer(Base):
    __tablename__ = "customers"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[Optional[str]] = mapped_column(String(30))
    email: Mapped[Optional[str]] = mapped_column(String(120))
    contact_preferences: Mapped[str] = mapped_column(String(10), default="sms")  # sms / email / call
    sms_opt_in: Mapped[bool] = mapped_column(Boolean, default=False)          # consent to be texted

    leads: Mapped[list["Lead"]] = relationship(back_populates="customer")
    vehicles: Mapped[list["Vehicle"]] = relationship(back_populates="owner")
    service_requests: Mapped[list["ServiceRequest"]] = relationship(back_populates="customer")

class Employee(Base):
    __tablename__ = "employees"

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_number: Mapped[str] = mapped_column(String(10), unique=True)   # e.g. "E001", from HR
    name: Mapped[str] = mapped_column(String(120))
    role: Mapped[EmployeeRole] = mapped_column(Enum(EmployeeRole))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)          # False when they leave

class Vehicle(Base):
    __tablename__ = "vehicles"

    id: Mapped[int] = mapped_column(primary_key=True)
    vin: Mapped[str] = mapped_column(String(17), unique=True)
    make: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(40))
    trim: Mapped[Optional[str]] = mapped_column(String(40))
    year: Mapped[int] = mapped_column(Integer)
    mileage_km: Mapped[Optional[int]] = mapped_column(Integer)
    price: Mapped[Optional[float]] = mapped_column(Numeric(10, 2))           # asking price (for_sale cars)
    arrived_at: Mapped[Optional[datetime]] = mapped_column(DateTime)         # when it joined our inventory
    inventory_status: Mapped[InventoryStatus] = mapped_column(Enum(InventoryStatus))
    status_changed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    owner_customer_id: Mapped[Optional[int]] = mapped_column(ForeignKey("customers.id"))

    owner: Mapped[Optional[Customer]] = relationship(back_populates="vehicles")
    donor_parts: Mapped[list["Part"]] = relationship(back_populates="donor_vehicle")


class Lead(Base):
    __tablename__ = "leads"

    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"))
    vehicle_interest_id: Mapped[Optional[int]] = mapped_column(ForeignKey("vehicles.id"))
    service_request_id: Mapped[Optional[int]] = mapped_column(ForeignKey("service_requests.id"))  # repair / trade-in leads
    assigned_employee_id: Mapped[Optional[int]] = mapped_column(ForeignKey("employees.id"))  # who owns this lead
    lead_class: Mapped[LeadClass] = mapped_column(Enum(LeadClass))
    source: Mapped[LeadSource] = mapped_column(Enum(LeadSource))
    status: Mapped[LeadStatus] = mapped_column(Enum(LeadStatus), default=LeadStatus.new)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_contact_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    # pulse (healthy/weak/flatlining/dead) is CALCULATED from last_contact_at, not stored

    customer: Mapped[Customer] = relationship(back_populates="leads")
    vehicle_interest: Mapped[Optional[Vehicle]] = relationship()
    service_request: Mapped[Optional["ServiceRequest"]] = relationship()
    assigned_employee: Mapped[Optional["Employee"]] = relationship()
    messages: Mapped[list["Message"]] = relationship(back_populates="lead")


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"))
    lead_id: Mapped[Optional[int]] = mapped_column(ForeignKey("leads.id"))
    service_request_id: Mapped[Optional[int]] = mapped_column(ForeignKey("service_requests.id"))
    message_type: Mapped[MessageType] = mapped_column(Enum(MessageType), default=MessageType.other)
    direction: Mapped[str] = mapped_column(String(10))        # inbound / outbound
    channel: Mapped[str] = mapped_column(String(10))          # sms / email / call
    body: Mapped[str] = mapped_column(Text)
    tag: Mapped[Optional[str]] = mapped_column(String(30))    # hot / not_interested (set by AI)
    sent_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    customer: Mapped[Customer] = relationship()
    lead: Mapped[Optional[Lead]] = relationship(back_populates="messages")


class ServiceRequest(Base):
    __tablename__ = "service_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"))
    vehicle_id: Mapped[int] = mapped_column(ForeignKey("vehicles.id"))
    description: Mapped[str] = mapped_column(String(200))
    required_part_number: Mapped[Optional[str]] = mapped_column(String(40))
    repair_cost: Mapped[Optional[float]] = mapped_column(Numeric(10, 2))
    status: Mapped[ServiceStatus] = mapped_column(Enum(ServiceStatus), default=ServiceStatus.dropped_off)
    opened_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    reserved_part_id: Mapped[Optional[int]] = mapped_column(ForeignKey("parts.id"))
    # wait_days is CALCULATED from opened_at, not stored

    customer: Mapped[Customer] = relationship(back_populates="service_requests")
    vehicle: Mapped[Vehicle] = relationship()
    reserved_part: Mapped[Optional["Part"]] = relationship()
    status_changes: Mapped[list["ServiceStatusChange"]] = relationship(
        back_populates="service_request", order_by="ServiceStatusChange.changed_at")


class ServiceStatusChange(Base):
    """One row each time a car moves to a new service status. Each change can trigger a
    customer update, which an employee must approve (see agent_actions)."""
    __tablename__ = "service_status_changes"

    id: Mapped[int] = mapped_column(primary_key=True)
    service_request_id: Mapped[int] = mapped_column(ForeignKey("service_requests.id"))
    status: Mapped[ServiceStatus] = mapped_column(Enum(ServiceStatus))
    changed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    note: Mapped[Optional[str]] = mapped_column(String(200))     # e.g. "part ordered from Italy, ETA 21 days"

    service_request: Mapped["ServiceRequest"] = relationship(back_populates="status_changes")


class Part(Base):
    __tablename__ = "parts"

    id: Mapped[int] = mapped_column(primary_key=True)
    part_number: Mapped[str] = mapped_column(String(40), index=True)
    name: Mapped[str] = mapped_column(String(80))
    source: Mapped[PartSource] = mapped_column(Enum(PartSource))
    donor_vehicle_id: Mapped[Optional[int]] = mapped_column(ForeignKey("vehicles.id"))  # only if source = donor
    location: Mapped[str] = mapped_column(String(80))          # "Our lot", "Calgary, AB", "Italy"
    condition: Mapped[str] = mapped_column(String(20))         # new / used-good / used-fair
    lead_time_days: Mapped[int] = mapped_column(Integer)       # 0 = today
    cost: Mapped[Optional[float]] = mapped_column(Numeric(10, 2))
    available: Mapped[bool] = mapped_column(Boolean, default=True)
    safety_critical: Mapped[bool] = mapped_column(Boolean, default=False)  # airbags, brakes... never reuse
    open_recall: Mapped[bool] = mapped_column(Boolean, default=False)
    # which cars this part fits (was the part_fitments table)
    fits_make: Mapped[str] = mapped_column(String(40))
    fits_model: Mapped[str] = mapped_column(String(40))
    fits_year_from: Mapped[int] = mapped_column(Integer)
    fits_year_to: Mapped[int] = mapped_column(Integer)

    donor_vehicle: Mapped[Optional[Vehicle]] = relationship(back_populates="donor_parts")


class AgentAction(Base):
    __tablename__ = "agent_actions"

    id: Mapped[int] = mapped_column(primary_key=True)
    agent_name: Mapped[str] = mapped_column(String(40))        # pulse / parts / safety / customer / sales / self_check
    action_type: Mapped[str] = mapped_column(String(40))       # draft_message / find_parts / trade_in_alert ...
    lead_id: Mapped[Optional[int]] = mapped_column(ForeignKey("leads.id"))
    service_request_id: Mapped[Optional[int]] = mapped_column(ForeignKey("service_requests.id"))
    assigned_employee_id: Mapped[Optional[int]] = mapped_column(ForeignKey("employees.id"))  # whose to-do list
    recommendation: Mapped[str] = mapped_column(Text)
    approval_status: Mapped[ApprovalStatus] = mapped_column(Enum(ApprovalStatus), default=ApprovalStatus.pending)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    lead: Mapped[Optional[Lead]] = relationship()
    service_request: Mapped[Optional[ServiceRequest]] = relationship()
    assigned_employee: Mapped[Optional[Employee]] = relationship()


class CredentialType(str, enum.Enum):
    text = "text"      # LLM for drafting, self-check, tagging
    voice = "voice"    # speech-to-text / text-to-speech


class ApiCredential(Base):
    """One AI provider configuration. api_key is encrypted at rest."""
    __tablename__ = "api_credentials"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(60), unique=True)          # e.g. "Main text model"
    description: Mapped[Optional[str]] = mapped_column(String(255))
    credential_type: Mapped[CredentialType] = mapped_column(Enum(CredentialType))
    model_name: Mapped[str] = mapped_column(String(100))                # e.g. the provider's model id
    base_url: Mapped[str] = mapped_column(String(255))                  # the provider's API endpoint
    api_key: Mapped[str] = mapped_column(EncryptedString)               # stored encrypted
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)      # the one the app should use
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


# ---------- connection ----------

BASE_DIR = Path(__file__).parent          # the folder models.py lives in (backend/)


def _database_url() -> str:
    """One shared database for the team tables and the parts-reuse pr_ tables.
    DATABASE_URL wins (relative sqlite paths resolve from the repo root, like parts-reuse);
    otherwise backend/lazarus.db. Swap for postgresql+psycopg://user:pass@host/db later."""
    url = (os.environ.get("DATABASE_URL") or "").strip()
    if not url:
        return f"sqlite:///{(BASE_DIR / 'lazarus.db').as_posix()}"
    if url.startswith("sqlite:///") and not Path(url[len("sqlite:///"):]).is_absolute():
        return f"sqlite:///{(BASE_DIR.parent / url[len('sqlite:///'):]).resolve().as_posix()}"
    return url


DATABASE_URL = _database_url()
DB_PATH = DATABASE_URL.removeprefix("sqlite:///")
engine = create_engine(DATABASE_URL, echo=False)
SessionLocal = sessionmaker(bind=engine)


def create_tables() -> None:
    Base.metadata.create_all(engine)


if __name__ == "__main__":
    create_tables()
    print(f"Created tables in {DB_PATH}")
