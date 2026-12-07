# SI Workbench

The single, project-oriented interface for Kiro Crew. **Start here:**
read [`PLAN.md`](PLAN.md) top-to-bottom — it is the handoff document.

- `docs/canonical-model.md` — the canonical JSON model (locked)
- `docs/contracts.md` — external contracts (GitHub, Crew Gateway, inference)
- `diagrams/` — architecture + workstream draw.io files

## Layout

| Path | What |
|---|---|
| `app.json` | Kiro Crew app manifest (menu icon, UI entry, backend entry, proxy) |
| `ui/index.mjs` | tab shell (Projects · Library · Fleet · Settings) — zero deps |
| `backend/main.py` | entry point: `--dev` (127.0.0.1 http) or `--gateway` (stdin/stdout, HMAC) |
| `backend/api.py` | route table + handlers (pure functions over the store) |
| `backend/projects.py` | project registry, import detection, setup pipeline (WS1 1a) |
| `backend/store.py` | v1 single JSON store, atomic writes, swappable interface |
| `backend/ledger.py` | beads, frontier, leases, 3-leg gate, mock/real polling, outbox (WS1 1b) |
| `backend/bridge.py` | idempotent Issue→Bead bridge, eligibility, linked view (WS1 1c) |
| `backend/library.py` | 6 item types, loadouts, locked filters, snapshots, seed (WS2) |
| `backend/emitters.py` | kiro/claude-code/opencode/codex/roo/universal emitters + preview/run (WS2) |
| `backend/mcp.py` | Foreman MCP: hand-rolled JSON-RPC 2.0 over NDJSON stdio (WS3) |
| `backend/workflow.py` | durable DAG engine: trigger/llm/http/code/logic/human-approve (WS4) |

## Dev

```
python backend/main.py --dev            # API on 127.0.0.1:8731, PKCE loopback :8742
```

In Kiro Crew the host spawns the backend itself (host mode, no flags):
`PORT` is set by the host, routes are served under `/api/*` (the gateway
prepends it), plus bare `/health`; the data dir defaults to
`$KIROCREW_HOME/apps/si-crewapp-workbench/data` (override: `SI_WORKBENCH_DATA`).

Then open `dev.html` through any static server (e.g.
`python -m http.server` in this folder) — it points
`window.SI_WORKBENCH_API` at the dev server. In Kiro Crew the UI is served
by the dashboard host and talks to the backend only via the gateway proxy
`/apps/si-crewapp-workbench/api/*` (same-origin, no CORS, no self-managed port).

Stdlib-only Python — no dependencies, runs in the gateway's scrubbed env.

## Status

All workstreams built and proven (WS1 1a → 1b → 1c → WS2 → WS3 → WS4).
E2E proof run green (mock ledger → 3-leg gate → outbox, bridge, library →
generate, workflow DAG, MCP smoke). See `PLAN.md` §10 for evidence.
Remaining: real-mode PKCE token exchange (needs a GitHub OAuth App client
id in `settings.github.client_id`).
