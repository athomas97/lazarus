"""VinAudit Market Values client with a permanent cache and a hard call budget.

Docs: GET https://marketvalue.vinaudit.com/v2/marketvalue
    key (required), vin, format=json, mileage, period (days, max 365),
    type (retail | tradein), condition, known_damage, country (usa | canada)

The trial allows 100 queries, so:
* every response, including "no data" answers, is stored in SQLite and reused,
* once MARKET_VALUES_BUDGET live calls are used, no more calls are made.
Used to show what a trade-in is worth whole versus parted out.
"""

from __future__ import annotations

import json
import logging

import httpx

from . import config, net, vin as vinlib
from .db import now

log = logging.getLogger(__name__)
SERVICE = "market_values"


class MarketValueUnavailable(RuntimeError):
    pass


def calls_used(db) -> int:
    row = db.execute("SELECT calls FROM pr_api_usage WHERE service = ?", (SERVICE,)).fetchone()
    return row["calls"] if row else 0


def _count_call(db) -> None:
    db.execute(
        "INSERT INTO pr_api_usage (service, calls) VALUES (?, 1) "
        "ON CONFLICT(service) DO UPDATE SET calls = calls + 1", (SERVICE,))
    db.commit()


def _mileage(mileage_km: int | None) -> int | None:
    """Mileage in the unit VinAudit expects, rounded to 5,000 so small odometer changes reuse the cache."""
    if not mileage_km:
        return None
    value = mileage_km if config.MARKET_VALUES_MILEAGE_UNIT == "km" else mileage_km * 0.621371
    return int(round(value / 5000) * 5000) or None


def summarize(data: dict) -> dict:
    """Keep the fields the UI needs from a VinAudit response."""
    if not data.get("success"):
        return {"success": False, "reason": str(data.get("data") or data.get("error") or "no_data")}
    prices = data.get("prices") or {}
    return {
        "success": True,
        "vehicle": data.get("vehicle"),
        "type": data.get("type"),
        "average": prices.get("average", data.get("mean")),
        "below": prices.get("below"),
        "above": prices.get("above"),
        "certainty": data.get("certainty"),
        "count": data.get("count"),
        "mileage": data.get("mileage"),
        "period": data.get("period"),
    }


def get_market_value(db, vin: str, mileage_km: int | None = None) -> dict:
    if vinlib.is_demo_vin(vin):
        raise MarketValueUnavailable("Demo VINs do not call VinAudit Market Values.")
    mileage = _mileage(mileage_km)
    key = f"{vin}:{mileage or ''}:{config.MARKET_VALUES_TYPE}:{config.MARKET_VALUES_COUNTRY}"
    row = db.execute("SELECT payload, fetched_at FROM pr_market_cache WHERE cache_key = ?", (key,)).fetchone()
    if row:
        return {"cached": True, "fetched_at": row["fetched_at"], **summarize(json.loads(row["payload"]))}

    if not config.MARKET_VALUES_API_KEY:
        raise MarketValueUnavailable("Market Values API is not configured (set MARKET_VALUES_API_KEY).")
    if not net.online():
        raise MarketValueUnavailable("Offline mode is on.")
    if calls_used(db) >= config.MARKET_VALUES_BUDGET:
        raise MarketValueUnavailable(f"Trial budget of {config.MARKET_VALUES_BUDGET} calls used up.")

    params = {
        "key": config.MARKET_VALUES_API_KEY,
        "vin": vin,
        "format": "json",
        "period": config.MARKET_VALUES_PERIOD,
        "type": config.MARKET_VALUES_TYPE,
        "country": config.MARKET_VALUES_COUNTRY,
    }
    if mileage:
        params["mileage"] = mileage
    _count_call(db)  # count before calling: a failed call may still use a trial query
    try:
        resp = httpx.get(config.MARKET_VALUES_URL, params=params, timeout=config.HTTP_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        net.report(exc)
        # Never log the exception text or params: the URL contains the API key.
        log.warning("Market Values call failed: %s", type(exc).__name__)
        raise MarketValueUnavailable("Market Values API call failed.") from exc
    if not isinstance(data, dict):
        raise MarketValueUnavailable("Market Values API returned an unexpected response.")

    # Cache "no data" answers too, so the same VIN never spends a second trial query.
    db.execute("INSERT OR REPLACE INTO pr_market_cache VALUES (?, ?, ?)", (key, json.dumps(data), now()))
    db.commit()
    return {"cached": False, "fetched_at": now(), **summarize(data)}
