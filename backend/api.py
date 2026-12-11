"""Route table + handlers for the SI Workbench backend (v0.1, WS1 1a).

Pure functions over the store document; transport adapters (dev HTTP server,
gateway stdin/stdout) live in main.py. Stdlib only.
"""
import base64
import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

import projects
import github
import library
import libraryrepo
import emitters
import harnesses
import provision
import intel
import radar
import workflow
import foreman
import fsbrowse
import launcher
import githubpulse
from store import Store

_STORE = None
_DATA_DIR = None


def default_data_dir():
    """Host convention (matches the app family): $KIROCREW_HOME
    (default ~/.kiro/crew)/apps/si-crewapp-workbench/data. Shared by main.py
    and mcp.py so both surfaces always see the same store."""
    crew_home = os.environ.get("KIROCREW_HOME") or os.path.join(
        os.path.expanduser("~"), ".kiro", "crew")
    return os.path.join(crew_home, "apps", "si-crewapp-workbench", "data")


def init(data_dir):
    global _STORE, _DATA_DIR
    _DATA_DIR = data_dir
    os.makedirs(data_dir, exist_ok=True)
    _STORE = Store(os.path.join(data_dir, "store.json"))

    def mut(doc):
        library.seed(doc)
        # snapshots-removal migration: the library is versioned by git now
        # (libraryrepo.py) — drop the old snapshot list from existing stores.
        lib = doc.get("library")
        if isinstance(lib, dict):
            lib.pop("snapshots", None)
        # beads-removal migration: the factory ledger is gone (issue
        # execution lives in Kiro Crew / Issue Radar). Drop its remnants
        # from old stores — orphaned keys are harmless but confusing.
        doc.pop("beads", None)
        # harness-registry migration: custom harnesses live in the store
        if not isinstance(doc.get("harnesses"), dict):
            doc["harnesses"] = {}
        settings = doc.get("settings") or {}
        for key in ("ledger", "bridge", "gateway"):
            settings.pop(key, None)
        gh = settings.get("github") or {}
        for key in ("poll_minutes", "mock", "no_ci_pass"):
            gh.pop(key, None)
        for proj in (doc.get("projects") or {}).values():
            proj.pop("ledger", None)
            # provisioning-step-removal migration: the setup pipeline no
            # longer carries a provisioning step — provisioning is an
            # OPTIONAL per-project CONFIG (proj["provisioning"]) run from
            # its own card + the /provision/run route. Strip any stored
            # provisioning step from old stores (the config block below
            # is untouched). ledger-init was removed earlier; drop both.
            steps = [s for s in proj.get("steps", [])
                     if s.get("id") not in ("ledger-init", "provisioning")]
            for s in steps:
                if s.get("id") == "radar-onboard":
                    s["name"] = next(nm for sid, nm in projects.CODE_REPO_STEPS
                                     if sid == "radar-onboard")
            proj["steps"] = steps
            # gas-city migration: Gas Town is redundant — Gas City (gc/bd,
            # beads) supersedes it. Rename the approach on existing records
            # (projects._clean_provisioning also accepts the legacy alias,
            # so a project re-saved before this migration still normalizes).
            prov = proj.get("provisioning")
            if isinstance(prov, dict) and prov.get("approach") == "gas-town":
                prov["approach"] = "gas-city"
            # project-contract migration: the dead loadout profile is gone
            # and every project now carries its harness selection + the
            # optional provisioning block
            lo = proj.get("loadout")
            if isinstance(lo, dict):
                lo.pop("profile", None)
            proj["harnesses"] = projects._clean_harnesses(
                proj.get("harnesses"))
            proj.setdefault("provisioning", None)
    _STORE.save(mut)


def dispatch(method, path, body=None):
    """Return (status, payload). ``path`` may include a query string.
    Adapters (dev/host/gateway/mcp) must never crash on a stray
    exception, so anything unexpected surfaces as a 500 payload."""
    try:
        return _route(method, path, body)
    except Exception as e:  # noqa: BLE001
        return 500, {"error": "%s: %s" % (type(e).__name__, e)}


def _device_hint(err):
    """The one github device-flow error with a non-obvious fix: the app's
    Device Flow setting is off. Point at the exact settings page."""
    if err == "device_flow_disabled":
        return ("this github oauth app has Device Flow disabled — enable "
                "it at github.com/settings/applications → your app → "
                "Device Flow → check 'Enable Device Flow' → Save, then "
                "try again")
    return None


def _check_harness_ids(store, ids):
    """Every harness id a project selects must exist in the registry
    (built-ins + custom harnesses) — fail fast at create/update, never at
    generation time."""
    if not ids:
        return
    known = emitters.specs_for(store.load())
    bad = [h for h in ids if h not in known]
    if bad:
        raise ValueError("unknown harness(es): %s — see GET /harnesses "
                         "(built-ins + your custom harnesses)"
                         % ", ".join(str(b) for b in bad))


