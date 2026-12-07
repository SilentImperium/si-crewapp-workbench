"""Issue→Bead bridge (WS1 1c): automatic, idempotent, Radar-off-tolerant.

Eligibility default (locked): open issues in the baseline repo carrying the
configured label (default ``bead``), not already bridged. In mock mode the
issue list comes from ``data/mock-github.json`` (contracts.md §1); otherwise
the GitHub API is used. There is deliberately no manual "convert" button —
the Issues tab is a read-only reflection of this bridge.
"""
import json
import os
import urllib.error
import urllib.parse
import urllib.request

import ledger


def _mock_issues(data_dir):
    p = os.path.join(data_dir, "mock-github.json")
    if os.path.exists(p):
        # utf-8-sig: tolerate a BOM (Windows editors add one)
        with open(p, "r", encoding="utf-8-sig") as f:
            return json.load(f).get("issues", [])
    return []


def _real_issues(store, data_dir, pid):
    """Real-mode issue list from the GitHub API. Returns (issues, error) —
    an error is reported, never treated as "no issues" (honest legs)."""
    doc = store.load()
    token = ledger._token(doc)
    if not token:
        return [], "no github token — authorize in Settings"
    repo = doc["projects"].get(pid, {}).get("repo", {})
    if not repo.get("owner") or not repo.get("repo"):
        return [], "project has no repo owner/repo"
    label = doc["settings"]["bridge"].get("label", "bead")
    url = ("https://api.github.com/repos/%s/%s/issues?state=open&labels=%s"
           % (repo["owner"], repo["repo"], urllib.parse.quote(label)))
    req = urllib.request.Request(url, headers={
        "Authorization": "token " + token,
        "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read()), None
    except Exception as e:  # noqa: BLE001 — surface, never silent
        return [], "issue list failed: %s" % e


def identity(store):
    """Discover the authenticated GitHub user and their organisations with
    the stored token (GET /user + GET /user/orgs — read-only). No token ->
    ValueError (the route turns it into a 400 with the authorize hint);
    API failures -> RuntimeError (route maps to 502). Never caches: the
    org list is fetched fresh so Settings always reflects reality."""
    doc = store.load()
    token = ledger._token(doc)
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
    token = ledger._token(doc)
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
    token = ledger._token(doc)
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


def eligibility_rules(doc, project):
    label = doc["settings"]["bridge"].get("label", "bead")
    repo = doc["projects"].get(project, {}).get("repo", {})
    return {"repo": "%s/%s" % (repo.get("owner"), repo.get("repo")),
            "label": label, "state": "open",
            "note": "radar-off-tolerant: the bridge runs regardless of "
                    "radar registration"}


def _eligible(issue, rules):
    return (issue.get("state") == "open"
            and rules["label"] in (issue.get("labels") or []))


def linked_issues(doc, project):
    idx = ledger._bead_index(doc).get(project, {})
    out = []
    for b in idx.values():
        if b.get("issue"):
            out.append({"issue": b["issue"], "bead": b["id"],
                       "state": b["state"], "title": b["title"]})
    return out


def sync(store, data_dir, project=None):
    """Idempotent create/update of beads from eligible issues.

    No outer store.save: ``create_bead`` is itself an atomic, idempotent
    save, and the store lock is not reentrant (a nested save deadlocks).
    """
    doc = store.load()
    report = {"created": [], "existing": [], "skipped": [], "errors": []}
    pids = [project] if project else list(doc["projects"].keys())
    mock = doc["settings"]["github"].get("mock")
    for pid in pids:
        proj = doc["projects"].get(pid, {})
        if not proj:
            continue
        rules = eligibility_rules(doc, pid)
        idx = ledger._bead_index(doc).get(pid, {})
        bridged = {b["issue"]["number"] for b in idx.values()
                   if b.get("issue")}
        if mock:
            issues = _mock_issues(data_dir)
        else:
            issues, err = _real_issues(store, data_dir, pid)
            if err:
                report["errors"].append({"project": pid, "error": err})
        for issue in issues:
            if issue.get("repo") and rules["repo"] and \
                    issue["repo"] != rules["repo"]:
                continue
            if not _eligible(issue, rules):
                report["skipped"].append(
                    {"project": pid, "number": issue.get("number"),
                     "reason": "not eligible"})
                continue
            title = issue.get("title") or ("issue #%s"
                                           % issue.get("number"))
            if issue.get("number") in bridged:
                report["existing"].append(
                    {"project": pid, "number": issue["number"]})
                continue
            bead = ledger.create_bead(
                store, data_dir, pid, title,
                {"number": issue.get("number")})
            report["created"].append(
                {"project": pid, "number": issue.get("number"),
                 "bead": bead["id"]})
    return report


def status(store, data_dir, project=None):
    doc = store.load()
    rules = None
    if project:
        rules = eligibility_rules(doc, project)
    return {"mode": "mock" if doc["settings"]["github"].get("mock")
            else "github",
            "rules": rules,
            "linked": linked_issues(doc, project)}
