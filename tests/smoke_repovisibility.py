"""Smoke test: repo VISIBILITY end to end — the git-baseline remediation
lets the user pick private / public / internal, the choice must survive
the whole chain: /setup/run route -> run_step -> _bootstrap_git ->
ensure_repo -> the GitHub POST body; and the live-verified visibility
must ride back out: github_repo_state extracts it from the GET /repos
reply and live_status carries it to the projects list. Hermetic: urlopen
is faked (requests recorded, never sent), _bootstrap_git/detect are
stubbed for the route checks.

Run from repo root:  python tests/smoke_repovisibility.py
"""
import json
import os
import sys
import tempfile

BACKEND = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "backend")
sys.path.insert(0, BACKEND)

# Radar-off home: Issue Radar absent, nothing else to disturb
CREW_HOME = tempfile.mkdtemp(prefix="siwb-repviz-crew-")
os.environ["KIROCREW_HOME"] = CREW_HOME

import api       # noqa: E402
import github    # noqa: E402
import projects  # noqa: E402

DATA = tempfile.mkdtemp(prefix="siwb-repviz-data-")
WORK = tempfile.mkdtemp(prefix="siwb-repviz-work-")

fails = []
checks = 0


def check(name, cond, detail=""):
    global checks
    checks += 1
    print(("PASS " if cond else "FAIL ") + name
          + ((" — " + detail) if detail and not cond else ""))
    if not cond:
        fails.append(name)


# --- hermetic GitHub API: fake urlopen that records every request -----------
class FakeResp:
    def __init__(self, status, payload):
        self.status = status
        self._payload = json.dumps(payload).encode()

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


calls = []            # (method, url, parsed body or None)
next_status = [201]
next_payload = [{}]
LOGIN = ["stormlrd"]


def fake_urlopen(req, timeout=None):
    method = req.get_method()
    url = req.full_url
    body = json.loads(req.data) if req.data else None
    calls.append((method, url, body))
    if method == "GET" and url == "https://api.github.com/user":
        return FakeResp(200, {"login": LOGIN[0]})
    return FakeResp(next_status[0], next_payload[0])


real_urlopen = github.urllib.request.urlopen
real_token = github._token
github.urllib.request.urlopen = fake_urlopen
github._token = lambda doc: "fake-token"
DOC = {"settings": {"github": {}}}

