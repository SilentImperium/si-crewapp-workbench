"""Project registry, import detection, and the setup pipeline (WS1 1a).

Read-only detection of where a folder stands (PLAN §3 "Import existing"),
plus the v1 ``code-repo`` setup pipeline. Stdlib only.
"""
import json
import os
import re
import subprocess
import time

CODE_REPO_STEPS = [
    ("git-baseline", "git clone with a GitHub origin remote"),
    ("radar-onboard", "register with crew + Issue Radar"),
    ("ledger-init", "attach to the factory ledger"),
    ("provisioning", "provisioning approach (config-emit lands in WS2)"),
]

HARNESS_MARKERS = {
    "kiro": (".kiro",),
    "claude-code": (".claude", "CLAUDE.md"),
    "opencode": (".opencode", "opencode.json"),
    "codex": (".codex",),
    "roo": (".roo", "roo.json"),
    "universal": ("AGENTS.md",),
}

MARKER_FILE = ".si-workbench.json"


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _github_slug(url):
    if not url:
        return None
    m = re.search(r"(?:github\.com[:/])([^/]+/[^/.]+?)(?:\.git)?$", url)
    return m.group(1) if m else None


def detect(path):
    """Read-only: where does this folder stand? (PLAN §3 Import)"""
    r = {"path": os.path.abspath(path), "is_git": False, "remotes": {},
         "github_remote": None, "baseline": None, "marker": False,
         "harnesses": {}}
    if not os.path.isdir(path):
        r["error"] = "not a directory: %s" % path
        return r
    if os.path.exists(os.path.join(path, ".git")):
        r["is_git"] = True
        head = os.path.join(path, ".git", "HEAD")
        if os.path.exists(head):
            line = open(head, encoding="utf-8").read().strip()
            m = re.match(r"ref: refs/heads/(\S+)", line)
            if m:
                r["baseline"] = m.group(1)
        cfg = os.path.join(path, ".git", "config")
        if os.path.exists(cfg):
            remote = None
            for raw in open(cfg, encoding="utf-8", errors="ignore"):
                line = raw.strip()
                # git config style: [remote "origin"], [branch "main"] …
                m = re.match(r'\[(\w+)(?:\s+"([^"]*)")?\]\s*$', line)
                if m:
                    section, sub = m.group(1), m.group(2)
                    remote = sub if section == "remote" else None
                    continue
                m = re.match(r"url\s*=\s*(\S+)", line)
                if m and remote:
                    r["remotes"][remote] = m.group(1)
            r["github_remote"] = _github_slug(r["remotes"].get("origin"))
    r["marker"] = os.path.exists(os.path.join(path, MARKER_FILE))
    for name, marks in HARNESS_MARKERS.items():
        r["harnesses"][name] = any(
            os.path.exists(os.path.join(path, m)) for m in marks)
    return r


def create_project(store, spec):
    name = (spec.get("name") or "").strip()
    if not name:
        raise ValueError("name required")
    pid = re.sub(r"[^a-z0-9-]+", "-", name.lower()).strip("-")

    def mut(doc):
        if pid in doc["projects"]:
            raise KeyError(pid)
        doc["projects"][pid] = {
            "id": pid,
            "name": name,
            "type": spec.get("type", "code-repo"),
            "path": spec.get("path", ""),
            "repo": {"owner": spec.get("owner", ""),
                     "repo": spec.get("repo", ""),
                     "baseline": spec.get("baseline") or "main"},
            "radar": {"crew": spec.get("crew", ""),
                      "registered": bool(spec.get("radar", True))},
            "ledger": {"attached": False},
            "loadout": {"ref": spec.get("loadout", "core"), "profile": "default"},
            "steps": [{"id": sid, "name": nm, "enabled": True,
                       "status": "needs-run", "last_run": None, "note": None}
                      for sid, nm in CODE_REPO_STEPS],
            "created": _now(),
            "updated": _now(),
        }
        return doc["projects"][pid]

    try:
        return store.save(mut)
    except KeyError:
        raise ValueError("project '%s' already exists" % pid)


