"""HTTP API for the parts reuse module (FastAPI)."""

from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import (afterlife, catalog, clippy, config, dashboard, db as store, images, market, matching, net, offers,
               part_images, part_prices, vin as vinlib)

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
STATIC = Path(__file__).resolve().parent.parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    store.clear_demo_copy()
    conn = store.connect()
    store.init(conn)
    conn.close()
    yield
    store.clear_demo_copy()


app = FastAPI(title="Lazarus Parts Reuse", version="0.1.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")
app.include_router(dashboard.router)
# The teammates' overall dashboard reads /api/dashboard/* from the browser. Read-only (GET), no cookies.
app.add_middleware(CORSMiddleware, allow_origins=config.DASHBOARD_ORIGINS, allow_methods=["GET"],
                   allow_headers=["*"], allow_credentials=False)


get_db = store.get_db


def _one(conn, sql: str, params: tuple, what: str) -> dict:
    row = conn.execute(sql, params).fetchone()
    if row is None:
        raise HTTPException(404, f"{what} not found")
    return dict(row)


# ------------------------------------------------------------------ models

class VehicleIn(BaseModel):
    vin: str
    mileage_km: int | None = Field(None, ge=0)
    dealership_id: int = config.HOME_DEALERSHIP_ID
    # Filled by the employee when the decode is incomplete (e.g. offline).
    year: int | None = None
    make: str | None = None
    model: str | None = None
    trim: str | None = None
    engine: str | None = None


class PartIn(BaseModel):
    group_id: str
    condition: Literal["A", "B", "C"]
    price: float | None = Field(None, gt=0)
    shared: bool = True
    notes: str | None = None


class SearchIn(BaseModel):
    category: str
    vin: str | None = None
    year: int | None = None
    make: str | None = None
    model: str | None = None
    trim: str | None = None
    engine: str | None = None
    dealership_id: int = config.HOME_DEALERSHIP_ID
    include_network: bool = True


class SelectIn(BaseModel):
    part_id: int


class DecisionIn(BaseModel):
    employee: str = Field(min_length=1)
    decision: Literal["approve", "reject"]
    checks_done: list[int] = []  # indexes of checklist items the employee ticked


class OrderDraftIn(BaseModel):
    supplier_id: int
    campaign_id: int | None = None  # set when the employee picked a sponsored listing
    quantity: int = Field(1, ge=1)
    part_description: str | None = None
    notes: str | None = None


class OrderApproveIn(BaseModel):
    employee: str = Field(min_length=1)


class TradeIn(BaseModel):
    part_id: int
    from_dealership_id: int
    kind: Literal["purchase", "trade"]
    offered_part_id: int | None = None  # required for a trade: one of the requester's parts
    offer_price: float | None = Field(None, ge=0)
    message: str | None = None


class PartUpdate(BaseModel):
    shared: bool | None = None
    price: float | None = Field(None, gt=0)


class TradeDecisionIn(BaseModel):
    dealership_id: int  # must be the dealership that owns the part
    decision: Literal["accept", "decline"]


# ------------------------------------------------------------------ pages and meta

@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/health")
def health(conn=Depends(get_db)):
    return {
        "ok": True,
        "online": net.online(),
        "clippy": "claude" if clippy.available() else "templates",
        "part_photos": {
            "ebay_configured": part_images.ebay_configured(),
            "ebay_calls_used": part_images.calls_used(conn),
            "ebay_budget": config.EBAY_BUDGET,
        },
        "vehicle_images": {
            "configured": images.configured(),
            "cached": images.cached_count(conn),
            "calls_used": images.calls_used(conn),
            "budget": config.VEHICLE_IMAGES_BUDGET,
        },
        "market_values": {
            "configured": bool(config.MARKET_VALUES_API_KEY),
            "calls_used": market.calls_used(conn),
            "budget": config.MARKET_VALUES_BUDGET,
        },
    }


@app.get("/api/dealerships")
def dealerships(conn=Depends(get_db)):
    return [dict(r) for r in conn.execute("SELECT * FROM pr_dealerships ORDER BY id")]


@app.get("/api/suppliers")
def suppliers(conn=Depends(get_db)):
    return [dict(r) for r in conn.execute("SELECT * FROM pr_suppliers ORDER BY id")]


