# Lazarus orchestrator

The backend loop for Lazarus. It receives events, runs the matching workflow, calls AI models and tools, checks the output in plain code, and produces **actions** for a human to approve. It also writes an **activity log** for the agent activity panel.

It does not send anything itself: SMS and email are simulated by creating actions. The one exception is the opt-in [voice secretary](#voice-secretary-scheduled-phone-calls), which phones employees (never customers). There is no database here, and the REST API lives in `../backend`. The backend teammate wraps the [public interface](#public-interface), and the database teammate implements the [repositories](#swapping-in-a-real-database).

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
LAZARUS_BACKEND_<NAME>_PROVIDER=openai|gemini|fake    # optional; gemini = Google's native Gemini Live API (voice only; no BASE_URL, pcm16 only); fake = scripted, no key or URL needed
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

## Voice secretary (scheduled phone calls)

Lazarus phones **employees who opted in** at their preferred time, gives a spoken briefing (under 45 seconds), then answers questions and acts like a secretary: summaries, what each team is working on, and scheduling callbacks. It **never calls customers**. A `customer_callback` is a task for an employee.

```sh
uv run python -m orchestrator.cli demo secretary --fake                 # full scripted demo, no keys, no phone
uv run python -m orchestrator.cli demo secretary --fake --interactive   # you type Priya's lines
uv run python -m orchestrator.cli call-now priya                        # rings DEMO_MANAGER_PHONE with LAZARUS_TELEPHONY=twilio
```

The **Secretary** tab in the web console shows the same data: call preference (with a "Call now" button), the briefing, team status, scheduled callbacks and every call's transcript.

**Call preferences** per employee: `enabled`, `slot` (morning/afternoon/evening/custom), local `time`, `days`, `timezone`, `topics`, and `consent_recorded_at` (no consent, no call). Slot times come from `LAZARUS_SLOT_*`. Times are computed in the employee's timezone, so daylight saving never shifts a call. Change them with `await orch.set_call_preference("sam", slot="evening", enabled=True, consent=True)`, by voice (`update_call_preference`) or `PUT /api/employees/{id}/call-preference`.

**Rules enforced in code** (not just the prompt):
- *Confirm before every write.* A write tool first returns a read-back. `confirmed: true` is refused unless that exact change was proposed earlier **and** the employee has spoken since, so a proposal and its yes can't land in the same turn.
- *Times:* the AI passes "tomorrow at 10"; a plain-code parser resolves it in the employee's timezone. A bare hour means business hours (7-11 morning, 1-6 afternoon). Past times and **quiet hours** (`LAZARUS_QUIET_HOURS_*`) are refused, and the agent offers the next allowed time.
- *Permissions:* a manager can schedule for anyone; everyone else only for themselves. Everyone can see every team's status.
- *Only real numbers:* after each call the transcript is checked for numbers that appear in no tool result, for read-out phone numbers and for payment details. Findings are logged as `VIOLATION` guardrail events with the `call_id`.
- *No double calls:* one lock per employee, plus `last_called_for` on the preference, so a restart or slow tick never repeats a slot. A slot is only called within 15 minutes of its time. No answer: one retry after `LAZARUS_CALL_RETRY_MINUTES`, then stop. Every attempt gets a `CallLog`.

The scheduler (a 30 s asyncio tick) starts automatically with `LAZARUS_TELEPHONY=twilio`; pass `start_scheduler=True` to `Orchestrator.from_env` to run it with simulated calls.

### Phone setup (Twilio + ngrok)

1. Create a Twilio account, get a voice-capable number, and copy the Account SID and Auth Token.
2. **Trial accounts can only call verified numbers** and play a short trial message before connecting. Verify the employee's mobile under *Verified Caller IDs* in the Twilio console.
3. Start a tunnel to the media stream server (port 8765): `ngrok http 8765`, and copy the `https://...` URL.
4. In `.env` set `LAZARUS_TELEPHONY=twilio`, `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER`, `LAZARUS_PUBLIC_BASE_URL` (the ngrok URL) and `DEMO_MANAGER_PHONE` (E.164).
5. Set `LAZARUS_BACKEND_VOICE_AUDIO_FORMAT=g711_ulaw` so phone audio (µ-law 8 kHz) passes straight through. With `pcm16` it is converted by `telephony/audio.py`.
6. `uv run python -m orchestrator.cli check-config` shows the telephony mode, the public URL and the trial notes; a missing Twilio variable fails here, by name. Then `uv run python -m orchestrator.cli call-now priya`.

How it works: the Twilio REST API starts the call with inline TwiML `<Connect><Stream>` pointing at `wss://<public url>/twilio-media`. Only when the employee answers does the voice session open. Audio is bridged both ways. When the caller starts speaking, Twilio's outbound buffer is cleared (barge-in). The call hangs up after goodbye, at `LAZARUS_CALL_MAX_MINUTES`, or on error.

**If the venue's network or phone signal fails:** run with `LAZARUS_TELEPHONY=simulated` (or `demo secretary --fake`, or the Call now button on the Secretary tab). Same agent, same tools, no phone.

### Assumptions

- Quiet hours always apply to scheduled calls and callbacks, and to `call-now` only with real telephony (a simulated call rings no phone).
- A missed callback (server down for more than 15 minutes past its time) is cancelled and logged, not called late.
- Callbacks, call logs, preferences, employees and work items are in-memory like the other repositories, so they reset with the demo. `EmployeeRepo`, `PreferenceRepo`, `CallbackRepo`, `WorkItemRepo` and `CallLogRepo` are the interfaces a real database implements.
- `LAZARUS_ROUTE_SECRETARY_CALL` falls back to the `SERVICE_CALL` backend if unset, so older `.env` files keep working.
- The tzdata release in the venv puts British Columbia on permanent daylight time from November 2026, so Vancouver has no fall-back this year. The DST test uses Los Angeles for fall-back.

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

# secretary
orch.get_call_preference("priya") / await orch.set_call_preference("priya", time="13:00")
call_id = await orch.trigger_call_now("priya")       # wait=True also waits for the call to finish
orch.list_callbacks(employee_id=None, status=None) / orch.list_call_logs(employee_id=None)
orch.team_status(department=None)                    # same data the secretary reads aloud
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
