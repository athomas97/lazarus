# Lazarus Parts Reuse

Give trade-in cars an afterlife. When a dealership takes in a car that won't be resold whole, staff record its good parts. When another car needs a repair, Lazarus finds compatible parts from those trade-ins, at your dealership or at partner dealerships, and shows the savings and how confident the fit is. An employee verifies and approves every match. If nothing fits, Clippy drafts a supplier order in the supplier's language.

Built for any car dealership: the seed data mixes everyday cars (Honda, Toyota, Ford, GM, Nissan, Hyundai, Mazda, Jeep) with luxury and performance models (BMW, Mercedes-Benz, Audi, Porsche, Lexus, Land Rover, Cadillac, Maserati, Alfa Romeo).

## What it does

| Feature | Where in the code |
|---|---|
| Register a trade-in by VIN (NHTSA vPIC decode, cached, offline fallback) | `app/vin.py`, `POST /api/vehicles` |
| Take in any decoded car and record its salvageable parts: listed fits from the interchange table, plus a standard list (lights, doors, seats, wheels, alternator…) for every car | `POST /api/vehicles/{id}/parts` |
| Find parts for a car being repaired, ranked by fit, confidence and savings | `app/matching.py`, `POST /api/requests` |
| Employee verification checklist; approval is blocked until every item is ticked | `POST /api/approvals/{id}/decide` |
| Clippy reviews a match (note plus a confidence nudge capped at ±0.10) | `app/clippy.py` |
| No match: Clippy drafts a supplier email in Italian, German, French, Spanish or English, with an English copy | `POST /api/requests/{id}/supplier-order` |
| Dealer network: share parts, request to buy, offer a part swap, accept or decline; ownership moves on acceptance | `/api/marketplace`, `/api/trade-requests`, `PATCH /api/parts/{id}` |
| Each match shows the donor car → the car being fixed, with the part's spot highlighted. Real car photos (VinAudit Vehicle Images, cached per VIN, hard call budget) when set up, a drawn diagram otherwise | `app/images.py`, `GET /api/images/{vin}`, `static/app.js` |
| Whole-car market value (VinAudit, cached, hard call budget), shown on the Afterlife page against what the parts recovered | `app/market.py`, `GET /api/vehicles/{id}/value`, `GET /api/vehicles/{id}/afterlife` |
| No match: supplier offers with price and delivery, plus labeled "Sponsored" slots (pay per click) | `app/offers.py`, `GET /api/requests/{id}/offers`, `GET /api/ads/report` |
| A trade-in's afterlife: where each part went (reused on which car, sold or swapped to which dealer, still waiting), money recovered vs the car's scrap or trade-in value, kg kept out of the landfill | `app/afterlife.py`, `GET /api/vehicles/{id}/afterlife` |
| Dashboard port: stable read-only JSON for the overall dealership dashboard (CORS on), plus a plain-language "do we have this part?" endpoint for Clippy | `app/dashboard.py`, `/api/dashboard/*` |
| Real part photos: eBay listing photo, else a bundled openly licensed photo, else Wikimedia Commons (open licenses only, credited). No photo found = no picture | `app/part_images.py`, `GET /api/part-photo` |
| Manager numbers: savings, parts reused, stock, network activity | `GET /api/summary` |
| Guided demo of the whole workflow, plus Reset demo data (runs on a fresh copy of `data/snapshot.json`, never touching the shared DB or snapshot) | `static/guide.js`, `POST /api/demo/reset` |
| Works without Wi-Fi: a failed connection pauses all external calls for 60 s, so every screen falls back instantly (cached data, offline VIN decode, templates, drawn car diagram) | `app/net.py` |

Clippy is for staff only: it never talks to customers, never sends anything and never approves anything. Every output is a draft or suggestion for an employee.

## Run it

Requires Python 3.10+.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # optional: add keys, see below
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000. The app connects to the team's shared SQLite database (`DATABASE_URL`, defaulting to `sqlite:///backend/lazarus.db`, resolved relative to the repo root) and creates its own `pr_`-prefixed tables (`pr_vehicles`, `pr_parts`, etc.) with `CREATE TABLE IF NOT EXISTS` so they never clash with teammates' tables. On startup, `data/snapshot.json` is imported **only when our `pr_` tables are empty**—existing data is never dropped, truncated, or reseeded. API docs are at http://127.0.0.1:8000/docs.

