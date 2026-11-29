"""Fitment lookups over the interchange table.

The seed table is the only provider today. A live source (for example eBay
Browse API compatibility data) can be added later by returning groups in the
same shape from ``groups_fitting``.
"""

from __future__ import annotations

import re

from .seed.fitment import CATEGORIES as _TABLE_CATEGORIES, FITMENT_GROUPS

_BY_ID = {g["id"]: g for g in FITMENT_GROUPS}

# Parts any car can give, with a typical new OEM price (CAD) for a mainstream car. Used for
# cars that are not in the interchange table. Prices are scaled by the make's price tier below.
# Estimates for a demo: the employee can change any part's price.
# (name, typical new price for a mainstream car, mechanical wear part, needs programming)
STANDARD_PARTS = {
    "headlight_left": ("Headlight, left", 480, False, False),
    "headlight_right": ("Headlight, right", 480, False, False),
    "tail_light_left": ("Tail light, left", 260, False, False),
    "tail_light_right": ("Tail light, right", 260, False, False),
    "front_bumper": ("Front bumper cover", 450, False, False),
    "hood": ("Hood", 650, False, False),
    "door_front_left": ("Front door, left", 950, False, False),
    "door_front_right": ("Front door, right", 950, False, False),
    "mirror_left": ("Door mirror, left", 380, False, False),
    "mirror_right": ("Door mirror, right", 380, False, False),
    "tailgate": ("Tailgate or trunk lid", 900, False, False),
    "seat_front_left": ("Front seat, left", 1300, False, False),
    "seat_front_right": ("Front seat, right", 1300, False, False),
    "wheel": ("Wheel (rim)", 380, False, False),
    "alternator": ("Alternator", 600, True, False),
    "starter": ("Starter motor", 400, True, False),
    "water_pump": ("Water pump", 280, True, False),
    "radiator": ("Radiator", 360, False, False),
    "ac_compressor": ("A/C compressor", 900, True, False),
    "turbocharger": ("Turbocharger", 1600, True, False),
    "transmission": ("Transmission", 4200, True, True),
    "engine_computer": ("Engine computer (ECU)", 950, False, True),
    "head_unit": ("Infotainment head unit", 1300, False, True),
    "air_suspension": ("Air suspension strut", 1200, True, False),
    "window_regulator": ("Window regulator", 410, True, False),
    "airbag": ("Airbag module", 900, False, False),
}
# OEM parts for premium and exotic brands cost more. Multipliers on the mainstream price above.
PRICE_TIERS = {
    "premium": (1.9, {"acura", "audi", "bmw", "cadillac", "genesis", "infiniti", "jaguar", "lexus", "lincoln",
                      "mercedesbenz", "mini", "tesla", "volvo", "alfaromeo", "landrover"}),
    "exotic": (2.8, {"astonmartin", "bentley", "ferrari", "lamborghini", "maserati", "mclaren", "porsche",
                     "rollsroyce"}),
}


def price_tier(make: str | None) -> tuple[str, float]:
    m = _norm(make)
    for tier, (factor, makes) in PRICE_TIERS.items():
        if m in makes:
            return tier, factor
    return "mainstream", 1.0
GENERIC_PREFIX = "GEN-"
CATEGORIES = sorted(set(_TABLE_CATEGORIES) | set(STANDARD_PARTS))


def new_price(category: str, make: str | None = None) -> float:
    """Estimated new OEM price for a part with no interchange data, scaled to the make's price tier."""
    base = STANDARD_PARTS[category][1] if category in STANDARD_PARTS else 600
    return float(round(base * price_tier(make)[1], -1))


def generic_group(category: str, make: str | None = None) -> dict:
    """A part with no interchange data. It matches only the same make and model within 2 years."""
    name, _, mechanical, programming = STANDARD_PARTS[category]
    return {"id": GENERIC_PREFIX + category, "name": name, "category": category, "new_price": new_price(category, make),
            "price_estimated": True, "mechanical": mechanical, "programming": programming, "fits": [], "generic": True}


