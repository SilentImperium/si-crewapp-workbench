"""The Library as a created project: a git repo of its own.

backend/library.py owns the library domain (items, loadouts, filters); this
module owns the git side that replaced snapshots. Every library change is
committed — and pushed — into ``library-repo/`` (under the app data dir),
which is wired to a GitHub repo of its own.

Repo layout:
    items/<slug>.json      one file per item — the full item record
    loadouts/<slug>.json   one file per loadout — the full record
    README.md               what this repo is

Stdlib only, same git conventions as projects._bootstrap_git: non-interactive
(GIT_TERMINAL_PROMPT=0), never destructive, no force-push. Creating the
GitHub side needs the stored API token (github.ensure_repo); pushing needs
the operator's git credentials (the Settings token is for the API, not git)
— a failed push is recorded in ``library.repo.last_sync``, never fatal.
"""
import json
import os
import re
import subprocess
import time

import github

LOCAL_DIR = "library-repo"
DEFAULT_REPO = "si-workbench-library"
PUSH_TIMEOUT = 120   # seconds; a hung push must not wedge the route table


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _slug(s):
    return re.sub(r"[^a-z0-9._-]+", "-", (s or "").lower()).strip("-") or "x"


def local_path(data_dir):
    return os.path.join(data_dir, LOCAL_DIR)


def _repo_rec(doc):
    return (doc.get("library") or {}).get("repo") or None


def _run(path, *args, timeout=None):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    return subprocess.run(["git"] + list(args), cwd=path, env=env,
                          capture_output=True, text=True, timeout=timeout)


def _err(r):
    return (r.stderr or r.stdout or "").strip()[:300]


# --- file materialisation ---------------------------------------------------

_README = """# SI Workbench — library repo

The workbench library (items + loadouts) as a versioned project. Every
library change is committed here by the workbench and pushed to GitHub.
Do not edit by hand — the workbench rewrites these files on every change.

    items/<slug>.json      one file per item (the full record)
    loadouts/<slug>.json   one file per loadout (the full record)
"""


def _write_files(doc, path):
    """Mirror the library's items/loadouts into the repo folder; prune files
    whose record is gone. Pure file work — safe anywhere."""
    lib = doc.get("library") or {}
    items_dir = os.path.join(path, "items")
    los_dir = os.path.join(path, "loadouts")
    os.makedirs(items_dir, exist_ok=True)
    os.makedirs(los_dir, exist_ok=True)

    keep = {}
    for sub, recs in (("items", lib.get("items") or {}),
                      ("loadouts", lib.get("loadouts") or {})):
        d = os.path.join(path, sub)
        for rid, rec in recs.items():
            fp = os.path.join(d, _slug(rid) + ".json")
            with open(fp, "w", encoding="utf-8") as f:
                json.dump(rec, f, indent=2, sort_keys=True)
                f.write("\n")
            keep[fp] = True
        # prune stale files (a deleted item must not linger in the repo)
        for name in os.listdir(d):
            fp = os.path.join(d, name)
            if name.endswith(".json") and fp not in keep:
                os.remove(fp)
    with open(os.path.join(path, "README.md"), "w", encoding="utf-8") as f:
        f.write(_README)


def _commit(path, message):
    """Stage everything and commit if there is something to commit.
    Returns (ok, short_sha_or_None, note)."""
    r = _run(path, "add", "-A")
    if r.returncode != 0:
        return False, None, "git add failed: %s" % _err(r)
    st = _run(path, "status", "--porcelain")
    if st.returncode != 0:
        return False, None, "git status failed: %s" % _err(st)
    if not st.stdout.strip():
        return True, None, "no changes"
    r = _run(path, "commit", "-m", message)
    if r.returncode != 0:
        return False, None, "git commit failed: %s" % _err(r)
    sha = _run(path, "rev-parse", "--short", "HEAD").stdout.strip() or None
    return True, sha, "committed"


def _sync(path, doc, message):
    """write files -> commit -> push. Never raises; every failure becomes a
    note in the report."""
    try:
        _write_files(doc, path)
        ok, sha, note = _commit(path, message)
        if not ok:
            return {"configured": True, "committed": False, "commit": None,
                    "pushed": False, "note": note}
        branch = _run(path, "branch", "--show-current").stdout.strip() or "main"
        pushed, push_note = False, ""
        try:
            r = _run(path, "push", "-u", "origin", branch,
                     timeout=PUSH_TIMEOUT)
        except subprocess.TimeoutExpired:
            push_note = ("push timed out after %ds — git push needs git "
                         "credentials (the Settings token is for the API, "
                         "not for git)" % PUSH_TIMEOUT)
        except OSError as e:
            push_note = "push failed: %s" % e
        else:
            if r.returncode == 0:
                pushed = True
            else:
                push_note = "push failed: %s" % _err(r)
        return {"configured": True, "committed": bool(sha), "commit": sha,
                "pushed": pushed,
                "note": push_note or note}
    except OSError as e:
        return {"configured": True, "committed": False, "commit": None,
                "pushed": False, "note": "git failed: %s" % e}


