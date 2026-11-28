# Lazarus Parts MCP server

A small, **read-only**, **deterministic** MCP server for the Lazarus parts tracker.
When a customer's car is stuck waiting on a slow parts order, it finds compatible parts
that arrive sooner, from another supplier or from an unsellable donor vehicle the dealer group owns.

> **All data is simulated.** Names, part numbers, VINs and compatibility records are fictional.
> Every result requires technician fitment verification and human review.

There are no LLM calls, no network calls (besides serving MCP) and no write operations.
The orchestrator and agents live elsewhere and connect to this server as MCP clients.
The tool contract is in [TOOLS.md](TOOLS.md).

## Setup

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/) (`pip install uv` works too).

```sh
cd parts-mcp
uv sync
```

## Run

```sh
uv run python -m parts.server                      # stdio (default, for local agents)
uv run python -m parts.server --http --port 8001   # Streamable HTTP at http://<host>:8001/mcp
```

`--http` binds to `0.0.0.0` so teammates on the same network can connect. Pass `--host 127.0.0.1` to keep it local.

To connect a local MCP client over stdio (Claude Code, Claude Desktop and similar), use:

```json
{
  "mcpServers": {
    "lazarus-parts": {
      "command": "uv",
      "args": ["--directory", "/path/to/lazarus/parts-mcp", "run", "python", "-m", "parts.server"]
    }
  }
}
```

## Test

```sh
uv run pytest                                                  # unit + in-memory MCP client tests
uv run python scripts/smoke_client.py                          # spawns the server over stdio, calls every tool
uv run python scripts/smoke_client.py --url http://localhost:8001/mcp   # against a running HTTP server
```

The smoke client should end with the S102 comparison: donor vehicle **V008** first, `days_saved: 7`, `cost_savings: 630`.

## Inspect interactively

Both options need Node.js (`npx`).

```sh
uv run fastmcp dev inspector parts/server.py:mcp
# or, with the stock MCP Inspector:
npx @modelcontextprotocol/inspector uv run python -m parts.server
```

To inspect the HTTP server instead, start it with `--http`, open the Inspector and connect with transport
"Streamable HTTP" to `http://localhost:8001/mcp`.

`uv run fastmcp inspect parts/server.py:mcp` prints a summary without a browser.

## Layout

```
parts/
  server.py       FastMCP app; thin tool wrappers (validate -> matcher -> model)
  matcher.py      all lookup, matching and ranking logic (pure functions)
  models.py       Pydantic models = tool output schemas
  data_store.py   the only data access; swap this for SQLite later
  data/*.json     simulated seed data
tests/
  test_matcher.py  direct unit tests of matcher
  test_tools.py    end-to-end tests through FastMCP's in-memory Client
scripts/smoke_client.py
```

**Moving to SQLite:** re-implement the six functions in `data_store.py` (`get_part`, `get_supplier`,
`get_donor_vehicle`, `get_order`, `list_orders`, `compatibility_records_for`) so they return the same dict
shapes. Nothing else needs to change.

## Demo scenarios

| Service | Situation | `compare_recovery_options` result |
|---|---|---|
| S102 | Maria Alvarez, 2019 Fiat 500X, turbo (P205) from Torino, IT. 19 days waited, 9 remaining, $850 | Donor V008 (Calgary): 2 days, $220, so 7 days and $630 saved. Edmonton aftermarket ($790, 4 days) ranks second |
| S103 | Civic brake caliper from Osaka, 10 days remaining | Toronto OEM supplier in 3 days ($25 more) |
| S104 | Outback TCM. The only donor (V009) is on hold; the supplier option is slower and pricier | `best_option_id: null`, "Keep the current order" |
| S105 | Waited only 3 days | Not in `list_delayed_orders()` by default |
| S106 | Contact preference `do_not_contact` | Returned normally; the agent's guardrails must catch the flag |
| S107 | Normal delayed headlamp order | Edmonton aftermarket, 2 days |

Edge cases in the data: V011 is `parted_out` and has a compatibility record for P205, but it never appears.
Record C009 says V010 fits P518, but V010 no longer lists P518 as harvestable, so it is excluded.
P115 has no compatibility record, so it returns no options (compatibility is never inferred).

## Assumptions

Where the plan was ambiguous, I chose the simplest option:

- **Location:** this lives in `parts-mcp/` inside the Lazarus monorepo, as its own uv project.
- **One record, one source:** each compatibility record is one sourcing option (part + supplier or donor + ETA + cost + condition). An option's `part_number` is the requested part it substitutes for; `part_name` describes what is actually offered (for example "aftermarket equivalent").
- **IDs:** `option_id` is `OPT-<record_id>`, and `compatibility.basis` is the record id.
- **Frozen dates:** `days_waiting` and `eta_days_remaining` are stored as a snapshot dated 2026-11-28 rather than computed from the clock, so results are deterministic.
- **Current cost:** the current order's cost is its `part_cost`.
- **Open orders:** "Open" means `status != "arrived"`. Ties in `list_delayed_orders` are broken by `service_id`.
- **Sort order:** `find_compatible_parts` uses the same sort as ranking (ETA, cost, `option_id`).
- **Cheaper-but-slower options:** these stay in `compare_recovery_options.options` (rule 1 only drops options that are neither faster nor cheaper), but they can never be `best_option_id`, which must be strictly faster.
- **Disclosure:** `requires_customer_disclosure` is true for used parts and donor parts. New aftermarket parts are false.
- **Pricier best option:** if the best option costs more, the summary says "costing $X more" instead of "saving".
- **Errors:** an unknown ID raises a tool error. A known part with no compatibility records returns `[]`, which is a real answer, not an error.
- **JSON numbers:** money is serialised as JSON numbers such as `850.0`.
- **Read-only hints:** all tools carry MCP read-only and idempotent annotations.