@app.get("/api/catalog")
def catalog_for(make: str, model: str, year: int):
    """Parts that can be saved from a vehicle: listed fits, then standard parts for the rest."""
    return catalog.salvageable(make, model, year)


@app.get("/api/categories")
def categories():
    return catalog.categories()


# ------------------------------------------------------------------ VIN and trade-ins

@app.get("/api/images/{vin}", include_in_schema=False)
def vehicle_image(vin: str, conn=Depends(get_db)):
    """Rendered photo of a car (VinAudit, cached). 404 means: show the drawn diagram instead."""
    try:
        vin = vinlib.normalize(vin)
    except vinlib.VinError as exc:
        raise HTTPException(422, str(exc))
    found = images.get_image(conn, vin)
    if found is None:
        raise HTTPException(404, "No image for this car")
    data, content_type = found
    return Response(content=data, media_type=content_type, headers={"Cache-Control": "public, max-age=86400"})


@app.get("/api/part-photo")
def part_photo(category: str, make: str | None = None, model: str | None = None, conn=Depends(get_db)):
    """A real photo of a part: eBay listing, bundled openly licensed photo, or Wikimedia Commons.
    Returns {"photo": null} when there is none (the UI then shows no picture)."""
    if category not in catalog.categories():
        raise HTTPException(422, "Unknown category")
    return {"category": category, "photo": part_images.photo_for(conn, category, make, model)}


@app.get("/api/part-price")
def part_price(category: str, make: str | None = None, model: str | None = None, conn=Depends(get_db)):
    """Price check for a part: our new-price estimate, plus eBay used listings when eBay keys are set."""
    if category not in catalog.categories():
        raise HTTPException(422, "Unknown category")
    return {"category": category, **part_prices.estimate(category, make),
            "used_market": part_prices.used_market(conn, category, make, model)}


@app.get("/api/vin/{vin}")
def decode_vin(vin: str, conn=Depends(get_db)):
    try:
        return vinlib.decode(conn, vin)
    except vinlib.VinError as exc:
        raise HTTPException(422, str(exc))


@app.post("/api/vehicles", status_code=201)
def register_vehicle(body: VehicleIn, conn=Depends(get_db)):
    try:
        decoded = vinlib.decode(conn, body.vin)
    except vinlib.VinError as exc:
        raise HTTPException(422, str(exc))
    # Employee-entered values win over the decode.
    data = {k: getattr(body, k) or decoded.get(k) for k in ("year", "make", "model", "trim", "engine")}
    missing = [k for k in ("year", "make", "model") if not data[k]]
    if missing:
        raise HTTPException(422, f"Could not decode {', '.join(missing)} from the VIN. Please enter them.")
    _one(conn, "SELECT id FROM pr_dealerships WHERE id = ?", (body.dealership_id,), "Dealership")
    if conn.execute("SELECT 1 FROM pr_vehicles WHERE vin = ?", (decoded["vin"],)).fetchone():
        raise HTTPException(409, "This VIN is already registered")
    cur = conn.execute(
        "INSERT INTO pr_vehicles (vin, year, make, model, trim, engine, mileage_km, dealership_id, decode_source, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (decoded["vin"], data["year"], data["make"], data["model"], data["trim"], data["engine"],
         body.mileage_km, body.dealership_id, decoded["source"], store.now()))
    conn.commit()
    return {**_one(conn, "SELECT * FROM pr_vehicles WHERE id = ?", (cur.lastrowid,), "Vehicle"),
            "check_digit_ok": decoded["check_digit_ok"],
            "salvageable_groups": catalog.salvageable(data["make"], data["model"], data["year"])}


@app.get("/api/vehicles")
def list_vehicles(dealership_id: int | None = None, conn=Depends(get_db)):
    sql = ("SELECT v.*, d.name AS dealership_name, "
           "(SELECT COUNT(*) FROM pr_parts p WHERE p.vehicle_id = v.id AND p.status = 'available') AS parts_available "
           "FROM pr_vehicles v JOIN pr_dealerships d ON d.id = v.dealership_id")
    params: tuple = ()
    if dealership_id:
        sql += " WHERE v.dealership_id = ?"
        params = (dealership_id,)
    return [dict(r) for r in conn.execute(sql + " ORDER BY v.id DESC", params)]


