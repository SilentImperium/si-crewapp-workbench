"""Provisioning: the optional per-project configuration (canonical-model §3).

``project.provisioning`` is null by default (unprovisioned). Otherwise it
carries an approach plus per-approach config:

- ``config-emit`` — emit the project's harness config files (library
  loadout → emitter plan) into the project folder, record them in
  ``.si-workbench-meta.json``, and detect drift on every view.
- ``aidlc`` — deploy the AIDLC scaffold from a **per-project** source
  (a git repo or a local path). Nothing is deployed unless the project
  opts in with a source; existing files the workbench did not deploy are
  never clobbered.
- ``gas-city`` — Gas City rig + workflow verification (``gc``/``bd``).
  Only offered when the project is NOT Issue Radar-connected (the two
  orchestration models are mutually exclusive); Radar-off-tolerant when
  the toolchain is absent — never a fake green.

Every entry point is doc-based: nothing here loads or saves the store
(the lock is not reentrant — ``projects.run_step`` calls these inside a
``store.save`` mutate). Stdlib only.
"""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time

import emitters

META_FILE = ".si-workbench-meta.json"
META_MARKER = "si-workbench"
_GIT_TIMEOUT = 120
_TOOL_TIMEOUT = 20


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _sha(data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def unconfigured_note():
    """Shared note for a project with no provisioning configured — the
    run and the live view must say the same thing."""
    return ("no provisioning configured — set an approach in the project's "
            "Provisioning settings (config-emit | aidlc | gas-city), or "
            "disable this step to finish setup without provisioning")


# --- meta file ----------------------------------------------------------------

def _meta_path(root):
    return os.path.join(root, META_FILE)


def read_meta(root):
    """The project folder's provisioning meta, or None."""
    p = _meta_path(root)
    if not os.path.exists(p):
        return None
    try:
        with open(p, "r", encoding="utf-8") as f:
            m = json.load(f)
        return m if isinstance(m, dict) else None
    except (ValueError, OSError):
        return None


def _write_meta(root, meta):
    meta = dict(meta)
    meta["marker"] = META_MARKER
    with open(_meta_path(root), "w", encoding="utf-8", newline="\n") as f:
        json.dump(meta, f, indent=2, sort_keys=True)
        f.write("\n")


def _meta_matches(meta, approach):
    """True when the meta is ours AND for the configured approach — an
    approach switch leaves the old meta behind, and it must not count."""
    return bool(meta) and meta.get("marker") == META_MARKER \
        and meta.get("approach") == approach


def _disk_sha(root, rel):
    p = os.path.join(root, rel)
    if not os.path.isfile(p):
        return None
    with open(p, "rb") as f:
        return _sha(f.read())


# --- config-emit ----------------------------------------------------------------

def emit_config(doc, proj, data_dir):
    """config-emit: write the emitter plan into the project folder and
    record it in the meta. Idempotent — re-running re-emits (files we
    own are overwritten; the meta records exactly what we wrote).
    Returns (status, note)."""
    root = (proj.get("path") or "").strip()
    if not root:
        return "failed", ("config-emit needs a Local folder — set the "
                          "project's path (Overview → Update), then re-run")
    if not os.path.isdir(root):
        return "failed", ("the folder %s doesn't exist — create it (or fix "
                          "the project's path), then re-run" % root)
    try:
        plan = emitters.plan_for(doc, proj, data_dir)
    except ValueError as e:
        return "failed", str(e)
    files = {}
    for f in plan["files"]:
        p = os.path.join(root, f["path"])
        os.makedirs(os.path.dirname(p) or root, exist_ok=True)
        # deterministic LF bytes: the meta hashes match the disk exactly
        data = f["content"].encode("utf-8")
        with open(p, "wb") as fh:
            fh.write(data)
        files[f["path"]] = _sha(data)
    _write_meta(root, {
        "approach": "config-emit",
        "emitted_at": _now(),
        "loadout": plan["loadout"],
        "harnesses": plan["harnesses"],
        "files": files,
    })
    note = "emitted %d file%s (%s → %s)" % (
        len(files), "" if len(files) == 1 else "s", plan["loadout"],
        ",".join(plan["harnesses"]))
    if os.path.exists(os.path.join(root, ".git")):
        note += _git_commit(root, plan["files"].keys(),
                            "si-workbench: provision (config-emit, loadout %s)"
                            % plan["loadout"])
    return "done", note


def _git_commit(root, paths, message):
    """Best-effort git commit of provisioned files — never fails the
    provisioning run (the files are on disk either way)."""
    try:
        subprocess.run(["git", "-C", root, "add", "--"] + list(paths),
                       capture_output=True, timeout=_GIT_TIMEOUT)
        r = subprocess.run(["git", "-C", root, "commit", "-m", message],
                           capture_output=True, timeout=_GIT_TIMEOUT)
        if r.returncode == 0:
            return " — committed"
        return ""   # nothing staged / nothing to commit: fine
    except (OSError, subprocess.SubprocessError):
        return ""


def check_config_emit(doc, proj, data_dir):
    """config-emit live status: emitted + on disk + config unchanged →
    done; anything else → needs-run with the exact reason. Read-only."""
    root = (proj.get("path") or "").strip()
    if not root:
        return "needs-run", ("config-emit needs a Local folder — set the "
                             "project's path (Overview → Update)")
    if not os.path.isdir(root):
        return "needs-run", ("the folder %s doesn't exist — create it (or "
                             "fix the project's path)" % root)
    meta = read_meta(root)
    if not _meta_matches(meta, "config-emit"):
        return "needs-run", "not emitted yet — run the provisioning step"
    try:
        plan = emitters.plan_for(doc, proj, data_dir)
    except ValueError as e:
        return "needs-run", ("can't recompute the plan (%s) — fix it, then "
                             "re-run provisioning" % e)
    expected = {f["path"]: _sha(f["content"]) for f in plan["files"]}
    recorded = meta.get("files") or {}
    if expected != recorded:
        return "needs-run", ("config changed since the last emit (library / "
                             "loadout / harnesses) — re-run provisioning "
                             "to refresh the emitted files")
    missing = [p for p, h in recorded.items() if _disk_sha(root, p) != h]
    if missing:
        return "needs-run", ("emitted file(s) changed or disappeared on "
                             "disk (%s) — re-run provisioning to restore"
                             % ", ".join(sorted(missing)[:5]))
    return "done", ("in sync: %d emitted file%s match the last emit (%s)"
                    % (len(recorded), "" if len(recorded) == 1 else "s",
                       meta.get("emitted_at") or "?"))


# --- aidlc ------------------------------------------------------------------------

def _resolve_aidlc_source(src):
    """Validate + materialise the per-project AIDLC source. Returns
    (scaffold_dir, is_temp) — a temp clone for git sources, the path
    itself for local ones. Raises ValueError with a human note."""
    if not isinstance(src, dict):
        raise ValueError("aidlc needs a source: { kind: 'git' | 'path', "
                         "url | path } — set it in the project's "
                         "Provisioning settings")
    kind = (src.get("kind") or "").strip()
    if kind == "path":
        p = (src.get("path") or "").strip()
        if not p:
            raise ValueError("aidlc source (kind 'path') needs a path")
        if not os.path.isdir(p):
            raise ValueError("aidlc source path doesn't exist: %s" % p)
        return p, False
    if kind == "git":
        url = (src.get("url") or "").strip()
        if not url:
            raise ValueError("aidlc source (kind 'git') needs a url")
        tmp = tempfile.mkdtemp(prefix="siwb-aidlc-")
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
        try:
            r = subprocess.run(
                ["git", "clone", "--depth", "1", url, tmp],
                env=env, capture_output=True, text=True,
                timeout=_GIT_TIMEOUT)
        except subprocess.TimeoutExpired:
            shutil.rmtree(tmp, ignore_errors=True)
            raise ValueError("aidlc source clone timed out after %ds — is "
                             "the url right, and is the repo reachable?"
                             % _GIT_TIMEOUT)
        except OSError as e:
            shutil.rmtree(tmp, ignore_errors=True)
            raise ValueError("aidlc source clone failed: %s" % e)
        if r.returncode != 0:
            shutil.rmtree(tmp, ignore_errors=True)
            raise ValueError("aidlc source clone failed: %s"
                             % (r.stderr or r.stdout or "").strip()[:300])
        return tmp, True
    raise ValueError("aidlc source kind must be 'git' or 'path' (got %r)"
                     % kind)


def deploy_aidlc(doc, proj, data_dir):
    """aidlc: deploy the scaffold from the per-project source into the
    project folder. Files the workbench deployed before are overwritten
    (we own them — source updates land on re-run); files that exist but
    were never deployed by us are skipped, never clobbered. The meta
    records exactly what we own. Returns (status, note)."""
    root = (proj.get("path") or "").strip()
    if not root:
        return "failed", ("aidlc needs a Local folder — set the project's "
                          "path (Overview → Update), then re-run")
    prov = proj.get("provisioning") or {}
    src = prov.get("source")
    try:
        scaffold, is_temp = _resolve_aidlc_source(src)
    except ValueError as e:
        return "failed", str(e)
    try:
        os.makedirs(root, exist_ok=True)
        meta = read_meta(root)
        owned = set((meta.get("files") or {})
                    if _meta_matches(meta, "aidlc") else ())
        copied = updated = unchanged = skipped = 0
        files = {}
        for dirpath, dirnames, filenames in os.walk(scaffold):
            # never deploy a nested .git; deterministic order
            if ".git" in dirnames:
                dirnames.remove(".git")
            dirnames.sort()
            for name in sorted(filenames):
                sp = os.path.join(dirpath, name)
                rel = os.path.relpath(sp, scaffold).replace(os.sep, "/")
                tp = os.path.join(root, rel)
                if os.path.exists(tp) and rel not in owned:
                    skipped += 1   # not ours — never clobber
                    continue
                with open(sp, "rb") as fh_in:
                    data = fh_in.read()
                h = _sha(data)
                if os.path.exists(tp) and rel in owned \
                        and _disk_sha(root, rel) == h:
                    # ours and already identical — leave it untouched
                    unchanged += 1
                    files[rel] = h
                    continue
                os.makedirs(os.path.dirname(tp) or root, exist_ok=True)
                with open(tp, "wb") as fh_out:
                    fh_out.write(data)
                files[rel] = h
                if rel in owned:
                    updated += 1
                else:
                    copied += 1
        _write_meta(root, {
            "approach": "aidlc",
            "deployed_at": _now(),
            "source": {"kind": (src.get("kind") or ""),
                       "url": src.get("url", ""),
                       "path": src.get("path", "")},
            "files": files,
        })
    except OSError as e:
        return "failed", "aidlc deploy failed: %s" % e
    finally:
        if is_temp:
            shutil.rmtree(scaffold, ignore_errors=True)
    note = "deployed AIDLC scaffold: %d new, %d updated" % (copied, updated)
    if unchanged:
        note += ", %d already in sync" % unchanged
    if skipped:
        note += ("; %d existing file%s skipped (not workbench-owned — "
                 "never clobbered)" % (skipped, "" if skipped == 1 else "s"))
    if os.path.exists(os.path.join(root, ".git")):
        note += _git_commit(root, files.keys(),
                            "si-workbench: provision (aidlc scaffold)")
    return "done", note


def check_aidlc(doc, proj, data_dir):
    """aidlc live status: deployed + untouched on disk → done; otherwise
    needs-run with the reason. The source itself is not re-resolved here
    (a git clone on every view would be rude) — drift is measured against
    what we deployed. Read-only."""
    root = (proj.get("path") or "").strip()
    if not root:
        return "needs-run", ("aidlc needs a Local folder — set the project's "
                             "path (Overview → Update)")
    prov = proj.get("provisioning") or {}
    src = prov.get("source")
    if not isinstance(src, dict) or not (src.get("url") or src.get("path")):
        return "needs-run", ("aidlc needs a source: { kind: 'git' | 'path', "
                             "url | path } — set it in the project's "
                             "Provisioning settings")
    meta = read_meta(root)
    if not _meta_matches(meta, "aidlc"):
        return "needs-run", "scaffold not deployed yet — run the " \
                            "provisioning step"
    recorded = meta.get("files") or {}
    missing = [p for p, h in recorded.items() if _disk_sha(root, p) != h]
    if missing:
        return "needs-run", ("deployed scaffold file(s) changed or "
                             "disappeared (%s) — re-run provisioning to "
                             "restore" % ", ".join(sorted(missing)[:5]))
    return "done", ("in sync: %d scaffold file%s deployed (%s from %s)"
                    % (len(recorded), "" if len(recorded) == 1 else "s",
                       meta.get("deployed_at") or "?",
                       (src.get("kind") or "?")))


# --- gas-city -------------------------------------------------------------------

# What CreateProcess can actually run on Windows: PE files plus the
# cmd.exe batch shims. npm-style installers drop an extension-less shim
# next to the real ``.cmd``; a bare-name probe would pick the shim and
# die with WinError 2 even though the tool runs fine.
_RUNNABLE_EXTS = (".exe", ".cmd", ".bat", ".com")


def resolve_cmd(name):
    """A path CreateProcess can run for ``name``, or None when the tool
    is absent. On Windows an extension-less shim match is upgraded to
    its ``.cmd`` sibling when one exists. Read-only, no subprocess."""
    p = shutil.which(name)
    if not p:
        return None
    if (os.name == "nt"
            and os.path.splitext(p)[1].lower() not in _RUNNABLE_EXTS):
        return shutil.which(name + ".cmd") or p
    return p


def _tool_version(name):
    """(ok, output) for `<name> --version`; tolerant of odd CLIs."""
    exe = resolve_cmd(name)
    if not exe:
        return False, "not found"
    try:
        r = subprocess.run([exe, "--version"], capture_output=True,
                           text=True, timeout=_TOOL_TIMEOUT)
    except FileNotFoundError:
        return False, "not found"
    except subprocess.TimeoutExpired:
        return False, "timed out"
    except OSError as e:
        return False, str(e)
    out = (r.stdout or r.stderr or "").strip().splitlines()
    return r.returncode == 0, (out[0] if out else ("exit %d" % r.returncode))


def check_gas_city(radar_connected):
    """gas-city live status + the run itself (v1: gate + toolchain probe +
    guidance — the workbench never writes Gas City's config, mirroring the
    Issue Radar register-only rule). Radar-connected → refused: the two
    orchestration models are mutually exclusive. gc/bd absent → honest
    "toolchain absent", never a fake green (Radar-off-tolerant).
    Returns (status, note)."""
    if radar_connected:
        return "failed", ("gas-city is mutually exclusive with Issue "
                          "Radar — this project is connected in Issue "
                          "Radar. Disconnect it there, or pick another "
                          "approach (config-emit / aidlc)")
    gc, bd = shutil.which("gc"), shutil.which("bd")
    if not gc or not bd:
        missing = [n for n, w in (("gc", gc), ("bd", bd)) if not w]
        return "needs-run", ("Gas City toolchain absent (%s not on PATH) — "
                             "install Gas City (gascity.com) to use this "
                             "approach, or pick another one. Not fatal: "
                             "the workbench is Radar-off-tolerant."
                             % ", ".join(missing))
    oks = {}
    for name in ("gc", "bd"):
        ok, out = _tool_version(name)
        if not ok:
            return "failed", ("%s is present but not runnable: %s"
                              % (name, out))
        oks[name] = out
    return "done", ("gc/bd present and runnable (%s; %s) — add this repo "
                    "as a Gas City rig (gc rig add …) and sling work with "
                    "`gc sling`; the workbench never writes Gas City's "
                    "config" % (oks["gc"], oks["bd"]))


# --- dispatch ---------------------------------------------------------------------

def run(doc, proj, data_dir=None):
    """Run the project's configured provisioning approach. Returns
    (status, note); status ∈ done | failed | needs-run. gas-city is
    handled by the caller (it needs the live radar gate)."""
    approach = (proj.get("provisioning") or {}).get("approach")
    if approach == "config-emit":
        return emit_config(doc, proj, data_dir)
    if approach == "aidlc":
        return deploy_aidlc(doc, proj, data_dir)
    if approach == "gas-city":
        raise ValueError("gas-city is gated on the live radar check — the "
                         "caller must run check_gas_city()")
    raise ValueError("unknown provisioning approach: %r" % approach)


def check(doc, proj, data_dir=None):
    """Read-only live status (drift detection) for the configured
    approach. gas-city is handled by the caller. Returns
    (status, note); status ∈ done | needs-run | failed."""
    approach = (proj.get("provisioning") or {}).get("approach")
    if approach == "config-emit":
        return check_config_emit(doc, proj, data_dir)
    if approach == "aidlc":
        return check_aidlc(doc, proj, data_dir)
    if approach == "gas-city":
        raise ValueError("gas-city is gated on the live radar check — the "
                         "caller must use check_gas_city()")
    return "needs-run", unconfigured_note()


def status_detail(doc, proj, data_dir=None, radar_connected=False):
    """What GET /projects/<id>/provision returns: the configured
    approach + its live status. gas-city's radar gate is the caller's
    (``radar_connected``); nothing here raises — errors ride in the
    note."""
    out = {"project": proj.get("id"), "approach": None,
           "status": "unprovisioned", "note": unconfigured_note()}
    prov = proj.get("provisioning")
    if not prov:
        return out
    out["approach"] = prov.get("approach")
    out["config"] = {k: v for k, v in prov.items() if k != "approach"}
    approach = prov.get("approach")
    if approach == "gas-city":
        status, note = check_gas_city(radar_connected)
    else:
        try:
            status, note = check(doc, proj, data_dir)
        except ValueError as e:
            status, note = "failed", str(e)
    out["status"], out["note"] = status, note
    root = (proj.get("path") or "").strip()
    if root and os.path.isdir(root):
        meta = read_meta(root)
        if _meta_matches(meta, out["approach"]):
            out["meta"] = {k: v for k, v in meta.items()
                           if k in ("emitted_at", "deployed_at", "loadout",
                                    "harnesses", "source")}
            out["meta_files"] = len(meta.get("files") or {})
    return out