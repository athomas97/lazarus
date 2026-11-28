"""Single point of data access.

Loads the simulated JSON seed files once and exposes plain-dict lookups.
To move to the shared SQLite database later, re-implement the functions in
this module with the same signatures; nothing in matcher.py or server.py
needs to change.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).parent / "data"

Record = dict[str, Any]


def _load(filename: str, key: str) -> list[Record]:
    with open(DATA_DIR / filename, encoding="utf-8") as f:
        doc = json.load(f)
    if doc.get("simulated") is not True:
        raise ValueError(f"{filename} must be marked \"simulated\": true")
    return doc[key]


@lru_cache(maxsize=1)
def _tables() -> dict[str, dict[str, Record]]:
    def index(filename: str, key: str, id_field: str) -> dict[str, Record]:
        return {r[id_field]: r for r in _load(filename, key)}

    return {
        "parts": index("parts.json", "parts", "part_number"),
        "suppliers": index("suppliers.json", "suppliers", "supplier_id"),
        "compatibility": index("compatibility.json", "records", "record_id"),
        "donors": index("donor_vehicles.json", "donor_vehicles", "vehicle_id"),
        "orders": index("parts_orders.json", "orders", "service_id"),
    }


def get_part(part_number: str) -> Record | None:
    return _tables()["parts"].get(part_number)


def get_supplier(supplier_id: str) -> Record | None:
    return _tables()["suppliers"].get(supplier_id)


def get_donor_vehicle(vehicle_id: str) -> Record | None:
    return _tables()["donors"].get(vehicle_id)


def get_order(service_id: str) -> Record | None:
    return _tables()["orders"].get(service_id)


def list_orders() -> list[Record]:
    return list(_tables()["orders"].values())


def compatibility_records_for(part_number: str) -> list[Record]:
    return [r for r in _tables()["compatibility"].values() if r["part_number"] == part_number]
