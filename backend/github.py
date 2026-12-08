"""GitHub API helpers (rescued from bridge.py/ledger.py before the beads
removal): token file reading, identity discovery, repo ensure/state.

Stdlib only. Takes the store DOCUMENT (not the store) where a caller might
already hold it — the store lock is not reentrant, so a caller running
inside a store.save() mutate must never re-load.
"""
import json
import os
import urllib.error
import urllib.parse
import urllib.request


def _token(doc):
    import api as _api  # local import to avoid a cycle at module load
    tf = doc["settings"]["github"].get("token_file", "github-token")
    p = os.path.join(_api._DATA_DIR, tf)
    if os.path.exists(p):
        return open(p, "r", encoding="utf-8").read().strip()
    return None


def identity(store):
    """Discover the authenticated GitHub user and their organisations with
    the stored token (GET /user + GET /user/orgs — read-only). No token ->
    ValueError (the route turns it into a 400 with the authorize hint);
    API failures -> RuntimeError (route maps to 502). Never caches: the
    org list is fetched fresh so Settings always reflects reality."""
    doc = store.load()
    token = _token(doc)
    if not token:
        raise ValueError("no github token — Settings → GitHub: run "
                         "'Authorize GitHub' (OAuth) or paste one into "
                         "'Install token' (the Token file field is the "
                         "file's NAME, not the token)")
    hdr = {"Authorization": "token " + token,
           "Accept": "application/vnd.github+json",
           "User-Agent": "si-crewapp-workbench"}

    def _get(url):
        req = urllib.request.Request(url, headers=hdr)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read())
        except Exception as e:  # noqa: BLE001 — surface, never swallow
            raise RuntimeError("github api failed: %s" % e)

    me = _get("https://api.github.com/user")
    orgs = _get("https://api.github.com/user/orgs?per_page=100")
    login = (me.get("login") or "").strip()
    return {
        "login": login,
        "name": (me.get("name") or "").strip() or login,
        "orgs": [(o.get("login") or "").strip() for o in orgs
                 if (o.get("login") or "").strip()],
    }


def ensure_repo(doc, owner, name):
    """Make the GitHub side real: create ``owner/name`` if it doesn't exist
    yet (POST /user/repos when the owner is the authenticated user, else
    POST /orgs/{owner}/repos — a personal repo of someone else can't be
    created by you anyway). Idempotent: a 422 "name already exists" counts
    as success. The repo is created PRIVATE and EMPTY (auto_init off) so a
    local push fast-forwards cleanly; flip the visibility on github.com if
    you meant otherwise. Takes the store DOCUMENT, not the store: the store
    lock is not reentrant, so a caller running inside a store.save() mutate
    must never re-load. Returns (ok, human note)."""
    token = _token(doc)
    if not token:
        return False, ("no github token — Settings → GitHub: run 'Authorize "
                       "GitHub' (or paste one under 'Install token'), then "
                       "re-run git-baseline")
    hdr = {"Authorization": "token " + token,
           "Accept": "application/vnd.github+json",
           "User-Agent": "si-crewapp-workbench",
           "Content-Type": "application/json"}

    def _call(req):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read() or b"{}")
            except Exception:  # noqa: BLE001 — body is best-effort
                return e.code, {}
        except Exception as e:  # noqa: BLE001 — surface, never silent
            return None, {"message": str(e)}

    # who am I? decides user vs org endpoint (case-insensitive, as GitHub)
    st, me = _call(urllib.request.Request(
        "https://api.github.com/user", headers=hdr))
    login = (me.get("login") or "") if isinstance(me, dict) else ""
    if st != 200 or not login:
        return False, ("github api /user failed (HTTP %s) — cannot tell "
                       "whether %s is you or an organisation" % (st, owner))
    if owner.lower() == login.lower():
        url = "https://api.github.com/user/repos"
    else:
        url = "https://api.github.com/orgs/%s/repos" % urllib.parse.quote(owner)
    st, body = _call(urllib.request.Request(
        url, data=json.dumps({"name": name, "private": True,
                              "auto_init": False}).encode(),
        headers=hdr, method="POST"))
    if st == 201:
        return True, "repo %s/%s created on GitHub (private)" % (owner, name)
    if st == 422:
        errs = body.get("errors") if isinstance(body, dict) else None
        msg = ""
        if isinstance(errs, list) and errs:
            msg = str(errs[0].get("message", ""))
        if "already exists" in msg.lower():
            return True, "repo %s/%s already exists on GitHub — reusing" % (
                owner, name)
        return False, "github repo create failed: %s" % (
            msg or (body.get("message") if isinstance(body, dict) else "")
            or "HTTP 422")
    return False, "github repo create failed (HTTP %s): %s" % (
        st, body.get("message", "") if isinstance(body, dict) else "")


def github_repo_state(doc, owner, name):
    """Read-only: does ``owner/name`` exist on GitHub? Returns
    ("exists" | "missing" | "unknown", reason). "missing" is only
    trustworthy WITH a token — without one a private repo is
    indistinguishable from a 404, so that case reports "unknown"."""
    token = _token(doc)
    hdr = {"Accept": "application/vnd.github+json",
           "User-Agent": "si-crewapp-workbench"}
    if token:
        hdr["Authorization"] = "token " + token
    url = "https://api.github.com/repos/%s/%s" % (
        urllib.parse.quote(owner), urllib.parse.quote(name))
    try:
        with urllib.request.urlopen(
                urllib.request.Request(url, headers=hdr), timeout=10) as r:
            if r.status == 200:
                return "exists", "https://github.com/%s/%s" % (owner, name)
            return "unknown", "github returned HTTP %s" % r.status
    except urllib.error.HTTPError as e:
        if e.code == 404:
            if token:
                return "missing", "github says 404"
            return "unknown", ("no github token — a private repo is "
                               "invisible without one")
        if e.code in (401, 403):
            return "unknown", ("github rejected the stored token (HTTP %s) "
                               "— re-authorize in Settings → GitHub"
                               % e.code)
        return "unknown", "github returned HTTP %s" % e.code
    except Exception as e:  # noqa: BLE001 — surface, never silent
        return "unknown", str(e)
