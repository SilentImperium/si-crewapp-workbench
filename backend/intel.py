"""Project intelligence for the console: bounded inventory + ecosystem
detection (WS1). Read-only — nothing here writes, and nothing here loads
or saves the store. Stdlib only.

Three questions the project console asks of a folder:

1. what's in it?  — a bounded top-level inventory + extension census
                    (the caps keep a huge repo's scan cheap, and the
                    console says honestly what it skipped)
2. what runs here? — ecosystem detection: AIDLC (``.aidlc/``,
                    ``aidlc.settings.json``, the ``aidlc`` CLI), beads
                    (``.beads/``, ``beads.jsonl``), Gas City (the
                    ``gc``/``bd`` toolchain probe + an optional
                    read-only ``gc rig list``)
3. who watches it? — the caller composes radar's registry read and
                    radar.list_crews (both read-only) around this scan
"""
import os
import shutil
import subprocess

_MAX_DEPTH = 4          # recursive census depth below the project root
_MAX_FILES = 4000       # census file cap — beyond this, report truncated
_TOP_CAP = 80            # top-level entries before "truncated"
_PROBE_TIMEOUT = 10      # seconds for a CLI --version probe
_RIG_TIMEOUT = 8         # seconds for the optional `gc rig list` read
_SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "venv", ".venv", "env",
    "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".tox",
    "target", "build", "dist", "out", ".next", ".cache", ".idea",
    ".vscode", ".gradle",
}


def _tool(name):
    """Honest toolchain probe: on PATH and runnable are DIFFERENT
    answers. ``{on_path, version, note}`` — a missing tool, a broken
    tool, and a hung tool never blur together, and a hang is a timeout,
    never an indefinite wait. Command resolution (extension-less npm
    shims -> their .cmd) is provision.resolve_cmd's job."""
    import provision
    if not shutil.which(name):
        return {"on_path": False, "version": None, "note": "not on PATH"}
    exe = provision.resolve_cmd(name) or name
    try:
        r = subprocess.run([exe, "--version"], capture_output=True,
                           text=True, timeout=_PROBE_TIMEOUT)
    except subprocess.TimeoutExpired:
        return {"on_path": True, "version": None,
                "note": "--version timed out after %ds" % _PROBE_TIMEOUT}
    except OSError as e:
        return {"on_path": True, "version": None, "note": str(e)}
    line = ((r.stdout or r.stderr or "").strip().splitlines() or [""])[0]
    if r.returncode == 0:
        return {"on_path": True, "version": line or None, "note": None}
    return {"on_path": True, "version": None,
            "note": "--version exited %d" % r.returncode}


def _rig_list():
    """Optional read-only ``gc rig list`` — only attempted when gc is on
    PATH. Any failure rides in the note; never fatal, never slow."""
    import provision
    exe = provision.resolve_cmd("gc")
    try:
        r = subprocess.run([exe, "rig", "list"], capture_output=True,
                           text=True, timeout=_RIG_TIMEOUT)
    except subprocess.TimeoutExpired:
        return None, "`gc rig list` timed out after %ds" % _RIG_TIMEOUT
    except OSError as e:
        return None, "`gc rig list` failed: %s" % e
    out = (r.stdout or "").strip()
    if r.returncode != 0:
        err = (r.stderr or "").strip()
        return None, "`gc rig list` exited %d%s" % (
            r.returncode, (": " + err[:200]) if err else "")
    return (out.splitlines() if out else []), None


def _inventory(root):
    """Bounded top-level inventory + extension census. Skips the usual
    heavy dirs; caps depth and file count; reports truncation honestly."""
    top, truncated = [], False
    try:
        names = sorted(os.listdir(root))
    except OSError as e:
        return {"error": "cannot list %s: %s" % (root, e)}
    for name in names:
        if len(top) >= _TOP_CAP:
            truncated = True
            break
        p = os.path.join(root, name)
        item = {"name": name, "kind": "dir" if os.path.isdir(p) else "file"}
        if item["kind"] == "file":
            try:
                item["bytes"] = os.path.getsize(p)
            except OSError:
                pass
        top.append(item)

    base = os.path.abspath(root)
    files_seen = 0
    exts = {}
    walk_truncated = False
    for dirpath, dirnames, filenames in os.walk(base):
        rel = os.path.relpath(dirpath, base)
        depth = 0 if rel == "." else rel.count(os.sep) + 1
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS)
        if depth >= _MAX_DEPTH:
            dirnames[:] = []
        if files_seen + len(filenames) > _MAX_FILES:
            take = filenames[:max(0, _MAX_FILES - files_seen)]
            walk_truncated = True
        else:
            take = filenames
        files_seen += len(take)
        for name in take:
            ext = os.path.splitext(name)[1].lower().lstrip(".") or "(none)"
            exts[ext] = exts.get(ext, 0) + 1
        if walk_truncated:
            break
    census = dict(sorted(exts.items(), key=lambda kv: (-kv[1], kv[0]))[:10])
    return {"top": top, "top_truncated": truncated,
            "walk": {"files": files_seen, "truncated": walk_truncated},
            "extensions": census}


def _ecosystems(root):
    """What runs here? AIDLC / beads / Gas City — markers on disk plus
    timeout-guarded toolchain probes. Never fake-green: a detected
    ecosystem reports exactly which marker or tool proved it."""
    def marker(rel):
        return rel if os.path.exists(os.path.join(root, rel)) else None

    aidlc_markers = [m for m in (".aidlc", "aidlc.settings.json")
                     if marker(m)]
    aidlc_tool = _tool("aidlc")
    aidlc = {"detected": bool(aidlc_markers) or aidlc_tool["on_path"],
             "markers": aidlc_markers, "tool": aidlc_tool}

    beads_markers = [m for m in (".beads", "beads.jsonl") if marker(m)]
    beads = {"detected": bool(beads_markers), "markers": beads_markers}

    gc_tool = _tool("gc")
    bd_tool = _tool("bd")
    rigs, rig_note = None, None
    if gc_tool["on_path"]:
        rigs, rig_note = _rig_list()
    gas_city = {
        "detected": bool(beads_markers) or gc_tool["on_path"]
        or bd_tool["on_path"],
        "markers": beads_markers, "tool_gc": gc_tool,
        "tool_bd": bd_tool, "rigs": rigs, "rig_note": rig_note,
    }
    return {"aidlc": aidlc, "beads": beads, "gas_city": gas_city}


def scan(path):
    """Read-only project intelligence: bounded inventory + ecosystem
    detection. Never raises for a missing folder — the console says so
    and keeps working (Radar-off-tolerant, applied to folders). An empty
    path is "no project folder set", never the CWD."""
    if not (path or "").strip():
        return {"path": None, "exists": False,
                "error": "no project folder set"}
    apath = os.path.abspath(path)
    out = {"path": apath, "exists": os.path.isdir(apath)}
    if not out["exists"]:
        out["error"] = "not a directory"
        return out
    out.update(_inventory(apath))
    out["ecosystems"] = _ecosystems(apath)
    return out