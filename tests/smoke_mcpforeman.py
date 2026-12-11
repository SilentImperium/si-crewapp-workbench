"""Smoke test: WS-E agent surfaces — the MCP tool table (hand-rolled
JSON-RPC 2.0) and the foreman's _execute route mapping, both driving the
same api.dispatch the UI/forms use. Locks the projects.* / radar.register /
setup.* / harness.* / library.items.* MCP tools and the foreman's eight
chat tools and their argument contracts.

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

# Radar-off home: Issue Radar absent — every radar check reads "not
# connected", and the register route's writes land in the temp home.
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
github.github_repo_state = lambda doc, o, n: ("exists", "patched (test)",
                                              None)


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
for need in ("projects.list", "projects.get", "projects.state",
             "projects.console", "projects.update", "projects.remove",
             "projects.deregister", "radar.register",
             "setup.status", "setup.run",
             "harness.list", "harness.add", "harness.delete",
             "library.items.list", "library.items.add",
             "library.items.edit"):
    check("tools/list has %s" % need, need in names)
check("tools/list has exactly the 16 locked tools",
      len(names) == 16, str(len(names)))
check("every tool has a real description",
      all(t["description"] and not t["description"].startswith(
          "si-workbench tool:") for t in res["result"]["tools"]))

# --- MCP: projects read surface ---------------------------------------------------
err, payload = call("projects.list", {})
check("projects.list: ok with the demo project",
      not err and any(p.get("id") == pid for p in payload),
      json.dumps(payload)[:160])
err, payload = call("projects.get", {"id": pid})
check("projects.get: ok with the full record",
      not err and payload.get("id") == pid
      and "steps" in payload, json.dumps(payload)[:160])
err, payload = call("projects.state", {"id": pid})
check("projects.state: chips + live-verified steps",
      not err and set(payload.get("chips") or {}) >= {"repo", "radar"}
      and [s["id"] for s in payload.get("steps") or []]
      == ["git-baseline", "radar-onboard"], json.dumps(payload)[:200])

# --- MCP: projects.update ------------------------------------------------------------
err, payload = call("projects.update",
                    {"id": pid, "harnesses": ["kiro", "universal"]})
check("projects.update harnesses: ok (id stripped)",
      not err and payload.get("harnesses") == ["kiro", "universal"],
      json.dumps(payload)[:160])
err, payload = call("projects.update", {"id": pid, "path": proj_dir,
                                        "baseline": "trunk"})
check("projects.update path/baseline: ok",
      not err and (payload.get("repo") or {}).get("baseline") == "trunk",
      json.dumps(payload)[:160])

# --- MCP: setup pipeline ---------------------------------------------------------------
err, payload = call("setup.status", {"id": pid})
check("setup.status: the two steps",
      not err and [s["id"] for s in payload]
      == ["git-baseline", "radar-onboard"], json.dumps(payload)[:200])
err, payload = call("setup.run", {"id": pid, "step": "radar-onboard"})
check("setup.run radar-onboard: honest needs-run without owner/repo",
      not err and payload[0]["status"] == "needs-run"
      and "no owner/repo" in (payload[0]["note"] or ""),
      json.dumps(payload)[:200])
err, payload = call("setup.run", {"id": "no-such-project", "step": "x"})
check("setup.run unknown project: isError (404)", err)

# --- MCP: harness registry ----------------------------------------------------------------
err, payload = call("harness.list", {})
check("harness.list: ok", not err, json.dumps(payload)[:120])
ids = [s.get("id") for s in payload] if not err else []
check("harness.list: built-ins present",
      all(h in ids for h in ("universal", "kiro", "claude-code", "opencode",
                             "codex", "roo", "cursor", "gemini-cli",
                             "cline")))
err, payload = call("harness.add", {"name": "Mcp Tool"})
check("harness.add: ok, id derived",
      not err and payload.get("id") == "mcp-tool", json.dumps(payload)[:120])
err, payload = call("harness.list", {})
check("harness.list shows the custom harness",
      not err and any(s.get("id") == "mcp-tool" and s.get("kind") == "custom"
                      for s in payload))
err, payload = call("harness.delete", {"id": "mcp-tool"})
check("harness.delete: ok", not err and payload.get("deleted") == "mcp-tool",
      json.dumps(payload)[:120])
err, payload = call("harness.list", {})
check("harness.list after delete: custom harness gone",
      not err and not any(s.get("id") == "mcp-tool" for s in payload))

# built-in guard through the MCP surface
err, payload = call("harness.add", {"name": "Kiro", "id": "kiro"})
check("harness.add shadowing built-in: isError", err)
err, payload = call("harness.delete", {"id": "kiro"})
check("harness.delete built-in: isError (400)", err)

# --- MCP: bad arguments are tool errors, never a crash ----------------------------
err, payload = call("projects.get", {})
check("projects.get without id: isError, no crash", err
      and "bad arguments" in payload.get("error", ""),
      json.dumps(payload)[:120])
err, payload = call("no.such.tool", {})
check("unknown tool: isError", err and "unknown tool" in payload.get("error", ""))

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

# --- MCP: projects.console + radar.register (Stable console parity) -------------------
st, _ = api.dispatch("POST", "/projects/%s/update" % pid,
                     {"owner": "acme", "repo": "demo"})
check("console fixture: owner/repo set", st == 200, str(st))
err, payload = call("projects.console", {"id": pid})
check("projects.console: ok with every console section",
      not err and all(k in payload for k in
                      ("project", "state", "detect", "radar"))
      and "intel" not in payload and "provision" not in payload,
      json.dumps(payload)[:200])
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

# --- MCP: library items (the library tab lists them; agents add/edit) ---------------
err, payload = call("library.items.list", {})
check("library.items.list: seeded foreman agent present",
      not err and any(i.get("id") == "agents.foreman" for i in payload),
      json.dumps(payload)[:160])
err, payload = call("library.items.add",
                    {"type": "rules", "name": "Mcp Rule",
                     "content": {"inline": "# mcp rule"}})
check("library.items.add: ok, id derived, version 1",
      not err and payload.get("id") == "rules.mcp-rule"
      and payload.get("version") == 1, json.dumps(payload)[:160])
err, payload = call("library.items.edit",
                    {"id": "rules.mcp-rule",
                     "content": {"inline": "# edited"}})
check("library.items.edit: ok, version bumped",
      not err and payload.get("version") == 2
      and payload["content"]["inline"] == "# edited",
      json.dumps(payload)[:160])
err, payload = call("library.items.add", {"type": "bogus", "name": "x"})
check("library.items.add bad type: isError (400)", err)

# --- foreman _execute: the same routes, chat-tool shaped -----------------------------
def fx(name, args):
    return foreman._execute(name, args, api.dispatch)


st, payload = fx("list_projects", {})
check("foreman list_projects: 200 with the demo project",
      st == 200 and any(p.get("id") == pid for p in payload), str(st))
st, payload = fx("get_project", {"project": pid})
check("foreman get_project: 200 with the full record",
      st == 200 and payload.get("id") == pid, str(st))
st, payload = fx("get_project", {})
check("foreman get_project without project: 400", st == 400, str(st))

st, payload = fx("update_project", {"project": pid,
                                    "harnesses": ["codex"]})
check("foreman update_project harnesses: 200",
      st == 200 and payload.get("harnesses") == ["codex"],
      "%s %s" % (st, json.dumps(payload)[:120]))
st, payload = fx("update_project", {"project": pid, "baseline": "main"})
check("foreman update_project baseline: 200",
      st == 200 and payload.get("repo", {}).get("baseline") == "main",
      "%s %s" % (st, json.dumps(payload)[:120]))
st, payload = fx("update_project", {"project": pid})
check("foreman update_project with nothing: 400", st == 400, str(st))

st, payload = fx("setup_step", {"project": pid, "step": "radar-onboard"})
check("foreman setup_step: 200, live-verified done (radar registered above)",
      st == 200 and payload[0]["status"] == "done"
      and "verified live" in (payload[0]["note"] or ""),
      "%s %s" % (st, json.dumps(payload)[:160]))
st, payload = fx("setup_step", {"project": pid})
check("foreman setup_step without step: 400", st == 400, str(st))

st, payload = fx("register_radar", {"project": pid})
check("foreman register_radar: 200 (idempotent re-verify)",
      st == 200 and payload.get("ok"), "%s %s" % (st, json.dumps(payload)[:120]))
st, payload = fx("register_radar", {})
check("foreman register_radar without project: 400", st == 400, str(st))

st, payload = fx("get_console", {"project": pid})
check("foreman get_console: 200 with the radar section, no intel/provision",
      st == 200 and "radar" in payload and "project" in payload
      and "intel" not in payload and "provision" not in payload, str(st))

st, payload = fx("update_settings",
                 {"patch": {"github": {"default_owner": "acme"}}})
check("foreman update_settings: 200, section-wise merge",
      st == 200 and (payload.get("github") or {}).get("default_owner")
      == "acme", "%s %s" % (st, json.dumps(payload)[:160]))
st, payload = fx("update_settings", {"patch": {}})
check("foreman update_settings with empty patch: 400", st == 400, str(st))

# point the provider at a dead endpoint — list_models must surface the
# failure honestly (hermetic: nothing listens on port 9)
st, _ = fx("update_settings",
           {"patch": {"workflow": {"infer": "http://127.0.0.1:9"}}})
check("foreman update_settings infer override: 200", st == 200, str(st))
st, payload = fx("list_models", {})
check("foreman list_models: unreachable provider is a 502, not a crash",
      st == 502 and "cannot reach the inference server"
      in (payload.get("error") or ""), "%s %s" % (st, json.dumps(payload)[:160]))

# foreman tool list consistency: every _fn name is handled by _execute
src = open(os.path.join(BACKEND, "foreman.py"), encoding="utf-8").read()
unhandled = [t["function"]["name"] for t in foreman.TOOLS
             if ('name == "%s"' % t["function"]["name"]) not in src]
check("every foreman tool has an _execute handler", not unhandled,
      ", ".join(unhandled))
check("foreman serves exactly the 8 locked tools",
      len(foreman.TOOLS) == 8, str(len(foreman.TOOLS)))

# --- cleanup ---------------------------------------------------------------------
shutil.rmtree(CREW_HOME, ignore_errors=True)
shutil.rmtree(DATA, ignore_errors=True)
shutil.rmtree(WORK, ignore_errors=True)

print()
if fails:
    print("FAILED: %d/%d checks — %s" % (len(fails), checks, ", ".join(fails)))
    sys.exit(1)
print("ALL PASS (%d checks)" % checks)