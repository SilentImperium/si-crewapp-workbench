"""The Foreman — a chat-driven operator for the SI Workbench.

The chat tab POSTs {"message": "..."} to /chat. This module appends the user
message to the stored conversation, runs a tool-calling loop against the
configured provider (settings.workflow.model / .infer), and executes tools by
calling the workbench's own route table (api.dispatch) in-process — so the
foreman drives exactly the same surface the forms do. The conversation
persists in the store under doc["chat"]; the system prompt is rebuilt every
turn and never stored.

Stdlib only. Never manages the provider: it only calls it.
"""
import json
import time
import urllib.error
import urllib.parse
import urllib.request

import workflow

MAX_ROUNDS = 6           # provider round-trips per user message
MAX_STORED = 80          # messages kept in the store
MAX_CONTEXT = 36         # messages sent to the provider (plus the system)
MAX_TOOL_RESULT = 3000   # chars of tool output fed back to the model
COMPLETE_TIMEOUT = 120   # seconds per provider call

SYSTEM = """\
You are the Foreman of the SI Workbench: the site foreman for the SI crew's
work orders. You talk to the human operator in a chat window and you can act
on the workbench directly through your tools.

The workbench tracks:
- projects (code repos / work sites) — the first-class citizens. Each
  project carries its own loadout reference, its target harnesses, and an
  OPTIONAL provisioning config (config-emit / aidlc / gas-city; null =
  unprovisioned). Setup pipeline: git baseline, Issue Radar connection;
  dependency chips reflect live state. Provisioning is NOT a pipeline
  step — it is config you run on demand (run_provision).
- a component library with loadouts, and harness config generation from it
- a harness registry: built-ins (universal, kiro, claude-code, opencode,
  codex, roo, cursor, gemini-cli, cline) are fixed; custom harnesses are
  CRUD-able
  (universal plan shape at the harness's own file names)
- resumable workflow runs

Issue execution is NOT here: issues live in Kiro Crew with Issue Radar
watching them. The workbench reads Issue Radar's registry live; its
writes are repo registration + crew creation there (locked, additive,
live-verified), and — on an explicit instruction — deregistration (removes
only this project's row) and crew retirement (sets retired_at; the record
stays on disk). It never edits or removes Issue Radar's other rows.

Rules of the site:
- Read state with tools before you act; never guess ids. get_console is
  the whole project in one fetch (pipeline, git, intel, radar,
  provisioning); get_intel is the bounded scan on its own.
- Issue Radar registration is one click (register_radar): locked,
  additive, live-verified. It needs the record's owner + repo — ask for
  them if missing, then register.
- Do only what the operator asks. If a request is ambiguous, ask first.
- You can ask questions: the operator replies in this same chat window,
  in a later turn. If a value you need is missing (a project's GitHub
  owner/repo, a local folder, a branch), ask for it, wait for the answer,
  then set it and carry on. Never send the operator to a form in the UI
  when you have a tool that does the job.
- A project record is patchable in place. create_project rejecting an
  existing id ("already exists") is not a dead end: use update_project to
  set the missing fields (owner, repo, path, baseline, crew), then re-run
  the step that needed them. The same patch carries harnesses (the target
  harness ids) and provisioning.
- Provisioning rules (read these before you act):
  - provisioning null means unprovisioned — that is a valid state, never
    "fix" it by inventing an approach the operator did not ask for.
  - gas-city is mutually exclusive with Issue Radar: the live check
    decides. A radar-connected project REFUSES the gas-city run; offer
    config-emit or aidlc instead.
  - aidlc deploys only from the project's own source (a git repo or a
    local path) — there is no global default; without a source the run
    fails with a clear note.
  - provisioning is run on demand with run_provision (it is not a setup
    step). It is live-verified (hash drift detection); get_provision
    shows the truth, never a stale "done".
- Harness registry rules: built-in ids may never be shadowed, and
  built-ins can't be edited or deleted — the tools say so when you try.
  Custom harnesses are workbench configuration, not library items.
- Generation: preview shows exactly what lands where; run writes the
  files and git-commits them into the project repo. Targets default to
  the project's own harnesses; pass harnesses only for a one-off.
- The workflow approve action carries HUMAN approval. Only call it when
  the operator explicitly says to approve.
- Removing a project is fine; deleting its local files is not. Never pass
  delete_files=true unless the operator explicitly says the files should go
  too — and name the folder you are about to wipe before you do it.
- Deregister (deregister_project) is the polite exit: it removes the
  project from the workbench registry, removes its row from Issue Radar,
  and retires its crews (records kept on disk). The local folder is never
  touched. Only on explicit operator instruction — name the project first.
- Report what you did: ids, states, and errors verbatim.
- If a tool fails, read the error, correct the cause, and retry at most once.
- Be terse and direct like a good foreman. No filler, no cheerleading.
"""


