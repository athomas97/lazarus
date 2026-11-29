"""Supplier offers and sponsored listings for parts we can't source from trade-ins.

Revenue model: suppliers pay per click for a "Sponsored" slot at the top of
the supplier list. Trust rules, enforced here and covered by tests:
* at most MAX_SPONSORED sponsored slots, always labeled,
* a sponsored supplier must actually cover the car's make (no irrelevant ads),
* every organic offer stays listed, sorted by price, and the cheapest one is
  flagged "Lowest price" whether or not it is sponsored,
* a click is charged only when an employee picks a sponsored offer, and never
  beyond the campaign's budget.
"""

from __future__ import annotations

import json

from . import catalog
from .db import now

MAX_SPONSORED = 2

# Typical new OEM price when a car/category has no interchange group (CAD, illustrative).

KIND_LABEL = {"oem": "OEM new", "aftermarket": "Aftermarket new", "recycled": "Recycled, tested"}


def _covers(makes_json: str | None, make: str) -> bool:
    return makes_json is None or make.lower() in {m.lower() for m in json.loads(makes_json)}


def base_price(req: dict) -> tuple[float, str]:
    """New OEM price for the needed part, and the name to put on the order."""
    groups = catalog.groups_fitting(req["make"], req["model"], req["year"], req["category"])
    if groups:
        return float(groups[0]["new_price"]), groups[0]["name"]
    name = catalog.STANDARD_PARTS[req["category"]][0] if req["category"] in catalog.STANDARD_PARTS else req["category"].replace("_", " ")
    return catalog.new_price(req["category"], req["make"]), name


def build_offers(db, req: dict) -> dict:
    """Organic offers sorted by price, plus up to MAX_SPONSORED sponsored slots."""
    new_price, part_name = base_price(req)
    organic = []
    for s in db.execute("SELECT * FROM pr_suppliers ORDER BY id"):
        if not _covers(s["makes"], req["make"]):
            continue
        organic.append({
            "supplier_id": s["id"], "supplier": s["name"], "country": s["country"], "language": s["language"],
            "kind": s["kind"], "kind_label": KIND_LABEL[s["kind"]],
            "price": round(new_price * s["price_factor"], -1), "delivery_days": s["delivery_days"],
        })
    organic.sort(key=lambda o: (o["price"], o["delivery_days"]))
    if organic:
        organic[0]["lowest_price"] = True
    by_supplier = {o["supplier_id"]: o for o in organic}

    sponsored = []
    campaigns = db.execute(
        "SELECT * FROM pr_ad_campaigns WHERE active = 1 AND budget - spent >= bid_per_click "
        "ORDER BY bid_per_click DESC, id").fetchall()
    for c in campaigns:
        offer = by_supplier.get(c["supplier_id"])
        if offer is None or not _covers(c["makes"], req["make"]):
            continue
        if c["categories"] and req["category"] not in json.loads(c["categories"]):
            continue
        if any(s["supplier_id"] == c["supplier_id"] for s in sponsored):
            continue
        sponsored.append({**offer, "sponsored": True, "campaign_id": c["id"], "headline": c["headline"]})
        db.execute("INSERT INTO pr_ad_events (campaign_id, request_id, kind, created_at) VALUES (?, ?, 'impression', ?)",
                   (c["id"], req["id"], now()))
        if len(sponsored) == MAX_SPONSORED:
            break
    db.commit()
    return {"part_name": part_name, "new_price": new_price, "sponsored": sponsored, "offers": organic}


def find_offer(db, req: dict, supplier_id: int) -> dict | None:
    """Recompute the offer server-side so a client can't change price or ad attribution."""
    new_price, _ = base_price(req)
    s = db.execute("SELECT * FROM pr_suppliers WHERE id = ?", (supplier_id,)).fetchone()
    if s is None or not _covers(s["makes"], req["make"]):
        return None
    return {"price": round(new_price * s["price_factor"], -1), "delivery_days": s["delivery_days"],
            "kind_label": KIND_LABEL[s["kind"]]}


def record_click(db, campaign_id: int, req: dict, supplier_id: int) -> float:
    """Charge one click if the campaign is real, belongs to the supplier and has budget. Returns the cost."""
    c = db.execute("SELECT * FROM pr_ad_campaigns WHERE id = ? AND supplier_id = ? AND active = 1",
                   (campaign_id, supplier_id)).fetchone()
    if c is None or c["budget"] - c["spent"] < c["bid_per_click"]:
        return 0.0
    shown = db.execute("SELECT 1 FROM pr_ad_events WHERE campaign_id = ? AND request_id = ? AND kind = 'impression'",
                       (campaign_id, req["id"])).fetchone()
    if not shown:
        return 0.0  # only charge for ads that were actually shown for this request
    db.execute("UPDATE pr_ad_campaigns SET spent = spent + ? WHERE id = ?", (c["bid_per_click"], campaign_id))
    db.execute("INSERT INTO pr_ad_events (campaign_id, request_id, kind, cost, created_at) VALUES (?, ?, 'click', ?, ?)",
               (campaign_id, req["id"], c["bid_per_click"], now()))
    return c["bid_per_click"]


def report(db) -> dict:
    rows = db.execute(
        "SELECT c.id, c.headline, s.name AS supplier, c.bid_per_click, c.budget, c.spent, "
        "SUM(e.kind = 'impression') AS impressions, SUM(e.kind = 'click') AS clicks "
        "FROM pr_ad_campaigns c JOIN pr_suppliers s ON s.id = c.supplier_id "
        "LEFT JOIN pr_ad_events e ON e.campaign_id = c.id GROUP BY c.id ORDER BY c.id").fetchall()
    campaigns = []
    for r in rows:
        imp, clk = r["impressions"] or 0, r["clicks"] or 0
        campaigns.append({**dict(r), "impressions": imp, "clicks": clk,
                          "ctr": round(100 * clk / imp, 1) if imp else 0.0})
    return {"revenue": round(sum(c["spent"] for c in campaigns), 2), "campaigns": campaigns}
