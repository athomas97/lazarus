"""The parts chat reads the same shared SQLite file as backend/models.py and parts-reuse."""
import sqlite3
from pathlib import Path

from lazarus_api import parts_chat
from lazarus_api.parts_chat import PartsSearch, inventory_database_path, search_parts

REPO_ROOT = Path(parts_chat.__file__).resolve().parents[2]


def test_default_is_backend_lazarus_db(monkeypatch):
    monkeypatch.delenv("LAZARUS_DATABASE_PATH", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert inventory_database_path() == REPO_ROOT / "backend" / "lazarus.db"


def test_database_url_absolute_and_relative(monkeypatch, tmp_path):
    monkeypatch.delenv("LAZARUS_DATABASE_PATH", raising=False)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'shared.db').as_posix()}")
    assert inventory_database_path() == (tmp_path / "shared.db").resolve()
    monkeypatch.setenv("DATABASE_URL", "sqlite:///backend/lazarus.db")
    assert inventory_database_path() == (REPO_ROOT / "backend" / "lazarus.db").resolve()


def test_legacy_override_wins(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", "sqlite:///elsewhere.db")
    monkeypatch.setenv("LAZARUS_DATABASE_PATH", str(tmp_path / "legacy.db"))
    assert inventory_database_path() == (tmp_path / "legacy.db").resolve()


def test_search_reads_parts_table_from_database_url(monkeypatch, tmp_path):
    db_file = tmp_path / "shared.db"
    with sqlite3.connect(db_file) as db:
        db.execute(
            "CREATE TABLE parts (id INTEGER PRIMARY KEY, part_number TEXT, name TEXT, source TEXT, location TEXT, "
            "condition TEXT, lead_time_days INTEGER, cost NUMERIC, available BOOLEAN, safety_critical BOOLEAN, "
            "open_recall BOOLEAN, fits_make TEXT, fits_model TEXT, fits_year_from INTEGER, fits_year_to INTEGER)"
        )
        db.execute(
            "INSERT INTO parts VALUES (1, 'WR-GIULIA-DRV', 'Driver window regulator', 'donor_vehicle', 'Our lot', "
            "'used-good', 0, 120, 1, 0, 0, 'Alfa Romeo', 'Giulia', 2017, 2019)"
        )
    monkeypatch.delenv("LAZARUS_DATABASE_PATH", raising=False)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    answer = search_parts(PartsSearch(part="window regulator", year=2018, make="Alfa Romeo", model="Giulia"))
    assert answer.status != "no_match", answer.answer
    assert any(m.part_number == "WR-GIULIA-DRV" for m in answer.matches)
