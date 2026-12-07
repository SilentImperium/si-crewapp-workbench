"""Factory ledger v1 (WS1 1b): beads, frontier, leases, 3-leg completion gate.

State lives in the single store (PLAN §4). The gate closes a bead only when
all three legs hold: ① PR merged ② CI green ③ human approval. Unverifiable
legs surface as blockers — never silently passed. Mock mode (contracts.md)
drives legs ①② from a local fixture so the mechanics are provable without
a real merge.
"""
import calendar
import hashlib
import json
import os
import time

LEASE_DEFAULT = 30 * 60
HEARTBEAT_DEFAULT = 5 * 60


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _ts(doc):
    return _now()


def bead_id(project, issue, title):
    seed = ("%s#%s|%s" % (project, issue.get("number", ""), title)).encode()
    return "bead_" + hashlib.sha1(seed).hexdigest()[:12]


def _mock_data(data_dir):
    path = os.path.join(data_dir, "mock-github.json")
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"pulls": {}, "check_runs": {}, "issues": []}


def _ci_status(doc, mock, bead):
    """Three-case CI rule (canonical-model §4). Returns (status, detail)."""
    gh = doc["settings"]["github"]
    pr = bead["gate"]["pr"].get("number")
    if not gh.get("mock"):
        # Real mode needs a token; without one the leg is unverifiable.
        token = _token(doc)
        if not token:
            return "unverifiable", "no github token"
        # Real API polling happens in poll_once(); here we read the last
        # recorded result (written by poll_once) to stay store-driven.
        return bead["gate"]["ci"].get("status", "unverifiable"), \
            bead["gate"]["ci"].get("detail", "not polled")
    runs = mock.get("check_runs", {}).get(str(pr), []) if pr else []
    if not runs:
        if gh.get("no_ci_pass", True):
            return "green", "no CI configured; no_ci_pass=on"
        return "unverifiable", "no CI configured; no_ci_pass=off"
    ok = sum(1 for r in runs if r == "success")
    bad = sum(1 for r in runs if r in ("failure", "error"))
    if ok >= 1 and bad == 0:
        return "green", "%d/%d success" % (ok, len(runs))
    return "red", "%d failing of %d" % (bad, len(runs))


def _token(doc):
    import api as _api  # local import to avoid a cycle at module load
    tf = doc["settings"]["github"].get("token_file", "github-token")
    p = os.path.join(_api._DATA_DIR, tf)
    if os.path.exists(p):
        return open(p, "r", encoding="utf-8").read().strip()
    return None


def create_bead(store, data_dir, project, title, issue=None):
    issue = issue or {}

    def mut(doc):
        bid = bead_id(project, issue, title)
        if bid in _bead_index(doc).get(project, {}):
            return _bead_index(doc)[project][bid]
        bead = {
            "id": bid,
            "project": project,
            "issue": {
                "owner": doc["projects"].get(project, {}).get("repo", {}).get("owner"),
                "repo": doc["projects"].get(project, {}).get("repo", {}).get("repo"),
                "number": issue.get("number"),
            } if issue.get("number") else None,
            "title": title,
            "state": "ready",
            "deps": [],
            "claim": None,
            "gate": {"pr": {"number": None, "merged": False},
                     "ci": {"status": "unverifiable", "detail": "not polled"},
                     "approval": None},
            "blockers": [],
            "learnings": [],
            "created": _now(),
            "closed_ts": None,
        }
        doc["beads"].setdefault(project, {})[bid] = bead
        _outbox(doc, data_dir, bead, "ready")
        return bead

    return store.save(mut)


def _bead_index(doc):
    """doc['beads'] is {project: {bead_id: bead}} (factory ledger)."""
    for pid, v in list(doc["beads"].items()):
        if isinstance(v, list):   # legacy namespace placeholder from 1a
            doc["beads"][pid] = {}
    return doc["beads"]


def beads(store, project=None):
    doc = store.load()
    idx = _bead_index(doc)
    out = []
    for pid, m in idx.items():
        if project is None or pid == project:
            out.extend(m.values())
    return out


def _deps_met(doc, bead):
    m = _bead_index(doc).get(bead["project"], {})
    return all(m[d]["state"] == "closed" for d in bead["deps"] if d in m)


def ready(store, project=None):
    return [b for b in beads(store, project)
            if b["state"] == "ready" and _deps_met(store.load(), b)]


