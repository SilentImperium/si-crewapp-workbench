# SI Workbench — Canonical JSON Model (v1)

Locked as the "NOW" item of PLAN §10. Stdlib-only: everything here is plain
JSON, no exotic types. This is the shape of what lives in the single store
(`data/store.json`), behind the swappable store interface (PLAN §4).

## 1. Store document

```jsonc
{
  "version": 1,
  "settings":  { /* §7 */ },
  "projects":  { "<pid>": { /* §3 */ } },
  "beads":     { "<pid>": [ /* bead ids — factory ledger, filled by WS1 1b */ ] },
  "library":   { "items": {}, "loadouts": {}, "snapshots": [] },  // §2
  "oauth":     { /* transient PKCE pending state, cleared on completion */ }
}
```

Atomic writes only: the store is read-modify-written under one lock, written
to a temp file and `os.replace`d (PLAN §4 "the interface, not the backend, is
the design").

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

A project references a loadout by `{ "ref": "<loadout id>", "profile": "default" }`.

### 2.3 Snapshots

```jsonc
{
  "ts": "2026-12-07T12:00:00Z",
  "kind": "change" | "restore",
  "note": "optional",
  "items":    { /* full item map at that moment */ },
  "loadouts": { /* full loadout map at that moment */ }
}
```

- v1: **full snapshot on every library change** (libraries are small; the
  diff/restore UX works by comparing two full snapshots). Kept in
  `library.snapshots` (bounded to the most recent 50; older ones pruned).
- Restore = apply a snapshot's maps over the live library, then snapshot
  again with `kind: "restore"`.
- No git-pinning in v1; the `version` field on items leaves room for it.

## 3. Project

```jsonc
{
  "id": "my-repo",
  "name": "My Repo",
  "type": "code-repo",            // plugin types: "workflow" … (PLAN §2)
  "path": "D:\\work\\my-repo",    // local folder (a git clone)
  "repo":   { "owner": "acme", "repo": "my-repo", "baseline": "main" },
  "radar":  { "crew": "crew-a", "registered": true },
  "ledger": { "attached": true },
  "loadout": { "ref": "loadout.core", "profile": "default" },
  "steps":  [
    { "id": "git-baseline",  "name": "…", "enabled": true,
      "status": "done", "last_run": "…", "note": null }
  ],
  "created": "…", "updated": "…"
}
```

- `steps.status` ∈ `needs-run | done | failed | disabled`.
- v1 `code-repo` pipeline (locked): `git-baseline` → `radar-onboard` →
  `ledger-init` → `provisioning` (config-emit; executes in WS2, so its
  v1 status stays `needs-run` with a note).
- **Markers on disk:** `radar-onboard` writes `.si-workbench.json` into the
  project folder (`{ radar, crew, ts }`). Import detection reads it back.
  Harness presence is detected by file markers: `.kiro/`, `.claude/`,
  `CLAUDE.md`, `.opencode/`, `opencode.json`, `.codex/`, `.roo/`,
  `AGENTS.md`.

## 4. Bead (factory ledger — populated by WS1 1b)

```jsonc
{
  "id": "bead_<hash>",
  "project": "my-repo",
  "issue": { "owner": "acme", "repo": "my-repo", "number": 42 },
  "title": "…",
  "state": "ready" | "claimed" | "review" | "closed",
  "deps": ["bead_<hash>"],
  "claim": { "by": "crew-a", "ts": "…", "lease_expires": "…",
             "last_heartbeat": "…" } | null,
  "gate": {
    "pr":       { "number": 7, "merged": false },
    "ci":       { "status": "green" | "red" | "none" | "unverifiable",
                  "detail": "…" },
    "approval": { "by": "human", "ts": "…" } | null
  },
  "blockers": [ { "leg": "ci", "reason": "token expired" } ],
  "learnings": [ { "ts": "…", "text": "…" } ],
  "closed_ts": null
}
```

- Closes only when all three gate legs hold (PLAN §4, locked).
- CI-green cases (locked): required checks → all green; some checks →
  ≥1 success and no failures; **zero checks → pass** (Settings
  `github.no_ci_pass`, default **ON**).
- Bridge eligibility default (locked): open issues in the baseline repo
  carrying the configured label (default `bead`), not already bridged.

## 5. Setup pipeline status (per project)

Derived view, not stored extra: `GET /projects/{id}/state` returns
`{ chips: {repo, radar, ledger, harnesses: red|amber|green}, steps, frontier }`.
`frontier` is null until the ledger lands (WS1 1b).

## 6. Generation (WS2)

`generate.preview(loadout, harnesses) →` file plan:
`[ { path, emitter, item_ids, content } ]`. `generate.run` writes the files
and **git-commits them into the project repo** (PLAN §4.5, locked), preview
first.

## 7. Settings

```jsonc
{
  "github": {
    "client_id": "",            // shipped default; BYO override (locked)
    "scope": "repo",
    "token_file": "github-token",   // 0600, under the app data dir
    "no_ci_pass": true,             // locked default (a)
    "poll_minutes": 5
  },
  "ledger": { "lease_minutes": 30, "heartbeat_minutes": 5, "stale_factor": 2 },
  "bridge": { "label": "bead" },
  "oauth":  { "port": 8742 },       // loopback-only PKCE callback listener
  "gateway":{ "outbox": "outbox" }  // crew-gateway JSON stub writer (contracts.md)
}
```
