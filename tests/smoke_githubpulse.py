"""Smoke test: the GitHub pulse — the project's status on GitHub at a
glance (GET /projects/<pid>/github). Pure aggregation and endpoint
construction are pinned with fixtures; fetching is injectable, so the
whole suite is hermetic — no network, no spawned process, and the
stored token is never seen by any URL (the fake get asserts it).

Run from repo root:  python tests/smoke_githubpulse.py
"""
import calendar
import json
import os
import shutil
import sys
import tempfile
import time

BACKEND = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "backend")
sys.path.insert(0, BACKEND)

CREW_HOME = tempfile.mkdtemp(prefix="siwb-pulse-crew-")
os.environ["KIROCREW_HOME"] = CREW_HOME

import api           # noqa: E402
import githubpulse   # noqa: E402

DATA = tempfile.mkdtemp(prefix="siwb-pulse-data-")
WORK = tempfile.mkdtemp(prefix="siwb-pulse-work-")

fails = []
checks = 0


def check(name, cond, detail=""):
    global checks
    checks += 1
    print(("PASS " if cond else "FAIL ") + name
          + ((" — " + detail) if detail and not cond else ""))
    if not cond:
        fails.append(name)


def call(method, path, body=None):
    return api.dispatch(method, path, body)


api.init(DATA)

# --- a fixed clock: 2026-12-11T00:00:00Z — every age/date below derives
# --- from it, so the suite is deterministic whatever day it runs
NOW = float(calendar.timegm((2026, 12, 11, 0, 0, 0, 0, 0)))


def iso(days_before_now):
    """A GitHub-shaped ISO timestamp `days_before_now` days before NOW.
    Negative = in the future (iso(-5) is 5 days AFTER NOW)."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ",
                         time.gmtime(NOW - days_before_now * 86400))


def due_on(days_before_now):
    """A milestone due date: midnight UTC on that day."""
    return iso(days_before_now)[:10] + "T00:00:00Z"


# --- fixture pages -------------------------------------------------------------
def pages_fixture():
    return {
        "repo": {
            "stargazers_count": 42,
            "forks_count": 7,
            "subscribers_count": 5,
            "open_issues_count": 10,
            "pushed_at": iso(2),
            "default_branch": "main",
            "archived": False,
            "description": "  a fixture repo  ",
        },
        "issues_open": {"total_count": 23},
        "prs_open": {"total_count": 4},
        "issues_30d": {"total_count": 6},
        "prs_30d": {"total_count": 1},
        "milestones": [
            # deliberately out of order — aggregate must sort them
            {"number": 3, "title": "  Later release  ", "due_on": None,
             "open_issues": 2, "closed_issues": 0,
             "html_url": "https://github.com/o/r/milestones/3"},
            {"number": 1, "title": "Overdue thing",
             "due_on": due_on(10),   # due 10 days BEFORE now -> overdue
             "open_issues": 5, "closed_issues": 5},
            {"number": 2, "title": "v1.0", "due_on": due_on(-5),
             "open_issues": 3, "closed_issues": 1,
             "description": "  ship it  "},
            {"number": 4, "title": "alpha", "due_on": None},
        ],
        "recent": [
            # the issues feed: issues AND PRs mixed, GitHub tags PRs
            {"number": 101, "title": "fresh one",
             "created_at": iso(3), "labels": [{"name": "bug"}],
             "html_url": "https://github.com/o/r/issues/101"},
            {"number": 100, "title": "ancient one",
             "created_at": iso(45), "labels": [],
             "html_url": "https://github.com/o/r/issues/100"},
            {"number": 99, "title": "exactly at the line",
             "created_at": iso(30)},
            {"number": 98, "title": "a PR in the issues feed",
             "created_at": iso(1), "pull_request": {"url": "x"}},
            {"number": 97, "title": "no created_at", "labels": "junk"},
        ],
        "pulls": [
            {"number": 55, "title": "ready PR", "created_at": iso(4),
             "user": {"login": "stormlrd"}, "draft": False,
             "html_url": "https://github.com/o/r/pull/55"},
            {"number": 54, "title": "draft PR", "created_at": iso(60),
             "user": None, "draft": True},
        ],
    }


EPS = githubpulse._endpoints("stormlrd", "ZenRobin", NOW)
TOKEN = "tok-never-leaves"


def key_for(url):
    """Route a URL to its fixture page. The six date-free endpoints
    match exactly; the two 30-day searches carry a created:>= date
    that depends on the caller's clock, so they match on shape."""
    for name in ("repo", "milestones", "recent", "pulls",
                 "issues_open", "prs_open"):
        if url == EPS[name]:
            return name
    if "created:" in url and "is:issue" in url:
        return "issues_30d"
    if "created:" in url and "is:pr" in url:
        return "prs_30d"
    raise AssertionError("unexpected URL pulled: " + url)


