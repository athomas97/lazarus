"""Deterministic lookup, matching and ranking. All business logic lives here.

Pure functions over data_store; no I/O beyond the store, no randomness,
no clock, no network, no LLM.
"""

from __future__ import annotations

from parts import data_store
from parts.models import (
    Compatibility,
    CurrentSource,
    DonorVehicle,
    OrderSummary,
    Part,
    PartOption,
    PartsOrder,
    RankedOption,
    RecoveryComparison,
)

NO_FASTER_OPTION_SUMMARY = "No faster compatible option found. Keep the current order."


class UnknownIdError(LookupError):
    """Raised when a requested id does not exist in the data."""

    def __init__(self, kind: str, value: str):
        self.kind = kind
        self.value = value
        super().__init__(f"Unknown {kind} '{value}'")

    def __str__(self) -> str:  # LookupError would otherwise repr() the message
        return self.args[0]


# ---------------------------------------------------------------- lookups


def _require_supplier(supplier_id: str) -> dict:
    supplier = data_store.get_supplier(supplier_id)
    if supplier is None:
        raise UnknownIdError("supplier_id", supplier_id)
    return supplier


def get_part(part_number: str) -> Part:
    record = data_store.get_part(part_number)
    if record is None:
        raise UnknownIdError("part_number", part_number)
    return Part.model_validate(record)


def get_donor_vehicle(vehicle_id: str) -> DonorVehicle:
    record = data_store.get_donor_vehicle(vehicle_id)
    if record is None:
        raise UnknownIdError("vehicle_id", vehicle_id)
    return DonorVehicle.model_validate(record)


def get_parts_order(service_id: str) -> PartsOrder:
    order = data_store.get_order(service_id)
    if order is None:
        raise UnknownIdError("service_id", service_id)
    part = get_part(order["part_number"])
    supplier = _require_supplier(order["supplier_id"])
    return PartsOrder.model_validate(
        {
            **order,
            "part_name": part.name,
            "supplier_name": supplier["name"],
            "supplier_country": supplier["location"]["country"],
        }
    )


def list_delayed_orders(min_days_waiting: int = 7) -> list[OrderSummary]:
    """Open orders (not yet arrived) waiting >= min_days_waiting, longest wait first."""
    orders = [
        get_parts_order(o["service_id"])
        for o in data_store.list_orders()
        if o["status"] != "arrived" and o["days_waiting"] >= min_days_waiting
    ]
    orders.sort(key=lambda o: (-o.days_waiting, o.service_id))
    return [OrderSummary.model_validate(o.model_dump(include=set(OrderSummary.model_fields))) for o in orders]


# ---------------------------------------------------------------- matching


def _option_from_record(record: dict) -> PartOption | None:
    """Build an option from one compatibility record, or None if it is not usable."""
    source_type = record["source_type"]
    supplier_id = donor_id = None

    if source_type == "donor_vehicle":
        donor = data_store.get_donor_vehicle(record["donor_vehicle_id"])
        if donor is None:
            raise UnknownIdError("vehicle_id", record["donor_vehicle_id"])
        if donor["status"] != "available" or record["part_number"] not in donor["harvestable_parts"]:
            return None
        donor_id = donor["vehicle_id"]
        location = donor["location"]
    else:
        supplier = _require_supplier(record["supplier_id"])
        supplier_id = supplier["supplier_id"]
        location = supplier["location"]

    condition = record["condition"]
    return PartOption(
        option_id=f"OPT-{record['record_id']}",
        source_type=source_type,
        part_number=record["part_number"],
        part_name=record["part_name"],
        condition=condition,
        supplier_id=supplier_id,
        donor_vehicle_id=donor_id,
        location=location,
        eta_days=record["eta_days"],
        cost=record["cost"],
        compatibility=Compatibility(basis=record["record_id"]),
        requires_customer_disclosure=condition == "used" or source_type == "donor_vehicle",
        notes=record["notes"],
    )


def _sort_key(option: PartOption) -> tuple:
    return (option.eta_days, option.cost, option.option_id)


def find_compatible_parts(part_number: str, include_donor_vehicles: bool = True) -> list[PartOption]:
    """Every usable option backed by a compatibility record, fastest then cheapest first."""
    get_part(part_number)  # raises UnknownIdError for unknown parts
    options = []
    for record in data_store.compatibility_records_for(part_number):
        if record["source_type"] == "donor_vehicle" and not include_donor_vehicles:
            continue
        option = _option_from_record(record)
        if option is not None:
            options.append(option)
    return sorted(options, key=_sort_key)


# ---------------------------------------------------------------- ranking


def _money(amount: float) -> str:
    amount = round(amount, 2)
    return f"${amount:,.0f}" if amount == int(amount) else f"${amount:,.2f}"


def _days(n: int) -> str:
    return f"{n} day" if n == 1 else f"{n} days"


def _summary(best: RankedOption | None, current_eta: int) -> str:
    if best is None:
        return NO_FASTER_OPTION_SUMMARY
    if best.source_type == "donor_vehicle":
        who = f"Donor vehicle {best.donor_vehicle_id}"
    else:
        who = _require_supplier(best.supplier_id)["name"]
    if best.cost_savings > 0:
        money = f"saving {_money(best.cost_savings)}"
    elif best.cost_savings < 0:
        money = f"costing {_money(-best.cost_savings)} more"
    else:
        money = "at the same cost"
    return (
        f"{who} in {best.location.city} can supply {best.part_number} "
        f"in {_days(best.eta_days)} instead of {current_eta}, {money}."
    )


def compare_recovery_options(service_id: str) -> RecoveryComparison:
    order = get_parts_order(service_id)
    current_eta = order.eta_days_remaining
    current_cost = order.part_cost

    ranked = [
        RankedOption(
            **opt.model_dump(),
            days_saved=current_eta - opt.eta_days,
            cost_savings=round(current_cost - opt.cost, 2),
        )
        for opt in find_compatible_parts(order.part_number, include_donor_vehicles=True)
        # Rule 1: drop options that are neither faster nor cheaper.
        if opt.eta_days < current_eta or opt.cost < current_cost
    ]
    # Rule 2: eta asc, cost asc, option_id.
    ranked.sort(key=_sort_key)

    best = next((o for o in ranked if o.eta_days < current_eta), None)
    return RecoveryComparison(
        service_id=order.service_id,
        part_number=order.part_number,
        current=CurrentSource(
            source=f"{order.supplier_name} ({order.supplier_country})",
            eta_days_remaining=current_eta,
            cost=current_cost,
        ),
        options=ranked,
        best_option_id=best.option_id if best else None,
        summary=_summary(best, current_eta),
    )
