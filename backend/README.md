# Lazarus API

A FastAPI layer over the orchestrator's [public interface](../orchestrator/README.md#public-interface). It only translates HTTP into orchestrator calls; all workflow logic lives in `orchestrator/`.

```sh
uv sync
uv run python -m lazarus_api --fake                    # fake AI backends, no keys; http://127.0.0.1:8000/docs
uv run python -m lazarus_api                           # real backends from ./.env (same format as orchestrator/.env.example)
uv run python -m lazarus_api --frontend-dist ../frontend/lazarus-frontend/dist   # also serve the built UI
uv run pytest
```

**Environment variables:**

| Variable | Effect |
|---|---|
| `LAZARUS_FAKE=1` | Same as `--fake` |
| `LAZARUS_ENV_FILE` | Path to the config file (default `.env`) |
| `LAZARUS_FRONTEND_DIST` | A built frontend to serve at `/` |
| `LAZARUS_SECRET_KEY` | Encryption key for API keys stored in the database (see [Database](#database)). Never commit it. |

`lazarus_api.app:app_from_env` is a `uvicorn --factory` entry point; the Docker images use it.

## Endpoints

| Method and path | Purpose |
|---|---|
| `GET /api/health` | Fake or live mode, Parts MCP connection, available tools |
| `GET /api/config` | Backends (name, kind, provider, routes) and limits. Never keys. |
| `POST /api/reset` | Rebuild the orchestrator: fresh fixtures, no actions, empty activity |
| `GET /api/leads` · `GET /api/leads/{id}` | Leads with computed pulse, customer and history |
| `GET /api/service-requests` · `GET /api/inventory` | Fixture data views |
| `GET /api/parts?part=WR-GIULIA-DRV` | Read-only lookup by part number or name, with optional year, make and model |
| `POST /api/parts/ask` `{"question":"Do we have a window regulator for a 2018 Alfa Romeo Giulia?"}` | Interpret a question and return an answer from the same inventory |
| `POST /api/events` | Submit any orchestrator `Event` `{type, payload}` |
| `POST /api/leads/scan` | Compute every lead's pulse and emit `lead.pulse_changed` events |
| `POST /api/leads/{id}/revive` | Emit `lead.pulse_changed` for one lead |
| `POST /api/leads/{id}/replies` `{text}` | Emit `lead.reply_received` |
| `POST /api/service-requests/{id}/delayed` | Emit `parts_order.delayed` |
| `GET /api/actions?status=` | Actions in the team contract format |
| `POST /api/actions/{id}/approve` · `POST /api/actions/{id}/reject` `{reason}` | Change status only; sending is simulated. Returns 404 if unknown, 409 if already decided. |
| `GET /api/activity?since=<id>` | Activity events after an id, for polling |
| `POST /api/calls` `{service_id}` | Start a voice call (text mode) and return a `call_id` |
| `POST /api/calls/{id}/messages` `{text}` | Say something to the agent; returns after its turn with the transcript |
| `POST /api/calls/{id}/end` | End the call and run the post-call checks; returns violations and any actions |
| `WS /api/calls/ws/{service_id}` | Audio call. See below. |

The event endpoints return `202` straight away. Add `?wait=true` to return only after the workflow, and any follow-up events, have finished.

### Voice WebSocket

**Client to server:**
- Binary frames carry caller audio in the voice backend's `AUDIO_FORMAT`: pcm16 at 24 kHz, or g711 µ-law.
- Text frames are JSON: `{"type": "text", "text": "..."}` or `{"type": "end"}`.

**Server to client:**
- Binary frames carry the agent's audio.
- Text frames are JSON:
  - `{"type": "transcript", "role", "text"}` for each transcript line
  - `{"type": "ended", "actions", "violations"}` when the call is over

Connecting a microphone or phone line to this socket is up to the client.

## Database

The relational schema for Lazarus is defined with SQLAlchemy 2.0 in `models.py` and stored in SQLite at `backend/lazarus.db` (ignored by git).

> **Current status:** the API above still runs on the orchestrator's in-memory fixtures. The SQLAlchemy database is the planned real store. Connecting it means passing repositories built on `models.py` to `Orchestrator.from_env(repos=...)` (see [Notes](#notes)).

```sh
python models.py        # create the tables
python seeds.py         # reset and load the demo story (Jake, Maria, ...)
python queries.py       # run the example agent queries
python api_keys.py add  # store a voice or text API key (encrypted); run from backend/
python api_keys.py list # list stored keys, masked
```

| File | What it does |
|---|---|
| `models.py` | Table definitions, enums and the database connection |
| `seeds.py` | Demo data: 5 cars for sale, Jake, Maria, Dana's new-arrival match, parts, Alex Chen (E001) with drafts to approve |
| `queries.py` | Pulse, bait-and-switch self-check, parts options (safety filtered), trade-in candidates, new-arrival matches, an employee's to-do list |
| `crypto.py` | Encrypts API keys at rest using `LAZARUS_SECRET_KEY` |
| `api_keys.py` | Add, list and read the active `text` and `voice` credentials |

### Business rules

- **Lead:** a person who contacts the dealership by phone, walk-in, or the website (once they leave contact details).
  - **Class** (what they want): `browsing`, `test_drive`, `purchase`, `repair`, `trade_in`
  - **Status** (where they are): `new`, `interested`, `closed`, `won`, `lost`
  - **Source** (how they came): `phone`, `walk_in`, `website`
  - **Owner:** every lead is assigned to an employee (`assigned_employee_id`).
- **Pulse** is calculated, not stored, and only for `new` and `interested` leads: 0–2 days since contact = healthy, 3–4 = weak, 5–14 = flatlining, 15+ = dead.
- **Human approval for every customer message.** Agents only draft. Each draft is an `agent_actions` row with `approval_status = pending`, assigned to an employee; nothing is sent until they approve. This includes service updates.
- **Service updates:** a car moves through `dropped_off → waiting_parts → in_progress → ready → picked_up`. Each move is recorded in `service_status_changes`, and can produce a draft update for the customer.
- **New arrivals:** when a car arrives that is **similar** to what a `new`, `interested` or `closed` lead wanted, Lazarus drafts a message. Similar = same model, within **±2 years**, within **±15 %** of the price (`YEAR_RANGE`, `PRICE_RANGE` in `queries.py`).
- **Consent:** only text customers with `sms_opt_in = true`; otherwise use their `contact_preferences` (e.g. email). `contact_preferences` is how they would like to be contacted; `sms_opt_in` is whether we are allowed to text them.
- **Message types:** `service_update`, `follow_up`, `trade_in`, `new_arrival`, `other`.
- **Bait-and-switch guard:** a vehicle must be `for_sale` before a message mentions it.
- **Parts:** each part records which cars it fits (`fits_make`, `fits_model`, `fits_year_from`–`fits_year_to`). Parts marked `safety_critical` or `open_recall` are never offered.
- **Trade-in candidate:** repair ≥ $3,000 **or** waiting ≥ 14 days.
- **API keys** are encrypted in `api_credentials` and never sent to the frontend.

### Demo data (`seeds.py`)

Five cars for sale (prices are made up):

| Car | Price | Role in the demo |
|---|---|---|
| 2021 Ford F-150 XLT | $42,900 | Replaces the 2022 F-150 Jake asked about (sold 1 hour ago) |
| 2024 Ford Escape SE | $33,500 | Priya's test drive |
| 2020 Ford Mustang EcoBoost | $31,900 | Luis's lead (gone dead) |
| 2021 Ford Edge SEL | $29,900 | Extra inventory |
| 2022 Ford Bronco Sport Big Bend | $34,500 | **Arrived today**, similar to the 2023 Bronco Sport Dana browsed → new-arrival email draft |

Also: Maria's 2017 Giulia (19 days waiting on a part from Italy), the 2018 Giulia donor car headed to auction, and Alex Chen (E001), who owns all leads and has two drafts waiting for approval.

### ERD

```mermaid
erDiagram
    CUSTOMERS ||--o{ LEADS : "makes"
    CUSTOMERS |o--o{ VEHICLES : "owns"
    CUSTOMERS ||--o{ SERVICE_REQUESTS : "books"
    CUSTOMERS ||--o{ MESSAGES : "sends/receives"
    EMPLOYEES |o--o{ LEADS : "owns"
    EMPLOYEES |o--o{ AGENT_ACTIONS : "approves"
    VEHICLES |o--o{ LEADS : "is wanted in"
    VEHICLES ||--o{ SERVICE_REQUESTS : "is serviced in"
    VEHICLES |o--o{ PARTS : "donates"
    SERVICE_REQUESTS ||--o{ SERVICE_STATUS_CHANGES : "moves through"
    SERVICE_REQUESTS |o--o{ LEADS : "creates"
    SERVICE_REQUESTS |o--o| PARTS : "reserves"
    LEADS |o--o{ MESSAGES : "has"
    SERVICE_REQUESTS |o--o{ MESSAGES : "has"
    LEADS |o--o{ AGENT_ACTIONS : "triggers"
    SERVICE_REQUESTS |o--o{ AGENT_ACTIONS : "triggers"

    CUSTOMERS {
        int id PK
        string name
        string phone
        string email
        string contact_preferences
        bool sms_opt_in
    }
    EMPLOYEES {
        int id PK
        string employee_number UK
        string name
        string role
        bool is_active
    }
    VEHICLES {
        int id PK
        string vin UK
        string make
        string model
        int year
        int mileage_km
        decimal price
        datetime arrived_at
        string inventory_status
        int owner_customer_id FK
    }
    LEADS {
        int id PK
        int customer_id FK
        int vehicle_interest_id FK
        int service_request_id FK
        int assigned_employee_id FK
        string lead_class
        string source
        string status
        datetime last_contact_at
    }
    MESSAGES {
        int id PK
        int customer_id FK
        int lead_id FK
        int service_request_id FK
        string message_type
        string direction
        string channel
        string tag
        datetime sent_at
    }
    SERVICE_REQUESTS {
        int id PK
        int customer_id FK
        int vehicle_id FK
        string required_part_number
        decimal repair_cost
        string status
        datetime opened_at
        int reserved_part_id FK
    }
    SERVICE_STATUS_CHANGES {
        int id PK
        int service_request_id FK
        string status
        datetime changed_at
        string note
    }
    PARTS {
        int id PK
        string part_number
        string source
        int donor_vehicle_id FK
        string location
        int lead_time_days
        bool safety_critical
        bool open_recall
        string fits_make
        string fits_model
        int fits_year_from
        int fits_year_to
    }
    AGENT_ACTIONS {
        int id PK
        string agent_name
        string action_type
        int lead_id FK
        int service_request_id FK
        int assigned_employee_id FK
        string recommendation
        string approval_status
    }
    API_CREDENTIALS {
        int id PK
        string name UK
        string credential_type
        string model_name
        string base_url
        string api_key "encrypted"
        bool is_active
    }
```

## Notes

- **One orchestrator per process:** state is in memory, so run a single worker.
- **Real database later:** pass real repositories to `Orchestrator.from_env(repos=...)` in `default_factory`. Nothing else changes.
- **Parts chat:** The demo Docker images contain the database branch's seeded inventory. For a local API process, set `LAZARUS_DATABASE_PATH` to an existing SQLite inventory file if it lives outside `backend/lazarus.db`. The lookup opens it read-only. Set `LAZARUS_PARTS_LIVE_AI=1` and supply `OPENROUTER_API_KEY` to use `nvidia/nemotron-3.5-lightning:free` for question interpretation. The chat returns a `context` object containing the resolved search filters. Send it back with the next question to keep context across turns. Catalog lookup is available without a key and when the provider fails.
- **Real database later:** pass real repositories to `Orchestrator.from_env(repos=...)` in `default_factory`. Nothing else changes. The schema to build them on is in [Database](#database).
