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
  project carries its GitHub owner/repo, its local folder, and its target
  harnesses. Setup pipeline: git baseline, Issue Radar connection; the
  dependency chips reflect live state.
- a harness registry: built-ins (universal, kiro, claude-code, opencode,
  codex, roo, cursor, gemini-cli, cline) are fixed; custom harnesses are
  managed in Settings
- a component library (items + loadouts) in its own tab, versioned as a
  git repo

Issue execution is NOT here: issues live in Kiro Crew with Issue Radar
watching them. The workbench reads Issue Radar's registry live; its
writes are repo registration + crew creation there (locked, additive,
live-verified). It never edits or removes Issue Radar's other rows.

Rules of the site:
- Read state with tools before you act; never guess ids. get_console is
  the whole project in one fetch: live-verified pipeline, git + harness
  facts, Issue Radar registry and crews.
- Issue Radar registration is one click (register_radar): locked,
  additive, live-verified. It needs the record's owner + repo — ask for
  them if missing, then register.
- Do only what the operator asks. If a request is ambiguous, ask first.
- You can ask questions: the operator replies in this same chat window,
  in a later turn. If a value you need is missing (a project's GitHub
  owner/repo, a local folder, a branch), ask for it, wait for the answer,
  then set it and carry on.
- A project record is patchable in place (update_project): set the
  missing fields (owner, repo, path, baseline, crew, harnesses), then
  re-run the setup step that needed them.
- The setup pipeline runs one step at a time (setup_step): git-baseline,
  then radar-onboard. The console shows what is done and what waits.
- Minting and retiring projects is the Stable project list's job: you
  read and patch records, you do not create or remove them.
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
    _fn("list_projects", "List all projects.", {}),
    _fn("get_project", "One project's full record.",
        {"project": _S}, ("project",)),
    _fn("update_project",
        "Merge fields into an existing project record (path, owner, repo, "
        "baseline, crew, harnesses). Fixes a project in place — set the "
        "missing fields, then re-run the setup step that needed them. "
        "harnesses: null removes them (falls back to universal). Never "
        "delete/recreate.",
        {"project": _S, "path": _S, "owner": _S, "repo": _S,
         "baseline": _S, "crew": _S,
         "harnesses": {"type": "array", "items": _S}},
        ("project",)),
    _fn("setup_step", "Run one project setup step (git-baseline, "
        "radar-onboard).",
        {"project": _S, "step": _S}, ("project", "step")),
    _fn("register_radar",
        "One-click Issue Radar registration for a project (owner + repo "
        "must be on the record): locked, additive, live-verified write "
        "into Issue Radar's registry — never touches other rows.",
        {"project": _S}, ("project",)),
    _fn("get_console",
        "The one-page project console in one fetch: live-verified "
        "pipeline, git + harness facts, Issue Radar registry/crews.",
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

    if name == "list_projects":
        return dispatch("GET", "/projects")
    if name == "get_project":
        pid = a.get("project") or ""
        if not pid:
            return 400, {"error": "project required"}
        return dispatch("GET", "/projects/" + urllib.parse.quote(pid))
    if name == "update_project":
        pid = a.get("project") or ""
        if not pid:
            return 400, {"error": "project required"}
        patch = {k: a[k] for k in ("path", "owner", "repo", "baseline", "crew")
                 if a.get(k) is not None}
        # explicit nulls are meaningful: harnesses null -> universal default.
        # Only keys present in the call ride along.
        if "harnesses" in a:
            patch["harnesses"] = a["harnesses"]
        if not patch:
            return 400, {"error": "nothing to update "
                                  "(path/owner/repo/baseline/crew/harnesses)"}
        return dispatch("POST",
                        "/projects/%s/update" % urllib.parse.quote(pid), patch)
    if name == "setup_step":
        pid = a.get("project") or ""
        if not pid or not a.get("step"):
            return 400, {"error": "project and step required"}
        return dispatch("POST",
                        "/projects/%s/setup/run" % urllib.parse.quote(pid),
                        {"step": a.get("step")})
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
