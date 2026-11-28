
"""
Lazarus database models (SQLAlchemy 2.0).

Tables
------
customers        people the dealership talks to
vehicles         every car: for sale, sold, customer-owned, or a donor headed to auction
leads            a person who contacted us (call, walk-in, website): what they want + where they are
messages         every text/email/call with a timestamp (powers pulse + metrics)
service_requests a car in the shop and what it is waiting on
parts            physical parts we could use (from a donor car, salvage yard or supplier)
part_fitments    which make/model/years a part number fits (the reusability index)
agent_actions    every step an AI agent took, and whether a human approved it
api_credentials  AI provider settings (voice + text), with the API key encrypted
"""
from __future__ import annotations

import enum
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


class ServiceStatus(str, enum.Enum):
    waiting_parts = "waiting_parts"
    in_progress = "in_progress"
    ready = "ready"
    closed = "closed"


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
    lead_class: Mapped[LeadClass] = mapped_column(Enum(LeadClass))
    source: Mapped[LeadSource] = mapped_column(Enum(LeadSource))
    status: Mapped[LeadStatus] = mapped_column(Enum(LeadStatus), default=LeadStatus.new)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_contact_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    # pulse (healthy/weak/flatlining/dead) is CALCULATED from last_contact_at, not stored

    customer: Mapped[Customer] = relationship(back_populates="leads")
    vehicle_interest: Mapped[Optional[Vehicle]] = relationship()
    service_request: Mapped[Optional["ServiceRequest"]] = relationship()
    messages: Mapped[list["Message"]] = relationship(back_populates="lead")


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"))
    lead_id: Mapped[Optional[int]] = mapped_column(ForeignKey("leads.id"))
    service_request_id: Mapped[Optional[int]] = mapped_column(ForeignKey("service_requests.id"))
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
    status: Mapped[ServiceStatus] = mapped_column(Enum(ServiceStatus), default=ServiceStatus.in_progress)
    opened_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    reserved_part_id: Mapped[Optional[int]] = mapped_column(ForeignKey("parts.id"))
    # wait_days is CALCULATED from opened_at, not stored

    customer: Mapped[Customer] = relationship(back_populates="service_requests")
    vehicle: Mapped[Vehicle] = relationship()
    reserved_part: Mapped[Optional["Part"]] = relationship()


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

    donor_vehicle: Mapped[Optional[Vehicle]] = relationship(back_populates="donor_parts")


class PartFitment(Base):
    """The reusability index: which cars a part number fits."""
    __tablename__ = "part_fitments"

    id: Mapped[int] = mapped_column(primary_key=True)
    part_number: Mapped[str] = mapped_column(String(40), index=True)
    make: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(40))
    year_from: Mapped[int] = mapped_column(Integer)
    year_to: Mapped[int] = mapped_column(Integer)


class AgentAction(Base):
    __tablename__ = "agent_actions"

    id: Mapped[int] = mapped_column(primary_key=True)
    agent_name: Mapped[str] = mapped_column(String(40))        # pulse / parts / safety / customer / sales / self_check
    action_type: Mapped[str] = mapped_column(String(40))       # draft_message / find_parts / trade_in_alert ...
    lead_id: Mapped[Optional[int]] = mapped_column(ForeignKey("leads.id"))
    service_request_id: Mapped[Optional[int]] = mapped_column(ForeignKey("service_requests.id"))
    recommendation: Mapped[str] = mapped_column(Text)
    approval_status: Mapped[ApprovalStatus] = mapped_column(Enum(ApprovalStatus), default=ApprovalStatus.pending)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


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
DB_PATH = BASE_DIR / "lazarus.db"         # always backend/lazarus.db
DATABASE_URL = f"sqlite:///{DB_PATH}"     # swap for postgresql+psycopg://user:pass@host/db later
engine = create_engine(DATABASE_URL, echo=False)
SessionLocal = sessionmaker(bind=engine)


def create_tables() -> None:
    Base.metadata.create_all(engine)


if __name__ == "__main__":
    create_tables()
    print(f"Created tables in {DB_PATH}")