# --- public surface -----------------------------------------------------------

def sync(store, data_dir, note=None):
    """Version one library change: files -> commit -> push. No-op while the
    library repo doesn't exist yet. Never raises — failures land in
    ``library.repo.last_sync`` and surface through status()."""
    doc = store.load()
    if not _repo_rec(doc):
        return {"configured": False}
    report = _sync(local_path(data_dir), doc,
                   "library: %s" % (note or "change"))
    _record(store, report)
    return report


def status(store, data_dir):
    """Read-only report for the UI / MCP: configured? wired? last sync?"""
    doc = store.load()
    rec = _repo_rec(doc)
    path = local_path(data_dir)
    if not rec:
        return {"configured": False, "local": path,
                "default_repo": DEFAULT_REPO}
    out = {"configured": True,
           "owner": rec.get("owner"), "repo": rec.get("repo"),
           "url": "https://github.com/%s/%s" % (rec.get("owner"),
                                               rec.get("repo")),
           "local": path,
           "local_exists": os.path.isdir(path),
           "is_git": os.path.isdir(os.path.join(path, ".git")),
           "created": rec.get("created"),
           "last_sync": rec.get("last_sync")}
    if out["is_git"]:
        try:
            head = _run(path, "log", "-1", "--format=%h %s", timeout=10)
            if head.returncode == 0 and head.stdout.strip():
                out["head"] = head.stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            pass
    return out


def ensure(store, data_dir, owner=None, repo=None):
    """Create the library as a project: the GitHub repo (via the stored
    token), the local git repo wired to it, then the first commit + push.
    Idempotent — safe to re-run after any partial state. Never destroys:
    an origin pointing elsewhere is refused, not overwritten."""
    doc = store.load()
    gh = (doc.get("settings") or {}).get("github") or {}
    owner = (owner or gh.get("default_owner") or "").strip()
    if not owner:
        raise ValueError("owner required — pass one, or set the default "
                         "owner in Settings → GitHub")
    name = (repo or "").strip() or DEFAULT_REPO
    url = "https://github.com/%s/%s.git" % (owner, name)

    ok, note = github.ensure_repo(doc, owner, name)
    if not ok:
        return {"ok": False, "note": note}

    path = local_path(data_dir)
    try:
        os.makedirs(path, exist_ok=True)
        if not os.path.isdir(os.path.join(path, ".git")):
            r = _run(path, "init")
            if r.returncode != 0:
                return {"ok": False, "note": "git init failed: %s" % _err(r)}
            # repo-local identity fallback: a commit must never fail just
            # because the machine has no global git user.name/user.email
            if _run(path, "config", "user.email").returncode != 0:
                _run(path, "config", "user.name", "SI Workbench")
                _run(path, "config", "user.email", "workbench@si.local")
        have = _run(path, "remote", "get-url", "origin")
        if have.returncode == 0 and have.stdout.strip() != url:
            return {"ok": False, "note": (
                "folder already has an origin remote (%s) — refusing to "
                "overwrite it" % have.stdout.strip())}
        if have.returncode != 0:
            r = _run(path, "remote", "add", "origin", url)
            if r.returncode != 0:
                return {"ok": False,
                        "note": "git remote failed: %s" % _err(r)}
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"ok": False, "note": "git setup failed: %s" % e}

    def mut(d):
        lib = d.setdefault("library", {})
        lib.setdefault("repo", {"owner": owner, "repo": name,
                                "baseline": "main", "created": _now()})
        return lib["repo"]
    store.save(mut)

    report = sync(store, data_dir, "initial import")
    # ok = the repo exists and is wired; the push outcome rides along in
    # report.pushed / report.note (a failed push is not a failed create)
    report["ok"] = True
    report["url"] = "https://github.com/%s/%s" % (owner, name)
    report["note"] = ("%s; %s" % (note, report["note"])
                      if report.get("note") else note)
    return report


def _record(store, report):
    """Stamp library.repo.last_sync. Recording must never break a change,
    so a failure here is swallowed (the report itself is still returned)."""
    def mut(d):
        rec = d["library"].setdefault("repo", {})
        rec["last_sync"] = {"ts": _now(),
                            "commit": report.get("commit"),
                            "pushed": bool(report.get("pushed")),
                            "note": report.get("note") or None}
        return rec
    try:
        store.save(mut)
    except Exception:  # noqa: BLE001
        pass
