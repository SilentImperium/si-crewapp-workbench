"""v1 single JSON store behind a swappable backend interface (PLAN §4).

The interface (load/save) is the design; the JSON file is the v1 backend.
Upgrade path: a versioned SQL server once a second writer exists.
Stdlib only — the gateway spawns this with a scrubbed env (PLAN §9).
"""
import json
import os
import tempfile
import threading

DEFAULT_DOC = {
    "version": 1,
    "settings": {
        "github": {
            "client_id": "",              # shipped default; BYO override
            "scope": "repo",
            "token_file": "github-token", # 0600 under the app data dir
            "default_owner": "",          # fallback owner for new projects
            "no_ci_pass": True,           # locked: no-CI repos pass leg ②
            "poll_minutes": 5,
            "mock": False,
        },
        "ledger": {
            "lease_minutes": 30,
            "heartbeat_minutes": 5,
            "stale_factor": 2,
        },
        "bridge": {"label": "bead"},
        "oauth": {"port": 8742},
        "gateway": {"outbox": "outbox"},
    },
    "projects": {},
    "beads": {},
    "workflow_runs": {},
    "library": {"items": {}, "loadouts": {}, "snapshots": []},
    "chat": {"messages": []},   # foreman conversation (OpenAI message shape)
    "oauth": {},
}


class Store:
    """Read-modify-write under one lock; atomic replace on disk."""

    def __init__(self, path):
        self.path = path
        self._lock = threading.Lock()
        d = os.path.dirname(path) or "."
        os.makedirs(d, exist_ok=True)
        if not os.path.exists(path):
            self._write(json.loads(json.dumps(DEFAULT_DOC)))

    def _read(self):
        with open(self.path, "r", encoding="utf-8-sig") as f:
            return json.load(f)

    def _write(self, doc):
        d = os.path.dirname(self.path) or "."
        fd, tmp = tempfile.mkstemp(dir=d, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(doc, f, indent=2, sort_keys=True)
        os.replace(tmp, self.path)

    def load(self):
        with self._lock:
            return self._read()

    def save(self, mutate):
        """Apply ``mutate(doc)`` atomically; returns ``mutate``'s return value."""
        with self._lock:
            doc = self._read()
            out = mutate(doc)
            self._write(doc)
            return out