Run the tests (they never touch the network):

```bash
pytest
```

## Run with Docker

From the repository root:

```bash
docker compose -f compose.demo.yaml up --build    # parts reuse on http://localhost:8090 (LAZARUS_PARTS_PORT to change)
docker compose -f compose.dev.yaml up --build     # parts reuse on http://localhost:8002, with hot reload
```

Parts reuse runs next to the Lazarus API in both stacks. They share one named volume mounted at `/data` (`DATABASE_URL=sqlite:////data/lazarus.db`), so the team tables and the `pr_` tables live in one SQLite file. API keys are loaded via `parts-reuse/.env` (`env_file`) and are never baked into the image.

### Keys (all optional)

| Variable | Used for | Without it |
|---|---|---|
| `ANTHROPIC_API_KEY` | Clippy match notes and translated supplier emails (Claude) | Built-in templates in 5 languages |
| `MARKET_VALUES_API_KEY` | VinAudit Market Values (trade-in value on the Afterlife page) | The Afterlife page compares to a rough scrap value instead |
| `VEHICLE_IMAGES_API_KEY` | VinAudit Vehicle Images (car photos on each match). Defaults to `MARKET_VALUES_API_KEY`; the account may need an Images trial | A drawn car diagram |
| `EBAY_CLIENT_ID`, `EBAY_CLIENT_SECRET` | eBay Browse API: part photos and a used-price check (cached, `EBAY_BUDGET` default 200, shared) | Bundled or Wikimedia Commons photos, or none |
| `DASHBOARD_ORIGINS` | Origins allowed to call the dashboard port from a browser, comma-separated | `*` (any origin, GET only) |
| `DATABASE_URL` | SQLite connection URL (relative paths resolve from the repo root) | `sqlite:///backend/lazarus.db` (shared team database) |
| `OFFLINE_MODE=1` | Never call external APIs | |

Keys are read from environment variables or a local `.env` (git-ignored). No key is stored in the code.

## A-to-Z test (about 5 minutes)

Start the app and open it. The app has three screens: **1 Take in a car**, **2 Find a part**, **3 Inbox**. A small **tour** card in the bottom-right corner walks you through the steps below. **Show me** fills in the VIN for each step, and the step ticks off when you finish it. **Start over** in the card (or **Reset demo data** at the bottom of the page) switches the session to a fresh temporary copy initialized from `data/snapshot.json`, leaving the shared database and `data/snapshot.json` untouched.

1. **A trade-in arrives.** On Take in a car, enter VIN `WDC0G4JB7HF012345` and 120,000 km, then click **Add car**. It decodes as a 2017 Mercedes-Benz GLC 300 with a 2.0L turbo.
2. **Save its good parts.** Tick the water pump and alternator, pick a condition, and click **Save**. Saved parts are shared with partner dealers by default.
3. **A customer car needs a part.** On Find a part, paste VIN `55SWF8DB6KU330912` (a 2019 C300), choose *water pump*, and click **Find part**. The pump from the GLC comes up as a strong match that saves $510. Each match shows where the part comes from and where it goes on the car. Click **Why?** to see the reasons behind the match.
4. **Check and approve.** Click **Use this part**. The **Approve** button stays disabled until every check is ticked. Once you approve, the saved total in the header goes up.
5. **Borrow from a partner.** Use VIN `5UXTY9C00L9B11882` (a 2020 BMW X3 M40i) and choose *transmission*. A partner dealer has a ZF 8-speed, which saves about $5,000. Use it and approve it. The partner gets a request, and the part is held for you.
6. **The partner says yes.** Switch the dealership menu in the header to Coastal Prestige Motors, open the **Inbox**, and click **Accept**. The transmission moves to Northshore's stock, reserved for the X3 job.
7. **Nothing fits.** Use VIN `ZAM57RTA3G1180455` (a 2016 Maserati Ghibli) and choose *headlight left*. There's no used part, so supplier offers appear instead. Sponsored ones are labeled, and the cheapest one is flagged. Click **Order**, then **Write the email with Clippy**, then **Approve order**. If you pick Ricambi Torino, Clippy writes the email in Italian and adds an English copy.
8. **Its afterlife.** On Take in a car, open **Trade-in cars** and click **Its afterlife** next to the GLC. You see where each part went (the water pump is repairing the C300), the money recovered against the car's scrap value (or its VinAudit trade-in value when a key is set), and the kg kept out of the landfill.

