"""GitHub pulse: the project's status on GitHub at a glance — open
issue / PR counts, repo facts, a 30-day inflow pulse, the open
milestones as a roadmap (progress, due dates, overdue flags), and the
newest open issues & PRs with their age and draft state.

Two rules govern everything here (same shape as launcher.py):

- Pure computation is split from fetching. ``aggregate`` takes raw API
  payloads and a clock; ``_endpoints`` builds the URLs. The smoke tests
  pin both with fixtures and never touch the network.
- Read-only end to end: GETs only, with the workbench's OWN stored
  GitHub token. The token never leaves this module and never rides in
  a payload.

Issue Radar watches the same source (GitHub) with its own token; its
API is gated behind the crew shell session, so the workbench reads
the shared source directly rather than proxying. One pull per repo is
cached for a few minutes; ``refresh`` forces a new one.
"""
import time
import urllib.parse

import github

_CACHE_TTL = 300          # seconds a pulse is reused before a re-pull
_MILESTONES = 20          # open milestones fetched (roadmap rows)
_RECENT_ISSUES = 30       # newest open issues fetched (age + labels)
_LISTED_PRS = 15          # open PRs fetched
_SHOWN = 8                 # rows of each list the card renders
_STALE_DAYS = 30          # "aging" threshold for the newest-issue sample
_WINDOW_DAYS = 30         # the inflow pulse window

_CACHE = {}                # (owner.lower(), repo.lower()) -> {"at", "payload"}


def parse_ts(value):
    """A GitHub ISO timestamp ('...Z') -> epoch seconds; None when
    missing or not that shape (never guesses at other formats)."""
    s = (value or "").strip()
    if not s.endswith("Z"):
        return None
    try:
        import calendar
        return float(calendar.timegm(
            time.strptime(s, "%Y-%m-%dT%H:%M:%SZ")))
    except ValueError:
        return None


