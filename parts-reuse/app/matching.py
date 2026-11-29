"""Find reusable parts from trade-in vehicles for a car that needs a repair.

Confidence is rule-based and explainable: every adjustment is listed in
``reasons`` so the employee can see why a match scored the way it did.
"""

from __future__ import annotations

import re

from . import catalog

CONFIRMED_BASE = 0.90
POSSIBLE_BASE = 0.50
UNLISTED_BASE = 0.65  # same make and model, but no fitment data: always "Check carefully"
UNLISTED_YEAR_STEP = 0.05  # per model year apart, up to 2 years
NETWORK_TRANSFER_COST = 60.0  # flat estimate for moving a part between dealerships (CAD)

_DISPLACEMENT = re.compile(r"(\d\.\d)\s*L", re.I)


def _engine_check(requires: str | None, engine: str | None) -> bool | None:
    """True/False if the engine clearly matches the requirement, None if unknown."""
    if not requires:
        return True
    want = _DISPLACEMENT.search(requires)
    if not want:
        return None  # trim/option requirement, needs a human
    if not engine:
        return None
    have = _DISPLACEMENT.search(engine)
    if not have:
        return None
    if have.group(1) != want.group(1):
        return False
    if "turbo" in requires.lower() and "turbo" not in engine.lower():
        return None
    return True


def build_checklist(group: dict, donor: dict, target: dict, possible: bool) -> list[str]:
    if group.get("generic"):
        return [f"Read the OEM part number on the part from the {donor['year']} {donor['make']} {donor['model']}",
                "Confirm it is the same number as the target car needs (VIN lookup in the OEM catalog). "
                "This car is not in our fitment table",
                *(["Inspect and bench test the part before install"] if group.get("mechanical") else []),
                *(["Book programming or immobilizer pairing after install"] if group.get("programming") else [])]
    items = [f"Compare the part label on the donor {donor['year']} {donor['make']} {donor['model']} "
             f"with the OEM part number for the target VIN"]
    if possible:
        items.append("This is not a listed fit. Confirm the part numbers are identical before approving")
    if group.get("requires"):
        items.append(f"Confirm on both vehicles: {group['requires']}")
    if group.get("mechanical"):
        items.append("Inspect and bench test the part before install")
    if group.get("programming"):
        items.append("Book programming or immobilizer pairing after install")
    return items


def score(group: dict, part: dict, donor: dict, target: dict, possible: bool) -> tuple[float, list[str]] | None:
    """Return (confidence, reasons) or None if the part clearly cannot fit."""
    if group.get("generic"):
        gap = abs(int(donor["year"]) - int(target["year"]))
        conf = UNLISTED_BASE - UNLISTED_YEAR_STEP * gap
        reasons = [f"Same make and model, {'same year' if not gap else f'{gap} model year(s) apart (-{UNLISTED_YEAR_STEP * gap:.2f})'}",
                   "Not in our fitment table: match the OEM part number before approving"]
    else:
        conf = POSSIBLE_BASE if possible else CONFIRMED_BASE
        reasons = ["Same generation, not a listed fit (-)" if possible else "Listed fit in interchange table"]

    for who, veh in (("donor", donor), ("target", target)):
        check = _engine_check(group.get("requires"), veh.get("engine"))
        if check is False:
            return None
        if check is None and group.get("requires"):
            conf -= 0.05
            reasons.append(f"Could not auto-verify '{group['requires']}' on {who} (-0.05)")

    if donor["make"].lower() != target["make"].lower():
        conf -= 0.03
        reasons.append(f"Cross-brand fit: shared component from a {donor['make']} {donor['model']} (-0.03)")
    elif donor["model"].lower() != target["model"].lower():
        conf -= 0.03
        reasons.append(f"Cross-model fit: {donor['model']} part on a {target['model']} (-0.03)")

    km = donor.get("mileage_km") or 0
    if group.get("mechanical") and km > 200_000:
        conf -= 0.20
        reasons.append(f"Donor has {km:,} km on a wear part (-0.20)")
    elif group.get("mechanical") and km > 150_000:
        conf -= 0.10
        reasons.append(f"Donor has {km:,} km on a wear part (-0.10)")

    if group.get("programming"):
        conf -= 0.05
        reasons.append("Needs programming after install (-0.05)")

    if part["condition"] == "C":
        conf -= 0.05
        reasons.append("Condition C, cosmetic or wear risk (-0.05)")

    return round(max(0.05, min(0.99, conf)), 2), reasons