def claim(store, data_dir, project, bead_id_, by):
    def mut(doc):
        bead = _bead_index(doc)[project].get(bead_id_)
        if not bead:
            raise ValueError("no such bead")
        if bead["state"] != "ready" or not _deps_met(doc, bead):
            raise ValueError("bead not claimable (state=%s, deps=%s)"
                             % (bead["state"], bead["deps"]))
        s = doc["settings"]["ledger"]
        lease = int(s.get("lease_minutes", 30)) * 60
        bead["state"] = "claimed"
        bead["claim"] = {"by": by, "ts": _now(),
                         "lease_expires": time.strftime(
                             "%Y-%m-%dT%H:%M:%SZ",
                             time.gmtime(time.time() + lease)),
                         "last_heartbeat": _now()}
        _outbox(doc, data_dir, bead, "claimed")
        return bead
    return store.save(mut)


def release(store, data_dir, project, bead_id_):
    def mut(doc):
        bead = _bead_index(doc)[project].get(bead_id_)
        if not bead:
            raise ValueError("no such bead")
        if bead["state"] != "claimed":
            raise ValueError("bead not claimed")
        bead["state"] = "ready"
        bead["claim"] = None
        _outbox(doc, data_dir, bead, "ready")
        return bead
    return store.save(mut)


def heartbeat(store, project, bead_id_, by):
    def mut(doc):
        bead = _bead_index(doc)[project].get(bead_id_)
        if not bead or not bead.get("claim") or bead["claim"]["by"] != by:
            raise ValueError("no matching claim")
        bead["claim"]["last_heartbeat"] = _now()
        return bead
    return store.save(mut)


def add_learning(store, project, bead_id_, text):
    def mut(doc):
        bead = _bead_index(doc)[project].get(bead_id_)
        if not bead:
            raise ValueError("no such bead")
        bead["learnings"].append({"ts": _now(), "text": text})
        return bead
    return store.save(mut)


def approve(store, data_dir, project, bead_id_, by):
    def mut(doc):
        bead = _bead_index(doc)[project].get(bead_id_)
        if not bead:
            raise ValueError("no such bead")
        if bead["state"] not in ("claimed", "review"):
            raise ValueError("bead not claimable-for-review")
        bead["state"] = "review"
        bead["gate"]["approval"] = {"by": by, "ts": _now()}
        _reeval(doc, data_dir, bead)
        return bead
    return store.save(mut)


def link_pr(store, data_dir, project, bead_id_, number):
    def mut(doc):
        bead = _bead_index(doc)[project].get(bead_id_)
        if not bead:
            raise ValueError("no such bead")
        bead["gate"]["pr"]["number"] = number
        _reeval(doc, data_dir, bead)
        return bead
    return store.save(mut)


def _reeval(doc, data_dir, bead):
    """Re-check stale/expired claims and the 3-leg gate. Mutates + closes."""
    s = doc["settings"]["ledger"]
    hb = int(s.get("heartbeat_minutes", 5)) * 60
    stale_after = hb * int(s.get("stale_factor", 2))
    now = time.time()
    c = bead.get("claim")
    if c and bead["state"] == "claimed":
        # UTC timestamps: timegm (not mktime, which assumes local time)
        last = calendar.timegm(
            time.strptime(c["last_heartbeat"], "%Y-%m-%dT%H:%M:%SZ"))
        lease_exp = calendar.timegm(
            time.strptime(c["lease_expires"], "%Y-%m-%dT%H:%M:%SZ"))
        if now - last > stale_after or now > lease_exp:
            bead["state"] = "ready"
            bead["claim"] = None
            _outbox(doc, data_dir, bead, "ready")
            return
    if bead["state"] != "review":
        return
    mock = _mock_data(data_dir)
    pr = bead["gate"]["pr"]
    merged = bool(mock.get("pulls", {}).get(str(pr.get("number")), {})
                  .get("merged")) if doc["settings"]["github"].get("mock") \
        else pr.get("merged", False)
    pr["merged"] = merged
    ci = _ci_status(doc, mock, bead)
    bead["gate"]["ci"]["status"], bead["gate"]["ci"]["detail"] = ci
    blockers = []
    if not pr.get("number"):
        blockers.append({"leg": "pr", "reason": "no linked PR"})
    if not merged:
        blockers.append({"leg": "pr", "reason": "PR not merged"})
    if ci[0] == "red":
        blockers.append({"leg": "ci", "reason": ci[1]})
    if ci[0] == "unverifiable":
        blockers.append({"leg": "ci", "reason": ci[1]})
    if not bead["gate"]["approval"]:
        blockers.append({"leg": "approval", "reason": "no approval recorded"})
    bead["blockers"] = blockers
    if not blockers:
        bead["state"] = "closed"
        bead["closed_ts"] = _now()
        _outbox(doc, data_dir, bead, "closed")


