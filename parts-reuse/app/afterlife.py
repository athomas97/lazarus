"""A trade-in's afterlife: where each of its parts went, the money recovered, and the
weight kept out of the landfill.

Weights and the scrap rate are rough, labeled estimates for a demo, not measured data.
"""

from __future__ import annotations

from . import catalog, images, market

# Rough typical weight of each part in kg (passenger cars). Estimates only.
PART_WEIGHT_KG = {
    "headlight_left": 4, "headlight_right": 4, "tail_light_left": 2, "tail_light_right": 2,
    "front_bumper": 6, "hood": 16, "door_front_left": 25, "door_front_right": 25,
    "mirror_left": 2, "mirror_right": 2, "tailgate": 20, "seat_front_left": 20, "seat_front_right": 20,
    "wheel": 10, "alternator": 6, "starter": 4, "water_pump": 2, "radiator": 6, "ac_compressor": 7,
    "turbocharger": 8, "transmission": 80, "engine_computer": 1, "head_unit": 2, "air_suspension": 6,
}
# Rough scrap value of a whole car sold by weight to a recycler (CAD per kg), and a typical curb weight.
SCRAP_RATE_PER_KG = 0.20
TYPICAL_CURB_WEIGHT_KG = 1600
ESTIMATE_NOTE = (f"Weights are rough typical values per part. Scrap value assumes a {TYPICAL_CURB_WEIGHT_KG:,} kg car "
                 f"at ${SCRAP_RATE_PER_KG:.2f}/kg.")

# fate -> does the part have a new life (counts toward money recovered and kg diverted)
_GONE = {"reused", "sold", "swapped"}


def weight(category: str) -> float:
    return float(PART_WEIGHT_KG.get(category, 5))


def _car(row) -> str:
    return f"{row['year']} {row['make']} {row['model']}"


def part_fate(conn, part: dict) -> dict:
    """Where one part went. Returns {fate, text, dealership}."""
    used = conn.execute(
        "SELECT r.year, r.make, r.model, r.dealership_id, d.name AS dealer, t.status AS trade_status "
        "FROM pr_approvals a JOIN pr_part_requests r ON r.id = a.request_id JOIN pr_dealerships d ON d.id = r.dealership_id "
        "LEFT JOIN pr_trade_requests t ON t.approval_id = a.id "
        "WHERE a.part_id = ? AND a.status = 'approved' ORDER BY a.id DESC", (part["id"],)).fetchall()
    for u in used:
        if u["trade_status"] in (None, "accepted"):
            return {"fate": "reused", "text": f"Repairing a {_car(u)} at {u['dealer']}", "dealership": u["dealer"]}
        if u["trade_status"] == "pending":
            return {"fate": "on_hold", "text": f"On hold for a {_car(u)} at {u['dealer']}", "dealership": u["dealer"]}

    deal = conn.execute(
        "SELECT t.kind, t.status, t.part_id, t.offered_part_id, a.name AS asker, o.name AS owner FROM pr_trade_requests t "
        "JOIN pr_dealerships a ON a.id = t.from_dealership_id JOIN pr_dealerships o ON o.id = t.to_dealership_id "
        "WHERE (t.part_id = ? OR t.offered_part_id = ?) AND t.status IN ('accepted', 'pending') "
        "ORDER BY t.status = 'accepted' DESC, t.id DESC", (part["id"], part["id"])).fetchone()
    if deal and deal["status"] == "accepted":
        if deal["offered_part_id"] == part["id"]:
            return {"fate": "swapped", "text": f"Swapped to {deal['owner']}", "dealership": deal["owner"]}
        verb = "Swapped to" if deal["kind"] == "trade" else "Sold to"
        return {"fate": "swapped" if deal["kind"] == "trade" else "sold", "text": f"{verb} {deal['asker']}",
                "dealership": deal["asker"]}
    if deal:
        return {"fate": "on_hold", "text": f"Requested by {deal['asker']}", "dealership": deal["asker"]}
    if part["status"] == "reserved":
        return {"fate": "on_hold", "text": "Reserved for a job", "dealership": None}
    return {"fate": "available", "text": "Waiting for a car that needs it" + (" (shared with partners)" if part["shared"] else ""),
            "dealership": None}


