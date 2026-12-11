#!/usr/bin/env python3
"""Workbench MCP server (WS3) — hand-rolled JSON-RPC 2.0 over stdio.

Stdlib check: the spawned env is
stdlib-only, so there is no `mcp`/`jsonrpc` package — this is the
hand-rolled JSON-RPC path. NDJSON framing: one JSON message per line.

The Workbench Foreman (an agent *defined in the Library itself*) drives the
workbench through this surface; it runs on local inference and never
manages the inference server.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import api  # noqa: E402

SERVER = {"name": "si-workbench", "version": "0.1.0"}

# §6 MCP tool surface (v1) → (method, path_spec, body_spec)
# path_spec: str | callable(args) → path
# body_spec: None | "raw" | callable(args) → body
TOOLS = {
    # projects (the Stable registry — read, patch, retire)
    "projects.list": ("GET", "/projects", None),
    "projects.get": ("GET", lambda a: "/projects/" + a["id"], None),
    "projects.update": ("POST",
                        lambda a: "/projects/%s/update" % a["id"],
                        lambda a: {k: v for k, v in a.items() if k != "id"}),
    "projects.remove": ("POST",
                        lambda a: "/projects/%s/remove" % a["id"],
                        lambda a: {"delete_files": bool(a.get("delete_files"))}),
    "projects.deregister": ("POST",
                            lambda a: "/projects/%s/deregister" % a["id"],
                            None),
    "projects.state": ("GET", lambda a: "/projects/" + a["id"] + "/state",
                       None),
    "projects.console": ("GET",
                         lambda a: "/projects/" + a["id"] + "/console", None),
    # Issue Radar
    "radar.register": ("POST",
                       lambda a: "/projects/%s/radar/register" % a["id"],
                       None),
    # setup pipeline
    "setup.status": ("GET", lambda a: "/projects/" + a["id"] + "/setup", None),
    "setup.run": ("POST",
                  lambda a: "/projects/%s/setup/run" % a["id"],
                  lambda a: {"step": a.get("step")}),
    # harness registry (built-ins are read-only; custom CRUD)
    "harness.list": ("GET", "/harnesses", None),
    "harness.add": ("POST", "/harnesses", "raw"),
    "harness.delete": ("DELETE", lambda a: "/harnesses/" + a["id"], None),
    # library items (the library tab lists them read-only; agents add/edit)
    "library.items.list": ("GET", "/library/items", None),
    "library.items.add": ("POST", "/library/items", "raw"),
    "library.items.edit": ("POST",
                           lambda a: "/library/items/%s/edit" % a["id"],
                           lambda a: {k: v for k, v in a.items()
                                      if k != "id"}),
}

SCHEMA_HINTS = {
    "projects.update": {"path": "str", "owner": "str", "repo": "str",
                        "baseline": "str", "crew": "str",
                        "harnesses": ["str"]},
    "projects.remove": {"delete_files": "bool"},
    "library.items.add": {"type": "rules|skills|agents|mcp|prompts|hooks",
                          "name": "str", "content": {"inline": "str"}},
    "harness.add": {"name": "str", "id": "str (optional — derived from name)",
                    "rules_file": "str", "skills_dir": "str",
                    "mcp_file": "str"},
}

# Human/agent-readable descriptions (the generic fallback names the tool).
TOOL_DESC = {
    "projects.list": "All projects (ids, names, paths).",
    "projects.get": "One project's full record (loadout, harnesses, steps).",
    "projects.update": "Patch a project in place: path/owner/repo/baseline/"
                       "crew, or harnesses (target harness ids; an empty "
                       "list falls back to universal).",
    "projects.remove": "Remove a project; delete_files=true also wipes the "
                       "local folder (irreversible — explicit instruction "
                       "only).",
    "projects.deregister": "Take a project out of circulation: removes it "
                           "from the workbench registry, removes its row "
                           "from Issue Radar, and retires its crews (records "
                           "kept on disk, hidden from the crew list). The "
                           "local folder is never touched.",
    "projects.state": "Live setup status: chips (repo/radar/harnesses) + "
                      "live-verified steps.",
    "projects.console": "The one-page project console in a single fetch: "
                        "project record, live-verified pipeline, git + "
                        "harness facts, Issue Radar registry/crews.",
    "radar.register": "One-click Issue Radar registration for the project's "
                      "owner/repo (must be set on the record): locked, "
                      "additive, live-verified write into Issue Radar's own "
                      "config.json under its own lock. "
                      "Never touches other rows.",
    "setup.status": "Setup steps with live status.",
    "setup.run": "Run one setup step (git-baseline | radar-onboard).",
    "harness.list": "The harness registry: built-ins + custom harnesses "
                    "(id, name, kind, capabilities, config).",
    "harness.add": "Add a custom harness (universal plan shape at your own "
                   "file names — form entry, zero code). Built-in ids may "
                   "never be shadowed.",
    "harness.delete": "Delete a custom harness. Built-ins are not "
                      "deletable.",
    "library.items.list": "Library items (the six canonical types).",
    "library.items.add": "Add a library item (global — items are never "
                         "per-project).",
    "library.items.edit": "Edit a library item.",
}


def _tools_list():
    out = []
    for name, spec in TOOLS.items():
        out.append({
            "name": name,
            "description": TOOL_DESC.get(name, "si-workbench tool: %s" % name),
            "inputSchema": {"type": "object",
                            "properties": SCHEMA_HINTS.get(name, {}),
                            "additionalProperties": True},
        })
    return out


def _tools_call(name, args):
    spec = TOOLS.get(name)
    if not spec:
        return False, {"error": "unknown tool: %s" % name}
    method, path_spec, body_spec = spec
    try:
        path = path_spec(args) if callable(path_spec) else path_spec
        body = args if body_spec == "raw" else \
            (body_spec(args) if callable(body_spec) else None)
        status, payload = api.dispatch(method, path, body)
        return status < 300, payload
    except (KeyError, TypeError) as e:
        # bad arguments (e.g. a missing id) are a tool error, never a crash
        return False, {"error": "bad arguments for %s: %s" % (name, e)}
    except ValueError as e:
        return False, {"error": str(e)}


def handle(msg):
    """One JSON-RPC 2.0 message → response dict (or None for notifications)."""
    mid = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}
    if method == "initialize":
        result = {"protocolVersion": "2024-11-05", "serverInfo": SERVER,
                  "capabilities": {"tools": {}}}
    elif method == "tools/list":
        result = {"tools": _tools_list()}
    elif method == "tools/call":
        ok, payload = _tools_call(params.get("name"),
                                  params.get("arguments") or {})
        result = {"content": [{"type": "text",
                               "text": json.dumps(payload, indent=2)}],
                  "isError": not ok}
    elif method in ("notifications/initialized",):
        return None
    else:
        if mid is None:
            return None
        return {"jsonrpc": "2.0", "id": mid,
                "error": {"code": -32601,
                          "message": "method not found: %s" % method}}
    if mid is None:
        return None
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def main():
    api.init(os.environ.get("SI_WORKBENCH_DATA",
                            api.default_data_dir()))
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            print(json.dumps({"jsonrpc": "2.0", "id": None,
                              "error": {"code": -32700,
                                        "message": "parse error"}}),
                  flush=True)
            continue
        resp = handle(msg)
        if resp is not None:
            print(json.dumps(resp), flush=True)


if __name__ == "__main__":
    main()
