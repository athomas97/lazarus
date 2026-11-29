"""Pydantic models for every tool output. These define the MCP output schemas."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel

DATA_DISCLAIMER = (
    "Simulated compatibility data for demo purposes. "
    "A qualified technician must verify fitment."
)


class Vehicle(BaseModel):
    year: int
    make: str
    model: str


class Location(BaseModel):
    city: str
    region: str
    country: str


class OrderSummary(BaseModel):
    order_id: str
    service_id: str
    customer_name: str
    vehicle: Vehicle
    part_number: str
    part_name: str
    supplier_id: str
    supplier_name: str
    supplier_country: str
    days_waiting: int
    eta_days_remaining: int
    repair_quote_total: float


class PartsOrder(OrderSummary):
    status: Literal["waiting", "delayed", "arrived"]
    ordered_on: date
    part_cost: float
    customer_contact_preference: Literal["sms", "email", "phone", "do_not_contact"]


class Fitment(BaseModel):
    year_from: int
    year_to: int
    make: str
    model: str


class Part(BaseModel):
    part_number: str
    name: str
    category: str
    oem_cost: float
    fits: list[Fitment]


class Compatibility(BaseModel):
    status: Literal["compatible_simulated"] = "compatible_simulated"
    basis: str
    """The compatibility record id this option is based on."""
    requires_technician_verification: Literal[True] = True


class PartOption(BaseModel):
    option_id: str
    source_type: Literal["supplier_new", "supplier_aftermarket", "donor_vehicle"]
    part_number: str
    part_name: str
    condition: Literal["new", "used"]
    supplier_id: str | None
    donor_vehicle_id: str | None
    location: Location
    eta_days: int
    cost: float
    compatibility: Compatibility
    requires_customer_disclosure: bool
    notes: str


class DonorVehicle(BaseModel):
    vehicle_id: str
    year: int
    make: str
    model: str
    vin_last6: str
    location: Location
    reason_unsellable: str
    status: Literal["available", "on_hold", "parted_out"]
    harvestable_parts: list[str]


class CurrentSource(BaseModel):
    source: str
    """Supplier name and country, e.g. 'Ricambi Torino OEM (IT)'."""
    eta_days_remaining: int
    cost: float


class RankedOption(PartOption):
    days_saved: int
    """Current ETA minus option ETA (positive = faster)."""
    cost_savings: float
    """Current cost minus option cost (positive = cheaper)."""


class RecoveryComparison(BaseModel):
    service_id: str
    part_number: str
    current: CurrentSource
    options: list[RankedOption]
    best_option_id: str | None
    summary: str
    requires_human_review: Literal[True] = True
    data_disclaimer: str = DATA_DISCLAIMER
