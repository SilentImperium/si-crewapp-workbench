"""Launch targets for the project view: open the project's folder in
Explorer, open a terminal at it, or launch a harness CLI at it.

Two rules govern everything here:

- The target is always a registered project's OWN folder on disk. The
  route validates the record and the folder before it calls in; this
  module never invents a path.
- Only the command shapes below are ever spawned. Harness CLIs come
  from the registry: built-ins with a known CLI map to their command,
  custom harnesses may declare their own ``command`` field (operator
  configuration, same trust level as the rest of the store). The UI
  never hardcodes harness ids.

Windows is the primary host (the app family runs there); elsewhere the
terminal launch refuses with a plain note rather than guessing at a
terminal emulator. ``plan`` is pure — the smoke tests pin the exact
command shapes without spawning anything; ``run`` is the thin spawner.
"""
import shlex
import subprocess
import sys

import emitters

IS_WINDOWS = sys.platform == "win32"

# Built-in harnesses that have a runnable CLI, mapped to their launch
# command. The rest have no CLI to launch from a folder (universal is
# a config shape; kiro/cursor/roo/cline are IDEs/extensions) — they
# simply never appear as launch targets.
BUILTIN_CLI = {
    "opencode": ["opencode"],
    "claude-code": ["claude"],
    "codex": ["codex"],
    "gemini-cli": ["gemini"],
}


def harness_command(doc, hid):
    """Resolve a harness id to its launch command list.

    Custom harnesses may declare ``command`` (a simple argv string,
    e.g. ``"mytool --watch"``); built-ins use BUILTIN_CLI. Raises
    ValueError with the plain reason when the harness cannot be
    launched from a folder.
    """
    rec = (doc.get("harnesses") or {}).get(hid)
    if rec:
        cmd = (rec.get("command") or "").strip()
        if not cmd:
            raise ValueError("harness '%s' has no launch command — add "
                             "one in the harness manager" % hid)
        return shlex.split(cmd)
    if hid in BUILTIN_CLI:
        return list(BUILTIN_CLI[hid])
    if hid in emitters.BUILTINS:
        raise ValueError("harness '%s' has no CLI to launch from a "
                         "folder" % hid)
    raise ValueError("unknown harness: %s" % hid)


def launch_targets(doc):
    """What the quick-open row can offer: every built-in harness with a
    known CLI plus every custom harness that declares a launch
    ``command``. Names come from the registry — the UI never hardcodes
    ids."""
    out = []
    for spec in emitters.list_harnesses(doc):
        hid = spec.get("id")
        if hid in BUILTIN_CLI:
            out.append({"id": hid, "name": spec.get("name") or hid,
                        "command": " ".join(BUILTIN_CLI[hid])})
            continue
        rec = (doc.get("harnesses") or {}).get(hid) or {}
        cmd = (rec.get("command") or "").strip()
        if cmd:
            out.append({"id": hid, "name": rec.get("name") or hid,
                        "command": cmd})
    return out


def explorer_commands(path):
    if IS_WINDOWS:
        # explorer.exe opens the folder and returns immediately (it
        # "exits" nonzero even on success — run() does not wait)
        return [["explorer", path]]
    if sys.platform == "darwin":
        return [["open", path], ["xdg-open", path]]
    return [["xdg-open", path], ["open", path]]


def terminal_commands(path):
    if IS_WINDOWS:
        # Windows Terminal first (it takes the directory as a plain
        # argument); PowerShell fallback for hosts without wt. The
        # path is single-quoted PowerShell-style ('' escapes a quote).
        ps = "Set-Location -LiteralPath '%s'" % path.replace("'", "''")
        return [["wt.exe", "-d", path],
                ["powershell.exe", "-NoExit", "-Command", ps]]
    raise ValueError("open in terminal needs Windows (Windows Terminal "
                     "or PowerShell) — this host is %s" % sys.platform)


def plan(path, action, doc=None, hid=None):
    """The ordered candidate commands for ``action`` — pure, so tests
    pin the exact shapes without spawning anything. Raises ValueError
    for an unknown action or an unlaunchable harness."""
    if action == "explorer":
        return explorer_commands(path)
    if action == "terminal":
        return terminal_commands(path)
    if action == "harness":
        if not hid:
            raise ValueError("harness action needs a harness id")
        if doc is None:
            raise ValueError("harness action needs the store document")
        return [harness_command(doc, hid)]
    raise ValueError("unknown open action: %s "
                     "(explorer | terminal | harness)" % action)


def run(candidates, cwd=None):
    """Spawn the first candidate that starts; return the command list
    actually launched. Probing is cheap: a missing executable surfaces
    as FileNotFoundError before anything else happens."""
    last = None
    for cmd in candidates:
        try:
            subprocess.Popen(cmd, cwd=cwd)
            return cmd
        except (OSError, ValueError) as e:
            last = e
    raise OSError("no launch target could start: %s" % last)