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


def make_universal(rules_file="AGENTS.md", skills_dir="skills",
                   mcp_file="mcp.json", emitter_id="universal"):
    """The universal plan shape as a config-driven factory: rules/prompts
    compose into one context file, skills/agents/hooks become files under
    the skills dir, mcp items become one json file. The built-in universal
    harness is this factory at its defaults; a custom harness is the same
    factory with its own file names — form entry, zero code."""

    def plan(items, data_dir):
        files = []
        agents = ["# %s" % os.path.basename(rules_file), ""]
        for t in ("rules", "prompts", "skills", "agents"):
            sel = [i for i in items if i["type"] == t]
            if not sel:
                continue
            agents.append("## %s" % _UNIVERSAL_SECTIONS[t])
            for i in sel:
                if t in ("rules", "prompts"):
                    agents.append("### %s\n\n%s\n"
                                  % (i["name"], _content_text(i, data_dir)))
                else:
                    agents.append("- `%s` — %s → `%s/%s.md`"
                                  % (i["id"], i["name"], skills_dir, _slug(i)))
            agents.append("")
        files.append({"path": rules_file, "emitter": emitter_id,
                      "content": "\n".join(agents)})
        for i in items:
            if i["type"] in ("skills", "agents", "hooks"):
                files.append({"path": "%s/%s.md" % (skills_dir, _slug(i)),
                              "emitter": emitter_id,
                              "content": _content_text(i, data_dir)})
        mcp = [i for i in items if i["type"] == "mcp"]
        if mcp:
            files.append({"path": mcp_file, "emitter": emitter_id,
                          "content": json.dumps(
                              {"mcpServers": _mcp_json(mcp, data_dir)},
                              indent=2)})
        return files

    return plan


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


# --- cursor + gemini-cli: ported from the Spanners emitter conventions -------

# Cursor hook events (Spanners emitters/cursor.go cursorHookEventMap).
_CURSOR_HOOK_EVENTS = {
    "preToolUse": "beforeShellCommand",
    "postToolUse": "afterShellCommand",
    "stop": "stop",
    "promptSubmit": "beforeSubmitPrompt",
    "fileEdited": "afterFileEdit",
    "fileCreated": "afterFileEdit",
    "sessionStart": "beforeSubmitPrompt",
    "fileDeleted": "afterFileEdit",
}


def _mdc(description, globs, always_apply, body):
    """A .cursor/rules file: YAML frontmatter + markdown body."""
    lines = ["---",
             "description: %s" % json.dumps(description),
             "globs: %s" % json.dumps(globs),
             "alwaysApply: %s" % ("true" if always_apply else "false"),
             "---"]
    return "\n".join(lines) + "\n" + body.rstrip("\n") + "\n"


def _plan_cursor(items, data_dir):
    """Cursor: rules → .cursor/rules/{id}.mdc (frontmattered); agents and
    skills degrade to rules (always-apply / glob-attached); mcp →
    .cursor/mcp.json; hooks → .cursor/hooks.json. Prompts: unsupported —
    Cursor has no prompt/command concept."""
    files = []

    def emit(rel, content):
        files.append({"path": rel, "emitter": "cursor", "content": content})

    for i in items:
        t, s, txt = i["type"], _slug(i), _content_text(i, data_dir)
        if t == "rules":
            emit(".cursor/rules/%s.mdc" % s, _mdc(i["name"], "", True, txt))
        elif t == "agents":
            emit(".cursor/rules/agent-%s.mdc" % s,
                 _mdc(i["name"], "", True, "# %s\n\n%s" % (i["name"], txt)))
        elif t == "skills":
            emit(".cursor/rules/skill-%s.mdc" % s,
                 _mdc(i["name"], "**", False, "# %s\n\n%s" % (i["name"], txt)))
    mcp = [i for i in items if i["type"] == "mcp"]
    if mcp:
        emit(".cursor/mcp.json",
             json.dumps({"mcpServers": _mcp_json(mcp, data_dir)}, indent=2))
    hooks = [i for i in items if i["type"] == "hooks"]
    if hooks:
        by_event = {}
        for i in hooks:
            try:
                h = json.loads(_content_text(i, data_dir) or "{}")
            except ValueError:
                h = {}
            ev = _CURSOR_HOOK_EVENTS.get(h.get("event"), "beforeShellCommand")
            by_event.setdefault(ev, []).append({"command": h.get("action", "")})
        emit(".cursor/hooks.json",
             json.dumps({"version": 1, "hooks": by_event}, indent=2))
    return files


