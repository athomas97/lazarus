"""VIN validation and decoding.

Live decode uses the free NHTSA vPIC API (no key). Results are cached in
SQLite so a VIN is only fetched once. If vPIC is unreachable we fall back
to an offline decode (make from the WMI, model year from position 10) so
the app keeps working during a demo with no network.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone

import httpx

from . import config, net

log = logging.getLogger(__name__)

VIN_RE = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")

_TRANSLIT = {
    **{str(d): d for d in range(10)},
    "A": 1, "B": 2, "C": 3, "D": 4, "E": 5, "F": 6, "G": 7, "H": 8,
    "J": 1, "K": 2, "L": 3, "M": 4, "N": 5, "P": 7, "R": 9,
    "S": 2, "T": 3, "U": 4, "V": 5, "W": 6, "X": 7, "Y": 8, "Z": 9,
}
_WEIGHTS = [8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2]
# Position-10 year codes for the 2010-2039 cycle (letters I, O, Q, U, Z, 0 are never used).
_YEAR_CODES = "ABCDEFGHJKLMNPRSTVWXY123456789"

# Small offline WMI table for common makes sold in Canada / the US.
_KEEP_UPPER = {"BMW", "GMC", "RAM", "MINI", "FIAT"}


def canonical_make(raw: str | None) -> str | None:
    """vPIC returns makes in capitals ("MERCEDES-BENZ", "BMW"). Use our spelling when we know the make."""
    if not raw:
        return None
    key = "".join(ch for ch in raw.lower() if ch.isalnum())
    for known in set(WMI_MAKES.values()):
        if "".join(ch for ch in known.lower() if ch.isalnum()) == key:
            return known
    return raw.strip() if raw.strip().upper() in _KEEP_UPPER else raw.strip().title()


WMI_MAKES = {
    "1HG": "Honda", "2HG": "Honda", "5J6": "Honda", "2HK": "Honda", "7FA": "Honda", "JHM": "Honda",
    "4T1": "Toyota", "4T3": "Toyota", "2T3": "Toyota", "JTM": "Toyota", "JTD": "Toyota", "2T1": "Toyota", "5YF": "Toyota",
    "1FT": "Ford", "1FM": "Ford", "1FA": "Ford", "2FM": "Ford", "3FA": "Ford",
    "1GC": "Chevrolet", "3GC": "Chevrolet", "1GN": "Chevrolet", "2GN": "Chevrolet", "1G1": "Chevrolet",
    "1GT": "GMC", "3GT": "GMC", "1GK": "GMC",
    "JN8": "Nissan", "5N1": "Nissan", "KNM": "Nissan", "1N4": "Nissan",
    "KMH": "Hyundai", "5NP": "Hyundai", "KNA": "Kia", "3KP": "Kia",
    "JM1": "Mazda", "JM3": "Mazda", "3MZ": "Mazda",
    "1C4": "Jeep", "1C6": "Jeep",
    "WBA": "BMW", "WBS": "BMW", "5UX": "BMW", "5YM": "BMW", "WZ1": "Toyota",
    "WDD": "Mercedes-Benz", "W1K": "Mercedes-Benz", "WDC": "Mercedes-Benz", "W1N": "Mercedes-Benz", "55S": "Mercedes-Benz",
    "WAU": "Audi", "WA1": "Audi", "WP0": "Porsche", "WP1": "Porsche",
    "2T2": "Lexus", "JTJ": "Lexus", "58A": "Lexus", "SAL": "Land Rover", "SAJ": "Jaguar", "SAD": "Jaguar",
    "1GY": "Cadillac", "ZAM": "Maserati", "ZAR": "Alfa Romeo", "ZFA": "Fiat", "ZFF": "Ferrari",
}


class VinError(ValueError):
    """Raised when a VIN is not 17 valid characters."""


DEMO_VIN_RE = re.compile(r"^DEMO[A-Z0-9]{13}$")


def is_demo_vin(vin: str | None) -> bool:
    """True for synthetic team demo VINs (DEMO...) that should never hit external APIs."""
    return bool(vin and vin.strip().upper().startswith("DEMO"))


def normalize(vin: str) -> str:
    vin = (vin or "").strip().upper()
    if not (VIN_RE.match(vin) or DEMO_VIN_RE.match(vin)):
        raise VinError("A VIN is 17 characters, letters and digits only, never I, O or Q.")
    return vin


def check_digit(vin: str) -> str:
    total = sum(_TRANSLIT[c] * w for c, w in zip(vin, _WEIGHTS))
    rem = total % 11
    return "X" if rem == 10 else str(rem)


def check_digit_ok(vin: str) -> bool:
    if is_demo_vin(vin):
        return False
    return vin[8] == check_digit(vin)


def year_from_vin(vin: str) -> int | None:
    code = vin[9]
    if code not in _YEAR_CODES:
        return None
    return 2010 + _YEAR_CODES.index(code)


def offline_decode(vin: str) -> dict:
    return {
        "vin": vin,
        "year": year_from_vin(vin),
        "make": WMI_MAKES.get(vin[:3]),
        "model": None,
        "trim": None,
        "engine": None,
        "source": "offline",
        "check_digit_ok": check_digit_ok(vin),
    }


def _parse_vpic(vin: str, payload: dict) -> dict:
    row = (payload.get("Results") or [{}])[0]

    def val(key: str) -> str | None:
        v = (row.get(key) or "").strip()
        return v or None

    year = val("ModelYear")
    disp = val("DisplacementL")
    cyl = val("EngineCylinders")
    engine = None
    if disp:
        engine = f"{float(disp):.1f}L" + (f" {cyl}-cyl" if cyl else "")
        if (val("Turbo") or "").lower() == "yes" or "turbo" in (val("OtherEngineInfo") or "").lower():
            engine += " turbo"
    return {
        "vin": vin,
        "year": int(year) if year and year.isdigit() else year_from_vin(vin),
        "make": canonical_make(val("Make")) or WMI_MAKES.get(vin[:3]),
        "model": val("Model"),
        "trim": val("Trim") or val("Series"),
        "engine": engine,
        "source": "nhtsa",
        "check_digit_ok": check_digit_ok(vin),
    }


def fetch_vpic(vin: str) -> dict | None:
    url = f"{config.VPIC_BASE_URL}/vehicles/DecodeVinValues/{vin}"
    try:
        resp = httpx.get(url, params={"format": "json"}, timeout=config.HTTP_TIMEOUT)
        resp.raise_for_status()
        decoded = _parse_vpic(vin, resp.json())
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        net.report(exc)
        log.warning("vPIC decode failed for %s: %s", vin, exc)
        return None
    return decoded if decoded.get("make") else None


def decode(db, vin: str) -> dict:
    """Decode a VIN using cache, then vPIC, then the offline fallback."""
    vin = normalize(vin)
    row = db.execute("SELECT payload FROM pr_vin_cache WHERE vin = ?", (vin,)).fetchone()
    if row:
        return json.loads(row["payload"])

    decoded = None if is_demo_vin(vin) else (fetch_vpic(vin) if net.online() else None)
    if decoded is None:
        return offline_decode(vin)  # not cached, so we retry online next time

    db.execute(
        "INSERT OR REPLACE INTO pr_vin_cache (vin, payload, source, fetched_at) VALUES (?, ?, ?, ?)",
        (vin, json.dumps(decoded), decoded["source"], datetime.now(timezone.utc).isoformat()),
    )
    db.commit()
    return decoded
