"""SQLite storage: schema, connection helper and demo seed data."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from . import config
from .vin import check_digit

SCHEMA = """
CREATE TABLE IF NOT EXISTS dealerships (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, city TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS suppliers (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, country TEXT NOT NULL,
    language TEXT NOT NULL, email TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('oem','aftermarket','recycled')),
    makes TEXT,              -- JSON list of makes covered, NULL = all makes
    price_factor REAL NOT NULL,  -- quote as a share of the new OEM price
    delivery_days INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS ad_campaigns (
    id INTEGER PRIMARY KEY,
    supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
    headline TEXT NOT NULL,
    makes TEXT,              -- JSON list of makes targeted, NULL = all
    categories TEXT,         -- JSON list of part categories targeted, NULL = all
    bid_per_click REAL NOT NULL,
    budget REAL NOT NULL,
    spent REAL NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS ad_events (
    id INTEGER PRIMARY KEY,
    campaign_id INTEGER NOT NULL REFERENCES ad_campaigns(id),
    request_id INTEGER NOT NULL REFERENCES part_requests(id),
    kind TEXT NOT NULL CHECK (kind IN ('impression','click')),
    cost REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS vehicles (
    id INTEGER PRIMARY KEY,
    vin TEXT NOT NULL UNIQUE,
    year INTEGER NOT NULL, make TEXT NOT NULL, model TEXT NOT NULL,
    trim TEXT, engine TEXT, mileage_km INTEGER,
    dealership_id INTEGER NOT NULL REFERENCES dealerships(id),
    decode_source TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS parts (
    id INTEGER PRIMARY KEY,
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
    dealership_id INTEGER NOT NULL REFERENCES dealerships(id),  -- current owner (changes on trade)
    group_id TEXT NOT NULL,
    condition TEXT NOT NULL CHECK (condition IN ('A','B','C')),
    price REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'available' CHECK (status IN ('available','reserved')),
    shared INTEGER NOT NULL DEFAULT 1,
    notes TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS vin_cache (
    vin TEXT PRIMARY KEY, payload TEXT NOT NULL, source TEXT NOT NULL, fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS market_cache (
    cache_key TEXT PRIMARY KEY, payload TEXT NOT NULL, fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS vehicle_images (
    vin TEXT PRIMARY KEY, content_type TEXT, data TEXT,  -- base64; NULL data = VinAudit has no image
    fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS part_photos (
    query TEXT PRIMARY KEY, url TEXT, meta TEXT,  -- NULL url = no openly usable photo found
    fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS price_checks (
    query TEXT PRIMARY KEY, payload TEXT,  -- JSON; NULL = too few eBay listings
    fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS api_usage (
    service TEXT PRIMARY KEY, calls INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS part_requests (
    id INTEGER PRIMARY KEY,
    dealership_id INTEGER NOT NULL REFERENCES dealerships(id),
    vin TEXT, year INTEGER NOT NULL, make TEXT NOT NULL, model TEXT NOT NULL, trim TEXT, engine TEXT,
    category TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','matched','ordered')),
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approvals (
    id INTEGER PRIMARY KEY,
    request_id INTEGER NOT NULL REFERENCES part_requests(id),
    part_id INTEGER NOT NULL REFERENCES parts(id),
    confidence REAL NOT NULL,
    savings REAL NOT NULL,
    checklist TEXT NOT NULL,
    clippy_note TEXT,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected')),
    employee TEXT, decided_at TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS supplier_orders (
    id INTEGER PRIMARY KEY,
    request_id INTEGER NOT NULL REFERENCES part_requests(id),
    supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
    language TEXT NOT NULL, subject TEXT NOT NULL, body TEXT NOT NULL, body_english TEXT NOT NULL,
    drafted_by TEXT NOT NULL,
    quoted_price REAL, delivery_days INTEGER,
    campaign_id INTEGER REFERENCES ad_campaigns(id),  -- set when chosen from a sponsored slot
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','approved')),
    employee TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS trade_requests (
    id INTEGER PRIMARY KEY,
    part_id INTEGER NOT NULL REFERENCES parts(id),
    from_dealership_id INTEGER NOT NULL REFERENCES dealerships(id),  -- asking
    to_dealership_id INTEGER NOT NULL REFERENCES dealerships(id),    -- owned the part when asked
    kind TEXT NOT NULL CHECK (kind IN ('purchase','trade')),
    offered_part_id INTEGER REFERENCES parts(id),  -- our part offered in a swap
    offer_price REAL, message TEXT,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','accepted','declined')),
    approval_id INTEGER REFERENCES approvals(id),
    created_at TEXT NOT NULL, decided_at TEXT
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path: str | None = None) -> sqlite3.Connection:
    path = path or config.DB_PATH
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_db():
    """FastAPI dependency: one connection per request."""
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def reset(conn: sqlite3.Connection) -> None:
    """Drop everything and reseed. Used by the demo's Reset button and tests."""
    # Keep paid API caches and call counters, so a demo reset never spends trial queries again.
    keep = {"market_cache", "vehicle_images", "part_photos", "price_checks", "api_usage"}
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'") if r[0] not in keep]
    conn.execute("PRAGMA foreign_keys = OFF")
    for t in tables:
        conn.execute(f'DROP TABLE IF EXISTS "{t}"')
    conn.execute("PRAGMA foreign_keys = ON")
    conn.commit()
    init(conn)


def init(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    if conn.execute("SELECT COUNT(*) FROM dealerships").fetchone()[0] == 0:
        seed_demo(conn)
    conn.commit()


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

    conn.executemany("INSERT INTO dealerships (id, name, city) VALUES (?, ?, ?)", [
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
        "INSERT INTO suppliers (id, name, country, language, email, kind, makes, price_factor, delivery_days)"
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
        "INSERT INTO ad_campaigns (supplier_id, headline, makes, categories, bid_per_click, budget)"
        " VALUES (?, ?, ?, ?, ?, ?)", [
            (5, "Aftermarket parts delivered in 2 days anywhere in BC", None, None, 1.20, 300),
            (7, "Genuine luxury OEM parts, next-day to Vancouver", luxury, None, 2.50, 500),
            (3, "German OEM at European prices", german, None, 0.90, 200),
        ])
    for vin, decoded in DEMO_ARRIVALS.items():
        conn.execute("INSERT INTO vin_cache VALUES (?, ?, 'seed', ?)", (vin, json.dumps({**decoded, "vin": vin}), now()))
    for vin_parts, year, make, model, trim, engine, km, dealer, parts in DEMO_VEHICLES:
        vin = make_vin(*vin_parts)
        decoded = {"vin": vin, "year": year, "make": make, "model": model, "trim": trim,
                   "engine": engine, "source": "seed", "check_digit_ok": True}
        conn.execute("INSERT INTO vin_cache VALUES (?, ?, 'seed', ?)", (vin, json.dumps(decoded), now()))
        cur = conn.execute(
            "INSERT INTO vehicles (vin, year, make, model, trim, engine, mileage_km, dealership_id, decode_source, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'seed', ?)",
            (vin, year, make, model, trim, engine, km, dealer, now()))
        for group_id, cond, price, notes in parts:
            g = group_by_id(group_id)
            conn.execute(
                "INSERT INTO parts (vehicle_id, dealership_id, group_id, condition, price, notes, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (cur.lastrowid, dealer, group_id, cond, price or default_price(g["new_price"], cond), notes, now()))
    _seed_history(conn)


def _seed_history(conn: sqlite3.Connection) -> None:
    """Earlier this month: the 2017 Civic's starter went into a CR-V repair and its hood was sold
    to Valley Motors, so the Afterlife page and the dashboard have a story before the demo starts."""
    from .catalog import group_by_id

    civic = conn.execute("SELECT id FROM vehicles WHERE vin = ?", (make_vin("2HGFC1F7", "H", "H", "512044"),)).fetchone()
    if civic is None:
        return
    part = {r["group_id"]: r for r in conn.execute("SELECT * FROM parts WHERE vehicle_id = ?", (civic["id"],))}
    starter, hood = part.get("IC-HON-15T-STR"), part.get("IC-HON-CIV10-HOOD")
    if starter:
        req = conn.execute(
            "INSERT INTO part_requests (dealership_id, vin, year, make, model, trim, engine, category, status, created_at)"
            " VALUES (1, NULL, 2019, 'Honda', 'CR-V', 'EX', '1.5L 4-cyl turbo', 'starter', 'matched', ?)",
            ("2026-11-06T16:20:00+00:00",)).lastrowid
        savings = group_by_id(starter["group_id"])["new_price"] - starter["price"]
        conn.execute(
            "INSERT INTO approvals (request_id, part_id, confidence, savings, checklist, clippy_note, status, employee,"
            " decided_at, created_at) VALUES (?, ?, 0.87, ?, '[]', NULL, 'approved', 'Sam', ?, ?)",
            (req, starter["id"], savings, "2026-11-06T16:45:00+00:00", "2026-11-06T16:25:00+00:00"))
        conn.execute("UPDATE parts SET status = 'reserved' WHERE id = ?", (starter["id"],))
    if hood:
        conn.execute(
            "INSERT INTO trade_requests (part_id, from_dealership_id, to_dealership_id, kind, offer_price, message, status,"
            " created_at, decided_at) VALUES (?, 2, 1, 'purchase', ?, 'For a Civic body repair', 'accepted', ?, ?)",
            (hood["id"], hood["price"], "2026-11-12T18:00:00+00:00", "2026-11-12T19:30:00+00:00"))
        conn.execute("UPDATE parts SET dealership_id = 2, shared = 0 WHERE id = ?", (hood["id"],))