The header shows how much you saved. The Inbox shows the history, and **Supplier ads report** shows ad revenue.

**A car with a history.** The seed includes a 2017 Honda Civic traded in earlier this month: its starter already went into a CR-V repair and its hood was sold to Valley Motors. Open its afterlife from **Trade-in cars** to see a fuller story.

**Any car works.** Try VIN `2T1BURHE3EC020936` (a 2014 Toyota Corolla, not in the fitment table) on Take in a car: you get the standard parts list. Save the left headlight, then on Find a part use `2T1BURHE9GC552310` (a 2016 Corolla) and choose *headlight left*. It comes up as "Check carefully" with a part-number check.

Secondary tools are behind expanders. On Find a part, **Browse parts partner dealers are sharing** lets you buy or swap parts directly. On Take in a car, **Our parts in stock** has the sharing toggles and editable prices, and **Trade-in cars** opens each car's afterlife.

## Supplier ads (revenue model)

When no trade-in part fits, the dealer still needs the part, and suppliers want that order. Suppliers can pay for a **Sponsored** slot at the top of the supplier list (pay per click: a click is an employee choosing that offer to draft an order). Rules that keep the list trustworthy, enforced in `app/offers.py` and tested:

- At most 2 sponsored slots, always labeled.
- A supplier can only be sponsored for makes it actually covers.
- Every supplier that covers the make is still listed, sorted by price, and the cheapest is flagged "Lowest price", sponsored or not.
- Clicks are charged only for ads that were actually shown for that request, only to the right supplier, and never past the campaign budget. Prices are recomputed on the server, so a client can't change them.

Suppliers, quotes and campaigns in the seed are fictional.

## How matching works

1. The target car (from its VIN, or typed in) and the needed part category are looked up in the interchange table (`app/seed/fitment.py`). Each interchange group is one physical part plus every vehicle it fits.
2. Available parts in those groups are pulled from our stock and from parts other dealerships share.
3. Parts saved from a car that isn't in the table (`GEN-...` standard parts) match only the same make and model within 2 model years. They start at 0.65 (minus 0.05 per year apart), always show as "Check carefully", and the checklist asks for an OEM part number match. Clippy reviews them like any other match when a Claude key is set.
4. Each candidate gets a rule-based confidence score, starting at 0.90 for a listed fit (0.50 for a "possible" fit within 2 model years). Points come off for things a human must check: an engine requirement that can't be confirmed from the decode, a cross-brand or cross-model fit, high donor mileage on wear parts, parts that need programming, condition C. A clear engine mismatch removes the candidate. Every adjustment is shown to the employee.
5. Savings = new OEM price − reuse price − a flat $60 transfer cost if the part is at another dealership.
6. Selecting a match creates a pending approval with a verification checklist. Clippy can nudge confidence by at most ±0.10.

### About the seed data

The interchange table has 59 groups. Group IDs (`IC-...`) are our own, not OEM part numbers. Fitment and prices were assembled by hand for this demo and are illustrative. Verify against an OEM catalog before real use. A live source, for example eBay's Browse API compatibility data, could later supply groups in the same shape as `catalog.groups_fitting`.

Market values come from VinAudit's Market Values API (`GET https://marketvalue.vinaudit.com/v2/marketvalue`) with `country=canada` and `type=tradein` by default. Responses, including "no data" answers, are cached by VIN, mileage, type and country, so each car costs at most one trial query. VinAudit reads mileage in miles. The app stores kilometres and converts before sending (120,000 km is sent as 75,000 mi, rounded to 5,000 so the cache is reused). `MARKET_VALUES_MILEAGE_UNIT=km` sends kilometres unchanged.

