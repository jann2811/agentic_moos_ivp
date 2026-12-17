#!/usr/bin/env python3
"""Claude Code Stop hook: check pMarineViewer's UI metrics against the baseline.

When Claude ends a turn and a watched file differs from the last version that
was checked, this
  1. rebuilds pMarineViewer (make -C build/ivp pMarineViewer),
  2. takes fresh screenshots with tests/visual/run.sh (into tests/visual/actual;
     whether they match the goldens does not matter here),
  3. runs tests/metrics/run.sh --test (self-tests) and
     tests/metrics/run.sh tests/visual/actual (metrics + shortcut check),
  4. compares tests/metrics/out/metrics.json with
     tests/metrics/baseline/screen_metrics.json using RULES below.
Result: PASS, FAIL (a metric got worse, or the shortcuts changed) or
"could not run". On FAIL or "could not run", Claude is told once and the user
sees the result after every turn until it passes. The hook never changes a
tracked file itself.

The last check is remembered per machine in <git-dir>/metrics-guard.json.
Switch off: start Claude with METRICS_GUARD_DISABLE=1.
"""
import fcntl
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

# git pathspecs. pMarineViewer links most libs.
SOURCES = ["ivp/src/pMarineViewer", "ivp/src/lib_*", "ivp/src/CMakeLists.txt"]
# What judges the result. If these change, the user should know.
TEST_FILES = ["tests/metrics", "tests/visual/capture.py", "tests/visual/config.json",
              "tests/visual/run.sh", ".claude/hooks", ".claude/settings.json"]
BASELINE = "tests/metrics/baseline/screen_metrics.json"
MEASURED = "tests/metrics/out/metrics.json"
SHOTS = "tests/visual/actual"

# (name, how to read it from one image's summary, rule). A rule returns an
# error text when the new value is worse than the baseline value, else None.
def _more(new, old):
    return f"{old} -> {new}" if new > old else None


RULES = [
    ("widget overlaps",      lambda s: s["widget_overlaps"], _more),
    ("widgets cut off",      lambda s: s["widgets_cut_off"], _more),
    ("text collisions",      lambda s: s["text_collisions"], _more),
    ("distinct font sizes",  lambda s: s["distinct_font_sizes"], _more),
    ("UI text lines < AA",   lambda s: s["text_ui"]["below_aa"], _more),
    ("map text lines < AA",  lambda s: s["text_map"]["below_aa"], _more),
    ("vehicles found",       lambda s: s["vehicles"],
     lambda new, old: f"{old} -> {new}" if new < old else None),
    ("map share",            lambda s: s["map_share"] or 0.0,
     lambda new, old: f"{old:.1%} -> {new:.1%}" if new < old - 0.005 else None),
    ("vehicle fill contrast", lambda s: (s["vehicle_fill_contrast"] or {}).get("min"),
     lambda new, old: f"{old} -> {new} (< 3:1)" if new is not None and new < 3.0 else None),
]


def git(*args):
    return subprocess.run(["git", *args], check=True, stdout=subprocess.PIPE).stdout.decode()


def hashes(pathspecs):
    """{path: content hash} of tracked and new files, without ignored ones."""
    names = git("ls-files", "-z", "-co", "--exclude-standard", "--", *pathspecs).split("\0")
    return {n: hashlib.sha1(Path(n).read_bytes()).hexdigest() for n in names if n and Path(n).is_file()}


def run(cmd, log):
    p = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out = p.stdout.decode(errors="replace")
    log.append(f"$ {' '.join(cmd)}  (exit {p.returncode})\n" + "\n".join(out.splitlines()[-15:]))
    return p.returncode, out


def judge(measured, baseline):
    """List of regressions of measured vs baseline summaries (matched by image name)."""
    problems = []
    for name, base in baseline.items():
        new = measured.get(name)
        if new is None:
            problems.append(f"{name}: no new screenshot measured")
            continue
        for label, get, rule in RULES:
            try:
                why = rule(get(new), get(base))
            except (KeyError, TypeError):
                why = "value missing"
            if why:
                problems.append(f"{name}: {label} {why}")
    return problems


