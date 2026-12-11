"""Smoke test: WS1 — the one-click Issue Radar registration (locked,
additive read-modify-write; refused when GitHub definitively says the
repo doesn't exist — the importer's real-repo rule, one-click edition),
read-only crew discovery, project intel, the project console route, and
the gas-town -> gas-city store migration.

Run from repo root:  python tests/smoke_radar_intel.py
"""
import json
import os
import shutil
import sys
import tempfile

BACKEND = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "backend")
sys.path.insert(0, BACKEND)

# Radar fixture home: every test writes its own config.json + lock there
CREW_HOME = tempfile.mkdtemp(prefix="siwb-radar-crew-")
os.environ["KIROCREW_HOME"] = CREW_HOME

import api          # noqa: E402
import github       # noqa: E402
import intel        # noqa: E402
import projects     # noqa: E402
import radar        # noqa: E402

DATA = tempfile.mkdtemp(prefix="siwb-radar-data-")
WORK = tempfile.mkdtemp(prefix="siwb-radar-work-")
RADAR_DATA = os.path.join(CREW_HOME, "apps", "issue-radar", "data")
os.makedirs(RADAR_DATA, exist_ok=True)
CFG = os.path.join(RADAR_DATA, "config.json")

fails = []
checks = 0
# hermetic: no network for the git-baseline live verify OR the register
# route's real-repo guard — a swappable reply, defaulting to "exists"
repo_state_reply = ["exists", "patched (test)"]
real_repo_state = github.github_repo_state
github.github_repo_state = lambda doc, o, n: tuple(repo_state_reply)


def check(name, cond, detail=""):
    global checks
    checks += 1
    print(("PASS " if cond else "FAIL ") + name
          + ((" — " + detail) if detail and not cond else ""))
    if not cond:
        fails.append(name)


def write_cfg(cfg):
    with open(CFG, "w", encoding="utf-8", newline="\n") as f:
        json.dump(cfg, f, indent=2)


def read_cfg_bytes():
    with open(CFG, "rb") as f:
        return f.read()


def mkdir(name):
    p = os.path.join(WORK, name)
    os.makedirs(p, exist_ok=True)
    return p


OTHER_ROW = {"owner": "other", "repo": "keep", "provider": "github",
             "host": "github.com", "enabled": True, "permissions": None}
OTHER_ROW_2 = {"owner": "acme", "repo": "sibling", "provider": "github",
               "host": "github.com", "enabled": False, "permissions": None}

