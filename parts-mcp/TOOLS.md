# Lazarus Parts MCP: tool contract

This is the contract that the agent and backend code should build against.

**Server name:** `lazarus-parts`

**Connecting:**
- **stdio:** `uv run python -m parts.server`
- **HTTP:** `uv run python -m parts.server --http --port 8001` serves Streamable HTTP at `http://<host>:8001/mcp`

## Conventions

- **Read-only:** every tool only reads data. There are no reserve, update or write tools, because the main backend owns application state.
- **Simulated data:** all compatibility data is simulated. Every option carries `requires_technician_verification: true`, and every comparison carries `requires_human_review: true`.
- **IDs:** all IDs are strings, in these formats:

  | Kind | Example |
  |---|---|
  | Service | `S102` |
  | Part | `P205` |
  | Donor vehicle | `V008` |
  | Supplier | `SUP-02` |
  | Option | `OPT-C001` |

- **Money:** amounts are in CAD, as JSON numbers.
- **Durations:** whole days.
- **Errors:** an unknown ID returns an MCP tool error (`isError: true`) with a message such as `Unknown service_id 'S999'`. With the FastMCP client, this raises `fastmcp.exceptions.ToolError`. A tool never returns an empty success for an unknown ID.
- **Agent guardrails:**
  - Check `customer_contact_preference` before contacting anyone. If it is `do_not_contact`, do not contact the customer.
  - Disclose used and donor parts whenever `requires_customer_disclosure` is true.
- **List results:** tools that return lists put them under `structured_content["result"]`.

## Typical agent flow

1. Call `list_delayed_orders` to find customers who are stuck.
2. Call `compare_recovery_options` for each stuck `service_id`.
3. Optionally call `get_parts_order`, `get_donor_vehicle` or `get_part` for the details a human reviewer needs.

---

## 1. `list_delayed_orders`

**When to call:** call this first, to find open parts orders where a customer has been waiting too long.

| Input | Type | Default | Notes |
|---|---|---|---|
| `min_days_waiting` | int | `7` | Must be >= 0 |

**Returns:** `OrderSummary[]` for orders that have not arrived, sorted by `days_waiting` descending.

```json
[
  {
    "order_id": "PO-1102",
    "service_id": "S102",
    "customer_name": "Maria Alvarez",
    "vehicle": {"year": 2019, "make": "Fiat", "model": "500X"},
    "part_number": "P205",
    "part_name": "Turbocharger assembly",
    "supplier_id": "SUP-01",
    "supplier_name": "Ricambi Torino OEM",
    "supplier_country": "IT",
    "days_waiting": 19,
    "eta_days_remaining": 9,
    "repair_quote_total": 3400.0
  }
]
```

## 2. `get_parts_order`

**When to call:** call this when you need the full order for one service request, especially `customer_contact_preference` before drafting any message.

| Input | Type | Notes |
|---|---|---|
| `service_id` | string | Required |

**Returns:** `PartsOrder`, which is every `OrderSummary` field plus `status`, `ordered_on`, `part_cost` and `customer_contact_preference`:
- `status` is `waiting`, `delayed` or `arrived`
- `ordered_on` is an ISO date
- `customer_contact_preference` is `sms`, `email` or `do_not_contact`

```json
{
  "order_id": "PO-1102",
  "service_id": "S102",
  "customer_name": "Maria Alvarez",
  "vehicle": {"year": 2019, "make": "Fiat", "model": "500X"},
  "part_number": "P205",
  "part_name": "Turbocharger assembly",
  "supplier_id": "SUP-01",
  "supplier_name": "Ricambi Torino OEM",
  "supplier_country": "IT",
  "days_waiting": 19,
  "eta_days_remaining": 9,
  "repair_quote_total": 3400.0,
  "status": "delayed",
  "ordered_on": "2026-11-09",
  "part_cost": 850.0,
  "customer_contact_preference": "sms"
}
```

## 3. `get_part`

**When to call:** call this when you need catalogue details for a part number: its name, category, OEM cost and catalogued fitment.

| Input | Type | Notes |
|---|---|---|
| `part_number` | string | Required |

**Returns:** `Part`

```json
{
  "part_number": "P205",
  "name": "Turbocharger assembly",
  "category": "engine",
  "oem_cost": 850.0,
  "fits": [{"year_from": 2019, "year_to": 2021, "make": "Fiat", "model": "500X"}]
}
```

## 4. `find_compatible_parts`

**When to call:** call this to list every recorded compatible source for a part on its own. To rank sources against a specific customer's order, use `compare_recovery_options` instead.

| Input | Type | Default | Notes |
|---|---|---|---|
| `part_number` | string | (required) | |
| `include_donor_vehicles` | bool | `true` | Set to `false` to see supplier parts only |

**Returns:** `PartOption[]`, sorted by `eta_days`, then `cost`, then `option_id`.

Rules:
- Options come only from compatibility records. The server never infers compatibility.
- A donor vehicle is offered only when its `status` is `available` and the part is in its `harvestable_parts`.
- A known part with no records returns `[]`.

Fields:
- `source_type` is `supplier_new`, `supplier_aftermarket` or `donor_vehicle`.
- `condition` is `new` or `used`.
- Exactly one of `supplier_id` and `donor_vehicle_id` is set; the other is null.
- `requires_customer_disclosure` is true for used and donor parts.

