"""Smoke test: the STABLE GitHub clone importer — repo discovery
(GET /github/repos: token gate, filter, registered flags), clone + the
ordinary import pipeline (registry, Issue Radar, crew) with a REAL git
clone from a local file-URL fixture, origin reset to the clean URL (no
credential persists), reuse-instead-of-reclone idempotency, refusal to
touch foreign folders, and the validation/scrub guards.

Hermetic: the GitHub API (_gh_get) and the clone URLs (clone_urls) are
patched; the clone itself is a real `git clone` from a local fixture
repo, so no network and no GitHub write ever happens.

Run from repo root:  python tests/smoke_clone_importer.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

BACKEND = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "backend")
sys.path.insert(0, BACKEND)

# Radar fixture home: config writes + crew records land there
CREW_HOME = tempfile.mkdtemp(prefix="siwb-clone-crew-")
os.environ["KIROCREW_HOME"] = CREW_HOME

import api           # noqa: E402
import github        # noqa: E402
import projects      # noqa: E402
import radar         # noqa: E402

DATA = tempfile.mkdtemp(prefix="siwb-clone-data-")
WORK = tempfile.mkdtemp(prefix="siwb-clone-work-")
CLONES = os.path.join(WORK, "clones")          # does NOT exist yet —
                                               # clone-import must create it
RADAR_DATA = os.path.join(CREW_HOME, "apps", "issue-radar", "data")
os.makedirs(RADAR_DATA, exist_ok=True)
CFG = os.path.join(RADAR_DATA, "config.json")

TOKEN = "SECRET123-do-not-leak"
TOKEN_FILE = os.path.join(DATA, "github-token")

GIT = shutil.which("git")
REMOTE_SRC = os.path.join(WORK, "remote-src")   # the fake "github" repo
FILE_URL = "file:///" + REMOTE_SRC.replace(os.sep, "/")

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


def git(*args, **kw):
    return subprocess.run(["git"] + list(args), capture_output=True,
                          text=True, **kw)


def origin_of(path):
    r = git("-C", path, "remote", "get-url", "origin")
    return (r.stdout or "").strip()


def config_text(path):
    cfg = os.path.join(path, ".git", "config")
    if not os.path.isfile(cfg):
        return ""
    with open(cfg, "r", encoding="utf-8") as f:
        return f.read()


# --- fixture: the local "remote" repo the clone_urls patch serves -------------
def build_remote():
    os.makedirs(REMOTE_SRC)
    git("init", REMOTE_SRC)
    with open(os.path.join(REMOTE_SRC, "README.md"), "w",
              encoding="utf-8") as f:
        f.write("# fixture remote\n")
    git("-C", REMOTE_SRC, "add", ".")
    git("-C", REMOTE_SRC, "-c", "user.email=t@example.com",
        "-c", "user.name=t", "commit", "-m", "init")


# --- fixture: the GitHub API page _gh_get serves -------------------------------
FAKE_PAGE = [
    {"owner": {"login": "acme"}, "name": "widgets", "private": True,
     "fork": False, "archived": False, "description": "widget factory",
     "default_branch": "main", "html_url": "https://github.com/acme/widgets",
     "pushed_at": "2026-12-01T10:00:00Z", "language": "Python"},
    {"owner": {"login": "acme"}, "name": "other", "private": False,
     "fork": False, "archived": True, "description": "",
     "default_branch": "main", "html_url": "https://github.com/acme/other",
     "pushed_at": "2026-11-01T10:00:00Z", "language": "Go"},
    {"owner": {"login": "bob"}, "name": "forky", "private": False,
     "fork": True, "archived": False, "description": "a gadget toolkit",
     "default_branch": "master", "html_url": "https://github.com/bob/forky",
     "pushed_at": "2026-10-01T10:00:00Z", "language": ""},
]


def fake_gh_get(url, token, timeout=30):
    if "page=1" in url:
        return FAKE_PAGE          # < 100 items -> list_repos stops here
    return []


def fake_clone_urls(doc, o, r):
    """The clone itself comes from the local fixture; origin is then
    reset to the clean github URL — exactly the production contract."""
    return FILE_URL, "https://github.com/%s/%s.git" % (o, r)


try:
    api.init(DATA)

    # --- 1. discovery: the token gate -----------------------------------------
    st, out = api.dispatch("GET", "/github/repos")
    check("repos: no token -> 400 with the authorize hint",
          st == 400 and "no github token" in (out.get("error") or ""),
          str(out)[:200])

    # install the token, patch the API
    with open(TOKEN_FILE, "w", encoding="utf-8") as f:
        f.write(TOKEN)
    github._gh_get = fake_gh_get

    st, out = api.dispatch("GET", "/github/repos")
    repos = out.get("repos") or []
    check("repos: 200 with the token", st == 200 and len(repos) == 3,
          str(out)[:300])
    w = next((r for r in repos if r["name"] == "widgets"), None) or {}
    check("repos: entry carries the facts the wizard shows",
          w.get("owner") == "acme" and w.get("private") is True
          and w.get("language") == "Python"
          and w.get("default_branch") == "main"
          and w.get("pushed_at") == "2026-12-01T10:00:00Z",
          str(w)[:200])
    check("repos: nothing registered yet",
          all(r["registered"] is False for r in repos), str(repos)[:200])

    st, out = api.dispatch("GET", "/github/repos?q=wid")
    check("repos: q filters on name",
          st == 200 and [r["name"] for r in out.get("repos") or []]
          == ["widgets"], str(out)[:200])
    st, out = api.dispatch("GET", "/github/repos?q=gadget")
    check("repos: q filters on description",
          st == 200 and [r["name"] for r in out.get("repos") or []]
          == ["forky"], str(out)[:200])

    # --- 2. clone + import: the real pipeline on a real clone ------------------
    if not GIT:
        print("SKIP  git not on PATH — clone checks not run")
    else:
        build_remote()
        github.clone_urls = fake_clone_urls

        st, out = api.dispatch("POST", "/projects/clone-import", {
            "dest": CLONES,
            "repos": [{"owner": "acme", "repo": "widgets"},
                      {"owner": "bob", "repo": "forky"}],
        })
        check("clone-import: 200", st == 200, str(out)[:300])
        check("clone-import: dest reported + auto-created",
              out.get("dest") == os.path.abspath(CLONES)
              and os.path.isdir(CLONES), str(out)[:200])
        res = {r["repo"]: r for r in out.get("results") or []}
        check("clone-import: both cloned + imported",
              res.get("widgets", {}).get("status") == "imported"
              and res.get("widgets", {}).get("clone") == "cloned"
              and res.get("forky", {}).get("status") == "imported"
              and res.get("forky", {}).get("clone") == "cloned",
              str(out)[:400])
        wt = os.path.join(CLONES, "widgets")
        check("clone: widgets landed under dest as its own folder",
              os.path.isdir(os.path.join(wt, ".git")), wt)
        check("clone: origin reset to the clean github URL",
              origin_of(wt) == "https://github.com/acme/widgets.git",
              origin_of(wt))
        check("clone: no token anywhere in .git/config",
              TOKEN not in config_text(wt), config_text(wt)[:200])
        check("clone: report note names the source",
              "acme/widgets" in (res["widgets"].get("note") or ""),
              str(res["widgets"])[:200])

        st, proj = api.dispatch("GET", "/projects/widgets")
        check("registry: widgets project registered from the real origin",
              st == 200 and (proj.get("repo") or {}).get("owner") == "acme"
              and (proj.get("repo") or {}).get("repo") == "widgets"
              and os.path.normpath(proj.get("path") or "")
              == os.path.normpath(wt), str(proj)[:300])
        st, proj = api.dispatch("GET", "/projects/forky")
        check("registry: forky project registered (bob/forky)",
              st == 200 and (proj.get("repo") or {}).get("owner") == "bob",
              str(proj)[:200])

        cfg = read_cfg()
        rows = {(r.get("owner"), r.get("repo"))
                for r in cfg.get("repos") or []}
        check("radar: both repos in Issue Radar's config",
              ("acme", "widgets") in rows and ("bob", "forky") in rows,
              str(cfg)[:300])
        check("radar: a crew per clone",
              (res["widgets"].get("crew") or {}).get("ok") is True
              and (res["forky"].get("crew") or {}).get("ok") is True
              and bool(radar.list_crews("acme", "widgets"))
              and bool(radar.list_crews("bob", "forky")),
              str(res["widgets"].get("crew"))[:200])

        # --- 3. idempotency: reuse, never re-clone, never duplicate ------------
        n_before = len(api._STORE.load()["projects"])
        st, out2 = api.dispatch("POST", "/projects/clone-import", {
            "dest": CLONES,
            "repos": [{"owner": "acme", "repo": "widgets"},
                      {"owner": "bob", "repo": "forky"}],
        })
        res2 = {r["repo"]: r for r in out2.get("results") or []}
        check("clone-import: re-run reuses the checkout",
              st == 200 and res2["widgets"]["clone"] == "reused"
              and res2["forky"]["clone"] == "reused"
              and "already cloned" in (res2["widgets"]["note"] or ""),
              str(out2)[:300])
        check("clone-import: re-run updates in place (already, no dupes)",
              res2["widgets"]["already"] is True
              and len(api._STORE.load()["projects"]) == n_before,
              str(out2)[:300])
        check("clone-import: radar re-run says already-connected",
              (res2["widgets"].get("radar") or {}).get("action")
              == "already-connected", str(res2["widgets"])[:200])

        # --- 4. refusal: a foreign folder at the target path is never touched --
        gadget = os.path.join(CLONES, "gadget")
        os.makedirs(gadget)
        with open(os.path.join(gadget, "precious.txt"), "w",
                  encoding="utf-8") as f:
            f.write("do not delete me\n")
        st, out3 = api.dispatch("POST", "/projects/clone-import", {
            "dest": CLONES, "repos": [{"owner": "acme", "repo": "gadget"}],
        })
        row3 = (out3.get("results") or [{}])[0]
        check("clone-import: existing non-git folder refused, untouched",
              st == 200 and row3.get("status") == "failed"
              and "refusing" in (row3.get("note") or "")
              and os.path.isfile(os.path.join(gadget, "precious.txt")),
              str(out3)[:300])

        # --- 5. dedupe within one request --------------------------------------
        st, out4 = api.dispatch("POST", "/projects/clone-import", {
            "dest": CLONES,
            "repos": [{"owner": "acme", "repo": "widgets"},
                      {"owner": "acme", "repo": "widgets"}],
        })
        check("clone-import: duplicate entries collapse to one row",
              st == 200 and len(out4.get("results") or []) == 1,
              str(out4)[:200])

        # --- 6. discovery again: the registered flag flips ----------------------
        st, out5 = api.dispatch("GET", "/github/repos")
        by = {r["name"]: r for r in out5.get("repos") or []}
        check("repos: registered flag flips after clone-import",
              st == 200 and by["widgets"]["registered"] is True
              and by["forky"]["registered"] is True
              and by["other"]["registered"] is False, str(out5)[:300])

    # --- 7. validation guards (no git needed) -----------------------------------
    st, out = api.dispatch("POST", "/projects/clone-import", {})
    check("clone-import: no dest -> 400",
          st == 400 and "dest required" in (out.get("error") or ""),
          str(out)[:200])
    st, out = api.dispatch("POST", "/projects/clone-import",
                           {"dest": CLONES})
    check("clone-import: no repos -> 400",
          st == 400 and "no repos" in (out.get("error") or ""),
          str(out)[:200])
    afile = os.path.join(WORK, "afile")
    with open(afile, "w", encoding="utf-8") as f:
        f.write("x")
    st, out = api.dispatch("POST", "/projects/clone-import", {
        "dest": afile, "repos": [{"owner": "acme", "repo": "widgets"}]})
    check("clone-import: dest that is a file -> 400, honest note",
          st == 400 and "cannot create" in (out.get("error") or ""),
          str(out)[:200])
    st, out = api.dispatch("POST", "/projects/clone-import", {
        "dest": os.path.join(WORK, "clones2"),
        "repos": [{"owner": "acme", "repo": "../evil"}]})
    row = (out.get("results") or [{}])[0]
    check("clone-import: path-escaping repo name refused",
          st == 200 and row.get("status") == "failed"
          and "folder name" in (row.get("note") or "")
          and not os.path.exists(os.path.join(WORK, "evil")),
          str(out)[:300])

    # --- 8. the scrub guard -----------------------------------------------------
    doc = api._STORE.load()
    scrubbed = projects._scrub_token(
        "fatal: unable to access "
        "https://x-access-token:%s@github.com/acme/widgets/" % TOKEN, doc)
    check("scrub: the token never reaches the report",
          TOKEN not in scrubbed and "***" in scrubbed, scrubbed[:200])

finally:
    shutil.rmtree(CREW_HOME, ignore_errors=True)
    shutil.rmtree(DATA, ignore_errors=True)
    shutil.rmtree(WORK, ignore_errors=True)

print("\n%d checks, %d failures" % (checks, len(fails)))
if fails:
    print("FAILED: " + ", ".join(fails))
    sys.exit(1)
print("ALL PASS")