# Lazarus

Lazarus is an AI layer for car dealerships that revives neglected deals:
- **Leads gone quiet:** it drafts a personal follow-up about real, in-stock vehicles.
- **Repairs stuck on slow parts orders:** it finds a faster compatible part, including from the group's unsellable donor cars.
- **Big repair bills:** it flags trade-in opportunities.
- **Calls about a repair:** a voice agent answers the customer's questions.

Every AI output passes plain-code guardrails and waits for a human to approve it. Sending is simulated.

| Folder | What it is |
|---|---|
| [`parts-mcp/`](parts-mcp/) | Read-only Parts MCP server (FastMCP, simulated data) |
| [`orchestrator/`](orchestrator/) | Event loop, agents, guardrails, pluggable OpenAI-compatible text and voice backends |
| [`backend/`](backend/) | FastAPI REST + WebSocket API over the orchestrator |
| [`frontend/lazarus-frontend/`](frontend/lazarus-frontend/) | React main page: today's briefing, leads, repairs, approvals, staff phone calls |
| [`parts-reuse/`](parts-reuse/) | Parts reuse: decode a trade-in VIN, match its parts to open repairs, share parts with other dealerships |

## Run it with Docker

**Demo:** one URL with the built UI, served by the API.

```sh
docker compose -f compose.demo.yaml up --build
# open http://localhost:8080   (LAZARUS_DEMO_PORT=9000 to change the port)
# parts reuse http://localhost:8090   (LAZARUS_PARTS_PORT to change)
```

**Dev:** hot reload for the API, the orchestrator, the Parts server data and the UI.

```sh
docker compose -f compose.dev.yaml up --build
# UI http://localhost:5173 · API docs http://localhost:8000/docs · Parts MCP http://localhost:8001/mcp · Parts reuse http://localhost:8002
```

Both stacks run on **fake AI backends** by default: scripted, deterministic and keyless, which is ideal for demos.

To use real models:
1. Fill in `orchestrator/.env` from `orchestrator/.env.example`.
2. Start the stack with `LAZARUS_FAKE=0`:

   ```sh
   docker compose -f compose.demo.yaml -f compose.live.yaml up --build
   ```

The `.env` file is read at runtime and never baked into an image. Compose always points the API at the `parts-mcp` container.

| Stack | Services |
|---|---|
| dev | `parts-mcp` (:8001), `api` (:8000, uvicorn `--reload`), `web` (:5173, Vite), `parts-reuse` (:8002, `--reload`) |
| demo | `parts-mcp` (internal only), `app` (:8080: API + built frontend), `parts-reuse` (:8090) |

The API and parts reuse share one SQLite database (`DATABASE_URL=sqlite:////data/lazarus.db` on the `lazarus-data` volume). The team tables and the parts-reuse `pr_` tables live in that one file. Outside Docker, every project defaults to `backend/lazarus.db`.

## Demo script

The main page has two tabs. **Dealership** is one page with five numbered steps in workflow order (the strip at the top jumps to each). **Parts reuse** shows the parts reuse app with its own three steps (take in a car, find a part, inbox). **Ask Clippy** (bottom right) is a pop-up chat for the employee. A guide card (bottom left) walks through the demo, and **Reset demo data** (bottom of the page) reloads the fixtures. The demo is for one employee: the general manager.

1. **Today:** the morning briefing lists what needs you. Open **Ask Clippy** and ask "Need a driver-side window regulator for a Giulia" (it asks for the year, then checks the shared database). Cars in stock and customers are under the expanders.
2. **Leads → Check all leads.**
   - Jake (L001) is *flatlining*. The agent first pitches the F-150 he asked about.
   - The guardrail catches that it's **sold**, and the agent retries with the available 2022 F-150.
   - Sam (L002) opted out, so he never gets a draft.
   - Open **Customer replied?** under Jake and log "Saturday?". His lead is tagged **hot**.
3. **Repairs & parts → Parts delayed** for Maria (S102).
   - The parts agent asks the Parts MCP server and finds donor vehicle **V008** in Calgary: **7 days sooner, $630 saved**.
   - It drafts an SMS customer update.
   - The trade-in rule fires because of the $3,400 quote.
   - **Open parts reuse** switches to the Parts reuse tab (trade-in intake, used-part search, dealer-to-dealer sharing). It needs the parts reuse service running (both Docker stacks start it).
   - The **call simulator** expander lets staff practice a repair call by typing. The agent says it's an AI and answers using tool results only; the transcript is checked when the call ends.
4. **Approve:** approve or reject each draft and read its guardrail checks. Nothing is sent without approval, and sending is simulated.
5. **Phone → Demo phone call:** Clippy phones the general manager with the briefing. It is simulated unless `LAZARUS_TELEPHONY=twilio` (see [`orchestrator/README.md`](orchestrator/README.md)). The expander shows call preferences, team work, callbacks and the call log.

The older dark console is still available at `/?demo=mock` (scripted, no API).

### Demo data

There are two demo datasets, and they tell the same stories with different cars:

| | Console demo (above) | Shared database |
|---|---|---|
| Source | `orchestrator/orchestrator/fixtures/*.json` and `parts-mcp/parts/data/*.json` | `backend/seeds.py` (+ parts-reuse `pr_` tables) |
| Used by | Leads, Service, Approvals and the call simulator | Parts chat (`/api/parts`), parts reuse |
| Jake | Asked about the 2021 F-150 (V102, sold), offered the 2022 F-150 (V103) | Asked about the 2022 F-150 (sold an hour ago), offered the 2021 F-150 |
| Maria | 2019 Fiat 500X, turbocharger (P205); donor V008 in Calgary is 7 days sooner and saves $630 | 2017 Alfa Romeo Giulia, window regulator; donor part on our lot for $120 instead of $410 from Italy |

## Run it without Docker

You need Python 3.11+, [uv](https://docs.astral.sh/uv/) and Node 22+.

```sh
cd backend && uv sync && uv run python -m lazarus_api --fake          # API on :8000
cd frontend/lazarus-frontend && npm install && npm run dev            # UI on :5173 (proxies /api)
```

In `--fake` mode the API starts the Parts server itself over stdio, so there's nothing else to run.

Each project has its own README and tests (`uv run pytest`).

## Troubleshooting

**`additional privileges requested: pass "--allow=fs.read=..."` on Windows:** Compose's builder compares paths case-sensitively. If your shell's working directory has a lowercase drive letter (`c:\...`), as some editor terminals do, `cd C:\path\to\lazarus` first and re-run.
