"""Issue Radar: one-click registration + read-only crew discovery.

The workbench's ONLY write into Issue Radar's territory is registering a
project's repo in Issue Radar's ``config.json`` — a locked, additive,
read-modify-write that mirrors Issue Radar's own ``add_connected_repo``
row shape exactly (contracts.md §2). It never deletes, edits, or reorders
any other row, never touches other top-level config keys, and is
idempotent. Everything else in this module is read-only. Stdlib only.

Row shape (byte-for-byte Issue Radar's):
    {"owner", "repo", "provider": "github", "host": "github.com",
     "enabled": true, "permissions": {admin, maintain, push, pull, triage} | null}
"""
import json
import os
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

# Issue Radar mints crew ids as c_ + 8 hex chars (crew_store_records._CREW_ID_RE)
CREW_ID_RE = re.compile(r"^c_[0-9a-f]{8}$")

_LOCK_TIMEOUT = 15.0    # seconds to wait for Issue Radar's config lock
_PERM_TIMEOUT = 15      # seconds for the GitHub permissions lookup
_ROW = ("owner", "repo", "provider", "host", "enabled", "permissions")


# --- paths --------------------------------------------------------------------

def radar_data_dir():
    """Issue Radar's data dir: $KIROCREW_HOME (default ~/.kiro/crew)/apps/
    issue-radar/data — the same convention the whole app family uses."""
    crew_home = os.environ.get("KIROCREW_HOME") or os.path.join(
        os.path.expanduser("~"), ".kiro", "crew")
    return os.path.join(crew_home, "apps", "issue-radar", "data")


def config_path():
    return os.path.join(radar_data_dir(), "config.json")


def _lock_path():
    return os.path.join(radar_data_dir(), "config.json.lock")


# --- config lock (the same file Issue Radar's own _config_lock holds) ---------

class LockTimeout(Exception):
    pass