def _fn(name, description, properties, required=()):
    return {"type": "function", "function": {
        "name": name,
        "description": description,
        "parameters": {
            "type": "object",
            "properties": properties,
            "required": list(required),
        },
    }}


_S = {"type": "string"}
TOOLS = [
    _fn("get_overview",
        "Snapshot of the whole workbench: project ids, recent runs, and "
        "the model in use.",
        {}),
    _fn("list_projects", "List all projects.", {}),
    _fn("get_project", "One project's full record.",
        {"project": _S}, ("project",)),
    _fn("create_project",
        "Create a project (id is derived from the name). With no owner "
        "given, the settings default owner (github.default_owner) is used "
        "when set. Optional: harnesses (target harness ids) and "
        "provisioning ({approach: config-emit|aidlc|gas-city, source?}).",
        {"name": _S, "owner": _S, "repo": _S, "path": _S, "type": _S,
         "harnesses": {"type": "array", "items": _S},
         "provisioning": {"type": "object"}},
        ("name",)),
    _fn("github_identity",
        "Discover the authenticated GitHub user and the organisations they "
        "belong to, using the stored token (read-only; needs a token).", {}),
    _fn("update_project",
        "Merge fields into an existing project record (path, owner, repo, "
        "baseline, crew, harnesses, provisioning). Fixes a project in place "
        "— this is how you recover when create_project says 'already "
        "exists': ask the operator for the missing owner/repo, set them "
        "here, then re-run the setup step. harnesses: null removes them "
        "(falls back to universal); provisioning: null un-provisions. "
        "Never delete/recreate.",
        {"project": _S, "path": _S, "owner": _S, "repo": _S,
         "baseline": _S, "crew": _S,
         "harnesses": {"type": "array", "items": _S},
         "provisioning": {"type": "object"}},
        ("project",)),
    _fn("import_project",
        "Import a local folder as a project: detects git/origin/radar state, "
        "git-inits a plain folder so the setup pipeline can run, and plans "
        "only the missing steps.",
        {"path": _S}, ("path",)),
    _fn("remove_project",
        "Remove a project from the workbench. Its local folder is KEPT by "
        "default; delete_files=true wipes the folder too — irreversible, so "
        "only on explicit operator instruction.",
        {"project": _S, "delete_files": {"type": "boolean"}}, ("project",)),
    _fn("deregister_project",
        "Take a project out of circulation: removes it from the workbench "
        "registry, removes its row from Issue Radar's registry, and retires "
        "its crews (records kept on disk, hidden from the crew list). The "
        "local folder is NEVER touched. Only on explicit operator "
        "instruction.",
        {"project": _S}, ("project",)),
    _fn("start_workflow",
        "Start a workflow run for a project (needs a saved graph).",
        {"project": _S}),
    _fn("step_workflow", "Advance a run one resumable execution pass.",
        {"run": _S}, ("run",)),
    _fn("approve_workflow",
        "Record human approval on a workflow run — only on explicit "
        "operator instruction.",
        {"run": _S}, ("run",)),
    _fn("list_runs", "Workflow runs, optionally by project.",
        {"project": _S}),
    _fn("setup_step", "Run one project setup step.",
        {"project": _S, "step": _S}, ("project", "step")),
    _fn("list_harnesses",
        "The harness registry: built-ins + custom harnesses (id, name, "
        "kind, capabilities).", {}),
    _fn("add_harness",
        "Add a custom harness — the universal plan shape at the harness's "
        "own file names (form entry, zero code). id is optional (derived "
        "from name); built-in ids may never be shadowed.",
        {"name": _S, "id": _S, "rules_file": _S, "skills_dir": _S,
         "mcp_file": _S}, ("name",)),
    _fn("edit_harness",
        "Edit a custom harness (name, rules_file, skills_dir, mcp_file). "
        "Built-ins are not editable.",
        {"id": _S, "name": _S, "rules_file": _S, "skills_dir": _S,
         "mcp_file": _S}, ("id",)),
    _fn("delete_harness",
        "Delete a custom harness. Built-ins are not deletable.",
        {"id": _S}, ("id",)),
    _fn("get_provision",
        "A project's provisioning detail: configured approach + live "
        "status (unprovisioned | needs-run | done | failed), note, and "
        "meta summary when one exists. Always live — never stale.",
        {"project": _S}, ("project",)),
    _fn("run_provision",
        "Run the project's configured provisioning approach (config-emit | "
        "aidlc | gas-city). null config = an honest unprovisioned note; "
        "gas-city is gated on the live radar check. Returns {status, note}.",
        {"project": _S}, ("project",)),
    _fn("list_loadouts", "Loadouts with their resolved item ids.", {}),
    _fn("assign_loadout",
        "Assign a loadout to a project (the project's loadout reference).",
        {"project": _S, "loadout": _S}, ("project", "loadout")),
    _fn("generate_preview",
        "File plan for a project's loadout composed into harness-specific "
        "files. Targets default to the project's own harnesses; pass "
        "harnesses only for a one-off run.",
        {"project": _S, "harnesses": {"type": "array", "items": _S}},
        ("project",)),
    _fn("generate_run",
        "Write the generation plan into the project folder and git-commit "
        "it. Targets default to the project's own harnesses.",
        {"project": _S, "harnesses": {"type": "array", "items": _S}},
        ("project",)),
    _fn("register_radar",
        "One-click Issue Radar registration for a project (owner + repo "
        "must be on the record): locked, additive, live-verified write "
        "into Issue Radar's registry — never touches other rows.",
        {"project": _S}, ("project",)),
    _fn("get_console",
        "The one-page project console in one fetch: live-verified "
        "pipeline, git + harness facts, bounded intel scan, Issue Radar "
        "registry/crews, provisioning detail.",
        {"project": _S}, ("project",)),
    _fn("get_intel",
        "Bounded project intelligence only — file walk count, top-level "
        "entries, extension census, ecosystems (aidlc / beads / gas "
        "city). The intel section of the console, without the rest.",
        {"project": _S}, ("project",)),
    _fn("update_settings",
        "Merge a patch into settings, e.g. {\"github\": "
        "{\"default_owner\": \"acme\"}}. Top-level keys merge section-wise.",
        {"patch": {"type": "object"}}, ("patch",)),
    _fn("list_models", "Models the configured provider serves right now.", {}),
]


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _model_and_infer(store):
    doc = store.load()
    ws = doc.get("settings", {}).get("workflow") or {}
    model = (ws.get("model") or "").strip()
    infer = workflow._infer_url(doc)
    if not model:
        # nothing configured: fall back to the first model the provider serves
        try:
            listed = workflow.list_models(store)
            models = listed.get("models") or []
            if models:
                model = models[0]["id"]
        except RuntimeError:
            pass
    if not model:
        raise ValueError("no model configured — pick one in "
                         "Settings → AI Agent Endpoint Settings")
    return model, infer