```json
[
  {
    "option_id": "OPT-C001",
    "source_type": "donor_vehicle",
    "part_number": "P205",
    "part_name": "Turbocharger assembly (used, from donor vehicle)",
    "condition": "used",
    "supplier_id": null,
    "donor_vehicle_id": "V008",
    "location": {"city": "Calgary", "region": "AB", "country": "CA"},
    "eta_days": 2,
    "cost": 220.0,
    "compatibility": {
      "status": "compatible_simulated",
      "basis": "C001",
      "requires_technician_verification": true
    },
    "requires_customer_disclosure": true,
    "notes": "Same model year and engine as the customer's vehicle. Cost covers removal and transport from Calgary."
  },
  {
    "option_id": "OPT-C002",
    "source_type": "supplier_aftermarket",
    "part_number": "P205",
    "part_name": "Turbocharger assembly (aftermarket equivalent)",
    "condition": "new",
    "supplier_id": "SUP-02",
    "donor_vehicle_id": null,
    "location": {"city": "Edmonton", "region": "AB", "country": "CA"},
    "eta_days": 4,
    "cost": 790.0,
    "compatibility": {
      "status": "compatible_simulated",
      "basis": "C002",
      "requires_technician_verification": true
    },
    "requires_customer_disclosure": false,
    "notes": "New aftermarket unit, in stock in Edmonton."
  }
]
```

## 5. `get_donor_vehicle`

**When to call:** call this to explain a donor-vehicle option to a human reviewer: what the car is, why it can't be sold, where it is and what can be harvested from it.

| Input | Type | Notes |
|---|---|---|
| `vehicle_id` | string | Required |

**Returns:** `DonorVehicle`. `status` is `available`, `on_hold` or `parted_out`.

```json
{
  "vehicle_id": "V008",
  "year": 2019,
  "make": "Fiat",
  "model": "500X",
  "vin_last6": "FX0819",
  "location": {"city": "Calgary", "region": "AB", "country": "CA"},
  "reason_unsellable": "Frame damage from rear collision; written off for resale",
  "status": "available",
  "harvestable_parts": ["P205", "P206"]
}
```

## 6. `compare_recovery_options` (main tool)

**When to call:** this is the main tool. Call it for a delayed service request to decide whether a faster compatible part exists and which one to propose.

| Input | Type | Notes |
|---|---|---|
| `service_id` | string | Required |

**Returns:** `RecoveryComparison`

Each option is a `PartOption` plus two fields:
- `days_saved` is the current ETA minus the option ETA.
- `cost_savings` is the current `part_cost` minus the option cost. It is negative when the option costs more.

Ranking is deterministic:
1. Drop options that are neither faster nor cheaper than the current order.
2. Sort by `eta_days`, then `cost`, then `option_id`.

Other fields:
- `best_option_id` is the top-ranked option that is **strictly faster** than the current order, or `null`.
- `summary` is a fixed template string, not generated by an LLM.
- `requires_human_review` is always `true`.
- `data_disclaimer` is always the same fixed text.

```json
{
  "service_id": "S102",
  "part_number": "P205",
  "current": {"source": "Ricambi Torino OEM (IT)", "eta_days_remaining": 9, "cost": 850.0},
  "options": [
    {
      "option_id": "OPT-C001",
      "source_type": "donor_vehicle",
      "donor_vehicle_id": "V008",
      "supplier_id": null,
      "location": {"city": "Calgary", "region": "AB", "country": "CA"},
      "eta_days": 2,
      "cost": 220.0,
      "days_saved": 7,
      "cost_savings": 630.0,
      "...": "remaining PartOption fields as in find_compatible_parts"
    },
    {
      "option_id": "OPT-C002",
      "source_type": "supplier_aftermarket",
      "supplier_id": "SUP-02",
      "location": {"city": "Edmonton", "region": "AB", "country": "CA"},
      "eta_days": 4,
      "cost": 790.0,
      "days_saved": 5,
      "cost_savings": 60.0,
      "...": "..."
    }
  ],
  "best_option_id": "OPT-C001",
  "summary": "Donor vehicle V008 in Calgary can supply P205 in 2 days instead of 9, saving $630.",
  "requires_human_review": true,
  "data_disclaimer": "Simulated compatibility data for demo purposes. A qualified technician must verify fitment."
}
```

When there is no faster option (S104):

```json
{
  "service_id": "S104",
  "part_number": "P330",
  "current": {"source": "Kansai Auto Export (JP)", "eta_days_remaining": 6, "cost": 1120.0},
  "options": [],
  "best_option_id": null,
  "summary": "No faster compatible option found. Keep the current order.",
  "requires_human_review": true,
  "data_disclaimer": "Simulated compatibility data for demo purposes. A qualified technician must verify fitment."
}
```

The summary uses one of these templates:
- `"<Donor vehicle Vxxx | Supplier name> in <city> can supply <part> in <N days> instead of <M>, saving $X."`
- The same sentence ending `"..., costing $X more."` or `"..., at the same cost."`
- `"No faster compatible option found. Keep the current order."`
