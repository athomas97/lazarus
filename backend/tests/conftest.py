import sqlite3
from contextlib import closing

import pytest


@pytest.fixture
def inventory_db(tmp_path, monkeypatch):
    path = tmp_path / "inventory.sqlite3"
    monkeypatch.setenv("LAZARUS_DATABASE_PATH", str(path))
    monkeypatch.delenv("LAZARUS_PARTS_LIVE_AI", raising=False)
    monkeypatch.delenv("LAZARUS_REPORT_LIVE_AI", raising=False)
    with closing(sqlite3.connect(path)) as db, db:
        # Fitment lives on parts, with Parts Reuse tables sharing the same database.
        db.executescript("""
            CREATE TABLE parts (
                id INTEGER PRIMARY KEY, part_number TEXT, name TEXT, source TEXT, location TEXT,
                lead_time_days INTEGER, available INTEGER, safety_critical INTEGER, open_recall INTEGER,
                fits_make TEXT, fits_model TEXT, fits_year_from INTEGER, fits_year_to INTEGER
            );
            INSERT INTO parts VALUES
                (1, 'WR-GIULIA-DRV', 'Driver window regulator', 'dealer', 'Test lot',
                    0, 1, 0, 0, 'Alfa Romeo', 'Giulia', 2017, 2019),
                (2, 'AIRBAG-GIULIA', 'Driver airbag module', 'dealer', 'Test lot',
                    0, 1, 1, 0, 'Alfa Romeo', 'Giulia', 2017, 2019),
                (3, 'MIRROR-GIULIA', 'Door mirror', 'dealer', 'Test lot',
                    0, 1, 0, 1, 'Alfa Romeo', 'Giulia', 2017, 2019);
            CREATE TABLE pr_dealerships (id INTEGER PRIMARY KEY, name TEXT, city TEXT);
            INSERT INTO pr_dealerships VALUES (2, 'Test Partner', 'Calgary');
            CREATE TABLE pr_vehicles (
                id INTEGER PRIMARY KEY, vin TEXT, year INTEGER, make TEXT, model TEXT,
                trim TEXT, engine TEXT, mileage_km INTEGER
            );
            INSERT INTO pr_vehicles VALUES
                (1, 'TEST-DONOR', 2018, 'Subaru', 'Outback', 'Limited', NULL, 75000);
            CREATE TABLE pr_parts (
                id INTEGER PRIMARY KEY, vehicle_id INTEGER, dealership_id INTEGER, group_id TEXT,
                condition TEXT, price REAL, status TEXT, shared INTEGER, notes TEXT,
                part_number TEXT, part_name TEXT, safety_critical INTEGER, new_oem_price REAL,
                fits_make TEXT, fits_model TEXT, fits_year_from INTEGER, fits_year_to INTEGER
            );
            INSERT INTO pr_parts VALUES
                (1, 1, 2, 'GEN-alternator', 'A', 125, 'available', 1, '',
                    'ALT-OUTBACK', 'Alternator', 0, 600, 'Subaru', 'Outback', 2017, 2019),
                (2, 1, 2, 'GEN-alternator', 'A', 100, 'available', 1, '',
                    'ALT-SAFETY', 'Alternator', 1, 600, 'Subaru', 'Outback', 2017, 2019),
                (3, 1, 2, 'GEN-alternator', 'A', 80, 'available', 0, '',
                    'ALT-PRIVATE', 'Alternator', 0, 600, 'Subaru', 'Outback', 2017, 2019);
        """)
    return path