@app.post("/api/vehicles/{vehicle_id}/parts", status_code=201)
def add_part(vehicle_id: int, body: PartIn, conn=Depends(get_db)):
    veh = _one(conn, "SELECT * FROM pr_vehicles WHERE id = ?", (vehicle_id,), "Vehicle")
    try:
        group = catalog.group_by_id(body.group_id, veh["make"])
    except KeyError as exc:
        raise HTTPException(422, str(exc))
    if group.get("generic"):
        if any(g["category"] == group["category"] for g in catalog.groups_fitting(veh["make"], veh["model"], veh["year"])):
            raise HTTPException(422, f"This car has a listed {group['name'].lower()} in the fitment table. Save that one instead")
    elif not catalog.fits(group, veh["make"], veh["model"], veh["year"]):
        raise HTTPException(422, f"{group['name']} ({group['id']}) is not listed for a "
                                 f"{veh['year']} {veh['make']} {veh['model']}")
    price = body.price or store.default_price(group["new_price"], body.condition)
    cur = conn.execute(
        "INSERT INTO pr_parts (vehicle_id, dealership_id, group_id, condition, price, shared, notes, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (vehicle_id, veh["dealership_id"], group["id"], body.condition, price, int(body.shared), body.notes, store.now()))
    conn.commit()
    return _part_view(conn, cur.lastrowid)


def _part_view(conn, part_id: int) -> dict:
    p = _one(conn,
             "SELECT p.*, v.vin, v.year, v.make, v.model, v.mileage_km, d.name AS dealership_name "
             "FROM pr_parts p JOIN pr_vehicles v ON v.id = p.vehicle_id JOIN pr_dealerships d ON d.id = p.dealership_id "
             "WHERE p.id = ?", (part_id,), "Part")
    g = catalog.group_by_id(p["group_id"], p["make"])
    safety_critical = bool(p.get("safety_critical"))
    return {
        **p,
        "shared": bool(p["shared"]),
        "safety_critical": safety_critical,
        "reusable": not safety_critical,
        "safety_note": "not reusable, safety part" if safety_critical else None,
        "part_name": p.get("part_name") or g["name"],
        "category": g["category"],
        "new_price": float(p["new_oem_price"]) if p.get("new_oem_price") else g["new_price"],
    }


@app.get("/api/parts")
def list_parts(dealership_id: int | None = None, status: str | None = None, conn=Depends(get_db)):
    sql = "SELECT p.id FROM pr_parts p JOIN pr_vehicles v ON v.id = p.vehicle_id WHERE 1=1"
    params: list = []
    if dealership_id:
        sql += " AND p.dealership_id = ?"
        params.append(dealership_id)
    if status:
        sql += " AND p.status = ?"
        params.append(status)
    return [_part_view(conn, r["id"]) for r in conn.execute(sql + " ORDER BY p.id", params)]


@app.patch("/api/parts/{part_id}")
def update_part(part_id: int, body: PartUpdate, conn=Depends(get_db)):
    """Share a part with the dealer network (or stop sharing), or change its price."""
    _part_view(conn, part_id)
    if body.shared is not None:
        conn.execute("UPDATE pr_parts SET shared = ? WHERE id = ?", (int(body.shared), part_id))
    if body.price is not None:
        conn.execute("UPDATE pr_parts SET price = ? WHERE id = ?", (body.price, part_id))
    conn.commit()
    return _part_view(conn, part_id)


# ------------------------------------------------------------------ matching and approval

def _resolve_target(conn, body: SearchIn) -> dict:
    target = {"vin": None, "year": body.year, "make": body.make, "model": body.model,
              "trim": body.trim, "engine": body.engine}
    if body.vin:
        try:
            decoded = vinlib.decode(conn, body.vin)
        except vinlib.VinError as exc:
            raise HTTPException(422, str(exc))
        target["vin"] = decoded["vin"]
        for k in ("year", "make", "model", "trim", "engine"):
            target[k] = target[k] or decoded.get(k)
    missing = [k for k in ("year", "make", "model") if not target[k]]
    if missing:
        raise HTTPException(422, f"Need {', '.join(missing)} for the car being repaired")
    return target


@app.post("/api/requests", status_code=201)
def search_parts(body: SearchIn, conn=Depends(get_db)):
    """Create a part request for a car being repaired and return ranked matches."""
    if body.category not in catalog.categories():
        raise HTTPException(422, f"Unknown category. Use one of: {', '.join(catalog.categories())}")
    target = _resolve_target(conn, body)
    cur = conn.execute(
        "INSERT INTO pr_part_requests (dealership_id, vin, year, make, model, trim, engine, category, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (body.dealership_id, target["vin"], target["year"], target["make"], target["model"],
         target["trim"], target["engine"], body.category, store.now()))
    conn.commit()
    matches = matching.find_matches(conn, target, body.category, body.dealership_id, body.include_network)
    target_view = {**target, "image_url": images.image_url_for(conn, target.get("vin"))}
    return {"request_id": cur.lastrowid, "target": target_view, "category": body.category,
            "matches": matches, "no_match": not matches}


