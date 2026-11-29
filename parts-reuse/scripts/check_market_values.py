"""Show the VinAudit market values already saved in the local database. Makes no API calls,
so it costs no trial queries.

Use it to judge whether values look right before changing any setting:
  * "sent" is the mileage the app sent (converted to miles, rounded to 5,000) and
    "VinAudit used" is what VinAudit says it used. Values saved before the switch to miles
    were sent in km (120,000 km showing as 120,000), so they read too low.
  * type "tradein" is what a dealer pays, lower than listing prices on sites like AutoTrader.
    Set MARKET_VALUES_TYPE=retail to compare with listings.
  * a low "certainty" or "count" means few comparable sales: treat the value as rough.

Run from the project root:  python scripts/check_market_values.py
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import config, market  # noqa: E402


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    db_path = config.database_path()
    if not Path(db_path).exists():
        print(f"No database at {db_path}. Start the app once first.")
        return
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    print(f"Settings: country={config.MARKET_VALUES_COUNTRY} type={config.MARKET_VALUES_TYPE} "
          f"mileage unit sent={config.MARKET_VALUES_MILEAGE_UNIT} period={config.MARKET_VALUES_PERIOD} days")
    print(f"Live calls used: {market.calls_used(conn)} of {config.MARKET_VALUES_BUDGET}\n")
    try:
        rows = conn.execute("SELECT cache_key, payload, fetched_at FROM pr_market_cache ORDER BY fetched_at").fetchall()
    except sqlite3.OperationalError:
        rows = []
    if not rows:
        print("No market values saved yet.")
        return
    for r in rows:
        vin, sent, kind, country = (r["cache_key"].split(":") + ["", "", "", ""])[:4]
        s = market.summarize(json.loads(r["payload"]))
        car = s.get("vehicle") or vin
        if not s["success"]:
            print(f"{car}: no data ({s['reason']})")
            continue
        print(f"{car}  [{kind}, {country}]")
        print(f"  value {s['average']}  (range {s['below']} to {s['above']})")
        print(f"  mileage sent {sent or 'none'}  | VinAudit used {s.get('mileage')}  | "
              f"certainty {s.get('certainty')}  | comparable sales {s.get('count')}  | period {s.get('period')} days")


if __name__ == "__main__":
    main()
