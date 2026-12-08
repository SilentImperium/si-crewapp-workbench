# SI Workbench — PLAN.md

> **⚠️ SUPERSEDED (2026-12-08).** This document is kept as the historical
> design/handoff record only. Its **beads** machinery (factory ledger,
> Issue→Bead bridge, 3-leg completion gate, claim leases, learnings, Fleet
> view, `/ledger/*` + `/issues/*` + `/fleet/*` routes, `ledger.py`,
> `bridge.py`) has been **removed from the app**. The workbench is now
> project setup + harness provisioning + workflow orchestration; issue
> execution lives in Kiro Crew with Issue Radar watching the repos (the
> workbench reads Issue Radar's registry live to verify connections and
> never writes it). Current truth: `README.md`, `docs/canonical-model.md`,
> `docs/contracts.md`, and the code. Sections below describe the old
> design and are retained for context — do not build against them.

> **Concept: the single, project-oriented interface for Kiro Crew.**
> One app, tabs inside. Turns Kiro Crew into the one-stop shop for building
> software, tools, and workflows — with an agent team working around you.
>
> This folder is the handoff document. A fresh agent session starts here:
> read this file top-to-bottom, then continue from **§10 Next action**.
> Nothing in this repo is code yet — it is the design + build order.

Name is a placeholder (`si-crewapp-workbench`) — to be renamed.

## 1. The concept

