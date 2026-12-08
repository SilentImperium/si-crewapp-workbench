"""Smoke test: snapshots gone, library repo git-backed. Run from repo root."""
import json
import os
import shutil
import subprocess
import sys
import tempfile

BACKEND = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "backend")
sys.path.insert(0, BACKEND)

import api  # noqa: E402
import libraryrepo  # noqa: E402

DATA = tempfile.mkdtemp(prefix="siwb-smoke-")
fails = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ((" — " + detail) if detail and not cond else ""))
    if not cond:
        fails.append(name)


try:
    # --- 0. old store shape with snapshots -> migration must drop it ------
    os.makedirs(DATA, exist_ok=True)
    old = {
        "version": 1,
        "settings": {"github": {"client_id": "", "scope": "repo",
                                "token_file": "github-token",
                                "default_owner": ""}, "oauth": {"port": 8742}},
        "projects": {}, "workflow_runs": {},
        "library": {"items": {}, "loadouts": {},
                    "snapshots": [{"ts": "x", "kind": "change", "note": "old"}]},
        "chat": {"messages": []}, "oauth": {},
    }
    with open(os.path.join(DATA, "store.json"), "w", encoding="utf-8") as f:
        json.dump(old, f)

    api.init(DATA)
    doc = api._STORE.load()
    check("migration drops library.snapshots",
          "snapshots" not in doc["library"], str(doc["library"].keys()))
    check("seed ran (foreman item present)",
          "agents.foreman" in doc["library"]["items"])
    check("seed loadout core present", "core" in doc["library"]["loadouts"])

    # --- 1. routes: snapshots/restore gone --------------------------------
    st, _ = api.dispatch("GET", "/library/snapshots")
    check("GET /library/snapshots -> 404", st == 404, "got %s" % st)
    st, _ = api.dispatch("POST", "/library/restore", {"ts": "x"})
    check("POST /library/restore -> 404", st == 404, "got %s" % st)

    # --- 2. library repo status before creation ----------------------------
    st, r = api.dispatch("GET", "/library/repo")
    check("GET /library/repo -> 200 unconfigured", st == 200 and r.get("configured") is False, str(r))

    # --- 3. mutation without a repo: sync is a silent no-op ----------------
    st, rec = api.dispatch("POST", "/library/items",
                           {"type": "rules", "name": "Test Rule",
                            "content": {"inline": "# rule"}})
    check("POST /library/items -> 201", st == 201, str(rec))
    iid = rec.get("id")
    st, r = api.dispatch("GET", "/library/repo")
    check("sync no-op keeps repo unconfigured", r.get("configured") is False)

    # --- 4. ensure() without a token fails cleanly -------------------------
    st, r = api.dispatch("POST", "/library/repo", {"owner": "someone"})
    check("POST /library/repo without token -> ok:false + note",
          st == 200 and r.get("ok") is False and r.get("note"), str(r))

    # --- 5. full git mechanics against a local bare remote -----------------
    bare = os.path.join(DATA, "bare.git")
    subprocess.run(["git", "init", "--bare", bare], check=True,
                   capture_output=True)

    def mut(d):
        d["library"]["repo"] = {"owner": "me", "repo": "lib",
                                "baseline": "main", "created": "now"}
    api._STORE.save(mut)
    path = libraryrepo.local_path(DATA)
    os.makedirs(path, exist_ok=True)
    url = bare.replace(os.sep, "/")
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")

    def g(*args):
        return subprocess.run(["git"] + list(args), cwd=path, env=env,
                              capture_output=True, text=True)

    g("init")
    g("config", "user.name", "SI Workbench")
    g("config", "user.email", "wb@si.local")
    g("remote", "add", "origin", bare)

    st, r = api.dispatch("POST", "/library/repo/sync", {"note": "test"})
    check("sync -> configured, committed, pushed",
          st == 200 and r.get("configured") and r.get("committed")
          and r.get("pushed"), str(r))
    head = g("log", "--oneline").stdout.strip()
    check("commit exists locally", head.startswith("") and "library: test" in head, head)
    barelog = subprocess.run(["git", "-C", bare, "log", "--oneline"],
                             capture_output=True, text=True).stdout
    check("bare remote received the commit", "library: test" in barelog, barelog)

    # --- 6. delete prunes the file; edit bumps + re-syncs -------------------
    st, _ = api.dispatch("DELETE", "/library/items/" + iid)
    check("DELETE item -> 200", st == 200)
    items_dir = os.path.join(path, "items")
    check("deleted item's file pruned from repo",
          os.listdir(items_dir) == ["agents.foreman.json"],
          str(os.listdir(items_dir)))
    st, r = api.dispatch("POST", "/library/repo/sync", {"note": "after delete"})
    check("post-delete sync pushed", r.get("pushed") is True, str(r))

    # --- 7. status reports the wired state ---------------------------------
    st, r = api.dispatch("GET", "/library/repo")
    check("status: configured + is_git + head",
          st == 200 and r.get("configured") and r.get("is_git")
          and r.get("head"), str(r))
    ls = (r.get("last_sync") or {})
    check("last_sync recorded", ls.get("ts") and ls.get("pushed") is True, str(ls))

    # --- 8. loadout mutation syncs too --------------------------------------
    st, lo = api.dispatch("POST", "/loadouts",
                          {"id": "loadouts.test", "name": "T",
                           "includes": [{"type": "rules"}]})
    check("POST /loadouts -> 201", st == 201, str(lo))
    check("loadout file written",
          os.path.exists(os.path.join(path, "loadouts", "loadouts.test.json")))
    log = g("log", "--format=%s", "-3").stdout
    check("loadout create committed with a descriptive message",
          "library: create loadout loadouts.test" in log, log)
finally:
    shutil.rmtree(DATA, ignore_errors=True)

print("\n%s (%d failed)" % ("ALL PASS" if not fails else "FAILURES: " + ", ".join(fails), len(fails)))
sys.exit(1 if fails else 0)