def update_project(store, pid, patch):
    """Merge allowed fields into an existing project record — a project is
    fixable in place; it never has to be deleted and recreated."""
    if not isinstance(patch, dict) or not patch:
        raise ValueError("patch must be a non-empty object")
    allowed = {"path", "owner", "repo", "baseline", "crew"}
    bad = sorted(k for k in patch if k not in allowed)
    if bad:
        raise ValueError("unknown field(s): %s (allowed: %s)"
                         % (", ".join(bad), ", ".join(sorted(allowed))))

    def mut(doc):
        proj = doc["projects"].get(pid)
        if not proj:
            raise KeyError(pid)
        if "path" in patch:
            proj["path"] = patch["path"]
        if "owner" in patch:
            proj["repo"]["owner"] = patch["owner"]
        if "repo" in patch:
            proj["repo"]["repo"] = patch["repo"]
        if "baseline" in patch:
            proj["repo"]["baseline"] = patch["baseline"] or "main"
        if "crew" in patch:
            proj["radar"]["crew"] = patch["crew"]
        proj["updated"] = _now()
        return proj

    return store.save(mut)  # KeyError propagates: route maps it to 404


def _bootstrap_git(proj):
    """git init + origin remote for a folder that isn't a clone yet.
    Never destructive: init preserves existing files, and an origin remote
    that already points somewhere else is left untouched (refused, not
    overwritten). Returns (ok, human note)."""
    path = proj["path"]
    owner = proj["repo"]["owner"]
    repo = proj["repo"]["repo"]
    url = "https://github.com/%s/%s.git" % (owner, repo)
    target = "%s/%s" % (owner, repo)
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")

    def run(*args):
        return subprocess.run(["git"] + list(args), cwd=path, env=env,
                              capture_output=True, text=True)

    try:
        os.makedirs(path, exist_ok=True)
        det = detect(path)
        remotes = det.get("remotes") or {}
        if remotes.get("origin"):
            # an origin already exists — never clobber it silently
            if det.get("github_remote") == target:
                return True, ("git repo ready: origin already %s (%s)"
                              % (remotes["origin"], target))
            return False, ("folder already has an origin remote (%s) — "
                           "refusing to overwrite it; if you mean to point "
                           "this project there, run: git remote set-url "
                           "origin %s" % (remotes["origin"], url))
        r = run("init")
        if r.returncode != 0:
            return False, "git init failed: %s" % (
                (r.stderr or r.stdout or "").strip()[:300])
        r = run("remote", "add", "origin", url)
        if r.returncode != 0:
            return False, "git remote failed: %s" % (
                (r.stderr or r.stdout or "").strip()[:300])
        return True, ("git repo ready: origin %s (%s/%s)"
                      % (url, owner, repo))
    except OSError as e:
        return False, "git bootstrap failed: %s" % e


def import_project(store, path):
    report = detect(path)
    if report.get("error"):
        raise ValueError(report["error"])
    slug = report["github_remote"] or ""
    owner, _, repo = slug.partition("/")
    name = os.path.basename(os.path.normpath(path)) or "project"
    project = create_project(store, {
        "name": name,
        "path": report["path"],
        "owner": owner,
        "repo": repo,
        "baseline": report["baseline"] or "main",
        "radar": True,
    })
    report["steps"] = _plan_steps(report)
    report["project"] = project["id"]
    return report


def _plan_steps(report):
    out = []
    for sid, nm in CODE_REPO_STEPS:
        if sid == "git-baseline":
            st = "done" if report["github_remote"] else "failed"
        elif sid == "radar-onboard":
            st = "done" if report["marker"] else "needs-run"
        else:
            st = "needs-run"
        out.append({"id": sid, "name": nm, "status": st})
    return out


