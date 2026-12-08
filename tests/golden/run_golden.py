#!/usr/bin/env python3
"""Golden tests: lock the emitter output, path for path, byte for byte.

Every built-in harness + a sample custom harness is run over a fixed
fixture (one item of every canonical type, plus one item carrying an
``harnesses`` targeting hint) and its file plan is compared against the
golden files in ``tests/golden/expected/<harness>.json``.

    python tests/golden/run_golden.py          # compare
    python tests/golden/run_golden.py --bless  # regenerate expected (review the diff!)

Exit code is non-zero on any mismatch. The fixture order is fixed, so the
plans are deterministic; a mismatch means an emitter changed — that is
exactly what these tests exist to catch.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "backend"))

import emitters  # noqa: E402

EXPECTED_DIR = os.path.join(HERE, "expected")

# One item of every canonical type, plus a targeting hint (canonical-model
# §2.1: item.harnesses non-empty → emitted only to the harnesses it names).
FIXTURE_ITEMS = [
    {"id": "rules.style", "type": "rules", "name": "Style",
     "content": {"inline": "Follow the style guide."}},
    {"id": "prompts.review", "type": "prompts", "name": "Review",
     "content": {"inline": "Review the diff carefully."}},
    {"id": "skills.k8s", "type": "skills", "name": "K8s Triage",
     "content": {"inline": "Triage k8s issues step by step."}},
    {"id": "agents.ops", "type": "agents", "name": "Ops",
     "content": {"inline": "You are the ops agent."}},
    {"id": "mcp.files", "type": "mcp", "name": "Files",
     "content": {"inline": '{"command": "mcp-files", "args": ["--stdio"]}'}} ,
    {"id": "hooks.save", "type": "hooks", "name": "Save",
     "content": {"inline":
         '{"event": "postToolUse", "matcher": "*", "action": "echo saved"}'}},
    {"id": "rules.cursor-only", "type": "rules", "name": "Cursor Only",
     "harnesses": ["cursor"], "content": {"inline": "Only for cursor."}},
]

# A sample custom harness: the universal plan shape at its own file names.
CUSTOM_FIXTURE = {
    "id": "demo-tool", "name": "Demo Tool",
    "rules_file": "DEMOTOOL.md",
    "skills_dir": ".demo/skills",
    "mcp_file": ".demo/mcp.json",
}


def _doc():
    return {"harnesses": {CUSTOM_FIXTURE["id"]: dict(CUSTOM_FIXTURE)}}


def _plan_for(hid, spec):
    items = emitters._for_harness(FIXTURE_ITEMS, hid)
    return spec.plan(items, None)


def main():
    bless = "--bless" in sys.argv
    specs = emitters.specs_for(_doc())
    failures = []
    os.makedirs(EXPECTED_DIR, exist_ok=True)
    for hid in sorted(specs):
        spec = specs[hid]
        files = _plan_for(hid, spec)
        # the emitter field must name the harness that produced the file
        for f in files:
            if f["emitter"] != hid and spec.kind == "builtin":
                failures.append("%s: file %s has emitter %r"
                                % (hid, f["path"], f["emitter"]))
        golden = os.path.join(EXPECTED_DIR, "%s.json" % hid)
        if bless:
            with open(golden, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(files, fh, indent=2)
                fh.write("\n")
            print("BLESS %s (%d files)" % (hid, len(files)))
            continue
        if not os.path.exists(golden):
            failures.append("%s: no golden file — run --bless" % hid)
            continue
        with open(golden, "r", encoding="utf-8") as fh:
            want = json.load(fh)
        if want != files:
            detail = []
            want_paths = {f["path"]: f["content"] for f in want}
            got_paths = {f["path"]: f["content"] for f in files}
            for p in sorted(set(want_paths) | set(got_paths)):
                if p not in got_paths:
                    detail.append("missing: %s" % p)
                elif p not in want_paths:
                    detail.append("extra: %s" % p)
                elif want_paths[p] != got_paths[p]:
                    detail.append("content differs: %s" % p)
            failures.append("%s: %s" % (hid, "; ".join(detail)))
        else:
            print("PASS %s (%d files)" % (hid, len(files)))
    if failures:
        print("\nFAIL (%d):" % len(failures))
        for f in failures:
            print("  - " + f)
        return 1
    print("\nALL GOLDEN PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