def _request(conn, request_id: int) -> dict:
    return _one(conn, "SELECT * FROM pr_part_requests WHERE id = ?", (request_id,), "Request")


@app.post("/api/requests/{request_id}/select", status_code=201)
def select_match(request_id: int, body: SelectIn, conn=Depends(get_db)):
    """Pick a match. Creates a pending approval with a verification checklist."""
    req = _request(conn, request_id)
    target = {k: req[k] for k in ("vin", "year", "make", "model", "trim", "engine")}
    matches = matching.find_matches(conn, target, req["category"], req["dealership_id"])
    match = next((m for m in matches if m["part_id"] == body.part_id), None)
    if match is None:
        raise HTTPException(409, "That part is no longer available for this request")

    review = clippy.review_match(match, target)
    confidence = round(max(0.05, min(0.99, match["confidence"] + review["adjustment"])), 2)
    checklist = match["checklist"] + review["extra_checks"]
    cur = conn.execute(
        "INSERT INTO pr_approvals (request_id, part_id, confidence, savings, checklist, clippy_note, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (request_id, body.part_id, confidence, match["savings"], json.dumps(checklist), review["note"], store.now()))
    conn.commit()
    return {**_approval_view(conn, cur.lastrowid), "match": match, "clippy": review}


def _approval_view(conn, approval_id: int) -> dict:
    a = _one(conn, "SELECT * FROM pr_approvals WHERE id = ?", (approval_id,), "Approval")
    a["checklist"] = json.loads(a["checklist"])
    a["part"] = _part_view(conn, a["part_id"])
    return a


@app.get("/api/approvals")
def list_approvals(status: str | None = None, conn=Depends(get_db)):
    sql, params = "SELECT id FROM pr_approvals", ()
    if status:
        sql, params = sql + " WHERE status = ?", (status,)
    return [_approval_view(conn, r["id"]) for r in conn.execute(sql + " ORDER BY id DESC", params)]


@app.post("/api/approvals/{approval_id}/decide")
def decide_approval(approval_id: int, body: DecisionIn, conn=Depends(get_db)):
    """Employee approves or rejects. Approval requires every checklist item ticked."""
    a = _approval_view(conn, approval_id)
    if a["status"] != "pending":
        raise HTTPException(409, f"Already {a['status']}")
    req = _request(conn, a["request_id"])
    trade_id = None

    if body.decision == "approve":
        missing = [item for i, item in enumerate(a["checklist"]) if i not in set(body.checks_done)]
        if missing:
            raise HTTPException(422, {"message": "Finish the verification checklist first", "unchecked": missing})
        part = a["part"]
        if part["status"] != "available":
            raise HTTPException(409, "Part was taken by another job")
        conn.execute("UPDATE pr_parts SET status = 'reserved' WHERE id = ?", (part["id"],))
        if part["dealership_id"] != req["dealership_id"]:
            # Part belongs to another dealership: send them a purchase request.
            cur = conn.execute(
                "INSERT INTO pr_trade_requests (part_id, from_dealership_id, to_dealership_id, kind, offer_price, message,"
                " approval_id, created_at) VALUES (?, ?, ?, 'purchase', ?, ?, ?, ?)",
                (part["id"], req["dealership_id"], part["dealership_id"], part["price"],
                 f"Needed for a {req['year']} {req['make']} {req['model']} repair", approval_id, store.now()))
            trade_id = cur.lastrowid
        conn.execute("UPDATE pr_part_requests SET status = 'matched' WHERE id = ?", (req["id"],))

    conn.execute("UPDATE pr_approvals SET status = ?, employee = ?, decided_at = ? WHERE id = ?",
                 ("approved" if body.decision == "approve" else "rejected", body.employee, store.now(), approval_id))
    conn.commit()
    return {**_approval_view(conn, approval_id), "trade_request_id": trade_id}


# ------------------------------------------------------------------ supplier orders (no match)

@app.post("/api/requests/{request_id}/supplier-order", status_code=201)
def draft_order(request_id: int, body: OrderDraftIn, conn=Depends(get_db)):
    req = _request(conn, request_id)
    supplier = _one(conn, "SELECT * FROM pr_suppliers WHERE id = ?", (body.supplier_id,), "Supplier")
    dealer = _one(conn, "SELECT * FROM pr_dealerships WHERE id = ?", (req["dealership_id"],), "Dealership")
    part = body.part_description or req["category"].replace("_", " ")
    vehicle = " ".join(str(x) for x in (req["year"], req["make"], req["model"], req["trim"]) if x)
    offer = offers.find_offer(conn, req, supplier["id"])
    notes = body.notes
    if offer:
        listed = f"Your listed price: CA${offer['price']:,.0f} ({offer['kind_label']}), delivery {offer['delivery_days']} days."
        notes = f"{listed} {notes}" if notes else listed
    draft = clippy.draft_supplier_order(part=part, vehicle=vehicle, vin=req["vin"], qty=body.quantity,
                                        supplier=supplier, dealer=dealer["name"], notes=notes)
    campaign_id = None
    if body.campaign_id is not None and offers.record_click(conn, body.campaign_id, req, supplier["id"]) > 0:
        campaign_id = body.campaign_id
    cur = conn.execute(
        "INSERT INTO pr_supplier_orders (request_id, supplier_id, language, subject, body, body_english, drafted_by,"
        " quoted_price, delivery_days, campaign_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (request_id, supplier["id"], supplier["language"], draft["subject"], draft["body"],
         f"{draft['subject_english']}\n\n{draft['body_english']}", draft["drafted_by"],
         offer["price"] if offer else None, offer["delivery_days"] if offer else None, campaign_id, store.now()))
    conn.commit()
    return {**_one(conn, "SELECT * FROM pr_supplier_orders WHERE id = ?", (cur.lastrowid,), "Order"),
            "supplier": supplier}


