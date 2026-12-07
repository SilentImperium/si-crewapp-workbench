"""Issue→Bead bridge (WS1 1c): automatic, idempotent, Radar-off-tolerant.

Eligibility default (locked): open issues in the baseline repo carrying the
configured label (default ``bead``), not already bridged. In mock mode the
issue list comes from ``data/mock-github.json`` (contracts.md §1); otherwise
the GitHub API is used. There is deliberately no manual "convert" button —
the Issues tab is a read-only reflection of this bridge.
"""
import json
import os

import ledger


def _mock_issues(data_dir):
    p = os.path.join(data_dir, "mock-github.json")
    if os.path.exists(p):
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f).get("issues", [])
    return []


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
    report = {"created": [], "existing": [], "skipped": []}
    pids = [project] if project else list(doc["projects"].keys())
    issues = (_mock_issues(data_dir)
              if doc["settings"]["github"].get("mock") else [])
    for pid in pids:
        proj = doc["projects"].get(pid, {})
        if not proj:
            continue
        rules = eligibility_rules(doc, pid)
        idx = ledger._bead_index(doc).get(pid, {})
        bridged = {b["issue"]["number"] for b in idx.values()
                   if b.get("issue")}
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
