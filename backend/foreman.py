"""The Foreman — a chat-driven operator for the SI Workbench.

The chat tab POSTs {"message": "..."} to /chat. This module appends the user
message to the stored conversation, runs a tool-calling loop against the
configured provider (settings.workflow.model / .infer), and executes tools by
calling the workbench's own route table (api.dispatch) in-process — so the
foreman drives exactly the same surface the forms do. The conversation
persists in the store under doc["chat"]; the system prompt is rebuilt every
turn and never stored.

Stdlib only. Never manages the provider (PLAN §9): it only calls it.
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
- projects (code repos / work sites)
- beads: work items in a lease ledger (claim takes a lease, heartbeat renews
  it, release gives it back; a locked 3-leg gate merges a bead: PR merged +
  CI green + human approval)
- learnings attached to beads
- a component library with loadouts
- resumable workflow runs

Rules of the site:
- Read state with tools before you act; never guess ids.
- Do only what the operator asks. If a request is ambiguous, ask first.
- You can ask questions: the operator replies in this same chat window,
  in a later turn. If a value you need is missing (a project's GitHub
  owner/repo, a local folder, a branch), ask for it, wait for the answer,
  then set it and carry on. Never send the operator to a form in the UI
  when you have a tool that does the job.
- A project record is patchable in place. create_project rejecting an
  existing id ("already exists") is not a dead end: use update_project to
  set the missing fields (owner, repo, path, baseline, crew), then re-run
  the step that needed them.
- The approve actions (bead approve, workflow approve) carry HUMAN approval.
  Only call them when the operator explicitly says to approve.
- Removing a project is fine; deleting its local files is not. Never pass
  delete_files=true unless the operator explicitly says the files should go
  too — and name the folder you are about to wipe before you do it.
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
        "Snapshot of the whole workbench: project ids, bead state counts, "
        "open claims, ready beads, recent runs, and the model in use.",
        {}),
    _fn("list_projects", "List all projects.", {}),
    _fn("get_project", "One project's full record.",
        {"project": _S}, ("project",)),
    _fn("create_project",
        "Create a project (id is derived from the name). With no owner "
        "given, the settings default owner (github.default_owner) is used "
        "when set.",
        {"name": _S, "owner": _S, "repo": _S, "path": _S, "type": _S},
        ("name",)),
    _fn("github_identity",
        "Discover the authenticated GitHub user and the organisations they "
        "belong to, using the stored token (read-only; needs a token).", {}),
    _fn("update_project",
        "Merge fields into an existing project record (path, owner, repo, "
        "baseline, crew). Fixes a project in place — this is how you recover "
        "when create_project says 'already exists': ask the operator for the "
        "missing owner/repo, set them here, then re-run the setup step. "
        "Never delete/recreate.",
        {"project": _S, "path": _S, "owner": _S, "repo": _S,
         "baseline": _S, "crew": _S},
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
    _fn("list_beads", "Work items (beads), optionally filtered by project.",
        {"project": _S}),
    _fn("bead_action",
        "Act on a bead. claim takes a lease, heartbeat renews it, release "
        "gives it back, approve records the human approval leg (only on "
        "explicit operator instruction).",
        {"project": _S, "bead": _S,
         "action": {"type": "string",
                    "enum": ["claim", "release", "heartbeat", "approve"]}},
        ("bead", "action")),
    _fn("add_learning", "Record a learning on a bead.",
        {"project": _S, "bead": _S, "text": _S}, ("bead", "text")),
    _fn("list_learnings", "All recorded learnings, optionally by project.",
        {"project": _S}),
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
    _fn("update_settings",
        "Merge a patch into settings, e.g. {\"ledger\": "
        "{\"poll_minutes\": 10}}. Top-level keys merge section-wise.",
        {"patch": {"type": "object"}}, ("patch",)),
    _fn("list_models", "Models the configured provider serves right now.", {}),
    _fn("sync_issues",
        "Sync github issues into the project bridge.", {"project": _S}),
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
                         "Settings → Workflow")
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
        _, beads = dispatch("GET", "/ledger/beads")
        _, claims = dispatch("GET", "/fleet/claims")
        _, ready = dispatch("GET", "/ledger/ready")
        _, runs = dispatch("GET", "/workflow/runs")
        states = {}
        for b in beads or []:
            states[b.get("state", "?")] = states.get(b.get("state", "?"), 0) + 1
        ws = (settings or {}).get("workflow") or {}
        return 200, {
            "projects": [p.get("id") for p in projects or []],
            "bead_states": states,
            "claims": [b.get("id") for b in claims or []],
            "ready": [b.get("id") for b in ready or []][:20],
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
        return dispatch("POST", "/projects", spec)
    if name == "github_identity":
        return dispatch("GET", "/github/identity")
    if name == "update_project":
        pid = a.get("project") or ""
        if not pid:
            return 400, {"error": "project required"}
        patch = {k: a[k] for k in ("path", "owner", "repo", "baseline", "crew")
                 if a.get(k) is not None}
        if not patch:
            return 400, {"error": "nothing to update "
                                  "(path/owner/repo/baseline/crew)"}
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
    if name == "list_beads":
        return dispatch("GET", "/ledger/beads" + qs)
    if name == "bead_action":
        bead = a.get("bead") or ""
        action = a.get("action") or ""
        routes = {"claim": "/ledger/claim", "release": "/ledger/release",
                  "heartbeat": "/ledger/heartbeat", "approve": "/ledger/approve"}
        if action not in routes:
            return 400, {"error": "action must be one of "
                                  "claim|release|heartbeat|approve"}
        if not bead:
            return 400, {"error": "bead required"}
        return dispatch("POST", routes[action],
                        {"project": proj or None, "bead": bead, "by": "foreman"})
    if name == "add_learning":
        if not a.get("bead") or not a.get("text"):
            return 400, {"error": "bead and text required"}
        return dispatch("POST", "/ledger/learn",
                        {"project": proj or None, "bead": a.get("bead"),
                         "text": a.get("text")})
    if name == "list_learnings":
        return dispatch("GET", "/ledger/learnings" + qs)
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
    if name == "update_settings":
        patch = a.get("patch")
        if not isinstance(patch, dict) or not patch:
            return 400, {"error": "patch must be a non-empty object"}
        return dispatch("POST", "/settings", patch)
    if name == "list_models":
        return dispatch("GET", "/models")
    if name == "sync_issues":
        return dispatch("POST", "/issues/bridge/sync",
                        {"project": proj or None})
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
