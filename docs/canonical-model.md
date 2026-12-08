# SI Workbench — Canonical JSON Model

Stdlib-only: everything here is plain JSON, no exotic types. This is the
shape of what lives in the single store (`data/store.json`), behind the
swappable store interface. Updated after the beads removal: issue execution
lives in Kiro Crew (Issue Radar), not in the workbench.

## 1. Store document

```jsonc
{
  "version": 1,
  "settings":  { /* §6 */ },
  "projects":  { "<pid>": { /* §3 */ } },
  "workflow_runs": { "<run id>": { /* durable DAG runs, backend/workflow.py */ } },
  "library":   { "items": {}, "loadouts": {}, "repo": { /* §2.3 */ } },  // §2
  "harnesses": { "<hid>": { /* §7 custom harness records */ } },
  "chat":      { "messages": [] },   // foreman conversation (OpenAI message shape)
  "oauth":     { /* transient PKCE pending state, cleared on completion */ }
}
```

Atomic writes only: the store is read-modify-written under one lock, written
to a temp file and `os.replace`d. The lock is **not reentrant** — code
running inside a `store.save()` mutate must never re-load the store (this is
why `backend/github.py` takes the document, not the store, and why the
radar live-check reads Issue Radar's file from disk directly).

Old stores may carry orphaned `beads` / `settings.ledger` / `settings.bridge`
/ `settings.gateway` keys; a one-time migration on startup drops them. Old
stores also carry `library.snapshots`; the same migration drops them — the
library is versioned by git now (§2.3).

## 2. Library (six canonical types)

### 2.1 Item

```jsonc
{
  "id": "skill.k8s-triage",        // namespaced: <type>.<slug>
  "type": "rules" | "skills" | "agents" | "mcp" | "prompts" | "hooks",
  "name": "K8s triage",
  "tags": ["k8s", "triage"],
  "content": {
    // exactly one of:
    "inline": "# markdown / yaml / json text …",
    "file":   "lib/skills/k8s-triage.md"   // path under the app data dir
  },
  "harnesses": ["kiro", "opencode"],   // optional target hint (default: all)
  "version": 3,
  "updated": "2026-12-07T12:00:00Z"
}
```

- `mcp` items carry their server config (command/args or http url + auth)
  inside `content` (inline JSON) so emitters can place it natively.
- `hooks` items carry `{ event, matcher, action }` in `content`.
- `harnesses` (optional): the item's target hint. Absent or empty = the
  item goes to **every** harness ("default: all"); a non-empty list = the
  item is emitted only to the harnesses it names. The filter is applied
  per target in the emitters, never inside a loadout — items stay global.

### 2.2 Loadout

```jsonc
{
  "id": "loadout.core",
  "name": "Core",
  "includes": [
    { "type": "skills" },                 // all of a type
    { "type": "agents", "tag": "ops" },   // a type filtered by tag
    { "id": "prompt.review" }             // explicit item
  ],
  "excludes": [
    { "id": "hook.noisy" }
  ],
  "default": true
}
```

**Filter semantics (locked):** an item is in a loadout iff it matches *any*
`includes` entry AND matches *no* `excludes` entry. An include entry matches
by `id` (exact), or `type` (+ optional `tag` — item must carry the tag).
Excludes always win. Empty `includes` = empty loadout (not "everything").

A project references a loadout by `{ "ref": "<loadout id>" }` — reference
only; the dead `profile` field is gone.

### 2.3 Library repo (git versioning)

The library is a created project of its own: a real git repo with its own
GitHub remote, so every change is versioned by **git commit + push** — the
old snapshots are gone.

```jsonc
// doc.library.repo — absent until the library repo is created
{
  "owner": "acme",
  "repo": "si-workbench-library",
  "baseline": "main",
  "created": "2026-12-08T12:00:00Z",
  "last_sync": { "ts": "…", "commit": "abc1234", "pushed": true, "note": null }
}
```

- Local clone lives at `library-repo/` under the app data dir; layout:
  `items/<slug>.json` + `loadouts/<slug>.json` (one file per record) +
  `README.md`. Deleted items/loadouts are pruned from the clone.
- Routes: `GET /library/repo` (status), `POST /library/repo` (create: GitHub
  repo via the stored token + local git + first commit + push),
  `POST /library/repo/sync` (manual re-sync). MCP: `library.repo.*`.
- Every item/loadout mutation triggers a sync automatically. Sync is
  best-effort and never fatal: a failed push (e.g. no git credentials) is
  recorded in `last_sync.note`, the library change itself always succeeds.
- Git conventions match the project pipeline (contracts.md §1):
  non-interactive, never destructive, no force-push.

## 3. Project

```jsonc
{
  "id": "my-repo",
  "name": "My Repo",
  "type": "code-repo",            // plugin kinds: "code-repo" | "workflow" …
  "path": "D:\\work\\my-repo",    // local folder (a git clone)
  "repo":   { "owner": "acme", "repo": "my-repo", "baseline": "main" },
  "radar":  { "crew": "crew-a", "registered": false },  // pointers only;
                                                         // connection is verified
                                                         // live against Issue Radar
  "loadout": { "ref": "loadout.core" },
  "harnesses": ["universal"],         // target harnesses (project-picked)
  "provisioning": null,               // optional: { approach, …per-approach config }
  "steps":  [
    { "id": "git-baseline",  "name": "…", "enabled": true,
      "status": "done", "last_run": "…", "note": null }
  ],
  "created": "…", "updated": "…"
}
```

- `steps.status` ∈ `needs-run | done | failed | disabled`.
- `harnesses`: the project's target harnesses — what generation emits to
  by default. Validated against the harness registry (built-ins + custom).
- `provisioning`: an **optional per-project configuration**. `null` =
  unprovisioned (the default). Otherwise `{ "approach": …, …per-approach
  config }` with approach ∈ `config-emit | aidlc | gas-city`; the approach
  may be changed at any time. Per-approach config:
  - `config-emit`: `{ "approach": "config-emit" }` — emit harness config
    files into the project folder (meta file `.si-workbench-meta.json`).
  - `aidlc`: `{ "approach": "aidlc", "source": { "kind": "git" | "path",
    … } }` — deploy the AIDLC scaffold from a **per-project** source (git
    repo or local path). Not a global default: nothing is deployed unless
    the project opts in with a source.
  - `gas-city`: `{ "approach": "gas-city", … }` — Gas City rig +
    workflow verification (`gc`/`bd`, gascity.com). **Only offered when
    the project is NOT Issue Radar-connected** (the two orchestration
    models are mutually exclusive); toolchain-off-tolerant if `gc`/`bd`
    are absent. Supersedes the old `gas-town` approach: the store
    migration renames existing records, and the legacy alias is still
    accepted and normalized on write.
- `code-repo` pipeline: `git-baseline` → `radar-onboard` → `provisioning`.
  The `provisioning` step executes the configured approach (above); a
  `null` provisioning reports an honest `needs-run` note — never a fake
  success. Disabling the step lets setup finish without provisioning.
  `GET /projects/{id}/provision` returns the configured approach + its
  live status (approach, status, note, and the meta summary when one
  exists).
- **Live verification, not stored flags:** `git-baseline` is re-checked
  against GitHub on every view, `radar-onboard` is re-checked against
  Issue Radar's registry file on every view (see contracts.md §2), and
  `provisioning` is re-checked against the project folder — hash-based
  drift detection via `.si-workbench-meta.json` (config-emit) or the
  deployed-file fingerprints (aidlc), plus the live radar gate for
  gas-city. A stored "done" can never go stale green.
- **Legacy marker:** `.si-workbench.json` in the project folder was written
  by the old radar-onboard step; nothing writes it anymore. Import
  detection still reports its presence for old projects, nothing acts on it.
- Harness presence is detected by file markers: `.kiro/`, `.claude/`,
  `CLAUDE.md`, `.opencode/`, `opencode.json`, `.codex/`, `.roo/`,
  `AGENTS.md`.

## 4. Setup pipeline status (per project)

Derived view, not stored extra: `GET /projects/{id}/state` returns
`{ chips: {repo, radar, harnesses}, steps }` with each chip
`red | amber | green`:

- `repo`: green when the project has a GitHub owner, red otherwise.
- `radar`: green when Issue Radar's registry has the project's owner/repo
  (enabled), **amber otherwise — never red** (Radar-off-tolerant: the
  workbench does not own Issue Radar, contracts.md §2).
- `harnesses`: green when any harness marker is detected, amber otherwise.

The `steps` in the same view are live-verified too (git-baseline against
GitHub, radar-onboard against Issue Radar's registry, provisioning against
the project folder + the live radar gate) — a stored status is never shown
as-is.

## 5. Generation

`generate.preview(project[, harnesses]) →` file plan:
`[ { path, emitter, content } ]`. Targets default to the project's own
`harnesses` selection; an explicit argument overrides. The `item.harnesses`
filter (§2.1) is applied per target before each emitter runs. `generate.run`
writes the files and **git-commits them into the project repo**, preview
first.

## 6. Settings

```jsonc
{
  "github": {
    "client_id": "",                // shipped default; BYO override
    "scope": "repo",
    "token_file": "github-token",   // 0600, under the app data dir
    "default_owner": ""             // fallback owner for new projects
  },
  "oauth": { "port": 8742 }         // loopback-only PKCE callback listener
  // "workflow": { "model", "infer" } appears once set in Settings
}
```

## 7. Harness registry

Generation targets are **harnesses**, resolved from a registry — never a
hardcoded list in the UI or an agent. Two kinds share one shape:

```jsonc
// GET /harnesses → [ spec, … ] (built-ins first, then custom, id-sorted)
{
  "id": "kiro",
  "name": "Kiro",
  "kind": "builtin" | "custom",
  "capabilities": {                  // per canonical item type:
    "rules":  { "support": "native" | "degraded" | "unsupported",
                "path": ".kiro/steering/<id>.md", "notes": "" },
    // prompts, skills, agents, mcp, hooks …
  },
  "config": { … }                    // custom harnesses only: file names
}
```

- **Built-ins (fixed, 9):** `universal`, `kiro`, `claude-code`,
  `opencode`, `codex`, `roo`, `cursor`, `gemini-cli`, `cline`. Their specs live in
  `backend/emitters.py` (`BUILTINS`); built-in ids may **never** be
  shadowed by a custom harness, and built-ins can't be edited or deleted
  (the routes refuse with 400).
- **Custom harnesses** live in `doc.harnesses` (store, *not* the library —
  they are workbench configuration):

  ```jsonc
  { "id": "my-tool", "name": "My Tool",
    "rules_file": "MYTOOL.md",   // default <ID>.MD (dashes → dots, upper)
    "skills_dir": ".agents/skills",  // default
    "mcp_file": "mcp.json",          // default
    "created": "…", "updated": "…" }
  ```

  A custom harness is the **universal plan shape at its own file names** —
  form entry, zero code. `capabilities` is derived from the three file
  names (rules/prompts/mcp native, skills native, agents/hooks degraded).
- **Routes:** `GET /harnesses` (registry), `POST /harnesses` (add; id
  optional, derived from name), `GET|POST|DELETE /harnesses/<id>` (custom
  only). **MCP:** `harness.*`. **Foreman:** `list_harnesses`,
  `add_harness`, `edit_harness`, `delete_harness`.
- Project `harnesses` (§3) select from this registry; create/update
  validate ids against it (fail fast, never at generation time).

## 8. Agent surfaces (MCP + Foreman)

Two agent surfaces drive **the same route table** the UI forms use —
`api.dispatch` in-process — so there is exactly one set of contracts:

- **MCP** (`backend/mcp.py`): hand-rolled JSON-RPC 2.0 over NDJSON stdio
  (stdlib-only env — no `mcp` package). Tool groups: `projects.*`
  (incl. `update`/`remove`), `setup.*`, `harness.*`, `provision.status`,
  `library.*` (items/loadouts/repo/generate). Bad arguments are tool
  errors, never a server crash.
- **Foreman** (`backend/foreman.py`): the chat tab's tool-calling loop
  over the same dispatch. Beyond the UI's capabilities it carries the
  first-class-citizen fields (`update_project` patches `harnesses` and
  `provisioning`; explicit `null` passes through — null harnesses fall
  back to universal, null provisioning un-provisions), plus
  `list_harnesses`/`add_harness`/`edit_harness`/`delete_harness`,
  `get_provision`, `list_loadouts`/`assign_loadout`, and
  `generate_preview`/`generate_run`.

The Foreman runs on local inference and never manages the inference
server (contracts.md §4).