@app.get("/api/requests/{request_id}/offers")
def supplier_offers(request_id: int, conn=Depends(get_db)):
    """Supplier quotes for a part we can't source from trade-ins, with labeled sponsored slots."""
    return offers.build_offers(conn, _request(conn, request_id))


@app.get("/api/ads/report")
def ads_report(conn=Depends(get_db)):
    """Sponsored listing performance and platform revenue (pay per click)."""
    return offers.report(conn)


@app.get("/api/demo/scenario")
def demo_scenario():
    """VINs used by the guided demo. Their decodes are cached; the cars are not registered yet."""
    return [{"vin": vin, **d} for vin, d in store.DEMO_ARRIVALS.items()]


@app.post("/api/sync/backend")
def sync_backend(conn=Depends(get_db)):
    """Sync donor vehicles and donor_vehicle parts from the team's backend tables idempotently."""
    return store.sync_backend_donors(conn)


@app.post("/api/demo/reset")
def demo_reset():
    """Start a fresh demo session on an isolated copy of data/snapshot.json.

    Never drops, truncates, or mutates the shared database or data/snapshot.json.
    """
    store.reset_demo_copy()
    return {"ok": True}


@app.get("/api/supplier-orders")
def list_orders(dealership_id: int = config.HOME_DEALERSHIP_ID, conn=Depends(get_db)):
    return [dict(r) for r in conn.execute(
        "SELECT o.*, s.name AS supplier_name, s.email AS supplier_email FROM pr_supplier_orders o "
        "JOIN pr_suppliers s ON s.id = o.supplier_id JOIN pr_part_requests r ON r.id = o.request_id "
        "WHERE r.dealership_id = ? ORDER BY o.id DESC", (dealership_id,))]


@app.post("/api/supplier-orders/{order_id}/approve")
def approve_order(order_id: int, body: OrderApproveIn, conn=Depends(get_db)):
    """Marks the draft approved for sending. Sending email is left to the employee's mail client."""
    order = _one(conn, "SELECT * FROM pr_supplier_orders WHERE id = ?", (order_id,), "Order")
    if order["status"] != "draft":
        raise HTTPException(409, "Already approved")
    conn.execute("UPDATE pr_supplier_orders SET status = 'approved', employee = ? WHERE id = ?", (body.employee, order_id))
    conn.execute("UPDATE pr_part_requests SET status = 'ordered' WHERE id = ?", (order["request_id"],))
    conn.commit()
    return _one(conn, "SELECT * FROM pr_supplier_orders WHERE id = ?", (order_id,), "Order")


