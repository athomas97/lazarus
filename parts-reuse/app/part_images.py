"""Real photos of parts. No drawings: if no photo is found, the UI shows no picture.

Sources, in order:
1. eBay Browse API listing photo, when EBAY_CLIENT_ID and EBAY_CLIENT_SECRET are set
   (make + model + part, so the photo is of a part for that car).
       token:  POST {EBAY_API_BASE}/identity/v1/oauth2/token (client credentials)
       search: GET  {EBAY_API_BASE}/buy/browse/v1/item_summary/search?q=...&limit=1
               -> itemSummaries[0].image.imageUrl
2. A bundled photo per part category in static/parts/photos/, with its license and
   author in static/parts/photos/credits.json (made by scripts/fetch_part_photos.py).
3. Wikimedia Commons, looked up live per category. Only openly licensed files are used
   (public domain, CC0, CC BY, CC BY-SA), read from each file's license metadata, and the
   author and license are returned so the UI can credit them.

Every lookup is cached in SQLite (including "no photo"), so each query costs at most one
call. eBay has a hard call budget. Failures return None. Secrets are never logged.
"""

from __future__ import annotations

import html
import json
import logging
import re
import time
from pathlib import Path

import httpx

from . import catalog, config, net
from .db import now

log = logging.getLogger(__name__)
SERVICE = "ebay_browse"
PHOTOS_DIR = Path(__file__).resolve().parent.parent / "static" / "parts" / "photos"
COMMONS_API = "https://commons.wikimedia.org/w/api.php"
# Wikimedia asks every client for a descriptive User-Agent with a way to contact the operator,
# and may refuse (HTTP 403) requests without one. Set WIKIMEDIA_CONTACT to your own email or
# project URL; it is only sent to Wikimedia.
USER_AGENT = f"LazarusPartsReuse/0.2 ({config.WIKIMEDIA_CONTACT or 'parts reuse demo for car dealerships'}) httpx"
OPEN_LICENSES = re.compile(r"^(public domain|pd|cc0|cc by(-sa)? [\d.]+)", re.I)

# What to search Commons for, per part category (plain photo of the part itself).
COMMONS_QUERY = {
    "headlight_left": "car headlight", "headlight_right": "car headlight",
    "tail_light_left": "car tail light", "tail_light_right": "car tail light",
    "front_bumper": "car front bumper", "hood": "car bonnet hood", "door_front_left": "car door",
    "door_front_right": "car door", "mirror_left": "car wing mirror", "mirror_right": "car wing mirror",
    "tailgate": "car tailgate", "seat_front_left": "car front seat", "seat_front_right": "car front seat",
    "wheel": "alloy wheel car", "alternator": "car alternator", "starter": "starter motor car",
    "water_pump": "car water pump", "radiator": "car radiator", "ac_compressor": "car air conditioning compressor",
    "turbocharger": "turbocharger", "transmission": "automatic transmission gearbox",
    "engine_computer": "engine control unit", "head_unit": "car head unit", "air_suspension": "air suspension strut",
}
_token: dict = {"value": None, "expires": 0.0}


def ebay_configured() -> bool:
    return bool(config.EBAY_CLIENT_ID and config.EBAY_CLIENT_SECRET)


def calls_used(db) -> int:
    row = db.execute("SELECT calls FROM pr_api_usage WHERE service = ?", (SERVICE,)).fetchone()
    return row["calls"] if row else 0


def part_words(category: str) -> str:
    name = catalog.STANDARD_PARTS.get(category, (category.replace("_", " "),))[0]
    return name.split(",")[0].split("(")[0].strip()


def _cached(db, key: str):
    row = db.execute("SELECT * FROM pr_part_photos WHERE query = ?", (key,)).fetchone()
    if row is None:
        return False, None
    return True, (json.loads(row["meta"]) if row["url"] else None)


def _cache(db, key: str, photo: dict | None) -> None:
    db.execute("INSERT OR REPLACE INTO pr_part_photos (query, url, meta, fetched_at) VALUES (?, ?, ?, ?)",
               (key, photo["url"] if photo else None, json.dumps(photo) if photo else None, now()))
    db.commit()


