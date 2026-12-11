# SI Workbench

The single, project-oriented interface for Kiro Crew. Start in
[`backend/`](backend) for the data model and route table and
[`ui/index.mjs`](ui/index.mjs) for the interface.

## Layout

| Path | What |
|---|---|
| `app.json` | Kiro Crew app manifest (menu icon, UI entry, backend entry, proxy) |
| `ui/index.mjs` | two-channel shell — **Stable** (Issue Radar Project Importer wizard + a collapsible project list with multi-select deregistration + per-project overview views) and **Experimental** (opt-in: Projects · Library · Settings + harness manager + foreman); zero deps |
| `backend/main.py` | entry point: `--dev` (127.0.0.1 http) or `--gateway` (stdin/stdout, HMAC) |
| `backend/api.py` | route table + handlers (pure functions over the store) |
| `backend/projects.py` | project registry, import detection, setup pipeline, live Issue Radar verify |
| `backend/store.py` | v1 single JSON store, atomic writes, swappable interface |
| `backend/github.py` | GitHub API helpers: identity, repo ensure/state, token file |
| `backend/library.py` | 6 item types, loadouts, locked filters, seed (WS2) |
| `backend/libraryrepo.py` | the library as a created project: git repo, commit + push versioning |
| `backend/harnesses.py` | custom harness CRUD (workbench config, not library; built-in ids unshadowable) |
| `backend/emitters.py` | harness registry (built-ins + custom), per-harness emitters, plan/preview/run |
| `backend/provision.py` | optional per-project provisioning (run on demand, not a setup step): config-emit / aidlc / gas-city + live drift detection |
| `backend/radar.py` | Issue Radar: one-click register / deregister (locked, additive, live-verified) + crew create / retire + read-only discovery |
| `backend/intel.py` | project intel: bounded inventory + ecosystem detection (AIDLC / beads / Gas City) |
| `backend/foreman.py` | chat-driven operator: tool-calling loop over the route table |
| `backend/mcp.py` | Foreman MCP: hand-rolled JSON-RPC 2.0 over NDJSON stdio (WS3) |
| `backend/workflow.py` | durable DAG engine: trigger/llm/http/code/logic/human-approve (WS4) |

## Channels: Stable vs Experimental

The app opens on the **Stable** channel. Its headline feature is the
**Issue Radar Project Importer** wizard (`GET /projects/scan` +
`POST /projects/bulk-import`): point it at a parent folder, it enumerates
the subfolders, you pick the ones to import, and each selected folder is
registered in the project registry and **categorised** (by the parent
folder's name or a custom label). **Issue Radar registration and its
named crew follow the REAL GitHub repo** — the folder's git origin, or
one the import creates on opt-in — while a derived slug with no repo
behind it stays honestly **radar-pending** (never tagged on a guess;
the record's `radar.registered` flag stays false until a real
registration succeeds). Crews are named per project (a seeded rotation
over Issue Radar's name pool keyed on `owner/repo`, so a bulk import
never stands up a fleet of identically named crews, and re-runs stay
deterministic). Re-running is idempotent — an existing project is
updated in place, never duplicated.

Beneath the wizard, a collapsible **project list** shows every registered
project as a compact checkbox table — click a row (or focus it and press
Enter) to open that project's overview: a Stable-channel view of its own,
led by the **Project Setup Health Check Dashboard** — a per-step stepper
where **a green step carries no button** (if it's set up, it IS set up):
the GitHub step keeps **Fix GitHub Setup** only while the live check is
red (the owner-asked remediation — pick owner, repo name and visibility,
then create + commit + push), and an unconnected radar step keeps
**Register in Radar** — the repo's row in Issue Radar's config plus one
named crew, the importer's registration, disabled while GitHub says the
repo isn't there and refused on a definitive GitHub 404 (no disable
toggle here; the Experimental console keeps its own), and the repo & git
facts (folder, git status, baseline, origin + remotes, marker, harnesses)
injected as indented rows under the step they inform, read live from the
folder on disk. Select one or more and
hit **Deregister selected** for the polite exit: the repo's row is removed from
Issue Radar's registry, its live crews are **retired** (the record is kept
on disk, hidden from the crew list — mirroring Issue Radar's own
`DELETE /crew`), and the workbench registry record is dropped. The local
folder is never touched. Each step reports honestly — a missing owner/repo
or an absent radar row is noted, never guessed.

