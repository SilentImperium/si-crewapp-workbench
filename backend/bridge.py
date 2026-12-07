"""Issue→Bead bridge (WS1 1c): automatic, idempotent, Radar-off-tolerant.

Eligibility default (locked): open issues in the baseline repo carrying the
configured label (default ``bead``), not already bridged. In mock mode the
issue list comes from ``data/mock-github.json`` (contracts.md §1); otherwise
the GitHub API is used. There is deliberately no manual "convert" button —
the Issues tab is a read-only reflection of this bridge.
"""
import json
import os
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