def find_matches(db, target: dict, category: str, home_dealership_id: int, include_network: bool = True,
                 *, include_images: bool = True) -> list[dict]:
    """Rank available parts for ``target`` (year/make/model/trim/engine) in ``category``."""
    if include_images:
        from . import images

    confirmed = {g["id"]: g for g in catalog.groups_fitting(target["make"], target["model"], target["year"], category)}
    possible = {g["id"]: g for g in catalog.same_generation(target["make"], target["model"], target["year"], category)}
    group_ids = list(confirmed) + list(possible) + [catalog.GENERIC_PREFIX + category]

    marks = ",".join("?" for _ in group_ids)
    sql = (
        "SELECT p.*, v.vin AS donor_vin, v.year, v.make, v.model, v.trim, v.engine, v.mileage_km, "
        "p.dealership_id AS owner_id, d.name AS dealership_name "
        "FROM pr_parts p JOIN pr_vehicles v ON v.id = p.vehicle_id JOIN pr_dealerships d ON d.id = p.dealership_id "
        f"WHERE p.status = 'available' AND COALESCE(p.safety_critical, 0) = 0 AND p.group_id IN ({marks})"
    )
    params: list = list(group_ids)
    if include_network:
        sql += " AND (p.dealership_id = ? OR p.shared = 1)"
    else:
        sql += " AND p.dealership_id = ?"
    params.append(home_dealership_id)

    results = []
    for row in db.execute(sql, params).fetchall():
        part = dict(row)
        donor = {k: part[k] for k in ("year", "make", "model", "trim", "engine", "mileage_km")}
        has_explicit_fit = bool(part.get("fits_make") and part.get("fits_model")
                                and part.get("fits_year_from") and part.get("fits_year_to"))
        if part["group_id"] in confirmed:
            group, is_possible = confirmed[part["group_id"]], False
        elif part["group_id"] in possible:
            group, is_possible = possible[part["group_id"]], True
        elif has_explicit_fit:
            fit_spec = {"fits": [(part["fits_make"], part["fits_model"],
                                  int(part["fits_year_from"]), int(part["fits_year_to"]))]}
            if not catalog.fits(fit_spec, target["make"], target["model"], int(target["year"])):
                continue
            base_group = catalog.group_by_id(part["group_id"], target["make"])
            group = {
                **base_group,
                "name": part.get("part_name") or base_group["name"],
                "new_price": float(part["new_oem_price"]) if part.get("new_oem_price") else base_group["new_price"],
                "generic": False,
                "fits": fit_spec["fits"],
            }
            is_possible = False
        else:  # a part stored without fitment data: same make and model within 2 years only
            if not catalog.same_model(donor, target):
                continue
            group, is_possible = catalog.group_by_id(part["group_id"], target["make"]), True
        scored = score(group, part, donor, target, is_possible)
        if scored is None:
            continue
        confidence, reasons = scored
        external = part["owner_id"] != home_dealership_id
        transfer = NETWORK_TRANSFER_COST if external else 0.0
        savings = round(group["new_price"] - part["price"] - transfer, 2)
        results.append({
            "part_id": part["id"],
            "group_id": group["id"],
            "part_number": part.get("part_number"),
            "part_name": group["name"],
            "condition": part["condition"],
            "price": part["price"],
            "new_price": group["new_price"],
            "transfer_cost": transfer,
            "savings": savings,
            "savings_pct": round(100 * savings / group["new_price"]),
            "confidence": confidence,
            "match_type": "unlisted" if group.get("generic") else "possible" if is_possible else "confirmed",
            "reasons": reasons,
            "checklist": build_checklist(group, donor, target, is_possible),
            "notes": part["notes"],
            "donor": {**donor, "vin": part["donor_vin"],
                      "image_url": images.image_url_for(db, part["donor_vin"]) if include_images else None},
            "dealership_id": part["owner_id"],
            "dealership_name": part["dealership_name"],
            "external": external,
        })
    rank = {"confirmed": 0, "possible": 1, "unlisted": 2}
    results.sort(key=lambda r: (rank[r["match_type"]], -r["confidence"], -r["savings"]))
    return results