# ---------------------------------------------------------------- 1. eBay
def ebay_token() -> str | None:
    if _token["value"] and _token["expires"] > time.time() + 60:
        return _token["value"]
    try:
        resp = httpx.post(f"{config.EBAY_API_BASE}/identity/v1/oauth2/token",
                          auth=(config.EBAY_CLIENT_ID, config.EBAY_CLIENT_SECRET),
                          data={"grant_type": "client_credentials", "scope": "https://api.ebay.com/oauth/api_scope"},
                          timeout=config.HTTP_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        net.report(exc)
        log.warning("eBay token request failed: %s", type(exc).__name__)
        return None
    _token.update(value=data.get("access_token"), expires=time.time() + float(data.get("expires_in", 0)))
    return _token["value"]


def _ebay(db, category: str, make: str | None, model: str | None) -> dict | None:
    query = " ".join(x for x in (make, model, part_words(category)) if x)
    key = f"ebay:{query.lower()}"
    hit, photo = _cached(db, key)
    if hit:
        return photo
    if not ebay_configured() or not net.online() or calls_used(db) >= config.EBAY_BUDGET:
        return None
    token = ebay_token()
    if not token:
        return None
    db.execute("INSERT INTO pr_api_usage (service, calls) VALUES (?, 1) "
               "ON CONFLICT(service) DO UPDATE SET calls = calls + 1", (SERVICE,))
    db.commit()
    try:
        resp = httpx.get(f"{config.EBAY_API_BASE}/buy/browse/v1/item_summary/search", params={"q": query, "limit": 1},
                         headers={"Authorization": f"Bearer {token}", "X-EBAY-C-MARKETPLACE-ID": config.EBAY_MARKETPLACE},
                         timeout=config.HTTP_TIMEOUT)
        if resp.status_code == 429 or resp.status_code >= 500:
            return None  # transient, not cached
        data = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        net.report(exc)
        log.warning("eBay search failed: %s", type(exc).__name__)
        return None
    items = data.get("itemSummaries") if isinstance(data, dict) else None
    url = (((items or [{}])[0] or {}).get("image") or {}).get("imageUrl")
    photo = None
    if isinstance(url, str) and url.startswith("https://"):
        photo = {"url": url, "source": "ebay", "credit": "Photo from an eBay listing", "license": None,
                 "page": (items[0] or {}).get("itemWebUrl")}
    _cache(db, key, photo)
    return photo


# ---------------------------------------------------------------- 2. bundled
def _bundled(category: str) -> dict | None:
    try:
        credits = json.loads((PHOTOS_DIR / "credits.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    c = credits.get(category)
    if not c or not (PHOTOS_DIR / c["file"]).exists():
        return None
    return {"url": f"/static/parts/photos/{c['file']}", "source": "bundled",
            "credit": c.get("author"), "license": c.get("license"), "page": c.get("page")}


# ---------------------------------------------------------------- 3. Wikimedia Commons
def _plain(text: str | None) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", text or "")).strip()


def commons_search(category: str) -> dict | None:
    """Best openly licensed Commons photo for a category, with author and license. Raises httpx errors."""
    resp = httpx.get(COMMONS_API, headers={"User-Agent": USER_AGENT, "Api-User-Agent": USER_AGENT},
                     timeout=config.HTTP_TIMEOUT, params={
        "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6, "gsrlimit": 8,
        "gsrsearch": f"{COMMONS_QUERY.get(category, part_words(category))} filetype:bitmap",
        "prop": "imageinfo", "iiprop": "url|mime|size|extmetadata", "iiurlwidth": 480})
    resp.raise_for_status()
    pages = sorted((resp.json().get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 99))
    for page in pages:
        info = (page.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata") or {}
        license_name = _plain((meta.get("LicenseShortName") or {}).get("value"))
        if info.get("mime") not in ("image/jpeg", "image/png") or (info.get("width") or 0) < 300:
            continue
        if not OPEN_LICENSES.match(license_name):
            continue
        return {"url": info.get("thumburl") or info.get("url"), "source": "wikimedia",
                "credit": _plain((meta.get("Artist") or {}).get("value")) or "Wikimedia Commons contributor",
                "license": license_name, "page": info.get("descriptionurl"), "original": info.get("url")}
    return None


def _commons(db, category: str) -> dict | None:
    key = f"commons:{category}"
    hit, photo = _cached(db, key)
    if hit or not net.online():
        return photo
    try:
        photo = commons_search(category)
    except (httpx.HTTPError, ValueError) as exc:
        net.report(exc)
        log.warning("Wikimedia Commons lookup failed: %s", type(exc).__name__)
        return None  # not cached, try again later
    _cache(db, key, photo)
    return photo


def photo_for(db, category: str, make: str | None = None, model: str | None = None) -> dict | None:
    """{url, source, credit, license, page} for a part, or None (show no picture)."""
    return _ebay(db, category, make, model) or _bundled(category) or _commons(db, category)
