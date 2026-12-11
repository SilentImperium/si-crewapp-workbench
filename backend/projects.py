"""Project registry, import detection, and the setup pipeline (WS1 1a).

Read-only detection of where a folder stands,
plus the v1 ``code-repo`` setup pipeline. Stdlib only.
"""
import json
import os
import re
import shutil
import subprocess
import time

import github
import radar

CODE_REPO_STEPS = [
    ("git-baseline", "git clone with a GitHub origin remote"),
    ("radar-onboard", "live-verify + guide: connected in Issue Radar"),
]

HARNESS_MARKERS = {
    "kiro": (".kiro",),
    "claude-code": (".claude", "CLAUDE.md"),
    "opencode": (".opencode", "opencode.json"),
    "codex": (".codex",),
    "roo": (".roo", "roo.json"),
    "cursor": (".cursor", ".cursorrules"),
    "gemini-cli": ("GEMINI.md", ".gemini"),
    "cline": (".clinerules",),
    "universal": ("AGENTS.md",),
}

MARKER_FILE = ".si-workbench.json"

# Provisioning is an OPTIONAL per-project configuration: null = unprovisioned
# (the default). Approaches:
#   config-emit — emit harness config files into the project (WS-C)
#   aidlc        — deploy the AIDLC scaffold from a per-project source
#   gas-city     — Gas City rig + workflow setup (only when NOT
#                  radar-connected; the two orchestration models are
#                  mutually exclusive)
PROVISIONING_APPROACHES = ("config-emit", "aidlc", "gas-city")


def _clean_harnesses(raw):
    """Normalize a harness list: unique, ordered, string ids only. Empty/
    missing → the universal default."""
    out = []
    for h in raw or []:
        if isinstance(h, str) and h.strip() and h.strip() not in out:
            out.append(h.strip())
    return out or ["universal"]


def _clean_provisioning(raw):
    """Normalize the optional provisioning block: null/absent = unprovisioned;
    a dict must carry a known approach (extra per-approach keys ride along
    untouched — they are approach-specific)."""
    if raw in (None, "", {}):
        return None
    if not isinstance(raw, dict):
        raise ValueError("provisioning must be an object or null")
    approach = (raw.get("approach") or "").strip()
    if approach == "gas-town":
        # legacy alias: Gas City supersedes Gas Town (the store migration
        # in api.init rewrites existing records; this keeps any new write
        # honest without a second migration path)
        approach = "gas-city"
    if not approach:
        raise ValueError("provisioning.approach required "
                         "(%s), or set provisioning to null"
                         % "|".join(PROVISIONING_APPROACHES))
    if approach not in PROVISIONING_APPROACHES:
        raise ValueError("unknown provisioning approach: %s (allowed: %s)"
                         % (approach, ", ".join(PROVISIONING_APPROACHES)))
    out = dict(raw)
    out["approach"] = approach
    return out


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _github_slug(url):
    if not url:
        return None
    m = re.search(r"(?:github\.com[:/])([^/]+/[^/.]+?)(?:\.git)?$", url)
    return m.group(1) if m else None


def _derive_pid(name):
    """Stable project id from a project name (shared by create + import)."""
    return re.sub(r"[^a-z0-9-]+", "-", name.lower()).strip("-")


def detect(path):
    """Read-only: where does this folder stand?"""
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


def _default_owner(doc):
    """The settings-level default GitHub owner, if any — used when a new
    project is created/imported without an explicit owner."""
    gh = (doc.get("settings") or {}).get("github") or {}
    return (gh.get("default_owner") or "").strip()


