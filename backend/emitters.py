"""Emitter core: loadout + target harnesses → native config files.

The emitter set stays deliberately small: the harnesses in active use plus a
*universal* emitter for the converging AGENTS.md + skills-dir pattern — a
new tool following that pattern costs one config line, zero new code. Paths
are best-effort per-harness conventions; the golden tests (tests/golden/)
lock them down.

Item targeting (canonical-model §2.1): an item may carry an optional
``harnesses`` list. Empty/absent = emitted to every target ("default: all");
non-empty = emitted only to the harnesses it names. The filter is applied
here, once, per target — emitters never see items they should not emit.
"""
import json
import os
import subprocess

import library

# item-type → (universal file, section) for AGENTS.md composition
_UNIVERSAL_SECTIONS = {
    "rules": "Rules",
    "prompts": "Prompts",
    "skills": "Skills (index)",
    "agents": "Agents (index)",
}


def _slug(item):
    return item["id"].split(".", 1)[-1]


def _content_text(item, data_dir):
    c = item.get("content") or {}
    if "inline" in c:
        return c["inline"]
    if not data_dir:
        return ""
    # file content must stay inside the data dir (no .. escapes)
    root = os.path.realpath(data_dir)
    p = os.path.realpath(os.path.join(root, c.get("file", "")))
    if p != root and not p.startswith(root + os.sep):
        return ""
    if os.path.exists(p):
        return open(p, "r", encoding="utf-8").read()
    return ""


def _mcp_json(items, data_dir):
    servers = {}
    for i in items:
        raw = _content_text(i, data_dir) or "{}"
        cfg = json.loads(raw) if raw.strip() else {}
        servers[_slug(i)] = cfg
    return servers


def _plan_universal(items, data_dir):
    files = []
    agents = ["# AGENTS.md", ""]
    for t in ("rules", "prompts", "skills", "agents"):
        sel = [i for i in items if i["type"] == t]
        if not sel:
            continue
        agents.append("## %s" % _UNIVERSAL_SECTIONS[t])
        for i in sel:
            if t in ("rules", "prompts"):
                agents.append("### %s\n\n%s\n" % (i["name"], _content_text(i, data_dir)))
            else:
                agents.append("- `%s` — %s → `skills/%s.md`"
                              % (i["id"], i["name"], _slug(i)))
        agents.append("")
    files.append({"path": "AGENTS.md", "emitter": "universal",
                  "content": "\n".join(agents)})
    for i in items:
        if i["type"] in ("skills", "agents", "hooks"):
            files.append({"path": "skills/%s.md" % _slug(i),
                          "emitter": "universal",
                          "content": _content_text(i, data_dir)})
    mcp = [i for i in items if i["type"] == "mcp"]
    if mcp:
        files.append({"path": "mcp.json", "emitter": "universal",
                      "content": json.dumps({"mcpServers": _mcp_json(mcp, data_dir)},
                                            indent=2)})
    return files


def _plan_kiro(items, data_dir):
    files, dirs = [], {}

    def emit(rel, content):
        files.append({"path": rel, "emitter": "kiro", "content": content})
    for i in items:
        t, s, txt = i["type"], _slug(i), _content_text(i, data_dir)
        if t == "rules":
            emit(".kiro/steering/%s.md" % s, txt)
        elif t == "prompts":
            emit(".kiro/prompts/%s.md" % s, txt)
        elif t == "skills":
            emit(".kiro/skills/%s.md" % s, txt)
        elif t == "agents":
            emit(".kiro/agents/%s.md" % s, txt)
    mcp = [i for i in items if i["type"] == "mcp"]
    if mcp:
        emit(".kiro/mcp.json", json.dumps({"mcpServers": _mcp_json(mcp, data_dir)}, indent=2))
    hooks = [i for i in items if i["type"] == "hooks"]
    if hooks:
        emit(".kiro/hooks.json",
             json.dumps([json.loads(_content_text(i, data_dir) or "{}")
                         for i in hooks], indent=2))
    return files


