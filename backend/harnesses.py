"""Custom harnesses: user-defined harnesses stored in the store.

A custom harness uses the universal plan shape (backend/emitters.py
``make_universal``) at its own file names — form entry, zero code. They
live in the store under ``doc["harnesses"]``, NOT in the library: the
library stays items + loadouts (git-versioned library records), harnesses
are workbench configuration.

Records:
    { "id": "my-tool", "name": "My Tool",
      "rules_file": "DEMOTOOL.md",      // optional; default <ID>.MD
      "skills_dir": ".agents/skills",   // optional; default .agents/skills
      "mcp_file": "mcp.json",           // optional; default mcp.json
      "command": "mytool --watch",      // optional; launch argv for the
                                        // project view's "open with a
                                        // harness" (launcher.py)
      "created": "…", "updated": "…" }
"""
import re
import time

import emitters

EDITABLE = ("name", "rules_file", "skills_dir", "mcp_file", "command")


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _derive_id(name):
    return re.sub(r"[^a-z0-9-]+", "-", name.lower()).strip("-")


def _clean_str(v):
    return v.strip() if isinstance(v, str) else ""


def add_harness(store, rec):
    """Create a custom harness. ``id`` may be omitted (derived from
    ``name``); built-in ids may never be shadowed."""
    name = _clean_str(rec.get("name"))
    if not name:
        raise ValueError("name required")
    hid = _clean_str(rec.get("id")) or _derive_id(name)
    if not hid:
        raise ValueError("could not derive an id from %r — give one" % name)
    if hid in emitters.BUILTINS:
        raise ValueError("'%s' is a built-in harness id — pick another" % hid)

    def mut(doc):
        hs = doc.setdefault("harnesses", {})
        if hid in hs:
            raise KeyError(hid)
        out = {"id": hid, "name": name,
               "created": _now(), "updated": _now()}
        for k in EDITABLE:
            if k != "name":
                v = _clean_str(rec.get(k))
                if v:
                    out[k] = v
        hs[hid] = out
        return out
    try:
        return store.save(mut)
    except KeyError:
        raise ValueError("harness exists: %s" % hid)


def edit_harness(store, hid, patch):
    """Update a custom harness's editable fields (id is immutable)."""
    if not isinstance(patch, dict) or not patch:
        raise ValueError("patch must be a non-empty object")
    bad = sorted(k for k in patch if k not in EDITABLE)
    if bad:
        raise ValueError("unknown field(s): %s (allowed: %s)"
                         % (", ".join(bad), ", ".join(EDITABLE)))

    def mut(doc):
        rec = (doc.get("harnesses") or {}).get(hid)
        if not rec:
            raise KeyError(hid)
        for k, v in patch.items():
            v = _clean_str(v)
            if k == "name":
                if not v:
                    raise ValueError("name required")
                rec["name"] = v
            elif v:
                rec[k] = v
            else:
                rec.pop(k, None)   # back to the factory default
        rec["updated"] = _now()
        return rec
    return store.save(mut)  # KeyError propagates: route maps it to 404


def delete_harness(store, hid):
    def mut(doc):
        hs = doc.get("harnesses") or {}
        if hid not in hs:
            raise KeyError(hid)
        del hs[hid]
        return {"deleted": hid}
    return store.save(mut)


def list_custom(doc):
    """Custom harness records, id-sorted."""
    return [doc.get("harnesses", {}).get(k, {"id": k})
            for k in sorted(doc.get("harnesses") or {})]