def _plan_gemini(items, data_dir):
    """Gemini CLI: rules → GEMINI.md (concatenated with section headers);
    skills → .agents/skills/{id}/SKILL.md (frontmattered); mcp →
    .gemini/settings.json under mcpServers; prompts degrade to
    .gemini/commands/{id}.md. Agents and hooks: unsupported."""
    files = []

    def emit(rel, content):
        files.append({"path": rel, "emitter": "gemini-cli", "content": content})

    rules = [i for i in items if i["type"] == "rules"]
    if rules:
        sections = ["## %s\n\n%s\n" % (i["name"], _content_text(i, data_dir))
                    for i in rules]
        content = ""
        for n, sec in enumerate(sections):
            if n > 0:
                content += "\n"
            content += sec
        emit("GEMINI.md", content)
    for i in items:
        t, s = i["type"], _slug(i)
        if t == "skills":
            emit(".agents/skills/%s/SKILL.md" % s,
                 "---\nname: %s\ndescription: %s\n---\n\n%s"
                 % (s, i["name"], _content_text(i, data_dir)))
        elif t == "prompts":
            emit(".gemini/commands/%s.md" % s,
                 "# %s\n\n%s" % (i["name"], _content_text(i, data_dir)))
    mcp = [i for i in items if i["type"] == "mcp"]
    if mcp:
        emit(".gemini/settings.json",
             json.dumps({"mcpServers": _mcp_json(mcp, data_dir)}, indent=2))
    return files


def _plan_cline(items, data_dir):
    """Cline: rules → .clinerules/{id}.md (one file per rule — Cline
    reads every .md under .clinerules/); skills →
    .cline/skills/{id}/SKILL.md (the Anthropic skill shape, frontmatter
    name + description); prompts DEGRADE to .clinerules/workflows/{id}.md
    (Cline custom workflows); agents DEGRADE to .clinerules/agent-{id}.md
    (no per-project agent concept — emitted as a rule). mcp →
    UNSUPPORTED: Cline's MCP settings are global (~/.cline/mcp_settings.json),
    not per-project; hooks → UNSUPPORTED (no hook concept)."""
    files = []

    def emit(rel, content):
        files.append({"path": rel, "emitter": "cline", "content": content})

    for i in items:
        t, s, txt = i["type"], _slug(i), _content_text(i, data_dir)
        if t == "rules":
            emit(".clinerules/%s.md" % s, txt)
        elif t == "skills":
            emit(".cline/skills/%s/SKILL.md" % s,
                 "---\nname: %s\ndescription: %s\n---\n\n%s"
                 % (s, i["name"], txt))
        elif t == "prompts":
            emit(".clinerules/workflows/%s.md" % s,
                 "# %s\n\n%s" % (i["name"], txt))
        elif t == "agents":
            emit(".clinerules/agent-%s.md" % s,
                 "# %s\n\n%s" % (i["name"], txt))
    return files


# --- harness registry ---------------------------------------------------------
# Every harness the workbench can emit to: the built-ins below, plus any
# custom harnesses stored in doc["harnesses"] (backend/harnesses.py). A spec
# carries identity, a capability manifest (what lands natively / degraded /
# unsupported per canonical type), and the plan function.

NATIVE, DEGRADED, UNSUPPORTED = "native", "degraded", "unsupported"


def _caps(*rows):
    """Capability manifest: (type, support, native path, notes) rows."""
    return {t: {"support": s, "path": p, "notes": n} for t, s, p, n in rows}


class EmitterSpec:
    """One harness in the registry."""

    __slots__ = ("id", "name", "kind", "capabilities", "plan", "config")

    def __init__(self, hid, name, kind, capabilities, plan, config=None):
        self.id = hid
        self.name = name
        self.kind = kind            # "builtin" | "custom"
        self.capabilities = capabilities
        self.plan = plan            # fn(items, data_dir) -> [file dicts]
        self.config = config        # custom-harness file names, if any

    def public(self):
        out = {"id": self.id, "name": self.name, "kind": self.kind,
               "capabilities": self.capabilities}
        if self.config:
            out["config"] = self.config
        return out


