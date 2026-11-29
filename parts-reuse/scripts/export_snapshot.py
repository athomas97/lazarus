"""Export all parts-reuse tables from a SQLite database into data/snapshot.json.

Accepts either legacy unprefixed table names (from data/parts.db) or pr_-prefixed
table names (from backend/lazarus.db). Never modifies the source database.

Usage:
    python scripts/export_snapshot.py path/to/parts.db [output_path]
"""

from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "data" / "snapshot.json"

# Export/import order respects foreign keys.
BASE_TABLES = [
    "dealerships",
    "suppliers",
    "ad_campaigns",
    "vehicles",
    "parts",
    "part_requests",
    "approvals",
    "supplier_orders",
    "ad_events",
    "trade_requests",
    "vin_cache",
    "market_cache",
    "vehicle_images",
    "part_photos",
    "price_checks",
    "api_usage",
]


def export_snapshot(source_db: Path, out_path: Path = DEFAULT_OUT) -> dict:
    if not source_db.exists():
        raise FileNotFoundError(f"Source database not found: {source_db}")
    conn = sqlite3.connect(f"file:{source_db.resolve()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        existing = {
            r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        tables: dict[str, list[dict]] = {}
        for base in BASE_TABLES:
            prefixed = f"pr_{base}"
            src_name = prefixed if prefixed in existing else (base if base in existing else None)
            if src_name is None:
                tables[prefixed] = []
                continue
            rows = [dict(r) for r in conn.execute(f'SELECT * FROM "{src_name}"')]
            tables[prefixed] = rows
    finally:
        conn.close()

    snapshot = {
        "version": 1,
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "tables": tables,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return snapshot


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: python scripts/export_snapshot.py <source.db> [output.json]", file=sys.stderr)
        sys.exit(2)
    src = Path(sys.argv[1])
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_OUT
    snap = export_snapshot(src, out)
    counts = {k: len(v) for k, v in snap["tables"].items() if v}
    print(f"Exported snapshot to {out}: {counts}")


if __name__ == "__main__":
    main()
