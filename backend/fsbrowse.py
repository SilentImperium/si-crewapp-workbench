"""Read-only, bounded file browsing for the project view.

Safety rules, all enforced here:

- Everything stays inside the project folder: a request path may not
  escape it (realpath containment — which also neutralises symlink and
  junction tricks), symlink/junction entries are never listed or
  followed, and absolute paths are refused (the browser only walks
  relative to the project root).
- Directory listings are capped (directories first, then name); text
  previews are size-capped and refuse binaries.
"""
import os

MAX_ENTRIES = 500
PREVIEW_CAP = 65536          # 64 KiB of text per preview
_BINARY_PROBE = 8192


def _inside(root, rel):
    """The realpath of ``rel`` under ``root``, or ValueError when the
    request would leave the project folder."""
    rel = rel or ""
    if os.path.isabs(rel) or rel.startswith(("/", "\\")):
        raise ValueError("use a path relative to the project folder")
    rootr = os.path.realpath(root)
    full = os.path.realpath(os.path.join(rootr, rel))
    if full != rootr and not full.startswith(rootr + os.sep):
        raise ValueError("path escapes the project folder")
    return full


def _is_link(e):
    """True for symlinks AND Windows junctions/reparse points. Python
    3.12+ exposes DirEntry.is_junction(); older versions lack it — the
    realpath containment in _inside still blocks reading through such
    an entry, it would merely show up in a listing."""
    if e.is_symlink():
        return True
    is_junction = getattr(e, "is_junction", None)
    return bool(is_junction()) if is_junction else False


def list_dir(root, rel=""):
    """One bounded directory listing: {path, entries, truncated}.
    Entries: {name, dir, size?} — directories first, then case-
    insensitive name. Symlinks and junctions are skipped entirely."""
    full = _inside(root, rel)
    if not os.path.isdir(full):
        raise ValueError("not a folder: %s" % (rel or "."))
    found = []
    with os.scandir(full) as it:
        for e in it:
            if _is_link(e):
                continue          # never list, never follow links
            is_dir = e.is_dir(follow_symlinks=False)
            found.append((0 if is_dir else 1, e.name.lower(), e.name,
                          is_dir))
    found.sort(key=lambda t: (t[0], t[1]))
    entries = []
    for _, _, name, is_dir in found[:MAX_ENTRIES]:
        rec = {"name": name, "dir": is_dir}
        if not is_dir:
            try:
                rec["size"] = os.stat(os.path.join(full, name)).st_size
            except OSError:
                rec["size"] = None
        entries.append(rec)
    return {"path": rel or "", "entries": entries,
            "truncated": len(found) > MAX_ENTRIES}


def read_text(root, rel):
    """A bounded text preview: {path, size, truncated, text}. Refuses
    folders, binaries, and anything escaping the project folder."""
    if not rel:
        raise ValueError("no file selected")
    full = _inside(root, rel)
    if os.path.isdir(full):
        raise ValueError("not a file: %s" % rel)
    if not os.path.isfile(full):
        raise ValueError("no such file: %s" % rel)
    size = os.path.getsize(full)
    with open(full, "rb") as f:
        if b"\x00" in f.read(_BINARY_PROBE):
            raise ValueError("binary file — not previewable")
        f.seek(0)                     # the probe moved the offset
        data = f.read(PREVIEW_CAP + 1)
    truncated = len(data) > PREVIEW_CAP
    text = data[:PREVIEW_CAP].decode("utf-8", "replace")
    return {"path": rel, "size": size, "truncated": truncated,
            "text": text}