# SI Workbench — External Contracts

The workbench's crossings with external systems, kept current after the
beads removal (issue execution now lives in Kiro Crew with Issue Radar).
Anything marked **provisional** is a stub contract to be reconciled with
the real counterpart when it exists.

## 1. GitHub (token + API)

**Auth (locked):** OAuth App + PKCE (public client id, no client secret, no
GitHub App). Client id ships as a default; BYO override in Settings.

- Scope: `repo`.
- Token lifetime: OAuth App user access tokens live ~1 h; **no refresh token
  in v1**. On expiry/revocation the UI re-runs the PKCE popup
  ("re-authorize").
- Token storage: single file `github-token` in the app data dir, mode `0600`.
  The name is an internal detail (Settings echoes it back, never editable).

**PKCE callback (locked):** fixed loopback listener, `127.0.0.1:<oauth.port>`
(default **8742**), `/oauth/callback` only. A *fixed* port is deliberate:
GitHub OAuth Apps require a registered redirect URI, and a dynamic loopback
port is not reliably accepted. This is the one browser→loopback exception to
the "no self-managed port" rule — it binds to loopback only.

**What the workbench calls (read-mostly, `backend/github.py`):**

- Identity: `GET /user` + `GET /user/orgs` (owner pick-list in forms).
- Repo ensure: `POST /user/repos` or `POST /orgs/{owner}/repos` when
  git-baseline needs the repo created; private + empty, idempotent
  (422 "already exists" = success).
- Repo state: `GET /repos/{o}/{r}` — "exists" / "missing" (only trustworthy
  with a token) / "unknown".
- Library repo: the Library is a created project of its own — a private
  GitHub repo (`si-workbench-library` by default) whose local clone is
  committed + pushed on every library change (`backend/libraryrepo.py`).
  Same ensure path as git-baseline; **push uses the operator's git
  credentials**, not the API token (same contract as a project's
  git-baseline push). A failed push is recorded, never fatal.
- No polling, no webhooks, no CI/PR leg tracking in the workbench. Issue
  and PR state is Kiro Crew / Issue Radar territory now.

## 2. Issue Radar registry (read-only)

The workbench verifies a project's Issue Radar connection by reading
Issue Radar's own registry file from disk — it **never writes it**:

- Path: `$KIROCREW_HOME/apps/issue-radar/data/config.json`
  (default `$KIROCREW_HOME` = `~/.kiro/crew`).
- Shape: `{"repos": [{"owner", "repo", "provider"?, "host"?, "enabled"?, …}]}`.
  A matching row = connected; a missing `provider`/`host` means
  `github`/`github.com` (Issue Radar's defaults).
- Matching: case-insensitive owner/repo; only GitHub entries count.
- **Radar-off-tolerant (locked):** an absent app, missing/malformed config,
  or a disabled entry is reported as *not connected* — amber chip,
  `needs-run` step with the guidance "Open Issue Radar and connect
  owner/repo". Never red, never an error, never a crash. The workbench
  does not own Issue Radar's registry; connecting happens inside
  Issue Radar.
- Read live on every `/state` and `/setup` view and on re-running the
  `radar-onboard` step — a stored "done" flag can never go stale.

## 3. Kiro Crew gateway channel (provisional)

The gateway spawns the backend with a scrubbed env and talks
newline-delimited JSON over stdin/stdout:

```json
{"method": "GET", "path": "/projects", "body": null, "x-si-sig": "…"}
→  {"status": 200, "body": { … }}
```

- `x-si-sig` = HMAC-SHA256 over `method\npath\nraw_body`, keyed by the
  gateway-provided `SI_WORKBENCH_HMAC_KEY` env var. Verified when present;
  skipped when unset (dev).
- The UI reaches the backend **only** via the gateway proxy
  `/apps/<app>/api/*` — same-origin, no CORS, no self-managed public port.

## 4. Local inference endpoint

`http://127.0.0.1:1234` is **consumed, never managed**. The workbench does
not start, stop, restart, or configure it. Workflow LLM nodes call it; a
down endpoint = the durable runtime's failure/re-run path (idempotent
nodes, `backend/workflow.py`), not a workbench responsibility.