def project_state(project):
    chips = {
        "repo": "green" if project["repo"].get("owner") else "red",
        "radar": "green" if project["radar"].get("registered") else "amber",
        "ledger": "green" if project["ledger"].get("attached") else "red",
    }
    if project.get("path"):
        det = detect(project["path"])
        chips["harnesses"] = "green" if any(det["harnesses"].values()) else "amber"
    else:
        chips["harnesses"] = "amber"
    return {"id": project["id"], "chips": chips,
            "steps": [{"id": s["id"], "status": s["status"],
                       "note": s.get("note")} for s in project["steps"]],
            "frontier": None,   # filled by the ledger (WS1 1b)
            "updated": project.get("updated")}


def run_step(store, pid, step_id=None):
    """Run one (or all) enabled setup steps; idempotent, updates status."""

    def mut(doc):
        proj = doc["projects"].get(pid)
        if not proj:
            raise ValueError("no such project: %s" % pid)
        results = []
        for s in proj["steps"]:
            if step_id and s["id"] != step_id:
                continue
            if not s["enabled"]:
                s["status"] = "disabled"
                s["note"] = "step disabled — enable it to run"
                results.append(s)
                continue
            s["last_run"] = _now()
            if s["id"] == "git-baseline":
                repo = proj["repo"]
                det = (detect(proj["path"]) if proj.get("path")
                       else {"github_remote": None})
                if (not det.get("github_remote") and proj.get("path")
                        and repo.get("owner") and repo.get("repo")):
                    # nothing detected yet but a slug is known: bootstrap
                    # (a missing folder is not an error here — we create it)
                    ok, why = _bootstrap_git(proj)
                    s["status"] = "done" if ok else "failed"
                    s["note"] = why
                elif det.get("error"):
                    # bad path and no slug to bootstrap from: surface verbatim
                    s["status"] = "failed"
                    s["note"] = det["error"]
                elif det.get("github_remote"):
                    s["status"] = "done"
                    if not repo.get("owner"):
                        o, _, r = det["github_remote"].partition("/")
                        repo["owner"] = o
                        repo["repo"] = r
                        repo["baseline"] = (det.get("baseline")
                                            or repo.get("baseline"))
                        s["note"] = "detected %s/%s from origin" % (o, r)
                    else:
                        s["note"] = "git origin remote present"
                else:
                    # every failure says why and what to do — no silent red
                    s["status"] = "failed"
                    if proj.get("path"):
                        s["note"] = ("no GitHub origin remote in %s — add one "
                                     "(git remote add origin "
                                     "git@github.com:owner/repo.git) or import "
                                     "the folder instead" % proj["path"])
                    elif repo.get("owner"):
                        s["note"] = ("no local folder to check — git-baseline "
                                     "needs a clone; set a Local folder or "
                                     "import the repo (owner/repo are set, so "
                                     "the bridge and gate can reach it)")
                    else:
                        s["note"] = ("no local folder and no GitHub owner/repo "
                                     "set — give the project a Local folder "
                                     "(or import it), or set owner/repo for "
                                     "bridge/gate access")
            elif s["id"] == "radar-onboard":
                if proj.get("path"):
                    mpath = os.path.join(proj["path"], MARKER_FILE)
                    with open(mpath, "w", encoding="utf-8") as f:
                        json.dump({"radar": proj["radar"],
                                   "crew": proj["radar"].get("crew"),
                                   "ts": _now()}, f, indent=2)
                proj["radar"]["registered"] = True
                s["status"] = "done"
            elif s["id"] == "ledger-init":
                proj["ledger"]["attached"] = True
                doc["beads"].setdefault(pid, {})   # factory ledger namespace
                s["status"] = "done"
            elif s["id"] == "provisioning":
                s["status"] = "needs-run"
                s["note"] = "config-emit lands in WS2"
            else:
                s["status"] = "failed"
                s["note"] = "unknown step: %s" % s["id"]
            proj["updated"] = _now()
            results.append(s)
        if step_id and not results:
            raise ValueError("no such step: %s" % step_id)
        return results

    return store.save(mut)
