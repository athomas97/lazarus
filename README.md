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
| [`frontend/lazarus-frontend/`](frontend/lazarus-frontend/) | React dashboard: approvals, leads, service, voice-call chat, live agent activity |

## Run it with Docker

**Demo:** one URL with the built UI, served by the API.

```sh
docker compose -f compose.demo.yaml up --build
# open http://localhost:8080   (LAZARUS_DEMO_PORT=9000 to change the port)
```

**Dev:** hot reload for the API, the orchestrator, the Parts server data and the UI.

```sh
docker compose -f compose.dev.yaml up --build
# UI http://localhost:5173 · API docs http://localhost:8000/docs · Parts MCP http://localhost:8001/mcp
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
| dev | `parts-mcp` (:8001), `api` (:8000, uvicorn `--reload`), `web` (:5173, Vite) |
| demo | `parts-mcp` (internal only), `app` (:8080: API + built frontend) |

## Demo script

1. **Leads → Run pulse scan.**
   - Jake (L001) is *flatlining*. The agent first pitches the F-150 he asked about.
   - The guardrail catches that it's **sold**, and the agent retries with the available 2022 F-150.
   - Sam (L002) opted out, so he never gets a draft.
2. **Leads → reply "Saturday?"** as Jake. His lead is tagged **hot**.
3. **Service → Parts delayed** for Maria (S102).
   - The parts agent asks the Parts MCP server and finds donor vehicle **V008** in Calgary: **7 days sooner, $630 saved**.
   - It drafts an SMS customer update.
   - The trade-in rule fires because of the $3,400 quote.
4. **Service call:** chat as Maria. The voice agent says it's an AI and answers using tool results only. When the call ends, its transcript is checked.
5. **Approvals:** approve or reject each item. The right-hand panel streams every AI call, tool call and guardrail check.

**Reset demo** (top right) reloads the fixtures.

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
