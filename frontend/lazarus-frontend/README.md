# Lazarus dashboard

A React + Vite dashboard for the Lazarus orchestrator, talking to the [Lazarus API](../../backend/README.md).

```sh
npm install
npm run dev        # http://localhost:5173, proxies /api (REST + WebSocket) to http://127.0.0.1:8000
npm run build      # static build in dist/ (the API can serve it: --frontend-dist)
npm run lint
```

Set `LAZARUS_API_URL` to proxy to a different API, and `VITE_USE_POLLING=1` for hot reload on bind-mounted volumes (Docker sets this).

## Steps

The page uses the same simple look as the parts reuse app: five numbered steps, one main button per step, details behind expanders, and a guide card in the corner (`src/components/simple/Guide.jsx`).

| Step | What it shows |
|---|---|
| **1 Today** | Morning briefing (`MorningBriefing.jsx`), Ask Clippy (`PartsChat.jsx`), and expanders for cars in stock and customers. |
| **2 Leads** | One card per lead, cold ones first (`simple/LeadList.jsx`). Check all leads, draft a follow-up for a cold lead, or log a customer reply. Opted-out customers are never contacted. |
| **3 Repairs & parts** | Delayed repairs (`ServiceView`): trigger the parts-recovery agent. A link opens the parts reuse app (`VITE_PARTS_REUSE_URL`, default port 8090 on the same host). The call simulator (`CallView.jsx`) is in an expander. |
| **4 Approve** | Every action the agents produced: the draft, the recommendation, and each guardrail attempt (`ApprovalsView`, `ActionCard.jsx`). Approve or reject with a reason. |
| **5 Phone** | Demo phone call to the manager (`DemoCallButton.jsx`) and the secretary details (`Secretary.jsx`). |

The header shows how many things need you (cold leads + repairs waiting on parts + pending approvals). The footer shows the AI backend mode and the reset button. `/?demo=mock` still serves the scripted dark console (`ConsoleDemo.jsx`).

## Code

| File | Contents |
|---|---|
| `src/api.js` | API client |
| `src/App.jsx` | Layout, polling, numbered steps |
| `src/Simple.css` | The simple light theme (matches `parts-reuse/static/style.css`) |
| `src/components/` | Views, action card, call view, activity feed |
| `src/format.js` | Display helpers |
| `src/index.css` | Design tokens (light and dark) |
| `src/App.css` | Component styles |

**Demo phone call** (step 5): starts the demo manager's briefing call in the background and reports the result from the call log. With `LAZARUS_TELEPHONY=twilio` it rings `DEMO_MANAGER_PHONE`; otherwise the call is simulated and no phone rings.
