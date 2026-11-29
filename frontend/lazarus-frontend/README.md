# Lazarus dashboard

A React + Vite dashboard for the Lazarus orchestrator, talking to the [Lazarus API](../../backend/README.md).

```sh
npm install
npm run dev        # http://localhost:5173, proxies /api (REST + WebSocket) to http://127.0.0.1:8000
npm run build      # static build in dist/ (the API can serve it: --frontend-dist)
npm run lint
```

Set `LAZARUS_API_URL` to proxy to a different API, and `VITE_USE_POLLING=1` for hot reload on bind-mounted volumes (Docker sets this).

## Views

| View | What it shows |
|---|---|
| **Approvals** | Every action the agents produced: the draft message, the recommendation (for parts: days saved, savings, source, fitment and disclosure flags), and each guardrail attempt with what it caught. Approve or reject with a reason. |
| **Leads** | Pulse computed in code, opt-outs, the vehicle each lead asked about (sold ones are flagged), and reply tags. Run a pulse scan, revive a lead, or simulate a customer reply. |
| **Service** | Delayed repairs. Trigger the parts-recovery agent, or take a customer call. |
| **Service call** | Chat as the customer with the voice agent. Messages go to the voice session as text input, and its spoken replies appear as transcripts. When the call ends, the transcript check result and any actions created are shown. |
| **Agent activity** (right) | A live feed of every event, AI call, tool call, guardrail check and action, polled from `/api/activity`. |

**Parts reuse** (left menu) shows the parts reuse app in an iframe (`VITE_PARTS_REUSE_URL`, default port 8090 on the same host, with `?embed=1` to hide its brand header). **Ask Clippy** opens the staff chat (`PartsChat.jsx`) from the header or the floating button on every page.

## Code

| File | Contents |
|---|---|
| `src/api.js` | API client |
| `src/App.jsx` | Layout, polling, tabs |
| `src/components/` | Views, action card, call view, activity feed |
| `src/format.js` | Display helpers |
| `src/index.css` | Design tokens (light and dark) |
| `src/App.css` | Component styles |

**Demo phone call** (header button): starts the demo manager's briefing call in the background and reports the result from the call log. With `LAZARUS_TELEPHONY=twilio` it rings `DEMO_MANAGER_PHONE`; otherwise the call is simulated and no phone rings.