def _append(store, messages):
    def mut(doc):
        ch = doc.setdefault("chat", {})
        msgs = ch.setdefault("messages", [])
        msgs.extend(messages)
        if len(msgs) > MAX_STORED:
            del msgs[:len(msgs) - MAX_STORED]
    store.save(mut)


def get_messages(store):
    return {"messages": store.load().get("chat", {}).get("messages", [])}


def clear(store):
    def mut(doc):
        doc["chat"] = {"messages": []}
    store.save(mut)
    return {"ok": True}


def _safe_context(stored):
    """Tail of the conversation for the provider. Never start on an orphan
    tool result (its assistant message was trimmed away); tool results always
    immediately follow their assistant message, so starting on an assistant
    with tool_calls is safe."""
    tail = stored[-MAX_CONTEXT:]
    while tail and tail[0].get("role") == "tool":
        tail = tail[1:]
    return tail


def _read_err(err):
    try:
        return err.read().decode("utf-8", "replace")[:400]
    except Exception:  # noqa: BLE001
        return ""


def _looks_like_tool_issue(err):
    """True when an HTTPError says the provider chokes on the tools
    parameter — then the turn degrades to plain chat instead of failing."""
    if err.code not in (400, 404, 415, 422, 501):
        return False
    txt = _read_err(err).lower()
    return any(k in txt for k in ("tool", "function", "tool_choice"))