def _plan_claude(items, data_dir):
    files = []
    md = ["# CLAUDE.md", ""]
    for t in ("rules", "prompts"):
        sel = [i for i in items if i["type"] == t]
        if sel:
            md.append("## %s" % t.capitalize())
            for i in sel:
                md.append("### %s\n\n%s\n" % (i["name"], _content_text(i, data_dir)))
    if any(i["type"] in ("rules", "prompts") for i in items):
        files.append({"path": "CLAUDE.md", "emitter": "claude-code",
                      "content": "\n".join(md)})
    for i in items:
        if i["type"] == "skills":
            files.append({"path": ".claude/skills/%s/SKILL.md" % _slug(i),
                          "emitter": "claude-code",
                          "content": _content_text(i, data_dir)})
        elif i["type"] == "agents":
            files.append({"path": ".claude/agents/%s.md" % _slug(i),
                          "emitter": "claude-code",
                          "content": _content_text(i, data_dir)})
    mcp = [i for i in items if i["type"] == "mcp"]
    if mcp:
        files.append({"path": ".mcp.json", "emitter": "claude-code",
                      "content": json.dumps({"mcpServers": _mcp_json(mcp, data_dir)},
                                            indent=2)})
    hooks = [i for i in items if i["type"] == "hooks"]
    if hooks:
        files.append({"path": ".claude/settings.json", "emitter": "claude-code",
                      "content": json.dumps(
                          {"hooks": [json.loads(_content_text(i, data_dir) or "{}")
                                     for i in hooks]}, indent=2)})
    return files


def _plan_opencode(items, data_dir):
    files = []
    agents = ["# AGENTS.md", ""]
    for t in ("rules", "prompts"):
        for i in [x for x in items if x["type"] == t]:
            agents.append("## %s\n\n%s\n" % (i["name"], _content_text(i, data_dir)))
    if any(i["type"] in ("rules", "prompts") for i in items):
        files.append({"path": "AGENTS.md", "emitter": "opencode",
                      "content": "\n".join(agents)})
    for i in items:
        if i["type"] == "skills":
            files.append({"path": ".opencode/skills/%s.md" % _slug(i),
                          "emitter": "opencode",
                          "content": _content_text(i, data_dir)})
        elif i["type"] == "agents":
            files.append({"path": ".opencode/agents/%s.md" % _slug(i),
                          "emitter": "opencode",
                          "content": _content_text(i, data_dir)})
    cfg = {}
    mcp = [i for i in items if i["type"] == "mcp"]
    if mcp:
        cfg["mcp"] = _mcp_json(mcp, data_dir)
    hooks = [i for i in items if i["type"] == "hooks"]
    if hooks:
        cfg["hooks"] = {i["id"]: json.loads(_content_text(i, data_dir) or "{}")
                        for i in hooks}
    if cfg:
        files.append({"path": "opencode.json", "emitter": "opencode",
                      "content": json.dumps(cfg, indent=2)})
    return files


def _plan_codex(items, data_dir):
    files = []
    agents = ["# AGENTS.md", ""]
    for t in ("rules", "prompts"):
        for i in [x for x in items if x["type"] == t]:
            agents.append("## %s\n\n%s\n" % (i["name"], _content_text(i, data_dir)))
    if any(i["type"] in ("rules", "prompts") for i in items):
        files.append({"path": "AGENTS.md", "emitter": "codex",
                      "content": "\n".join(agents)})
    for i in items:
        if i["type"] == "skills":
            files.append({"path": "codex/skills/%s.md" % _slug(i),
                          "emitter": "codex",
                          "content": _content_text(i, data_dir)})
        elif i["type"] == "agents":
            files.append({"path": "codex/agents/%s.md" % _slug(i),
                          "emitter": "codex",
                          "content": _content_text(i, data_dir)})
    mcp = [i for i in items if i["type"] == "mcp"]
    if mcp:
        files.append({"path": "codex/mcp.json", "emitter": "codex",
                      "content": json.dumps({"mcpServers": _mcp_json(mcp, data_dir)},
                                            indent=2)})
    return files


