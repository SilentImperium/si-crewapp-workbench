"""v1 single JSON store behind a swappable backend interface.

The interface (load/save) is the design; the JSON file is the v1 backend.
Upgrade path: a versioned SQL server once a second writer exists.
Stdlib only — the gateway spawns this with a scrubbed env.
"""
import json
import os
import tempfile
import threading

DEFAULT_DOC = {
    "version": 1,
    "settings": {
        "github": {
            "client_id": "",              # required — both OAuth flows
                                          # 400 without one; there is no
                                          # shipped default
            "scope": "repo",
            "token_file": "github-token", # 0600 under the app data dir
            "default_owner": "",          # fallback owner for new projects
        },
        "oauth": {"port": 8742},
        # master switch for the Experimental channel. Off by default: the
        # app opens on the Stable channel (the Issue Radar project importer)
        # and every pre-existing feature stays hidden until this is on AND
        # the user picks the Experimental tab.
        "experimental": False,
    },
    "projects": {},
    "workflow_runs": {},
    "library": {"items": {}, "loadouts": {}},
    "harnesses": {},              # custom harnesses (workbench config, not library)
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
