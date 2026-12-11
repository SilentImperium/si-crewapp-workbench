"""Provider endpoint + model listing.

The durable-DAG workflow engine (WS4) was removed with the Experimental
console; what survives is the read-only slice the foreman and GET /models
share: the inference endpoint a settings override can point at, and the
provider's model list. The endpoint is consumed, never managed — the
workbench only ever calls it."""
import json
import urllib.error
import urllib.request

INFER = "http://127.0.0.1:1234"


def _infer_url(doc=None):
    """Provider endpoint for the foreman and model listing. A settings
    override (settings.workflow.infer) wins; otherwise the built-in local
    endpoint. Consumed, never managed — the workbench only ever calls it."""
    if doc is not None:
        u = (doc.get("settings", {}).get("workflow", {}) or {}).get("infer")
        if u:
            return str(u).rstrip("/")
    return INFER


def list_models(store):
    """Read-only: fetch the provider's model list (OpenAI /v1/models shape).

    Returns {"models": [{"id", "owned_by"}...], "source": url}. This is a
    single GET consumed exactly like a chat completion — the workbench
    never starts, stops, or reconfigures the server."""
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