# ------------------------------------------------------------------ dealership network

@app.get("/api/marketplace")
def marketplace(dealership_id: int = config.HOME_DEALERSHIP_ID, category: str | None = None, conn=Depends(get_db)):
    """Shared, available parts at *other* dealerships."""
    rows = conn.execute(
        "SELECT p.id FROM pr_parts p JOIN pr_vehicles v ON v.id = p.vehicle_id "
        "WHERE p.shared = 1 AND p.status = 'available' AND COALESCE(p.safety_critical, 0) = 0 AND p.dealership_id != ? ORDER BY p.id",
        (dealership_id,)).fetchall()
    parts = [_part_view(conn, r["id"]) for r in rows]
    return [p for p in parts if category is None or p["category"] == category]


@app.post("/api/trade-requests", status_code=201)
def create_trade(body: TradeIn, conn=Depends(get_db)):
    """Ask another dealership for one of its shared parts, paying for it or swapping one of ours."""
    part = _part_view(conn, body.part_id)
    _one(conn, "SELECT id FROM pr_dealerships WHERE id = ?", (body.from_dealership_id,), "Dealership")
    if part["dealership_id"] == body.from_dealership_id:
        raise HTTPException(422, "That part is already at your dealership")
    if not part["shared"] or part["status"] != "available":
        raise HTTPException(409, "Part is not available to other dealerships")
    if body.kind == "trade":
        if body.offered_part_id is None:
            raise HTTPException(422, "A trade needs one of your parts to offer in exchange")
        offered = _part_view(conn, body.offered_part_id)
        if offered["dealership_id"] != body.from_dealership_id or offered["status"] != "available":
            raise HTTPException(422, "You can only offer an available part from your own stock")
    elif body.offered_part_id is not None:
        raise HTTPException(422, "Only trades include an offered part")
    cur = conn.execute(
        "INSERT INTO pr_trade_requests (part_id, from_dealership_id, to_dealership_id, kind, offered_part_id, offer_price,"
        " message, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (body.part_id, body.from_dealership_id, part["dealership_id"], body.kind, body.offered_part_id,
         body.offer_price if body.kind == "purchase" else None, body.message, store.now()))
    conn.commit()
    return _trade_view(conn, cur.lastrowid)


def _trade_view(conn, trade_id: int) -> dict:
    t = _one(conn, "SELECT t.*, d.name AS from_dealership_name FROM pr_trade_requests t "
                   "JOIN pr_dealerships d ON d.id = t.from_dealership_id WHERE t.id = ?", (trade_id,), "Trade request")
    t["part"] = _part_view(conn, t["part_id"])
    t["offered_part"] = _part_view(conn, t["offered_part_id"]) if t["offered_part_id"] else None
    return t


@app.get("/api/trade-requests")
def list_trades(dealership_id: int = config.HOME_DEALERSHIP_ID, conn=Depends(get_db)):
    """Incoming (someone wants our part) and outgoing (we asked) requests."""
    rows = conn.execute("SELECT id, to_dealership_id FROM pr_trade_requests "
                        "WHERE from_dealership_id = ? OR to_dealership_id = ? ORDER BY id DESC",
                        (dealership_id, dealership_id)).fetchall()
    trades = [(_trade_view(conn, r["id"]), r["to_dealership_id"]) for r in rows]
    return {"incoming": [t for t, to in trades if to == dealership_id],
            "outgoing": [t for t, to in trades if to != dealership_id]}


