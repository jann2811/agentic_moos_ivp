#!/usr/bin/env python3
"""Claude Code Stop hook: tell us when alogview or geoview no longer look the
same (SPEC.md A8).

When Claude ends a turn and a watched file differs from the last version that
passed, this runs tests/visual/siblings/run.sh --rebuild (exit 0 pass, 1 visual
difference, 2 could not run). If it doesn't pass, Claude is told once and the
user sees a warning until it passes. The hook never changes a file itself.

The last pass is remembered per machine in <git-dir>/siblings-guard.json.
Switch off: start Claude with SIBLINGS_GUARD_DISABLE=1.
Tests: python3 tests/hooks/test_siblings_guard.py
"""
import fcntl
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

# git pathspecs. All libs, because alogview links most of them.
SOURCES = ["ivp/src/lib_*", "ivp/src/app_alogview", "ivp/src/app_geoview", "ivp/src/CMakeLists.txt"]
# What judges the result. If these change, the user should know.
TEST_FILES = ["tests/visual", ".claude/hooks", ".claude/settings.json"]
RUN = "tests/visual/siblings/run.sh"


def git(*args):
    return subprocess.run(["git", *args], check=True, stdout=subprocess.PIPE).stdout.decode()


def hashes(pathspecs):
    """{path: content hash} of tracked and new files, without ignored ones."""
    names = git("ls-files", "-z", "-co", "--exclude-standard", "--", *pathspecs).split("\0")
    names += map(str, Path("tests/visual").glob("**/golden/*.png"))   # gitignored, but they judge the result
    return {n: hashlib.sha1(Path(n).read_bytes()).hexdigest() for n in names if n and Path(n).is_file()}


def main():
    if sys.argv[1:] != ["stop"] or os.environ.get("SIBLINGS_GUARD_DISABLE") == "1":
        return
    event = json.load(sys.stdin)
    again = event.get("stop_hook_active", False)     # Claude was already told this turn
    os.chdir(os.environ.get("CLAUDE_PROJECT_DIR") or event["cwd"])

    git_dir = Path(git("rev-parse", "--absolute-git-dir").strip())
    lock = open(git_dir / "siblings-guard.lock", "w")
    fcntl.flock(lock, fcntl.LOCK_EX)                 # two sessions must not test at once
    state_file = git_dir / "siblings-guard.json"
    state = json.loads(state_file.read_text()) if state_file.exists() else {}
    passed, failed = state.get("passed"), state.get("failed")

    now = hashes(SOURCES + TEST_FILES)
    if now == passed:
        return
    if event.get("background_tasks"):                # they may still write or build
        return say("check postponed, background tasks are still running.")

    seen = now == failed                             # this exact state did not pass before
    rc = state.get("rc")
    if not (seen and (rc == 1 or again)):            # retry "could not run" once per turn
        env = {"MAKEFLAGS": "-j%d" % (os.cpu_count() or 2), **os.environ}
        p = subprocess.run(["bash", RUN, "--rebuild"], env=env, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        rc = p.returncode
        state = {"passed": now} if rc == 0 else {"passed": passed, "failed": now, "rc": rc}
        state_file.write_text(json.dumps(state))

    old = passed or {}
    changed = sorted(f for f in {**old, **now} if old.get(f) != now.get(f)) if passed else []
    judges = [f for f in changed if not f.startswith("ivp/")]
    note = ("\nThe test files themselves changed, check that you wanted this: " + ", ".join(judges)
            if judges else "")
    if rc == 0:
        return say("alogview and geoview screenshots pass." + note)

    problem = ("alogview/geoview look DIFFERENT from the golden screenshots." if rc == 1 else
               "the alogview/geoview screenshot test could not run (exit %d), so the look is UNVERIFIED." % rc)
    if not passed:
        return say(problem + " It has never passed on this machine, so this may not be due to a recent "
                   "change. Details: run " + RUN + note)
    if seen or again:
        return say(problem + " Changed since the last pass: " + ", ".join(changed) + note)
    print(json.dumps({"decision": "block", "reason": "\n".join([
        "siblings-guard: " + problem,
        "Changed since the last pass (by you, the user or git): " + ", ".join(changed),
        "--- end of the test output ---",
        *p.stdout.decode(errors="replace").splitlines()[-30:],
        "---",
        "If you caused this by accident, undo or fix your own change; pMarineViewer changes belong in "
        "ivp/src/pMarineViewer/. If the user asked for it, keep it and tell them which images changed. "
        "If the environment is broken, tell the user. Never edit the goldens, config.json or the test."])}))


def say(text):
    """Show a message to the user without stopping Claude from finishing."""
    print(json.dumps({"systemMessage": "siblings-guard: " + text}))


if __name__ == "__main__":
    main()