BUILTINS = {
    "universal": EmitterSpec(
        "universal", "Universal (AGENTS.md)", "builtin",
        _caps(("rules", NATIVE, "AGENTS.md", "Rules section"),
              ("prompts", NATIVE, "AGENTS.md", "Prompts section"),
              ("skills", NATIVE, "skills/<id>.md", ""),
              ("agents", DEGRADED, "skills/<id>.md",
               "emitted as skill files"),
              ("mcp", NATIVE, "mcp.json", ""),
              ("hooks", DEGRADED, "skills/<id>.md",
               "emitted as skill files")),
        make_universal()),
    "kiro": EmitterSpec(
        "kiro", "Kiro", "builtin",
        _caps(("rules", NATIVE, ".kiro/steering/<id>.md", ""),
              ("prompts", NATIVE, ".kiro/prompts/<id>.md", ""),
              ("skills", NATIVE, ".kiro/skills/<id>.md", ""),
              ("agents", NATIVE, ".kiro/agents/<id>.md", ""),
              ("mcp", NATIVE, ".kiro/mcp.json", ""),
              ("hooks", NATIVE, ".kiro/hooks.json", "")),
        _plan_kiro),
    "claude-code": EmitterSpec(
        "claude-code", "Claude Code", "builtin",
        _caps(("rules", NATIVE, "CLAUDE.md", "Rules section"),
              ("prompts", NATIVE, "CLAUDE.md", "Prompts section"),
              ("skills", NATIVE, ".claude/skills/<id>/SKILL.md", ""),
              ("agents", NATIVE, ".claude/agents/<id>.md", ""),
              ("mcp", NATIVE, ".mcp.json", ""),
              ("hooks", NATIVE, ".claude/settings.json", "")),
        _plan_claude),
    "opencode": EmitterSpec(
        "opencode", "OpenCode", "builtin",
        _caps(("rules", NATIVE, "AGENTS.md", "Rules section"),
              ("prompts", NATIVE, "AGENTS.md", "Prompts section"),
              ("skills", NATIVE, ".opencode/skills/<id>.md", ""),
              ("agents", NATIVE, ".opencode/agents/<id>.md", ""),
              ("mcp", NATIVE, "opencode.json", "mcp key"),
              ("hooks", NATIVE, "opencode.json", "hooks key")),
        _plan_opencode),
    "codex": EmitterSpec(
        "codex", "Codex", "builtin",
        _caps(("rules", NATIVE, "AGENTS.md", "Rules section"),
              ("prompts", NATIVE, "AGENTS.md", "Prompts section"),
              ("skills", NATIVE, "codex/skills/<id>.md", ""),
              ("agents", NATIVE, "codex/agents/<id>.md", ""),
              ("mcp", NATIVE, "codex/mcp.json", ""),
              ("hooks", UNSUPPORTED, "", "no hook concept")),
        _plan_codex),
    "roo": EmitterSpec(
        "roo", "Roo", "builtin",
        _caps(("rules", NATIVE, ".roo/rules/<id>.md", ""),
              ("prompts", NATIVE, ".roo/rules/<id>.md", ""),
              ("skills", NATIVE, ".roo/skills/<id>.md", ""),
              ("agents", NATIVE, ".roo/agents/<id>.md", ""),
              ("mcp", NATIVE, ".roo/mcp.json", ""),
              ("hooks", UNSUPPORTED, "", "no hook concept")),
        _plan_roo),
    "cursor": EmitterSpec(
        "cursor", "Cursor", "builtin",
        _caps(("rules", NATIVE, ".cursor/rules/<id>.mdc", ""),
              ("prompts", UNSUPPORTED, "",
               "Cursor has no prompt/command concept"),
              ("skills", DEGRADED, ".cursor/rules/skill-<id>.mdc",
               "emitted as a glob-attached rule"),
              ("agents", DEGRADED, ".cursor/rules/agent-<id>.mdc",
               "emitted as an always-apply rule"),
              ("mcp", NATIVE, ".cursor/mcp.json", ""),
              ("hooks", NATIVE, ".cursor/hooks.json", "")),
        _plan_cursor),
    "gemini-cli": EmitterSpec(
        "gemini-cli", "Gemini CLI", "builtin",
        _caps(("rules", NATIVE, "GEMINI.md", "section per rule"),
              ("prompts", DEGRADED, ".gemini/commands/<id>.md",
               "emitted as custom commands"),
              ("skills", NATIVE, ".agents/skills/<id>/SKILL.md", ""),
              ("agents", UNSUPPORTED, "", "no agent concept"),
              ("mcp", NATIVE, ".gemini/settings.json", "mcpServers key"),
              ("hooks", UNSUPPORTED, "", "no hook concept")),
        _plan_gemini),
    "cline": EmitterSpec(
        "cline", "Cline", "builtin",
        _caps(("rules", NATIVE, ".clinerules/<id>.md", "one file per rule"),
              ("prompts", DEGRADED, ".clinerules/workflows/<id>.md",
               "emitted as Cline workflows"),
              ("skills", NATIVE, ".cline/skills/<id>/SKILL.md", ""),
              ("agents", DEGRADED, ".clinerules/agent-<id>.md",
               "no agent concept — emitted as a rule"),
              ("mcp", UNSUPPORTED, "",
               "MCP settings are global (~/.cline/mcp_settings.json)"),
              ("hooks", UNSUPPORTED, "", "no hook concept")),
        _plan_cline),
}


