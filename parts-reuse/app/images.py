"""VinAudit Vehicle Images client: one rendered photo per VIN, cached in SQLite.

Docs: GET https://images.vinaudit.com/v3/images
    key, vin, format=json, pose, color, background (white|gallery), size, crop
    JSON response: {"success": true, "images": [{"content_type": "image/png", "data": "<base64>"}]}
    Errors: unauthorized_request, rate_limit_exceeded, billing_limit_exceeded,
            failed_request, invalid_input, internal_error

Each VIN costs at most one query: successes and definite "no image" answers are
cached. Transient errors (rate limits, server errors) are not cached. A hard call
budget protects the trial. Any failure returns None and the UI shows the drawn
car diagram instead.
"""

from __future__ import annotations

import base64
import binascii
import logging

import httpx

from . import config, net, vin as vinlib
from .db import now

log = logging.getLogger(__name__)
SERVICE = "vehicle_images"
# Errors that won't change if we ask again for the same VIN.
_PERMANENT = {"invalid_input", "failed_request"}


def calls_used(db) -> int:
    row = db.execute("SELECT calls FROM pr_api_usage WHERE service = ?", (SERVICE,)).fetchone()
    return row["calls"] if row else 0


def configured() -> bool:
    return bool(config.VEHICLE_IMAGES_API_KEY)


def has_cached_image(db, vin: str | None) -> bool:
    """True when a non-empty car photo is already cached in pr_vehicle_images (no API call)."""
    if not vin:
        return False
    row = db.execute("SELECT 1 FROM pr_vehicle_images WHERE vin = ? AND data IS NOT NULL", (vin,)).fetchone()
    return row is not None


def cached_count(db) -> int:
    return db.execute("SELECT COUNT(*) FROM pr_vehicle_images WHERE data IS NOT NULL").fetchone()[0]


def image_url_for(db, vin: str | None) -> str | None:
    """Relative URL for a car photo when cached or fetchable without spending a live call here."""
    if not vin or vinlib.is_demo_vin(vin):
        return None
    if has_cached_image(db, vin):
        return f"/api/images/{vin}"
    if configured() and net.online() and calls_used(db) < config.VEHICLE_IMAGES_BUDGET:
        return f"/api/images/{vin}"
    return None


def get_image(db, vin: str) -> tuple[bytes, str] | None:
    """Return (image bytes, content type) for a VIN, or None if unavailable."""
    if vinlib.is_demo_vin(vin):
        return None
    row = db.execute("SELECT content_type, data FROM pr_vehicle_images WHERE vin = ?", (vin,)).fetchone()
    if row:
        return (base64.b64decode(row["data"]), row["content_type"]) if row["data"] else None

    if not configured() or not net.online() or calls_used(db) >= config.VEHICLE_IMAGES_BUDGET:
        return None

    params = {"key": config.VEHICLE_IMAGES_API_KEY, "vin": vin, "format": "json", "pose": config.VEHICLE_IMAGES_POSE,
              "color": config.VEHICLE_IMAGES_COLOR, "background": "white", "size": "small", "crop": "true"}
    db.execute("INSERT INTO pr_api_usage (service, calls) VALUES (?, 1) "
               "ON CONFLICT(service) DO UPDATE SET calls = calls + 1", (SERVICE,))
    db.commit()
    try:
        resp = httpx.get(config.VEHICLE_IMAGES_URL, params=params, timeout=config.VEHICLE_IMAGES_TIMEOUT)
        data = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        if not isinstance(exc, httpx.TimeoutException):
            net.report(exc)
        # Never log the exception text: the request URL contains the API key.
        log.warning("Vehicle Images call failed: %s", type(exc).__name__)
        return None

    images = data.get("images") if isinstance(data, dict) else None
    if not (isinstance(data, dict) and data.get("success") and images):
        error = str(data.get("error") or data.get("error_code") or "no_image") if isinstance(data, dict) else "bad_response"
        log.warning("Vehicle Images returned no image for a VIN: %s", error)
        if error in _PERMANENT or error == "no_image":
            _store(db, vin, None, None)
        return None

    try:
        raw = base64.b64decode(images[0]["data"], validate=True)
    except (KeyError, TypeError, binascii.Error):
        log.warning("Vehicle Images returned undecodable data")
        return None
    content_type = images[0].get("content_type") or "image/png"
    if not content_type.startswith("image/"):
        return None
    _store(db, vin, content_type, images[0]["data"])
    return raw, content_type


def _store(db, vin: str, content_type: str | None, data: str | None) -> None:
    db.execute("INSERT OR REPLACE INTO pr_vehicle_images (vin, content_type, data, fetched_at) VALUES (?, ?, ?, ?)",
               (vin, content_type, data, now()))
    db.commit()
