"""Smoke test: WS-D UI contract — every route the reframed UI calls, in
the exact shapes it reads (create-form provisioning picker, config
sub-tab loadout/harness/provisioning saves, live provision detail,
registry-driven harness chips, Settings harness manager CRUD).

Run from repo root:  python tests/smoke_uicontract.py
"""
import json
import os
import shutil
import sys
import tempfile

BACKEND = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "backend")
sys.path.insert(0, BACKEND)

# Radar-off home: Issue Radar absent (gas-city stays offered)
CREW_HOME = tempfile.mkdtemp(prefix="siwb-ui-crew-")
os.environ["KIROCREW_HOME"] = CREW_HOME

import api  # noqa: E402

DATA = tempfile.mkdtemp(prefix="siwb-ui-data-")
WORK = tempfile.mkdtemp(prefix="siwb-ui-work-")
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

# --- create form: the approach picker rides the POST /projects body ---------
proj_dir = os.path.join(WORK, "demo")
os.makedirs(proj_dir)
st, p = call("POST", "/projects", {
    "name": "Demo", "path": proj_dir,
    "provisioning": {"approach": "aidlc",
                     "source": {"kind": "path", "path": proj_dir}},
})
check("create with aidlc provisioning: 201", st == 201,
      "%s %s" % (st, json.dumps(p)[:120]))
check("create: approach persisted",
      (p.get("provisioning") or {}).get("approach") == "aidlc")
check("create: source persisted",
      ((p.get("provisioning") or {}).get("source") or {}).get("kind") == "path")

st, p2 = call("POST", "/projects", {"name": "Plain"})
check("create without provisioning: 201", st == 201, str(st))
check("create: provisioning null by default", p2.get("provisioning") is None)

# --- config card: loadout list + assign -------------------------------------
st, los = call("GET", "/loadouts")
check("loadouts list: 200 array", st == 200 and isinstance(los, list), str(st))
check("loadouts list: core seeded",
      isinstance(los, list) and any(lo.get("id") == "core" for lo in los))
check("loadout records carry id + name (select labels)",
      isinstance(los, list) and all("id" in lo and "name" in lo for lo in los))

st, _ = call("POST", "/loadouts/core/assign", {"project": p["id"]})
check("assign core loadout: 200", st == 200, str(st))
st, bad_lo = call("POST", "/loadouts/nope/assign", {"project": p["id"]})
check("assign unknown loadout: 404", st == 404, str(st))

# --- config card: harness selection rides /update ----------------------------
st, upd = call("POST", "/projects/%s/update" % p["id"],
               {"harnesses": ["kiro", "universal"]})
check("update harnesses: 200", st == 200, str(st))
check("harnesses persisted in order",
      st == 200 and upd.get("harnesses") == ["kiro", "universal"])
st, upd2 = call("POST", "/projects/%s/update" % p["id"], {"harnesses": []})
check("empty harness selection falls back to universal",
      st == 200 and upd2.get("harnesses") == ["universal"], str(st))
st, bad = call("POST", "/projects/%s/update" % p["id"],
               {"harnesses": ["no-such-harness"]})
check("unknown harness id rejected (400)", st == 400, str(st))

# --- provisioning card: change approach, then un-provision -------------------
st, upd3 = call("POST", "/projects/%s/update" % p["id"],
                {"provisioning": {"approach": "config-emit"}})
check("switch approach to config-emit: 200",
      st == 200 and (upd3.get("provisioning") or {}).get("approach")
      == "config-emit")
st, upd4 = call("POST", "/projects/%s/update" % p["id"],
                {"provisioning": None})
check("provisioning null un-provisions",
      st == 200 and upd4.get("provisioning") is None, str(st))
st, bad2 = call("POST", "/projects/%s/update" % p["id"],
                {"provisioning": {"approach": "teleport"}})
check("unknown approach rejected (400)", st == 400, str(st))