def fake_get(url):
    assert TOKEN not in url, "the token must never ride in a URL"
    return pages_fixture()[key_for(url)]


# ==============================================================================
# 1. parse_ts / age_days — the clock helpers
# ==============================================================================
check("parse_ts: Z timestamp -> epoch",
      githubpulse.parse_ts("2026-12-11T00:00:00Z") == NOW,
      str(githubpulse.parse_ts("2026-12-11T00:00:00Z")))
check("parse_ts: offset timestamp -> None (never guesses)",
      githubpulse.parse_ts("2026-12-11T00:00:00+02:00") is None)
check("parse_ts: garbage / missing -> None",
      githubpulse.parse_ts("not a date") is None
      and githubpulse.parse_ts(None) is None
      and githubpulse.parse_ts("") is None)
check("age_days: whole days since a timestamp",
      githubpulse.age_days(iso(3), NOW) == 3)
check("age_days: future-dated reads 0, never negative",
      githubpulse.age_days(iso(-2), NOW) == 0)
check("age_days: missing/garbage reads None (unknown, not fresh)",
      githubpulse.age_days("junk", NOW) is None
      and githubpulse.age_days(None, NOW) is None)

# ==============================================================================
# 2. milestone_view — the roadmap row
# ==============================================================================
mv = githubpulse.milestone_view(
    {"number": 2, "title": "v1.0", "due_on": due_on(-5),
     "open_issues": 3, "closed_issues": 1, "description": "  ship it  "},
    NOW)
check("milestone: pct rounds closed/total",
      mv["pct"] == 25, str(mv["pct"]))
check("milestone: due in 5 days, not overdue",
      mv["days_left"] == 5 and mv["overdue"] is False, str(mv))
check("milestone: description stripped",
      mv["description"] == "ship it")
mv2 = githubpulse.milestone_view(
    {"number": 1, "title": "Overdue", "due_on": due_on(10),
     "open_issues": 5, "closed_issues": 5}, NOW)
check("milestone: past due -> overdue with negative days_left",
      mv2["overdue"] is True and mv2["days_left"] == -10
      and mv2["pct"] == 50, str(mv2))
mv3 = githubpulse.milestone_view(
    {"number": 9, "title": "   ", "open_issues": 0, "closed_issues": 0}, NOW)
check("milestone: empty milestone -> pct None, untitled fallback",
      mv3["pct"] is None and mv3["title"] == "(untitled)"
      and mv3["due_on"] is None and mv3["days_left"] is None)

# ==============================================================================
# 3. aggregate — the pure computation
# ==============================================================================
agg = githubpulse.aggregate(pages_fixture(), NOW)
c = agg["counts"]
check("aggregate: counts come from the search total_count",
      c["issues_open"] == 23 and c["prs_open"] == 4
      and c["issues_30d"] == 6 and c["prs_30d"] == 1, json.dumps(c))
