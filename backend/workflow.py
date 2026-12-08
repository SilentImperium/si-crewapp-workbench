"""Workflow engine (WS4): durable DAG execution on the proven spine.

Run state lives in the workbench store, so a fresh session can resume any
run.
Node execution is idempotent: each node records a deterministic input hash,
so a re-entrant run re-runs only incomplete nodes and never re-fires an
already-succeeded one (PLAN §7). LLM nodes consume the local inference
endpoint (127.0.0.1:1234) — consumed, never managed (PLAN §9).
"""
import hashlib
import json
import time
import urllib.error
import urllib.request

NODE_TYPES = ("trigger", "llm", "http", "code", "logic", "human-approve")
INFER = "http://127.0.0.1:1234"


def _infer_url(doc=None):
    """Provider endpoint for llm nodes and model listing. A settings override
    (settings.workflow.infer) wins; otherwise the built-in local endpoint.
    Consumed, never managed (PLAN §9) — the workbench only ever calls it."""
    if doc is not None:
        u = (doc.get("settings", {}).get("workflow", {}) or {}).get("infer")
        if u:
            return str(u).rstrip("/")
    return INFER


def list_models(store):
    """Read-only: fetch the provider's model list (OpenAI /v1/models shape).

    Returns {"models": [{"id", "owned_by"}...], "source": url}. This is a
    single GET consumed exactly like an llm node's completions call — the
    workbench never starts, stops, or reconfigures the server (PLAN §9)."""
    infer = _infer_url(store.load())
    try:
        req = urllib.request.Request(
            infer + "/v1/models", headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            res = json.loads(r.read())
    except urllib.error.URLError as e:
        raise RuntimeError("cannot reach the inference server at %s (%s)"
                           % (infer, getattr(e, "reason", e))) from e
    models = []
    for m in res.get("data", []) or []:
        if m.get("id"):
            models.append({"id": m["id"], "owned_by": m.get("owned_by")})
    return {"models": models, "source": infer}


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def save_graph(store, project, graph):
    def mut(doc):
        if project not in doc["projects"]:
            raise ValueError("no such project: %s" % project)
        nodes = graph.get("nodes", [])
        ids = [n.get("id") for n in nodes]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate node ids")
        for n in nodes:
            if n.get("type") not in NODE_TYPES:
                raise ValueError("unknown node type: %s" % n.get("type"))
        idset = set(ids)
        for e in graph.get("edges", []):
            if e.get("from") not in idset or e.get("to") not in idset:
                raise ValueError("edge %s→%s references unknown node"
                                 % (e.get("from"), e.get("to")))
        _assert_acyclic(ids, graph.get("edges", []))
        doc["projects"][project]["workflow"] = graph
        return graph
    return store.save(mut)


def _assert_acyclic(ids, edges):
    """Kahn's algorithm — a cycle would pin a run at 'running' forever."""
    preds = {i: 0 for i in ids}
    succ = {i: [] for i in ids}
    for e in edges:
        preds[e["to"]] += 1
        succ[e["from"]].append(e["to"])
    queue = [i for i in ids if preds[i] == 0]
    seen = 0
    while queue:
        cur = queue.pop()
        seen += 1
        for nxt in succ[cur]:
            preds[nxt] -= 1
            if preds[nxt] == 0:
                queue.append(nxt)
    if seen != len(ids):
        raise ValueError("workflow graph contains a cycle")


def get_graph(store, project):
    return store.load()["projects"].get(project, {}).get("workflow")


def start_run(store, project):
    graph = get_graph(store, project)
    if not graph or not graph.get("nodes"):
        raise ValueError("project has no workflow graph")
    run_id = "run_%s" % hashlib.sha1(
        ("%s|%s" % (project, time.time())).encode()).hexdigest()[:12]

    def mut(doc):
        states = {}
        for n in graph["nodes"]:
            states[n["id"]] = {"status": "pending", "input_hash": None,
                               "output": None, "error": None}
        doc["workflow_runs"][run_id] = {
            "id": run_id, "project": project, "status": "running",
            "created": _now(), "nodes": states,
        }
        return doc["workflow_runs"][run_id]

    doc = store.save(mut)
    return step_run(store, project, run_id)


def _upstream(graph, node):
    """All transitive predecessors, topological order (full DAG, not just chains)."""
    nodes = {n["id"]: n for n in graph["nodes"]}
    preds = {}
    for e in graph.get("edges", []):
        preds.setdefault(e["to"], []).append(e["from"])
    seen, stack, out = set(), [node["id"]], []
    while stack:
        cur = stack.pop()
        for p in preds.get(cur, []):
            if p not in seen:
                seen.add(p)
                out.append(nodes.get(p))
                stack.append(p)
    # deterministic order for the input hash
    return sorted((n for n in out if n), key=lambda n: n["id"])


def _input_hash(node, upstream_outputs):
    seed = json.dumps([node.get("data") or {}] + upstream_outputs,
                      sort_keys=True).encode()
    return hashlib.sha256(seed).hexdigest()[:16]


def _exec_node(node, up_out, doc):
    t = node["type"]
    data = node.get("data") or {}
    if t == "trigger":
        return {"triggered": True}
    if t == "llm":
        ws = doc.get("settings", {}).get("workflow", {}) or {}
        model = ws.get("model", "qwen3.8-27b")
        infer = _infer_url(doc)
        prompt = data.get("prompt", "")
        for o in up_out:
            prompt += "\n\n" + json.dumps(o)
        req = urllib.request.Request(
            infer + "/v1/chat/completions",
            data=json.dumps({
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
            }).encode(),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=300) as r:
            res = json.loads(r.read())
        return res["choices"][0]["message"]["content"]
    if t == "http":
        req = urllib.request.Request(
            data.get("url", ""),
            data=json.dumps(data.get("body") or {}).encode()
            if data.get("method") in ("POST", "PUT") else None,
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read() or b"{}")
    if t == "code":
        # v1: the snippet is the user's own, run with a timeout (their box).
        # sys.executable: the backend's own interpreter (no PATH guessing).
        import subprocess
        import sys as _sys
        p = subprocess.run([_sys.executable, "-c", data.get("script", "pass")],
                           capture_output=True, text=True, timeout=120)
        if p.returncode != 0:
            raise RuntimeError(p.stderr.strip()[:500])
        return p.stdout
    if t == "logic":
        # data: {field, equals} — pass upstream JSON, compare a field.
        # Upstream may be a JSON string (e.g. a code node's stdout).
        src = up_out[0] if up_out else {}
        if isinstance(src, str):
            try:
                src = json.loads(src)
            except ValueError:
                pass
        v = src
        for part in (data.get("field") or "").split("."):
            v = (v or {}).get(part) if isinstance(v, dict) else None
        return {"value": v, "pass": v == data.get("equals")}
    if t == "human-approve":
        raise _Awaiting("approval required")
    raise ValueError("unknown node type: %s" % t)


class _Awaiting(Exception):
    pass


def step_run(store, project=None, run_id=None):
    """One execution pass. Resumable: a node's input hash protects
    against re-firing succeeded work; failed nodes retry on the next call
    (they are not re-fired within a single pass, so a failing node cannot
    spin the loop)."""
    doc = store.load()
    run = doc["workflow_runs"].get(run_id)
    if not run:
        raise ValueError("no such run: %s" % run_id)
    graph = store.load()["projects"][run["project"]].get("workflow", {})
    nodes = {n["id"]: n for n in graph.get("nodes", [])}

    def mut(d):
        r = d["workflow_runs"][run_id]
        for st in r["nodes"].values():
            if st["status"] == "failed":
                st["status"] = "pending"
                st["error"] = None
        while True:
            progress = False
            for nid, st in list(r["nodes"].items()):
                if st["status"] != "pending":
                    continue
                node = nodes.get(nid)
                if not node:
                    continue
                up = _upstream(graph, node)
                up_states = [r["nodes"][u["id"]]["output"] for u in up
                             if r["nodes"].get(u["id"], {}).get("status")
                             == "done"]
                if len(up_states) != len(up):
                    continue
                ih = _input_hash(node, up_states)
                st["input_hash"] = ih
                try:
                    st["output"] = _exec_node(node, up_states, d)
                    st["status"] = "done"
                    st["error"] = None
                except _Awaiting as a:
                    st["status"] = "waiting"
                    st["output"] = str(a)
                except Exception as e:  # noqa: BLE001 — durable, re-runnable
                    st["status"] = "failed"
                    st["error"] = str(e)[:500]
                progress = True
            if not progress:
                break
        if any(s["status"] == "failed" for s in r["nodes"].values()):
            r["status"] = "failed"
        elif all(s["status"] in ("done", "waiting")
                 for s in r["nodes"].values()):
            r["status"] = ("waiting-approval"
                          if any(s["status"] == "waiting"
                                 for s in r["nodes"].values())
                          else "done")
        return r

    return store.save(mut)


def approve_run(store, run_id, by):
    def mut(d):
        r = d["workflow_runs"].get(run_id)
        if not r:
            raise ValueError("no such run: %s" % run_id)
        for st in r["nodes"].values():
            if st["status"] == "waiting":
                st["status"] = "done"
                st["output"] = "approved by %s" % by
        r["status"] = "running"
        return r
    store.save(mut)
    return step_run(store, None, run_id)


def runs(store, project=None):
    doc = store.load()
    return [r for r in doc.get("workflow_runs", {}).values()
            if project is None or r["project"] == project]
