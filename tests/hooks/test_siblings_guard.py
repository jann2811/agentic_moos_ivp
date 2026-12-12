#!/usr/bin/env python3
"""Tests for .claude/hooks/siblings_guard.py (stdlib only, a few seconds).

  python3 tests/hooks/test_siblings_guard.py [-v]
  GUARD=/path/to/other_version.py python3 tests/hooks/test_siblings_guard.py

Each test builds a throwaway git repo, sends the hook the JSON Claude Code would
send, and checks its answer. The screenshot test is replaced by a fake run.sh
that counts its runs and exits with the code the test asks for, so this does not
test the screenshots themselves (tests/visual/siblings/run.sh does).
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

GUARD = Path(os.environ.get("GUARD") or
             Path(__file__).resolve().parents[2] / ".claude/hooks/siblings_guard.py").resolve()
LIB = "ivp/src/lib_marineview/MarineViewer.cpp"
GEOM = "ivp/src/lib_geometry/XYPoint.cpp"
PMV = "ivp/src/pMarineViewer/PMV_Viewer.cpp"
GOLDEN = "tests/visual/siblings/golden/a.png"
RUN = "tests/visual/siblings/run.sh"
FAKE_RUN = 'echo "args: $*" >> .git/runs\necho "fake test output"\nexit "$(cat .git/rc)"\n'


class GuardTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="guard-"))
        self.addCleanup(shutil.rmtree, str(self.root), True)
        for f in (LIB, GEOM, PMV, GOLDEN, ".claude/settings.json"):
            self.write(f, "original\n")
        self.write(RUN, FAKE_RUN)
        self.write(".gitignore", "ignored/\n")
        self.git("init", "-q", "-b", "main")
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "x")

    # ---- helpers
    def env(self, **extra):
        keep = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "SIBLINGS_"))}
        return {**keep, "CLAUDE_PROJECT_DIR": str(self.root), **extra}

    def git(self, *args):
        subprocess.run(["git", *args], cwd=str(self.root), env=self.env(), check=True)

    def write(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def read(self, rel):
        return (self.root / rel).read_text()

    def stop(self, rc, mode="stop", env=None, **event):
        """End a turn while the screenshot test would exit with rc."""
        self.write(".git/rc", str(rc))
        event = {"cwd": str(self.root), "stop_hook_active": False, **event}
        r = subprocess.run([sys.executable, str(GUARD), mode], env=self.env(**(env or {})),
                           input=json.dumps(event).encode(), stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE)
        self.assertEqual((r.returncode, r.stderr.decode()), (0, ""))
        return json.loads(r.stdout.decode() or "{}")

    def runs(self):
        f = self.root / ".git/runs"
        return len(f.read_text().splitlines()) if f.exists() else 0

    def passed_before(self):
        """Start from a state that passed once, and reset the run counter."""
        self.stop(0)
        (self.root / ".git/runs").unlink()

    def assertBlocks(self, out, *words):
        self.assertEqual(out.get("decision"), "block", out)
        for w in words:
            self.assertIn(w, out["reason"])

    def assertWarns(self, out, *words):
        self.assertNotIn("decision", out)
        for w in words:
            self.assertIn(w, out.get("systemMessage", ""))

    # ---- when the test runs
    def test_first_stop_tests_then_stays_silent(self):
        self.assertWarns(self.stop(0), "pass")
        self.assertEqual(self.stop(0), {})
        self.assertEqual(self.read(".git/runs"), "args: --rebuild\n")

    def test_pmarineviewer_and_ignored_files_do_not_trigger(self):
        self.passed_before()
        self.write(PMV, "changed\n")
        self.write("ignored/x", "changed\n")
        self.assertEqual(self.stop(1), {})
        self.assertEqual(self.runs(), 0)

    def test_new_deleted_and_other_library_files_trigger(self):
        for change in (lambda: self.write(GEOM, "changed\n"),
                       lambda: self.write("ivp/src/lib_marineview/New.cpp", "new\n"),
                       lambda: (self.root / LIB).unlink()):
            self.passed_before()
            change()
            self.assertWarns(self.stop(0), "pass")
            self.assertEqual(self.runs(), 1)

    def test_new_branch_and_commit_do_not_skip_the_check(self):
        self.passed_before()
        self.write(LIB, "changed\n")
        self.git("checkout", "-q", "-b", "feature")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qam", "y")
        self.assertBlocks(self.stop(1), LIB)

    def test_background_tasks_postpone_the_check(self):
        self.passed_before()
        self.write(LIB, "changed\n")
        self.assertWarns(self.stop(1, background_tasks=[{"id": "1"}]), "postponed")
        self.assertEqual(self.runs(), 0)
        self.assertBlocks(self.stop(1))

    # ---- visual difference
    def test_difference_blocks_once_and_changes_no_file(self):
        self.passed_before()
        self.write(LIB, "changed\n")
        self.assertBlocks(self.stop(1), "DIFFERENT", LIB, "fake test output")
        self.assertWarns(self.stop(1, stop_hook_active=True), "DIFFERENT", LIB)
        self.assertWarns(self.stop(1), "DIFFERENT", LIB)        # next turn: still a warning
        self.assertEqual(self.runs(), 1)                        # but no new run
        self.assertEqual(self.read(LIB), "changed\n")

    def test_failed_fix_warns_instead_of_looping(self):
        self.passed_before()
        self.write(LIB, "changed\n")
        self.assertBlocks(self.stop(1))
        self.write(LIB, "wrong fix\n")
        self.assertWarns(self.stop(1, stop_hook_active=True), "DIFFERENT")
        self.assertEqual(self.runs(), 2)

    def test_undoing_the_change_needs_no_new_run(self):
        self.passed_before()
        self.write(LIB, "changed\n")
        self.stop(1)
        self.write(LIB, "original\n")
        self.assertEqual(self.stop(1, stop_hook_active=True), {})
        self.assertEqual(self.runs(), 1)

    # ---- could not run
    def test_could_not_run_is_unverified_and_retried_next_turn(self):
        self.passed_before()
        self.write(LIB, "does not compile\n")
        self.assertBlocks(self.stop(2), "UNVERIFIED", "fake test output")
        self.assertWarns(self.stop(2, stop_hook_active=True), "UNVERIFIED")
        self.assertEqual(self.runs(), 1)
        self.assertWarns(self.stop(0), "pass")                  # e.g. Xvfb was installed
        self.assertEqual(self.runs(), 2)

    # ---- goldens and other machines
    def test_golden_update_by_the_user_is_kept_and_mentioned(self):
        self.passed_before()
        self.write(GOLDEN, "new look\n")
        self.assertWarns(self.stop(0), "pass", "test files themselves changed", GOLDEN)
        self.assertEqual(self.read(GOLDEN), "new look\n")

    def test_changed_settings_are_mentioned(self):
        self.passed_before()
        self.write(".claude/settings.json", "changed\n")
        self.assertWarns(self.stop(0), ".claude/settings.json")

    def test_claude_is_not_blamed_where_it_never_passed(self):
        self.assertWarns(self.stop(1), "never passed on this machine")

    # ---- switches
    def test_disable_and_other_modes_do_nothing(self):
        self.assertEqual(self.stop(1, env={"SIBLINGS_GUARD_DISABLE": "1"}), {})
        self.assertEqual(self.stop(1, mode="prompt"), {})
        self.assertEqual(self.stop(1, mode="pretool"), {})
        self.assertEqual(self.runs(), 0)


if __name__ == "__main__":
    unittest.main()