def custom_spec(rec):
    """A user-defined harness: the universal plan shape at the harness's
    own file names — form entry, zero code."""
    rules_file = rec.get("rules_file") or (
        "%s.md" % rec["id"].replace(".", "-").upper())
    skills_dir = rec.get("skills_dir") or ".agents/skills"
    mcp_file = rec.get("mcp_file") or "mcp.json"
    return EmitterSpec(
        rec["id"], rec.get("name") or rec["id"], "custom",
        _caps(("rules", NATIVE, rules_file, "section"),
              ("prompts", NATIVE, rules_file, "section"),
              ("skills", NATIVE, "%s/<id>.md" % skills_dir, ""),
              ("agents", DEGRADED, "%s/<id>.md" % skills_dir,
               "emitted as skill files"),
              ("mcp", NATIVE, mcp_file, ""),
              ("hooks", DEGRADED, "%s/<id>.md" % skills_dir,
               "emitted as skill files")),
        make_universal(rules_file, skills_dir, mcp_file,
                       emitter_id=rec["id"]),
        config={"rules_file": rules_file, "skills_dir": skills_dir,
                "mcp_file": mcp_file})


def specs_for(doc):
    """The effective harness registry: built-ins + the store's custom
    harnesses. Custom ids may not shadow a built-in (harnesses.py refuses)."""
    out = dict(BUILTINS)
    for rec in (doc.get("harnesses") or {}).values():
        out[rec["id"]] = custom_spec(rec)
    return out


def list_harnesses(doc):
    """Public registry view — what GET /harnesses returns."""
    return [s.public() for s in specs_for(doc).values()]


def _for_harness(items, harness):
    """Item targeting filter (canonical-model §2.1): an item with a
    non-empty ``harnesses`` list only goes to the harnesses it names;
    absent/empty means 'all harnesses'."""
    return [i for i in items
            if not i.get("harnesses") or harness in i["harnesses"]]


def plan_for(doc, proj, data_dir, harnesses=None):
    """Doc-based plan core: loadout + target harnesses → file plan.
    Targets default to the project's own ``harnesses`` selection — the
    project is the first-class citizen; an explicit argument overrides.
    Pure over ``doc`` (never touches the store): safe to call inside a
    ``store.save`` mutate."""
    lo = doc["library"]["loadouts"].get(proj["loadout"].get("ref", "core"))
    if not lo:
        raise ValueError("no such loadout: %s" % proj["loadout"].get("ref"))
    items = library.resolve_loadout(doc, lo)
    targets = harnesses or proj.get("harnesses") or ["universal"]
    specs = specs_for(doc)
    plan = []
    for h in targets:
        if h not in specs:
            raise ValueError("unknown harness: %s" % h)
        plan.extend(specs[h].plan(_for_harness(items, h), data_dir))
    return {"project": proj["id"], "loadout": lo["id"],
            "harnesses": targets, "items": len(items), "files": plan}


def generate_preview(store, data_dir, project, harnesses=None):
    """loadout + target harnesses → file plan (exactly what lands where).
    Targets default to the project's own ``harnesses`` selection — the
    project is the first-class citizen; an explicit argument overrides."""
    doc = store.load()
    proj = doc["projects"].get(project)
    if not proj:
        raise ValueError("no such project: %s" % project)
    return plan_for(doc, proj, data_dir, harnesses)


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
