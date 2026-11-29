"""SQLite storage: pr_-namespaced schema, snapshot import, and copy-based demo reset."""

from __future__ import annotations

import atexit
import json
import os
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from . import config
from .vin import check_digit

# All tables are prefixed with pr_ so they coexist safely with teammates' tables
# (such as vehicles and parts) in the shared backend/lazarus.db database.
TABLES = (
    "pr_dealerships",
    "pr_suppliers",
    "pr_ad_campaigns",
    "pr_vehicles",
    "pr_parts",
    "pr_part_requests",
    "pr_approvals",
    "pr_supplier_orders",
    "pr_ad_events",
    "pr_trade_requests",
    "pr_vin_cache",
    "pr_market_cache",
    "pr_vehicle_images",
    "pr_part_photos",
    "pr_price_checks",
    "pr_api_usage",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS pr_dealerships (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, city TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pr_suppliers (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, country TEXT NOT NULL,
    language TEXT NOT NULL, email TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('oem','aftermarket','recycled')),
    makes TEXT,              -- JSON list of makes covered, NULL = all makes
    price_factor REAL NOT NULL,  -- quote as a share of the new OEM price
    delivery_days INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS pr_ad_campaigns (
    id INTEGER PRIMARY KEY,
    supplier_id INTEGER NOT NULL REFERENCES pr_suppliers(id),
    headline TEXT NOT NULL,
    makes TEXT,              -- JSON list of makes targeted, NULL = all
    categories TEXT,         -- JSON list of part categories targeted, NULL = all
    bid_per_click REAL NOT NULL,
    budget REAL NOT NULL,
    spent REAL NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS pr_vehicles (
    id INTEGER PRIMARY KEY,
    vin TEXT NOT NULL UNIQUE,
    year INTEGER NOT NULL, make TEXT NOT NULL, model TEXT NOT NULL,
    trim TEXT, engine TEXT, mileage_km INTEGER,
    dealership_id INTEGER NOT NULL REFERENCES pr_dealerships(id),
    decode_source TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pr_parts (
    id INTEGER PRIMARY KEY,
    vehicle_id INTEGER NOT NULL REFERENCES pr_vehicles(id),
    dealership_id INTEGER NOT NULL REFERENCES pr_dealerships(id),  -- current owner (changes on trade)
    group_id TEXT NOT NULL,
    condition TEXT NOT NULL CHECK (condition IN ('A','B','C')),
    price REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'available' CHECK (status IN ('available','reserved')),
    shared INTEGER NOT NULL DEFAULT 1,
    notes TEXT,
    part_number TEXT,
    part_name TEXT,
    safety_critical INTEGER NOT NULL DEFAULT 0,
    new_oem_price REAL,
    fits_make TEXT,
    fits_model TEXT,
    fits_year_from INTEGER,
    fits_year_to INTEGER,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pr_vin_cache (
    vin TEXT PRIMARY KEY, payload TEXT NOT NULL, source TEXT NOT NULL, fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pr_market_cache (
    cache_key TEXT PRIMARY KEY, payload TEXT NOT NULL, fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pr_vehicle_images (
    vin TEXT PRIMARY KEY, content_type TEXT, data TEXT,  -- base64; NULL data = VinAudit has no image
    fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pr_part_photos (
    query TEXT PRIMARY KEY, url TEXT, meta TEXT,  -- NULL url = no openly usable photo found
    fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pr_price_checks (
    query TEXT PRIMARY KEY, payload TEXT,  -- JSON; NULL = too few eBay listings
    fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pr_api_usage (
    service TEXT PRIMARY KEY, calls INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS pr_part_requests (
    id INTEGER PRIMARY KEY,
    dealership_id INTEGER NOT NULL REFERENCES pr_dealerships(id),
    vin TEXT, year INTEGER NOT NULL, make TEXT NOT NULL, model TEXT NOT NULL, trim TEXT, engine TEXT,
    category TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','matched','ordered')),
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pr_ad_events (
    id INTEGER PRIMARY KEY,
    campaign_id INTEGER NOT NULL REFERENCES pr_ad_campaigns(id),
    request_id INTEGER NOT NULL REFERENCES pr_part_requests(id),
    kind TEXT NOT NULL CHECK (kind IN ('impression','click')),
    cost REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pr_approvals (
    id INTEGER PRIMARY KEY,
    request_id INTEGER NOT NULL REFERENCES pr_part_requests(id),
    part_id INTEGER NOT NULL REFERENCES pr_parts(id),
    confidence REAL NOT NULL,
    savings REAL NOT NULL,
    checklist TEXT NOT NULL,
    clippy_note TEXT,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected')),
    employee TEXT, decided_at TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pr_supplier_orders (
    id INTEGER PRIMARY KEY,
    request_id INTEGER NOT NULL REFERENCES pr_part_requests(id),
    supplier_id INTEGER NOT NULL REFERENCES pr_suppliers(id),
    language TEXT NOT NULL, subject TEXT NOT NULL, body TEXT NOT NULL, body_english TEXT NOT NULL,
    drafted_by TEXT NOT NULL,
    quoted_price REAL, delivery_days INTEGER,
    campaign_id INTEGER REFERENCES pr_ad_campaigns(id),  -- set when chosen from a sponsored slot
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','approved')),
    employee TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pr_trade_requests (
    id INTEGER PRIMARY KEY,
    part_id INTEGER NOT NULL REFERENCES pr_parts(id),
    from_dealership_id INTEGER NOT NULL REFERENCES pr_dealerships(id),  -- asking
    to_dealership_id INTEGER NOT NULL REFERENCES pr_dealerships(id),    -- owned the part when asked
    kind TEXT NOT NULL CHECK (kind IN ('purchase','trade')),
    offered_part_id INTEGER REFERENCES pr_parts(id),  -- our part offered in a swap
    offer_price REAL, message TEXT,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','accepted','declined')),
    approval_id INTEGER REFERENCES pr_approvals(id),
    created_at TEXT NOT NULL, decided_at TEXT
);
"""

# Optional isolated copy DB used only after POST /api/demo/reset so a demo reset
# never drops, truncates, or mutates the shared team database or data/snapshot.json.
_demo_db_path: str | None = None


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def active_db_path() -> str:
    return _demo_db_path or config.database_path()


def connect(path: str | None = None) -> sqlite3.Connection:
    resolved = path or active_db_path()
    if resolved != ":memory:":
        Path(resolved).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(resolved, check_same_thread=False, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def get_db():
    """FastAPI dependency: one connection per request."""
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def _tables_empty(conn: sqlite3.Connection) -> bool:
    for table in TABLES:
        if conn.execute(f'SELECT 1 FROM "{table}" LIMIT 1').fetchone() is not None:
            return False
    return True


def import_snapshot(conn: sqlite3.Connection, snapshot_path: Path | None = None) -> None:
    """Load rows from snapshot.json into empty pr_ tables in foreign-key order."""
    path = snapshot_path or config.SNAPSHOT_PATH
    payload = json.loads(path.read_text(encoding="utf-8"))
    data = payload.get("tables", payload)
    for table in TABLES:
        rows = data.get(table) or []
        if not rows:
            continue
        cols = list(rows[0].keys())
        col_list = ", ".join(f'"{c}"' for c in cols)
        marks = ", ".join("?" for _ in cols)
        sql = f'INSERT INTO "{table}" ({col_list}) VALUES ({marks})'
        conn.executemany(sql, [tuple(r.get(c) for c in cols) for r in rows])


_PR_PARTS_EXTRA_COLS = (
    ("part_number", "TEXT"),
    ("part_name", "TEXT"),
    ("safety_critical", "INTEGER NOT NULL DEFAULT 0"),
    ("new_oem_price", "REAL"),
    ("fits_make", "TEXT"),
    ("fits_model", "TEXT"),
    ("fits_year_from", "INTEGER"),
    ("fits_year_to", "INTEGER"),
)


def _migrate_pr_parts(conn: sqlite3.Connection) -> None:
    existing = {r["name"] for r in conn.execute("PRAGMA table_info(pr_parts)").fetchall()}
    for col, ddl in _PR_PARTS_EXTRA_COLS:
        if col not in existing:
            conn.execute(f"ALTER TABLE pr_parts ADD COLUMN {col} {ddl}")


def _infer_category(name: str | None, safety_critical: bool) -> str:
    low = (name or "").lower()
    keywords = (
        ("window regulator", "window_regulator"),
        ("airbag", "airbag"),
        ("alternator", "alternator"),
        ("starter", "starter"),
        ("water pump", "water_pump"),
        ("radiator", "radiator"),
        ("compressor", "ac_compressor"),
        ("turbo", "turbocharger"),
        ("transmission", "transmission"),
        ("headlight", "headlight_left"),
        ("tail light", "tail_light_left"),
        ("bumper", "front_bumper"),
        ("hood", "hood"),
        ("mirror", "mirror_left"),
        ("wheel", "wheel"),
    )
    for needle, cat in keywords:
        if needle in low:
            return cat
    return "airbag" if safety_critical else "door_front_left"


def _map_condition(raw: str | None) -> str:
    low = (raw or "").strip().lower()
    if low == "new":
        return "A"
    if "fair" in low or low == "c":
        return "C"
    return "B"


def sync_backend_donors(conn: sqlite3.Connection) -> dict[str, int]:
    """Import donor vehicles (inventory_status='donor') and their donor_vehicle parts from the
    team's shared backend tables into pr_vehicles / pr_parts, idempotently by VIN + part_number."""
    from . import catalog

    tables = {
        r["name"]
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('vehicles', 'parts')")
    }
    if not {"vehicles", "parts"}.issubset(tables):
        return {"vehicles_imported": 0, "parts_imported": 0}

    veh_cols = {r["name"] for r in conn.execute("PRAGMA table_info(vehicles)").fetchall()}
    part_cols = {r["name"] for r in conn.execute("PRAGMA table_info(parts)").fetchall()}
    if not {"id", "vin", "year", "make", "model", "inventory_status"}.issubset(veh_cols):
        return {"vehicles_imported": 0, "parts_imported": 0}
    if not {"part_number", "name", "source", "donor_vehicle_id", "safety_critical"}.issubset(part_cols):
        return {"vehicles_imported": 0, "parts_imported": 0}

    dealership_row = conn.execute(
        "SELECT id FROM pr_dealerships WHERE id = ?", (config.HOME_DEALERSHIP_ID,)
    ).fetchone() or conn.execute("SELECT id FROM pr_dealerships ORDER BY id LIMIT 1").fetchone()
    if dealership_row is None:
        return {"vehicles_imported": 0, "parts_imported": 0}
    dealership_id = dealership_row["id"]

    vehicles_imported = 0
    parts_imported = 0
    donor_map: dict[int, int] = {}

    donors = conn.execute(
        "SELECT id, vin, year, make, model, trim, mileage_km FROM vehicles WHERE LOWER(inventory_status) = 'donor'"
    ).fetchall()
    for v in donors:
        vin = (v["vin"] or "").strip().upper()
        if not vin:
            continue
        existing_v = conn.execute("SELECT id FROM pr_vehicles WHERE vin = ?", (vin,)).fetchone()
        if existing_v is None:
            cur = conn.execute(
                "INSERT INTO pr_vehicles (vin, year, make, model, trim, engine, mileage_km, dealership_id, decode_source, created_at)"
                " VALUES (?, ?, ?, ?, ?, NULL, ?, ?, 'backend', ?)",
                (vin, v["year"], v["make"], v["model"], v["trim"], v["mileage_km"], dealership_id, now()),
            )
            pr_vehicle_id = cur.lastrowid
            vehicles_imported += 1
        else:
            pr_vehicle_id = existing_v["id"]
        donor_map[v["id"]] = pr_vehicle_id
        decoded = {
            "vin": vin, "year": v["year"], "make": v["make"], "model": v["model"],
            "trim": v["trim"], "engine": None, "source": "backend", "check_digit_ok": False,
        }
        conn.execute(
            "INSERT OR IGNORE INTO pr_vin_cache (vin, payload, source, fetched_at) VALUES (?, ?, 'backend', ?)",
            (vin, json.dumps(decoded), now()),
        )

    if donor_map:
        donor_parts = conn.execute(
            "SELECT p.part_number, p.name, p.donor_vehicle_id, p.condition, p.cost, p.available, "
            "p.safety_critical, p.fits_make, p.fits_model, p.fits_year_from, p.fits_year_to, v.make AS donor_make "
            "FROM parts p JOIN vehicles v ON v.id = p.donor_vehicle_id "
            "WHERE LOWER(p.source) = 'donor_vehicle' AND LOWER(v.inventory_status) = 'donor'"
        ).fetchall()
        for p in donor_parts:
            pr_vehicle_id = donor_map.get(p["donor_vehicle_id"])
            if pr_vehicle_id is None:
                continue
            part_number = (p["part_number"] or "").strip() or None
            if part_number and conn.execute(
                "SELECT 1 FROM pr_parts WHERE vehicle_id = ? AND part_number = ?",
                (pr_vehicle_id, part_number),
            ).fetchone():
                continue
            safety_critical = 1 if p["safety_critical"] else 0
            category = _infer_category(p["name"], bool(safety_critical))
            group_id = catalog.GENERIC_PREFIX + category
            cond = _map_condition(p["condition"])
            oem_row = conn.execute(
                "SELECT cost FROM parts WHERE part_number = ? AND LOWER(source) = 'new_oem' AND cost IS NOT NULL LIMIT 1",
                (part_number,),
            ).fetchone() if part_number else None
            new_oem_price = float(oem_row["cost"]) if oem_row else None
            if p["cost"] is not None and float(p["cost"]) > 0:
                price = float(p["cost"])
            else:
                price = default_price(new_oem_price or catalog.new_price(category, p["donor_make"]), cond)
            status = "available" if (p["available"] is None or p["available"]) else "reserved"
            notes = "not reusable, safety part" if safety_critical else (f"OEM #{part_number}" if part_number else None)
            conn.execute(
                "INSERT INTO pr_parts (vehicle_id, dealership_id, group_id, condition, price, status, shared, notes, "
                "part_number, part_name, safety_critical, new_oem_price, fits_make, fits_model, fits_year_from, fits_year_to, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    pr_vehicle_id, dealership_id, group_id, cond, price, status,
                    0 if safety_critical else 1, notes, part_number, p["name"], safety_critical,
                    new_oem_price, p["fits_make"], p["fits_model"], p["fits_year_from"], p["fits_year_to"], now(),
                ),
            )
            parts_imported += 1

    conn.commit()
    return {"vehicles_imported": vehicles_imported, "parts_imported": parts_imported}


def init(conn: sqlite3.Connection) -> None:
    """Create pr_ tables if missing, import data/snapshot.json when empty, and sync backend donors."""
    conn.executescript(SCHEMA)
    _migrate_pr_parts(conn)
    if _tables_empty(conn):
        if config.SNAPSHOT_PATH.exists():
            import_snapshot(conn, config.SNAPSHOT_PATH)
        else:
            seed_demo(conn)
    sync_backend_donors(conn)
    conn.commit()


def _remove_file_quietly(path: str | None) -> None:
    if not path:
        return
    try:
        os.unlink(path)
    except OSError:
        pass


def clear_demo_copy() -> None:
    """Return to the primary DATABASE_URL and clean up any temporary demo copy."""
    global _demo_db_path
    old, _demo_db_path = _demo_db_path, None
    _remove_file_quietly(old)


def reset_demo_copy() -> str:
    """Create a fresh isolated copy DB from data/snapshot.json without touching the primary DB or snapshot."""
    global _demo_db_path
    fd, copy_path = tempfile.mkstemp(prefix="parts_reuse_demo_", suffix=".db")
    os.close(fd)
    conn = connect(copy_path)
    try:
        init(conn)
    finally:
        conn.close()
    old, _demo_db_path = _demo_db_path, copy_path
    _remove_file_quietly(old)
    return copy_path


atexit.register(clear_demo_copy)


def make_vin(prefix8: str, year_code: str, plant: str, serial: str) -> str:
    """Build a demo VIN with a correct check digit (position 9)."""
    draft = f"{prefix8}0{year_code}{plant}{serial}"
    return draft[:8] + check_digit(draft) + draft[9:]


# Demo trade-ins: (vin parts, year, make, model, trim, engine, km, dealership, [(group, cond, price|None, notes)])
DEMO_VEHICLES = [
    # Northshore Auto Group (home)
    (("2HGFC1F7", "H", "H", "512044"), 2017, "Honda", "Civic", "EX-T", "1.5L 4-cyl turbo", 142000, 1, [
        ("IC-HON-15T-ALT", "B", None, "Tested at 14.2 V output"),
        ("IC-HON-15T-STR", "A", None, None),
        ("IC-HON-CIV10-HLL", "A", None, "No haze, tabs intact"),
        ("IC-HON-CIV10-HOOD", "B", None, "Small chip, front edge"),
        ("IC-HON-CIV10-FBC", "C", None, "Scuffed, needs paint")]),
    (("2T3W1RFV", "K", "C", "033871"), 2019, "Toyota", "RAV4", "LE", "2.5L 4-cyl", 98000, 1, [
        ("IC-TOY-A25A-ALT", "A", None, None),
        ("IC-TOY-TNGA-ACC", "A", None, "Holds charge, clutch engages"),
        ("IC-TOY-TNGA-RAD", "B", None, None),
        ("IC-TOY-RAV50-TLL", "A", None, None)]),
    (("5UXCR6C5", "K", "L", "E41123"), 2019, "BMW", "X5", "xDrive40i", "3.0L 6-cyl turbo", 112000, 1, [
        ("IC-BMW-B58-ALT", "B", None, None),
        ("IC-BMW-B58-WP", "A", None, "Replaced at 90,000 km"),
        ("IC-BMW-G05-HLL", "A", None, None),
        ("IC-BMW-G05-MIRL", "B", None, "Camera tested OK"),
        ("IC-BMW-G05-AIRSPR", "B", None, None),
        ("IC-BMW-B58-DME", "B", None, None)]),
    (("5N1AT2MV", "G", "C", "781205"), 2016, "Nissan", "Rogue", "SV AWD", "2.5L 4-cyl", 168000, 1, [
        ("IC-NIS-ROG32-CVT", "C", None, "High km, shifts OK on test drive")]),
    # Valley Motors
    (("1FTEW1EG", "G", "F", "A40917"), 2016, "Ford", "F-150", "XLT", "3.5L 6-cyl turbo", 121000, 2, [
        ("IC-FRD-35EB-ALT", "B", None, None),
        ("IC-FRD-F15013-TG", "B", 520, "Dent on lower edge"),
        ("IC-FRD-6X135-WHL18", "A", None, "Set of 4 available")]),
    (("3GCUKREC", "F", "G", "205583"), 2015, "Chevrolet", "Silverado 1500", "LT", "5.3L 8-cyl", 176000, 2, [
        ("IC-GM-K2-RAD", "B", None, None),
        ("IC-GM-K2-MIRR", "B", None, None)]),
    # Coastal Prestige Motors
    (("WP1AA2A5", "H", "L", "B05512"), 2017, "Porsche", "Macan", "Base", "2.0L 4-cyl turbo", 96000, 3, [
        ("IC-VAG-EA888-ALT", "A", None, None),
        ("IC-POR-95B-HLL", "A", None, None),
        ("IC-POR-95B-WHL21", "B", None, "Light curb rash")]),
    (("55SWF4KB", "H", "U", "201776"), 2017, "Mercedes-Benz", "C-Class", "C300 4MATIC", "2.0L 4-cyl turbo", 138000, 3, [
        ("IC-MB-M274-ALT", "B", None, None),
        ("IC-MB-W205-HLL", "A", None, None),
        ("IC-MB-W205-MIRR", "A", None, None),
        ("IC-MB-W205-HU", "B", None, "Needs coding to new VIN")]),
    (("WBAJE7C5", "J", "W", "C88104"), 2018, "BMW", "5 Series", "540i xDrive", "3.0L 6-cyl turbo", 99000, 3, [
        ("IC-BMW-ZF8-TRANS", "B", None, "Fluid service at 80,000 km"),
        ("IC-BMW-G30-TLL", "A", None, None),
        ("IC-BMW-B58-TURBO", "B", None, None)]),
    # Island Auto Centre
    (("2T2BZMCA", "J", "C", "160447"), 2018, "Lexus", "RX", "RX 350", "3.5L 6-cyl", 151000, 4, [
        ("IC-LEX-2GR-ALT", "B", None, None),
        ("IC-LEX-AL20-HLL", "A", None, None),
        ("IC-LEX-AL20-TLL", "A", None, None)]),
    (("SALWR2RV", "H", "A", "155930"), 2017, "Land Rover", "Range Rover Sport", "HSE", "3.0L 6-cyl supercharged", 164000, 4, [
        ("IC-JLR-L494-AIRSTR", "C", None, "Holds pressure overnight")]),
    (("3MZBN1V7", "J", "M", "164022"), 2018, "Mazda", "Mazda3", "GS", "2.5L 4-cyl", 87000, 4, [
        ("IC-MAZ-BM-DOORFR", "A", None, "Soul Red, no dents"),
        ("IC-MAZ-SKY25-ALT", "B", None, None)]),
]


def _demo_vin(prefix8: str, year_code: str, plant: str, serial: str) -> str:
    return make_vin(prefix8, year_code, plant, serial)


# VINs for the guided demo. Their decodes are pre-cached so the walkthrough works offline,
# but the cars are not registered: the employee does that during the demo.
_D = {"source": "seed", "check_digit_ok": True}
DEMO_ARRIVALS = {
    _demo_vin("WDC0G4JB", "H", "F", "012345"): {**_D, "year": 2017, "make": "Mercedes-Benz", "model": "GLC",
                                                "trim": "300 4MATIC", "engine": "2.0L 4-cyl turbo"},
    _demo_vin("55SWF8DB", "K", "U", "330912"): {**_D, "year": 2019, "make": "Mercedes-Benz", "model": "C-Class",
                                                "trim": "C300", "engine": "2.0L 4-cyl turbo"},
    _demo_vin("5UXTY9C0", "L", "9", "B11882"): {**_D, "year": 2020, "make": "BMW", "model": "X3",
                                                "trim": "M40i", "engine": "3.0L 6-cyl turbo"},
    _demo_vin("ZAM57RTA", "G", "1", "180455"): {**_D, "year": 2016, "make": "Maserati", "model": "Ghibli",
                                                "trim": "S Q4", "engine": "3.0L 6-cyl turbo"},
    # Not in the fitment table: shows how any decoded car can be taken in and matched.
    "2T1BURHE3EC020936": {**_D, "year": 2014, "make": "Toyota", "model": "Corolla", "trim": "S",
                          "engine": "1.8L 4-cyl"},
    _demo_vin("2T1BURHE", "G", "C", "552310"): {**_D, "year": 2016, "make": "Toyota", "model": "Corolla",
                                                "trim": "LE", "engine": "1.8L 4-cyl"},
}

CONDITION_PRICE_FACTOR = {"A": 0.45, "B": 0.35, "C": 0.22}


def default_price(new_price: float, condition: str) -> float:
    return round(new_price * CONDITION_PRICE_FACTOR[condition], -1)


def seed_demo(conn: sqlite3.Connection) -> None:
    from .catalog import group_by_id

    conn.executemany("INSERT INTO pr_dealerships (id, name, city) VALUES (?, ?, ?)", [
        (1, "Northshore Auto Group", "North Vancouver, BC"),
        (2, "Valley Motors", "Kelowna, BC"),
        (3, "Coastal Prestige Motors", "Vancouver, BC"),
        (4, "Island Auto Centre", "Victoria, BC"),
    ])
    # Fictional suppliers. makes=None means every make.
    german = json.dumps(["BMW", "Mercedes-Benz", "Audi", "Porsche", "Volkswagen"])
    italian = json.dumps(["Maserati", "Alfa Romeo", "Fiat", "Ferrari"])
    luxury = json.dumps(["BMW", "Mercedes-Benz", "Audi", "Porsche", "Lexus", "Land Rover", "Jaguar",
                         "Cadillac", "Maserati", "Alfa Romeo"])
    conn.executemany(
        "INSERT INTO pr_suppliers (id, name, country, language, email, kind, makes, price_factor, delivery_days)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", [
            (1, "Pacific OEM Parts", "Canada", "en", "orders@pacific-oem.example", "oem", None, 1.00, 3),
            (2, "Ricambi Torino S.r.l.", "Italy", "it", "ordini@ricambitorino.example", "oem", italian, 0.82, 9),
            (3, "Teilehaus München GmbH", "Germany", "de", "bestellung@teilehaus.example", "oem", german, 0.85, 7),
            (4, "Pièces Auto Lyon", "France", "fr", "commandes@piecesautolyon.example", "aftermarket", None, 0.55, 10),
            (5, "RapidParts Canada", "Canada", "en", "sales@rapidparts.example", "aftermarket", None, 0.62, 2),
            (6, "Western Auto Recyclers", "Canada", "en", "parts@westernrecyclers.example", "recycled", None, 0.40, 4),
            (7, "PrimeLux Parts", "Canada", "en", "orders@primelux.example", "oem", luxury, 0.93, 2),
        ])
    conn.executemany(
        "INSERT INTO pr_ad_campaigns (supplier_id, headline, makes, categories, bid_per_click, budget)"
        " VALUES (?, ?, ?, ?, ?, ?)", [
            (5, "Aftermarket parts delivered in 2 days anywhere in BC", None, None, 1.20, 300),
            (7, "Genuine luxury OEM parts, next-day to Vancouver", luxury, None, 2.50, 500),
            (3, "German OEM at European prices", german, None, 0.90, 200),
        ])
    for vin, decoded in DEMO_ARRIVALS.items():
        conn.execute("INSERT INTO pr_vin_cache VALUES (?, ?, 'seed', ?)", (vin, json.dumps({**decoded, "vin": vin}), now()))
    for vin_parts, year, make, model, trim, engine, km, dealer, parts in DEMO_VEHICLES:
        vin = make_vin(*vin_parts)
        decoded = {"vin": vin, "year": year, "make": make, "model": model, "trim": trim,
                   "engine": engine, "source": "seed", "check_digit_ok": True}
        conn.execute("INSERT INTO pr_vin_cache VALUES (?, ?, 'seed', ?)", (vin, json.dumps(decoded), now()))
        cur = conn.execute(
            "INSERT INTO pr_vehicles (vin, year, make, model, trim, engine, mileage_km, dealership_id, decode_source, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'seed', ?)",
            (vin, year, make, model, trim, engine, km, dealer, now()))
        for group_id, cond, price, notes in parts:
            g = group_by_id(group_id)
            conn.execute(
                "INSERT INTO pr_parts (vehicle_id, dealership_id, group_id, condition, price, notes, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (cur.lastrowid, dealer, group_id, cond, price or default_price(g["new_price"], cond), notes, now()))
    _seed_history(conn)


def _seed_history(conn: sqlite3.Connection) -> None:
    """Earlier this month: the 2017 Civic's starter went into a CR-V repair and its hood was sold
    to Valley Motors, so the Afterlife page and the dashboard have a story before the demo starts."""
    from .catalog import group_by_id

    civic = conn.execute("SELECT id FROM pr_vehicles WHERE vin = ?", (make_vin("2HGFC1F7", "H", "H", "512044"),)).fetchone()
    if civic is None:
        return
    part = {r["group_id"]: r for r in conn.execute("SELECT * FROM pr_parts WHERE vehicle_id = ?", (civic["id"],))}
    starter, hood = part.get("IC-HON-15T-STR"), part.get("IC-HON-CIV10-HOOD")
    if starter:
        req = conn.execute(
            "INSERT INTO pr_part_requests (dealership_id, vin, year, make, model, trim, engine, category, status, created_at)"
            " VALUES (1, NULL, 2019, 'Honda', 'CR-V', 'EX', '1.5L 4-cyl turbo', 'starter', 'matched', ?)",
            ("2026-11-06T16:20:00+00:00",)).lastrowid
        savings = group_by_id(starter["group_id"])["new_price"] - starter["price"]
        conn.execute(
            "INSERT INTO pr_approvals (request_id, part_id, confidence, savings, checklist, clippy_note, status, employee,"
            " decided_at, created_at) VALUES (?, ?, 0.87, ?, '[]', NULL, 'approved', 'Sam', ?, ?)",
            (req, starter["id"], savings, "2026-11-06T16:45:00+00:00", "2026-11-06T16:25:00+00:00"))
        conn.execute("UPDATE pr_parts SET status = 'reserved' WHERE id = ?", (starter["id"],))
    if hood:
        conn.execute(
            "INSERT INTO pr_trade_requests (part_id, from_dealership_id, to_dealership_id, kind, offer_price, message, status,"
            " created_at, decided_at) VALUES (?, 2, 1, 'purchase', ?, 'For a Civic body repair', 'accepted', ?, ?)",
            (hood["id"], hood["price"], "2026-11-12T18:00:00+00:00", "2026-11-12T19:30:00+00:00"))
        conn.execute("UPDATE pr_parts SET dealership_id = 2, shared = 0 WHERE id = ?", (hood["id"],))
