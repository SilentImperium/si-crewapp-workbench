"""Smoke test: WS-E agent surfaces — the MCP tool table (hand-rolled
JSON-RPC 2.0) and the foreman's _execute route mapping, both driving the
same api.dispatch the UI/forms use. Locks the harness.* / provision.* /
projects.update / projects.remove / projects.deregister / projects.console /
radar.register tools and their argument contracts.

Run from repo root:  python tests/smoke_mcpforeman.py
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
CREW_HOME = tempfile.mkdtemp(prefix="siwb-mcp-crew-")
os.environ["KIROCREW_HOME"] = CREW_HOME

import api      # noqa: E402
import foreman  # noqa: E402
import github   # noqa: E402
import mcp      # noqa: E402
import radar    # noqa: E402

DATA = tempfile.mkdtemp(prefix="siwb-mcp-data-")
WORK = tempfile.mkdtemp(prefix="siwb-mcp-work-")
fails = []
checks = 0
# hermetic: no network for the register route's real-repo guard (the
# route refuses only a DEFINITIVE GitHub 404; "exists" is the happy
# default every registration test below assumes)
github.github_repo_state = lambda doc, o, n: ("exists", "patched (test)")


def check(name, cond, detail=""):
    global checks
    checks += 1
    print(("PASS " if cond else "FAIL ") + name
          + ((" — " + detail) if detail and not cond else ""))
    if not cond:
        fails.append(name)


api.init(DATA)

# --- a project to drive -------------------------------------------------------
proj_dir = os.path.join(WORK, "demo")
os.makedirs(proj_dir)
st, proj = api.dispatch("POST", "/projects", {"name": "Demo", "path": proj_dir})
check("project created", st == 201, str(st))
pid = proj["id"]


def rpc(method, params=None):
    """One MCP JSON-RPC message through mcp.handle."""
    msg = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        msg["params"] = params
    return mcp.handle(msg)


def call(name, args):
    """tools/call → (isError, parsed payload)."""
    res = rpc("tools/call", {"name": name, "arguments": args})
    payload = json.loads(res["result"]["content"][0]["text"])
    return res["result"]["isError"], payload


# --- MCP: handshake + tool listing ---------------------------------------------
res = rpc("initialize")
check("initialize: server info",
      res.get("result", {}).get("serverInfo", {}).get("name") == "si-workbench",
      json.dumps(res)[:120])

res = rpc("tools/list")
names = [t["name"] for t in res["result"]["tools"]]
for need in ("projects.update", "projects.remove", "projects.deregister",
             "harness.list",
             "harness.get", "harness.add", "harness.update",
             "harness.delete", "provision.status", "provision.run"):
    check("tools/list has %s" % need, need in names)
check("every tool has a real description",
      all(t["description"] and not t["description"].startswith("si-workbench tool:")
          for t in res["result"]["tools"]
          if t["name"] in ("projects.update", "harness.list",
                           "provision.status")))

# --- MCP: harness registry CRUD --------------------------------------------------
err, payload = call("harness.list", {})
check("harness.list: ok", not err, json.dumps(payload)[:120])
ids = [s.get("id") for s in payload] if not err else []
check("harness.list: built-ins present",
      all(h in ids for h in ("universal", "kiro", "claude-code", "opencode",
                             "codex", "roo", "cursor", "gemini-cli",
                             "cline")))

err, payload = call("harness.add", {"name": "Mcp Tool"})
check("harness.add: ok, id derived", not err and payload.get("id") == "mcp-tool",
      json.dumps(payload)[:120])
err, payload = call("harness.list", {})
check("harness.list shows the custom harness",
      not err and any(s.get("id") == "mcp-tool" and s.get("kind") == "custom"
                      for s in payload))
err, payload = call("harness.get", {"id": "mcp-tool"})
check("harness.get: ok", not err and payload.get("id") == "mcp-tool",
      json.dumps(payload)[:120])
err, payload = call("harness.update", {"id": "mcp-tool", "rules_file": "MCP.md"})
check("harness.update: ok (routing id stripped from body)",
      not err and payload.get("rules_file") == "MCP.md",
      json.dumps(payload)[:160])
err, payload = call("harness.delete", {"id": "mcp-tool"})
check("harness.delete: ok", not err and payload.get("deleted") == "mcp-tool",
      json.dumps(payload)[:120])
err, payload = call("harness.get", {"id": "mcp-tool"})
check("harness.get after delete: isError (404)", err)

# built-in guard through the MCP surface
err, payload = call("harness.add", {"name": "Kiro", "id": "kiro"})
check("harness.add shadowing built-in: isError", err)
err, payload = call("harness.update", {"id": "kiro", "name": "x"})
check("harness.update built-in: isError (400)", err)
err, payload = call("harness.delete", {"id": "kiro"})
check("harness.delete built-in: isError (400)", err)

# --- MCP: bad arguments are tool errors, never a crash ----------------------------
err, payload = call("harness.get", {})
check("harness.get without id: isError, no crash", err
      and "bad arguments" in payload.get("error", ""),
      json.dumps(payload)[:120])
err, payload = call("no.such.tool", {})
check("unknown tool: isError", err and "unknown tool" in payload.get("error", ""))

# --- MCP: projects.update / provision.status ---------------------------------------
err, payload = call("projects.update",
                    {"id": pid, "harnesses": ["kiro", "universal"]})
check("projects.update harnesses: ok (id stripped)",
      not err and payload.get("harnesses") == ["kiro", "universal"],
      json.dumps(payload)[:160])
err, payload = call("projects.update",
                    {"id": pid, "provisioning": {"approach": "config-emit"}})
check("projects.update provisioning: ok",
      not err and (payload.get("provisioning") or {}).get("approach")
      == "config-emit", json.dumps(payload)[:160])
err, payload = call("provision.status", {"id": pid})
check("provision.status: ok", not err
      and payload.get("approach") == "config-emit"
      and payload.get("status") in ("done", "needs-run", "failed"),
      json.dumps(payload)[:200])
err, payload = call("projects.update", {"id": pid, "provisioning": None})
check("projects.update provisioning null: un-provisions",
      not err and payload.get("provisioning") is None,
      json.dumps(payload)[:160])
err, payload = call("provision.status", {"id": pid})
check("provision.status after un-provision: unprovisioned",
      not err and payload.get("status") == "unprovisioned",
      json.dumps(payload)[:160])
err, payload = call("provision.run", {"id": pid})
check("provision.run unconfigured: honest needs-run",
      not err and payload.get("status") == "needs-run"
      and "no provisioning configured" in (payload.get("note") or ""),
      json.dumps(payload)[:200])
err, payload = call("provision.run", {})
check("provision.run without id: bad arguments, no crash", err
      and "bad arguments" in payload.get("error", ""),
      json.dumps(payload)[:120])

# --- MCP: projects.remove (throwaway project) ---------------------------------------
st, throw = api.dispatch("POST", "/projects", {"name": "Throwaway"})
err, payload = call("projects.remove", {"id": throw["id"]})
check("projects.remove: ok", not err, json.dumps(payload)[:160])
st, _ = api.dispatch("GET", "/projects/" + throw["id"])
check("removed project is gone (404)", st == 404, str(st))

# --- MCP: projects.deregister — the polite exit (registry + radar + crews) --------
st, throw2 = api.dispatch("POST", "/projects",
                          {"name": "Throwaway 2", "owner": "acme",
                           "repo": "throwaway2"})
check("deregister fixture created", st == 201, str(st))
err, payload = call("radar.register", {"id": throw2["id"]})
check("deregister fixture: registered in Issue Radar",
      not err and payload.get("ok") and payload.get("verified") is True,
      json.dumps(payload)[:160])
err, payload = call("projects.deregister", {"id": throw2["id"]})
check("projects.deregister: ok + radar row removed",
      not err and (payload.get("radar") or {}).get("action") == "removed",
      json.dumps(payload)[:200])
check("deregister: crews retired, records kept on disk",
      not err and radar.retired_crew_count("acme", "throwaway2") >= 1
      and not radar.list_crews("acme", "throwaway2"),
      json.dumps(payload)[:200])
check("deregister: repo row gone from Issue Radar",
      not any(r.get("owner") == "acme" and r.get("repo") == "throwaway2"
              for r in radar.connected_rows()))
st, _ = api.dispatch("GET", "/projects/" + throw2["id"])
check("deregistered project is gone (404)", st == 404, str(st))
err, payload = call("projects.deregister", {"id": "no-such-project"})
check("projects.deregister unknown project: isError (404)", err)

# --- MCP: projects.console + radar.register (WS3 revamp parity) -------------------
st, _ = api.dispatch("POST", "/projects/%s/update" % pid,
                     {"owner": "acme", "repo": "demo"})
check("console fixture: owner/repo set", st == 200, str(st))
err, payload = call("projects.console", {"id": pid})
check("projects.console: ok with every console section",
      not err and all(k in payload for k in
                      ("project", "state", "detect", "intel", "radar",
                       "provision")), json.dumps(payload)[:200])
check("projects.console: radar not connected yet",
      not err and payload["radar"]["connected"] is False,
      json.dumps(payload.get("radar"))[:200])
err, payload = call("radar.register", {"id": pid})
check("radar.register: ok + live-verified",
      not err and payload.get("ok") and payload.get("verified") is True,
      json.dumps(payload)[:200])
err, payload = call("projects.console", {"id": pid})
check("projects.console after register: radar connected",
      not err and payload["radar"]["connected"] is True,
      json.dumps(payload.get("radar"))[:200])
err, payload = call("radar.register", {"id": "no-such-project"})
check("radar.register unknown project: isError (404)", err)

# --- foreman _execute: the same routes, chat-tool shaped -----------------------------
def fx(name, args):
    return foreman._execute(name, args, api.dispatch)


st, payload = fx("list_harnesses", {})
check("foreman list_harnesses: 200", st == 200 and isinstance(payload, list),
      str(st))
st, payload = fx("add_harness", {"name": "Foreman Tool"})
check("foreman add_harness: 201", st == 201 and payload.get("id") == "foreman-tool",
      "%s %s" % (st, json.dumps(payload)[:120]))
st, payload = fx("edit_harness", {"id": "foreman-tool", "skills_dir": ".fx/skills"})
check("foreman edit_harness: 200",
      st == 200 and payload.get("skills_dir") == ".fx/skills",
      "%s %s" % (st, json.dumps(payload)[:120]))
st, payload = fx("delete_harness", {"id": "foreman-tool"})
check("foreman delete_harness: 200", st == 200, str(st))
st, payload = fx("add_harness", {})
check("foreman add_harness without name: 400", st == 400, str(st))
st, payload = fx("edit_harness", {})
check("foreman edit_harness without id: 400", st == 400, str(st))
st, payload = fx("delete_harness", {})
check("foreman delete_harness without id: 400", st == 400, str(st))

st, payload = fx("get_provision", {"project": pid})
check("foreman get_provision: 200", st == 200
      and payload.get("status") == "unprovisioned", str(st))
st, payload = fx("get_provision", {})
check("foreman get_provision without project: 400", st == 400, str(st))
st, payload = fx("run_provision", {"project": pid})
check("foreman run_provision: 200 honest needs-run", st == 200
      and payload.get("status") == "needs-run"
      and "no provisioning configured" in (payload.get("note") or ""),
      "%s %s" % (st, json.dumps(payload)[:160]))
st, payload = fx("run_provision", {})
check("foreman run_provision without project: 400", st == 400, str(st))

st, payload = fx("update_project", {"project": pid,
                                    "harnesses": ["codex"]})
check("foreman update_project harnesses: 200",
      st == 200 and payload.get("harnesses") == ["codex"],
      "%s %s" % (st, json.dumps(payload)[:120]))
st, payload = fx("update_project", {"project": pid, "provisioning": None})
check("foreman update_project provisioning null passes through",
      st == 200 and payload.get("provisioning") is None,
      "%s %s" % (st, json.dumps(payload)[:120]))
st, payload = fx("update_project", {"project": pid})
check("foreman update_project with nothing: 400", st == 400, str(st))

st, throw3 = api.dispatch("POST", "/projects", {"name": "Throwaway 3"})
st2, payload = fx("deregister_project", {"project": throw3["id"]})
check("foreman deregister_project: 200, registry record dropped",
      st2 == 200 and (payload.get("removed") or {}).get("removed")
      == throw3["id"],
      "%s %s" % (st2, json.dumps(payload)[:160]))
st, _ = api.dispatch("GET", "/projects/" + throw3["id"])
check("foreman-deregistered project is gone (404)", st == 404, str(st))
st, payload = fx("deregister_project", {})
check("foreman deregister_project without project: 400", st == 400, str(st))

st, payload = fx("list_loadouts", {})
check("foreman list_loadouts: 200 with core",
      st == 200 and any(lo.get("id") == "core" for lo in payload), str(st))
st, payload = fx("assign_loadout", {"project": pid, "loadout": "core"})
check("foreman assign_loadout: 200", st == 200, str(st))
st, payload = fx("assign_loadout", {"project": pid})
check("foreman assign_loadout without loadout: 400", st == 400, str(st))

st, payload = fx("generate_preview", {"project": pid})
check("foreman generate_preview: 200 with a file plan",
      st == 200 and payload.get("files"),
      "%s %s" % (st, json.dumps(payload)[:160]))
st, payload = fx("generate_preview", {})
check("foreman generate_preview without project: 400", st == 400, str(st))

st, payload = fx("generate_run", {"project": pid})
check("foreman generate_run: 200, files written",
      st == 200 and payload.get("written"),
      "%s %s" % (st, json.dumps(payload)[:160]))
check("foreman generate_run: plain folder reports uncommitted honestly",
      st == 200 and payload.get("committed") is False
      and "not a git repo" in (payload.get("note") or ""),
      json.dumps(payload)[:160])
check("generated files landed in the project folder",
      all(os.path.exists(os.path.join(proj_dir, p))
          for p in payload.get("written", []))
      and payload.get("written"))

st, payload = fx("register_radar", {"project": pid})
check("foreman register_radar: 200 (idempotent re-verify)",
      st == 200 and payload.get("ok"), "%s %s" % (st, json.dumps(payload)[:120]))
st, payload = fx("get_console", {"project": pid})
check("foreman get_console: 200 with the intel section",
      st == 200 and "intel" in payload and "radar" in payload, str(st))
st, payload = fx("get_intel", {"project": pid})
check("foreman get_intel: 200, the bounded scan only",
      st == 200 and "walk" in payload and "extensions" in payload,
      "%s %s" % (st, json.dumps(payload)[:160]))
st, payload = fx("get_intel", {})
check("foreman get_intel without project: 400", st == 400, str(st))

# foreman tool list consistency: every _fn name is handled by _execute
src = open(os.path.join(BACKEND, "foreman.py"), encoding="utf-8").read()
unhandled = [t["function"]["name"] for t in foreman.TOOLS
             if ('name == "%s"' % t["function"]["name"]) not in src]
check("every foreman tool has an _execute handler", not unhandled,
      ", ".join(unhandled))

# --- cleanup ---------------------------------------------------------------------
shutil.rmtree(CREW_HOME, ignore_errors=True)
shutil.rmtree(DATA, ignore_errors=True)
shutil.rmtree(WORK, ignore_errors=True)

print()
if fails:
    print("FAILED: %d/%d checks — %s" % (len(fails), checks, ", ".join(fails)))
    sys.exit(1)
print("ALL PASS (%d checks)" % checks)