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


def _health_fetch(url, headers, timeout):
    """One read-only probe for token_health: returns (status, headers,
    body) and NEVER raises — a network failure comes back as status None
    so 'can't check' stays a distinct state from 'rejected'."""
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            try:
                body = json.loads(r.read() or b"{}")
            except Exception:  # noqa: BLE001 — body is best-effort
                body = {}
            return r.status, {k.lower(): v for k, v in r.headers.items()}, \
                body
    except urllib.error.HTTPError as e:
        try:
            hdrs = {k.lower(): v for k, v in e.headers.items()}
        except Exception:  # noqa: BLE001 — headers are best-effort
            hdrs = {}
        try:
            body = json.loads(e.read() or b"{}")
        except Exception:  # noqa: BLE001 — body is best-effort
            body = {}
        return e.code, hdrs, body
    except Exception as e:  # noqa: BLE001 — unreachable is a state
        return None, {}, {"message": str(e)}


def token_health(doc, fetch=None):
    """Read-only: is the STORED token still accepted by GitHub? Settings'
    token card asks this so an expired or revoked token is NAMED instead
    of silently 401-ing every later call. States: missing (no file),
    valid (GET /user says 200 — login and, for classic OAuth tokens, the
    X-OAuth-Scopes list reported), expired (401 — the token expired or
    was revoked: replace it), forbidden (403 — scopes or organisation
    policy), unreachable (network down or GitHub unreachable — NOT an
    alarm, fail-open), error (anything else, verbatim). Fine-grained
    tokens (github_pat_…) carry no X-OAuth-Scopes header, so they are
    typed apart and their permissions live in the token's own repository
    list. Install provenance (when, and by which flow) is recorded by
    the install routes as settings.github.token_meta. ``fetch`` is
    injectable for hermetic tests."""
    meta = ((doc.get("settings", {}).get("github", {}) or {})
            .get("token_meta") or {})
    out = {"present": False, "state": "missing", "token_type": None,
           "login": None, "scopes": [], "detail": "",
           "installed_at": meta.get("installed_at"),
           "source": meta.get("source")}
    tok = _token(doc)
    if not tok:
        out["detail"] = ("no token installed — click Authorize GitHub "
                         "(device flow) or paste a fresh token under "
                         "Install token")
        return out
    out["present"] = True
    out["token_type"] = ("fine-grained" if tok.startswith("github_pat_")
                         else "oauth")
    if fetch is None:
        fetch = _health_fetch
    st, hdrs, body = fetch(
        "https://api.github.com/user",
        {"Authorization": "token " + tok,
         "Accept": "application/vnd.github+json",
         "User-Agent": "si-crewapp-workbench"}, 15)
    msg = body.get("message") if isinstance(body, dict) else ""
    if st == 200:
        out["state"] = "valid"
        out["login"] = body.get("login") if isinstance(body, dict) else None
        if out["token_type"] == "oauth":
            out["scopes"] = [s.strip() for s in
                             (hdrs.get("x-oauth-scopes") or "").split(",")
                             if s.strip()]
        out["detail"] = "accepted by GitHub — signed in as " + \
            (out["login"] or "?")
    elif st == 401:
        out["state"] = "expired"
        out["detail"] = ("GitHub rejected the stored token (HTTP 401 Bad "
                         "credentials — it expired or was revoked): "
                         "replace it in this card; every GitHub call "
                         "fails until then")
    elif st == 403:
        out["state"] = "forbidden"
        out["detail"] = ("GitHub refused the stored token (HTTP 403 — "
                         "scopes or organisation policy): " + (msg or ""))
    elif st is None:
        out["state"] = "unreachable"
        out["detail"] = ("could not reach GitHub to check the token "
                         "(network?): " + (msg or ""))
    else:
        out["state"] = "error"
        out["detail"] = "github api /user said HTTP %s: %s" % (st, msg)
    return out


VISIBILITIES = ("private", "public", "internal")


def ensure_repo(doc, owner, name, visibility="private"):
    """Make the GitHub side real: create ``owner/name`` if it doesn't exist
    yet (POST /user/repos when the owner is the authenticated user, else
    POST /orgs/{owner}/repos — a personal repo of someone else can't be
    created by you anyway). Idempotent: a 422 "name already exists" counts
    as success. The repo is created EMPTY (auto_init off) so a local push
    fast-forwards cleanly; ``visibility`` picks private (the safe default),
    public, or internal (organisation repos only — GitHub rejects internal
    elsewhere, and that error surfaces verbatim). An unknown visibility
    value normalises to private. Takes the store DOCUMENT, not the store:
    the store lock is not reentrant, so a caller running inside a
    store.save() mutate must never re-load. Returns (ok, human note)."""
    token = _token(doc)
    if not token:
        return False, ("no github token — Settings → GitHub: run 'Authorize "
                       "GitHub' (or paste one under 'Install token'), then "
                       "re-run git-baseline")
    vis = (visibility or "private").lower()
    if vis not in VISIBILITIES:
        vis = "private"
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
        url, data=json.dumps({"name": name, "visibility": vis,
                              "auto_init": False}).encode(),
        headers=hdr, method="POST"))
    if st == 201:
        return True, "repo %s/%s created on GitHub (%s)" % (owner, name, vis)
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
    """Read-only: does ``owner/name`` exist on GitHub, and if so how is it
    shared? Returns (state, reason, visibility). "missing" is only
    trustworthy WITH a token — without one a private repo is
    indistinguishable from a 404, so that case reports "unknown".
    ``visibility`` is the repo's GitHub sharing ("private" / "public" /
    "internal") from the GET /repos payload — only on "exists" and only
    when GitHub actually reported one, else None."""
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
                vis = None
                try:
                    payload = json.loads(r.read() or b"{}")
                    if isinstance(payload, dict):
                        v = payload.get("visibility")
                        if v in ("private", "public", "internal"):
                            vis = v
                except Exception:  # noqa: BLE001 — visibility is a bonus
                    pass
                return "exists", "https://github.com/%s/%s" % (owner, name), vis
            return "unknown", "github returned HTTP %s" % r.status, None
    except urllib.error.HTTPError as e:
        if e.code == 404:
            if token:
                return "missing", "github says 404", None
            return "unknown", ("no github token — a private repo is "
                               "invisible without one"), None
        if e.code in (401, 403):
            return "unknown", ("github rejected the stored token (HTTP %s) "
                               "— re-authorize in Settings → GitHub"
                               % e.code), None
        return "unknown", "github returned HTTP %s" % e.code, None
    except Exception as e:  # noqa: BLE001 — surface, never silent
        return "unknown", str(e), None