r = agg["repo"]
check("aggregate: repo facts mapped, description stripped",
      r["stars"] == 42 and r["forks"] == 7 and r["default_branch"] == "main"
      and r["archived"] is False and r["description"] == "a fixture repo",
      json.dumps(r))
check("aggregate: PRs split out of the issues feed via pull_request key",
      all(x["number"] != 98 for x in agg["recent_issues"])
      and agg["recent_issues_sample"] == 4,
      json.dumps([x["number"] for x in agg["recent_issues"]]))
si = agg["stale_issues"]
check("aggregate: aging counts >= 30d (30d-old counts, fresh does not, "
      "unknown does not)",
      si["count"] == 2 and si["sample"] == 4 and si["threshold_days"] == 30,
      json.dumps(si))
nums = [x["number"] for x in agg["milestones"]]
check("aggregate: milestones due-dated first (earliest due first), "
      "then undated alphabetically",
      nums == [1, 2, 4, 3], json.dumps(nums))
pr0 = agg["recent_prs"][0]
check("aggregate: PR row carries author + draft flag",
      pr0["author"] == "stormlrd" and pr0["draft"] is False
      and agg["recent_prs"][1]["author"] is None
      and agg["recent_prs"][1]["draft"] is True,
      json.dumps(agg["recent_prs"]))
check("aggregate: garbage pages tolerated",
      githubpulse.aggregate({}, NOW)["counts"]["issues_open"] is None
      and githubpulse.aggregate({"repo": "junk", "recent": "junk",
                                 "milestones": "junk"}, NOW)["repo"]["stars"]
      is None)
big = githubpulse.aggregate(
    {"recent": [{"number": i, "title": "t", "created_at": iso(1)}
                for i in range(12)],
     "pulls": [{"number": i, "title": "p", "created_at": iso(1),
                "user": {"login": "u"}} for i in range(12)]}, NOW)
check("aggregate: lists capped at 8 shown rows, sample keeps the truth",
      len(big["recent_issues"]) == 8 and big["recent_issues_sample"] == 12
      and len(big["recent_prs"]) == 8,
      str((len(big["recent_issues"]), big["recent_issues_sample"])))

# ==============================================================================
# 4. _endpoints — the exact URLs one pulse pulls (pure, pinned)
# ==============================================================================
date30 = time.strftime("%Y-%m-%d", time.gmtime(NOW - 30 * 86400))
check("endpoints: repo URL exact",
      EPS["repo"] == "https://api.github.com/repos/stormlrd/ZenRobin",
      EPS["repo"])
check("endpoints: milestones state=open, per_page=20",
      EPS["milestones"].endswith("/milestones?state=open&per_page=20"),
      EPS["milestones"])
check("endpoints: recent issues open, newest first, per_page=30",
      EPS["recent"].endswith(
          "/issues?state=open&per_page=30&sort=created&direction=desc"),
      EPS["recent"])
check("endpoints: pulls open, newest first, per_page=15",
      EPS["pulls"].endswith(
          "/pulls?state=open&per_page=15&sort=created&direction=desc"),
      EPS["pulls"])
check("endpoints: open-issue search qualifiers scoped to the repo",
      "q=repo:stormlrd%2FZenRobin+is:issue+state:open&per_page=1"
      in EPS["issues_open"], EPS["issues_open"])
check("endpoints: open-PR search qualifiers",
      "q=repo:stormlrd%2FZenRobin+is:pr+state:open&per_page=1"
      in EPS["prs_open"], EPS["prs_open"])
check("endpoints: 30-day inflow searches carry created:>=" + date30,
      ("created:%3E%3D" + date30) in EPS["issues_30d"]
      and ("created:%3E%3D" + date30) in EPS["prs_30d"],
      EPS["issues_30d"])
check("endpoints: owner/repo with URL-unsafe characters get quoted",
      githubpulse._endpoints("a b", "c/d", NOW)["repo"]
      == "https://api.github.com/repos/a%20b/c%2Fd")