try:
    # --- 1. ensure_repo: the choice reaches the POST body -------------------
    def ensure(owner, name, vis=None):
        calls.clear()
        ok, note = (github.ensure_repo(DOC, owner, name) if vis is None
                    else github.ensure_repo(DOC, owner, name,
                                            visibility=vis))
        post = [c for c in calls if c[0] == "POST"]
        return ok, note, post[-1] if post else None

    ok, note, post = ensure("stormlrd", "widget", "public")
    check("public: created ok", ok is True, note)
    check("public: note names the visibility",
          "(public)" in note, note)
    check("public: personal owner -> POST /user/repos",
          post and post[1] == "https://api.github.com/user/repos",
          post and post[1])
    check("public: body carries visibility + auto_init off",
          post and post[2] == {"name": "widget", "visibility": "public",
                               "auto_init": False},
          post and json.dumps(post[2]))

    ok, note, post = ensure("SilentImperium", "widget", "internal")
    check("internal: org owner -> POST /orgs/{owner}/repos",
          post and post[1]
          == "https://api.github.com/orgs/SilentImperium/repos",
          post and post[1])
    check("internal: body carries visibility",
          post and post[2].get("visibility") == "internal",
          post and json.dumps(post[2]))

    ok, note, post = ensure("stormlrd", "widget")
    check("no choice: defaults to private",
          post and post[2].get("visibility") == "private",
          post and json.dumps(post[2]))

    ok, note, post = ensure("stormlrd", "widget", "SECRET")
    check("unknown visibility normalises to private (never silent)",
          post and post[2].get("visibility") == "private",
          post and json.dumps(post[2]))

    # --- 2. ensure_repo: idempotency + no-token guards kept -----------------
    next_status[0], next_payload[0] = 422, {
        "errors": [{"message": "name already exists"}]}
    ok, note, _ = ensure("stormlrd", "widget", "public")
    check("422 'already exists' still counts as success",
          ok is True and "already exists" in note and "reusing" in note,
          note)
    next_status[0], next_payload[0] = 201, {}

    github._token = lambda doc: None
    calls.clear()
    ok, note = github.ensure_repo(DOC, "stormlrd", "widget", "public")
    check("no token: refuses with guidance, makes no call",
          ok is False and "token" in note.lower() and not calls, note)
    github._token = real_token

    # --- 3. the route validates, run_step forwards --------------------------
    api.init(DATA)
    p_dir = os.path.join(WORK, "visproj")
    os.makedirs(p_dir, exist_ok=True)
    st, proj = api.dispatch("POST", "/projects", {
        "name": "Vis Proj", "path": p_dir,
        "owner": "acme", "repo": "widget"})
    check("project created", st == 201, str(proj)[:200])
    pid = proj["id"]

    # hermetic: detect says 'no origin yet', bootstrap records the visibility
    real_detect = projects.detect
    real_boot = projects._bootstrap_git
    boot_calls = []
    projects.detect = lambda path: {"github_remote": None, "is_git": False}
    projects._bootstrap_git = (
        lambda proj, doc, visibility="private": (
            boot_calls.append(visibility), (True, "patched (test)"))[-1])

    try:
        for vis, want in (("public", "public"), ("internal", "internal"),
                          (None, "private")):
            body = {"step": "git-baseline"}
            if vis:
                body["visibility"] = vis
            boot_calls.clear()
            st, out = api.dispatch("POST", "/projects/%s/setup/run" % pid,
                                   body)
            step = (out or [{}])[0] if isinstance(out, list) else {}
            check("route %s: runs + forwards to the bootstrap" % (vis or
                          "default"),
                  st == 200 and step.get("status") == "done"
                  and boot_calls == [want],
                  "st=%s out=%s boot=%s" % (st, str(out)[:160], boot_calls))

        boot_calls.clear()
        st, out = api.dispatch(
            "POST", "/projects/%s/setup/run" % pid,
            {"step": "git-baseline", "visibility": "secret"})
        check("route: unknown visibility is a 400, never a silent pick",
              st == 400 and "secret" in str(out.get("error", ""))
              and not boot_calls,
              "st=%s out=%s" % (st, str(out)[:160]))
    finally:
        projects.detect = real_detect
        projects._bootstrap_git = real_boot

    # --- 4. github_repo_state: the visibility rides the "exists" reply -----
    # (fake_urlopen: everything but GET /user falls through to
    #  next_status / next_payload; _token is the real one and finds no
    #  token file in DATA unless the case installs one)
    for want in ("private", "public", "internal"):
        next_status[0], next_payload[0] = 200, {
            "full_name": "acme/w", "visibility": want}
        state, why, vis = github.github_repo_state(DOC, "acme", "w")
        check("repo state %s: exists + visibility passthrough" % want,
              state == "exists" and vis == want
              and why == "https://github.com/acme/w",
              "%s %s %s" % (state, why, vis))

    next_status[0], next_payload[0] = 200, {"full_name": "acme/w"}
    state, why, vis = github.github_repo_state(DOC, "acme", "w")
    check("repo state: 200 without a visibility field -> None, never guessed",
          state == "exists" and vis is None,
          "%s %s %s" % (state, why, vis))

    def raise_http(code):
        def boom(req, timeout=None):
            raise github.urllib.error.HTTPError(
                "https://api.github.com/repos/acme/w", code, "err", {}, None)
        return boom

    real_state_urlopen = github.urllib.request.urlopen
    github.urllib.request.urlopen = raise_http(404)
    state, why, vis = github.github_repo_state(DOC, "acme", "w")
    check("repo state: 404 no token -> unknown + None (private is invisible)",
          state == "unknown" and vis is None and "token" in why,
          "%s %s %s" % (state, why, vis))
    github._token = lambda doc: "fake-token"
    state, why, vis = github.github_repo_state(DOC, "acme", "w")
    check("repo state: 404 with token -> missing + None",
          state == "missing" and vis is None,
          "%s %s %s" % (state, why, vis))
    github._token = real_token
    github.urllib.request.urlopen = real_state_urlopen
    next_status[0], next_payload[0] = 202, {}
    state, why, vis = github.github_repo_state(DOC, "acme", "w")
    check("repo state: odd status -> unknown + None",
          state == "unknown" and vis is None,
          "%s %s %s" % (state, why, vis))

    # --- 5. live_status: the projects-list row carries the visibility ------
    real_repo_state = github.github_repo_state
    try:
        github.github_repo_state = (
            lambda doc, o, n: ("exists", "https://github.com/%s/%s" % (o, n),
                               "public"))
        live = projects.live_status(api._STORE,
                                    {"repo": {"owner": "acme",
                                              "repo": "vislist"}})
        check("live_status: verified repo carries visibility + note names it",
              live["github"]["status"] == "done"
              and live["github"]["visibility"] == "public"
              and "public" in live["github"]["note"],
              json.dumps(live["github"]))
        github.github_repo_state = lambda doc, o, n: ("exists", "url", None)
        live = projects.live_status(api._STORE,
                                    {"repo": {"owner": "acme",
                                              "repo": "novis"}})
        check("live_status: unreported visibility stays null",
              live["github"]["visibility"] is None,
              json.dumps(live["github"]))
    finally:
        github.github_repo_state = real_repo_state
finally:
    github.urllib.request.urlopen = real_urlopen

# --- verdict -----------------------------------------------------------------
if fails:
    print("\nFAILURES:\n" + "\n".join(" - " + f for f in fails))
    sys.exit(1)
print("\nALL PASS (%d checks)" % checks)
