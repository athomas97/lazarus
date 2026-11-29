"""Used-part market check from eBay listings (optional, needs EBAY_CLIENT_ID/SECRET).

Our part prices are estimates. When eBay keys are set, this looks up current used
listings for the same make, model and part (Browse API, filter conditions:{USED}) and
returns the median, low and high asking price, so staff can price a part against the
market. Asking prices of active listings, not sold prices. Cached per query, and it
shares the eBay call budget with part photos.
"""

from __future__ import annotations

import json
import logging
import statistics

import httpx

from . import catalog, config, net, part_images
from .db import now

log = logging.getLogger(__name__)


def used_market(db, category: str, make: str | None, model: str | None) -> dict | None:
    """{median, low, high, count, currency, source} from eBay used listings, or None."""
    query = " ".join(x for x in (make, model, part_images.part_words(category)) if x)
    key = f"price:{query.lower()}"
    row = db.execute("SELECT payload FROM pr_price_checks WHERE query = ?", (key,)).fetchone()
    if row:
        return json.loads(row["payload"]) if row["payload"] else None
    if not part_images.ebay_configured() or not net.online() or part_images.calls_used(db) >= config.EBAY_BUDGET:
        return None
    token = part_images.ebay_token()
    if not token:
        return None
    db.execute("INSERT INTO pr_api_usage (service, calls) VALUES (?, 1) "
               "ON CONFLICT(service) DO UPDATE SET calls = calls + 1", (part_images.SERVICE,))
    db.commit()
    try:
        resp = httpx.get(f"{config.EBAY_API_BASE}/buy/browse/v1/item_summary/search",
                         params={"q": query, "limit": 30, "filter": "conditions:{USED}"},
                         headers={"Authorization": f"Bearer {token}", "X-EBAY-C-MARKETPLACE-ID": config.EBAY_MARKETPLACE},
                         timeout=config.HTTP_TIMEOUT)
        if resp.status_code == 429 or resp.status_code >= 500:
            return None
        data = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        net.report(exc)
        log.warning("eBay price check failed: %s", type(exc).__name__)
        return None
    prices, currency = [], None
    for item in (data.get("itemSummaries") or []) if isinstance(data, dict) else []:
        price = (item or {}).get("price") or {}
        try:
            prices.append(float(price["value"]))
            currency = currency or price.get("currency")
        except (KeyError, TypeError, ValueError):
            continue
    result = None
    if len(prices) >= 3:  # too few listings say little about the market
        prices.sort()
        result = {"median": round(statistics.median(prices), -1), "low": prices[0], "high": prices[-1],
                  "count": len(prices), "currency": currency, "source": "ebay_used_listings"}
    db.execute("INSERT OR REPLACE INTO pr_price_checks (query, payload, fetched_at) VALUES (?, ?, ?)",
               (key, json.dumps(result) if result else None, now()))
    db.commit()
    return result


def estimate(category: str, make: str | None) -> dict:
    tier, factor = catalog.price_tier(make)
    return {"new_estimate": catalog.new_price(category, make), "tier": tier, "tier_factor": factor}