def age_days(created_iso, now_epoch):
    """Whole days elapsed since a GitHub timestamp. Future-dated (a
    clock skew, not a real state) reads 0; missing/garbage reads None
    — unknown age is reported as unknown, never as fresh."""
    created = parse_ts(created_iso)
    if created is None:
        return None
    return max(0, int((now_epoch - created) // 86400))


def _milestone_raw_key(m):
    """Due-dated milestones first (nearest due first), then the
    undated ones alphabetically — the roadmap reads top-down."""
    due = parse_ts(m.get("due_on"))
    title = (m.get("title") or "").strip().lower()
    if due is None:
        return (1, 0.0, title)
    return (0, due, title)


def milestone_view(m, now_epoch):
    """One milestone as the roadmap row the card renders: progress
    percent, due date, days left (negative = overdue)."""
    open_n = m.get("open_issues") or 0
    closed_n = m.get("closed_issues") or 0
    total = open_n + closed_n
    due = parse_ts(m.get("due_on"))
    days_left = None if due is None else int((due - now_epoch) // 86400)
    return {
        "number": m.get("number"),
        "title": (m.get("title") or "").strip() or "(untitled)",
        "description": (m.get("description") or "").strip(),
        "due_on": (m.get("due_on") or "").strip() or None,
        "open_issues": open_n,
        "closed_issues": closed_n,
        "pct": None if not total else int(round(100.0 * closed_n / total)),
        "days_left": days_left,
        "overdue": days_left is not None and days_left < 0,
        "url": (m.get("html_url") or "").strip() or None,
    }


def _labels(it):
    out = []
    for lb in (it.get("labels") or []):
        if isinstance(lb, dict):
            name = (lb.get("name") or "").strip()
            if name:
                out.append(name)
    return out


def _issue_view(it, now_epoch):
    return {
        "number": it.get("number"),
        "title": (it.get("title") or "").strip(),
        "age_days": age_days(it.get("created_at"), now_epoch),
        "labels": _labels(it),
        "url": (it.get("html_url") or "").strip() or None,
    }


def _pr_view(it, now_epoch):
    v = _issue_view(it, now_epoch)
    v["author"] = ((it.get("user") or {}).get("login") or "").strip() or None
    v["draft"] = bool(it.get("draft"))
    return v


def aggregate(pages, now_epoch):
    """Raw GitHub API payloads + a clock -> the pulse the card renders.
    Pure: no network, no store, no wall clock of its own."""
    repo_raw = pages.get("repo") if isinstance(pages.get("repo"), dict) \
        else {}

    def count(key):
        payload = pages.get(key)
        if not isinstance(payload, dict):
            return None
        tc = payload.get("total_count")
        return tc if isinstance(tc, int) else None

    # the issues endpoint returns issues AND PRs mixed — GitHub tags
    # the PRs with a "pull_request" key; that key is the split
    mixed = [it for it in (pages.get("recent") or []) if isinstance(it, dict)]
    issues = [it for it in mixed if "pull_request" not in it]
    stale = sum(1 for it in issues
               if (age_days(it.get("created_at"), now_epoch) or 0)
               >= _STALE_DAYS)
    milestones = sorted([m for m in (pages.get("milestones") or [])
                         if isinstance(m, dict)], key=_milestone_raw_key)
    pulls = [it for it in (pages.get("pulls") or []) if isinstance(it, dict)]
    return {
        "repo": {
            "stars": repo_raw.get("stargazers_count"),
            "forks": repo_raw.get("forks_count"),
            "watchers": repo_raw.get("subscribers_count"),
            "open_combined": repo_raw.get("open_issues_count"),
            "pushed_at": (repo_raw.get("pushed_at") or "").strip() or None,
            "default_branch": (repo_raw.get("default_branch") or "").strip() or None,
            "archived": bool(repo_raw.get("archived")),
            "description": (repo_raw.get("description") or "").strip() or None,
        },
        "counts": {
            "issues_open": count("issues_open"),
            "prs_open": count("prs_open"),
            "issues_30d": count("issues_30d"),
            "prs_30d": count("prs_30d"),
        },
        "milestones": [milestone_view(m, now_epoch) for m in milestones],
        "recent_issues": [_issue_view(it, now_epoch) for it in issues[:_SHOWN]],
        "recent_issues_sample": len(issues),
        "recent_prs": [_pr_view(it, now_epoch) for it in pulls[:_SHOWN]],
        "stale_issues": {"count": stale, "sample": len(issues),
                         "threshold_days": _STALE_DAYS},
    }


def _endpoints(owner, repo, now_epoch):
    """The exact URLs one pulse pulls — pure, so the tests pin the
    search qualifiers and caps without a network."""
    # safe="" so a stray slash in owner/repo can never widen the path;
    # the search scope is quoted once, from the RAW names, so the
    # qualifier separators (+ and :) survive exactly one encode pass
    o, r = urllib.parse.quote(owner, safe=""), urllib.parse.quote(repo, safe="")
    date30 = time.strftime("%Y-%m-%d",
                           time.gmtime(now_epoch - _WINDOW_DAYS * 86400))
    base = "https://api.github.com/repos/%s/%s" % (o, r)

    def search(q):
        return "https://api.github.com/search/issues?q=" \
            + urllib.parse.quote(q, safe=":+") + "&per_page=1"

    scope = "repo:%s/%s" % (owner, repo)
    return {
        "repo": base,
        "milestones": base + "/milestones?state=open&per_page=%d" % _MILESTONES,
        "recent": base + ("/issues?state=open&per_page=%d"
                          "&sort=created&direction=desc" % _RECENT_ISSUES),
        "pulls": base + ("/pulls?state=open&per_page=%d"
                         "&sort=created&direction=desc" % _LISTED_PRS),
        "issues_open": search(scope + "+is:issue+state:open"),
        "prs_open": search(scope + "+is:pr+state:open"),
        "issues_30d": search(scope + "+is:issue+state:open+created:>=" + date30),
        "prs_30d": search(scope + "+is:pr+state:open+created:>=" + date30),
    }


def _default_get(token):
    """The real fetcher: github.gh_get with the stored token, plus the
    one message worth specialising — a 404 on the repo itself means
    missing-or-invisible, not 'the API failed'."""
    def get(url):
        try:
            return github.gh_get(url, token)
        except RuntimeError as e:
            if "HTTP 404" in str(e) and "/search/" not in url:
                raise RuntimeError("github says 404 — the repo is missing, "
                                   "or private and this token can't see "
                                   "it") from None
            raise
    return get


def fetch(doc, owner, repo, now=None, get=None, cache=None,
          refresh=False, ttl=_CACHE_TTL):
    """One read-only pulse of ``owner/repo``. Cached per repo for
    ``ttl`` seconds of wall clock; ``refresh`` forces a new pull.
    ``get(url) -> parsed JSON`` and ``cache`` are injectable so the
    smoke tests pin URLs, aggregation and cache behaviour without a
    network. No token -> ValueError (the authorize hint); GitHub
    failures surface as RuntimeError (the route maps them to 502)."""
    owner = (owner or "").strip()
    repo = (repo or "").strip()
    if not owner or not repo:
        raise ValueError("no owner/repo — the record must name the "
                         "GitHub repo before a pulse can be pulled")
    now = time.time() if now is None else now
    cache = _CACHE if cache is None else cache
    key = (owner.lower(), repo.lower())
    hit = cache.get(key)
    if hit and not refresh and (now - hit["at"]) < ttl:
        out = dict(hit["payload"])
        out["cached"] = True
        out["cache_age_s"] = int(now - hit["at"])
        return out
    token = github.current_token(doc)
    if not token:
        raise ValueError("no github token — Settings → GitHub: run "
                         "'Authorize GitHub' (OAuth) or paste one into "
                         "'Install token'")
    if get is None:
        get = _default_get(token)
    eps = _endpoints(owner, repo, now)
    pages = dict((name, get(url)) for name, url in eps.items())
    payload = aggregate(pages, now)
    payload["owner"] = owner
    payload["repo_name"] = repo
    payload["url"] = "https://github.com/%s/%s" % (owner, repo)
    payload["fetched_at"] = time.strftime(
        "%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
    payload["window_days"] = _WINDOW_DAYS
    payload["cached"] = False
    cache[key] = {"at": now, "payload": payload}
    return payload