@app.post("/api/trade-requests/{trade_id}/respond")
def respond_trade(trade_id: int, body: TradeDecisionIn, conn=Depends(get_db)):
    """The owning dealership accepts or declines. Accepting moves ownership of the part(s)."""
    t = _trade_view(conn, trade_id)
    if t["status"] != "pending":
        raise HTTPException(409, f"Already {t['status']}")
    seller = t["to_dealership_id"]
    if body.dealership_id != seller:
        raise HTTPException(403, "Only the dealership that owns the part can respond")
    if body.decision == "accept":
        offered = t["offered_part"]
        if t["kind"] == "trade" and (offered["status"] != "available" or offered["dealership_id"] != t["from_dealership_id"]):
            raise HTTPException(409, "The part offered in exchange is no longer available")
        # A part the requesting employee already approved for a repair stays reserved for that job.
        status = "reserved" if t["approval_id"] else "available"
        conn.execute("UPDATE pr_parts SET dealership_id = ?, status = ?, shared = 0 WHERE id = ?",
                     (t["from_dealership_id"], status, t["part_id"]))
        if t["kind"] == "trade":
            conn.execute("UPDATE pr_parts SET dealership_id = ?, shared = 0 WHERE id = ?", (seller, offered["id"]))
    elif t["approval_id"]:
        # Release the hold placed when the requesting employee approved the match.
        conn.execute("UPDATE pr_parts SET status = 'available' WHERE id = ?", (t["part_id"],))
    conn.execute("UPDATE pr_trade_requests SET status = ?, decided_at = ? WHERE id = ?",
                 ("accepted" if body.decision == "accept" else "declined", store.now(), trade_id))
    conn.commit()
    return _trade_view(conn, trade_id)


# ------------------------------------------------------------------ values and summary

@app.get("/api/vehicles/{vehicle_id}/value")
def vehicle_value(vehicle_id: int, conn=Depends(get_db)):
    """Whole-car market value (VinAudit, cached) next to the value of its recorded parts."""
    veh = _one(conn, "SELECT * FROM pr_vehicles WHERE id = ?", (vehicle_id,), "Vehicle")
    parts_total = conn.execute("SELECT COALESCE(SUM(price), 0) AS s FROM pr_parts WHERE vehicle_id = ?",
                               (vehicle_id,)).fetchone()["s"]
    result = {"vehicle_id": vehicle_id, "parts_value": parts_total, "market": None, "market_error": None}
    try:
        result["market"] = market.get_market_value(conn, veh["vin"], veh["mileage_km"])
    except market.MarketValueUnavailable as exc:
        result["market_error"] = str(exc)
    return result


@app.get("/api/vehicles/{vehicle_id}/afterlife")
def vehicle_afterlife(vehicle_id: int, conn=Depends(get_db)):
    """Where each part of a trade-in went, money recovered, and kg kept out of the landfill."""
    result = afterlife.vehicle_afterlife(conn, vehicle_id)
    if result is None:
        raise HTTPException(404, "Vehicle not found")
    return result


@app.get("/api/summary")
def summary(dealership_id: int = config.HOME_DEALERSHIP_ID, conn=Depends(get_db)):
    """Numbers for the manager dashboard."""
    approved = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(a.savings), 0) AS s FROM pr_approvals a "
        "JOIN pr_part_requests r ON r.id = a.request_id WHERE a.status = 'approved' AND r.dealership_id = ?",
        (dealership_id,)).fetchone()
    inv = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(p.price), 0) AS s FROM pr_parts p JOIN pr_vehicles v ON v.id = p.vehicle_id "
        "WHERE p.status = 'available' AND p.dealership_id = ?", (dealership_id,)).fetchone()
    reqs = conn.execute("SELECT status, COUNT(*) AS n FROM pr_part_requests WHERE dealership_id = ? GROUP BY status",
                        (dealership_id,)).fetchall()
    return {
        "parts_reused": approved["n"],
        "savings_total": round(approved["s"], 2),
        "kg_diverted": afterlife.dealership_totals(conn, dealership_id)["kg_diverted"],
        "parts_in_stock": inv["n"],
        "stock_value": round(inv["s"], 2),
        "requests": {r["status"]: r["n"] for r in reqs},
        "pending_approvals": conn.execute("SELECT COUNT(*) FROM pr_approvals WHERE status = 'pending'").fetchone()[0],
        "network": {
            "shared_parts": conn.execute("SELECT COUNT(*) FROM pr_parts WHERE dealership_id = ? AND shared = 1 AND status = 'available'",
                                         (dealership_id,)).fetchone()[0],
            "incoming_pending": conn.execute(
                "SELECT COUNT(*) FROM pr_trade_requests WHERE status = 'pending' AND to_dealership_id = ?",
                (dealership_id,)).fetchone()[0],
            "deals_done": conn.execute(
                "SELECT COUNT(*) FROM pr_trade_requests WHERE status = 'accepted' AND from_dealership_id = ?",
                (dealership_id,)).fetchone()[0],
        },
    }