Owner is per row: a folder with a git origin is **reported as found** and
never touched; a folder without one gets an **owner dropdown** (settings
default owner, your GitHub login, your orgs — the same identities the
Settings owner picker offers). An opt-in box then **creates the missing
GitHub repo** (private, empty, idempotent) for the non-git folders under
the picked owner; unchecked, the import just registers what is found.

Every pre-existing feature (project registry + setup, library, foreman,
workflow, harness manager) moves to the **Experimental** channel. It is
gated behind **two** switches: the `settings.experimental` master toggle
(Settings → Experimental) **and** selecting the Experimental tab. With the
toggle off the app has no Experimental tab at all and opens straight on
Stable.

**The workbench checks its own settings.** On boot — and again after a
settings save, a GitHub authorize, or a deauthorise — it verifies the two
things the app needs to run: GitHub OAuth (a Client ID in settings **and**
an installed token; both OAuth flows refuse without one) and an LLM model
selected in Settings → AI Agent Endpoint Settings. Anything missing raises a persistent,
non-dismissible banner under the topbar — *"App not set up: …"* — naming
each gap and offering **Open Settings**; it is inserted by DOM surgery,
never a re-render, so unsaved Settings edits survive, and it disappears
the moment the checks are green. An unreachable backend is not treated as
an unconfigured app: no banner.

**Authorize saves the GitHub card first.** The device flow reads the
Client ID from the *saved* settings, so typing one and clicking
**Authorize GitHub** without pressing Save used to fail with a 400 "no
github client_id". Authorize now persists the `settings.github` section
first whenever the form holds a Client ID the store doesn't know yet (the
settings POST merges per top-level key — workflow / experimental /
oauth.port stay untouched), toasts *"Client ID saved"*, and then starts
the device flow. The implicit save is skipped while the raw JSON box is
the source of truth — there, saved settings win.

**Cards fold away** — on the Stable channel the importer card, the
import-results card, and the project list, and in the project console the
Issue Radar box: native `<details>` whose summary keeps the title and its
status chips visible when folded away; the fold state persists in
`localStorage` (`siwb-wiz-open`, `siwb-results-open`,
`siwb-stable-projects-open`, `siwb-radar-open`), like the foreman panel.
The stable project view's **Project Setup Health Check Dashboard** folds
the same way, but its fold is computed from the live step states instead —
collapsed by default when every check is green (a healthy project's
overview stays tight), open when anything needs attention. A fresh import
re-opens the results card even if it had been folded away.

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

**Projects are first-class citizens.** Global library items resolve
through each project's own loadout; each project picks its target
harnesses (built-ins + custom harnesses in a registry — the UI and agents
never hardcode them) and optionally its provisioning: `config-emit`
(emit the harness config into the project), `aidlc` (deploy a scaffold
from a per-project git/path source), or `gas-city` (guidance only, and
only while NOT Issue Radar-connected). Provisioning is an **optional
per-project configuration you run on demand** — it is not a setup-pipeline
step. `null` provisioning = unprovisioned; the approach can be changed at
any time. Everything provisioning- or setup-related is **live-verified**
(hash drift detection, live radar registry) — a stored "done" never goes
stale green.

Issue execution is NOT here: issues live in Kiro Crew with Issue Radar
watching the repos (the workbench reads Issue Radar's registry live to
verify a project's connection; its writes — repo registration, repo
removal on deregistration, and crew create/retire — are all locked and
live-verified). The Stable importer, the Experimental channel (Projects/
Library/Settings tabs, project Config sub-tab, Settings harness manager),
the MCP server, and the Foreman all drive one route table.

Remaining: real-mode PKCE token exchange (needs a GitHub OAuth App client
id in `settings.github.client_id`).
