"""Issue Radar: one-click registration, crew provisioning, deregistration.

The workbench's writes into Issue Radar's territory are four — all locked,
idempotent and live-verified, and mirroring Issue Radar's own code so a
record it writes (or retires) is one Issue Radar accepts:

  1. register      — append the project's repo to Issue Radar's config.json,
     mirroring its add_connected_repo row shape. Never edits or reorders
     any other row or top-level config key.
  2. ensure_crew   — create ONE crew record under the repo's crew store,
     mirroring its create_crew (schema 1, its lock files, its c_<8hex> id
     mint, its name-uniqueness rule). Never edits or removes an existing crew.
  3. unregister    — remove the project's repo row from Issue Radar's
     config.json (only the matching row; every other row untouched),
     mirroring register's lock + live-verify discipline.
  4. retire_crews  — retire the repo's live crew records by setting
     ``retired_at`` (mirroring Issue Radar's own DELETE /crew — the record
     stays on disk, hidden from the crew list). Never deletes a record.

Issue Radar discovers crews by walking its connected repos and reading each
one's crews dir, so a repo connected + a crew record present is exactly what
makes it pick up issues (on the crew's idle clock). Everything else in this
module is read-only. Stdlib only — it never imports Issue Radar's backend.

Repo row shape (byte-for-byte Issue Radar's):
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


def unregister(owner, repo, lock_timeout=_LOCK_TIMEOUT):
    """Remove ``owner/repo`` from Issue Radar's registry — the inverse of
    :func:`register`. Locked read-modify-write under Issue Radar's own
    config lock; ONLY the matching row is removed, every other row and
    every other top-level config key untouched. Idempotent: an absent row
    is reported as ``absent`` (never an error). Live-verified after the
    write. Unlike register this needs no ``doc``/permissions lookup — a
    removal writes no permissions. Raises ValueError with a human note on
    refusal (missing owner/repo, unparsable config, lock timeout)."""
    owner = (owner or "").strip()
    repo = (repo or "").strip()
    if not owner or not repo:
        raise ValueError("owner and repo are required — set the project's "
                         "GitHub owner/repo first (Overview → Update)")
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
            kept = [r for r in repos
                    if not (isinstance(r, dict) and _same_repo(r, owner, repo))]
            if len(kept) != len(repos):
                cfg["repos"] = kept
                _write_config(cfg)
                action = "removed"
            else:
                action = "absent"
    except LockTimeout as e:
        raise ValueError(str(e))
    # live verify: a fresh re-read must NOT show the row (outside the
    # lock — the write is atomic)
    rows = connected_rows()
    verified = not any(_same_repo(r, owner, repo) for r in rows)
    if not verified:
        raise ValueError("removed %s/%s from Issue Radar's config but the "
                         "re-read still shows it — check Issue Radar's "
                         "data dir" % (owner, repo))
    note = ("%s/%s is no longer in Issue Radar's registry (%s)"
            % (owner, repo, action))
    return {"ok": True, "owner": owner, "repo": repo, "action": action,
            "verified": True, "note": note}


# --- read-only crew discovery ---------------------------------------------------

def _read_crew_records(owner, repo):
    """Every well-shaped crew record for ``owner/repo`` — retired included
    — as plain dicts. Never writes; absent app/dir = [] (never an error)."""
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
            "retired_at": rec.get("retired_at"),
        })
    return out


def list_crews(owner, repo, include_retired=False):
    """Read-only: the crews Issue Radar runs on ``owner/repo``.

    Live (non-retired) crews only by default — Issue Radar's own crew view
    lists "non-retired crews" (crew_routes' ``_handle_crews_list``). Radar's
    retire route keeps the record on disk (DELETE /crew retires; the record
    survives), so retired records are visible here only via
    ``include_retired=True`` or :func:`retired_crew_count`. Never writes;
    absent app/dir = [] (never an error)."""
    recs = _read_crew_records(owner, repo)
    if include_retired:
        return recs
    return [c for c in recs if not c.get("retired_at")]


def retired_crew_count(owner, repo):
    """Read-only: how many RETIRED crew records Issue Radar keeps for
    ``owner/repo``. list_crews hides them (as Radar's own crew list does);
    this is the honest count for the console's note."""
    return sum(1 for c in _read_crew_records(owner, repo)
               if c.get("retired_at"))


# --- crew provisioning (mirrors Issue Radar's create_crew) ----------------------
#
# The workbench's writes into a repo's crew store are creating ONE crew
# record (so Issue Radar has something to run on that repo) and retiring
# the live ones on deregistration (records kept on disk). Creation mirrors
# Issue Radar's own crew_store_records.create_crew in shape: same schema,
# same default fields, the same lock files taken in the same order (the
# repo's _create.lock, then the data-home crew-id-mint.lock inside it), the
# same c_<8hex> id mint, the same name-uniqueness rule. It never edits or
# removes an existing crew. Stdlib only — it does not import Issue Radar's
# backend.

#: crew_store_records.CREW_SCHEMA — the workbench writes schema-1 records.
CREW_SCHEMA = 1

#: crew_store_records._DEFAULT_CREW — the fields a fresh crew carries.
#: Issue Radar's reader back-fills any that are missing, but writing them
#: keeps the record whole and self-describing.
_CREW_DEFAULTS = {
    "labels": [],
    "auto_resolve_conflicts": True,
    "auto_merge": True,
    "unattended": True,
    "max_open": 3,
    "agent": "kirocrew",
    "model": "",
    "triage_model": "",
    "model_held": False,
    "extra_prompt": "",
    "worktree_root": "",
    "enabled": True,
    "paused_reason": "",
}

#: crew_store_records.NAME_POOL — galaxy names Issue Radar suggests. An
#: auto-picked crew name is drawn from this pool (first unused), so a
#: workbench-created crew reads like one created inside Issue Radar.
_CREW_NAME_POOL = (
    "Andromeda", "Bode", "Butterfly", "Carina", "Cigar", "Cocoon", "Draco",
    "Fireworks", "Fornax", "Grus", "Hoag", "Leo", "Mayall", "Medusa",
    "Pinwheel", "Porpoise", "Sculptor", "Sombrero", "Spindle", "Tadpole",
    "Triangulum", "Tucana", "Ursa", "Whirlpool",
)

_MINT_TRIES = 8  # crew_store_records._CREW_ID_MINT_TRIES


class _file_lock:
    """Exclusive advisory lock on ONE file, stdlib-only (msvcrt on Windows,
    fcntl elsewhere), bounded retry then an honest error — never an indefinite
    hang. Mirrors Issue Radar's platform_compat.file_lock discipline without
    importing it. Nestable: a caller takes the repo lock, then the mint lock
    inside it (Issue Radar's order), as two independent instances."""

    def __init__(self, path, timeout=_LOCK_TIMEOUT):
        self.path = path
        self.timeout = timeout
        self._fd = None

    def __enter__(self):
        parent = os.path.dirname(self.path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        try:
            self._fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        except OSError as e:
            raise LockTimeout("cannot open lock %s: %s" % (self.path, e))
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
                        "another crew write holds %s — try again in a moment"
                        % os.path.basename(self.path))
                time.sleep(0.05)

    def _lock_once(self):
        os.lseek(self._fd, 0, os.SEEK_SET)  # lock byte 0, as Radar does
        try:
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


def _crews_dir(owner, repo):
    """<data>/repos/<owner>/<repo>/crews — crew_store_records.crews_dir's
    layout (the location itself; this does not create it)."""
    return os.path.join(radar_data_dir(), "repos", owner, repo, "crews")


def _create_lock_path(owner, repo):
    """The ONE repo-wide lock every crew-record write takes
    (crew_store_records._records_lock_path)."""
    return os.path.join(_crews_dir(owner, repo), "_create.lock")


def _mint_lock_path():
    """The data-home-wide lock around minting a crew id
    (crew_store_records._mint_lock)."""
    return os.path.join(radar_data_dir(), "crew-id-mint.lock")


def _now_iso():
    """UTC microsecond timestamp with a Z suffix — Issue Radar's
    store._now_iso shape, so a workbench-created crew sorts like a native
    one. Lazy import: this module stays import-cheap."""
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(
        timespec="microseconds").replace("+00:00", "Z")


def _atomic_write_json(path, obj):
    """Atomic replace — same shape as Issue Radar's atomic_write: utf-8,
    indent=2, no trailing newline."""
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=parent or ".", prefix="crew-",
                               suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(obj, indent=2))
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _read_crew_names(owner, repo):
    """The names already held in the repo (retired included — Issue Radar's
    taken_names rule). Tolerant: unreadable/malformed files are skipped."""
    base = _crews_dir(owner, repo)
    taken = set()
    if not os.path.isdir(base):
        return taken
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return taken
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
        if isinstance(rec, dict):
            taken.add(str(rec.get("name") or ""))
    return taken


def _crew_id_taken(crew_id):
    """Whether any repo's crew record holds crew_id — crew_store_records.
    _crew_id_in_use's glob over the data home. (Its crew-log slot check is
    Issue Radar's own and is not reachable from here; the record glob is the
    real collision guard, and a 32-bit random id makes a clash improbable
    regardless.)"""
    import glob as _glob
    root = radar_data_dir()
    for pat in (
        os.path.join(root, "repos", "*", "*", "crews", crew_id + ".json"),
        os.path.join(root, "@providers", "*", "*", "repos", "*", "*",
                     "crews", crew_id + ".json"),
    ):
        if _glob.glob(pat):
            return True
    return False


def _mint_crew_id():
    """c_ + 8 hex, unused across this data home (crew_store_records.
    _mint_crew_id). Called under the mint lock."""
    import secrets
    for _ in range(_MINT_TRIES):
        cid = "c_" + secrets.token_hex(4)
        if not _crew_id_taken(cid):
            return cid
    raise ValueError("could not mint an unused crew id")


def _pick_crew_name(taken, seed=""):
    """The first unused pool name. Radar's names are per-repo, so without a
    seed every fresh repo grabs pool[0] and a bulk import stands up a fleet
    of identically-named crews. ``seed`` (the owner/repo slug) rotates the
    starting offset — hashed, not summed, so sibling folders distribute
    evenly over the pool; the same slug always rotates the same way, so
    re-runs stay deterministic. Raises honestly if the pool is spent — a
    repo will not carry 24 crews."""
    import hashlib  # local: only the name picker needs it
    pool = _CREW_NAME_POOL
    if seed:
        start = int(hashlib.sha256(seed.encode("utf-8")).hexdigest(),
                    16) % len(pool)
    else:
        start = 0
    for i in range(len(pool)):
        n = pool[(start + i) % len(pool)]
        if n not in taken:
            return n
    raise ValueError("Issue Radar's crew-name pool is exhausted for this "
                     "repo — set a crew name on the project (radar.crew)")


def create_crew(owner, repo, name=None):
    """Create ONE crew for owner/repo in Issue Radar's crew store, mirroring
    Issue Radar's create_crew: locked (repo _create.lock, then the data-home
    mint lock, in that order), name-unique, c_<8hex> id, schema-1 record,
    live-verified after the write. Raises ValueError with a human note on
    refusal. Never touches an existing crew. ``doc`` is unused (kept for
    signature parity with register); this function never touches the store."""
    owner = (owner or "").strip()
    repo = (repo or "").strip()
    if not owner or not repo:
        raise ValueError("owner and repo are required — set the project's "
                         "GitHub owner/repo first (Overview → Update)")
    name = (name or "").strip()
    cid = None
    try:
        with _file_lock(_create_lock_path(owner, repo)):
            with _file_lock(_mint_lock_path()):
                taken = _read_crew_names(owner, repo)
                if not name:
                    name = _pick_crew_name(taken, seed=owner + "/" + repo)
                if name in taken:
                    raise ValueError("a crew named %r already exists in this "
                                     "repo — pick another name" % name)
                cid = _mint_crew_id()
                record = dict(_CREW_DEFAULTS)
                record.update({
                    "schema": CREW_SCHEMA,
                    "id": cid,
                    "name": name,
                    "avatar_seed": name,
                    "avatar_variant": None,
                    "slot_key": "crew-%s" % cid,
                    "created_at": _now_iso(),
                    "retired_at": None,
                })
                _atomic_write_json(
                    os.path.join(_crews_dir(owner, repo), cid + ".json"),
                    record)
    except LockTimeout as e:
        raise ValueError(str(e))
    # live verify: re-read what we just wrote (outside the lock — the write
    # is atomic)
    back = None
    if cid:
        try:
            with open(os.path.join(_crews_dir(owner, repo), cid + ".json"),
                      "r", encoding="utf-8-sig") as f:
                back = json.load(f)
        except (OSError, ValueError):
            back = None
    if not isinstance(back, dict) or back.get("id") != cid:
        raise ValueError("wrote crew %s to Issue Radar's store but the "
                         "re-read does not show it — check Issue Radar's "
                         "data dir" % cid)
    return {"ok": True, "owner": owner, "repo": repo, "id": cid,
            "name": name, "verified": True,
            "note": "crew %r is in Issue Radar for %s/%s — it picks up "
                    "issues on its idle clock" % (name, owner, repo)}


def ensure_crew(owner, repo, preferred_name=""):
    """Ensure owner/repo has a LIVE crew Issue Radar can run. Idempotent:
    - preferred_name matches an existing live crew -> reuse it
    - live crews already exist and no preferred_name -> reuse the first
    - otherwise create one (preferred_name, else an unused pool name)
    Retired crews are never reused: a retired crew does not work issues, so
    a repo whose crews were all retired gets a fresh one on the next run.
    A preferred name held only by retired records falls back to the next
    unused pool name — the name is still taken (Radar's taken_names rule
    includes retired crews), but the one-click contract is "stand up one
    crew", not "use that exact name". Returns {"ok", "owner", "repo", "id",
    "name", "action", "verified", "note"} with action "created" or
    "already". Raises ValueError on refusal. Never removes or edits an
    existing crew."""
    owner = (owner or "").strip()
    repo = (repo or "").strip()
    preferred_name = (preferred_name or "").strip()
    if not owner or not repo:
        raise ValueError("owner and repo are required — set the project's "
                         "GitHub owner/repo first (Overview → Update)")
    existing = list_crews(owner, repo)
    if preferred_name:
        for c in existing:
            if (c.get("name") or "") == preferred_name:
                return {"ok": True, "owner": owner, "repo": repo,
                        "id": c.get("id"), "name": c.get("name"),
                        "action": "already", "verified": True,
                        "note": "crew %r already runs on %s/%s"
                                % (preferred_name, owner, repo)}
        # not live. The preferred name may still be HELD by a retired
        # record — Radar's taken_names rule includes retired crews. Fall
        # back to the next unused pool name instead of refusing: the
        # one-click contract is "stand up one crew", not "use that name".
        name = preferred_name
        if name in _read_crew_names(owner, repo):
            name = None
        out = create_crew(owner, repo, name)
        out["action"] = "created"
        return out
    if existing:
        c = existing[0]
        return {"ok": True, "owner": owner, "repo": repo,
                "id": c.get("id"), "name": c.get("name") or "",
                "action": "already", "verified": True,
                "note": "a crew (%s) already runs on %s/%s"
                        % (c.get("name") or "unnamed", owner, repo)}
    out = create_crew(owner, repo, None)
    out["action"] = "created"
    return out


def retire_crews(owner, repo):
    """Retire the LIVE crew records for owner/repo — mirroring Issue
    Radar's own DELETE /crew, which RETIRES rather than deletes: each live
    record gets ``retired_at`` set (the record stays on disk, hidden from
    the crew list). Locked under the repo's crew-record write lock
    (_create_lock_path — the same one every crew write takes); no mint
    lock is needed (no id is minted). Live-verified after the write: a
    fresh read must show NO live crews for the repo. Idempotent: crews
    already retired are left alone; a repo with no crews on disk is an
    honest no-op. Raises ValueError with a human note on refusal. Never
    deletes a record; never touches another repo's crews."""
    owner = (owner or "").strip()
    repo = (repo or "").strip()
    if not owner or not repo:
        raise ValueError("owner and repo are required — set the project's "
                         "GitHub owner/repo first (Overview → Update)")
    base = _crews_dir(owner, repo)
    if not os.path.isdir(base):
        # nothing on disk to retire — honest no-op, no stray artifacts
        return {"ok": True, "owner": owner, "repo": repo, "retired": [],
                "count": 0, "verified": True,
                "note": "no crews on disk for %s/%s — nothing to retire"
                        % (owner, repo)}
    retired = []
    try:
        with _file_lock(_create_lock_path(owner, repo)):
            try:
                names = sorted(os.listdir(base))
            except OSError:
                names = []
            for name in names:
                if not name.endswith(".json"):
                    continue
                cid = name[:-len(".json")]
                if not CREW_ID_RE.match(cid):
                    continue
                path = os.path.join(base, name)
                try:
                    with open(path, "r", encoding="utf-8-sig") as f:
                        rec = json.load(f)
                except (OSError, ValueError):
                    continue
                if not isinstance(rec, dict):
                    continue
                if rec.get("retired_at"):
                    continue  # already retired — leave it alone
                rec["retired_at"] = _now_iso()
                _atomic_write_json(path, rec)
                retired.append(rec.get("name") or cid)
    except LockTimeout as e:
        raise ValueError(str(e))
    # live verify: a fresh read must show NO live crews for the repo
    # (outside the lock — the writes are atomic)
    live = list_crews(owner, repo)
    verified = not live
    if not verified:
        raise ValueError("retired the crews for %s/%s but the re-read still "
                         "shows live crews — check Issue Radar's data dir"
                         % (owner, repo))
    note = ("retired %d crew%s for %s/%s — record%s kept on disk, hidden "
            "from the crew list" % (len(retired), "" if len(retired) == 1 else "s",
                                    owner, repo, "" if len(retired) == 1 else "s"))
    return {"ok": True, "owner": owner, "repo": repo, "retired": retired,
            "count": len(retired), "verified": verified, "note": note}