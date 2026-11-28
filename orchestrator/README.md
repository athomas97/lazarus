# Lazarus orchestrator

The backend loop for Lazarus. It receives events, runs the matching workflow, calls AI models and tools, checks the output in plain code, and produces **actions** for a human to approve. It also writes an **activity log** for the agent activity panel.

It does not send anything itself: SMS, email and calls are simulated by creating actions. There is no REST API or database here. The backend teammate wraps the [public interface](#public-interface), and the database teammate implements the [repositories](#swapping-in-a-real-database).

## Quick start

```sh
cd orchestrator
uv sync
uv run pytest                                          # no keys needed
uv run python -m orchestrator.cli demo jake --fake     # also: demo maria --fake, demo maria-call --fake
uv run python -m orchestrator.cli check-config --fake --probe
```

`--fake` runs every backend on `FakeBackend`, a scripted, deterministic stand-in for a model. It needs no keys and makes no network calls. If no Parts MCP location is configured, `--fake` starts the sibling `parts-mcp` server over stdio. That project is a dev dependency.

To run for real:
1. Copy `.env.example` to `.env` and fill it in.
2. Start the Parts server with `cd ../parts-mcp && uv run python -m parts.server --http --port 8001`.
3. Run `uv run python -m orchestrator.cli check-config --probe`, then `demo maria`.

## Workflows

| Trigger event | Workflow (route) | Output |
|---|---|---|
| `lead.pulse_changed` {lead_id, pulse}, when pulse is `flatlining` or `dead` | Lead revival (`LEAD_DRAFT`, tone check on `TONE_CHECK`) | `lead_followup` action |
| `lead.reply_received` {lead_id, text} | Reply tagging (`REPLY_TAG`) | Lead tag; `opt_out` marks the customer as opted out |
| `parts_order.delayed` {service_id} | Parts recovery (`PARTS_AGENT`) | `parts_recovery` and `customer_update` actions, then emits `service.recovery_evaluated` |
| `service.recovery_evaluated` {service_id} | Trade-in (`TRADEIN_DRAFT`), if the threshold rule fires | `tradein_alert` action |
| `orch.start_voice_call(service_id)` | Service call (`SERVICE_CALL`, voice) | `parts_recovery` action if a faster option was found, then emits `service.recovery_evaluated` |

**Plain code, not the AI:**
- Events decide which workflow runs. There is no supervisor model.
- Pulse comes from days since last contact, using the `LAZARUS_LEAD_*_DAYS` thresholds.
- The opt-out check runs before any AI call.
- The trade-in rule is: repair quote above `LAZARUS_TRADEIN_REPAIR_THRESHOLD`, or days waiting above `LAZARUS_TRADEIN_WAIT_DAYS`.
- All deterministic guardrails.
- Every number in a parts action, which is copied from the `compare_recovery_options` tool result.

**Concurrency:** workflows for different entities run concurrently. Each entity (a lead or a service request) has a lock. Workflows also skip creating an action when one of the same type is already pending for that entity, so the same lead is never drafted twice.

## `.env` format

Configuration comes only from `.env` and the process environment; real environment variables override `.env`. Startup fails fast and lists every problem by **variable name**, never by value. See `.env.example` for the full list.

```bash
LAZARUS_BACKENDS=main,fast,voice                       # every backend the app may use
LAZARUS_BACKEND_<NAME>_KIND=text|voice                 # required: exactly one kind
LAZARUS_BACKEND_<NAME>_BASE_URL=...                    # required (wss://... for voice)
LAZARUS_BACKEND_<NAME>_API_KEY=...                     # required; only this backend ever reads it
LAZARUS_BACKEND_<NAME>_MODEL=...                       # required
LAZARUS_BACKEND_<NAME>_VOICE=...                       # required for voice
LAZARUS_BACKEND_<NAME>_AUDIO_FORMAT=pcm16|g711_ulaw    # voice; default pcm16
LAZARUS_BACKEND_<NAME>_TIMEOUT_S=30                    # optional
LAZARUS_BACKEND_<NAME>_MAX_RETRIES=2                   # optional (the SDK's own retries)
LAZARUS_BACKEND_<NAME>_PROVIDER=openai|fake            # optional; fake = scripted, no key or URL needed
```

- **`text` backends** use OpenAI-compatible chat completions with function calling. Every request sends tools.
- **`voice` backends** use an OpenAI Realtime-compatible WebSocket, with tools declared in `session.update`.
- **Tool calling is mandatory** for both kinds. `check-config --probe` proves it: it sends one tiny request with a single `lazarus_probe` tool and requires a tool call back. Any backend that doesn't return one is reported `UNUSABLE`, and the command exits 1.
- **Keys:** they are held as `SecretStr`. Each backend builds its own SDK client with only its own key. Provider error messages are never passed on, because some echo keys; errors and logs name the backend only.

### Adding a backend

1. Add its name to `LAZARUS_BACKENDS`, for example `LAZARUS_BACKENDS=main,fast,voice,local`.
2. Add a `LAZARUS_BACKEND_LOCAL_*` block with its own `KIND`, `BASE_URL`, `API_KEY` and `MODEL`. Any OpenAI-compatible server works, such as a hosted provider or a local vLLM or Ollama endpoint, as long as it supports tool calling.
3. Point routes at it: `LAZARUS_ROUTE_TONE_CHECK=local`.
4. Run `check-config --probe` to confirm it really returns tool calls.

### How routes work

Each job has a route that names one backend, and the backend must be the kind the route needs:

| Route | Kind |
|---|---|
| `LEAD_DRAFT` | text |
| `PARTS_AGENT` | text |
| `TRADEIN_DRAFT` | text |
| `TONE_CHECK` | text |
| `REPLY_TAG` | text |
| `SERVICE_CALL` | voice |

The kind is checked at startup and again at call time. `router.text("SERVICE_CALL")`, `chat()` on a voice backend, and `open_session()` on a text backend each raise `BackendKindError`.

**Fallback:** `LAZARUS_ROUTE_<ROUTE>_FALLBACK=<backend>` is optional and must name a different backend of the same kind. It is used only when the primary call fails (a network or HTTP error, or a timeout after the SDK's retries), and every use is logged as a `fallback` activity event. With no fallback configured, the failure surfaces as an `error` event; nothing silently switches backends.

## Public interface

```python
from orchestrator.loop import Orchestrator
from orchestrator.models import Event

orch = await Orchestrator.from_env()                 # reads .env; raises ConfigError on bad config
await orch.submit(Event(type="parts_order.delayed", payload={"service_id": "S102"}))
await orch.wait_idle()                               # optional: wait for the queue, including chained events
orch.list_actions(status="pending_approval")         # -> list[Action]
await orch.approve("A001")                           # or: await orch.reject("A002", "reason")
orch.activity_since(last_seen_id)                    # -> list[ActivityEvent], for polling
await orch.scan_leads()                              # optional helper: compute pulses, emit lead.pulse_changed

call = await orch.start_voice_call("S102")           # VoiceCall on the SERVICE_CALL route
await call.send_audio(chunk)                         # or call.send_text("...") with no microphone
async for out in call.audio_out(): ...               # audio for the caller (pcm16 24 kHz or g711 µ-law)
await call.end()                                     # runs post-call checks; returns any actions created
await orch.shutdown()
```

Approving or rejecting only changes the action's status and logs it, because sending is simulated. Actions match the team contract, plus two extra fields: `decided_at` and `decision_reason`. Activity events use the kinds in the contract. Approvals are logged as `event_received`.

## Guardrails

- **Lead follow-ups:**
  - The agent submits its draft with a forced final tool, `submit_followup(message, vehicle_ids)`.
  - Plain code then checks the draft:
    - Every vehicle mentioned exists and is `available`. A mention is a vehicle id, "year make model" or "year model".
    - Every `$` amount equals the inventory price of an available vehicle mentioned.
    - The customer hasn't opted out (re-checked at check time), and the channel matches their preference.
    - No banned phrases, such as "guaranteed" or "lowest price".
  - Then a tone check runs, as a forced `submit_tone_check` call.
  - Failures go back to the agent as specific feedback, with up to `LAZARUS_GUARDRAIL_MAX_RETRIES` retries. Each attempt is recorded in `guardrail_report`.
  - If every attempt fails, no action is created, and the activity log shows what was caught.
- **Structured outputs** (tone check, reply tag) use a forced tool call validated by Pydantic. If validation fails, the model gets one retry with the validation error, and then the call fails cleanly.
- **Parts recommendations:**
  - Every number comes from the `compare_recovery_options` result.
  - The AI's one-line explanation is used as `reasoning_summary` only if it quotes no number that isn't in a tool result. Otherwise the tool's own summary is used.
  - The customer update is a code template filled from the tool result. It is skipped if the customer can't be contacted.
- **Voice calls:**
  - The instructions require stating that it's an AI assistant, never promising fitment, and quoting only numbers that came from tools.
  - In code, the session gets only a tool allowlist (`get_service_request`, `get_parts_order`, `compare_recovery_options`). Any other tool call is refused, and the refusal goes back to the model as an error.
  - The session is limited to `LAZARUS_AGENT_MAX_STEPS` tool calls and closes on error.
  - After the call, the transcript is checked for the AI disclosure, banned promises and numbers that didn't come from a tool. Violations are flagged in the activity log.

## Swapping in a real database

Workflows only touch the `Protocol`s in `orchestrator/repos/interfaces.py`: `LeadRepo`, `CustomerRepo`, `InventoryRepo`, `ServiceRepo`, `ActionRepo` and `ActivityRepo`.

To swap in a real database:
1. Implement each `Protocol` against the real database. Return the Pydantic models in `orchestrator/models.py`; the methods are synchronous.
2. Build a `Repos(...)` from those implementations.
3. Pass it in with `Orchestrator.from_env(repos=my_repos)`.

No workflow code changes.

> **Fixtures are temporary.** `orchestrator/fixtures/*.json` seed the in-memory repositories for demos and tests only. Each file is marked `"temporary": true`. Dates are relative (`*_days_ago`), so the pulses are the same whenever the fixtures load.

Fixture scenarios:

| Record | Scenario |
|---|---|
| **Jake (L001)** | Last contacted 9 days ago, so flatlining. Asked about the 2021 F-150 (V102), which is now sold. An available 2022 F-150 (V103) is in stock. Replying "Saturday?" is tagged `hot`. |
| **Maria (S102)** | 2019 Fiat 500X, part P205, waited 19 days, $3,400 quote, sms. |
| **Sam (L002)** | Opted out; never gets a draft. |
| **L003–L005** | Healthy and weak leads for the dashboard. |
| **S104** | No faster part exists and the trade-in rule isn't met. |

## Layout

```
orchestrator/
  config.py                 .env loading + fail-fast validation (+ --fake defaults)
  backends/                 base.py (protocols, BackendKindError), openai_text.py, realtime_voice.py, fake.py, router.py (routes, fallback, probe)
  loop.py                   Orchestrator: queue, dispatch, per-entity locks, public interface
  agent.py                  run_agent, execute_tool, structured_call (forced tool calls)
  tools/                    registry.py, mcp_adapter.py (Parts MCP client), dealership.py (local tools)
  guardrails.py             deterministic checks, tone check, draft→check→retry
  workflows/                lead_revival, reply_tagging, parts_recovery, tradein, service_call (voice)
  prompts/*.md              one prompt per workflow; no prompts inline in code
  repos/                    interfaces.py, memory.py
  models.py, activity.py, context.py, cli.py
  fixtures/*.json           TEMPORARY seed data
tests/                      all run offline with fake backends
```

## Tests

`uv run pytest` runs every test with no keys. The voice and Parts MCP tests use:

| What | How it's reached |
|---|---|
| Fake backends | In process |
| The real Parts MCP server | Connected in-memory as an MCP client |
| The real OpenAI text backend | Against a mocked HTTP transport |
| The real Realtime voice backend | Against a scripted WebSocket server on loopback |

## Assumptions

Where the plan was ambiguous, I chose the simplest option:

- **Layout:** this is its own uv project, `orchestrator/`, next to `parts-mcp/`. `parts-mcp` is a **dev-only** path dependency, used only to run the real server in tests (in-memory) and in `--fake` demos (stdio). The orchestrator always talks to it as an MCP client, and `parts/` is unchanged.
- **Optional variables:** the per-backend `PROVIDER`, `TIMEOUT_S`, `MAX_RETRIES` and `AUDIO_FORMAT` are optional, with the defaults shown above. The `fake` provider doesn't need `BASE_URL`, `API_KEY` or `VOICE`. Every other variable is required, and exactly one of `PARTS_MCP_URL` and `PARTS_MCP_COMMAND` must be set.
- **Channel:** the lead-revival channel is chosen in code from the customer's contact preference, not by the AI.
- **No faster part:** parts recovery creates no action but still emits `service.recovery_evaluated`, because a long wait can still trigger a trade-in.
- **Voice actions:** a voice-created `parts_recovery` action has no `customer_update`, because the customer is already on the phone. The `agent` field is `service_call`.
- **Voice guardrails:** violations are flagged, not blocking. The call has already happened, and the action still needs human review.
- **Fake voice input:** the fake voice session responds to `send_text` only. `send_audio` is recorded but doesn't trigger a turn.
- **Sync repositories:** the repository interfaces are synchronous, which is simple for in-memory data and SQLite.