def vehicle_afterlife(conn, vehicle_id: int) -> dict | None:
    veh = conn.execute("SELECT v.*, d.name AS dealership_name FROM pr_vehicles v "
                       "JOIN pr_dealerships d ON d.id = v.dealership_id WHERE v.id = ?", (vehicle_id,)).fetchone()
    if veh is None:
        return None
    parts = []
    for p in conn.execute("SELECT * FROM pr_parts WHERE vehicle_id = ? ORDER BY id", (vehicle_id,)).fetchall():
        group = catalog.group_by_id(p["group_id"])
        fate = part_fate(conn, dict(p))
        parts.append({"part_id": p["id"], "name": group["name"], "category": group["category"],
                      "condition": p["condition"], "price": p["price"], "weight_kg": weight(group["category"]),
                      **fate, "new_life": fate["fate"] in _GONE})
    recovered = sum(p["price"] for p in parts if p["new_life"])
    potential = sum(p["price"] for p in parts if not p["new_life"])
    kg = sum(p["weight_kg"] for p in parts if p["new_life"])

    whole = None
    try:
        m = market.get_market_value(conn, veh["vin"], veh["mileage_km"])
        if m and m.get("success"):
            whole = {"source": "vinaudit", "type": m.get("type"), "value": m.get("average")}
    except market.MarketValueUnavailable:
        pass
    return {
        "vehicle": {
            **{k: veh[k] for k in ("id", "vin", "year", "make", "model", "trim", "mileage_km", "dealership_name")},
            "image_url": images.image_url_for(conn, veh["vin"]),
        },
        "parts": parts,
        "totals": {
            "parts_recorded": len(parts),
            "parts_with_new_life": sum(p["new_life"] for p in parts),
            "money_recovered": round(recovered, 2),
            "money_still_available": round(potential, 2),
            "kg_diverted": round(kg, 1),
            "scrap_value_estimate": round(TYPICAL_CURB_WEIGHT_KG * SCRAP_RATE_PER_KG, -1),
            "market_value": whole,
        },
        "estimate_note": ESTIMATE_NOTE,
    }


def dealership_totals(conn, dealership_id: int | None = None) -> dict:
    """kg diverted and money recovered (all dealerships if id is None).

    For one dealership, kg counts parts from its own trade-ins that found a new life, plus parts
    it reused from partner dealers' trade-ins. Money recovered counts its own trade-ins only.
    """
    sql = "SELECT id FROM pr_vehicles" + (" WHERE dealership_id = ?" if dealership_id else "")
    kg = money = 0.0
    for v in conn.execute(sql, (dealership_id,) if dealership_id else ()).fetchall():
        t = vehicle_afterlife_light(conn, v["id"])
        kg += t[0]
        money += t[1]
    if dealership_id:
        for r in conn.execute(
                "SELECT p.group_id FROM pr_approvals a JOIN pr_part_requests r ON r.id = a.request_id "
                "JOIN pr_parts p ON p.id = a.part_id JOIN pr_vehicles v ON v.id = p.vehicle_id "
                "LEFT JOIN pr_trade_requests t ON t.approval_id = a.id "
                "WHERE a.status = 'approved' AND r.dealership_id = ? AND v.dealership_id != ? "
                "AND (t.id IS NULL OR t.status = 'accepted')", (dealership_id, dealership_id)).fetchall():
            kg += weight(catalog.group_by_id(r["group_id"])["category"])
    return {"kg_diverted": round(kg, 1), "money_recovered": round(money, 2)}


def vehicle_afterlife_light(conn, vehicle_id: int) -> tuple[float, float]:
    """(kg diverted, money recovered) for one car, without the market value lookup."""
    kg = money = 0.0
    for p in conn.execute("SELECT * FROM pr_parts WHERE vehicle_id = ?", (vehicle_id,)).fetchall():
        if part_fate(conn, dict(p))["fate"] in _GONE:
            kg += weight(catalog.group_by_id(p["group_id"])["category"])
            money += p["price"]
    return kg, money
