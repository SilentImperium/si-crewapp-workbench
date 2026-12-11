"""Smoke test: token lifecycle management — Settings must NAME the stored
GitHub token's state (valid / expired / forbidden / unreachable) instead
of only reporting its presence (an expired token is still "present" and
used to hide behind "✓ token present" while every call 401-ed), record
install provenance (settings.github.token_meta: when, via which flow),
and offer paste-replacement through POST /github/token. Hermetic: the
unit checks inject a fake fetch into github.token_health; the route
checks monkeypatch github._health_fetch / github.token_health — no real
network, ever.

Run from repo root:  python tests/smoke_tokencard.py
"""
import json
import os
import sys
import tempfile

BACKEND = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "backend")
sys.path.insert(0, BACKEND)

# Radar-off home: Issue Radar absent, nothing else to disturb
CREW_HOME = tempfile.mkdtemp(prefix="siwb-tokcard-crew-")
os.environ["KIROCREW_HOME"] = CREW_HOME

import api       # noqa: E402
import github    # noqa: E402

DATA = tempfile.mkdtemp(prefix="siwb-tokcard-data-")
TOKEN_PATH = os.path.join(DATA, "github-token")

fails = []
checks = 0


def check(name, cond, detail=""):
    global checks
    checks += 1
    print(("PASS " if cond else "FAIL ") + name
          + ((" — " + detail) if detail and not cond else ""))
    if not cond:
        fails.append(name)


api.init(DATA)


def doc():
    return api._STORE.load()


def write_token(tok):
    with open(TOKEN_PATH, "w", encoding="utf-8") as f:
        f.write(tok)


def rm_token():
    if os.path.exists(TOKEN_PATH):
        os.remove(TOKEN_PATH)


def meta():
    return (doc().get("settings", {}).get("github", {}) or {}).get(
        "token_meta")


# --- a fake probe: (status, headers, body), never raises --------------------
def make_fetch(status, body=None, headers=None):
    # header names lowercased — the same normalization _health_fetch does
    hdrs = {k.lower(): v for k, v in (headers or {}).items()}

    def fetch(url, hdrs_in, timeout):
        return status, hdrs, body or {}
    return fetch


