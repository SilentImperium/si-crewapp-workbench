"""Smoke test: the STABLE Issue Radar project importer — folder scan,
bulk import with categorisation (parent-folder name or custom label),
Issue Radar registration + a crew ONLY when the GitHub repo is real (a
git origin, or a repo this run created — a derived slug with no repo
behind it stays radar-pending, never registered on a guess),
idempotency, and the settings-level experimental master switch.

Run from repo root:  python tests/smoke_stable_importer.py
"""
import json
import os
import shutil
import sys
import tempfile

BACKEND = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "backend")
sys.path.insert(0, BACKEND)

# Radar fixture home: config writes + crew records land there
CREW_HOME = tempfile.mkdtemp(prefix="siwb-stable-crew-")
os.environ["KIROCREW_HOME"] = CREW_HOME

import api           # noqa: E402
import github        # noqa: E402
import main          # noqa: E402
import radar         # noqa: E402

# hermetic: ensure_repo is a real GitHub write — record, never perform
repo_calls = []
repo_fail = set()   # (owner, repo) pairs the fake reports as un-creatable


def fake_ensure_repo(doc, o, n):
    repo_calls.append((o, n))
    if (o, n) in repo_fail:
        return False, "no github token (test)"
    return True, "patched (test)"


github.ensure_repo = fake_ensure_repo

DATA = tempfile.mkdtemp(prefix="siwb-stable-data-")
WORK = tempfile.mkdtemp(prefix="siwb-stable-work-")
RADAR_DATA = os.path.join(CREW_HOME, "apps", "issue-radar", "data")
os.makedirs(RADAR_DATA, exist_ok=True)
CFG = os.path.join(RADAR_DATA, "config.json")

fails = []
checks = 0


def check(name, cond, detail=""):
    global checks
    checks += 1
    print(("PASS " if cond else "FAIL ") + name
          + ((" — " + detail) if detail and not cond else ""))
    if not cond:
        fails.append(name)


def read_cfg():
    if not os.path.isfile(CFG):
        return {}
    with open(CFG, "r", encoding="utf-8") as f:
        return json.load(f)


def mksub(parent, name):
    p = os.path.join(parent, name)
    os.makedirs(p, exist_ok=True)
    return p


def make_git_repo(path, url):
    """Minimal .git fixture: HEAD + a config with an origin remote."""
    git = os.path.join(path, ".git")
    os.makedirs(git, exist_ok=True)
    with open(os.path.join(git, "HEAD"), "w", encoding="utf-8") as f:
        f.write("ref: refs/heads/main\n")
    with open(os.path.join(git, "config"), "w", encoding="utf-8") as f:
        f.write('[core]\n\trepositoryformatversion = 0\n'
                '[remote "origin"]\n\turl = %s\n\tfetch = '
                '+refs/heads/*:refs/heads/*\n' % url)


