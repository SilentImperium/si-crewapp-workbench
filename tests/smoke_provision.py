"""Smoke test: WS-C provisioning — config-emit (+ drift), aidlc (path +
git sources), gas-city (radar gate + toolchain tolerance). Run from repo
root:  python tests/smoke_provision.py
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

# Radar-off home: Issue Radar absent unless a test writes a registry file
CREW_HOME = tempfile.mkdtemp(prefix="siwb-prov-crew-")
os.environ["KIROCREW_HOME"] = CREW_HOME

import api          # noqa: E402
import library      # noqa: E402
import provision    # noqa: E402

DATA = tempfile.mkdtemp(prefix="siwb-prov-data-")
WORK = tempfile.mkdtemp(prefix="siwb-prov-work-")
fails = []
checks = 0
real_which = provision.shutil.which
real_ver = provision._tool_version


def check(name, cond, detail=""):
    global checks
    checks += 1
    print(("PASS " if cond else "FAIL ") + name
          + ((" — " + detail) if detail and not cond else ""))
    if not cond:
        fails.append(name)


def mkdir(name):
    p = os.path.join(WORK, name)
    os.makedirs(p, exist_ok=True)
    return p


def write(path, text):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def read(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def prov(pid):
    """The provisioning detail view (GET /provision): approach + live
    status. Replaces the old /state provisioning-step read — the step
    itself is gone; provisioning is an optional per-project config."""
    st, body = api.dispatch("GET", "/projects/%s/provision" % pid)
    assert st == 200, (st, body)
    return body


def run(pid):
    """Run the configured approach via its dedicated route (it is no
    longer a setup-pipeline step). Returns the single {status, note}."""
    st, body = api.dispatch("POST", "/projects/%s/provision/run" % pid)
    assert st == 200, (st, body)
    return body


try:
    api.init(DATA)

    # --- 0. unprovisioned: null = unprovisioned, honest note ----------------
    p_plain = mkdir("plain")
    st, proj = api.dispatch("POST", "/projects",
                            {"name": "Plain Proj", "path": p_plain})
    check("project created unprovisioned",
          st == 201 and proj["provisioning"] is None, str(proj)[:200])
    st, body = api.dispatch("GET", "/projects/plain-proj/state")
    ids = [s["id"] for s in body.get("steps", [])]
    check("setup pipeline: no provisioning step",
          st == 200 and "provisioning" not in ids, str(ids))
    s = prov("plain-proj")
    check("detail: unconfigured -> unprovisioned + honest note",
          s["status"] == "unprovisioned" and "no provisioning configured"
          in (s["note"] or ""), str(s))
    s = run("plain-proj")
    check("run: unconfigured -> same honest note",
          s["status"] == "needs-run"
          and s["note"] == provision.unconfigured_note(), str(s))

    # --- 1. config-emit: emit, meta, drift, stale config ---------------------
    api.dispatch("POST", "/library/items",
                 {"type": "rules", "name": "Style",
                  "content": {"inline": "Follow the style guide."}})
    api.dispatch("POST", "/library/items",
                 {"type": "mcp", "name": "Files",
                  "content": {"inline":
                      '{"command": "mcp-files", "args": ["--stdio"]}'}})
    library.create_loadout(api._STORE, {
        "id": "prov", "name": "prov",
        "includes": [{"type": "rules"}, {"type": "mcp"}], "excludes": []})

    p_emit = mkdir("emit")
    st, proj = api.dispatch("POST", "/projects", {
        "name": "Emit Proj", "path": p_emit, "loadout": "prov",
        "harnesses": ["universal"],
        "provisioning": {"approach": "config-emit"}})
    check("config-emit project created", st == 201
          and proj["provisioning"]["approach"] == "config-emit", str(proj)[:200])
    s = prov("emit-proj")
    check("detail: not emitted yet",
          s["status"] == "needs-run" and "not emitted yet" in s["note"],
          str(s))
    s = run("emit-proj")
    check("run: config-emit -> done", s["status"] == "done", str(s))
    check("AGENTS.md emitted",
          os.path.isfile(os.path.join(p_emit, "AGENTS.md"))
          and "Follow the style guide." in read(
              os.path.join(p_emit, "AGENTS.md")))
    check("mcp.json emitted",
          os.path.isfile(os.path.join(p_emit, "mcp.json")))
    meta_path = os.path.join(p_emit, provision.META_FILE)
    check("meta file written", os.path.isfile(meta_path))
    meta = json.loads(read(meta_path)) if os.path.isfile(meta_path) else {}
    check("meta records approach + files",
          meta.get("approach") == "config-emit"
          and set(meta.get("files") or {}) == {"AGENTS.md", "mcp.json"},
          str(meta)[:200])
    s = prov("emit-proj")
    check("detail: live-verified in sync",
          s["status"] == "done" and "in sync" in s["note"], str(s))

    # drift: user edits an emitted file
    write(os.path.join(p_emit, "AGENTS.md"), "tampered\n")
    s = prov("emit-proj")
    check("detail: drift detected (live)",
          s["status"] == "needs-run" and "changed or disappeared" in s["note"],
          str(s))
    s = run("emit-proj")
    check("run: re-emit restores", s["status"] == "done", str(s))
    check("restored content exact",
          "Follow the style guide." in read(
              os.path.join(p_emit, "AGENTS.md")))

    # stale: library config changed since the emit
    api.dispatch("POST", "/library/items",
                 {"type": "rules", "name": "More",
                  "content": {"inline": "Extra rules."}})
    s = prov("emit-proj")
    check("detail: config change detected (live)",
          s["status"] == "needs-run" and "config changed" in s["note"],
          str(s))
    s = run("emit-proj")
    check("run: refresh after config change", s["status"] == "done", str(s))
    check("new rule emitted",
          "Extra rules." in read(os.path.join(p_emit, "AGENTS.md")))

    # --- 2. aidlc: path source, skip semantics, drift ------------------------
    scaffold = mkdir("scaffold")
    write(os.path.join(scaffold, ".aidlc", "onboarding.md"),
          "# AI-DLC onboarding\n")
    write(os.path.join(scaffold, ".aidlc", "skills", "a", "SKILL.md"),
          "---\nname: a\n---\n")
    write(os.path.join(scaffold, "aidlc.settings.json"),
          '{"schemaVersion": 1}\n')
    write(os.path.join(scaffold, ".git", "config"), "should never deploy")

    p_aidlc = mkdir("aidlc")
    # a pre-existing file the scaffold also has: never clobbered
    write(os.path.join(p_aidlc, "aidlc.settings.json"), "USER SETTINGS\n")

    st, proj = api.dispatch("POST", "/projects", {
        "name": "Aidlc Proj", "path": p_aidlc,
        "provisioning": {"approach": "aidlc",
                         "source": {"kind": "path", "path": scaffold}}})
    check("aidlc project created", st == 201, str(proj)[:200])
    s = prov("aidlc-proj")
    check("detail: scaffold not deployed yet",
          s["status"] == "needs-run" and "not deployed yet" in s["note"],
          str(s))
    s = run("aidlc-proj")
    check("run: aidlc deploy -> done", s["status"] == "done"
          and "skipped" in s["note"], str(s))
    check("scaffold deployed",
          os.path.isfile(os.path.join(p_aidlc, ".aidlc", "onboarding.md")))
    check("nested skill deployed",
          os.path.isfile(os.path.join(
              p_aidlc, ".aidlc", "skills", "a", "SKILL.md")))
    check("nested .git never deployed",
          not os.path.exists(os.path.join(p_aidlc, ".git", "config")))
    check("pre-existing file not clobbered",
          read(os.path.join(p_aidlc, "aidlc.settings.json"))
          == "USER SETTINGS\n")
    meta = json.loads(read(os.path.join(p_aidlc, provision.META_FILE)))
    check("meta owns only deployed files",
          set(meta.get("files") or {}) == {".aidlc/onboarding.md",
                                           ".aidlc/skills/a/SKILL.md"},
          str(meta.get("files")))

    # drift on a deployed file
    write(os.path.join(p_aidlc, ".aidlc", "onboarding.md"), "tampered\n")
    s = prov("aidlc-proj")
    check("detail: aidlc drift detected (live)",
          s["status"] == "needs-run" and "changed or disappeared" in s["note"],
          str(s))
    s = run("aidlc-proj")
    check("run: aidlc re-deploy restores", s["status"] == "done", str(s))
    check("restored scaffold content",
          read(os.path.join(p_aidlc, ".aidlc", "onboarding.md"))
          == "# AI-DLC onboarding\n")

    # source update lands on re-run (we own the deployed files)
    write(os.path.join(scaffold, ".aidlc", "onboarding.md"),
          "# AI-DLC onboarding v2\n")
    s = run("aidlc-proj")
    check("run: source update re-deployed",
          s["status"] == "done" and "1 updated" in s["note"], str(s))
    check("updated content on disk",
          "v2" in read(os.path.join(p_aidlc, ".aidlc", "onboarding.md")))
    s = prov("aidlc-proj")
    check("detail: aidlc in sync after update",
          s["status"] == "done" and "in sync" in s["note"], str(s))

    # aidlc without a source fails cleanly
    p_nosrc = mkdir("aidlc-nosrc")
    st, _ = api.dispatch("POST", "/projects", {
        "name": "Aidlc Nosrc", "path": p_nosrc,
        "provisioning": {"approach": "aidlc"}})
    check("aidlc-no-source project created", st == 201)
    s = run("aidlc-nosrc")
    check("run: aidlc without source -> failed + clear note",
          s["status"] == "failed" and "needs a source" in s["note"], str(s))

    # --- 3. aidlc: git source -------------------------------------------------
    git_src = mkdir("git-scaffold")
    write(os.path.join(git_src, ".aidlc", "onboarding.md"), "# from git\n")
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    subprocess.run(["git", "init", "-q"], cwd=git_src, check=True)
    subprocess.run(["git", "-C", git_src, "add", "-A"], check=True,
                   env=env)
    subprocess.run(["git", "-C", git_src, "-c", "user.email=t@t",
                    "-c", "user.name=t", "commit", "-qm", "scaffold"],
                   check=True, env=env)

    p_git = mkdir("aidlc-git")
    st, _ = api.dispatch("POST", "/projects", {
        "name": "Aidlc Git", "path": p_git,
        "provisioning": {"approach": "aidlc",
                         "source": {"kind": "git", "url": git_src}}})
    check("aidlc-git project created", st == 201)
    s = run("aidlc-git")
    check("run: aidlc git clone deploy -> done", s["status"] == "done",
          str(s))
    check("git-sourced scaffold deployed",
          os.path.isfile(os.path.join(p_git, ".aidlc", "onboarding.md"))
          and "from git" in read(
              os.path.join(p_git, ".aidlc", "onboarding.md")))

    # --- 4. gas-city: radar gate + toolchain tolerance -------------------------
    p_gt = mkdir("gas")
    st, proj = api.dispatch("POST", "/projects", {
        "name": "Gt Proj", "path": p_gt, "owner": "acme", "repo": "gt-repo",
        # the legacy alias is accepted and normalized on write
        "provisioning": {"approach": "gas-town"}})
    check("gas-city project created (legacy alias normalized)",
          st == 201 and proj["provisioning"]["approach"] == "gas-city",
          str(proj)[:200])

    # radar absent + gc/bd absent -> honest "toolchain absent" needs-run
    # (never a hard fail, never a fake green)
    provision.shutil.which = lambda n: None
    s = run("gt-proj")
    check("run: gc/bd absent -> tolerant needs-run",
          s["status"] == "needs-run"
          and "Gas City toolchain absent" in s["note"]
          and "Radar-off-tolerant" in s["note"], str(s))
    # radar absent + gc/bd present + runnable -> done with rig guidance
    provision.shutil.which = lambda n: "C:/fake/" + n
    provision._tool_version = lambda n: (True, "%s v9.9" % n)
    s = run("gt-proj")
    check("run: gc/bd present -> done + rig guidance",
          s["status"] == "done" and "gc rig add" in s["note"], str(s))
    s = prov("gt-proj")
    check("detail: gas-city live-verified",
          s["status"] == "done", str(s))
    # radar CONNECTED -> mutually exclusive refusal (live gate)
    reg = os.path.join(CREW_HOME, "apps", "issue-radar", "data")
    os.makedirs(reg, exist_ok=True)
    with open(os.path.join(reg, "config.json"), "w", encoding="utf-8") as f:
        json.dump({"repos": [{"owner": "acme", "repo": "gt-repo",
                              "provider": "github"}]}, f)
    s = prov("gt-proj")
    check("detail: radar-connected -> gas-city refused (live)",
          s["status"] == "failed" and "mutually exclusive" in s["note"],
          str(s))
    s = run("gt-proj")
    check("run: radar-connected -> refused",
          s["status"] == "failed" and "mutually exclusive" in s["note"],
          str(s))
    os.remove(os.path.join(reg, "config.json"))   # radar absent again

    # --- 5. GET /projects/<id>/provision detail route -------------------------
    st, body = api.dispatch("GET", "/projects/emit-proj/provision")
    check("GET /provision: config-emit detail",
          st == 200 and body["approach"] == "config-emit"
          and body["status"] == "done"
          and body.get("meta_files") == 2, str(body)[:200])
    st, body = api.dispatch("GET", "/projects/plain-proj/provision")
    check("GET /provision: unprovisioned",
          st == 200 and body["approach"] is None
          and body["status"] == "unprovisioned", str(body)[:200])
    st, body = api.dispatch("GET", "/projects/aidlc-proj/provision")
    check("GET /provision: aidlc detail",
          st == 200 and body["approach"] == "aidlc"
          and body["status"] == "done", str(body)[:200])
    st, _ = api.dispatch("GET", "/projects/no-such/provision")
    check("GET /provision: unknown project -> 404", st == 404)

finally:
    provision.shutil.which = real_which
    provision._tool_version = real_ver
    shutil.rmtree(DATA, ignore_errors=True)
    shutil.rmtree(WORK, ignore_errors=True)
    shutil.rmtree(CREW_HOME, ignore_errors=True)

if fails:
    print("\nFAIL (%d of %d): %s" % (len(fails), checks, ", ".join(fails)))
    sys.exit(1)
print("\nALL PASS (%d checks)" % checks)