try:
    # --- 1. github.token_health: every state, via the injected fetch -------
    rm_token()
    hh = github.token_health(doc(), fetch=make_fetch(200))
    check("missing: no token file -> state missing, present False",
          hh["present"] is False and hh["state"] == "missing",
          json.dumps(hh))

    write_token("ghp_classic123")
    hh = github.token_health(doc(), fetch=make_fetch(
        200, {"login": "octo"}, {"X-OAuth-Scopes": "repo, read:org"}))
    check("valid: 200 -> valid, login + parsed scopes, type oauth",
          hh["state"] == "valid" and hh["login"] == "octo"
          and hh["scopes"] == ["repo", "read:org"]
          and hh["token_type"] == "oauth",
          json.dumps(hh))

    hh = github.token_health(doc(), fetch=make_fetch(
        401, {"message": "Bad credentials"}))
    check("expired: 401 -> expired, detail names the 401",
          hh["state"] == "expired" and "401" in hh["detail"],
          json.dumps(hh))

    hh = github.token_health(doc(), fetch=make_fetch(
        403, {"message": "Resource protected by organization."}))
    check("forbidden: 403 -> forbidden",
          hh["state"] == "forbidden", json.dumps(hh))

    hh = github.token_health(doc(),
                             fetch=lambda u, h, t: (None, {},
                                                    {"message": "dns down"}))
    check("unreachable: probe status None -> unreachable (fail-open state)",
          hh["state"] == "unreachable", json.dumps(hh))

    hh = github.token_health(doc(), fetch=make_fetch(
        500, {"message": "boom"}))
    check("error: any other status -> error, verbatim message",
          hh["state"] == "error" and "boom" in hh["detail"],
          json.dumps(hh))

    write_token("github_pat_fine456")
    hh = github.token_health(doc(), fetch=make_fetch(
        200, {"login": "octo"}, {}))
    check("fine-grained: github_pat_ prefix typed apart, no scope claim",
          hh["token_type"] == "fine-grained" and hh["scopes"] == []
          and hh["state"] == "valid",
          json.dumps(hh))

    # provenance passthrough: token_meta on the doc rides into the report
    def mut(d):
        d["settings"]["github"]["token_meta"] = {
            "installed_at": "2026-12-11T16:34:55Z", "source": "device-flow"}
    api._STORE.save(mut)
    hh = github.token_health(doc(), fetch=make_fetch(200, {"login": "octo"}))
    check("provenance: installed_at + source pass through",
          hh["installed_at"] == "2026-12-11T16:34:55Z"
          and hh["source"] == "device-flow",
          json.dumps(hh))

    # --- 2. the health route: 200 + the probe result, never a 5xx ----------
    real_health_fetch = github._health_fetch
    real_token_health = github.token_health
    try:
        github._health_fetch = make_fetch(
            200, {"login": "stormlrd"}, {"X-OAuth-Scopes": "repo"})
        rm_token()
        st, out = api.dispatch("GET", "/github/token/health")
        check("route: no token -> 200 state missing",
              st == 200 and out["state"] == "missing",
              "%s %s" % (st, json.dumps(out)))

        write_token("ghp_route")
        st, out = api.dispatch("GET", "/github/token/health")
        check("route: probe 200 -> 200 valid + login",
              st == 200 and out["state"] == "valid"
              and out["login"] == "stormlrd",
              "%s %s" % (st, json.dumps(out)))

        github._health_fetch = make_fetch(401, {"message": "Bad credentials"})
        st, out = api.dispatch("GET", "/github/token/health")
        check("route: probe 401 -> 200 expired (the card can render it)",
              st == 200 and out["state"] == "expired",
              "%s %s" % (st, json.dumps(out)))

        github.token_health = lambda d: (_ for _ in ()).throw(
            RuntimeError("boom"))
        st, out = api.dispatch("GET", "/github/token/health")
        check("route: probe exploding -> 200 state error, still renders",
              st == 200 and out["state"] == "error"
              and "boom" in out.get("detail", ""),
              "%s %s" % (st, json.dumps(out)))
        github.token_health = real_token_health
    finally:
        github._health_fetch = real_health_fetch
        github.token_health = real_token_health

    # --- 3. install routes stamp provenance; delete clears it --------------
    rm_token()

    def mut(d):
        d["settings"]["github"].pop("token_meta", None)
    api._STORE.save(mut)
    st, out = api.dispatch("POST", "/github/token", {"token": "ghp_pasted"})
    check("paste install: 200 + file written",
          st == 200 and os.path.exists(TOKEN_PATH)
          and open(TOKEN_PATH, encoding="utf-8").read() == "ghp_pasted",
          "%s %s" % (st, json.dumps(out)))
    m = meta()
    check("paste install: provenance stamped manual-paste",
          bool(m) and m.get("source") == "manual-paste"
          and bool(m.get("installed_at")),
          json.dumps(m))

    st, out = api.dispatch("GET", "/github/token")
    check("presence route: unchanged contract (present + bytes)",
          st == 200 and out["present"] is True and out["bytes"] > 0,
          "%s %s" % (st, json.dumps(out)))

    st, out = api.dispatch("DELETE", "/github/token")
    check("deauthorise: 200 removed + file gone",
          st == 200 and out.get("removed") is True
          and not os.path.exists(TOKEN_PATH),
          "%s %s" % (st, json.dumps(out)))
    check("deauthorise: provenance dies with the token",
          meta() is None, json.dumps(meta()))

    st, out = api.dispatch("DELETE", "/github/token")
    check("deauthorise with nothing: 404 (honest, not a fake success)",
          st == 404, "%s %s" % (st, json.dumps(out)))

    api._install_token({"access_token": "ghp_dev"})
    check("_install_token: default provenance device-flow",
          (meta() or {}).get("source") == "device-flow", json.dumps(meta()))
    api._install_token({"access_token": "ghp_web"}, "web-callback")
    check("_install_token: explicit provenance web-callback",
          (meta() or {}).get("source") == "web-callback", json.dumps(meta()))

    # --- 4. the empty-paste guard ------------------------------------------
    rm_token()  # the _install_token checks above left a file behind
    st, out = api.dispatch("POST", "/github/token", {"token": "   "})
    check("paste install: blank token -> 400, nothing written",
          st == 400 and not os.path.exists(TOKEN_PATH),
          "%s %s" % (st, json.dumps(out)))

finally:
    rm_token()

print()
print("%d/%d checks passed" % (checks - len(fails), checks))
if fails:
    print("FAILED: " + ", ".join(fails))
    sys.exit(1)
print("smoke_tokencard: ALL PASS")