try:
    api.init(DATA)

    # --- fixture: a parent folder with a mix of subfolders ------------------
    parent = mksub(WORK, "parent")
    alpha = mksub(parent, "alpha")           # plain folder, no git
    beta = mksub(parent, "beta")             # git repo with an origin
    make_git_repo(beta, "https://github.com/acme/beta.git")
    mksub(parent, ".hidden")                 # dot folder: must be skipped
    with open(os.path.join(parent, "notes.txt"), "w") as f:
        f.write("not a folder\n")

    # --- 1. scan: only the real subfolders, with honest facts ---------------
    st, sc = api.dispatch("GET", "/projects/scan?path=" + parent)
    check("scan: 200", st == 200, str(sc)[:200])
    names = [it["name"] for it in sc.get("items") or []]
    check("scan: lists alpha + beta only (hidden + files skipped)",
          names == ["alpha", "beta"], str(names))
    by = {it["name"]: it for it in sc.get("items") or []}
    check("scan: git facts for beta",
          by["beta"]["is_git"] is True
          and by["beta"]["github_remote"] == "acme/beta"
          and by["beta"]["baseline"] == "main", str(by["beta"]))
    check("scan: alpha is not git",
          by["alpha"]["is_git"] is False and by["alpha"]["github_remote"] is None,
          str(by["alpha"]))
    check("scan: nothing imported yet",
          all(it["imported"] is False for it in sc["items"]))

    st, sc2 = api.dispatch("GET", "/projects/scan?path=" +
                           os.path.join(WORK, "nope"))
    check("scan: missing folder -> honest error",
          st == 200 and "not a directory" in (sc2.get("error") or ""),
          str(sc2)[:200])
    st, sc3 = api.dispatch("GET", "/projects/scan")
    check("scan: no path -> 400", st == 400, str(sc3)[:200])

    # --- 2. bulk import: custom category, radar + crew per project ----------
    st, out = api.dispatch("POST", "/projects/bulk-import", {
        "folder": parent, "category": "mycat", "owner": "si",
        "items": [{"path": alpha}, {"path": beta}],
    })
    check("bulk-import: 200", st == 200, str(out)[:300])
    res = {r["name"]: r for r in out.get("results") or []}
    check("bulk-import: both imported",
          res.get("alpha", {}).get("status") == "imported"
          and res.get("beta", {}).get("status") == "imported",
          str(out)[:300])
    check("bulk-import: custom category applied",
          res.get("alpha", {}).get("category") == "mycat"
          and res.get("beta", {}).get("category") == "mycat",
          str(res)[:300])
    check("bulk-import: beta keeps its git owner/repo (not derived)",
          res.get("beta", {}).get("owner") == "acme"
          and res.get("beta", {}).get("repo") == "beta"
          and res.get("beta", {}).get("derived") is False,
          str(res.get("beta"))[:200])
    check("bulk-import: alpha derives owner/repo from the wizard owner",
          res.get("alpha", {}).get("owner") == "si"
          and res.get("alpha", {}).get("repo") == "alpha"
          and res.get("alpha", {}).get("derived") is True,
          str(res.get("alpha"))[:200])

    st, proj = api.dispatch("GET", "/projects/alpha")
    check("registry: alpha project exists with the category",
          st == 200 and proj.get("category") == "mycat"
          and proj.get("path") == alpha, str(proj)[:200])
    st, proj = api.dispatch("GET", "/projects/beta")
    check("registry: beta project exists with the category",
          st == 200 and proj.get("category") == "mycat", str(proj)[:200])

    # Issue Radar follows the REAL repo: beta's git origin registers,
    # alpha (derived slug, no repo, create_repos off) stays pending
    cfg = read_cfg()
    rows = {(r.get("owner"), r.get("repo")) for r in cfg.get("repos") or []}
    check("radar: acme/beta registered in Issue Radar's config",
          ("acme", "beta") in rows, str(cfg)[:300])
    check("radar: si/alpha NOT registered — derived slug, no repo yet",
          ("si", "alpha") not in rows, str(cfg)[:300])
    check("radar: beta crew stood up",
          (res["beta"].get("crew") or {}).get("ok") is True
          and bool(radar.list_crews("acme", "beta")),
          str(res["beta"].get("crew"))[:200])
    check("radar: alpha row is radar-pending, names the way out, no crew",
          res["alpha"].get("radar") is None
          and res["alpha"].get("radar_pending") is True
          and "radar pending" in (res["alpha"].get("radar_note") or "")
          and res["alpha"].get("crew") is None
          and not radar.list_crews("si", "alpha"),
          str(res["alpha"])[:300])
    st, proj = api.dispatch("GET", "/projects/beta")
    check("registry: beta flagged radar-registered with a crew name",
          proj["radar"]["registered"] is True and proj["radar"]["crew"],
          str(proj["radar"]))
    st, proj = api.dispatch("GET", "/projects/alpha")
    check("registry: alpha record keeps radar.registered false",
          st == 200 and proj["radar"]["registered"] is False,
          str(proj["radar"]))

    # --- 3. idempotency: re-running updates in place, never duplicates ------
    n_before = len(api._STORE.load()["projects"])
    st, out2 = api.dispatch("POST", "/projects/bulk-import", {
        "folder": parent, "category": "mycat", "owner": "si",
        "items": [{"path": alpha}, {"path": beta}],
    })
    res2 = {r["name"]: r for r in out2.get("results") or []}
    check("bulk-import: re-run is idempotent (already flags, no dupes)",
          st == 200 and res2["alpha"]["already"] is True
          and res2["beta"]["already"] is True
          and len(api._STORE.load()["projects"]) == n_before,
          str(out2)[:300])
    check("bulk-import: radar re-run says already-connected",
          (res2["beta"].get("radar") or {}).get("action") == "already-connected",
          str(res2["beta"].get("radar"))[:200])
    check("bulk-import: alpha re-run stays radar-pending (still no repo)",
          res2["alpha"].get("radar") is None
          and res2["alpha"].get("radar_pending") is True
          and res2["alpha"].get("crew") is None,
          str(res2["alpha"])[:300])

    # --- 4. category defaults: parent folder name + per-item override -------
    st, out3 = api.dispatch("POST", "/projects/bulk-import", {
        "folder": parent, "owner": "si",
        "items": [{"path": alpha, "category": "tools"},
                  {"path": beta}],
    })
    res3 = {r["name"]: r for r in out3.get("results") or []}
    check("category: per-item override wins",
          res3["alpha"]["category"] == "tools", str(res3["alpha"])[:200])
    check("category: default falls back to the parent folder name",
          res3["beta"]["category"] == "parent", str(res3["beta"])[:200])

    # --- 5. scan after import: the imported flag flips ----------------------
    st, sc4 = api.dispatch("GET", "/projects/scan?path=" + parent)
    by4 = {it["name"]: it for it in sc4.get("items") or []}
    check("scan after import: both flagged imported",
          by4["alpha"]["imported"] is True and by4["beta"]["imported"] is True,
          str(sc4)[:300])

    # --- 6. the experimental master switch in settings ----------------------
    st, s = api.dispatch("GET", "/settings")
    check("settings: experimental off by default",
          st == 200 and s.get("experimental") is False, str(s)[:200])
    st, s = api.dispatch("POST", "/settings", {"experimental": True})
    check("settings: experimental toggle persists",
          st == 200 and s.get("experimental") is True, str(s)[:200])
    st, s = api.dispatch("POST", "/settings", {"experimental": False})
    check("settings: toggle turns back off",
          st == 200 and s.get("experimental") is False, str(s)[:200])

    # --- 7. per-row owner (wizard dropdown) + opt-in repo creation ----------
    gamma = mksub(parent, "gamma")         # plain folder, no git
    repo_calls.clear()

    # per-row owner — no top-level owner sent at all
    st, out = api.dispatch("POST", "/projects/bulk-import", {
        "folder": parent, "category": "rowown",
        "items": [{"path": gamma, "owner": "perrow"}],
    })
    res = {r["name"]: r for r in out.get("results") or []}
    check("owner: per-row pick used when there is no git remote",
          st == 200 and res["gamma"]["owner"] == "perrow"
          and res["gamma"]["repo"] == "gamma"
          and res["gamma"]["derived"] is True,
          str(res.get("gamma"))[:250])
    check("owner: create_repos off -> GitHub untouched", repo_calls == [],
          str(repo_calls))
    check("owner: derived slug without repo creation stays radar-pending",
          res["gamma"].get("radar") is None
          and res["gamma"].get("radar_pending") is True
          and "derived" in (res["gamma"].get("radar_note") or ""),
          str(res.get("gamma"))[:250])

    # the git origin is the truth: a per-row pick can't shadow it
    st, out = api.dispatch("POST", "/projects/bulk-import", {
        "folder": parent, "create_repos": True,
        "items": [{"path": beta, "owner": "wrongowner"}],
    })
    res = {r["name"]: r for r in out.get("results") or []}
    check("owner: git remote wins over any per-row pick",
          st == 200 and res["beta"]["owner"] == "acme"
          and res["beta"]["derived"] is False,
          str(res.get("beta"))[:250])
    check("owner: git-remote items never reach ensure_repo",
          repo_calls == [], str(repo_calls))

    # opt-in repo creation for the non-git folder (re-import is fine)
    st, out = api.dispatch("POST", "/projects/bulk-import", {
        "folder": parent, "create_repos": True,
        "items": [{"path": gamma, "owner": "perrow"}],
    })
    res = {r["name"]: r for r in out.get("results") or []}
    check("create_repos: ensure_repo called with the picked owner",
          st == 200 and repo_calls == [("perrow", "gamma")],
          str(repo_calls))
    check("create_repos: result carries the github note",
          (res["gamma"].get("github_repo") or {}).get("ok") is True,
          str(res.get("gamma"))[:250])
    # the repo this run created IS real -> radar tags it, record flips on
    cfg7 = read_cfg()
    rows7 = {(r.get("owner"), r.get("repo")) for r in cfg7.get("repos") or []}
    check("create_repos: real repo -> perrow/gamma registered in Issue Radar",
          ("perrow", "gamma") in rows7
          and res["gamma"].get("radar_pending") is False
          and bool((res["gamma"].get("radar") or {}).get("action")),
          str(cfg7)[:300])
    st, proj = api.dispatch("GET", "/projects/gamma")
    check("create_repos: record flipped to radar-registered with a crew",
          st == 200 and proj["radar"]["registered"] is True
          and bool(proj["radar"].get("crew"))
          and bool(radar.list_crews("perrow", "gamma")),
          str(proj.get("radar")))
    check("crew names vary across slugs (seeded rotation, not all alike)",
          (res["gamma"].get("crew") or {}).get("name")
          and (res2["beta"].get("crew") or {}).get("name")
          and res["gamma"]["crew"].get("name")
          != res2["beta"]["crew"].get("name"),
          "gamma=%s beta=%s" % ((res["gamma"].get("crew") or {}).get("name"),
                                (res2["beta"].get("crew") or {}).get("name")))

    # --- 7b. ensure_repo failure: never register a repo that was not created
    delta = mksub(parent, "delta")         # plain folder, no git
    repo_fail.add(("si", "delta"))
    st, out = api.dispatch("POST", "/projects/bulk-import", {
        "folder": parent, "create_repos": True,
        "items": [{"path": delta, "owner": "si"}],
    })
    res = {r["name"]: r for r in out.get("results") or []}
    check("repo-fail: github_repo reports the failure",
          st == 200 and (res["delta"].get("github_repo") or {}).get("ok") is False,
          str(res.get("delta"))[:250])
    check("repo-fail: radar pending, names the failure, stands up no crew",
          res["delta"].get("radar") is None
          and res["delta"].get("radar_pending") is True
          and "no github token" in (res["delta"].get("radar_note") or "")
          and res["delta"].get("crew") is None
          and not radar.list_crews("si", "delta"),
          str(res.get("delta"))[:300])
    cfg8 = read_cfg()
    rows8 = {(r.get("owner"), r.get("repo")) for r in cfg8.get("repos") or []}
    check("repo-fail: si/delta NOT in Issue Radar's config",
          ("si", "delta") not in rows8, str(cfg8)[:300])
    st, proj = api.dispatch("GET", "/projects/delta")
    check("repo-fail: record keeps radar.registered false",
          st == 200 and proj["radar"]["registered"] is False,
          str(proj["radar"]))

    # --- 8. host-mode routing: the gateway proxy path -> route table --------
    # regression: the host handler once stripped the query string, so
    # GET /api/projects/scan?path=... reached the route as bare
    # /projects/scan and the wizard's scan died with "path required".
    check("host route: query string survives on /api/ routes",
          main._host_route("/api/projects/scan?path=%20x") ==
          "/projects/scan?path=%20x",
          str(main._host_route("/api/projects/scan?path=%20x")))
    check("host route: bare /api/ maps to the root",
          main._host_route("/api") == "/", str(main._host_route("/api")))
    check("host route: /health passes through (query tolerated)",
          main._host_route("/health") == "/health"
          and main._host_route("/health?x=1") == "/health")
    check("host route: anything else is 404",
          main._host_route("/other") is None
          and main._host_route("/") is None,
          str(main._host_route("/other")))

    print()
    if fails:
        print("FAILURES: %d/%d" % (len(fails), checks))
        for name in fails:
            print("  - " + name)
        sys.exit(1)
    print("ALL PASS (%d checks)" % checks)
finally:
    shutil.rmtree(DATA, ignore_errors=True)
    shutil.rmtree(WORK, ignore_errors=True)
    shutil.rmtree(CREW_HOME, ignore_errors=True)