def _install_token(tok):
    """Write an access token into the token file (0600, same file the legacy
    web-flow callback writes) and clear any pending device state. Returns
    the token file path."""
    doc = _STORE.load()
    tpath = os.path.join(_DATA_DIR, doc["settings"]["github"].get(
        "token_file", "github-token"))
    fd = os.open(tpath, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(tok["access_token"])

    def mut(d):
        d.pop("oauth_device", None)
    _STORE.save(mut)
    return tpath


def _route(method, path, body=None):
    p = (path or "/").split("?")[0]
    q = (urllib.parse.parse_qs(path.split("?")[1]) if "?" in (path or "") else {})
    m = method.upper()

    if m == "GET" and p == "/health":
        return 200, {"ok": True, "version": 1, "ws": "1a"}

    # --- settings ---------------------------------------------------------
    if p == "/settings" and m == "GET":
        return 200, _STORE.load()["settings"]
    if p == "/settings" and m in ("POST", "PUT"):
        def mut(doc):
            for k, v in (body or {}).items():
                if isinstance(v, dict) and \
                        isinstance(doc["settings"].get(k), dict):
                    doc["settings"][k].update(v)
                else:
                    doc["settings"][k] = v
        _STORE.save(mut)
        return 200, _STORE.load()["settings"]

    # --- github identity discovery (read-only; needs a token) ----------------
    if p == "/github/identity" and m == "GET":
        try:
            return 200, github.identity(_STORE)
        except ValueError as e:
            return 400, {"error": str(e)}
        except RuntimeError as e:
            return 502, {"error": str(e)}

    # --- github repo discovery for the clone importer (read-only) ------------
    # GET /github/repos?q=<filter> -> the repos the token can see, each
    # flagged `registered` when owner/repo is already a workbench project.
    if p == "/github/repos" and m == "GET":
        try:
            return 200, {"repos": github.list_repos(
                _STORE, (q.get("q") or [""])[0])}
        except ValueError as e:
            return 400, {"error": str(e)}
        except RuntimeError as e:
            return 502, {"error": str(e)}

    # --- github token file: status + manual install ---------------------------
    # The token lives in a FILE under the app data dir (the device flow
    # writes it there). The file's NAME is an internal detail (settings
    # github.token_file, default "github-token") — the UI no longer asks
    # the user about it. These routes never read or return the token.
    def _token_file_name(doc):
        tf = ((doc.get("settings", {}).get("github", {}) or {})
              .get("token_file") or "").strip() or "github-token"
        if os.sep in tf or (os.altsep and os.altsep in tf) \
                or os.path.isabs(tf) or ":" in tf[:2]:
            raise ValueError("token_file must be a plain filename "
                             "(e.g. github-token) — it names the file the "
                             "token is stored under; it is not the token. "
                             "Install the token via Authorize (device "
                             "flow) in Settings → GitHub.")
        return tf

    if p == "/github/token" and m == "GET":
        try:
            tf = _token_file_name(_STORE.load())
        except ValueError as e:
            return 400, {"error": str(e)}
        path = os.path.join(_DATA_DIR, tf)
        present = os.path.exists(path)
        return 200, {"present": present, "token_file": tf, "path": path,
                     "bytes": os.path.getsize(path) if present else 0}
    if p == "/github/token" and m == "DELETE":
        # Deauthorise: remove the token file. Refuses path traversal by the
        # same rules as the install route, and only deletes a file that
        # really exists inside the data dir.
        try:
            tf = _token_file_name(_STORE.load())
        except ValueError as e:
            return 400, {"error": str(e)}
        path = os.path.join(_DATA_DIR, tf)
        if not os.path.exists(path):
            return 404, {"error": "no token to remove — run Authorize first"}
        try:
            os.remove(path)
        except OSError as e:
            return 500, {"error": "could not remove the token file: %s" % e}
        return 200, {"removed": True, "path": path}
    if p == "/github/token" and m == "POST":
        tok = ((body or {}).get("token") or "").strip()
        if not tok:
            return 400, {"error": "token required — the UI installs tokens "
                                  "via Authorize (device flow); this route "
                                  "is for pasting one manually"}
        try:
            tf = _token_file_name(_STORE.load())
        except ValueError as e:
            return 400, {"error": str(e)}
        path = os.path.join(_DATA_DIR, tf)
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(tok)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass  # Windows has no meaningful chmod; the data dir is private
            return 200, {"ok": True, "path": path}
        except OSError as e:
            return 500, {"error": "could not write the token file: %s" % e}

    # --- provider models (read-only /v1/models passthrough) -----------------
    if p == "/models" and m == "GET":
        try:
            return 200, workflow.list_models(_STORE)
        except RuntimeError as e:
            return 502, {"error": str(e)}

    # --- foreman chat (tool-calling loop over this route table) -------------
    if p == "/chat" and m == "GET":
        return 200, foreman.get_messages(_STORE)
    if p == "/chat" and m == "POST":
        try:
            return 200, foreman.handle(_STORE, body or {}, dispatch)
        except ValueError as e:
            return 400, {"error": str(e)}
        except RuntimeError as e:
            return 502, {"error": str(e)}
    if p == "/chat/clear" and m == "POST":
        return 200, foreman.clear(_STORE)

    # --- projects ---------------------------------------------------------
    if p == "/projects" and m == "GET":
        ps = list(_STORE.load()["projects"].values())
        # live per-row status (GitHub / Issue Radar / crew) attached to
        # each record — the Stable list must never judge on stale stored
        # step flags (the importer registers directly, never marking them)
        for proj in ps:
            proj["live"] = projects.live_status(_STORE, proj)
        return 200, ps
    if p == "/projects" and m == "POST":
        try:
            _check_harness_ids(_STORE, (body or {}).get("harnesses"))
            return 201, projects.create_project(_STORE, body or {})
        except ValueError as e:
            return 400, {"error": str(e)}
    if p == "/projects/import" and m == "POST":
        fpath = (body or {}).get("path", "")
        if not fpath:
            return 400, {"error": "path required"}
        try:
            return 201, projects.import_project(_STORE, fpath)
        except ValueError as e:
            return 400, {"error": str(e)}
    # --- the stable Issue Radar project importer (wizard) --------------------
    # GET /projects/scan?path=<folder>  -> enumerate import candidates
    # POST /projects/bulk-import        -> register selected folders with a
    #   shared category, auto-Issue-Radar + crew each. Placed before the
    #   generic /projects/<pid> matcher so these literals never get eaten.
    if p == "/projects/scan" and m in ("GET", "POST"):
        fpath = ((body or {}).get("path")
                 or (q.get("path") or [""])[0] or "").strip()
        if not fpath:
            return 400, {"error": "path required"}
        try:
            return 200, projects.scan_folder(_STORE, fpath)
        except ValueError as e:
            return 400, {"error": str(e)}
    if p == "/projects/bulk-import" and m == "POST":
        try:
            return 200, projects.bulk_import(_STORE, _DATA_DIR, body or {})
        except ValueError as e:
            return 400, {"error": str(e)}
    if p == "/projects/clone-import" and m == "POST":
        try:
            return 200, projects.clone_import(_STORE, _DATA_DIR, body or {})
        except ValueError as e:
            return 400, {"error": str(e)}
    if p.startswith("/projects/") and p.endswith("/state"):
        pid = p[len("/projects/"):-len("/state")]
        proj = _STORE.load()["projects"].get(pid)
        if not proj:
            return 404, {"error": "no such project: %s" % pid}
        st = projects.project_state(proj)
        projects.verify_git_baseline_step(st["steps"], _STORE, proj)
        projects.verify_radar_step(st["steps"], proj)
        return 200, st
    if p.startswith("/projects/") and p.endswith("/setup"):
        pid = p[len("/projects/"):-len("/setup")]
        proj = _STORE.load()["projects"].get(pid)
        if not proj:
            return 404, {"error": "no such project: %s" % pid}
        out = [dict(s) for s in proj["steps"]]
        projects.verify_git_baseline_step(out, _STORE, proj)
        projects.verify_radar_step(out, proj)
        return 200, out
    if p.startswith("/projects/") and p.endswith("/setup/run") and m == "POST":
        pid = p[len("/projects/"):-len("/setup/run")]
        step = (body or {}).get("step")
        # the git-baseline remediation asks the repo's visibility (the UI
        # panel offers it); anything off the menu is a 400, never a
        # silently-forgotten choice
        vis = (body or {}).get("visibility")
        if vis is not None and vis not in github.VISIBILITIES:
            return 400, {"error": "unknown visibility %r (allowed: %s)"
                             % (vis, ", ".join(github.VISIBILITIES))}
        try:
            return 200, projects.run_step(
                _STORE, pid, step,
                visibility=vis if vis is not None else "private")
        except ValueError as e:
            return 404, {"error": str(e)}
    if p.startswith("/projects/") and p.endswith("/setup/enable") and m == "POST":
        pid = p[len("/projects/"):-len("/setup/enable")]
        b = body or {}

        def mut(doc):
            proj = doc["projects"].get(pid)
            if not proj:
                raise ValueError("no such project: %s" % pid)
            sid = b.get("step")
            want = b.get("enabled")  # None → toggle
            out = []
            for s in proj["steps"]:
                if sid and s["id"] != sid:
                    continue
                s["enabled"] = (not s["enabled"]) if want is None else bool(want)
                out.append(s)
            proj["updated"] = time.strftime(
                "%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            return out
        try:
            return 200, _STORE.save(mut)
        except ValueError as e:
            return 404, {"error": str(e)}
    if p.startswith("/projects/") and p.endswith("/provision") and m == "GET":
        # the provisioning detail view: configured approach + live status
        pid = p[len("/projects/"):-len("/provision")]
        proj = _STORE.load()["projects"].get(pid)
        if not proj:
            return 404, {"error": "no such project: %s" % pid}
        repo = proj.get("repo") or {}
        connected = (projects._radar_check(repo.get("owner"),
                                           repo.get("repo"))[0] == "done")
        return 200, provision.status_detail(_STORE.load(), proj, _DATA_DIR,
                                            connected)
    if p.startswith("/projects/") and p.endswith("/provision/run") and m == "POST":
        # provisioning is NOT a setup step anymore — it is an optional
        # per-project config, and this dedicated route runs it. Same
        # contract the old pipeline step had: null config = honest
        # unprovisioned note; gas-city gated on the LIVE radar check;
        # otherwise provision.run inside the store mutate (doc-based).
        pid = p[len("/projects/"):-len("/provision/run")]

        def mut(doc):
            proj = doc["projects"].get(pid)
            if not proj:
                raise ValueError("no such project: %s" % pid)
            prov = proj.get("provisioning")
            if not prov:
                return {"status": "needs-run",
                        "note": provision.unconfigured_note()}
            if prov.get("approach") == "gas-city":
                repo = proj.get("repo") or {}
                connected = (projects._radar_check(repo.get("owner"),
                                                   repo.get("repo"))[0]
                             == "done")
                st, note = provision.check_gas_city(connected)
            else:
                st, note = provision.run(doc, proj, _DATA_DIR)
            proj["updated"] = time.strftime(
                "%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            return {"status": st, "note": note}
        try:
            return 200, _STORE.save(mut)
        except ValueError as e:
            return 404, {"error": str(e)}
    if p.startswith("/projects/") and p.endswith("/radar/register") and m == "POST":
        # the one-click "hey it's in issue radar now AND a crew will work
        # it": a locked, additive read-modify-write of Issue Radar's
        # config.json under its own config lock (radar.register), then ONE
        # crew record under the repo's crew store (radar.ensure_crew,
        # mirroring Issue Radar's create_crew). The repo row connects it;
        # the crew is what makes Issue Radar pick up issues for it. The
        # workbench store lock is NOT held across either write (network +
        # radar locks); only the resulting flag updates ride in the store.
        pid = p[len("/projects/"):-len("/radar/register")]
        doc = _STORE.load()
        proj = doc["projects"].get(pid)
        if not proj:
            return 404, {"error": "no such project: %s" % pid}
        repo = proj.get("repo") or {}
        owner, name = repo.get("owner"), repo.get("repo")
        # the importer's honesty rule, one-click edition: Issue Radar
        # only ever watches a REAL repo. A definitive GitHub 404
        # (trustworthy WITH a token) refuses right here — registering a
        # repo that does not exist is exactly the phantom row 0.7.12
        # took out of the importer. "unknown" (no token / API down) is
        # NOT a refusal: the dashboard only offers the click while the
        # git step's live check says the repo exists, and register's
        # own permissions note reports the lookup state. A missing
        # owner/repo skips the guard — radar.register below refuses
        # that with its own clean error.
        if owner and name:
            state, why = github.github_repo_state(doc, owner, name)
            if state == "missing":
                return 400, {"error": "%s/%s does not exist on GitHub (%s) "
                                      "— create it first (Fix GitHub "
                                      "Setup); Issue Radar only watches "
                                      "real repos"
                             % (owner, name, why)}
        try:
            out = radar.register(doc, owner, name)
        except ValueError as e:
            return 400, {"error": str(e)}
        # stand up a crew for the repo so Issue Radar picks up issues for
        # it. A crew failure is reported, not fatal: the repo is connected.
        preferred = ((proj.get("radar") or {}).get("crew") or "").strip()
        crew, crew_error = None, None
        try:
            crew = radar.ensure_crew(owner, name, preferred)
        except ValueError as e:
            crew_error = str(e)
        crew_name = (crew or {}).get("name") or None

        def mut(d):
            p2 = d["projects"].get(pid)
            if p2:
                r = p2.setdefault("radar", {})
                r["registered"] = True
                if crew_name:
                    r["crew"] = crew_name
                p2["updated"] = time.strftime(
                    "%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        _STORE.save(mut)
        out["crew"] = crew
        out["crew_error"] = crew_error
        return 200, out
    if p.startswith("/projects/") and p.endswith("/console") and m == "GET":
        # the one-page project console: everything the console shows, in
        # one fetch — project record, live-verified pipeline state, git +
        # harness facts, bounded intel scan, Issue Radar registry/crews,
        # and the provisioning detail. Read-only end to end.
        pid = p[len("/projects/"):-len("/console")]
        doc = _STORE.load()
        proj = doc["projects"].get(pid)
        if not proj:
            return 404, {"error": "no such project: %s" % pid}
        repo = proj.get("repo") or {}
        owner, name = repo.get("owner"), repo.get("repo")
        st = projects.project_state(proj)
        projects.verify_git_baseline_step(st["steps"], _STORE, proj)
        projects.verify_radar_step(st["steps"], proj)
        path = (proj.get("path") or "").strip()
        rows = radar.connected_rows()
        entry = projects._radar_entry(rows, owner, name)
        status, note = projects._radar_check(owner, name)
        connected = status == "done"
        return 200, {
            "project": proj,
            "state": st,
            "detect": projects.detect(path) if path else None,
            "intel": intel.scan(path) if path else None,
            "radar": {
                "config_path": radar.config_path(),
                "config_exists": os.path.exists(radar.config_path()),
                "registry_present": bool(rows),
                "connected": connected,
                "status": status,
                "note": note,
                "entry": entry,
                "crews": radar.list_crews(owner, name),
                "retired_crews": radar.retired_crew_count(owner, name),
            },
            "provision": provision.status_detail(doc, proj, _DATA_DIR,
                                                 connected),
        }

    # --- project view operations: guarded quick-open -------------------------
    # POST /projects/<pid>/open {action: explorer|terminal|harness,
    # harness?} — fixed command shapes (launcher.plan) against the
    # project's OWN folder on disk. Nothing else is ever spawned, and
    # the token-free paths mean no credential can leak through here.
    if p.startswith("/projects/") and p.endswith("/open") and m == "POST":
        pid = p[len("/projects/"):-len("/open")]
        doc = _STORE.load()
        proj = doc["projects"].get(pid)
        if not proj:
            return 404, {"error": "no such project: %s" % pid}
        action = (body or {}).get("action")
        path = (proj.get("path") or "").strip()
        if not path:
            return 400, {"error": "no folder set on the record — add "
                                  "one in Update record first"}
        if not os.path.isdir(path):
            return 400, {"error": "folder is not on disk: %s" % path}
        try:
            candidates = launcher.plan(
                path, action, doc, (body or {}).get("harness"))
        except ValueError as e:
            return 400, {"error": str(e)}
        try:
            cmd = launcher.run(candidates, cwd=path)
        except OSError as e:
            return 500, {"error": "launch failed: %s" % e}
        return 200, {"launched": action, "command": cmd, "cwd": path}

    # GET /launch/targets — the harnesses the quick-open row may offer
    # (built-ins with a known CLI + custom harnesses with a command).
    if p == "/launch/targets" and m == "GET":
        return 200, {"harnesses": launcher.launch_targets(_STORE.load())}

    # --- GitHub pulse: the project's status on GitHub (read-only) ------------
    # GET /projects/<pid>/github[?refresh=1] — counts, repo facts, the
    # 30-day inflow pulse, milestones as roadmap, newest issues/PRs.
    # githubpulse.fetch caches per repo for five minutes; refresh=1
    # forces. The record gate and the token live here; the module only
    # ever GETs, and the token never rides in the payload.
    if p.startswith("/projects/") and p.endswith("/github") and m == "GET":
        pid = p[len("/projects/"):-len("/github")]
        doc = _STORE.load()
        proj = doc["projects"].get(pid)
        if not proj:
            return 404, {"error": "no such project: %s" % pid}
        repo = proj.get("repo") or {}
        owner = (repo.get("owner") or "").strip()
        name = (repo.get("repo") or "").strip()
        if not owner or not name:
            return 400, {"error": "no owner/repo on the record — add one "
                                  "in Update record first"}
        try:
            return 200, githubpulse.fetch(
                doc, owner, name,
                refresh=(q.get("refresh") or [""])[0] == "1")
        except ValueError as e:
            return 400, {"error": str(e)}
        except RuntimeError as e:
            return 502, {"error": str(e)}

    # --- bounded file browsing (read-only) ------------------------------------
    # GET /projects/<pid>/tree?sub=<rel>  — one directory listing
    # GET /projects/<pid>/file?sub=<rel>  — one size-capped text preview
    # fsbrowse enforces containment; the routes only add the record gate.
    if p.startswith("/projects/") and p.endswith("/tree") and m == "GET":
        pid = p[len("/projects/"):-len("/tree")]
        doc = _STORE.load()
        proj = doc["projects"].get(pid)
        if not proj:
            return 404, {"error": "no such project: %s" % pid}
        path = (proj.get("path") or "").strip()
        if not path or not os.path.isdir(path):
            return 400, {"error": "project folder is not set or not "
                                  "on disk — set it in Update record"}
        try:
            return 200, fsbrowse.list_dir(path, (q.get("sub") or [""])[0])
        except ValueError as e:
            return 400, {"error": str(e)}
    if p.startswith("/projects/") and p.endswith("/file") and m == "GET":
        pid = p[len("/projects/"):-len("/file")]
        doc = _STORE.load()
        proj = doc["projects"].get(pid)
        if not proj:
            return 404, {"error": "no such project: %s" % pid}
        path = (proj.get("path") or "").strip()
        if not path or not os.path.isdir(path):
            return 400, {"error": "project folder is not set or not "
                                  "on disk — set it in Update record"}
        try:
            return 200, fsbrowse.read_text(path, (q.get("sub") or [""])[0])
        except ValueError as e:
            return 400, {"error": str(e)}

    if p.startswith("/projects/") and p.endswith("/update") and m == "POST":
        pid = p[len("/projects/"):-len("/update")]
        try:
            _check_harness_ids(_STORE, (body or {}).get("harnesses"))
            return 200, projects.update_project(_STORE, pid, body or {})
        except KeyError:
            return 404, {"error": "no such project: %s" % pid}
        except ValueError as e:
            return 400, {"error": str(e)}
    if p.startswith("/projects/") and p.endswith("/remove") and m == "POST":
        pid = p[len("/projects/"):-len("/remove")]
        delete_files = bool((body or {}).get("delete_files"))
        proj = _STORE.load()["projects"].get(pid)
        if not proj:
            return 404, {"error": "no such project: %s" % pid}
        if delete_files and proj.get("path"):
            # never let a remove take the workbench's own data dir with it
            if os.path.abspath(proj["path"]) == os.path.abspath(_DATA_DIR):
                return 400, {"error": "that folder is the workbench data "
                                      "directory — remove the project "
                                      "without deleting files"}
        try:
            return 200, projects.remove_project(_STORE, pid, delete_files)
        except KeyError:
            return 404, {"error": "no such project: %s" % pid}
        except ValueError as e:
            return 400, {"error": str(e)}
    if p.startswith("/projects/") and p.endswith("/deregister") and m == "POST":
        # Deregister: take a project OUT of circulation for good. Three
        # things happen, each reported honestly:
        #   1. the repo row is removed from Issue Radar's registry
        #      (radar.unregister — only the matching row);
        #   2. the repo's live crews are RETIRED (radar.retire_crews —
        #      retired_at set, record kept on disk, mirroring Issue
        #      Radar's own DELETE /crew);
        #   3. the workbench registry record is dropped (the local folder
        #      is NEVER touched).
        # The radar writes run OUTSIDE the store lock (radar's own locks;
        # the store lock is not reentrant), then the store record goes.
        pid = p[len("/projects/"):-len("/deregister")]
        proj = _STORE.load()["projects"].get(pid)
        if not proj:
            return 404, {"error": "no such project: %s" % pid}
        repo = proj.get("repo") or {}
        owner, name = repo.get("owner"), repo.get("repo")
        out = {"project": pid, "name": proj.get("name"), "radar": None,
               "crews": None, "removed": None, "notes": []}
        if owner and name:
            try:
                out["radar"] = radar.unregister(owner, name)
            except ValueError as e:
                out["notes"].append("Issue Radar: " + str(e))
            try:
                out["crews"] = radar.retire_crews(owner, name)
            except ValueError as e:
                out["notes"].append("crews: " + str(e))
        else:
            out["notes"].append("no owner/repo on the record — nothing to "
                                "remove from Issue Radar")
        try:
            out["removed"] = projects.remove_project(_STORE, pid, False)
        except KeyError:
            return 404, {"error": "no such project: %s" % pid}
        except ValueError as e:
            out["notes"].append("registry: " + str(e))
        return 200, out
    if p.startswith("/projects/"):
        pid = p[len("/projects/"):]
        proj = _STORE.load()["projects"].get(pid)
        if not proj:
            return 404, {"error": "no such project: %s" % pid}
        if m == "GET":
            return 200, proj

    # --- OAuth (PKCE, OAuth App) ------------------------------------------
    if p == "/oauth/authorize" and m == "POST":
        settings = _STORE.load()["settings"]["github"]
        client_id = settings.get("client_id") or ""
        if not client_id:
            return 400, {"error": "no github client_id "
                                  "(Settings → github.client_id)"}
        port = int((body or {}).get("port")
                   or _STORE.load()["settings"].get("oauth", {}).get("port", 8742))
        # refuse up front if this instance cannot receive the callback —
        # sending the user to GitHub for a callback that can never land
        # (or that lands on the wrong instance) is a worse failure
        lis = _STORE.load().get("oauth_listener") or {}
        if lis and not lis.get("ok"):
            return 400, {"error": lis.get("error") or
                         "the oauth callback listener is not running — "
                         "restart this app"}
        if lis and lis.get("port") != port:
            return 400, {"error":
                         "the callback listener is bound to port %s, but "
                         "this authorize would redirect to %s — restart "
                         "this app after changing the port"
                         % (lis.get("port"), port)}
        verifier = base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("=")
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        st = os.urandom(8).hex()

        def mut(doc):
            doc["oauth"] = {"verifier": verifier, "state": st,
                            "port": port, "ts": time.time()}
        _STORE.save(mut)
        url = ("https://github.com/login/oauth/authorize"
               "?client_id=%s&scope=repo&response_type=code"
               "&redirect_uri=%s"
               "&state=%s&code_challenge=%s&code_challenge_method=S256"
               % (client_id,
                  urllib.parse.quote("http://127.0.0.1:%d/oauth/callback"
                                     % port, safe=""),
                  st, challenge))
        return 200, {"url": url,
                    "callback": "http://127.0.0.1:%d/oauth/callback" % port}
    if p == "/oauth/callback" and m == "GET":
        code = q.get("code", [""])[0]
        st = q.get("state", [""])[0]
        doc = _STORE.load()
        pend = doc.get("oauth") or {}
        lis = doc.get("oauth_listener") or {}
        if not code:
            return 400, {"error":
                         "callback arrived without a 'code' — GitHub did "
                         "not issue one for this authorize request. "
                         "Nothing was stored."}
        if not pend.get("state"):
            want = lis.get("port") or \
                doc["settings"].get("oauth", {}).get("port", 8742)
            return 400, {"error":
                         "no authorize request is pending on this backend — "
                         "this callback reached a workbench instance that "
                         "never started it (its callback port is %s; if "
                         "two instances are running, only one can hold "
                         "it). Restart the instance you authorized from "
                         "and click Authorize again." % want}
        if st != pend.get("state"):
            return 400, {"error":
                         "state mismatch — this callback belongs to a "
                         "different authorize attempt than this backend is "
                         "waiting for. Usually this means the callback "
                         "port is held by a different workbench instance. "
                         "Close the other instance, restart this app, and "
                         "click Authorize again."}
        if not pend.get("verifier"):
            return 400, {"error": "pending oauth has no verifier; re-authorize"}
        token_url_data = json.dumps({
            "client_id": doc["settings"]["github"]["client_id"],
            "code": code,
            "code_verifier": pend["verifier"],
            "redirect_uri": "http://127.0.0.1:%s/oauth/callback" % pend["port"],
        }).encode()
        try:
            with urllib.request.urlopen(
                    urllib.request.Request(
                        "https://github.com/login/oauth/access_token",
                        data=token_url_data,
                        headers={"Accept": "application/json",
                                 "Content-Type": "application/json"}),
                    timeout=30) as r:
                tok = json.loads(r.read())
        except Exception as e:  # noqa: BLE001 — surface as a leg blocker
            return 502, {"error": "token exchange failed: %s" % e}
        if "access_token" not in tok:
            return 502, {"error": tok.get("error", "token exchange failed")}
        tpath = os.path.join(_DATA_DIR,
                            doc["settings"]["github"].get("token_file",
                                                         "github-token"))
        fd = os.open(tpath, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(tok["access_token"])

        def mut(d):
            d.pop("oauth", None)
        _STORE.save(mut)
        return 200, {"ok": True, "token_file": tpath}

    # --- github device flow (the UI's authorize path) ------------------------
    # GitHub's web flow requires the OAuth App's client_secret on the token
    # exchange (PKCE does not replace it — GitHub does not distinguish public
    # from confidential clients), which a local desktop app should never hold.
    # The device flow needs only the client_id and is GitHub's documented flow
    # for desktop apps. The /oauth/authorize + /oauth/callback routes above
    # are the legacy web flow, kept for compatibility; the UI uses these.

    if p == "/oauth/device" and m == "POST":
        settings = _STORE.load()["settings"]["github"]
        client_id = settings.get("client_id") or ""
        if not client_id:
            return 400, {"error": "no github client_id "
                                  "(Settings → github.client_id)"}
        data = urllib.parse.urlencode(
            {"client_id": client_id,
             "scope": settings.get("scope") or "repo"}).encode()
        try:
            with urllib.request.urlopen(
                    urllib.request.Request(
                        "https://github.com/login/device/code",
                        data=data,
                        headers={"Accept": "application/json",
                                 "Content-Type":
                                 "application/x-www-form-urlencoded"}),
                    timeout=30) as r:
                dev = json.loads(r.read())
        except urllib.error.HTTPError as e:
            body = None
            try:
                body = json.loads(e.read())
            except Exception:  # noqa: BLE001 — body may not be json
                pass
            err = (body or {}).get("error", "") if isinstance(body, dict) else ""
            hint = _device_hint(err)
            if hint:
                return 400, {"error": hint}
            msg = ""
            if isinstance(body, dict):
                msg = body.get("error_description") or err
            if not msg:
                msg = "HTTP %s" % e.code
            return 502, {"error": "github device/code request failed: %s" % msg}
        except Exception as e:  # noqa: BLE001 — network trouble is a 502
            return 502, {"error": "github device/code request failed: %s" % e}
        if not dev.get("device_code") or not dev.get("user_code"):
            err = dev.get("error", "")
            hint = _device_hint(err)
            if hint:
                return 400, {"error": hint}
            return 502, {"error": dev.get("error_description") or err
                         or "unexpected github device/code response"}
        interval = int(dev.get("interval") or 5)
        expires_in = int(dev.get("expires_in") or 900)

        def mut(doc):
            doc["oauth_device"] = {
                "device_code": dev["device_code"],
                "user_code": dev.get("user_code"),
                "verification_uri":
                    dev.get("verification_uri") or "https://github.com/login/device",
                "verification_uri_complete":
                    dev.get("verification_uri_complete") or "",
                "interval": interval,
                "expires_at": time.time() + expires_in,
                "ts": time.time(),
            }
        _STORE.save(mut)
        return 200, {"verification_uri":
                     dev.get("verification_uri") or "https://github.com/login/device",
                     "verification_uri_complete":
                     dev.get("verification_uri_complete") or "",
                     "user_code": dev.get("user_code"),
                     "interval": interval, "expires_in": expires_in}

    if p == "/oauth/device-open" and m == "POST":
        # Hand the device-activation URL to the OS so the user's DEFAULT
        # browser opens it. The KiroCrew webview blocks window.open, and a
        # desktop app should not fight that — the backend runs on the same
        # machine and can open the page directly. Only the github device
        # page is accepted: this route must never become a generic
        # "open any URL" primitive.
        url = ((body or {}).get("url") or "").strip()
        if not url.startswith("https://github.com/login/device"):
            return 400, {"error": "only https://github.com/login/device "
                                  "urls can be opened"}
        try:
            opened = bool(webbrowser.open(url))
        except Exception:  # noqa: BLE001 — no browser, odd default etc.
            opened = False
        return 200, {"opened": opened, "url": url}

    if p == "/oauth/device-poll" and m == "POST":
        doc = _STORE.load()
        pend = doc.get("oauth_device") or {}
        if not pend.get("device_code"):
            return 400, {"error": "no device authorization is pending — "
                                  "click Authorize GitHub to start one"}
        if time.time() > float(pend.get("expires_at") or 0):
            def mut(d):
                d.pop("oauth_device", None)
            _STORE.save(mut)
            return 400, {"error": "the device code expired (github device "
                                   "codes last 15 minutes) — click Authorize "
                                   "GitHub to start over"}
        data = urllib.parse.urlencode({
            "client_id": doc["settings"]["github"].get("client_id") or "",
            "device_code": pend["device_code"],
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
        }).encode()
        try:
            with urllib.request.urlopen(
                    urllib.request.Request(
                        "https://github.com/login/oauth/access_token",
                        data=data,
                        headers={"Accept": "application/json",
                                 "Content-Type":
                                 "application/x-www-form-urlencoded"}),
                    timeout=30) as r:
                tok = json.loads(r.read())
        except urllib.error.HTTPError as e:
            # github answers poll errors (authorization_pending, slow_down,
            # expired_token, access_denied, ...) with HTTP 400 + a json body
            # — that is the normal shape of "not done yet", not a failure
            body = None
            try:
                body = json.loads(e.read())
            except Exception:  # noqa: BLE001 — body may not be json
                pass
            if not isinstance(body, dict):
                return 502, {"error": "token poll failed: HTTP %s" % e.code}
            tok = body
        except Exception as e:  # noqa: BLE001 — network trouble is a 502
            return 502, {"error": "token poll failed: %s" % e}
        if tok.get("access_token"):
            tpath = _install_token(tok)
            return 200, {"ok": True, "token_file": tpath}
        err = tok.get("error") or ""
        if err == "authorization_pending":
            return 200, {"pending": True}
        if err == "slow_down":
            interval = int(pend.get("interval") or 5) + 5
            def mut(d):
                dev = d.get("oauth_device")
                if dev:
                    dev["interval"] = interval
            _STORE.save(mut)
            return 200, {"pending": True, "interval": interval}
        hint = _device_hint(err)
        if hint:
            # keep the pending device code: once device flow is enabled the
            # same code can still complete (until it expires)
            return 400, {"error": hint}
        if err in ("expired_token", "access_denied"):
            def mut(d):
                d.pop("oauth_device", None)
            _STORE.save(mut)
            return 400, {"error":
                         ("github says the device code expired — click "
                          "Authorize GitHub to start over"
                          if err == "expired_token" else
                          "you declined the authorization on github — "
                          "nothing was stored. Click Authorize GitHub to "
                          "try again.")}
        return 502, {"error": tok.get("error_description") or err
                     or "token poll failed (unexpected github response)"}

    # --- library (WS2) --------------------------------------------------------
    # Every library change is versioned by git: libraryrepo.sync commits +
    # pushes into the library's own repo (a no-op until it's created). It
    # never raises, so a git problem can't break the mutation itself.
    if p == "/library/items" and m == "GET":
        return 200, library.list_items(_STORE,
                                       q.get("type", [""])[0] or None,
                                       q.get("tag", [""])[0] or None)
    if p == "/library/items" and m == "POST":
        try:
            rec = library.add_item(_STORE, body or {})
        except (ValueError, KeyError) as e:
            return 400, {"error": str(e)}
        libraryrepo.sync(_STORE, _DATA_DIR, "add %s" % rec.get("id"))
        return 201, rec
    if p.startswith("/library/items/") and p.endswith("/edit") and m == "POST":
        iid = p[len("/library/items/"):-len("/edit")]
        try:
            rec = library.edit_item(_STORE, iid, body or {})
        except (ValueError, KeyError) as e:
            return 400, {"error": str(e)}
        libraryrepo.sync(_STORE, _DATA_DIR, "edit %s" % iid)
        return 200, rec
    if p.startswith("/library/items/"):
        iid = p[len("/library/items/"):]
        doc = _STORE.load()
        if iid not in doc["library"]["items"]:
            return 404, {"error": "no such item: %s" % iid}
        if m == "GET":
            return 200, doc["library"]["items"][iid]
        if m == "DELETE":
            try:
                out = library.delete_item(_STORE, iid)
            except (ValueError, KeyError) as e:
                return 400, {"error": str(e)}
            libraryrepo.sync(_STORE, _DATA_DIR, "delete %s" % iid)
            return 200, out

    # --- library repo: the library as a created project (git-backed) ----------
    if p == "/library/repo" and m == "GET":
        return 200, libraryrepo.status(_STORE, _DATA_DIR)
    if p == "/library/repo" and m == "POST":
        b = body or {}
        try:
            return 200, libraryrepo.ensure(
                _STORE, _DATA_DIR, b.get("owner"), b.get("repo"))
        except ValueError as e:
            return 400, {"error": str(e)}
    if p == "/library/repo/sync" and m == "POST":
        try:
            return 200, libraryrepo.sync(
                _STORE, _DATA_DIR, (body or {}).get("note") or "manual sync")
        except ValueError as e:
            return 400, {"error": str(e)}

    if p == "/loadouts" and m == "GET":
        doc = _STORE.load()
        out = []
        for lo in doc["library"]["loadouts"].values():
            lo = dict(lo)
            lo["items"] = [i["id"] for i in
                           library.resolve_loadout(doc, lo)]
            out.append(lo)
        return 200, out
    if p == "/loadouts" and m == "POST":
        try:
            rec = library.create_loadout(_STORE, body or {})
        except (ValueError, KeyError) as e:
            return 400, {"error": str(e)}
        libraryrepo.sync(_STORE, _DATA_DIR, "create loadout %s" % rec.get("id"))
        return 201, rec
    if p.startswith("/loadouts/"):
        lid = p[len("/loadouts/"):]
        doc = _STORE.load()
        if lid.endswith("/assign") and m == "POST":
            lid = lid[:-len("/assign")]
            lo = doc["library"]["loadouts"].get(lid)
            if not lo:
                return 404, {"error": "no such loadout: %s" % lid}
            try:
                return 200, library.assign_loadout(
                    _STORE, (body or {}).get("project"), lid)
            except (ValueError, KeyError) as e:
                return 400, {"error": str(e)}
        lo = doc["library"]["loadouts"].get(lid)
        if not lo:
            return 404, {"error": "no such loadout: %s" % lid}
        if m == "GET":
            out = dict(lo)
            out["items"] = [i["id"] for i in library.resolve_loadout(doc, lo)]
            return 200, out
        if m == "POST":
            try:
                lo = library.update_loadout(_STORE, lid, body or {})
            except (ValueError, KeyError) as e:
                return 400, {"error": str(e)}
            libraryrepo.sync(_STORE, _DATA_DIR, "update loadout %s" % lid)
            return 200, lo

    # --- harness registry: built-ins + custom harnesses ----------------------
    # Custom harnesses use the universal plan shape at their own file names
    # (form entry, zero code). They live in the store, not the library.
    if p == "/harnesses" and m == "GET":
        return 200, emitters.list_harnesses(_STORE.load())
    if p == "/harnesses" and m == "POST":
        try:
            rec = harnesses.add_harness(_STORE, body or {})
        except (ValueError, KeyError) as e:
            return 400, {"error": str(e)}
        return 201, rec
    if p.startswith("/harnesses/"):
        hid = p[len("/harnesses/"):]
        doc = _STORE.load()
        if hid not in (doc.get("harnesses") or {}):
            if hid in emitters.BUILTINS:
                return 400, {"error": "'%s' is a built-in harness — it "
                                      "can't be edited or deleted" % hid}
            return 404, {"error": "no such harness: %s" % hid}
        if m == "GET":
            return 200, doc["harnesses"][hid]
        if m == "POST":
            try:
                rec = harnesses.edit_harness(_STORE, hid, body or {})
            except (ValueError, KeyError) as e:
                return 400, {"error": str(e)}
            return 200, rec
        if m == "DELETE":
            try:
                out = harnesses.delete_harness(_STORE, hid)
            except (ValueError, KeyError) as e:
                return 400, {"error": str(e)}
            return 200, out

    # --- generation (WS2) ------------------------------------------------------
    if p == "/generate/preview" and m == "POST":
        b = body or {}
        try:
            return 200, emitters.generate_preview(
                _STORE, _DATA_DIR, b.get("project"), b.get("harnesses"))
        except (ValueError, KeyError) as e:
            return 400, {"error": str(e)}
    if p == "/generate/run" and m == "POST":
        b = body or {}
        try:
            return 200, emitters.generate_run(
                _STORE, _DATA_DIR, b.get("project"), b.get("harnesses"))
        except (ValueError, KeyError) as e:
            return 400, {"error": str(e)}

    # --- workflow engine (WS4) ---------------------------------------------------
    if p == "/workflow/graph" and m == "GET":
        proj = q.get("project", [""])[0]
        g = workflow.get_graph(_STORE, proj)
        return 200, g if g else {"project": proj, "nodes": [], "edges": []}
    if p == "/workflow/graph" and m == "POST":
        b = body or {}
        try:
            return 200, workflow.save_graph(_STORE, b.get("project"),
                                            b.get("graph"))
        except (ValueError, KeyError) as e:
            return 400, {"error": str(e)}
    if p == "/workflow/start" and m == "POST":
        try:
            return 201, workflow.start_run(
                _STORE, (body or {}).get("project"))
        except (ValueError, KeyError) as e:
            return 400, {"error": str(e)}
    if p == "/workflow/runs" and m == "GET":
        proj = q.get("project", [""])[0] or None
        return 200, workflow.runs(_STORE, proj)
    if p == "/workflow/step" and m == "POST":
        try:
            return 200, workflow.step_run(
                _STORE, None, (body or {}).get("run"))
        except (ValueError, KeyError) as e:
            return 400, {"error": str(e)}
    if p == "/workflow/approve" and m == "POST":
        b = body or {}
        try:
            return 200, workflow.approve_run(
                _STORE, b.get("run"), b.get("by") or "anonymous")
        except (ValueError, KeyError) as e:
            return 400, {"error": str(e)}
    if p.startswith("/workflow/runs/"):
        rid = p[len("/workflow/runs/"):]
        doc = _STORE.load()
        if rid not in doc["workflow_runs"]:
            return 404, {"error": "no such run: %s" % rid}
        return 200, doc["workflow_runs"][rid]

    return 404, {"error": "no route %s %s" % (m, p)}