def current_token(doc):
    """The stored GitHub token (or None). Exposed so callers can scrub it
    out of command output that might echo a credential-bearing URL — no
    route ever returns the token itself."""
    return _token(doc)


def _gh_get(url, token, timeout=30):
    """GET a GitHub API URL with the stored token; parsed JSON, or a
    RuntimeError (the route maps it to 502)."""
    req = urllib.request.Request(url, headers={
        "Authorization": "token " + token,
        "Accept": "application/vnd.github+json",
        "User-Agent": "si-crewapp-workbench"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise RuntimeError("github rejected the stored token (HTTP %s) "
                               "— re-authorize in Settings → GitHub" % e.code)
        raise RuntimeError("github api failed: HTTP %s" % e.code)
    except Exception as e:  # noqa: BLE001 — surface, never silent
        raise RuntimeError("github api failed: %s" % e)


def gh_get(url, token, timeout=30):
    """Public face of _gh_get for sibling modules (githubpulse and
    friends): GET a GitHub API URL with a token; parsed JSON or a
    RuntimeError. The token is the caller's to hold — nothing here
    stores or logs it."""
    return _gh_get(url, token, timeout=timeout)


def list_repos(store, q=None):
    """The repos the authenticated token can see — own, organisation and
    collaborator repos (GET /user/repos, pushed-first, up to 3 pages).
    ``q`` narrows the list by case-insensitive substring on name / owner
    / description. Each entry carries the facts the clone-import wizard
    shows, plus ``registered``: whether owner/repo is already in the
    workbench project registry. No token -> ValueError (the route turns
    it into a 400 with the authorize hint); API failures -> RuntimeError
    (route maps to 502). Read-only."""
    doc = store.load()
    token = _token(doc)
    if not token:
        raise ValueError("no github token — Settings → GitHub: run "
                         "'Authorize GitHub' (OAuth) or paste one into "
                         "'Install token' (the Token file field is the "
                         "file's NAME, not the token)")
    raw = []
    for page in (1, 2, 3):
        batch = _gh_get(
            "https://api.github.com/user/repos?per_page=100&page=%d"
            "&affiliation=owner,collaborator,organization_member"
            "&sort=pushed" % page, token)
        if isinstance(batch, list):
            raw.extend(batch)
        if not isinstance(batch, list) or len(batch) < 100:
            break
    registered = set()
    for p in (doc.get("projects") or {}).values():
        repo = p.get("repo") or {}
        o = (repo.get("owner") or "").strip()
        n = (repo.get("repo") or "").strip()
        if o and n:
            registered.add((o.lower(), n.lower()))
    ql = (q or "").strip().lower()
    out = []
    for r in raw:
        owner = ((r.get("owner") or {}).get("login") or "").strip()
        name = (r.get("name") or "").strip()
        if not owner or not name:
            continue
        desc = (r.get("description") or "").strip()
        if ql and ql not in name.lower() and ql not in owner.lower() \
                and ql not in desc.lower():
            continue
        out.append({
            "owner": owner,
            "name": name,
            "private": bool(r.get("private")),
            "fork": bool(r.get("fork")),
            "archived": bool(r.get("archived")),
            "description": desc,
            "default_branch": (r.get("default_branch") or "").strip(),
            "html_url": (r.get("html_url") or "").strip(),
            "pushed_at": (r.get("pushed_at") or "").strip(),
            "language": (r.get("language") or "").strip(),
            "registered": (owner.lower(), name.lower()) in registered,
        })
    return out


def clone_urls(doc, owner, repo):
    """(auth_url, clean_url) for cloning ``owner/repo``. auth_url embeds
    the stored token (x-access-token basic auth) so PRIVATE repos clone
    too; the caller must reset origin to clean_url straight after the
    clone, so no credential persists in .git/config. Without a token
    both are the plain HTTPS URL — public repos still clone."""
    clean = "https://github.com/%s/%s.git" % (owner, repo)
    token = _token(doc)
    if not token:
        return clean, clean
    return ("https://x-access-token:%s@github.com/%s/%s.git"
            % (token, owner, repo)), clean