class _config_lock:
    """Exclusive lock on Issue Radar's config.json.lock, held across a
    read→mutate→atomic-write. Issue Radar serialises its config RMW the
    same way, so a workbench registration can never interleave with one
    of its connects/settings writes. Stdlib-only locking: msvcrt on
    Windows, fcntl elsewhere; a bounded retry, then an honest error —
    never an indefinite hang."""

    def __init__(self, timeout=_LOCK_TIMEOUT):
        self.timeout = timeout
        self._fd = None

    def __enter__(self):
        d = radar_data_dir()
        os.makedirs(d, exist_ok=True)
        lp = _lock_path()
        try:
            self._fd = os.open(lp, os.O_RDWR | os.O_CREAT, 0o600)
        except OSError as e:
            raise LockTimeout("cannot open Issue Radar's config lock: %s" % e)
        deadline = time.time() + self.timeout
        while True:
            try:
                self._lock_once()
                return self
            except OSError:
                if time.time() >= deadline:
                    os.close(self._fd)
                    self._fd = None
                    raise LockTimeout(
                        "Issue Radar holds its config lock (another "
                        "connect/settings write is in flight) — try again "
                        "in a moment")
                time.sleep(0.05)

    def _lock_once(self):
        try:
            os.lseek(self._fd, 0, os.SEEK_SET)  # lock byte 0, as Radar does
            import msvcrt  # Windows
            msvcrt.locking(self._fd, msvcrt.LK_NBLCK, 1)
        except ImportError:
            import fcntl
            fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def __exit__(self, *exc):
        if self._fd is None:
            return False
        try:
            try:
                import msvcrt
                msvcrt.locking(self._fd, msvcrt.LK_UNLCK, 1)
            except ImportError:
                import fcntl
                fcntl.flock(self._fd, fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            os.close(self._fd)
            self._fd = None


# --- config read / write -------------------------------------------------------

def read_config():
    """Issue Radar's config.json as a dict — ``{}`` when the file is
    absent (registration may create it), ``None`` when present but
    missing/malformed/not-an-object (registration must REFUSE to touch
    a config it cannot parse)."""
    p = config_path()
    if not os.path.exists(p):
        return {}
    try:
        with open(p, "r", encoding="utf-8-sig") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        return None
    return cfg if isinstance(cfg, dict) else None


def _write_config(cfg):
    """Atomic replace — same shape as Issue Radar's write_config:
    utf-8, indent=2, no trailing newline."""
    p = config_path()
    d = os.path.dirname(p)
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix="config-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(cfg, indent=2))
        os.replace(tmp, p)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def connected_rows():
    """Issue Radar's connected-repos list (read-only), or [] when the
    app/config is absent or malformed — Radar-off-tolerant, same rule as
    the live verify."""
    cfg = read_config()
    if not isinstance(cfg, dict):
        return []
    repos = cfg.get("repos")
    return [r for r in repos if isinstance(r, dict)] \
        if isinstance(repos, list) else []


def _same_repo(entry, owner, repo):
    """GitHub identity, case-insensitive (Issue Radar's own rule for
    github: the first spelling connected stays the stored one). A
    missing provider/host means github/github.com (Issue Radar's
    defaults); an explicit other provider/host is not this repo."""
    provider = (entry.get("provider") or "github").strip().lower()
    host = (entry.get("host") or "github.com").strip().lower()
    if provider != "github" or host not in ("", "github.com"):
        return False
    return ((entry.get("owner") or "").strip().lower() == owner.lower()
            and (entry.get("repo") or "").strip().lower() == repo.lower())


# --- permissions (best-effort, live GitHub API) --------------------------------

def _permissions(doc, owner, repo):
    """(perms|None, note) — the caller's permission object from GitHub's
    GET /repos/{o}/{r} (the same field Issue Radar badges on). Never
    fatal: a row without permissions is exactly what Issue Radar itself
    stores when the lookup fails. ``doc`` is the workbench store document
    (token source) — never re-loads the store."""
    import github
    token = github._token(doc)
    if not token:
        return None, ("no github token — registered without a permissions "
                      "badge (Issue Radar refreshes it on its next connect)")
    url = "https://api.github.com/repos/%s/%s" % (
        urllib.parse.quote(owner), urllib.parse.quote(repo))
    req = urllib.request.Request(url, headers={
        "Authorization": "token " + token,
        "Accept": "application/vnd.github+json",
        "User-Agent": "si-crewapp-workbench"})
    try:
        with urllib.request.urlopen(req, timeout=_PERM_TIMEOUT) as r:
            body = json.loads(r.read())
    except Exception as e:  # noqa: BLE001 — any failure rides in the note
        return None, ("github permissions lookup failed (%s) — registered "
                      "without a badge" % e)
    perms = body.get("permissions") if isinstance(body, dict) else None
    if not isinstance(perms, dict):
        return None, ("github returned no permissions field — registered "
                      "without a badge")
    out = {k: bool(v) for k, v in perms.items()
           if k in ("admin", "maintain", "push", "pull", "triage")}
    return (out or None), None


# --- the one-click registration ------------------------------------------------

def register(doc, owner, repo, lock_timeout=_LOCK_TIMEOUT):
    """Put ``owner/repo`` into Issue Radar's registry — the one-click
    "hey it's in issue radar now". Locked, additive read-modify-write
    under Issue Radar's own config lock:

    - row absent  -> append it in Issue Radar's exact row shape
    - row present, disabled -> re-enable it (that row only)
    - row present, enabled -> left as-is; permissions refreshed when a
      fresh lookup succeeded (Issue Radar's own reconnect behaviour)
    - every other row and every other top-level config key untouched.

    Idempotent; live-verified after the write. ``doc`` is the workbench
    store document (github token source) — this function never touches
    the workbench store. Raises ValueError with a human note on refusal
    (missing owner/repo, unparsable config, lock timeout); network
    trouble on the permissions lookup is never fatal."""
    owner = (owner or "").strip()
    repo = (repo or "").strip()
    if not owner or not repo:
        raise ValueError("owner and repo are required — set the project's "
                         "GitHub owner/repo first (Overview → Update)")
    perms, perm_note = _permissions(doc, owner, repo)
    try:
        with _config_lock(lock_timeout):
            cfg = read_config()
            if cfg is None:
                raise ValueError("Issue Radar's config.json exists but "
                                 "can't be parsed — refusing to touch it; "
                                 "fix it inside Issue Radar first")
            repos = cfg.get("repos")
            if repos is None:
                repos = []
            if not isinstance(repos, list):
                raise ValueError("Issue Radar's config.json 'repos' is not "
                                 "a list — refusing to touch it")
            existing = next((r for r in repos if isinstance(r, dict)
                             and _same_repo(r, owner, repo)), None)
            if existing is None:
                repos.append({"owner": owner, "repo": repo,
                              "provider": "github", "host": "github.com",
                              "enabled": True, "permissions": perms})
                action = "appended"
            else:
                if existing.get("enabled") is False:
                    existing["enabled"] = True
                    action = "re-enabled"
                elif perms is not None:
                    existing["permissions"] = perms
                    action = "permissions-refreshed"
                else:
                    action = "already-connected"
            cfg["repos"] = repos
            _write_config(cfg)
    except LockTimeout as e:
        raise ValueError(str(e))
    # live verify: re-read what we just wrote (outside the lock — a
    # plain re-read; the write is atomic)
    rows = connected_rows()
    verified = any(_same_repo(r, owner, repo) for r in rows)
    if not verified:
        raise ValueError("wrote %s/%s to Issue Radar's config but the "
                         "re-read does not show it — check Issue Radar's "
                         "data dir" % (owner, repo))
    note = ("%s/%s is in Issue Radar's registry (%s)%s" % (
        owner, repo, action,
        ("; " + perm_note) if perm_note else ""))
    return {"ok": True, "owner": owner, "repo": repo, "action": action,
            "verified": True, "permissions": perms,
            "permissions_note": perm_note, "note": note}


# --- read-only crew discovery ---------------------------------------------------

def list_crews(owner, repo):
    """Read-only: the crews Issue Radar runs on ``owner/repo`` —
    ``<data>/repos/<owner>/<repo>/crews/*.json`` with ids matching the
    crew-id shape. Never writes; absent app/dir/config = [] (never an
    error)."""
    owner = (owner or "").strip()
    repo = (repo or "").strip()
    if not owner or not repo:
        return []
    base = os.path.join(radar_data_dir(), "repos", owner, repo, "crews")
    if not os.path.isdir(base):
        return []
    out = []
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return []
    for name in names:
        if not name.endswith(".json"):
            continue
        cid = name[:-len(".json")]
        if not CREW_ID_RE.match(cid):
            continue
        try:
            with open(os.path.join(base, name), "r",
                      encoding="utf-8-sig") as f:
                rec = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(rec, dict):
            continue
        out.append({
            "id": rec.get("id") or cid,
            "name": rec.get("name") or "",
            "agent": rec.get("agent") or "",
            "model": rec.get("model") or "",
            "enabled": rec.get("enabled", True),
            "max_open": rec.get("max_open"),
        })
    return out