try:
    api.init(DATA)

    p_dir = mkdir("radarproj")
    with open(os.path.join(p_dir, "main.py"), "w", encoding="utf-8") as f:
        f.write("print('hi')\n")

    # --- 1. register: additive RMW — other rows + other keys untouched -----
    write_cfg({"theme": "dark", "repos": [OTHER_ROW]})
    st, proj = api.dispatch("POST", "/projects", {
        "name": "Radar Proj", "path": p_dir,
        "owner": "acme", "repo": "widget"})
    check("project created", st == 201, str(proj)[:200])
    st, out = api.dispatch("POST", "/projects/radar-proj/radar/register")
    check("register: 200 + appended",
          st == 200 and out.get("action") == "appended"
          and out.get("verified") is True, str(out)[:200])
    cfg = json.loads(read_cfg_bytes().decode("utf-8"))
    rows = cfg.get("repos") or []
    check("register: other row untouched",
          cfg.get("theme") == "dark" and len(rows) == 2
          and rows[0] == OTHER_ROW, str(cfg)[:300])
    mine = rows[1]
    check("register: row shape is Issue Radar's exact shape",
          set(mine) == {"owner", "repo", "provider", "host", "enabled",
                        "permissions"}
          and mine["owner"] == "acme" and mine["repo"] == "widget"
          and mine["provider"] == "github" and mine["host"] == "github.com"
          and mine["enabled"] is True, str(mine))
    st, proj = api.dispatch("GET", "/projects/radar-proj")
    check("register: project record flagged",
          st == 200 and proj["radar"]["registered"] is True, str(proj)[:200])
    # register ALSO stands up ONE crew for the repo — the thing that makes
    # Issue Radar pick up issues. A seeded pool name (varies per repo so a
    # bulk import never names them all alike), c_<8hex> id.
    crew = out.get("crew") or {}
    check("register: stands up a crew (seeded pool name, c_<8hex> id)",
          crew.get("ok") is True and crew.get("action") == "created"
          and crew.get("name") in radar._CREW_NAME_POOL
          and bool(radar.CREW_ID_RE.match(crew.get("id") or "")),
          str(crew)[:200])
    crew_file = os.path.join(RADAR_DATA, "repos", "acme", "widget",
                             "crews", (crew.get("id") or "") + ".json")
    rec = None
    if os.path.isfile(crew_file):
        with open(crew_file, "r", encoding="utf-8") as f:
            rec = json.load(f)
    check("register: crew record is Issue Radar's schema-1 shape",
          isinstance(rec, dict) and rec.get("schema") == 1
          and rec.get("id") == crew.get("id")
          and rec.get("name") == crew.get("name")
          and rec.get("slot_key") == "crew-" + (crew.get("id") or "")
          and rec.get("agent") == "kirocrew" and rec.get("enabled") is True
          and rec.get("retired_at") is None
          and str(rec.get("created_at", "")).endswith("Z"), str(rec)[:200])
    st, proj = api.dispatch("GET", "/projects/radar-proj")
    check("register: store radar.crew records the crew name",
          st == 200 and proj["radar"]["crew"] == crew.get("name"),
          str(proj)[:200])

    # --- 2. idempotent: second register changes nothing ---------------------
    before = read_cfg_bytes()
    st, out = api.dispatch("POST", "/projects/radar-proj/radar/register")
    check("register: idempotent (already-connected)",
          st == 200 and out.get("action") == "already-connected"
          and read_cfg_bytes() == before, str(out)[:200])
    check("register: idempotent reuses the crew (no second record)",
          (out.get("crew") or {}).get("action") == "already"
          and len(radar.list_crews("acme", "widget")) == 1,
          str(out.get("crew"))[:200])

    # --- 3. re-enable a disabled row (that row only) -------------------------
    write_cfg({"repos": [OTHER_ROW, OTHER_ROW_2]})
    # module-level: the re-enable case needs no project record
    doc = api._STORE.load()
    out = radar.register(doc, "acme", "sibling")
    check("register: disabled row re-enabled",
          out.get("action") == "re-enabled", str(out)[:200])
    cfg = json.loads(read_cfg_bytes().decode("utf-8"))
    check("register: re-enable touched only that row",
          cfg["repos"][0] == OTHER_ROW
          and cfg["repos"][1]["enabled"] is True
          and {k: v for k, v in cfg["repos"][1].items() if k != "enabled"}
          == {k: v for k, v in OTHER_ROW_2.items() if k != "enabled"},
          str(cfg)[:300])

    # --- 4. refusals ----------------------------------------------------------
    with open(CFG, "w", encoding="utf-8") as f:
        f.write("{not json at all")
    st, body = api.dispatch("POST", "/projects/radar-proj/radar/register")
    check("register: unparsable config -> 400 refusal",
          st == 400 and "can't be parsed" in body.get("error", ""),
          str(body)[:200])
    st, body = api.dispatch("POST", "/projects/no-such-proj/radar/register")
    check("register: unknown project -> 404", st == 404)
    # owner/repo missing refusal (module-level; the record above has them)
    write_cfg({"repos": []})
    doc = api._STORE.load()
    try:
        radar.register(doc, "", "")
        check("register: missing owner/repo -> ValueError", False)
    except ValueError as e:
        check("register: missing owner/repo -> ValueError",
              "owner and repo are required" in str(e), str(e))

    # --- 4b. the route's real-repo guard (the importer's honesty rule,
    # one-click edition): Issue Radar only watches a REAL repo — a
    # definitive GitHub 404 refuses; "unknown" (no token / API down) is
    # not a refusal ----------------------------------------------------------------
    write_cfg({"repos": []})
    g_dir = mkdir("ghostproj")
    st, gproj = api.dispatch("POST", "/projects", {
        "name": "Ghost Proj", "path": g_dir,
        "owner": "acme", "repo": "ghost"})
    check("guard: project created", st == 201, str(gproj)[:200])
    repo_state_reply[:] = ["missing", "github says 404"]
    st, body = api.dispatch("POST", "/projects/ghost-proj/radar/register")
    check("guard: definitive 404 -> 400 refusal, names the way out",
          st == 400 and "does not exist on GitHub" in body.get("error", "")
          and "Fix GitHub Setup" in body.get("error", ""), str(body)[:200])
    cfg = json.loads(read_cfg_bytes().decode("utf-8"))
    check("guard: refusal wrote nothing (no row, no crew)",
          cfg.get("repos") == [] and not radar.list_crews("acme", "ghost"),
          str(cfg)[:200])
    repo_state_reply[:] = ["unknown", "no github token (test)"]
    st, out = api.dispatch("POST", "/projects/ghost-proj/radar/register")
    check("guard: unknown (no token / API down) is not a refusal — proceeds",
          st == 200 and out.get("action") == "appended", str(out)[:200])
    repo_state_reply[:] = ["exists", "patched (test)"]

    # --- 5. lock contention: a held lock is waited out, then an honest error --
    write_cfg({"repos": []})
    lock_path = os.path.join(RADAR_DATA, "config.json.lock")
    holder = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            import msvcrt
            msvcrt.locking(holder, msvcrt.LK_NBLCK, 1)
        except ImportError:
            import fcntl
            fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        held = True
    except OSError:
        held = False   # something already holds it — even better for this test
    if held:
        doc = api._STORE.load()
        try:
            radar.register(doc, "acme", "widget", lock_timeout=0.4)
            check("register: held lock -> LockTimeout", False,
                  "register succeeded while the lock was held")
        except ValueError as e:
            check("register: held lock -> LockTimeout",
                  "config lock" in str(e), str(e))
        try:
            import msvcrt
            msvcrt.locking(holder, msvcrt.LK_UNLCK, 1)
        except (ImportError, OSError):
            pass
    os.close(holder)

    # --- 6. read-only crew discovery ------------------------------------------
    crews = os.path.join(RADAR_DATA, "repos", "acme", "widget", "crews")
    shutil.rmtree(crews, ignore_errors=True)  # start clean: register made one
    os.makedirs(crews, exist_ok=True)
    with open(os.path.join(crews, "c_00000001.json"), "w",
              encoding="utf-8") as f:
        json.dump({"id": "c_00000001", "name": "Ops Crew",
                   "agent": "kirocrew", "model": "m1", "enabled": True,
                   "max_open": 3}, f)
    with open(os.path.join(crews, "c_ZZZZ.json"), "w", encoding="utf-8") as f:
        json.dump({"id": "c_ZZZZ", "name": "Bad Shape"}, f)
    with open(os.path.join(crews, "notes.json"), "w", encoding="utf-8") as f:
        json.dump({"note": "not a crew"}, f)
    found = radar.list_crews("acme", "widget")
    check("crews: only well-shaped crew records",
          len(found) == 1 and found[0]["id"] == "c_00000001"
          and found[0]["name"] == "Ops Crew", str(found))
    check("crews: absent app -> []", radar.list_crews("nobody", "nothing")
          == [] and radar.list_crews("", "") == [])

    # --- 6b. crew provisioning: ensure_crew / create_crew ---------------------
    # a separate repo so pool/name state is clean and independent of section 1
    c1 = radar.create_crew("acme", "crewproj", None)
    check("create_crew: ok + c_<8hex> id + a pool name",
          c1.get("ok") is True and c1.get("verified") is True
          and bool(radar.CREW_ID_RE.match(c1.get("id") or ""))
          and c1.get("name") in radar._CREW_NAME_POOL, str(c1)[:200])
    found = radar.list_crews("acme", "crewproj")
    check("create_crew: record readable by list_crews",
          len(found) == 1 and found[0]["id"] == c1["id"]
          and found[0]["name"] == c1["name"], str(found))
    # ensure_crew is idempotent: no preferred name -> reuse the first crew
    c2 = radar.ensure_crew("acme", "crewproj", "")
    check("ensure_crew: reuses the existing crew (no new record)",
          c2.get("action") == "already" and c2.get("id") == c1["id"]
          and len(radar.list_crews("acme", "crewproj")) == 1, str(c2)[:200])
    # a preferred name that matches an existing crew -> reuse it
    c3 = radar.ensure_crew("acme", "crewproj", c1["name"])
    check("ensure_crew: preferred name matches -> already",
          c3.get("action") == "already" and c3.get("id") == c1["id"],
          str(c3)[:200])
    # a fresh preferred name -> create that named crew
    c4 = radar.ensure_crew("acme", "crewproj", "Nebula")
    check("ensure_crew: fresh preferred name -> created with that name",
          c4.get("action") == "created" and c4.get("name") == "Nebula"
          and len(radar.list_crews("acme", "crewproj")) == 2, str(c4)[:200])
    # name uniqueness (Issue Radar's taken_names rule): a taken name refuses
    try:
        radar.create_crew("acme", "crewproj", "Nebula")
        check("create_crew: taken name -> ValueError", False)
    except ValueError as e:
        check("create_crew: taken name -> ValueError",
              "already exists" in str(e), str(e))
    # missing owner/repo refuses honestly
    try:
        radar.ensure_crew("", "")
        check("ensure_crew: missing owner/repo -> ValueError", False)
    except ValueError as e:
        check("ensure_crew: missing owner/repo -> ValueError",
              "owner and repo are required" in str(e), str(e))
    # seeded rotation: crew names VARY per repo (a bulk import must not
    # name every crew alike) and stay deterministic per slug — the same
    # slug always rotates the same way, and a taken name falls through to
    # the next pool name
    n_a = radar._pick_crew_name(set(), seed="acme/vary-one")
    n_b = radar._pick_crew_name(set(), seed="acme/vary-two")
    check("crew name: seeded rotation varies across repos",
          n_a in radar._CREW_NAME_POOL and n_b in radar._CREW_NAME_POOL
          and n_a != n_b, "%s vs %s" % (n_a, n_b))
    nxt = radar._CREW_NAME_POOL[
        (radar._CREW_NAME_POOL.index(n_a) + 1) % len(radar._CREW_NAME_POOL)]
    check("crew name: seeded rotation is deterministic and skips taken",
          radar._pick_crew_name(set(), seed="acme/vary-one") == n_a
          and radar._pick_crew_name({n_a}, seed="acme/vary-one") == nxt,
          "%s then %s" % (n_a, nxt))

    # --- 6c. retirement fidelity: retired crews leave the live list -----------
    # Radar's retire route keeps the record (DELETE /crew retires; the record
    # survives) but its crew view lists non-retired crews only — mirror that.
    def retire(crew_id):
        path = os.path.join(RADAR_DATA, "repos", "acme", "crewproj",
                            "crews", crew_id + ".json")
        with open(path, "r", encoding="utf-8") as f:
            rec = json.load(f)
        rec["enabled"] = False
        rec["retired_at"] = "2026-12-08T08:18:51.139332Z"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(rec, f, indent=2)

    retire(c1["id"])
    check("retired: list_crews hides retired records by default",
          len(radar.list_crews("acme", "crewproj")) == 1,
          str(radar.list_crews("acme", "crewproj")))
    check("retired: include_retired=True shows it; count is honest",
          len(radar.list_crews("acme", "crewproj", include_retired=True)) == 2
          and radar.retired_crew_count("acme", "crewproj") == 1)
    # a live crew still present -> ensure_crew reuses it, never the retired one
    c5 = radar.ensure_crew("acme", "crewproj", "")
    check("retired: ensure_crew reuses the live crew, not the retired",
          c5.get("action") == "already" and c5.get("id") != c1["id"],
          str(c5)[:200])
    # a preferred name held only by a RETIRED crew -> the one-click still
    # stands a crew up: the name is still taken (Radar's taken_names rule
    # includes retired crews), so it falls back to the next unused pool name
    c5b = radar.ensure_crew("acme", "crewproj", c1["name"])
    check("retired: preferred held by retired crew -> fresh pool name",
          c5b.get("action") == "created" and c5b.get("name") != c1["name"]
          and c5b.get("name") in radar._CREW_NAME_POOL
          and c5b.get("id") not in (c1["id"], c4["id"]), str(c5b)[:200])
    # retire everything -> a re-run stands a FRESH one up (the exact user
    # case: retire all, re-run, expect a working crew again)
    retire(c5b["id"])
    retire(c4["id"])
    check("retired: all retired -> live list empty, count 3",
          radar.list_crews("acme", "crewproj") == []
          and radar.retired_crew_count("acme", "crewproj") == 3)
    c6 = radar.ensure_crew("acme", "crewproj", "")
    check("retired: re-run after retiring all creates a fresh crew",
          c6.get("action") == "created" and c6.get("id") not in
          (c1["id"], c4["id"], c5b["id"]) and c6.get("name") not in
          (c1["name"], c4["name"], c5b["name"]) and
          c6.get("name") in radar._CREW_NAME_POOL, str(c6)[:200])

    # --- 7. console route: one fetch, everything on the page ------------------
    # re-establish the connected row (sections 3-5 rewrote the config)
    write_cfg({"repos": [{"owner": "acme", "repo": "widget",
                          "provider": "github", "host": "github.com",
                          "enabled": True, "permissions": None}]})
    st, cons = api.dispatch("GET", "/projects/radar-proj/console")
    check("console: 200 + all sections",
          st == 200 and all(k in cons for k in
                            ("project", "state", "detect", "intel",
                             "radar", "provision")), str(cons)[:200])
    check("console: radar section live",
          cons["radar"]["connected"] is True
          and cons["radar"]["entry"] is not None
          and len(cons["radar"]["crews"]) == 1, str(cons["radar"])[:200])
    check("console: intel scanned the folder",
          cons["intel"]["exists"] is True
          and any(t["name"] == "main.py" for t in cons["intel"]["top"]),
          str(cons["intel"])[:200])
    check("console: detect + provision sections",
          cons["detect"]["is_git"] is False
          and cons["provision"]["status"] == "unprovisioned",
          str(cons)[:200])
    st, _ = api.dispatch("GET", "/projects/no-such/console")
    check("console: unknown project -> 404", st == 404)

    # --- 8. intel: ecosystem detection + honest misses ------------------------
    p_intel = mkdir("intelproj")
    os.makedirs(os.path.join(p_intel, ".aidlc"), exist_ok=True)
    with open(os.path.join(p_intel, ".aidlc", "onboarding.md"), "w",
              encoding="utf-8") as f:
        f.write("# aidlc\n")
    with open(os.path.join(p_intel, "aidlc.settings.json"), "w",
              encoding="utf-8") as f:
        f.write("{}\n")
    os.makedirs(os.path.join(p_intel, ".beads"), exist_ok=True)
    with open(os.path.join(p_intel, "beads.jsonl"), "w",
              encoding="utf-8") as f:
        f.write("{}\n")
    for i in range(3):
        with open(os.path.join(p_intel, "mod%d.py" % i), "w",
                  encoding="utf-8") as f:
            f.write("x = %d\n" % i)
    with open(os.path.join(p_intel, "README.md"), "w",
              encoding="utf-8") as f:
        f.write("# readme\n")
    scan = intel.scan(p_intel)
    eco = scan.get("ecosystems") or {}
    check("intel: aidlc detected via markers",
          eco.get("aidlc", {}).get("detected") is True
          and ".aidlc" in eco["aidlc"]["markers"], str(eco.get("aidlc")))
    check("intel: beads detected via markers",
          eco.get("beads", {}).get("detected") is True
          and ".beads" in eco["beads"]["markers"], str(eco.get("beads")))
    check("intel: extension census",
          scan.get("extensions", {}).get("py") == 3, str(scan.get("extensions")))
    miss = intel.scan(os.path.join(WORK, "no-such-dir"))
    check("intel: missing folder -> honest miss",
          miss.get("exists") is False and "not a directory" in
          miss.get("error", ""), str(miss))
    none = intel.scan("")
    check("intel: no folder set -> honest miss",
          none.get("exists") is False and "no project folder set"
          in none.get("error", ""), str(none))

    # --- 9. gas-city store migration (runs last: re-inits the store) ----------
    DATA2 = tempfile.mkdtemp(prefix="siwb-radar-data2-")
    old_store = {
        "version": 1,
        "settings": {"github": {"client_id": "", "scope": "repo",
                                "token_file": "github-token",
                                "default_owner": ""},
                     "oauth": {"port": 8742}},
        "projects": {"old-proj": {
            "id": "old-proj", "name": "Old Proj", "type": "code-repo",
            "path": "", "repo": {"owner": "acme", "repo": "old",
                                 "baseline": "main"},
            "radar": {"crew": "", "registered": False}, "pinned": False,
            "loadout": {"ref": "core"}, "harnesses": ["universal"],
            "provisioning": {"approach": "gas-town"},
            "steps": [
                {"id": "git-baseline", "name": "git clone with a GitHub "
                 "origin remote", "enabled": True, "status": "needs-run",
                 "last_run": None, "note": None},
                {"id": "radar-onboard", "name": "stale radar name",
                 "enabled": True, "status": "needs-run", "last_run": None,
                 "note": None},
                {"id": "provisioning", "name": "provisioning approach "
                 "(config-emit / aidlc / gas-town)", "enabled": True,
                 "status": "needs-run", "last_run": None, "note": None},
            ],
            "created": "2020-01-01T00:00:00Z", "updated": "2020-01-01T00:00:00Z"}},
        "workflow_runs": {}, "library": {"items": {}, "loadouts": {}},
        "harnesses": {}, "chat": {"messages": []}, "oauth": {},
    }
    with open(os.path.join(DATA2, "store.json"), "w", encoding="utf-8") as f:
        json.dump(old_store, f)
    api.init(DATA2)
    st, projs = api.dispatch("GET", "/projects")
    old = (projs or [{}])[0]
    check("migration: gas-town -> gas-city on existing store",
          st == 200 and old["provisioning"]["approach"] == "gas-city",
          str(old.get("provisioning")))
    names = {s["id"]: s["name"] for s in old.get("steps", [])}
    check("migration: stale provisioning step stripped, radar name refreshed",
          "provisioning" not in names
          and names.get("radar-onboard") != "stale radar name",
          str(names))
    shutil.rmtree(DATA2, ignore_errors=True)

finally:
    github.github_repo_state = real_repo_state
    shutil.rmtree(DATA, ignore_errors=True)
    shutil.rmtree(WORK, ignore_errors=True)
    shutil.rmtree(CREW_HOME, ignore_errors=True)

if fails:
    print("\nFAIL (%d of %d): %s" % (len(fails), checks, ", ".join(fails)))
    sys.exit(1)
print("\nALL PASS (%d checks)" % checks)