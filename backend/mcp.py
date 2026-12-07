#!/usr/bin/env python3
"""Workbench MCP server (WS3) — hand-rolled JSON-RPC 2.0 over stdio.

Stdlib check (PLAN §8 WS3 first step, decided): the spawned env is
stdlib-only, so there is no `mcp`/`jsonrpc` package — this is the
hand-rolled JSON-RPC path. NDJSON framing: one JSON message per line.

The Workbench Foreman (an agent *defined in the Library itself*) drives the
workbench through this surface; it runs on local inference and never
manages the inference server (PLAN §6, §9).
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
    # projects
    "projects.list": ("GET", "/projects", None),
    "projects.get": ("GET", lambda a: "/projects/" + a["id"], None),
    "projects.create": ("POST", "/projects", "raw"),
    "projects.import": ("POST", "/projects/import", "raw"),
    "projects.state": ("GET", lambda a: "/projects/" + a["id"] + "/state",
                       None),
    "projects.verify": ("GET", lambda a: "/projects/" + a["id"] + "/state",
                        None),
    # setup
    "setup.status": ("GET", lambda a: "/projects/" + a["id"] + "/setup", None),
    "setup.run": ("POST",
                  lambda a: "/projects/%s/setup/run" % a["id"],
                  lambda a: {"step": a.get("step")}),
    "setup.step.enable": ("POST",
                          lambda a: "/projects/%s/setup/enable" % a["id"],
                          "raw"),
    # ledger
    "ledger.beads": ("GET", "/ledger/beads", None),
    "ledger.ready": ("GET", "/ledger/ready", None),
    "ledger.claim": ("POST", "/ledger/claim", "raw"),
    "ledger.release": ("POST", "/ledger/release", "raw"),
    "ledger.approve": ("POST", "/ledger/approve", "raw"),
    "ledger.learnings": ("GET", "/ledger/learnings", None),
    # issues
    "issues.linked": ("GET", "/issues/linked", None),
    "issues.bridge.status": ("GET", "/issues/bridge/status", None),
    "issues.bridge.eligibility": ("GET", "/issues/bridge/eligibility", None),
    # library
    "library.items.list": ("GET", "/library/items", None),
    "library.items.add": ("POST", "/library/items", "raw"),
    "library.items.edit": ("POST",
                           lambda a: "/library/items/%s/edit" % a["id"],
                           lambda a: {k: v for k, v in a.items()
                                      if k != "id"}),
    "library.items.delete": ("DELETE",
                             lambda a: "/library/items/" + a["id"], None),
    "library.loadouts.list": ("GET", "/loadouts", None),
    "library.loadouts.get": ("GET", lambda a: "/loadouts/" + a["id"], None),
    "library.loadouts.create": ("POST", "/loadouts", "raw"),
    "library.loadouts.update": ("POST", lambda a: "/loadouts/" + a["id"],
                                "raw"),
    "library.loadouts.assign": ("POST",
                                lambda a: "/loadouts/%s/assign" % a["id"],
                                "raw"),
    "library.generate.preview": ("POST", "/generate/preview", "raw"),
    "library.generate.run": ("POST", "/generate/run", "raw"),
    # fleet
    "fleet.ready": ("GET", "/fleet/ready", None),
    "fleet.claims": ("GET", "/fleet/claims", None),
    "fleet.closed": ("GET", "/fleet/closed", None),
}

SCHEMA_HINTS = {
    "projects.create": {"name": "str", "path": "str", "owner": "str",
                        "repo": "str", "crew": "str", "radar": "bool"},
    "ledger.claim": {"project": "str", "bead": "str", "by": "str"},
    "library.items.add": {"type": "rules|skills|agents|mcp|prompts|hooks",
                          "name": "str", "content": {"inline": "str"}},
}


def _tools_list():
    out = []
    for name, spec in TOOLS.items():
        out.append({
            "name": name,
            "description": "si-workbench tool: %s" % name,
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
    path = path_spec(args) if callable(path_spec) else path_spec
    body = args if body_spec == "raw" else \
        (body_spec(args) if callable(body_spec) else None)
    try:
        status, payload = api.dispatch(method, path, body)
        return status < 300, payload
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
    api.init(os.environ.get(
        "SI_WORKBENCH_DATA",
        os.path.join(os.path.expanduser("~"), ".si-workbench")))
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
