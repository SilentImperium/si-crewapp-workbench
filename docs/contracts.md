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

## 2. Issue Radar registry (read + one-click register)

The workbench reads Issue Radar's registry freely and **writes exactly
one thing**: registering a project's repo (`radar.register` —
`POST /projects/<id>/radar/register`, the console's one-click
"hey it's in issue radar now"). Everything else is read-only.

- Path: `$KIROCREW_HOME/apps/issue-radar/data/config.json`
  (default `$KIROCREW_HOME` = `~/.kiro/crew`).
- Shape: `{"repos": [{"owner", "repo", "provider"?, "host"?, "enabled"?, …}]}`.
  A matching row = connected; a missing `provider`/`host` means
  `github`/`github.com` (Issue Radar's defaults).
- Matching: case-insensitive owner/repo; only GitHub entries count.
- **Register-only contract (locked):** registration is a locked,
  additive read-modify-write under Issue Radar's own `config.json.lock`
  — the same lock file Issue Radar's config writes hold, the same
  exclusive-lock semantics (`msvcrt` on Windows, `fcntl` elsewhere), a
  bounded retry (~15 s) and then an honest error, never an indefinite
  hang. The write is atomic and mirrors Issue Radar's own
  (`utf-8`, `indent=2`, no trailing newline). The appended row matches
  Issue Radar's `add_connected_repo` shape exactly:
  `{"owner", "repo", "provider": "github", "host": "github.com",
  "enabled": true, "permissions"}`. Idempotent: absent → append;
  present but disabled → re-enable that row only; present and enabled →
  left as-is (permissions refreshed when a fresh live lookup
  succeeded). Other rows and other top-level config keys are never
  deleted, edited, or reordered. Permissions are fetched live from
  GitHub best-effort — a row without permissions is exactly what Issue
  Radar itself stores when its lookup fails. After the write, the
  registration is live-verified by re-reading the registry.
- **Refusals:** a config that exists but cannot be parsed is refused
  (400) — the workbench never touches a config it cannot parse; a
  project without owner/repo is refused the same way.
- **Radar-off-tolerant (locked):** an absent app, missing/malformed
  config, or a disabled entry is reported as *not connected* — amber
  chip, `needs-run` step pointing at the one-click register (or at
  Issue Radar itself). Never red, never an error, never a crash.
- Read live on every `/state`, `/console`, and `/setup` view and on
  re-running the `radar-onboard` step — a stored "done" flag can never
  go stale.
- Read-only crew discovery: `radar.list_crews` reads
  `<data>/repos/<owner>/<repo>/crews/*.json` (crew ids `c_` + 8 hex
  chars, Issue Radar's shape); an absent app/dir is `[]`, never an
  error.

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

## 5. Workbench MCP surface (Foreman)

The workbench exposes itself to agents two ways, both over the **same
route table** (`api.dispatch`) the UI forms use — one set of contracts,
no side doors:

- **MCP server** (`backend/mcp.py`): JSON-RPC 2.0 over NDJSON stdio
  (`initialize`, `tools/list`, `tools/call`). Hand-rolled — the spawned
  env is stdlib-only, so there is no `mcp`/`jsonrpc` package. Tool
  groups: `projects.*`, `setup.*`, `harness.*`, `provision.status`,
  `library.*`. A tool error (bad args, unknown id, 4xx) is returned as
  `isError: true` with the error text — it never crashes the server.
- **Foreman** (`backend/foreman.py`): the chat tab's tool-calling loop
  against the configured provider (Settings → Workflow). It executes
  tools by calling `api.dispatch` in-process; a provider that rejects
  the tools parameter degrades the turn to plain chat instead of failing.

Both surfaces may patch a project in place (`harnesses`, `provisioning`);
explicit `null` is meaningful (null harnesses → universal default; null
provisioning → un-provisioned). Neither surface writes Gas City's
config. The one write into Issue Radar's territory — repo registration
(§2) — is a route on the same table
(`POST /projects/<id>/radar/register`); the Foreman/MCP tool exposing
it ships with the project console.

## 6. Gas City toolchain (guidance only)

The `gas-city` provisioning approach (canonical-model §3) is a **gate +
toolchain check + guidance**. Gas City (`gc`/`bd`, beads) supersedes
the old `gas-town` approach: the store migration in `api.init` renames
existing records, and the legacy alias is still accepted and normalized
on write. The workbench never writes Gas City's config, mirroring the
Issue Radar register-only rule (§2):

- **Mutual exclusion (locked):** gas-city is only offered while the
  project is NOT Issue Radar-connected. The live registry check decides
  (`_radar_check`): a connected project **refuses** the run with a note
  pointing at config-emit/aidlc instead.
- **Toolchain-off-tolerant:** if `gc`/`bd` are absent from PATH the
  status is `needs-run` with an install note — never fatal, never an
  error, never a fake green.
- **v1 writes nothing:** a successful check only reports the tool
  versions and guidance ("add this repo as a Gas City rig
  (`gc rig add …`)"). No `gc`/`bd` CLI commands are invented or
  executed beyond the version probes.