# ==============================================================================
# 5. fetch — injectable get + cache, no network
# ==============================================================================
githubpulse._CACHE.clear()
DOC = api._STORE.load()

try:
    githubpulse.fetch(DOC, "", "x", now=NOW, cache={}, get=fake_get)
    check("fetch: empty owner -> ValueError", False)
except ValueError as e:
    check("fetch: empty owner -> ValueError",
          "no owner/repo" in str(e), str(e))
try:
    githubpulse.fetch(DOC, "o", "", now=NOW, cache={}, get=fake_get)
    check("fetch: empty repo -> ValueError", False)
except ValueError as e:
    check("fetch: empty repo -> ValueError", "no owner/repo" in str(e))

# no token file anywhere in DATA -> ValueError with the authorize hint
try:
    githubpulse.fetch(DOC, "stormlrd", "ZenRobin", now=NOW, cache={},
                      get=fake_get)
    check("fetch: no token -> ValueError with the authorize hint", False)
except ValueError as e:
    check("fetch: no token -> ValueError with the authorize hint",
          "Authorize GitHub" in str(e), str(e))

# the token appears (a file under the data dir, exactly like the real
# settings flow) — from here on the module-level fetches have one
TOK_PATH = os.path.join(DATA, "github-token")
with open(TOK_PATH, "w") as f:
    f.write(TOKEN)

# happy path: the fake get records nothing here (fresh cache), serves fixtures
cache5 = {}
out = githubpulse.fetch(DOC, "stormlrd", "ZenRobin", now=NOW,
                        cache=cache5, get=fake_get)
check("fetch: payload carries identity + provenance, cached=False",
      out["owner"] == "stormlrd" and out["repo_name"] == "ZenRobin"
      and out["url"] == "https://github.com/stormlrd/ZenRobin"
      and out["window_days"] == 30 and out["cached"] is False
      and out["fetched_at"].startswith("2026-"),
      json.dumps({k: out.get(k) for k in ("owner", "repo_name", "url",
                                          "window_days", "cached")}))
check("fetch: aggregate flows through the fetch path",
      out["counts"]["issues_open"] == 23 and len(out["milestones"]) == 4)

# counting get: cache / refresh / TTL behaviour
hits = []


def counting_get(url):
    hits.append(url)
    return fake_get(url)


cache6 = {}
githubpulse.fetch(DOC, "stormlrd", "ZenRobin", now=NOW,
                  cache=cache6, get=counting_get)
check("fetch: pulls every endpoint exactly once",
      len(hits) == 8 and sorted(hits) == sorted(EPS.values()),
      str(len(hits)))

out2 = githubpulse.fetch(DOC, "stormlrd", "ZenRobin", now=NOW + 10,
                         cache=cache6, get=counting_get)
check("fetch: within TTL -> cached payload, no refetch",
      out2["cached"] is True and out2["cache_age_s"] == 10
      and len(hits) == 8, str(out2.get("cache_age_s")))
check("fetch: cache key is case-insensitive on owner/repo",
      githubpulse.fetch(DOC, "StormlRD", "zenrobin", now=NOW + 11,
                        cache=cache6, get=counting_get)["cached"] is True
      and len(hits) == 8)

out3 = githubpulse.fetch(DOC, "stormlrd", "ZenRobin", now=NOW + 12,
                         cache=cache6, get=counting_get, refresh=True)
check("fetch: refresh forces a re-pull even inside the TTL",
      out3["cached"] is False and len(hits) == 16, str(len(hits)))

out4 = githubpulse.fetch(DOC, "stormlrd", "ZenRobin",
                         now=NOW + 12 + githubpulse._CACHE_TTL + 1,
                         cache=cache6, get=counting_get)
check("fetch: past TTL re-pulls on its own",
      out4["cached"] is False and len(hits) == 24, str(len(hits)))

# ==============================================================================
# 6. the route — record gate, token gate, error mapping, refresh passthrough
# ==============================================================================
st, proj = call("POST", "/projects", {"name": "Pulse Demo",
                                      "path": os.path.join(WORK, "p")})
