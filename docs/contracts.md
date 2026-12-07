# SI Workbench — External Contracts (v1)

The §4.5 crossings, locked so the spine builds against mocks, not the real
systems. Anything marked **provisional** is a stub contract to be reconciled
with the real counterpart when it exists.

## 1. GitHub (token + API)

**Auth (locked):** OAuth App + PKCE (public client id, no client secret, no
GitHub App). Client id ships as a default; BYO override in Settings.

- Scope: `repo`.
- Token lifetime: OAuth App user access tokens live ~1 h; **no refresh token
  in v1**. On expiry/revocation the UI re-runs the PKCE popup
  ("re-authorize"). A poll tick that finds an expired token surfaces a
  **re-auth blocker** on the affected legs — never a silent pass.
- Token storage: single file `github-token` in the app data dir, mode `0600`.

**PKCE callback (locked):** fixed loopback listener, `127.0.0.1:<oauth.port>`
(default **8742**), `/oauth/callback` only. A *fixed* port is deliberate:
GitHub OAuth Apps require a registered redirect URI, and a dynamic loopback
port is not reliably accepted. This is the one browser→loopback exception to
the "no self-managed port" rule (PLAN §9) — it binds to loopback only.

**Polling (no hosted webhooks in v1):** a background tick in the backend
re-checks open beads' gate legs every `poll_minutes` (default **5**):

- Leg ① PR merged: `GET /repos/{o}/{r}/pulls/{n}` → `state == "closed" && merged_at`.
- Leg ② CI green: `GET /repos/{o}/{r}/commits/{sha}/check-runs` →
  the three-case rule (canonical-model §4).
- Rate limits: on `403`/`429` with `x-ratelimit-remaining: 0` → exponential
  backoff (60 s → 30 min cap), leg marked `unverifiable` (blocker), tick
  resumes next interval. Never a silent pass.
- **Mock mode:** `settings.github.mock = true` → legs are driven by a local
  JSON fixture file instead of the API, so the gate mechanics are provable
  before a real merge (WS1 proof gate, step 1 of 2).
- **Bridge issue listing:** mock mode reads `data/mock-github.json`; real
  mode fetches open issues with the configured label via
  `GET /repos/{o}/{r}/issues`. A missing token or a failed fetch is reported
  as an error in the sync report — never silently treated as "no issues".

## 2. Crew Gateway (state shape)

**Provisional** — the real gateway API is not fixed. v1 publishes a
minimal JSON stub to an outbox directory (`data/outbox/`, one file per
signal, name `<ts>-<bead>-<state>.json`):

```json
{
  "project": "my-repo",
  "bead": "bead_x1",
  "state": "ready" | "claimed" | "review" | "closed",
  "legs":  { "pr": "merged|open|none", "ci": "green|red|none|unverifiable",
             "approval": "recorded|missing" },
  "claim": { "by": "crew-a", "lease_expires": "…", "last_heartbeat": "…" } | null,
  "ts": "2026-12-07T12:00:00Z"
}
```

The WS1 proof gate runs against this stub only. When the real gateway lands,
only this file's shape changes.

**Gateway ↔ backend channel (provisional):** the gateway spawns the backend
with a scrubbed env and talks newline-delimited JSON over stdin/stdout:

```json
{"method": "GET", "path": "/projects", "body": null, "x-si-sig": "…"}
→  {"status": 200, "body": { … }}
```

- `x-si-sig` = HMAC-SHA256 over `method\npath\nraw_body`, keyed by the
  gateway-provided `SI_WORKBENCH_HMAC_KEY` env var. Verified when present;
  skipped when unset (dev).
- The UI reaches the backend **only** via the gateway proxy
  `/apps/<app>/api/*` — same-origin, no CORS, no self-managed public port.

## 3. Local inference endpoint

`http://127.0.0.1:1234` is **consumed, never managed** (PLAN §9). The
workbench does not start, stop, restart, or configure it. WS4 LLM nodes
call it; a down endpoint = the durable runtime's failure/re-run path
(canonical-model §7 idempotent nodes), not a workbench responsibility.

## 4. Ledger mechanics (numbers, locked)

- Claim lease: **30 min** (`ledger.lease_minutes`).
- Heartbeat: every **5 min** from the claimant (`ledger.heartbeat_minutes`).
- Stale: no heartbeat for **2×** the heartbeat interval (10 min).
- Re-claimable on **either** stale lease **or** lease expiry — whichever
  hits first.
- Bridge eligibility default: open issues in the baseline repo with label
  `bead` (Settings-overridable), not already bridged; idempotent
  create/update; Radar-off-tolerant (the bridge runs regardless of radar).
