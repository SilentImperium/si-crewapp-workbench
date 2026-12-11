"""Smoke test: the STABLE project view's operations backend — the guarded
quick-open endpoint (POST /projects/<pid>/open: record + folder guards,
exact command shapes, launch targets, the custom harness `command`
field), and the bounded read-only file browser (listing caps, dir-first
ordering, containment, symlink/junction escape refusal, text-preview
caps + binary refusal).

Hermetic: nothing is ever spawned — launcher.run is patched to record
the candidate plan, and launcher.plan itself is pure. The fixture tree
is a tempdir; the escape fixture is a real symlink (or a Windows
junction where symlinks need elevation).

Run from repo root:  python tests/smoke_stable_ops.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

BACKEND = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "backend")
sys.path.insert(0, BACKEND)

CREW_HOME = tempfile.mkdtemp(prefix="siwb-ops-crew-")
os.environ["KIROCREW_HOME"] = CREW_HOME

import api           # noqa: E402
import fsbrowse      # noqa: E402
import launcher      # noqa: E402

DATA = tempfile.mkdtemp(prefix="siwb-ops-data-")
WORK = tempfile.mkdtemp(prefix="siwb-ops-work-")

# --- fixture tree -------------------------------------------------------------
ROOT = os.path.join(WORK, "proj")
OUTSIDE = os.path.join(WORK, "outside")
os.makedirs(os.path.join(ROOT, "alpha"))
os.makedirs(OUTSIDE)
with open(os.path.join(ROOT, "alpha", "inner.txt"), "w") as f:
    f.write("deep")
# binary-mode writes: Windows text mode would rewrite \n as \r\n and
# shift every byte count the checks below pin
with open(os.path.join(ROOT, "beta.txt"), "wb") as f:
    f.write(b"hello world\n")
with open(os.path.join(ROOT, "big.txt"), "wb") as f:
    f.write(b"x" * 70000)
with open(os.path.join(ROOT, "bin.dat"), "wb") as f:
    f.write(b"\x00\x01\x02binary")
with open(os.path.join(ROOT, "zeta.md"), "w") as f:
    f.write("# zeta\n")
CAPDIR = os.path.join(ROOT, "capdir")
os.makedirs(CAPDIR)
for i in range(520):
    with open(os.path.join(CAPDIR, "f%03d.txt" % i), "w") as f:
        f.write("x")
with open(os.path.join(OUTSIDE, "secret.txt"), "w") as f:
    f.write("must never be reachable")

# the escape fixture: a symlink if the host allows, else a Windows
# junction (mklink /J needs no elevation)
LINK = os.path.join(ROOT, "link")
link_mode = None
try:
    os.symlink(OUTSIDE, LINK, target_is_directory=True)
    link_mode = "symlink"
except OSError:
    r = subprocess.run(["cmd", "/c", "mklink", "/J", LINK, OUTSIDE],
                       capture_output=True)
    if r.returncode == 0:
        link_mode = "junction"
HAS_JUNCTION_API = hasattr(os.DirEntry, "is_junction")

fails = []
checks = 0


def check(name, cond, detail=""):
    global checks
    checks += 1
    print(("PASS " if cond else "FAIL ") + name
          + ((" — " + detail) if detail and not cond else ""))
    if not cond:
        fails.append(name)


def call(method, path, body=None):
    return api.dispatch(method, path, body)


api.init(DATA)

# --- projects -------------------------------------------------------------------
st, proj = call("POST", "/projects", {"name": "Ops Demo", "path": ROOT})
check("create ops project: 201", st == 201, str(st))
PID = proj["id"]
st, nopath = call("POST", "/projects", {"name": "No Path"})
check("create pathless project: 201", st == 201, str(st))
NPID = nopath["id"]
GONE_DIR = os.path.join(WORK, "gone")
os.makedirs(GONE_DIR)
st, gone = call("POST", "/projects", {"name": "Gone", "path": GONE_DIR})
check("create gone project: 201", st == 201, str(st))
# point its path at a folder that will not exist
call("POST", "/projects/%s/update" % gone["id"],
     {"path": os.path.join(WORK, "never-existed")})
GID = gone["id"]
shutil.rmtree(GONE_DIR)

# --- custom harnesses: the launch `command` field --------------------------------
st, lt = call("POST", "/harnesses",
              {"name": "Launch Tool", "command": "launchtool --watch"})
check("add harness with command: 201", st == 201, str(st))
check("command persisted on the record", lt.get("command") == "launchtool --watch")
st, qt = call("POST", "/harnesses", {"name": "Quiet Tool"})
check("add harness without command: 201", st == 201, str(st))
check("harness without command has no command field", "command" not in qt)
st, bad = call("POST", "/harnesses/launch-tool", {"bogus": "x"})
check("unknown harness field rejected (400)",
      st == 400 and "unknown field" in (bad.get("error") or ""), str(st))

# --- quick-open: the guards (never reach the spawner) ------------------------------
st, out = call("POST", "/projects/nope/open", {"action": "explorer"})
check("open unknown project: 404", st == 404, str(st))
st, out = call("POST", "/projects/%s/open" % NPID, {"action": "explorer"})
check("open pathless project: 400 + Update-record hint",
      st == 400 and "Update record" in (out.get("error") or ""),
      "%s %s" % (st, out.get("error")))
st, out = call("POST", "/projects/%s/open" % GID, {"action": "explorer"})
check("open folder-not-on-disk: 400",
      st == 400 and "not on disk" in (out.get("error") or ""),
      "%s %s" % (st, out.get("error")))
st, out = call("POST", "/projects/%s/open" % PID, {"action": "teleport"})
check("open unknown action: 400",
      st == 400 and "unknown open action" in (out.get("error") or ""),
      "%s %s" % (st, out.get("error")))
st, out = call("POST", "/projects/%s/open" % PID, {"action": "harness"})
check("harness action without id: 400",
      st == 400 and "needs a harness id" in (out.get("error") or ""),
      "%s %s" % (st, out.get("error")))
st, out = call("POST", "/projects/%s/open" % PID,
               {"action": "harness", "harness": "universal"})
check("universal has no CLI (400)",
      st == 400 and "no CLI" in (out.get("error") or ""),
      "%s %s" % (st, out.get("error")))
st, out = call("POST", "/projects/%s/open" % PID,
               {"action": "harness", "harness": "no-such-thing"})
check("unknown harness (400)",
      st == 400 and "unknown harness" in (out.get("error") or ""),
      "%s %s" % (st, out.get("error")))
st, out = call("POST", "/projects/%s/open" % PID,
               {"action": "harness", "harness": "quiet-tool"})
check("harness without command (400)",
      st == 400 and "no launch command" in (out.get("error") or ""),
      "%s %s" % (st, out.get("error")))

# --- quick-open: the command shapes (the spawner is patched) -----------------------
launched = []


def fake_run(candidates, cwd=None):
    launched.append({"candidates": candidates, "cwd": cwd})
    return candidates[0]


api.launcher.run = fake_run

st, out = call("POST", "/projects/%s/open" % PID, {"action": "explorer"})
check("explorer: 200", st == 200, "%s %s" % (st, json.dumps(out)[:120]))
check("explorer: exact command shape",
      out.get("command") == ["explorer", ROOT], json.dumps(out.get("command")))
check("explorer: cwd is the project folder",
      launched[-1]["cwd"] == ROOT, str(launched[-1]["cwd"]))
check("explorer: launched echoes the action", out.get("launched") == "explorer")

st, out = call("POST", "/projects/%s/open" % PID, {"action": "terminal"})
if launcher.IS_WINDOWS:
    check("terminal: 200", st == 200, "%s %s" % (st, out.get("error")))
    check("terminal: Windows Terminal first, PowerShell fallback",
          out.get("command") == ["wt.exe", "-d", ROOT]
          and len(launched[-1]["candidates"]) == 2,
          json.dumps(out.get("command")))
else:
    check("terminal: refused off Windows (400)", st == 400, str(st))

st, out = call("POST", "/projects/%s/open" % PID,
               {"action": "harness", "harness": "opencode"})
check("harness opencode: 200 + CLI shape",
      st == 200 and out.get("command") == ["opencode"],
      "%s %s" % (st, json.dumps(out)))
st, out = call("POST", "/projects/%s/open" % PID,
               {"action": "harness", "harness": "launch-tool"})
check("harness custom command: shlex-split argv",
      st == 200 and out.get("command") == ["launchtool", "--watch"],
      "%s %s" % (st, json.dumps(out)))

# --- launch targets ------------------------------------------------------------------
st, targets = call("GET", "/launch/targets")
check("launch targets: 200", st == 200, str(st))
tids = [t["id"] for t in (targets.get("harnesses") or [])]
check("targets: built-in CLIs offered",
      all(x in tids for x in ("opencode", "claude-code", "codex",
                              "gemini-cli")), str(tids))
check("targets: custom harness with command offered", "launch-tool" in tids)
check("targets: CLI-less harnesses absent",
      not any(x in tids for x in ("universal", "kiro", "cursor", "roo",
                                  "cline", "quiet-tool")), str(tids))
check("targets: entries carry name + command",
      all(t.get("name") and t.get("command")
          for t in (targets.get("harnesses") or [])))

# clearing the command drops the target again
st, lt2 = call("POST", "/harnesses/launch-tool", {"command": ""})
check("clearing command: 200 + field removed",
      st == 200 and "command" not in lt2, str(st))
st, targets2 = call("GET", "/launch/targets")
check("targets: cleared harness drops out",
      "launch-tool" not in [t["id"] for t in
                            (targets2.get("harnesses") or [])])

# --- fsbrowse: listing ----------------------------------------------------------------
listing = fsbrowse.list_dir(ROOT)
names = [(e["name"], e["dir"]) for e in listing["entries"]]
check("listing: dirs first, then case-insensitive name",
      names == [("alpha", True), ("capdir", True), ("beta.txt", False),
                ("big.txt", False), ("bin.dat", False), ("zeta.md", False)],
      str(names))
check("listing: file sizes carried",
      next(e for e in listing["entries"] if e["name"] == "beta.txt")
      .get("size") == 12)
check("listing: not truncated at fixture size", listing["truncated"] is False)

cap = fsbrowse.list_dir(ROOT, "capdir")
check("listing: capped at 500 entries", len(cap["entries"]) == 500)
check("listing: cap flagged truncated", cap["truncated"] is True)

for bad_rel in ("..", "..\\..", "../outside",
                os.path.join(WORK, "outside"), "/absolute"):
    try:
        fsbrowse.list_dir(ROOT, bad_rel)
        check("escape refused: %r" % bad_rel, False, "no error raised")
    except ValueError:
        check("escape refused: %r" % bad_rel, True)

# --- fsbrowse: the escape fixture (symlink or junction) -------------------------------
if link_mode is None:
    print("SKIP link-escape checks — no symlink and no junction could "
          "be created on this host")
else:
    print("     (link fixture: %s)" % link_mode)
    listed = [e["name"] for e in fsbrowse.list_dir(ROOT)["entries"]]
    if link_mode == "symlink" or HAS_JUNCTION_API:
        check("listing: %s entry skipped" % link_mode, "link" not in listed,
              str(listed))
    try:
        fsbrowse.read_text(ROOT, "link/secret.txt")
        check("read through link refused", False, "no error raised")
    except ValueError:
        check("read through link refused", True)
    try:
        fsbrowse.list_dir(ROOT, "link")
        check("drill into link refused", False, "no error raised")
    except ValueError:
        check("drill into link refused", True)

# --- fsbrowse: text previews ------------------------------------------------------------
pv = fsbrowse.read_text(ROOT, "beta.txt")
check("preview: text + size + not truncated",
      pv["text"] == "hello world\n" and pv["size"] == 12
      and pv["truncated"] is False)
pv2 = fsbrowse.read_text(ROOT, "big.txt")
check("preview: capped at 64 KiB + truncated flag",
      pv2["truncated"] is True and len(pv2["text"]) == 65536
      and pv2["size"] == 70000)
for rel, why in (("bin.dat", "binary"), ("alpha", "not a file"),
                 ("", "no file selected"), ("no-such.txt", "no such file")):
    try:
        fsbrowse.read_text(ROOT, rel)
        check("preview refuses %s" % why, False, "no error raised")
    except ValueError as e:
        check("preview refuses %s" % why, True, str(e))

# --- the tree/file routes ----------------------------------------------------------------
st, t = call("GET", "/projects/%s/tree" % PID)
check("tree route: 200 + entries",
      st == 200 and any(e["name"] == "alpha"
                        for e in t.get("entries", [])), str(st))
st, t = call("GET", "/projects/%s/tree?sub=alpha" % PID)
check("tree route: subdirectory",
      st == 200 and [e["name"] for e in t.get("entries", [])] == ["inner.txt"])
st, t = call("GET", "/projects/%s/tree?sub=../outside" % PID)
check("tree route: escape refused (400)", st == 400, str(st))
st, t = call("GET", "/projects/%s/tree?sub=/absolute" % PID)
check("tree route: absolute refused (400)", st == 400, str(st))
st, f = call("GET", "/projects/%s/file?sub=beta.txt" % PID)
check("file route: preview", st == 200 and f.get("text") == "hello world\n",
      str(st))
st, f = call("GET", "/projects/%s/file?sub=bin.dat" % PID)
check("file route: binary refused (400)", st == 400, str(st))
st, f = call("GET", "/projects/%s/file" % PID)
check("file route: no sub refused (400)", st == 400, str(st))
st, f = call("GET", "/projects/nope/tree")
check("tree route: unknown project (404)", st == 404, str(st))
st, f = call("GET", "/projects/%s/tree" % NPID)
check("tree route: folder not set (400)", st == 400, str(st))

# --- cleanup -------------------------------------------------------------------------------
shutil.rmtree(CREW_HOME, ignore_errors=True)
shutil.rmtree(DATA, ignore_errors=True)
shutil.rmtree(WORK, ignore_errors=True)

print()
if fails:
    print("FAILED: %d/%d checks — %s" % (len(fails), checks, ", ".join(fails)))
    sys.exit(1)
print("ALL PASS (%d checks)" % checks)