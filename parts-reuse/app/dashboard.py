"""Integration port for the overall dealership dashboard and for Clippy.

Stable, read-only JSON under /api/dashboard/. Every response carries "module" and
"version" so the dashboard can check what it is reading. Field names only get added,
never renamed or removed, within version 1. CORS is enabled for GET (see config.DASHBOARD_ORIGINS).
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query

from . import afterlife, catalog, config, matching, offers, vin as vinlib
from .db import get_db

router = APIRouter(prefix="/api/dashboard", tags=["dashboard port"])
VERSION = 1


def _envelope(dealership_id: int | None, conn, **data) -> dict:
    dealer = None
    if dealership_id:
        row = conn.execute("SELECT id, name FROM pr_dealerships WHERE id = ?", (dealership_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Dealership not found")
        dealer = dict(row)
    return {"module": "parts_reuse", "version": VERSION, "generated_at": datetime.now(timezone.utc).isoformat(),
            "dealership": dealer, **data}


def _where(dealership_id: int | None, column: str) -> tuple[str, tuple]:
    return (f" AND {column} = ?", (dealership_id,)) if dealership_id else ("", ())


@router.get("/summary")
def summary(dealership_id: int | None = None, conn=Depends(get_db)):
    """Headline numbers. Omit dealership_id for the whole dealer network."""
    w, p = _where(dealership_id, "r.dealership_id")
    reused = conn.execute("SELECT COUNT(*) AS n, COALESCE(SUM(a.savings), 0) AS s FROM pr_approvals a "
                          "JOIN pr_part_requests r ON r.id = a.request_id WHERE a.status = 'approved'" + w, p).fetchone()
    w2, p2 = _where(dealership_id, "dealership_id")
    stock = conn.execute("SELECT COUNT(*) AS n, COALESCE(SUM(price), 0) AS s FROM pr_parts WHERE status = 'available'" + w2,
                         p2).fetchone()
    deal_filter = " AND (from_dealership_id = ? OR to_dealership_id = ?)" if dealership_id else ""
    deal_params = (dealership_id, dealership_id) if dealership_id else ()
    deals = conn.execute("SELECT COUNT(*) FROM pr_trade_requests WHERE status = 'accepted'" + deal_filter, deal_params).fetchone()[0]
    waiting = conn.execute("SELECT COUNT(*) FROM pr_trade_requests WHERE status = 'pending'"
                           + (" AND to_dealership_id = ?" if dealership_id else ""), (dealership_id,) if dealership_id else ()).fetchone()[0]
    w3, p3 = _where(dealership_id, "r.dealership_id")
    orders = conn.execute("SELECT COUNT(*) FROM pr_supplier_orders o JOIN pr_part_requests r ON r.id = o.request_id "
                          "WHERE o.status = 'approved'" + w3, p3).fetchone()[0]
    pending = conn.execute("SELECT COUNT(*) FROM pr_approvals a JOIN pr_part_requests r ON r.id = a.request_id "
                           "WHERE a.status = 'pending'" + w3, p3).fetchone()[0]
    life = afterlife.dealership_totals(conn, dealership_id)
    return _envelope(dealership_id, conn, currency="CAD", metrics={
        "savings_total": round(reused["s"], 2),
        "parts_reused": reused["n"],
        "kg_diverted": life["kg_diverted"],
        "money_recovered_from_trade_ins": life["money_recovered"],
        "parts_in_stock": stock["n"],
        "stock_value": round(stock["s"], 2),
        "partner_deals": deals,
        "partner_requests_waiting": waiting,
        "approvals_waiting": pending,
        "supplier_orders": orders,
        "ad_revenue": offers.report(conn)["revenue"],
    }, notes={"kg_diverted": afterlife.ESTIMATE_NOTE, "ad_revenue": "Network-wide supplier ad clicks"})


@router.get("/activity")
def activity(dealership_id: int | None = None, limit: int = Query(10, ge=1, le=100), conn=Depends(get_db)):
    """Recent events, newest first: trade-ins, reuses, partner deals, supplier orders."""
    w, p = _where(dealership_id, "v.dealership_id")
    events = [{"at": r["created_at"], "kind": "trade_in", "text": f"Took in a {r['car']}", "amount": None}
              for r in conn.execute("SELECT v.created_at, v.year || ' ' || v.make || ' ' || v.model AS car "
                                    "FROM pr_vehicles v WHERE 1=1" + w, p)]
    w, p = _where(dealership_id, "r.dealership_id")
    events += [{"at": r["decided_at"], "kind": "part_reused", "amount": r["savings"],
                "text": f"Reused a part on a {r['car']}: {catalog.group_by_id(r['group_id'])['name']}"}
               for r in conn.execute("SELECT a.decided_at, a.savings, p.group_id, r.year || ' ' || r.make || ' ' || r.model AS car "
                                     "FROM pr_approvals a JOIN pr_part_requests r ON r.id = a.request_id JOIN pr_parts p ON p.id = a.part_id "
                                     "WHERE a.status = 'approved'" + w, p)]
    events += [{"at": r["created_at"], "kind": "supplier_order", "amount": r["quoted_price"],
                "text": f"Ordered new from {r['supplier']}: {catalog.STANDARD_PARTS.get(r['category'], (r['category'],))[0]}"}
               for r in conn.execute("SELECT o.created_at, o.quoted_price, r.category, s.name AS supplier FROM pr_supplier_orders o "
                                     "JOIN pr_part_requests r ON r.id = o.request_id JOIN pr_suppliers s ON s.id = o.supplier_id "
                                     "WHERE o.status = 'approved'" + w, p)]
    f = " AND (t.from_dealership_id = ? OR t.to_dealership_id = ?)" if dealership_id else ""
    events += [{"at": r["decided_at"], "kind": "partner_deal", "amount": r["offer_price"],
                "text": f"{r['seller']} {'swapped' if r['kind'] == 'trade' else 'sold'} a part to {r['buyer']}: "
                        f"{catalog.group_by_id(r['group_id'])['name']}"}
               for r in conn.execute("SELECT t.decided_at, t.kind, t.offer_price, p.group_id, b.name AS buyer, s.name AS seller "
                                     "FROM pr_trade_requests t JOIN pr_parts p ON p.id = t.part_id "
                                     "JOIN pr_dealerships b ON b.id = t.from_dealership_id JOIN pr_dealerships s ON s.id = t.to_dealership_id "
                                     "WHERE t.status = 'accepted'" + f, (dealership_id, dealership_id) if dealership_id else ())]
    weight = {"part_reused": 3, "partner_deal": 2, "supplier_order": 1, "trade_in": 0}  # order within the same second
    events = sorted((e for e in events if e["at"]), key=lambda e: (e["at"], weight[e["kind"]]), reverse=True)[:limit]
    return _envelope(dealership_id, conn, events=events)


@router.get("/afterlife")
def afterlife_list(dealership_id: int | None = None, limit: int = Query(20, ge=1, le=200), conn=Depends(get_db)):
    """Per trade-in: parts given a new life, money recovered, kg kept from landfill. Details at detail_url."""
    w, p = _where(dealership_id, "dealership_id")
    cars = []
    for v in conn.execute("SELECT * FROM pr_vehicles WHERE 1=1" + w + " ORDER BY id DESC LIMIT ?", (*p, limit)):
        parts = conn.execute("SELECT * FROM pr_parts WHERE vehicle_id = ?", (v["id"],)).fetchall()
        fates = [afterlife.part_fate(conn, dict(x))["fate"] for x in parts]
        kg, money = afterlife.vehicle_afterlife_light(conn, v["id"])
        cars.append({"vehicle_id": v["id"], "vin": v["vin"], "car": f"{v['year']} {v['make']} {v['model']}",
                     "parts_recorded": len(parts), "parts_with_new_life": sum(f in ("reused", "sold", "swapped") for f in fates),
                     "money_recovered": round(money, 2), "kg_diverted": round(kg, 1),
                     "detail_url": f"/api/vehicles/{v['id']}/afterlife"})
    return _envelope(dealership_id, conn, cars=cars, notes={"kg_diverted": afterlife.ESTIMATE_NOTE})


_VIN = re.compile(r"\b[A-HJ-NPR-Z0-9]{17}\b", re.I)
_YEAR = re.compile(r"\b(19[89]\d|20[0-4]\d)\b")


def _known_cars(conn) -> tuple[set[str], dict[str, set[str]]]:
    """Makes, and models per make, from the fitment table and every car the app has seen."""
    from .seed.fitment import FITMENT_GROUPS

    makes, models = set(vinlib.WMI_MAKES.values()), {}
    pairs = [(m, md) for g in FITMENT_GROUPS for m, md, *_ in g["fits"]]
    pairs += [(r["make"], r["model"]) for r in conn.execute("SELECT DISTINCT make, model FROM pr_vehicles")]
    for make, model in pairs:
        makes.add(make)
        models.setdefault(make, set()).add(model)
    return makes, models


def _words(text: str) -> str:
    return " " + re.sub(r"[^a-z0-9]+", " ", text.lower()).strip() + " "


def _mentions(words: str, name: str) -> bool:
    """True if the name appears as whole words, spaced or joined ('CR-V', 'cr v', 'crv')."""
    spaced = _words(name)
    return spaced.strip() != "" and (spaced in words or f" {spaced.replace(' ', '')} " in words)


def parse_question(conn, q: str) -> dict:
    """Pull a VIN, year, make, model and part out of a question like
    'do we have a left headlight for a 2019 Honda Civic?'. Missing pieces stay None."""
    out = {"vin": None, "year": None, "make": None, "model": None, "part": q}
    if m := _VIN.search(q):
        out["vin"] = m.group(0).upper()
    if m := _YEAR.search(q):
        out["year"] = int(m.group(0))
    words = _words(q)
    makes, models = _known_cars(conn)
    for make in sorted(makes, key=len, reverse=True):
        if _mentions(words, make):
            out["make"] = make
            break
    candidates = models.get(out["make"], set()) if out["make"] else {md for ms in models.values() for md in ms}
    for model in sorted(candidates, key=len, reverse=True):
        if _mentions(words, model):
            out["model"] = model
            if not out["make"]:
                out["make"] = next(mk for mk, ms in models.items() if model in ms)
            break
    return out


@router.get("/ask")
def ask(q: str = Query(..., min_length=3, description="Plain question, e.g. 'do we have a left headlight for a 2019 Honda Civic?'"),
        dealership_id: int = config.HOME_DEALERSHIP_ID, conn=Depends(get_db)):
    """For Clippy or a search box: one plain-language question in, matches and a sentence out. Read-only."""
    parsed = parse_question(conn, q)
    if not catalog.parse_part(q):
        return _envelope(dealership_id, conn, understood=parsed, matches=[], total_matches=0,
                         answer="Which part? For example: alternator, left headlight, ECU, transmission.")
    if not parsed["vin"] and not all(parsed[k] for k in ("year", "make", "model")):
        need = [k for k in ("year", "make", "model") if not parsed[k]]
        return _envelope(dealership_id, conn, understood=parsed, matches=[], total_matches=0,
                         answer=f"Which car? I still need the {', '.join(need)} (or the VIN).")
    return lookup(part=q, vin=parsed["vin"], year=parsed["year"], make=parsed["make"], model=parsed["model"],
                  engine=None, dealership_id=dealership_id, limit=3, conn=conn)


@router.get("/lookup")
def lookup(part: str = Query(..., description="Part in plain words, e.g. 'left headlight', 'ECU', 'water pump'"),
           vin: str | None = None, year: int | None = None, make: str | None = None, model: str | None = None,
           engine: str | None = None, dealership_id: int = config.HOME_DEALERSHIP_ID, limit: int = Query(3, ge=1, le=10),
           conn=Depends(get_db)):
    """For Clippy: 'do we have a <part> for a <year make model>?' Read-only: nothing is reserved or recorded."""
    category = catalog.parse_part(part)
    if not category:
        raise HTTPException(422, {"message": f"Unknown part '{part}'", "known_parts": catalog.categories()})
    target = {"vin": None, "year": year, "make": make, "model": model, "trim": None, "engine": engine}
    if vin:
        try:
            d = vinlib.decode(conn, vin)
        except vinlib.VinError as exc:
            raise HTTPException(422, str(exc))
        target.update(vin=d["vin"], **{k: target[k] or d.get(k) for k in ("year", "make", "model", "trim", "engine")})
    missing = [k for k in ("year", "make", "model") if not target[k]]
    if missing:
        raise HTTPException(422, f"Need {', '.join(missing)} (or a VIN)")
    found = matching.find_matches(conn, target, category, dealership_id)
    car = f"{target['year']} {target['make']} {target['model']}"
    part_label = catalog.STANDARD_PARTS.get(category, (category.replace("_", " "),))[0].lower()
    top = [{"part_id": m["part_id"], "part_name": m["part_name"], "fit": m["match_type"],
            "confidence": m["confidence"], "condition": m["condition"], "price": m["price"],
            "savings": m["savings"], "location": m["dealership_name"] if m["external"] else "our stock",
            "donor": f"{m['donor']['year']} {m['donor']['make']} {m['donor']['model']}"} for m in found[:limit]]
    if top:
        b = top[0]
        answer = (f"Yes. {len(found)} used {part_label} option{'s' if len(found) > 1 else ''} for the {car}. "
                  f"Best: from a {b['donor']} {'in our stock' if b['location'] == 'our stock' else 'at ' + b['location']}, "
                  f"${b['price']:,.0f}, saves ${b['savings']:,.0f}. "
                  "An employee must verify it before use.")
    else:
        answer = f"No used {part_label} for the {car}. The app can show supplier offers for a new one."
    return _envelope(dealership_id, conn, query={"part": part, "category": category, "car": car},
                     matches=top, total_matches=len(found), answer=answer)