Car photos come from VinAudit Vehicle Images (`GET https://images.vinaudit.com/v3/images`, `format=json`, white background, small, cropped). Each VIN costs at most one query: photos and definite "no image" answers are cached in SQLite, rate-limit and server errors are not. Calls stop at `VEHICLE_IMAGES_BUDGET` (default 40). If a photo is missing or fails to load, the card shows the drawn side-view diagram instead, so the visual always works offline.

## Connect Clippy and the main dashboard (quick start)

Employees can ask Clippy "do we have this part?" without opening the parts page. Start the parts app (`uvicorn app.main:app --port 8000`), then:

**1. Clippy asks in plain words.** One GET, one sentence back:

```bash
curl "http://127.0.0.1:8000/api/dashboard/ask?q=do%20we%20have%20an%20alternator%20for%20a%202020%20Honda%20CR-V"
```

```json
{"module": "parts_reuse", "version": 1,
 "query": {"part": "do we have an alternator for a 2020 Honda CR-V", "category": "alternator", "car": "2020 Honda CR-V"},
 "matches": [{"part_id": 1, "part_name": "Alternator, 1.5L turbo", "fit": "confirmed", "confidence": 0.87, "condition": "B",
              "price": 230.0, "savings": 420.0, "location": "our stock", "donor": "2017 Honda Civic"}],
 "total_matches": 1,
 "answer": "Yes. 1 used alternator option for the 2020 Honda CR-V. Best: from a 2017 Honda Civic in our stock, $230, saves $420. An employee must verify it before use."}
```

It understands a VIN, or a year, make and model, plus the part ("left headlight", "ECU", "gearbox", "passenger mirror"). If something is missing, `answer` asks for it ("Which car? I still need the model (or the VIN)."), so Clippy can read it out as is. It is read-only: nothing is reserved. Reserving still happens in the parts app, with an employee's checklist and approval.

**2. Give Clippy's model a tool.** Use structured fields when the model can fill them, with `/api/dashboard/lookup`:

```json
{
  "name": "find_used_part",
  "description": "Check whether our dealership or a partner dealer has a used part from a trade-in that fits a customer's car. Returns matches with price, savings and a short answer to read out. Read-only. Never tell a customer a part is reserved: an employee must verify and approve it in the parts app.",
  "input_schema": {
    "type": "object",
    "properties": {
      "part": {"type": "string", "description": "The part in plain words, e.g. 'left headlight', 'alternator', 'ECU'"},
      "vin": {"type": "string", "description": "17-character VIN of the car being repaired, if known"},
      "year": {"type": "integer"},
      "make": {"type": "string"},
      "model": {"type": "string"},
      "engine": {"type": "string", "description": "Optional, e.g. '2.0L 4-cyl turbo'"}
    },
    "required": ["part"]
  }
}
```

```python
# Run the tool when Clippy's model calls it
import httpx

def find_used_part(**args):
    r = httpx.get("http://127.0.0.1:8000/api/dashboard/lookup", params=args, timeout=10)
    return r.json()["answer"] if r.status_code == 200 else r.json()["detail"]
```

**3. Dashboard tiles.** Fetch from the browser (CORS is on for GET):

```js
const s = await fetch("http://127.0.0.1:8000/api/dashboard/summary?dealership_id=1").then((r) => r.json());
// s.metrics.savings_total, parts_reused, kg_diverted, partner_deals, ad_revenue, parts_in_stock
const feed = await fetch("http://127.0.0.1:8000/api/dashboard/activity?dealership_id=1&limit=5").then((r) => r.json());
// feed.events[i].text, e.g. "Reused a part on a 2019 Mercedes-Benz C-Class: Water pump, 2.0L M274"
```

