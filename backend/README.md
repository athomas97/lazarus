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

## Notes

- **One orchestrator per process:** state is in memory, so run a single worker.
- **Real database later:** pass real repositories to `Orchestrator.from_env(repos=...)` in `default_factory`. Nothing else changes.
- **Parts chat:** The demo Docker images contain the database branch's seeded inventory. For a local API process, set `LAZARUS_DATABASE_PATH` to an existing SQLite inventory file if it lives outside `backend/lazarus.db`. The lookup opens it read-only. Set `LAZARUS_PARTS_LIVE_AI=1` and supply `OPENROUTER_API_KEY` to use `nvidia/nemotron-3.5-lightning:free` for question interpretation. The chat returns a `context` object containing the resolved search filters. Send it back with the next question to keep context across turns. Catalog lookup is available without a key and when the provider fails.