check("route fixture: project created", st == 201, str(st))
PID = proj["id"]
st, _ = call("POST", "/projects/%s/update" % PID,
             {"owner": "stormlrd", "repo": "ZenRobin"})
check("route fixture: owner/repo set on the record", st == 200, str(st))

githubpulse._CACHE.clear()
st, body = call("GET", "/projects/nope/github")
check("route: unknown project -> 404", st == 404, str(st))

st, proj2 = call("POST", "/projects", {"name": "Bare",
                                       "path": os.path.join(WORK, "b")})
st, body = call("GET", "/projects/%s/github" % proj2["id"])
check("route: record without owner/repo -> 400 with the fix hint",
      st == 400 and "Update record" in body.get("error", ""),
      str(st) + " " + json.dumps(body))

# no token (file removed for the check) -> the route turns the
# module's ValueError into a 400, never a 500
os.remove(TOK_PATH)
st, body = call("GET", "/projects/%s/github" % PID)
check("route: no token -> 400 (authorize hint), never 500",
      st == 400 and "Authorize GitHub" in body.get("error", ""),
      str(st) + " " + json.dumps(body))
with open(TOK_PATH, "w") as f:
    f.write(TOKEN)

# token present; the real fetcher would hit the network — swap it out
real_default = githubpulse._default_get
route_hits = []


def route_fake_get(url):
    route_hits.append(url)
    return fake_get(url)


githubpulse._default_get = lambda token: route_fake_get
try:
    githubpulse._CACHE.clear()
    st, body = call("GET", "/projects/%s/github" % PID)
    check("route: happy path 200 with counts + roadmap",
          st == 200 and body["counts"]["issues_open"] == 23
          and len(body["milestones"]) == 4
          and body["url"] == "https://github.com/stormlrd/ZenRobin"
          and body["cached"] is False,
          str(st) + " " + json.dumps(body)[:200])
    check("route: token never rides in a URL",
          len(route_hits) == 8 and TOKEN not in json.dumps(route_hits),
          str(len(route_hits)))

    st, body = call("GET", "/projects/%s/github" % PID)
    check("route: second call rides the cache (no new pulls)",
          st == 200 and body["cached"] is True and len(route_hits) == 8,
          str(len(route_hits)))

    st, body = call("GET", "/projects/%s/github?refresh=1" % PID)
    check("route: ?refresh=1 forces a re-pull",
          st == 200 and body["cached"] is False
          and len(route_hits) == 16, str(len(route_hits)))

    # a GitHub failure surfaces as 502 — and never poisons the cache
    githubpulse._CACHE.clear()
    fail_attempts = []

    def failing_get(url):
        fail_attempts.append(url)
        raise RuntimeError("github api failed: HTTP 500")

    githubpulse._default_get = lambda token: failing_get
    st, body = call("GET", "/projects/%s/github" % PID)
    check("route: GitHub failure -> 502 with the reason",
          st == 502 and "HTTP 500" in body.get("error", ""),
          str(st) + " " + json.dumps(body))
    check("route: the failure aborts on the first endpoint",
          len(fail_attempts) == 1, str(len(fail_attempts)))
    githubpulse._CACHE.clear()
    st, body = call("GET", "/projects/%s/github" % PID)
    check("route: a failure is not cached (next call tries again)",
          st == 502 and len(fail_attempts) == 2,
          str(len(fail_attempts)))
finally:
    githubpulse._default_get = real_default

# ==============================================================================
shutil.rmtree(CREW_HOME, ignore_errors=True)
shutil.rmtree(DATA, ignore_errors=True)
shutil.rmtree(WORK, ignore_errors=True)

print()
if fails:
    print("FAILED: %d of %d checks: %s" % (len(fails), checks, fails))
    sys.exit(1)
print("ALL PASS (%d checks)" % checks)