def _poll_real(doc, data_dir, bead):
    """Real-mode poll tick (contracts.md §1): refresh PR merge + CI legs
    from the GitHub API using the stored token. Rate-limit / API errors
    leave the leg unverifiable — never a silent pass."""
    import urllib.request
    token = _token(doc)
    if not token:
        return
    repo = (doc["projects"].get(bead["project"], {}).get("repo", {}))
    full = "%s/%s" % (repo.get("owner", ""), repo.get("repo", ""))
    if not repo.get("owner") or not repo.get("repo"):
        return
    hdr = {"Authorization": "token " + token, "Accept": "application/json"}
    pr = bead["gate"]["pr"].get("number")
    sha = None
    if pr:
        try:
            with urllib.request.urlopen(urllib.request.Request(
                    "https://api.github.com/repos/%s/pulls/%s" % (full, pr),
                    headers=hdr), timeout=30) as r:
                data = json.loads(r.read())
            bead["gate"]["pr"]["merged"] = bool(data.get("merged_at"))
            sha = (data.get("head") or {}).get("sha")
        except Exception as e:  # noqa: BLE001 — surface, don't swallow
            bead["gate"]["ci"]["status"] = "unverifiable"
            bead["gate"]["ci"]["detail"] = "pr poll failed: %s" % e
            return
    if sha:
        try:
            with urllib.request.urlopen(urllib.request.Request(
                    "https://api.github.com/repos/%s/commits/%s/check-runs"
                    % (full, sha), headers=hdr), timeout=30) as r:
                data = json.loads(r.read())
            runs = [c.get("conclusion") for c in data.get("check_runs", [])]
            ok = sum(1 for c in runs if c == "success")
            bad = sum(1 for c in runs if c in ("failure", "error"))
            if not runs:
                if doc["settings"]["github"].get("no_ci_pass", True):
                    bead["gate"]["ci"]["status"] = "green"
                    bead["gate"]["ci"]["detail"] = \
                        "no CI configured; no_ci_pass=on"
                else:
                    bead["gate"]["ci"]["status"] = "unverifiable"
                    bead["gate"]["ci"]["detail"] = \
                        "no CI configured; no_ci_pass=off"
            elif ok >= 1 and bad == 0:
                bead["gate"]["ci"]["status"] = "green"
                bead["gate"]["ci"]["detail"] = "%d/%d success" % (ok,
                                                                  len(runs))
            else:
                bead["gate"]["ci"]["status"] = "red"
                bead["gate"]["ci"]["detail"] = "%d failing of %d" % (bad,
                                                                    len(runs))
        except Exception as e:  # noqa: BLE001
            bead["gate"]["ci"]["status"] = "unverifiable"
            bead["gate"]["ci"]["detail"] = "check-run poll failed: %s" % e


def poll_once(store, data_dir):
    """Tick: re-evaluate gate legs for open beads (PLAN §4.5 polling).
    Mock mode drives legs from data/mock-github.json; real mode polls the
    GitHub API (requires a token)."""

    def mut(doc):
        mock = doc["settings"]["github"].get("mock")
        for pid, m in _bead_index(doc).items():
            for b in m.values():
                if b["state"] in ("claimed", "review"):
                    if not mock:
                        _poll_real(doc, data_dir, b)
                    _reeval(doc, data_dir, b)
        return "polled"

    return store.save(mut)


def _outbox(doc, data_dir, bead, state):
    """Crew Gateway JSON stub (contracts.md §2) — one file per transition."""
    if not data_dir:
        return
    ob = os.path.join(data_dir,
                      doc["settings"]["gateway"].get("outbox", "outbox"))
    os.makedirs(ob, exist_ok=True)
    ts = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    sig = {
        "project": bead["project"],
        "bead": bead["id"],
        "state": state,
        "legs": {
            "pr": "merged" if bead["gate"]["pr"].get("merged")
                 else ("open" if bead["gate"]["pr"].get("number") else "none"),
            "ci": bead["gate"]["ci"].get("status", "unverifiable"),
            "approval": "recorded" if bead["gate"]["approval"] else "missing",
        },
        "claim": bead.get("claim"),
        "ts": _now(),
    }
    with open(os.path.join(ob, "%s-%s-%s.json" % (ts, bead["id"], state)),
              "w", encoding="utf-8") as f:
        json.dump(sig, f, indent=2)