# --- live status route (the card reads it on every view) ----------------------
st, d = call("GET", "/projects/%s/provision" % p["id"])
check("provision detail: 200", st == 200, str(st))
check("provision detail: unprovisioned shape",
      st == 200 and d.get("approach") is None
      and d.get("status") == "unprovisioned" and d.get("note"))
st, d404 = call("GET", "/projects/nope/provision")
check("provision detail: 404 on unknown project", st == 404, str(st))

# run provisioning (config-emit) via its dedicated route — provisioning is
# NOT a setup step anymore — then re-read the detail
st, _ = call("POST", "/projects/%s/update" % p["id"],
             {"provisioning": {"approach": "config-emit"}})
st, out = call("POST", "/projects/%s/provision/run" % p["id"])
check("provision/run: 200", st == 200, "%s %s" % (st, json.dumps(out)[:120]))
check("run result carries status + note",
      isinstance(out, dict) and "status" in out and "note" in out,
      json.dumps(out)[:160])
st, d2 = call("GET", "/projects/%s/provision" % p["id"])
check("provision detail: config-emit after run",
      st == 200 and d2.get("approach") == "config-emit"
      and d2.get("status") in ("done", "needs-run", "failed"),
      json.dumps(d2)[:160])

# --- generate tab: registry-driven chips --------------------------------------
st, specs = call("GET", "/harnesses")
check("harness registry: 200 array", st == 200 and isinstance(specs, list),
      str(st))
ids = [s.get("id") for s in (specs if isinstance(specs, list) else [])]
for need in ("universal", "kiro", "claude-code", "opencode", "codex",
             "roo", "cursor", "gemini-cli", "cline"):
    check("registry has builtin %s" % need, need in ids)
check("registry entries carry name + kind + capabilities",
      all(s.get("name") and s.get("kind") and s.get("capabilities")
          for s in specs) if isinstance(specs, list) else False)

# --- Settings harness manager: CRUD -------------------------------------------
st, rec = call("POST", "/harnesses", {"name": "Demo Tool"})
check("add custom harness: 201", st == 201,
      "%s %s" % (st, json.dumps(rec)[:120]))
check("custom harness id derived from name", rec.get("id") == "demo-tool")
st, specs2 = call("GET", "/harnesses")
check("registry now lists the custom harness",
      isinstance(specs2, list)
      and any(s.get("id") == "demo-tool" and s.get("kind") == "custom"
              for s in specs2))
st, ed = call("POST", "/harnesses/demo-tool", {"rules_file": "DEMO.md"})
check("edit custom harness: 200",
      st == 200 and ed.get("rules_file") == "DEMO.md", str(st))
st, dup = call("POST", "/harnesses", {"name": "Demo Tool"})
check("duplicate id rejected (400)", st == 400, str(st))
st, shadow = call("POST", "/harnesses", {"name": "Kiro", "id": "kiro"})
check("built-in id unshadowable (400)", st == 400, str(st))
st, _ = call("DELETE", "/harnesses/demo-tool")
check("delete custom harness: 200", st == 200, str(st))
st, specs3 = call("GET", "/harnesses")
check("custom harness gone from registry",
      isinstance(specs3, list)
      and not any(s.get("id") == "demo-tool" for s in specs3))
st, builtin_edit = call("POST", "/harnesses/kiro", {"name": "x"})
check("built-in not editable (400)", st == 400, str(st))
st, builtin_del = call("DELETE", "/harnesses/kiro")
check("built-in not deletable (400)", st == 400, str(st))

# --- cleanup --------------------------------------------------------------------
shutil.rmtree(CREW_HOME, ignore_errors=True)
shutil.rmtree(DATA, ignore_errors=True)
shutil.rmtree(WORK, ignore_errors=True)

print()
if fails:
    print("FAILED: %d/%d checks — %s" % (len(fails), checks, ", ".join(fails)))
    sys.exit(1)
print("ALL PASS (%d checks)" % checks)