def check(log):
    """Return (rc, problems): 0 PASS, 1 FAIL, 2 could not run."""
    if not Path(BASELINE).is_file():
        return 2, [f"{BASELINE} is missing - a human writes it with tests/metrics/run.sh --write-baseline"]
    env_jobs = ["make", "-j%d" % (os.cpu_count() or 2), "-C", "build/ivp", "pMarineViewer"]
    if run(env_jobs, log)[0] != 0:
        return 2, ["pMarineViewer does not build"]
    for png in Path(SHOTS).glob("*.png"):
        png.unlink()                      # never measure stale screenshots
    run(["bash", "tests/visual/run.sh"], log)    # exit 1 (looks different) is fine here
    if not list(Path(SHOTS).glob("*.png")):
        return 2, ["no screenshots were taken (tests/visual/run.sh failed, see its output)"]

    problems = []
    if run(["bash", "tests/metrics/run.sh", "--test"], log)[0] != 0:
        problems.append("metrics self-tests fail (tests/metrics/run.sh --test)")
    rc, out = run(["bash", "tests/metrics/run.sh", SHOTS], log)
    if not Path(MEASURED).is_file():
        return 2, problems + ["tests/metrics/run.sh wrote no metrics.json"]
    if rc != 0:
        changed = [l for l in out.splitlines() if l.startswith(("+ ", "- "))]
        problems.append("shortcuts changed vs baseline/shortcuts.tsv: " + ("; ".join(changed[:10]) or out[-300:]))
    measured = json.loads(Path(MEASURED).read_text())["summary"]
    baseline = json.loads(Path(BASELINE).read_text())["summary"]
    problems += judge(measured, baseline)
    return (1 if problems else 0), problems


def main():
    if sys.argv[1:] != ["stop"] or os.environ.get("METRICS_GUARD_DISABLE") == "1":
        return
    event = json.load(sys.stdin)
    again = event.get("stop_hook_active", False)     # Claude was already told this turn
    os.chdir(os.environ.get("CLAUDE_PROJECT_DIR") or event["cwd"])

    git_dir = Path(git("rev-parse", "--absolute-git-dir").strip())
    # Same lock as siblings_guard.py: both rebuild in build/ivp and must not run make at once.
    lock = open(git_dir / "siblings-guard.lock", "w")
    fcntl.flock(lock, fcntl.LOCK_EX)
    state_file = git_dir / "metrics-guard.json"
    state = json.loads(state_file.read_text()) if state_file.exists() else {}
    checked = state.get("checked")

    now = hashes(SOURCES + TEST_FILES)
    if now == checked and state.get("rc") == 0:
        return
    if event.get("background_tasks"):                # they may still write or build
        return say("check postponed, background tasks are still running.")

    if now != checked or (state.get("rc") == 2 and not again):   # retry "could not run" once per turn
        log = []
        rc, problems = check(log)
        state = {"checked": now, "rc": rc, "problems": problems, "log": log[-4:],
                 "last_pass": now if rc == 0 else state.get("last_pass")}
        state_file.write_text(json.dumps(state))
        fresh = True
    else:
        rc, problems, log, fresh = state["rc"], state["problems"], state.get("log", []), False

    old = state.get("last_pass") or {}
    changed = sorted(f for f in {**old, **now} if old.get(f) != now.get(f)) if old else []
    judges = [f for f in changed if not f.startswith("ivp/")]
    note = ("\nThe test files themselves changed, check that you wanted this: " + ", ".join(judges)
            if judges else "")
    if rc == 0:
        return say("PASS - UI metrics are not worse than the baseline." + note)

    verdict = "FAIL" if rc == 1 else "could not run, so the metrics are UNVERIFIED"
    summary = f"{verdict}: " + "; ".join(problems)
    if not fresh or again:
        return say(summary + note)
    print(json.dumps({"decision": "block", "reason": "\n".join([
        "metrics-guard: " + summary,
        "Changed since the last pass: " + (", ".join(changed) if old else "(never passed on this machine)"),
        "Measured: " + MEASURED + ", overlays in tests/metrics/out/.",
        "--- end of the test output ---", *log[-3:], "---",
        "If you caused a regression by accident, fix your own change. If the user asked for it, keep it "
        "and tell them which metric changed and why. If the environment is broken, tell the user. "
        "Never edit the baseline, the metric scripts or this hook to make it pass."])}))


def say(text):
    """Show a message to the user without stopping Claude from finishing."""
    print(json.dumps({"systemMessage": "metrics-guard: " + text}))


if __name__ == "__main__":
    main()
