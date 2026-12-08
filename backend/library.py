"""Library: six canonical types, loadouts, snapshots (WS2).

Filter semantics (locked, canonical-model §2.2): an item is in a loadout iff
it matches *any* include entry AND *no* exclude entry. Includes match by
exact id, or by type (+ optional tag). Excludes always win.
"""
import time

ITEM_TYPES = ("rules", "skills", "agents", "mcp", "prompts", "hooks")
SNAPSHOT_CAP = 50


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _lib(doc):
    return doc["library"]


def _snapshot(doc, kind, note=None):
    lib = _lib(doc)
    lib["snapshots"].append({
        "ts": _now(), "kind": kind, "note": note,
        "items": lib["items"], "loadouts": lib["loadouts"],
    })
    if len(lib["snapshots"]) > SNAPSHOT_CAP:
        del lib["snapshots"][:len(lib["snapshots"]) - SNAPSHOT_CAP]


def add_item(store, item):
    def mut(doc):
        itype = item.get("type")
        if itype not in ITEM_TYPES:
            raise ValueError("type must be one of %s" % (ITEM_TYPES,))
        iid = item.get("id") or "%s.%s" % (itype, item.get("name", "x").lower().replace(" ", "-"))
        if iid in _lib(doc)["items"]:
            raise ValueError("item exists: %s" % iid)
        content = item.get("content")
        if not isinstance(content, dict) or \
                not (content.get("inline") or content.get("file")):
            raise ValueError("content must be an object with 'inline' or 'file'")
        rec = dict(item)
        rec["id"] = iid
        rec["version"] = 1
        rec["updated"] = _now()
        _lib(doc)["items"][iid] = rec
        _snapshot(doc, "change", "add %s" % iid)
        return rec
    return store.save(mut)


def edit_item(store, item_id, patch):
    def mut(doc):
        items = _lib(doc)["items"]
        if item_id not in items:
            raise ValueError("no such item: %s" % item_id)
        rec = items[item_id]
        for k, v in (patch or {}).items():
            if k in ("id", "type"):
                continue
            rec[k] = v
        rec["version"] = rec.get("version", 1) + 1
        rec["updated"] = _now()
        _snapshot(doc, "change", "edit %s" % item_id)
        return rec
    return store.save(mut)


def delete_item(store, item_id):
    def mut(doc):
        items = _lib(doc)["items"]
        if item_id not in items:
            raise ValueError("no such item: %s" % item_id)
        del items[item_id]
        _snapshot(doc, "change", "delete %s" % item_id)
        return {"deleted": item_id}
    return store.save(mut)


def list_items(store, type=None, tag=None):
    doc = store.load()
    items = list(_lib(doc)["items"].values())
    if type:
        items = [i for i in items if i["type"] == type]
    if tag:
        items = [i for i in items if tag in (i.get("tags") or [])]
    return items


def _match(entry, item):
    if "id" in entry:
        return item["id"] == entry["id"]
    if "type" in entry:
        if item["type"] != entry["type"]:
            return False
        if entry.get("tag") and entry["tag"] not in (item.get("tags") or []):
            return False
        return True
    return False


def _inc_entries(loadout):
    """Canonical includes + tolerance for a legacy bare ``items`` id-list."""
    inc = list(loadout.get("includes") or [])
    for x in loadout.get("items") or []:
        inc.append(x if isinstance(x, dict) else {"id": x})
    return inc


def resolve_loadout(doc, loadout):
    """Apply the locked filter semantics; returns the item list."""
    items = _lib(doc)["items"]
    inc, exc = _inc_entries(loadout), loadout.get("excludes") or []
    out = []
    for iid, item in items.items():
        if any(_match(e, item) for e in inc) and \
                not any(_match(e, item) for e in exc):
            out.append(item)
    return out


def create_loadout(store, loadout):
    def mut(doc):
        lid = loadout.get("id") or "loadout.%s" % loadout.get("name", "x").lower().replace(" ", "-")
        if lid in _lib(doc)["loadouts"]:
            raise ValueError("loadout exists: %s" % lid)
        rec = dict(loadout)
        # normalize a bare items id-list into canonical includes entries
        if isinstance(rec.get("items"), list):
            rec["includes"] = _inc_entries(rec)
            del rec["items"]
        rec["id"] = lid
        rec.setdefault("excludes", [])
        _lib(doc)["loadouts"][lid] = rec
        _snapshot(doc, "change", "loadout %s" % lid)
        return rec
    return store.save(mut)


def update_loadout(store, loadout_id, patch):
    def mut(doc):
        lo = _lib(doc)["loadouts"].get(loadout_id)
        if not lo:
            raise ValueError("no such loadout: %s" % loadout_id)
        for k, v in (patch or {}).items():
            if k != "id":
                lo[k] = v
        _snapshot(doc, "change", "loadout %s" % loadout_id)
        return lo
    return store.save(mut)


def assign_loadout(store, project, loadout_ref):
    def mut(doc):
        if project not in doc["projects"]:
            raise ValueError("no such project: %s" % project)
        if loadout_ref and loadout_ref not in _lib(doc)["loadouts"]:
            raise ValueError("no such loadout: %s" % loadout_ref)
        doc["projects"][project]["loadout"]["ref"] = loadout_ref or "core"
        return doc["projects"][project]["loadout"]
    return store.save(mut)


def snapshots(store):
    return store.load()["library"]["snapshots"]


def restore(store, ts):
    def mut(doc):
        for s in _lib(doc)["snapshots"]:
            if s["ts"] == ts:
                _lib(doc)["items"] = s["items"]
                _lib(doc)["loadouts"] = s["loadouts"]
                _snapshot(doc, "restore", "restore %s" % ts)
                return {"restored": ts}
        raise ValueError("no snapshot at %s" % ts)
    return store.save(mut)


# First-run seed: the Foreman is an agent *defined in the Library itself*
# (PLAN §6), and every project's default loadout ref is "core".
DEFAULT_SEED_ITEMS = [
    {
        "id": "agents.foreman", "type": "agents", "name": "Foreman",
        "tags": ["si", "foreman"],
        "content": {"inline":
            "# SI Workbench Foreman\n\n"
            "Drives the workbench through the MCP tool surface "
            "(backend/mcp.py): project setup, Issue Radar connection "
            "checks, harness provisioning, and library generation. "
            "Issue execution itself lives in Kiro Crew (Issue Radar).\n\n"
            "Runs on local inference (127.0.0.1:1234) and never manages "
            "the inference server (PLAN §9).\n"},
    },
]
DEFAULT_SEED_LOADOUTS = [
    {"id": "core", "name": "core",
     "includes": [{"id": "agents.foreman"}], "excludes": []},
]


def seed(doc, seed_items=None, seed_loadouts=None):
    """Idempotent first-run seeding (the Foreman agent lives in the library)."""
    lib = _lib(doc)
    changed = False
    for item in (seed_items if seed_items is not None
                 else DEFAULT_SEED_ITEMS):
        if item["id"] not in lib["items"]:
            lib["items"][item["id"]] = dict(item)
            changed = True
    for lo in (seed_loadouts if seed_loadouts is not None
               else DEFAULT_SEED_LOADOUTS):
        if lo["id"] not in lib["loadouts"]:
            lib["loadouts"][lo["id"]] = dict(lo)
            changed = True
    if changed:
        _snapshot(doc, "seed")