def _complete(infer, model, messages, tools):
    """One /v1/chat/completions call; returns the assistant message dict."""
    payload = {"model": model, "messages": messages}
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    req = urllib.request.Request(
        infer + "/v1/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json",
                 "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=COMPLETE_TIMEOUT) as r:
        res = json.loads(r.read())
    choices = res.get("choices") or []
    if not choices:
        raise RuntimeError("provider returned no choices")
    return choices[0].get("message") or {}


def _execute(name, args, dispatch):
    """Map one tool call onto the workbench route table. Returns
    (status, payload) straight from api.dispatch."""
    a = args or {}
    proj = a.get("project") or ""
    qs = ("?project=" + urllib.parse.quote(proj)) if proj else ""

    if name == "get_overview":
        _, settings = dispatch("GET", "/settings")
        _, projects = dispatch("GET", "/projects")
        _, runs = dispatch("GET", "/workflow/runs")
        ws = (settings or {}).get("workflow") or {}
        return 200, {
            "projects": [p.get("id") for p in projects or []],
            "runs": [{"id": r.get("id"), "status": r.get("status")}
                     for r in (runs or [])][-10:],
            "model": ws.get("model"),
        }
    if name == "list_projects":
        return dispatch("GET", "/projects")
    if name == "get_project":
        pid = a.get("project") or ""
        if not pid:
            return 400, {"error": "project required"}
        return dispatch("GET", "/projects/" + urllib.parse.quote(pid))
    if name == "create_project":
        spec = {k: a[k] for k in ("name", "owner", "repo", "path", "type")
                if a.get(k)}
        if a.get("harnesses"):
            spec["harnesses"] = a["harnesses"]
        if a.get("provisioning"):
            spec["provisioning"] = a["provisioning"]
        return dispatch("POST", "/projects", spec)
    if name == "github_identity":
        return dispatch("GET", "/github/identity")
    if name == "update_project":
        pid = a.get("project") or ""
        if not pid:
            return 400, {"error": "project required"}
        patch = {k: a[k] for k in ("path", "owner", "repo", "baseline", "crew")
                 if a.get(k) is not None}
        # explicit nulls are meaningful: harnesses null -> universal default,
        # provisioning null -> un-provisioned. Only keys present in the call
        # ride along.
        if "harnesses" in a:
            patch["harnesses"] = a["harnesses"]
        if "provisioning" in a:
            patch["provisioning"] = a["provisioning"]
        if not patch:
            return 400, {"error": "nothing to update "
                                  "(path/owner/repo/baseline/crew/"
                                  "harnesses/provisioning)"}
        return dispatch("POST",
                        "/projects/%s/update" % urllib.parse.quote(pid), patch)
    if name == "import_project":
        fpath = a.get("path") or ""
        if not fpath:
            return 400, {"error": "path required"}
        return dispatch("POST", "/projects/import", {"path": fpath})
    if name == "remove_project":
        pid = a.get("project") or ""
        if not pid:
            return 400, {"error": "project required"}
        return dispatch("POST",
                        "/projects/%s/remove" % urllib.parse.quote(pid),
                        {"delete_files": bool(a.get("delete_files"))})
    if name == "deregister_project":
        pid = a.get("project") or ""
        if not pid:
            return 400, {"error": "project required"}
        return dispatch("POST",
                        "/projects/%s/deregister" % urllib.parse.quote(pid),
                        {})
    if name == "start_workflow":
        return dispatch("POST", "/workflow/start", {"project": proj or None})
    if name == "step_workflow":
        if not a.get("run"):
            return 400, {"error": "run required"}
        return dispatch("POST", "/workflow/step", {"run": a.get("run")})
    if name == "approve_workflow":
        if not a.get("run"):
            return 400, {"error": "run required"}
        return dispatch("POST", "/workflow/approve",
                        {"run": a.get("run"), "by": "foreman"})
    if name == "list_runs":
        return dispatch("GET", "/workflow/runs" + qs)
    if name == "setup_step":
        pid = a.get("project") or ""
        if not pid or not a.get("step"):
            return 400, {"error": "project and step required"}
        return dispatch("POST",
                        "/projects/%s/setup/run" % urllib.parse.quote(pid),
                        {"step": a.get("step")})
    if name == "list_harnesses":
        return dispatch("GET", "/harnesses")
    if name == "add_harness":
        if not (a.get("name") or "").strip():
            return 400, {"error": "name required"}
        body = {k: a[k] for k in ("name", "id", "rules_file", "skills_dir",
                                  "mcp_file") if a.get(k)}
        return dispatch("POST", "/harnesses", body)
    if name == "edit_harness":
        hid = a.get("id") or ""
        if not hid:
            return 400, {"error": "id required"}
        body = {k: a[k] for k in ("name", "rules_file", "skills_dir",
                                  "mcp_file") if a.get(k) is not None}
        if not body:
            return 400, {"error": "nothing to edit (name/rules_file/"
                                  "skills_dir/mcp_file)"}
        return dispatch("POST", "/harnesses/" + urllib.parse.quote(hid), body)
    if name == "delete_harness":
        hid = a.get("id") or ""
        if not hid:
            return 400, {"error": "id required"}
        return dispatch("DELETE", "/harnesses/" + urllib.parse.quote(hid))
    if name == "get_provision":
        pid = a.get("project") or ""
        if not pid:
            return 400, {"error": "project required"}
        return dispatch("GET",
                        "/projects/%s/provision" % urllib.parse.quote(pid))
    if name == "run_provision":
        pid = a.get("project") or ""
        if not pid:
            return 400, {"error": "project required"}
        return dispatch("POST",
                        "/projects/%s/provision/run"
                        % urllib.parse.quote(pid), None)
    if name == "list_loadouts":
        return dispatch("GET", "/loadouts")
    if name == "assign_loadout":
        pid = a.get("project") or ""
        lid = a.get("loadout") or ""
        if not pid or not lid:
            return 400, {"error": "project and loadout required"}
        return dispatch("POST",
                        "/loadouts/%s/assign" % urllib.parse.quote(lid),
                        {"project": pid})
    if name == "generate_preview":
        pid = a.get("project") or ""
        if not pid:
            return 400, {"error": "project required"}
        body = {"project": pid}
        if a.get("harnesses"):
            body["harnesses"] = a["harnesses"]
        return dispatch("POST", "/generate/preview", body)
    if name == "generate_run":
        pid = a.get("project") or ""
        if not pid:
            return 400, {"error": "project required"}
        body = {"project": pid}
        if a.get("harnesses"):
            body["harnesses"] = a["harnesses"]
        return dispatch("POST", "/generate/run", body)
    if name == "register_radar":
        pid = a.get("project") or ""
        if not pid:
            return 400, {"error": "project required"}
        return dispatch("POST",
                        "/projects/%s/radar/register"
                        % urllib.parse.quote(pid), None)
    if name == "get_console":
        pid = a.get("project") or ""
        if not pid:
            return 400, {"error": "project required"}
        return dispatch("GET",
                        "/projects/%s/console" % urllib.parse.quote(pid))
    if name == "get_intel":
        pid = a.get("project") or ""
        if not pid:
            return 400, {"error": "project required"}
        st, payload = dispatch(
            "GET", "/projects/%s/console" % urllib.parse.quote(pid))
        # the intel section on its own: bounded scan without the whole
        # console payload riding through the model
        return (200, payload.get("intel")) if st == 200 else (st, payload)
    if name == "update_settings":
        patch = a.get("patch")
        if not isinstance(patch, dict) or not patch:
            return 400, {"error": "patch must be a non-empty object"}
        return dispatch("POST", "/settings", patch)
    if name == "list_models":
        return dispatch("GET", "/models")
    return 400, {"error": "unknown tool: %s" % name}


def handle(store, body, dispatch):
    """One chat turn: append the user message, run the tool loop, persist.

    Returns {messages, reply, model, source, tools, rounds}. A provider that
    rejects the tools parameter degrades to plain chat (tools=False) rather
    than failing the turn.
    """
    message = (body or {}).get("message")
    if not (message or "").strip():
        raise ValueError("message required")
    model, infer = _model_and_infer(store)
    _append(store, [{"role": "user", "content": message.strip()}])

    stored = store.load().get("chat", {}).get("messages", [])
    ctx = [{"role": "system", "content": SYSTEM}] + _safe_context(stored)

    tools_ok = True
    rounds = 0
    final = None
    while rounds < MAX_ROUNDS:
        rounds += 1
        try:
            msg = _complete(infer, model, ctx, TOOLS if tools_ok else None)
        except urllib.error.HTTPError as e:
            if tools_ok and _looks_like_tool_issue(e):
                tools_ok = False  # provider has no tool calling: plain chat
                continue
            raise RuntimeError("provider error %s: %s" % (e.code, _read_err(e)))
        except urllib.error.URLError as e:
            raise RuntimeError("cannot reach the inference server at %s (%s)"
                               % (infer, getattr(e, "reason", e)))
        ctx.append(msg)
        calls = msg.get("tool_calls") or []
        if not calls:
            final = msg.get("content") or ""
            _append(store, [msg])
            break
        batch = [msg]
        for tc in calls:
            fn = tc.get("function") or {}
            name = fn.get("name") or ""
            try:
                args = json.loads(fn.get("arguments") or "{}")
                if not isinstance(args, dict):
                    raise ValueError("arguments must be a JSON object")
                status, payload = _execute(name, args, dispatch)
            except (ValueError, TypeError) as e:
                status, payload = 400, {"error": "bad tool call: %s" % e}
            except Exception as e:  # noqa: BLE001 — a broken tool must not
                # kill the turn; the model sees the error and can recover
                status, payload = 500, {"error": "%s: %s" % (type(e).__name__, e)}
            result = {"ok": status < 400, "status": status}
            result["result" if status < 400 else "error"] = payload
            tool_msg = {"role": "tool", "tool_call_id": tc.get("id"),
                        "content": json.dumps(result)[:MAX_TOOL_RESULT]}
            batch.append(tool_msg)
            ctx.append(tool_msg)
        _append(store, batch)  # assistant + its tool results, atomically

    if final is None:
        final = "(stopped after %d tool rounds without a final answer)" % rounds
        _append(store, [{"role": "assistant", "content": final}])
    return {
        "messages": store.load().get("chat", {}).get("messages", []),
        "reply": final,
        "model": model,
        "source": infer,
        "tools": tools_ok,
        "rounds": rounds,
    }