def create_project(store, spec):
    name = (spec.get("name") or "").strip()
    if not name:
        raise ValueError("name required")
    pid = _derive_pid(name)

    def mut(doc):
        if pid in doc["projects"]:
            raise KeyError(pid)
        # explicit owner wins; otherwise fall back to the settings default
        owner = (spec.get("owner") or "").strip() or _default_owner(doc)
        doc["projects"][pid] = {
            "id": pid,
            "name": name,
            "type": spec.get("type", "code-repo"),
            "path": spec.get("path", ""),
            # category — a grouping label (the importer derives it from the
            # parent folder name, or the user gives a custom one). Empty =
            # uncategorised.
            "category": (spec.get("category") or "").strip(),
            "repo": {"owner": owner,
                     "repo": spec.get("repo", ""),
                     "baseline": spec.get("baseline") or "main"},
            "radar": {"crew": spec.get("crew", ""),
                      "registered": bool(spec.get("radar", True))},
            "pinned": bool(spec.get("pinned", False)),
            # the project is the first-class citizen: it picks its loadout,
            # its target harnesses, and (optionally) how it gets provisioned
            "loadout": {"ref": spec.get("loadout", "core")},
            "harnesses": _clean_harnesses(spec.get("harnesses")),
            "provisioning": _clean_provisioning(spec.get("provisioning")),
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
    allowed = {"path", "owner", "repo", "baseline", "crew", "pinned",
               "harnesses", "provisioning", "category"}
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
        if "category" in patch:
            proj["category"] = (patch["category"] or "").strip()
        if "owner" in patch:
            proj["repo"]["owner"] = patch["owner"]
        if "repo" in patch:
            proj["repo"]["repo"] = patch["repo"]
        if "baseline" in patch:
            proj["repo"]["baseline"] = patch["baseline"] or "main"
        if "crew" in patch:
            proj["radar"]["crew"] = patch["crew"]
        if "pinned" in patch:
            proj["pinned"] = bool(patch["pinned"])
        if "harnesses" in patch:
            proj["harnesses"] = _clean_harnesses(patch["harnesses"])
        if "provisioning" in patch:
            # the approach may change at any time; null un-provisions
            proj["provisioning"] = _clean_provisioning(patch["provisioning"])
        proj["updated"] = _now()
        return proj

    return store.save(mut)  # KeyError propagates: route maps it to 404


def _purge_decision(path):
    """Classify a delete-the-folder request without touching anything.
    Returns (action, note); action is one of purge|missing|notdir|root|home.
    The root/home guards make an accidental nuke of a filesystem root or
    the user's home directory impossible — the route turns a refusal into
    a 400 and the project record survives."""
    apath = os.path.abspath(path)
    if not os.path.exists(apath):
        return "missing", "folder %s doesn't exist — nothing deleted" % path
    if not os.path.isdir(apath):
        return "notdir", ("%s isn't a directory — left alone; remove the "
                          "record without deleting files, or delete the "
                          "file yourself" % apath)
    _, rest = os.path.splitdrive(apath)
    if not rest.strip(os.sep + (os.altsep or "")):
        return "root", "refusing to delete %s — that's a filesystem root" % apath
    if apath == os.path.abspath(os.path.expanduser("~")):
        return "home", "refusing to delete %s — that's your home directory" % apath
    return "purge", None


def remove_project(store, pid, delete_files=False):
    """Drop a project from the workbench. The local folder is left alone
    by default; ``delete_files`` wipes it too — guarded, and only after
    the files are gone, so the record is never dropped while its folder
    survives a failed purge. Returns a report naming the files' fate."""
    doc = store.load()
    proj = doc["projects"].get(pid)
    if not proj:
        raise KeyError(pid)
    path = (proj.get("path") or "").strip()
    if delete_files and path:
        action, note = _purge_decision(path)
        if action in ("notdir", "root", "home"):
            raise ValueError(note)   # record kept; retry without deleting
        if action == "missing":
            files = note
        else:
            try:
                shutil.rmtree(os.path.abspath(path))
            except OSError as e:
                raise ValueError("could not delete %s: %s — nothing was "
                                 "removed, project record kept" % (path, e))
            files = "deleted folder %s" % os.path.abspath(path)
    elif path:
        files = "left on disk at %s" % os.path.abspath(path)
    else:
        files = "no local folder — nothing on disk to touch"

    def mut(d):
        d["projects"].pop(pid, None)
        return proj
    store.save(mut)
    return {"removed": pid, "name": proj.get("name"), "files": files}


def _enclosing_git(path):
    """Nearest ancestor directory (path itself included) holding .git, or
    None. Used to avoid git-init'ing a nested repo inside an existing one."""
    cur = os.path.abspath(path)
    while True:
        if os.path.isdir(os.path.join(cur, ".git")):
            return cur
        parent = os.path.dirname(cur)
        if not parent or parent == cur:
            return None
        cur = parent


def _safe_git_init(path):
    """git init a standalone folder that isn't a repo yet. Non-destructive
    (existing files untouched); refuses to nested-init inside an existing
    repo; idempotent. Returns (ok, human note)."""
    apath = os.path.abspath(path)
    enc = _enclosing_git(apath)
    if enc and enc != apath:
        return False, ("%s sits inside the git repo at %s — not git-init'ing "
                       "a nested repo; point the project at %s instead"
                       % (path, enc, enc))
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    try:
        os.makedirs(path, exist_ok=True)
        r = subprocess.run(["git", "init"], cwd=path, env=env,
                           capture_output=True, text=True)
        if r.returncode != 0:
            return False, "git init failed: %s" % (
                (r.stderr or r.stdout or "").strip()[:300])
        return True, "initialised as a git repo"
    except OSError as e:
        return False, "git init failed: %s" % e


def _bootstrap_git(proj, doc, visibility="private"):
    """git init + origin remote, then make the GitHub side real: commit
    what's on disk, create the repo if missing, push. ``visibility`` picks
    the repo's visibility at creation (private / public / internal — an
    existing repo is reused as-is, its visibility untouched). ``doc`` is
    the live store document — passed through to github.ensure_repo (the
    store lock is not reentrant, so nothing here may re-load the store).
    Never destructive:
    init preserves existing files, an origin remote that already points
    somewhere else is left untouched (refused, not overwritten), and a
    remote with commits we don't have is reported, never force-pushed.
    Idempotent — safe to re-run after any partial state. Returns
    (ok, human note)."""
    path = proj["path"]
    owner = proj["repo"]["owner"]
    repo = proj["repo"]["repo"]
    url = "https://github.com/%s/%s.git" % (owner, repo)
    target = "%s/%s" % (owner, repo)
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")

    def run(*args, timeout=None):
        return subprocess.run(["git"] + list(args), cwd=path, env=env,
                              capture_output=True, text=True, timeout=timeout)

    def _err(r):
        return (r.stderr or r.stdout or "").strip()[:300]

    try:
        if os.path.exists(path) and not os.path.isdir(path):
            return False, ("%s exists but isn't a directory — point the "
                           "project at a folder" % path)
        os.makedirs(path, exist_ok=True)
        apath = os.path.abspath(path)
        enc = _enclosing_git(apath)
        det = detect(path)
        if enc and enc != apath and not det.get("is_git"):
            return False, ("%s sits inside the git repo at %s — not "
                           "git-init'ing a nested repo; point the project at "
                           "%s instead" % (path, enc, enc))
        remotes = det.get("remotes") or {}
        wired = (remotes.get("origin")
                 and (det.get("github_remote") or "").lower()
                 == target.lower())
        if remotes.get("origin") and not wired:
            # an origin already exists pointing elsewhere — never clobber it
            return False, ("folder already has an origin remote (%s) — "
                           "refusing to overwrite it; if you mean to point "
                           "this project there, run: git remote set-url "
                           "origin %s" % (remotes["origin"], url))
        if not remotes.get("origin"):
            r = run("init")
            if r.returncode != 0:
                return False, "git init failed: %s" % _err(r)
            r = run("remote", "add", "origin", url)
            if r.returncode != 0:
                return False, "git remote failed: %s" % _err(r)
        # --- the GitHub side: commit, create, push (all idempotent) -------
        notes = []
        had_head = run("rev-parse", "--verify", "HEAD").returncode == 0
        if not had_head:
            run("add", "-A")
            files = run("diff", "--cached", "--name-only").stdout.strip()
            files = files.splitlines() if files else []
            if files:
                r = run("commit", "-m",
                        "initial commit — " + (proj.get("name") or repo))
                if r.returncode != 0:
                    return False, "git commit failed: %s" % _err(r)
                had_head = True
                notes.append("committed %d file%s" % (
                    len(files), "" if len(files) == 1 else "s"))
            else:
                notes.append("folder empty — nothing to commit yet")
        ok, why = github.ensure_repo(doc, owner, repo, visibility=visibility)
        if not ok:
            return False, ("local git ok%s, but the GitHub repo isn't ready: "
                           "%s" % ((" (%s)" % "; ".join(notes)) if notes
                                   else "", why))
        _vc_drop(owner, repo)  # GitHub side just changed — stale verify
        notes.append(why)
        if had_head:
            branch = (run("branch", "--show-current").stdout.strip()
                      or run("symbolic-ref", "--short", "HEAD").stdout.strip()
                      or proj.get("baseline") or "main")
            try:
                r = run("push", "-u", "origin", branch, timeout=120)
            except subprocess.TimeoutExpired:
                return False, ("push timed out after 120s — git push needs "
                               "git credentials (the Settings → GitHub token "
                               "is for the API, not for git)")
            if r.returncode != 0:
                return False, ("repo ready but push failed: %s — if the "
                               "remote already has commits, pull/merge "
                               "first" % _err(r))
            notes.append("pushed to %s" % branch)
        return True, "git repo ready: origin %s (%s) — %s" % (
            url, target, "; ".join(notes))
    except OSError as e:
        return False, "git bootstrap failed: %s" % e


_V_CACHE = {}  # (owner, repo, has_token) -> (ts, status, note); 60s TTL


def _vc_drop(owner, repo):
    """Forget cached verifications for a repo — the GitHub side changed."""
    for k in [k for k in _V_CACHE if k[0] == owner and k[1] == repo]:
        del _V_CACHE[k]


def _has_commits(path):
    try:
        r = subprocess.run(["git", "-C", path, "rev-parse", "--verify",
                            "HEAD"], capture_output=True, timeout=10)
        return r.returncode == 0
    except Exception:  # noqa: BLE001 — no git or git broke: treat as none
        return False


def verify_git_baseline(store, proj, fresh=False):
    """The setup views must answer 'is this a real repo on GitHub?' — so
    git-baseline's DISPLAYED status is verified live (GitHub API + local
    git facts), never the stale stored flag. Read-only; never mutates.
    Returns (status, note). A 60s in-process cache keeps view re-mounts
    from bursting the GitHub API; ``fresh`` bypasses and refreshes it."""
    repo = proj.get("repo") or {}
    owner, name = repo.get("owner"), repo.get("repo")
    doc = store.load()
    key = (owner, name, bool(github._token(doc)))
    hit = None if fresh else _V_CACHE.get(key)
    if hit is not None and time.time() - hit[0] < 60:
        return hit[1], hit[2]
    if not owner or not name:
        status, note = "needs-run", (
            "not on GitHub — set the GitHub owner/repo, then run "
            "git-baseline: I'll create the repo, commit what's on disk and "
            "push")
    else:
        state, why = github.github_repo_state(doc, owner, name)
        url = "https://github.com/%s/%s" % (owner, name)
        target = "%s/%s" % (owner, name)
        path = proj.get("path")
        det = detect(path) if path else None
        if state == "exists":
            status = "done"
            note = "verified live on GitHub: " + url
            if not path:
                note += " — no local folder in this project"
            elif (det.get("github_remote") or "").lower() == target.lower():
                note += (" — local wired with a baseline commit"
                         if _has_commits(path) else
                         " — local wired but nothing committed yet; run the "
                         "step to commit & push")
            else:
                note += (" — local folder not wired to this origin; run the "
                         "step to wire & push")
        elif state == "missing":
            status = "needs-run"
            note = ("not on GitHub yet — run git-baseline: I'll create the "
                    "repo, commit what's on disk and push")
        else:
            status = "needs-run"
            note = ("can't confirm GitHub (%s) — run git-baseline to verify "
                    "or create" % why)
    _V_CACHE[key] = (time.time(), status, note)
    return status, note


def verify_git_baseline_step(steps, store, proj, fresh=False):
    """In-place: swap the git-baseline entry's status/note for the
    live-verified truth. The pipeline must never show a stale 'done'."""
    status, note = verify_git_baseline(store, proj, fresh=fresh)
    for s in steps:
        if s.get("id") == "git-baseline":
            s["status"], s["note"] = status, note
    return steps


# --- Issue Radar: live registry verify + one-click register ------------------
# Issue Radar owns $KIROCREW_HOME/apps/issue-radar/data/config.json. The
# workbench reads it freely; it WRITES one thing only — registering a
# repo (radar.register: locked, additive, live-verified).
# A connected repo is a row in its "repos" list; a missing provider/host
# means GitHub (Issue Radar's defaults). Absent or malformed config is
# "not connected" — never an error, never a crash (Radar-off-tolerant).

def _radar_config_path():
    crew_home = os.environ.get("KIROCREW_HOME") or os.path.join(
        os.path.expanduser("~"), ".kiro", "crew")
    return os.path.join(crew_home, "apps", "issue-radar", "data",
                        "config.json")


def _radar_registry():
    """Issue Radar's connected-repos list, or None when the app is absent,
    the config is missing/malformed, or anything else is off. Read-only."""
    try:
        with open(_radar_config_path(), "r", encoding="utf-8-sig") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(cfg, dict):
        return None
    repos = cfg.get("repos")
    return [r for r in repos if isinstance(r, dict)] \
        if isinstance(repos, list) else None


def _radar_entry(registry, owner, repo):
    """The registry entry for owner/repo, if any. Case-insensitive on
    owner/repo (as Issue Radar matches); only GitHub entries count — a
    missing provider/host means github/github.com, an explicit other
    provider/host is not this project's GitHub repo."""
    if not registry or not owner or not repo:
        return None
    for entry in registry:
        provider = (entry.get("provider") or "github").strip().lower()
        host = (entry.get("host") or "github.com").strip().lower()
        if provider != "github" or host not in ("", "github.com"):
            continue
        if ((entry.get("owner") or "").strip().lower() == owner.lower()
                and (entry.get("repo") or "").strip().lower()
                == repo.lower()):
            return entry
    return None


def _radar_check(owner, repo):
    """(status, note) for owner/repo against Issue Radar's live registry.
    Pure file read — never touches the workbench store (safe inside a
    store.save mutate) and never writes Issue Radar's config."""
    if not owner or not repo:
        # The registry lookup is keyed on the project's owner/repo, so a
        # missing slug blocks the radar check itself — phrase the note as
        # the radar verification it is, never as a git instruction.
        return "needs-run", ("can't verify the Issue Radar connection — "
                             "no owner/repo on the project to look up; set "
                             "them (Overview → Update), then re-run")
    slug = "%s/%s" % (owner, repo)
    entry = _radar_entry(_radar_registry(), owner, repo)
    if entry is None:
        return "needs-run", ("%s is not connected in Issue Radar — register "
                             "it from the project console (one click), or "
                             "connect it inside Issue Radar" % slug)
    if entry.get("enabled", True) is False:
        return "needs-run", ("Issue Radar has %s but the entry is "
                             "disabled — enable it in Issue Radar" % slug)
    return "done", "verified live: Issue Radar's registry has %s" % slug


def verify_radar_onboard(proj):
    """Live: is this project connected in Issue Radar's registry?
    Read-only; returns (status, note)."""
    repo = proj.get("repo") or {}
    return _radar_check(repo.get("owner"), repo.get("repo"))


def verify_radar_step(steps, proj):
    """In-place: swap the radar-onboard entry's status/note for the
    live-verified truth — same contract as verify_git_baseline_step: the
    pipeline must never show a stale 'done' from a stored flag."""
    status, note = verify_radar_onboard(proj)
    for s in steps:
        if s.get("id") == "radar-onboard":
            s["status"], s["note"] = status, note
    return steps


def import_project(store, path):
    report = detect(path)
    if report.get("error"):
        raise ValueError(report["error"])
    slug = report["github_remote"] or ""
    owner, _, repo = slug.partition("/")
    name = os.path.basename(os.path.normpath(path)) or "project"
    pid = _derive_pid(name)
    git_note = None
    if not report.get("is_git"):
        # a folder that isn't a git repo yet: make it one, gracefully
        ok, why = _safe_git_init(report["path"])
        git_note = why
        report["is_git"] = ok
    entry = _radar_entry(_radar_registry(), owner, repo)
    report["steps"] = _plan_steps(
        report, radar_connected=bool(entry)
        and entry.get("enabled", True) is not False)
    report["project"] = pid
    if pid in store.load()["projects"]:
        # already imported: never dead-end on "exists" and never wipe a
        # known owner/repo — point at the record (fix in place via Update)
        report["note"] = ("already imported as '%s' — fix it in place via "
                          "Overview → Update (or tell the foreman)" % pid)
    else:
        create_project(store, {
            "name": name,
            "path": report["path"],
            "owner": owner,
            "repo": repo,
            "baseline": report["baseline"] or "main",
            "radar": True,
        })
    if git_note:
        report["git"] = git_note
    return report


# --- the stable importer: folder scan + bulk import ---------------------------
# The Issue Radar project importer (the first STABLE feature). It takes a
# parent folder, enumerates its subfolders as candidates, and registers the
# selected ones: each becomes a project in the registry (categorised by the
# parent folder name or a custom label), is put into Issue Radar, and gets a
# crew so Issue Radar picks up issues for it. Stdlib only; reuses the same
# radar.register / radar.ensure_crew the one-click console route uses.

def _normpath(path):
    """Normalise a path for identity comparison (absolute, lowercased)."""
    try:
        return os.path.abspath(path or "").lower()
    except OSError:
        return (path or "").lower()


def scan_folder(store, path):
    """Enumerate the DIRECT subfolders of ``path`` as import candidates.
    Read-only. Each entry carries the facts the wizard shows the user: git
    state, the GitHub remote, detected harness markers, and whether the
    folder is already registered. Hidden folders (dotfiles) are skipped."""
    apath = os.path.abspath(path or "")
    out = {"path": apath, "error": None, "items": []}
    if not path or not os.path.isdir(apath):
        out["error"] = "not a directory: %s" % (path or "(empty)")
        return out
    try:
        known = {_normpath(p.get("path"))
                 for p in store.load()["projects"].values() if p.get("path")}
    except Exception:  # noqa: BLE001 — a store hiccup must not break the scan
        known = set()
    try:
        names = sorted(os.listdir(apath))
    except OSError as e:
        out["error"] = "cannot list %s: %s" % (apath, e)
        return out
    for name in names:
        if name.startswith("."):
            continue
        sub = os.path.join(apath, name)
        if not os.path.isdir(sub):
            continue
        det = detect(sub)
        out["items"].append({
            "name": name,
            "path": sub,
            "is_git": bool(det.get("is_git")),
            "github_remote": det.get("github_remote"),
            "baseline": det.get("baseline"),
            "harnesses": sorted(
                k for k, v in (det.get("harnesses") or {}).items() if v),
            "imported": _normpath(sub) in known,
        })
    return out


def bulk_import(store, data_dir, spec):
    """Register each selected folder as a project and categorise it.
    Issue Radar registration + a crew follow the REAL GitHub repo, never a
    guess: a folder whose slug comes from its git origin, or whose repo
    this run created, is put in Issue Radar and crewed; a derived slug
    with no repo behind it stays radar-pending (the row carries
    ``radar_pending`` + ``radar_note``, the record keeps
    ``radar.registered`` false) until the repo exists — registering a
    phantom slug strands the project the moment the real repo lands under
    a different owner. Returns a per-item report.

    ``spec``: ``{folder, category, owner, create_repos?, items:
    [{path, name?, category?, owner?}]}``.
    The category defaults to the parent folder's name (or a per-item custom
    label). Owner/repo come from the folder's git origin when it has one —
    reported, never touched. Otherwise the owner is picked per row (the
    wizard's dropdown: ``it.owner``), else ``owner`` (the wizard-level
    field, else the settings default), with the repo derived from the
    folder name — flagged ``derived`` so the UI is honest that the GitHub
    repo may not exist yet. With ``create_repos`` true, derived (non-git)
    folders get their GitHub repo created under the chosen owner (private,
    empty, idempotent — ``github.ensure_repo``); the per-item report then
    carries ``github_repo: {ok, note}``. Idempotent: an existing project id
    is updated in place (path + category), never duplicated."""
    import radar
    folder = (spec.get("folder") or "").strip()
    category = (spec.get("category") or "").strip()
    if not category and folder:
        category = os.path.basename(os.path.normpath(folder))
    default_owner = ((spec.get("owner") or "").strip()
                     or _default_owner(store.load()))
    create_repos = bool(spec.get("create_repos"))
    doc = store.load()  # github token source for repo create + radar
    results = []
    for it in spec.get("items") or []:
        path = (it.get("path") or "").strip()
        if not path or not os.path.isdir(path):
            results.append({
                "name": (it.get("name") or path or "?"), "path": path,
                "status": "skipped",
                "note": "not a directory — nothing imported"})
            continue
        name = ((it.get("name") or "").strip()
                or os.path.basename(os.path.normpath(path)))
        cat = (it.get("category") or category).strip()
        pid = _derive_pid(name)
        det = detect(path)
        owner, _, repo = (det.get("github_remote") or "").partition("/")
        derived = False
        if not owner:
            # the per-row pick (wizard dropdown) beats the wizard-level
            # owner, which beats the settings default
            pick = (it.get("owner") or "").strip() or default_owner
            if pick:
                owner, repo, derived = pick, _derive_pid(name), True
        abspath = os.path.abspath(path)

        # 1) the project registry: create, or update an existing record in
        #    place (the importer's contract is "this folder IS this project")
        already = pid in store.load()["projects"]
        try:
            if already:
                proj = update_project(store, pid, {
                    "path": abspath, "category": cat})
            else:
                # the record starts honest: radar.registered FALSE. The
                # flag flips to True below only when a real registration
                # succeeds — never up front on a derived guess.
                proj = create_project(store, {
                    "name": name, "path": abspath, "category": cat,
                    "owner": owner, "repo": repo,
                    "baseline": det.get("baseline") or "main",
                    "radar": False,
                })
        except (ValueError, KeyError) as e:
            results.append({"name": name, "path": abspath, "pid": pid,
                            "status": "failed", "note": str(e)})
            continue

        # 1b) opt-in: make the GitHub side real for folders that are not
        #     git repos yet — private + empty + idempotent. Git-remote
        #     folders keep their real origin and are never touched.
        #     ensure_repo never raises: it returns (ok, note) always.
        repo_out = None
        if create_repos and derived and owner and repo:
            ok, note = github.ensure_repo(doc, owner, repo)
            repo_out = {"ok": bool(ok), "note": note}

        # 2) Issue Radar + crew — ONLY when the GitHub repo is real.
        #    A derived slug is a guess until something makes it true, and
        #    registering a guess is what strands a project: the registry
        #    row + crew key on a slug no repo lives under, while the live
        #    radar check judges on the record's CURRENT owner — the moment
        #    the real repo lands elsewhere the radar goes amber. The two
        #    trustworthy sources: the folder's own git origin (derived
        #    False — the remote is the truth) and a repo THIS run created
        #    (create_repos, ensure_repo ok). Anything else: the row says
        #    radar-pending and the record keeps registered False.
        owner = (proj.get("repo") or {}).get("owner") or ""
        repo = (proj.get("repo") or {}).get("repo") or ""
        real_repo = (not derived) or bool(repo_out and repo_out.get("ok"))
        radar_out = crew = radar_err = crew_err = radar_note = None
        radar_pending = False
        if not owner or not repo:
            radar_pending = True
            radar_note = ("no GitHub owner/repo yet — give the folder a git "
                          "origin or set an owner, then re-run to connect "
                          "it in Issue Radar")
        elif derived and not real_repo:
            radar_pending = True
            if repo_out:
                radar_note = ("radar pending — creating the GitHub repo "
                              "failed (%s); connect %s/%s in Issue Radar "
                              "once the repo exists"
                              % (repo_out.get("note"), owner, repo))
            else:
                radar_note = ("radar pending — %s/%s is derived and no "
                              "GitHub repo exists yet; re-run with repo "
                              "creation on (or give the folder a git "
                              "origin) and Issue Radar will tag the real "
                              "repo" % (owner, repo))
        else:
            try:
                radar_out = radar.register(doc, owner, repo)
            except ValueError as e:
                radar_err = str(e)
            try:
                crew = radar.ensure_crew(owner, repo, "")
            except ValueError as e:
                crew_err = str(e)
            if radar_out:
                crew_name = (crew or {}).get("name")

                def mut(d, pid=pid, crew_name=crew_name):
                    p2 = d["projects"].get(pid)
                    if p2:
                        r = p2.setdefault("radar", {})
                        r["registered"] = True
                        if crew_name:
                            r["crew"] = crew_name
                        p2["updated"] = _now()
                store.save(mut)

        results.append({
            "name": name, "path": abspath, "pid": proj.get("id"),
            "category": cat, "already": already,
            "owner": owner, "repo": repo, "derived": derived,
            "github_repo": repo_out,
            "radar": radar_out, "radar_error": radar_err,
            "radar_pending": radar_pending, "radar_note": radar_note,
            "crew": crew, "crew_error": crew_err,
            "status": "imported",
        })
    return {"folder": folder, "category": category, "results": results}


def _scrub_token(text, doc):
    """Redact the stored GitHub token from git output that might echo a
    credential-bearing URL back at us (clone failures can)."""
    tok = github.current_token(doc)
    if tok:
        text = text.replace(tok, "***")
    return text


def _clone_slug_ok(s):
    """Is this owner/repo name safe to use as a folder name?"""
    return (bool(s) and ".." not in s
            and not any(c in s for c in "/\\:*?\"<>|"))


def clone_import(store, data_dir, spec):
    """The hands of the clone wizard: clone each chosen GitHub repo under
    ``dest``, then run the ordinary bulk-import pipeline on the fresh
    checkout (project registry + Issue Radar + crew — bulk_import reads
    owner/repo straight off the new origin, so the registration is the
    real one, never a derived guess).

    ``spec``: ``{dest, repos: [{owner, repo}]}``.
    Idempotent: ``dest/<repo>`` that is already a git checkout is REUSED
    (never re-cloned, never pulled, never touched); anything else that
    already exists at that path is refused, never removed. The stored
    token (when there is one) is used only for the clone itself — origin
    is reset to the clean URL immediately after, so no credential
    persists in .git/config, and any git output that might echo it is
    scrubbed before it reaches the report. Returns
    ``{dest, results: [{owner, repo, name, path, clone, status, ...}]}``
    where ``clone`` is "cloned" | "reused" | null."""
    dest = (spec.get("dest") or "").strip()
    if not dest:
        raise ValueError("dest required — where should the clones land?")
    dest_abs = os.path.abspath(os.path.expanduser(dest))
    repos = spec.get("repos") or []
    if not repos:
        raise ValueError("no repos selected")
    doc = store.load()
    try:
        os.makedirs(dest_abs, exist_ok=True)
    except OSError as e:
        raise ValueError("cannot create %s: %s" % (dest_abs, e))
    results = []
    seen = set()
    for r in repos:
        owner = (r.get("owner") or "").strip()
        repo = (r.get("repo") or "").strip()
        if not _clone_slug_ok(owner) or not _clone_slug_ok(repo):
            results.append({"owner": owner, "repo": repo,
                            "name": repo or "?", "path": "",
                            "status": "failed",
                            "note": "owner/repo is not usable as a folder "
                                    "name"})
            continue
        key = (owner.lower(), repo.lower())
        if key in seen:
            continue
        seen.add(key)
        target = os.path.join(dest_abs, repo)
        row = {"owner": owner, "repo": repo, "name": repo, "path": target}

        # 1) get a checkout: reuse an existing one, clone a new one,
        #    refuse anything else that lives at that path
        clone = note = None
        if os.path.isdir(os.path.join(target, ".git")):
            clone = "reused"
            note = "already cloned — reusing the existing checkout"
        elif os.path.exists(target):
            row.update({"status": "failed",
                        "note": "%s exists and is not a git checkout — "
                                "refusing to touch it" % target})
            results.append(row)
            continue
        else:
            auth_url, clean_url = github.clone_urls(doc, owner, repo)
            env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
            try:
                cr = subprocess.run(["git", "clone", auth_url, target],
                                    env=env, capture_output=True,
                                    text=True, timeout=600)
            except subprocess.TimeoutExpired:
                row.update({"status": "failed",
                            "note": "git clone timed out (10 min)"})
                results.append(row)
                continue
            except OSError as e:
                row.update({"status": "failed", "note": str(e)})
                results.append(row)
                continue
            if cr.returncode != 0:
                # git usually removes its own failed clone dir; sweep a
                # leftover empty one so a retry starts clean
                try:
                    if os.path.isdir(target) and not os.listdir(target):
                        os.rmdir(target)
                except OSError:
                    pass
                row.update({"status": "failed",
                            "note": "clone failed: %s" % _scrub_token(
                                (cr.stderr or cr.stdout or "").strip()[:300],
                                doc)})
                results.append(row)
                continue
            # origin is reset to the clean URL so the token that made the
            # clone possible never persists in .git/config
            try:
                subprocess.run(["git", "remote", "set-url", "origin",
                                clean_url], cwd=target, env=env,
                               capture_output=True, text=True, timeout=30)
            except (OSError, subprocess.TimeoutExpired):
                pass  # best-effort; the report below still tells the truth
            clone = "cloned"
            note = "cloned from github.com/%s/%s" % (owner, repo)
        row["clone"] = clone
        row["note"] = note

        # 2) the ordinary pipeline: registry + Issue Radar + crew
        try:
            rep = bulk_import(store, data_dir, {
                "folder": dest_abs,
                "items": [{"path": target, "name": repo, "owner": owner}],
            })
            b = (rep.get("results") or [{}])[0]
            for k in ("pid", "category", "already", "radar", "radar_error",
                      "radar_pending", "radar_note", "crew", "crew_error",
                      "status", "note"):
                if b.get(k) is not None:
                    row[k] = b[k]
            row.setdefault("status", "imported")
        except (ValueError, KeyError) as e:
            row["status"] = "failed"
            row["note"] = str(e)
        results.append(row)
    return {"dest": dest_abs, "results": results}


def _plan_steps(report, radar_connected=False):
    out = []
    for sid, nm in CODE_REPO_STEPS:
        if sid == "git-baseline":
            st = "done" if report["github_remote"] else "needs-run"
        else:  # radar-onboard
            st = "done" if radar_connected else "needs-run"
        out.append({"id": sid, "name": nm, "status": st})
    return out


def project_state(project):
    repo = project.get("repo") or {}
    entry = _radar_entry(_radar_registry(), repo.get("owner"),
                         repo.get("repo"))
    chips = {
        "repo": "green" if repo.get("owner") else "red",
        # Radar-off-tolerant: Issue Radar absent/not
        # connected is amber, never red — the workbench does not own it.
        "radar": "green" if (entry
                             and entry.get("enabled", True) is not False)
                 else "amber",
    }
    if project.get("path"):
        det = detect(project["path"])
        chips["harnesses"] = "green" if any(det["harnesses"].values()) else "amber"
    else:
        chips["harnesses"] = "amber"
    return {"id": project["id"], "chips": chips,
            "steps": [{"id": s["id"], "status": s["status"],
                       "note": s.get("note"),
                       "enabled": s.get("enabled", True)}
                      for s in project["steps"]],
            "updated": project.get("updated")}


def live_status(store, proj):
    """Live per-row truth for the Stable projects list. The stored step
    flags go stale — the importer registers a project directly and never
    marks the steps — so the list must never judge on them. It gets the
    same live verifications the setup views use instead: GitHub via
    verify_git_baseline (API, 60s cache), Issue Radar via
    verify_radar_onboard (registry file), and the crew via
    radar.list_crews (live crew records on disk; retired = none).
    Read-only; never mutates the store."""
    repo = proj.get("repo") or {}
    gh_status, gh_note = verify_git_baseline(store, proj)
    rd_status, rd_note = verify_radar_onboard(proj)
    crew = ((proj.get("radar") or {}).get("crew") or "").strip()
    crew_ok = False
    if crew:
        try:
            live_names = {(c.get("name") or "").strip().lower()
                          for c in radar.list_crews(
                              repo.get("owner"), repo.get("repo"))}
            crew_ok = crew.lower() in live_names
        except Exception:  # noqa: BLE001 — a broken crew store reads as none
            crew_ok = False
    return {"github": {"status": gh_status, "note": gh_note},
            "radar": {"status": rd_status, "note": rd_note,
                      "crew": crew, "crew_ok": crew_ok}}


def run_step(store, pid, step_id=None, visibility="private"):
    """Run one (or all) enabled setup steps; idempotent, updates status.
    ``visibility`` is passed to the git-baseline bootstrap so the repo is
    created with the chosen visibility (private / public / internal); an
    already-existing repo is reused and its visibility left untouched."""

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
                has_path = bool(proj.get("path"))
                slug_known = bool(repo.get("owner") and repo.get("repo"))
                target = ("%s/%s" % (repo.get("owner"), repo.get("repo"))
                          if slug_known else None)
                det = (detect(proj["path"]) if has_path
                       else {"github_remote": None, "is_git": False})
                if (target and (det.get("github_remote") or "").lower()
                        == target.lower()):
                    # origin already wired to this project's repo — the
                    # GitHub side still has to be real: create the repo if
                    # missing, commit, push. Idempotent, safe to re-run.
                    ok, why = _bootstrap_git(proj, doc, visibility=visibility)
                    s["status"] = "done" if ok else "failed"
                    s["note"] = why
                elif det.get("github_remote"):
                    # already a GitHub clone — done; backfill owner/repo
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
                elif slug_known and has_path:
                    # slug known + a path to work with: one-shot bootstrap.
                    # placed before the detect error so a folder that does
                    # not exist yet is created (and wired) instead of failing
                    ok, why = _bootstrap_git(proj, doc, visibility=visibility)
                    s["status"] = "done" if ok else "failed"
                    s["note"] = why
                elif not has_path:
                    # no folder to make a repo out of
                    s["status"] = "failed"
                    if slug_known:
                        s["note"] = ("no local folder to check — git-baseline "
                                     "needs a clone; set a Local folder or "
                                     "import the repo (owner/repo are set, so "
                                     "the GitHub side can still be reached)")
                    else:
                        s["note"] = ("no local folder and no GitHub owner/repo "
                                     "set — give the project a Local folder "
                                     "(or import it), or set owner/repo for "
                                     "GitHub API access")
                else:
                    # a path but no slug: make it a git repo and say exactly
                    # what is missing — never a silent red
                    s["status"] = "failed"
                    if det.get("error"):
                        if os.path.exists(proj["path"]):
                            s["note"] = ("%s isn't a directory — point the "
                                         "project at a folder"
                                         % proj["path"])
                        else:
                            s["note"] = ("the folder %s doesn't exist — "
                                         "create it, or set the GitHub "
                                         "owner/repo so the GitHub side "
                                         "can be reached without a local "
                                         "clone" % proj["path"])
                    elif det.get("is_git"):
                        s["note"] = ("git repo present but no GitHub origin — "
                                     "set the owner/repo (Overview → Update, "
                                     "or tell the foreman) and re-run; I'll "
                                     "wire the origin")
                    else:
                        ok, why = _safe_git_init(proj["path"])
                        if ok:
                            s["note"] = ("folder wasn't a git repo — "
                                         "initialised it for you; set the "
                                         "GitHub owner/repo (Overview → "
                                         "Update, or tell the foreman) and "
                                         "re-run to wire the origin")
                        else:
                            s["note"] = why
            elif s["id"] == "radar-onboard":
                # live verify + guide: re-read Issue Radar's registry from
                # disk (never the store — the lock is not reentrant).
                # Registration itself is the console's one-click route
                # (radar.register — locked, additive, verified); this step
                # verifies and points at it.
                repo = proj.get("repo") or {}
                status, note = _radar_check(repo.get("owner"),
                                            repo.get("repo"))
                s["status"], s["note"] = status, note
            else:
                s["status"] = "failed"
                s["note"] = "unknown step: %s" % s["id"]
            proj["updated"] = _now()
            results.append(s)
        if step_id and not results:
            raise ValueError("no such step: %s" % step_id)
        return results

    return store.save(mut)