Set `DASHBOARD_ORIGINS=http://localhost:3000` (your dashboard's address) to allow only that origin. The default is any origin.

## Dashboard port (reference)

The parts module is one piece of a bigger dealership dashboard (Clippy, leads, parts). The dashboard reads these read-only endpoints. Every response has `module`, `version` and `generated_at`. Within version 1, fields are only added, never renamed or removed. CORS allows GET from `DASHBOARD_ORIGINS` (default `*`). Pass `dealership_id` for one dealer, or leave it out for the whole network. Full schemas are at `/docs` under "dashboard port".

| Endpoint | Use it for |
|---|---|
| `GET /api/dashboard/summary?dealership_id=1` | Headline tiles: savings, parts reused, kg diverted, partner deals, ad revenue |
| `GET /api/dashboard/activity?dealership_id=1&limit=10` | A recent activity feed, newest first |
| `GET /api/dashboard/afterlife?dealership_id=1&limit=20` | Per trade-in totals, with `detail_url` for the full afterlife |
| `GET /api/vehicles/{id}/afterlife` | One car's afterlife, part by part |
| `GET /api/dashboard/ask?q=...` | Clippy or a search box: a plain question in, matches and an `answer` sentence out |
| `GET /api/dashboard/lookup?part=water pump&vin=...` (or `year`, `make`, `model`, `engine`) | The same with structured fields, for an LLM tool call |

```js
// From the dashboard
const r = await fetch("http://127.0.0.1:8000/api/dashboard/summary?dealership_id=1").then((x) => x.json());
tile("Saved by reusing parts", r.metrics.savings_total);
```

Example `GET /api/dashboard/summary?dealership_id=1` (after the A-to-Z test):

```json
{
  "module": "parts_reuse", "version": 1, "generated_at": "2026-11-28T21:14:18+00:00",
  "dealership": {"id": 1, "name": "Northshore Auto Group"},
  "currency": "CAD",
  "metrics": {
    "savings_total": 5730.0, "parts_reused": 3, "kg_diverted": 102.0,
    "money_recovered_from_trade_ins": 630.0, "parts_in_stock": 15, "stock_value": 7060.0,
    "partner_deals": 2, "partner_requests_waiting": 0, "approvals_waiting": 0,
    "supplier_orders": 1, "ad_revenue": 2.5
  },
  "notes": {"kg_diverted": "Weights are rough typical values per part. ...", "ad_revenue": "Network-wide supplier ad clicks"}
}
```

Example `GET /api/dashboard/activity?dealership_id=1&limit=2`:

```json
{"module": "parts_reuse", "version": 1, "dealership": {"id": 1, "name": "Northshore Auto Group"},
 "events": [
   {"at": "2026-11-28T21:14:08+00:00", "kind": "supplier_order", "amount": 3530.0, "text": "Ordered new from PrimeLux Parts: Headlight, left"},
   {"at": "2026-11-28T21:14:07+00:00", "kind": "partner_deal", "amount": 2730.0, "text": "Coastal Prestige Motors sold a part to Northshore Auto Group: ZF 8-speed automatic transmission"}
 ]}
```

`kind` is one of `trade_in`, `part_reused`, `partner_deal` or `supplier_order`.

Example `GET /api/dashboard/lookup?part=alternator&year=2020&make=Honda&model=CR-V&engine=1.5L%204-cyl%20turbo`:

```json
{"module": "parts_reuse", "version": 1,
 "query": {"part": "alternator", "category": "alternator", "car": "2020 Honda CR-V"},
 "matches": [{"part_id": 1, "part_name": "Alternator, 1.5L turbo", "fit": "confirmed", "confidence": 0.87,
              "condition": "B", "price": 230.0, "savings": 420.0, "location": "our stock", "donor": "2017 Honda Civic"}],
 "total_matches": 1,
 "answer": "Yes. 1 used alternator option for the 2020 Honda CR-V. Best: from a 2017 Honda Civic in our stock, $230, saves $420. An employee must verify it before use."}
```

`part` takes plain words ("left headlight", "ECU", "gearbox", "passenger mirror"). An unknown part returns 422 with the list of known parts. `fit` is `confirmed`, `possible` (same generation) or `unlisted` (car not in the fitment table).

## Part photos

Parts show real photos only, never drawings. If there's no photo, there's no picture.

1. **eBay Browse API** (`EBAY_CLIENT_ID` and `EBAY_CLIENT_SECRET`): a listing photo for make, model and part. Each search is cached, and calls stop at `EBAY_BUDGET`.
2. **Bundled photos** in `static/parts/photos/`, one per part category, with author, license and source page in `static/parts/photos/credits.json`. Run `python scripts/fetch_part_photos.py` to download them from Wikimedia Commons, then check them and delete any you don't like. If it reports HTTP 403, set `WIKIMEDIA_CONTACT` in `.env` to your email or project URL (Wikimedia asks API clients for a contact in the User-Agent) and run it again. It retries rate limits and skips photos already saved.
3. **Wikimedia Commons, live**: the same search at run time, cached per category.

Only Commons files whose license metadata says public domain, CC0, CC BY or CC BY-SA are used. The author and license show on hover and link to the file's Commons page. The car photos (VinAudit) and the car diagram that shows where a part sits are separate from part photos.

## Prices (estimates, and how to make them real)

- **New prices** for parts in the interchange table were set by hand per part. For parts without fit data, the app uses a typical new OEM price for a mainstream car, multiplied by 1.9 for premium brands (BMW, Lexus, Audi…) and 2.8 for exotic brands (Porsche, Maserati…). See `STANDARD_PARTS` and `PRICE_TIERS` in `app/catalog.py`. The UI says "about $X new".
- **Used prices** start at a share of the new price by condition (A 45%, B 35%, C 22%). Staff change any price in **Our parts in stock**, and the new price is what partners and matches see.
- **eBay check** (with eBay keys): in a match's **Why?**, the app shows the typical asking price of current used eBay listings for the same make, model and part (`GET /api/part-price`). It uses asking prices, not sold prices, and is cached per part.
- **Car values (VinAudit)**: `python scripts/check_market_values.py` prints the values already saved, the mileage sent, the mileage VinAudit used, and how many comparable sales it found. It makes no API calls. Trade-in values (`MARKET_VALUES_TYPE=tradein`) are what a dealer pays, so they are lower than listing prices. Mileage is converted to miles before it is sent. Changing a setting makes new lookups (one per car).

## Afterlife numbers

Part weights (`PART_WEIGHT_KG` in `app/afterlife.py`) and the scrap value (1,600 kg at $0.20/kg) are rough typical values for a demo, and the page says so. A part counts as "living on" once it is reused on a repair, sold, or swapped to a partner. For a dealership, kg diverted also includes parts it reused from partners' trade-ins.

## Architecture

```
static/ (HTML + JS UI, guide.js = guided demo)
   │  fetch JSON
   ▼
app/main.py  FastAPI routes, validation, approvals, dealer network
   ├── app/vin.py       VIN validation, NHTSA vPIC decode, cache, offline fallback
   ├── app/catalog.py   fitment lookups over app/seed/fitment.py
   ├── app/matching.py  candidate search, confidence rules, savings, checklist
   ├── app/clippy.py    Claude calls with structured output, template fallback
   ├── app/market.py    VinAudit Market Values client, permanent cache, call budget
   ├── app/images.py    VinAudit Vehicle Images client, per-VIN cache, call budget
   ├── app/offers.py    supplier quotes, sponsored slots, click billing, ads report
   ├── app/afterlife.py where each trade-in part went, money recovered, kg diverted
   ├── app/dashboard.py read-only integration port for the overall dashboard and Clippy
   ├── app/part_images.py part photos: eBay, bundled, Wikimedia Commons (open licenses)
   ├── app/part_prices.py eBay used-listing price check
   ├── app/net.py       pauses external calls after a network failure (instant offline fallbacks)
   └── app/db.py        SQLite schema and demo seed
```

Reliability choices: every external call has a timeout and a fallback, a network failure pauses all external calls for 60 s so nothing waits on a dead connection (VIN decode → offline decode, Claude → templates, VinAudit → "unavailable", car photo → drawn diagram), API keys are never logged, VIN decodes and market values are cached in SQLite, and the VinAudit client stops before the trial runs out.