def _plan_roo(items, data_dir):
    files = []
    for i in items:
        t, s = i["type"], _slug(i)
        if t in ("rules", "prompts"):
            files.append({"path": ".roo/rules/%s.md" % s, "emitter": "roo",
                          "content": _content_text(i, data_dir)})
        elif t in ("skills", "agents"):
            files.append({"path": ".roo/%s/%s.md" % (t, s), "emitter": "roo",
                          "content": _content_text(i, data_dir)})
    mcp = [i for i in items if i["type"] == "mcp"]
    if mcp:
        files.append({"path": ".roo/mcp.json", "emitter": "roo",
                      "content": json.dumps({"mcpServers": _mcp_json(mcp, data_dir)},
                                            indent=2)})
    return files


EMITTERS = {
    "universal": _plan_universal,
    "kiro": _plan_kiro,
    "claude-code": _plan_claude,
    "opencode": _plan_opencode,
    "codex": _plan_codex,
    "roo": _plan_roo,
}


def _for_harness(items, harness):
    """Item targeting filter (canonical-model §2.1): an item with a
    non-empty ``harnesses`` list only goes to the harnesses it names;
    absent/empty means 'all harnesses'."""
    return [i for i in items
            if not i.get("harnesses") or harness in i["harnesses"]]


def generate_preview(store, data_dir, project, harnesses=None):
    """loadout + target harnesses → file plan (exactly what lands where).
    Targets default to the project's own ``harnesses`` selection — the
    project is the first-class citizen; an explicit argument overrides."""
    doc = store.load()
    proj = doc["projects"].get(project)
    if not proj:
        raise ValueError("no such project: %s" % project)
    lo = doc["library"]["loadouts"].get(proj["loadout"].get("ref", "core"))
    if not lo:
        raise ValueError("no such loadout: %s" % proj["loadout"].get("ref"))
    items = library.resolve_loadout(doc, lo)
    targets = harnesses or proj.get("harnesses") or ["universal"]
    plan = []
    for h in targets:
        if h not in EMITTERS:
            raise ValueError("unknown harness: %s" % h)
        plan.extend(EMITTERS[h](_for_harness(items, h), data_dir))
    return {"project": project, "loadout": lo["id"],
            "harnesses": targets, "items": len(items), "files": plan}


def generate_run(store, data_dir, project, harnesses=None):
    """Write the plan into the project and git-commit it (PLAN §4.5, locked)."""
    plan = generate_preview(store, data_dir, project, harnesses)
    root = store.load()["projects"][project].get("path", "")
    if not root:
        raise ValueError("project has no local path")
    written, committed, commit_note = [], False, None
    for f in plan["files"]:
        p = os.path.join(root, f["path"])
        os.makedirs(os.path.dirname(p) or root, exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(f["content"])
        written.append(f["path"])
    if os.path.exists(os.path.join(root, ".git")):
        subprocess.run(["git", "-C", root, "add", "--"] + written,
                       check=False, capture_output=True)
        c = subprocess.run(
            ["git", "-C", root, "commit", "-m",
             "si-workbench: generate configs (loadout %s, %s)"
             % (plan["loadout"], ",".join(plan["harnesses"]))],
            check=False, capture_output=True)
        committed = (c.returncode == 0)
        commit_note = None if committed else (
            "commit failed: %s" % (c.stderr or c.stdout).strip()[:200])
    # mark the provisioning step done
    def mut(doc):
        for s in doc["projects"][project]["steps"]:
            if s["id"] == "provisioning":
                s["status"] = "done"
                s["note"] = None
        return True
    store.save(mut)
    note = None
    if not os.path.exists(os.path.join(root, ".git")):
        note = "not a git repo — files written, uncommitted"
    elif commit_note:
        note = commit_note
    return {"written": written, "committed": committed, "note": note}