def _norm(s: str | None) -> str:
    return "".join(ch for ch in (s or "").lower() if ch.isalnum())


def group_by_id(group_id: str, make: str | None = None) -> dict:
    """An interchange group by id. ``make`` sets the price tier of a standard (GEN-) part."""
    if group_id.startswith(GENERIC_PREFIX) and group_id[len(GENERIC_PREFIX):] in STANDARD_PARTS:
        return generic_group(group_id[len(GENERIC_PREFIX):], make)
    try:
        return _BY_ID[group_id]
    except KeyError:
        raise KeyError(f"Unknown interchange group {group_id}") from None


def fits(group: dict, make: str, model: str, year: int) -> bool:
    return any(
        _norm(m) == _norm(make) and _norm(md) == _norm(model) and y1 <= year <= y2
        for m, md, y1, y2 in group["fits"]
    )


def groups_fitting(make: str, model: str, year: int, category: str | None = None) -> list[dict]:
    return [
        g for g in FITMENT_GROUPS
        if fits(g, make, model, year) and (category is None or g["category"] == category)
    ]


def salvageable(make: str, model: str, year: int) -> list[dict]:
    """What an employee can save from a car: listed fits first, then a standard part for every
    other category, so cars outside the table can still be taken in."""
    listed = groups_fitting(make, model, year)
    covered = {g["category"] for g in listed}
    return listed + [generic_group(c, make) for c in STANDARD_PARTS if c not in covered]


def same_model(a: dict, b: dict, years: int = 2) -> bool:
    """Same make and model within ``years`` model years (for parts with no fitment data)."""
    try:
        gap = abs(int(a["year"]) - int(b["year"]))
    except (TypeError, ValueError, KeyError):
        return False
    return _norm(a.get("make")) == _norm(b.get("make")) and _norm(a.get("model")) == _norm(b.get("model")) and gap <= years


def same_generation(make: str, model: str, year: int, category: str) -> list[dict]:
    """Groups for the same make/model and category within 2 model years.

    These are not confirmed fits. They are offered as low-confidence
    'possible' matches the employee must check by part number.
    """
    out = []
    for g in FITMENT_GROUPS:
        if g["category"] != category or fits(g, make, model, year):
            continue
        for m, md, y1, y2 in g["fits"]:
            if _norm(m) == _norm(make) and _norm(md) == _norm(model) and (y1 - 2 <= year <= y2 + 2):
                out.append(g)
                break
    return out


def categories() -> list[str]:
    return CATEGORIES


_SYNONYMS = {
    "ecu": "engine_computer", "computer": "engine_computer", "radio": "head_unit", "infotainment": "head_unit",
    "screen": "head_unit", "gearbox": "transmission", "trans": "transmission", "turbo": "turbocharger",
    "ac": "ac_compressor", "compressor": "ac_compressor", "trunk": "tailgate", "liftgate": "tailgate",
    "rim": "wheel", "bonnet": "hood", "bumper": "front_bumper", "headlamp": "headlight", "taillight": "tail_light",
    "taillamp": "tail_light", "suspension": "air_suspension", "strut": "air_suspension",
}


def parse_part(text: str) -> str | None:
    """Map free text like 'left headlight' or 'ECU' to a part category (left side when no side is given)."""
    words = re.findall(r"[a-z]+", (text or "").lower().replace("tail light", "taillight").replace("water pump", "waterpump")
                       .replace("head light", "headlight").replace("a/c", "ac"))
    if (text or "").strip() in CATEGORIES:
        return text.strip()
    side = "right" if {"right", "passenger", "rh"} & set(words) else "left"
    base = None
    for w in words:
        w = {"waterpump": "water_pump"}.get(w, _SYNONYMS.get(w, w))
        for cand in (w, f"{w}_{'front_' if w in ('door', 'seat') else ''}{side}"):
            if cand in CATEGORIES:
                return cand
        if w in ("headlight", "tail_light", "mirror", "door", "seat"):
            base = w
    if base:
        cand = f"{base}_front_{side}" if base in ("door", "seat") else f"{base}_{side}"
        return cand if cand in CATEGORIES else None
    return None