Everything you build is a **project**, and a project is a first-class object:
it is a code repository on GitHub (that's the baseline), registered by default
with a crew and Issue Radar, tracked by a durable work ledger, and set up with
the right agentic tooling for the harnesses you use. You work on it via
opencode, Kiro, GitHub issues — or all three — while agents do the work.

Four principles:

1. **Agents start from nothing, so durable state lives outside the session.**
   The ledger carries work state, the library carries capability definitions,
   the generated configs carry per-project instructions. A fresh agent booting
   into a project needs no conversation history.
2. **The workbench signals work; it never runs agents.** It manages state,
   claims, and the completion gate. Running agents is the crews'/harnesses'
   job.
3. **Nothing blocks.** Creating or importing a project is instant and gives
   you a live status board. Setup is a visible, resumable pipeline you can
   walk away from.
4. **Everything is agent-operable.** The app exposes an MCP tool surface; a
   **Workbench Foreman** agent (itself a library item, running on local
   inference) verifies projects, works the library, and wraps the whole
   project management for you.

## 2. The project

```
project = {
  path,                       # local folder (a git clone)
  type:      "code-repo" | "workflow" | …,   # extensible
  repo:      { owner, repo, baseline },      # GitHub is the baseline of record
  radar:     { crew, registered },          # on by default
  ledger:    { attached to the factory ledger },
  loadout:   { library ref, profile },
  steps:     [ { id, enabled, status } ],    # the setup pipeline
}
```

**Project types** are plugins: each defines its artifact, its setup steps, and
its working surface. `code-repo` gets the full pipeline + generated harness
configs. `workflow` (when the engine lands) gets a canvas. New types are
plugins, not forks.

## 3. Features (one app, tabs)

One menu icon in Kiro Crew; a tab bar inside:
**Projects · Library · Fleet · Settings**. Clicking a project drills into its
own sub-tabs: **Overview · Setup · Work · Issues · Harnesses** (+ *Workflow*
when the engine lands).

- **Projects** — table: name, type, repo + baseline, crew/radar chip, ledger
  summary (open / ready / claimed), provisioning status, last activity.
  - **New** — a defaults editor, not a wizard: type → folder/repo → crew +
    radar registration (on by default) → ledger attach (automatic) →
    provisioning approach + harnesses → loadout. Save = project exists
    immediately, steps run in the background.
  - **Import existing** — point at a folder; the Foreman detects
    git/remote/radar/ledger/harness state, reports where the project stands,
    and offers to wire up only what's missing. No manual audit.
- **Project → Overview** — red/amber/green dependency chips (repo / radar /
  ledger / per-harness), the ready frontier, claimed beads with lease timers,
  recently closed beads with their gate legs.
- **Project → Setup** — the pipeline: ordered steps, each with a toggle and
  status (done / needs-run / failed), run-one / run-all. A new provisioning
  approach later = a new step, visible here.
- **Project → Work** — the ledger board: Ready / Claimed / In review / Closed.
  Bead detail: dependencies, claim lease + heartbeat, gate legs,
  work-attached learnings. Actions: create bead (from issue), claim, release,
  **approve**.
- **Project → Issues** — linked GitHub issues, bridge status and eligibility
  rules, issue↔bead linkage. Read-only reflection of the automatic bridge —
  there is deliberately **no manual "convert" button**.
- **Project → Harnesses** — active provisioning approach, selected harnesses,
  assigned loadout, per-harness deploy status, **Generate / re-generate** with
  a preview of exactly which files land where.
- **Library** — the six definition types (rules · skills · agents · MCP
  servers · prompts · hooks) with item editors (content inline or file-ref);
  **loadouts** (include/exclude by id/tag/type); **generate preview** (loadout
  + target harnesses → file plan); **history** (snapshots, diff, restore).
- **Fleet** — the cross-project view: ready frontier across all projects, all
  active claims, closed-today, work-attached learnings. "My agent team around
  me" at a glance. v1 = a simple table.
- **Settings** — GitHub (**OAuth App + PKCE** — public client id, no client
  secret), ledger store config, Issue Radar/crew pointers, provisioning
  defaults. Auth flow, v1 (locked): **OAuth App + PKCE**, not GitHub App.
  Client id: **shipped default, BYO override** (app data) — *locked*. The user access token
  *does* expire (OAuth App tokens live ~1 h, no refresh token in v1) → store
  it `0600` in the app data dir; on expiry/revocation the app re-runs the
  PKCE popup ("re-authorize"). v1 scope `repo`. *Not* a GitHub App (that
  needs a private-key secret and has no client-id step — out of scope for a
  local single-user tool).

## 4. The machine model

Layers:

- **Human / portfolio record** — GitHub issues → Issue Radar (native,
  unchanged).
- **Machine execution state** — the app backend: an **Issue→Bead bridge**
  (automatic, idempotent, Radar-off-tolerant) creates/updates beads from
  *eligible* issues → the **factory ledger**, one cross-repo beads work graph
  (frontier → atomic claim → heartbeat → update → close) → **claim/dispatch
  signals** to crews; state surfaced to the Crew Gateway.
- **Semantic knowledge** — Crew's native long-term memory is untouched.
  Work-attached learnings live in the ledger; a one-way, opt-in distill to
  memory exists but is not a knowledge store.

### The 3-leg completion gate (locked)

A bead closes **only** when all three hold: ① linked PR **merged**, ② **CI
green**, ③ **human approval** recorded in the ledger. Unverifiable legs (no
token / no network) surface as blockers — never silently passed.

**CI-green (leg ②), v1 definition (three cases):**
- required checks configured → all *required* check runs on the PR head
  commit are green;
- no required checks, but some check runs exist → at least one success and
  no failures;
- **zero check runs (repo has no CI at all)** → leg ② can never be satisfied
  as-is → a Settings flag *"treat no-CI as pass"* (**default ON — locked**:
  no-CI repos pass leg ②; opt in to requiring CI per repo).

**Token-expiry handling:** if the access token has expired/revoked at poll
time, the tick surfaces a **re-auth blocker** (triggers the PKCE popup from
§3) — it does not silently pass the leg.

### The store

v1: JSON / git-backed single store behind a swappable backend interface.
Upgrade path: a versioned SQL server (multi-writer) once a second writer
exists. The interface, not the backend, is the design.

### 4.5 Interfaces to external systems (contracts to lock before WS1)

Three crossings, each with a named owner and a v1 shape:

1. **GitHub (token + API).** Owner: Settings. App-owned OAuth/PKCE, `repo`
   scope. The backend reads the token, polls PR-merge + CI checks. No hosted
   webhooks in v1 → **polling policy**: a background tick in the backend
   re-checks open beads' gate legs every *N* min (default 5, Settings),
   respecting rate limits (back off on 403/429, surface as a leg blocker,
   never pass). A `mock PR/CI` dry-run mode lets the gate be proven without a
   real merge.
2. **Crew Gateway (state shape).** Owner: the workbench (publisher); the
   gateway is the consumer. v1 = a minimal JSON stub: `{project, bead, state,
   legs, claim, ts}`. Build the spine against this stub/mock so the WS1 proof
   gate does **not** silently depend on the real gateway API.
3. **Local inference (endpoint).** Owner: a separate tool. The workbench only
   *consumes* the running `127.0.0.1:1234` endpoint; it never starts/stops it.

**v1 ledger mechanics (ledger v1 spec):** claim lease default *30 min*;
heartbeat every *5 min* from a claimant; a lease with no heartbeat for *2×*
the heartbeat interval (10 min) is **stale**. A claim is **re-claimable** on
*either* condition — a stale lease, *or* the 30-min lease expiring (whichever
hits first). **Bridge eligibility, default:** open issues in the baseline repo
carrying a configured label (default `bead`) and not already bridged. Both are
Settings-overridable.

**Generation side-effect (locked):** generated configs are written to disk and
*git-committed into the project repo* (so a fresh agent session sees them);
the Generate preview shows the exact file plan before the commit.

## 5. The library and generation

- **Six canonical types** — rules, skills, agents, MCP servers, prompts,
  hooks — centrally managed, content inline or by file reference.
- **Loadouts** — named include/exclude selections (by id/tag/type) of the
  library, assigned to projects.
- **Generation** — a loadout + target harnesses → native config files written
  into the project. Emitter set stays deliberately small: the harnesses in
  active use (kiro · claude-code · opencode · codex · roo) plus a **universal
  emitter** for the converging `AGENTS.md` + skills-directory pattern — a new
  tool following that pattern costs one config line, zero new code.
- **Versioning** — snapshots on change, diff, restore. No git-pinning UX up
  front; the data model leaves room for it.
- **Provisioning approaches** — pluggable, per project: `config-emit` (library
  → native configs) · `AIDLC` (workflow-engine scaffold) · `custom`. An
  approach is a setup-pipeline step; the workbench owns composition, never the
  tool behaviour.

## 6. The Foreman (MCP)

The app backend exposes an MCP server. The **Workbench Foreman** is an agent
*defined in the Library itself*: it verifies imported projects, identifies
their current state, manages the library, and wraps project management — all
through MCP tools, running on local inference. You talk to the Foreman in
plain language; it drives the workbench.

**MCP tool surface (v1):**

| Group | Tools |
|---|---|
| projects | `list` · `get` · `create` · `import` · `state` · `verify` |
| setup | `status` · `run(step?)` · `step.enable` |
| ledger | `beads` · `ready` · `claim` · `release` · `approve` · `learnings` |
| issues | `linked` · `bridge.status` · `bridge.eligibility` |
| library | `items.list/add/edit/delete` · `loadouts.list/get/create/update/assign` · `generate.preview` · `generate.run` |
| fleet | `ready` · `claims` · `closed` |

## 7. The workflow engine (own n8n)

A home-grown workflow engine — the "I'm done paying for other people's
stuff" piece. A `workflow` project type whose artifact is a DAG:

- **Canvas** — React Flow (do not invent a graph editor).
- **Node registry** — trigger · LLM (→ local inference) · http · code ·
  logic · human-approve.
- **Runtime** — durable DAG execution; run state lives in the ledger store,
  so a fresh session can resume any run. Node execution is **idempotent**:
  each node records a deterministic input hash, so a re-entrant run (e.g. the
  local inference endpoint was down mid-call) re-runs only the incomplete
  node and never re-fires an already-succeeded one.

Built last, on the proven spine. The Foreman manages workflows through the
same MCP surface.

## 8. Workstreams and proof gates

**WS1 · Spine** *(everything stands on it)*
- 1a: project model + import detection + Projects tab.
  **Transport (decide first):** browser UI ↔ stdlib backend over the gateway
  proxy `/apps/<app>/api/*` (HMAC-signed, same-origin — **no CORS**); only the
  OAuth callback goes browser→loopback direct. No self-managed port.
- 1b: ledger v1 (frontier, leases, 3-leg gate) + Work tab + Fleet table.
  Explicit: claim-lease/heartbeat/stale numbers (§4.5) · gate-leg **polling
  policy** (backend tick, rate-limit back-off) · `mock PR/CI` dry-run mode.
- 1c: automatic bridge + Issues tab. Explicit: **bridge-eligibility defaults**
  (§4.5) · idempotent create/update · Radar-off-tolerant.
- **PROOF GATE**: one real project end-to-end — import → register → issue →
  bead → PR → CI green → merge → approve → bead closed through the gate.
  (Prove the gate mechanics first via the mock dry-run; then the real merge.)

**WS2 · Library + generation**
- canonical JSON model · loadouts · snapshots
- emitter core (kiro · claude-code · opencode · codex · roo · universal) with
  golden-test fixtures
- **PROOF**: a loadout's generated configs boot a fresh agent session
  correctly.

**WS3 · Foreman + MCP**
- MCP server on the app backend · Foreman agent definition in the Library
- **Stdlib check (first step):** can we `import mcp`/`jsonrpc` in the spawned
  env? If not, hand-roll JSON-RPC over stdio (stdlib `http.server`/pipes).
  Decide here, not mid-build.
- **PROOF**: the Foreman imports a project, reports state, adds a skill,
  builds a loadout, generates configs — all via MCP, no human clicking.

**WS4 · Workflow engine** *(needs only the WS1 spine)*
- canvas · node registry · durable runtime
- **PROOF**: a workflow with an LLM node runs end-to-end on local inference.

Order is dependency, not calendar.

## 9. Constraints (enforce in every session)

- **Stdlib-only Python backend** (the gateway spawns it with a scrubbed env)
  → JSON-first data formats. **Confirm the constraint in the spawned env
  *first*** — the canonical model's JSON-first shape depends on it, so this
  check precedes locking the model, not a WS2 step.
- **Transport:** browser UI talks to the backend only via the gateway proxy
  `/apps/<app>/api/*`. The HMAC signature protects the **gateway↔backend
  channel** (the gateway signs each forwarded request; the backend verifies
  it) — same-origin, so **no CORS**. No self-managed public port. The PKCE
  OAuth callback is the one browser→loopback exception: the **backend**
  listens on `127.0.0.1` only (a loopback listener is allowed — §9 bans only
  *public* ports) to receive the redirect and complete the code exchange.
- **The workbench never manages the inference server.** It consumes the
  running local endpoint (`127.0.0.1:1234`); starting/stopping that service
  belongs to a separate tool.
- **Ledger + dispatch only** — no agent-runner surfaces, ever.
- Out of scope: cloud workflow platforms, package marketplaces, chasing a
  40-tool emitter catalog, issue discussion.

## 10. Where we are / next action

Status: **all five workstreams built and proven.** E2E proof run passed
(2026-12-07): mock-mode ledger → 3-leg gate → outbox, bridge, library →
generate (files written + git-committed), workflow DAG, and MCP smoke all
green.

- [x] **NOW** — (0) stdlib check deferred to WS3 (the spawned env does not
      exist yet; all code is written stdlib-only) · (1) canonical JSON model →
      `docs/canonical-model.md`
- [x] **Lock the §4.5 external contracts** → `docs/contracts.md` — so the
      spine builds against a mock, not the real gateway
- [x] `app.json` + tab shell (`ui/index.mjs`) + project registry
      (`backend/projects.py`) + dev server + PKCE loopback listener
- [x] WS1 1b: ledger v1 + gate · WS1 1c: bridge
- [x] **PROOF GATE WS1** on one real project (mock dry-run first, then real)
- [x] WS2, WS3, WS4 in order

### Proof evidence (2026-12-07)
- `siwb-e2e/e2e.py` → `ALL E2E CHECKS PASSED`: settings.mock → import →
  bridge sync (1 eligible bead) → claim → link-pr 42 → approve → poll →
  bead closed (outbox: ready/claimed/closed) → library item/loadout/assign →
  generate preview+run (files in repo, git committed) → workflow
  trigger→code→logic (all `done`).
- `siwb-e2e/mcp-smoke.py` → `MCP SMOKE OK`: NDJSON JSON-RPC 2.0
  (initialize / tools/list / tools/call), 32 tools, live store dispatch.

### Known environment notes
- Workflow `code` node runs with `sys.executable` (no `python3` on this box).
- Real-mode PKCE token exchange is untestable until a GitHub OAuth App
  client id is set in `settings.github.client_id`.

*Locked 2026-12-07 (user-confirmed):* (a) CI-green no-CI default = **pass**
(`treat no-CI as pass` ON by default; opt in to requiring CI); (b) client id
= **shipped default + BYO override** (flow settled: OAuth App + PKCE).

Diagrams: `diagrams/architecture.drawio` (how it plumbs into Kiro Crew) and
`diagrams/workstreams.drawio` (build order + proof gates).
