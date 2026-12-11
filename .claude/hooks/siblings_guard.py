#!/usr/bin/env python3
"""siblings_guard - Claude Code hook that keeps alogview and geoview looking
the same while pMarineViewer is reworked (SPEC.md A8).

If a turn changed files under ivp/src/lib_marineview/, ivp/src/app_alogview/
or ivp/src/app_geoview/, the Stop hook runs the golden-screenshot test
`tests/visual/siblings/run.sh --rebuild` (exit 0 pass, 1 visual difference,
2 could not run). On exit 1 the agent's changes of this turn to those folders
are reverted, unless the user declared them with a line
`visual-scope: <path ...>` in their own prompt.

Hook entry points (read the hook JSON on stdin):
  siblings_guard.py prompt    UserPromptSubmit: read 'visual-scope:' and
                              'visual-guard: off|on' lines, snapshot the worktree
  siblings_guard.py pretool   PreToolUse: deny edits of the test harness/goldens
  siblings_guard.py stop      Stop: diff worktree vs snapshot, test, revert, report

Manual commands (run from the repo):
  python3 .claude/hooks/siblings_guard.py status          scope + changes since snapshot
  python3 .claude/hooks/siblings_guard.py restore RUN_ID  put the rejected versions back

Snapshots are git trees written with a private index and a private object
directory under <git-dir>/visual-guard/; the repo's index, refs, stash and
worktree are never touched by taking one. Python 3 stdlib only.

Testing aid: SIBLINGS_GUARD_FAKE_RC=0|1|2 skips the real test and pretends
that exit code. Kill switch: SIBLINGS_GUARD_DISABLE=1 in Claude's environment.
"""

import fcntl
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

# ---------------------------------------------------------------- settings
TRIGGERS = ["ivp/src/lib_marineview/", "ivp/src/app_alogview/", "ivp/src/app_geoview/"]
HARNESS = "tests/visual/siblings/"
# Copied from the start-of-turn snapshot and run from there, so the test the
# agent is judged by cannot be changed during the turn.
TRUSTED = [HARNESS + "run.sh", HARNESS + "capture.py", HARNESS + "config.json",
           HARNESS + "golden/", HARNESS + "fixtures/",
           "tests/visual/compare.py", "tests/visual/requirements.txt"]
# The agent may not change these (PreToolUse deny; reverted at Stop) unless the
# user's visual-scope names a path inside one of them. tests/visual/compare.py
# belongs to the pMarineViewer harness and is only covered by TRUSTED.
PROTECTED = [HARNESS + "golden/", HARNESS + "config.json", HARNESS + "run.sh",
             HARNESS + "capture.py", HARNESS + "fixtures/", HARNESS + "make_alog_fixture.py",
             ".claude/hooks/"]
SELF_REL = ".claude/hooks/siblings_guard.py"
TEST_TIMEOUT_S = 1500          # build + capture; the Stop hook timeout is 1800 s
MAX_BLOCKS = 3                 # consecutive Stop blocks before we only warn
KEEP_RUNS = 20

SCOPE_RE = re.compile(r"(?im)^[ \t>*-]*visual-scope[ \t]*:[ \t]*(.*?)[ \t]*$")
GUARD_RE = re.compile(r"(?im)^[ \t>*-]*visual-guard[ \t]*:[ \t]*(on|off)\b")
WRITE_CMDS = {"rm", "mv", "cp", "tee", "truncate", "dd", "ln", "chmod", "touch", "install",
              "rsync", "patch", "convert", "magick", "unlink", "shred"}
GIT_WRITE_RE = re.compile(r"\bgit\s+(checkout|restore|apply|am|stash|mv|rm|reset|cherry-pick|"
                          r"revert|merge|pull|rebase|switch|clean)\b")
REDIRECT_RE = re.compile(r"(?<![0-9&])>>?\s*([^\s;&|]+)|\b[0-9]>>?\s*([^&\s;|][^\s;&|]*)")


# ---------------------------------------------------------------- helpers
def emit(obj):
    sys.stdout.write(json.dumps(obj))
    sys.stdout.flush()


def tail_text(text, n):
    return "\n".join(text.rstrip().splitlines()[-n:])


class GitError(RuntimeError):
    pass


def clean_env():
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


class Repo:
    def __init__(self, start):
        def plain(*args):
            r = subprocess.run(["git", "-C", str(start)] + list(args), env=clean_env(),
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if r.returncode != 0:
                raise GitError(r.stderr.decode(errors="replace").strip())
            return r.stdout.decode().strip()
        out = plain("rev-parse", "--show-toplevel", "--absolute-git-dir", "--git-common-dir")
        top, gdir, common = out.splitlines()
        self.root = Path(top)
        self.git_dir = Path(gdir)
        common = Path(common)
        if not common.is_absolute():
            common = (Path(start) / common).resolve()
        self.repo_objects = common / "objects"
        self.state_dir = self.git_dir / "visual-guard"
        self.obj_dir = self.state_dir / "objects"
        self.snap_index = self.state_dir / "index.snapshot"

    def git(self, *args, binary=False, check=True, index=None):
        env = clean_env()
        env["GIT_OBJECT_DIRECTORY"] = str(self.obj_dir)
        env["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = str(self.repo_objects)
        if index:
            env["GIT_INDEX_FILE"] = str(index)
        r = subprocess.run(["git", "-C", str(self.root)] + list(args), env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if check and r.returncode != 0:
            raise GitError("git %s: %s" % (" ".join(args), r.stderr.decode(errors="replace").strip()))
        return r.stdout if binary else r.stdout.decode(errors="replace")

    # -- state (one file per session) ----------------------------------
    def state_file(self, sid):
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", sid or "nosession")[:80]
        return self.state_dir / ("state-%s.json" % safe)

    def load_state(self, sid):
        try:
            with open(str(self.state_file(sid))) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def save_state(self, sid, st):
        self.state_dir.mkdir(parents=True, exist_ok=True)
        path = self.state_file(sid)
        tmp = path.with_suffix(".tmp")
        with open(str(tmp), "w") as f:
            json.dump(st, f, indent=2)
        os.replace(str(tmp), str(path))

    def lock(self, name):
        self.state_dir.mkdir(parents=True, exist_ok=True)
        f = open(str(self.state_dir / name), "w")
        fcntl.flock(f, fcntl.LOCK_EX)
        return f                    # closing the file releases the lock

    # -- snapshots -------------------------------------------------------
    def snapshot(self):
        """Tree id of the worktree: tracked + untracked files, minus ignored ones."""
        with self.lock("snapshot.lock"):
            self.obj_dir.mkdir(parents=True, exist_ok=True)
            if not self.snap_index.exists() and (self.git_dir / "index").exists():
                shutil.copyfile(str(self.git_dir / "index"), str(self.snap_index))  # stat cache
            self.git("add", "-A", "--", ".", index=self.snap_index)
            return self.git("write-tree", index=self.snap_index).strip()

    def changes(self, a, b):
        if a == b:
            return []
        parts = self.git("diff-tree", "-r", "-z", "--no-renames", "--name-status", a, b).split("\0")
        return [parts[i + 1] for i in range(0, len(parts) - 1, 2) if parts[i]]

    def entry(self, tree, path):
        out = self.git("ls-tree", "-z", tree, "--", path)
        if not out:
            return None
        meta = out.split("\t", 1)[0].split()
        return meta[0], meta[1], meta[2]

    def blob(self, sha):
        return self.git("cat-file", "blob", sha, binary=True)

    def files_in(self, tree, paths):
        out = self.git("ls-tree", "-r", "-z", "--name-only", tree, "--", *paths)
        return [p for p in out.split("\0") if p]

    def extract(self, tree, rel, dst):
        ent = self.entry(tree, rel)
        if ent is None or ent[1] != "blob":
            return False
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(self.blob(ent[2]))
        os.chmod(str(dst), 0o755 if ent[0] == "100755" else 0o644)
        return True

    def head_branch(self):
        return (self.git("symbolic-ref", "-q", "--short", "HEAD", check=False).strip()
                or self.git("rev-parse", "HEAD", check=False).strip())

    # -- revert ------------------------------------------------------------
    def restore_path(self, rel, tree, rejected_dir):
        """Make <rel> equal to its version in <tree>; keep the current one in rejected_dir."""
        p = self.root / rel
        had = p.is_symlink() or p.is_file()
        if had:
            dst = rejected_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(p), str(dst), follow_symlinks=False)
        ent = self.entry(tree, rel)
        if ent is None:                          # created during the turn -> delete
            if had:
                p.unlink()
                self._prune_dirs(p.parent)
            return "deleted"
        mode, typ, sha = ent
        if typ != "blob":
            return "skipped"
        data = self.blob(sha)
        p.parent.mkdir(parents=True, exist_ok=True)
        if mode == "120000":
            if had:
                p.unlink()
            os.symlink(data.decode(), str(p))
        else:
            tmp = p.with_name(p.name + ".siblings-guard.tmp")
            tmp.write_bytes(data)
            os.chmod(str(tmp), 0o755 if mode == "100755" else 0o644)
            os.replace(str(tmp), str(p))
        return "restored" if had else "recreated"

    def _prune_dirs(self, d):
        try:
            while d != self.root and self.root in d.parents and not any(d.iterdir()):
                d.rmdir()
                d = d.parent
        except OSError:
            pass


# ---------------------------------------------------------------- paths
def path_matches(path, entry):
    if entry in ("*", "all"):
        return True
    if any(c in entry for c in "*?["):
        return fnmatch.fnmatch(path, entry) or fnmatch.fnmatch(path, entry.rstrip("/") + "/*")
    e = entry.rstrip("/")
    return path == e or path.startswith(e + "/")


def under(path, prefixes):
    return any(path_matches(path, p) for p in prefixes)


def is_protected(path):
    return under(path, PROTECTED)


def unlocked(path, scope):
    """A protected path is only unlocked by a scope entry that itself lies inside
    a protected path, so 'all', 'tests/' or 'tests/visual/siblings/' never do."""
    for e in scope:
        if e in ("*", "all") or not path_matches(path, e):
            continue
        if under(e.rstrip("/"), PROTECTED) or under(e.rstrip("/") + "/", PROTECTED):
            return True
    return False


def parse_scope(prompt, root):
    """(scope list or None if no line, warnings). The last line wins."""
    m = None
    for m in SCOPE_RE.finditer(prompt or ""):
        pass
    if m is None:
        return None, []
    raw = [x.strip().strip("'\"`") for x in re.split(r"[,\s]+", m.group(1))]
    raw = [x[2:] if x.startswith("./") else x for x in raw if x]
    if not raw or raw[0].lower() in ("none", "clear", "off"):
        return [], []
    scope, warn = [], []
    for e in raw:
        if e.lower() in ("all", "*"):
            scope.append("*")
            continue
        if os.path.isabs(e):
            e = os.path.relpath(e, str(root))
        if e.startswith(".."):
            warn.append("ignored scope entry outside the repo: %s" % e)
            continue
        if not any(c in e for c in "*?[") and not (root / e.rstrip("/")).exists():
            warn.append("scope entry does not exist (yet): %s" % e)
        scope.append(e)
    return scope, warn


# ---------------------------------------------------------------- UserPromptSubmit
def cmd_prompt(data, repo):
    sid = data.get("session_id", "")
    st = repo.load_state(sid)
    first = not st
    if first:
        st = {"session_id": sid, "scope": [], "pending": False, "enabled": True}
    prompt = data.get("prompt", "")
    msgs, ctx = [], []

    g = None
    for g in GUARD_RE.finditer(prompt):
        pass
    if g is not None:
        st["enabled"] = g.group(1).lower() == "on"
        msgs.append("siblings-guard: %s for this session" % ("ON" if st["enabled"] else "OFF"))
        if not st["enabled"]:
            st["pending"] = False

    scope, warn = parse_scope(prompt, repo.root)
    if scope is not None:
        st["scope"] = scope
        msgs.append("siblings-guard: declared visual scope is now: %s" % (", ".join(scope) or "none"))
        ctx.append("siblings-guard: the user declared visual scope: %s. Changes there are still "
                   "tested against the alogview/geoview goldens at the end of the turn, but not "
                   "reverted." % (", ".join(scope) or "none"))
    msgs.extend("siblings-guard: " + w for w in warn)

    if st.get("enabled", True):
        if st.get("pending") and st.get("baseline_tree"):
            pass        # last turn was interrupted before Stop: keep its baseline
        else:
            st.update(baseline_tree=repo.snapshot(), baseline_branch=repo.head_branch(),
                      baseline_time=time.time(), pending=True, blocks=0,
                      last_checked_tree=None, last_result=None)
        if first:
            ctx.append("siblings-guard: when you stop, changes to %s are rebuilt and checked against "
                       "the alogview/geoview golden screenshots (tests/visual/siblings/). Undeclared "
                       "changes that fail are reverted. Never edit the goldens, config.json or the "
                       "harness to make it pass." % ", ".join(TRIGGERS))
        if st["scope"] and scope is None:
            msgs.append("siblings-guard: active visual scope: %s (clear with 'visual-scope: none')"
                        % ", ".join(st["scope"]))
    repo.save_state(sid, st)
    for old in repo.state_dir.glob("state-*.json"):    # forget sessions idle for 14 days
        if time.time() - old.stat().st_mtime > 14 * 86400:
            old.unlink()

    out = {}
    if ctx:
        out["hookSpecificOutput"] = {"hookEventName": "UserPromptSubmit",
                                     "additionalContext": "\n".join(ctx)}
    if msgs:
        out["systemMessage"] = "\n".join(msgs)
    if out:
        emit(out)
    return 0


# ---------------------------------------------------------------- PreToolUse
def deny(reason):
    emit({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                 "permissionDecision": "deny",
                                 "permissionDecisionReason": "siblings-guard: " + reason}})
    return 0


def _segments(cmd):
    return [s.strip() for s in re.split(r"[;&|\n]+|\$\(|`", cmd) if s.strip()]


def _first_word(seg):
    words = [w for w in seg.split() if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w)]
    while words and words[0] in ("sudo", "env", "command", "nohup", "time", "xargs"):
        words = words[1:]
    return os.path.basename(words[0]) if words else ""


def bash_writes_protected(cmd, scope):
    """Best effort only; the Stop hook reverts protected changes whatever made them."""
    if "--update-golden" in cmd and not unlocked(HARNESS + "golden/x.png", scope):
        return "'--update-golden' would overwrite golden screenshots; only the user runs it."
    if "siblings_guard" in cmd and re.search(r"\brestore\b", cmd):
        return "only the user restores rejected changes (in their own terminal)."

    def hits(text):
        if "visual-guard" in text:
            return "<git-dir>/visual-guard/ (hook state)"
        for p in PROTECTED:
            key = p.rstrip("/")
            if key in text and not unlocked(key + ("/x" if p.endswith("/") else ""), scope):
                return p
        if "siblings/" in text or "siblings_guard" in text:
            for short in ("golden", "config.json", "run.sh", "capture.py", "fixtures",
                          "make_alog_fixture", "siblings_guard"):
                if short in text:
                    full = next(p for p in PROTECTED if short in p)
                    if not unlocked(full.rstrip("/") + ("/x" if full.endswith("/") else ""), scope):
                        return full
        return None

    segs = _segments(cmd)
    if any(_first_word(s).startswith(("python", "perl", "ruby", "node")) for s in segs) and \
            re.search(r"open|write|copy|move|unlink|remove|rename|replace", cmd):
        t = hits(cmd)
        if t:
            return "this command looks like it modifies protected path %s." % t
    for seg in segs:
        w = _first_word(seg)
        if w in ("cp", "rsync", "install", "ln") and len(seg.split()) > 2:
            seg = seg.split()[-1]               # only the destination is written
        writer = (w in WRITE_CMDS or (w == "sed" and re.search(r"\s-i", seg))
                  or GIT_WRITE_RE.search(seg) or ("capture.py" in seg and "--out" in seg))
        t = hits(seg) if writer else None
        if not t:
            for m in REDIRECT_RE.finditer(seg):
                t = hits(m.group(1) or m.group(2) or "")
                if t:
                    break
        if t:
            return "this command looks like it modifies protected path %s." % t
    return None


def cmd_pretool(data, repo):
    st = repo.load_state(data.get("session_id", ""))
    if not st.get("enabled", True):
        return 0
    scope = st.get("scope", [])
    tool = data.get("tool_name", "")
    ti = data.get("tool_input") or {}
    hint = (" If the user wants this, they declare it in their own prompt, e.g. "
            "'visual-scope: tests/visual/siblings/golden/'.")
    if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        fp = ti.get("file_path") or ti.get("notebook_path") or ""
        if not fp:
            return 0
        absp = os.path.realpath(fp if os.path.isabs(fp) else os.path.join(data.get("cwd", "."), fp))
        if absp.startswith(str(repo.state_dir) + os.sep):
            return deny("the hook state in .git/visual-guard/ must not be edited.")
        rel = os.path.relpath(absp, str(repo.root))
        if rel.startswith(".."):
            return 0
        if is_protected(rel) and not unlocked(rel, scope):
            return deny("%s is protected (alogview/geoview goldens, test thresholds/masks, test "
                        "harness, fixture and hook must not be changed by the agent).%s" % (rel, hint))
        return 0
    if tool == "Bash":
        bad = bash_writes_protected(ti.get("command", ""), scope)
        if bad:
            return deny(bad + hint)
    return 0


# ---------------------------------------------------------------- the test
def run_test(repo, baseline, run_dir):
    """Run the start-of-turn copy of run.sh --rebuild. Returns (rc, output_tail, report)."""
    fake = os.environ.get("SIBLINGS_GUARD_FAKE_RC")
    if fake is not None:
        (run_dir / "diff").mkdir(parents=True, exist_ok=True)
        rep = {"fake": True, "results": [{"name": "fake_scene", "status": "FAIL" if fake == "1"
                                          else "PASS", "diff_pixels": 42, "threshold": 10}]}
        (run_dir / "diff" / "report.json").write_text(json.dumps(rep))
        return int(fake), "fake run, exit %s" % fake, rep

    harness = run_dir / "harness"
    files = repo.files_in(baseline, TRUSTED)
    if not any(f.startswith(HARNESS + "golden/") for f in files) or HARNESS + "run.sh" not in files:
        return 2, ("the test harness or its goldens are missing in the start-of-turn snapshot "
                   "(%s)" % HARNESS), None
    for rel in files:
        repo.extract(baseline, rel, harness / rel)
    hdir = harness / HARNESS
    env = dict(os.environ)
    env["SIBLINGS_REPO"] = str(repo.root)
    env.setdefault("MAKEFLAGS", "-j%d" % (os.cpu_count() or 2))
    log = run_dir / "run.log"
    with open(str(log), "wb") as f:
        p = subprocess.Popen(["bash", str(hdir / "run.sh"), "--rebuild"], cwd=str(repo.root),
                             env=env, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT)
        try:
            rc = p.wait(timeout=TEST_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            p.terminate()                     # run.sh forwards SIGTERM to its own child
            try:
                p.wait(timeout=60)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
            f.write(b"\n[siblings-guard] TIMEOUT after %d s\n" % TEST_TIMEOUT_S)
            rc = 2
    if rc not in (0, 1):
        rc = 2
    out = log.read_text(errors="replace")
    report = None
    # keep the evidence, publish it where the user expects it, drop the copy
    real = repo.root / HARNESS
    for sub in ("diff", "actual"):
        src = hdir / sub
        if not src.is_dir():
            continue
        shutil.copytree(str(src), str(run_dir / sub), dirs_exist_ok=True)
        (real / sub).mkdir(parents=True, exist_ok=True)
        for old in list((real / sub).glob("*.png")) + list((real / sub).glob("report.json")):
            old.unlink()
        for x in src.iterdir():
            if x.suffix == ".png":
                shutil.copy2(str(x), str(real / sub / x.name))
    rj = run_dir / "diff" / "report.json"
    if rj.exists():
        txt = rj.read_text().replace(str(hdir / "diff"), str(real / "diff"))
        (real / "diff" / "report.json").write_text(txt)
        try:
            report = json.loads(txt)
        except ValueError:
            report = None
    brief = tail_text(out, 25)
    if (hdir / ".rebuild.log").exists():
        shutil.copy2(str(hdir / ".rebuild.log"), str(run_dir / "rebuild.log"))
        if rc == 2:     # put the compiler's own messages first, make's chatter is useless
            errs = [l for l in (run_dir / "rebuild.log").read_text(errors="replace").splitlines()
                    if re.search(r"error|undefined reference|fatal", l, re.I)
                    and not l.startswith(("make", "gmake"))]
            if errs:
                brief = "compiler errors:\n" + "\n".join(errs[:15]) + "\n--- run.sh ---\n" + tail_text(out, 6)
    brief = brief.replace(str(hdir / ".rebuild.log"), str(run_dir / "rebuild.log"))
    shutil.rmtree(str(harness), ignore_errors=True)
    return rc, brief, report


def fmt_report(report):
    if not report:
        return ""
    rows = []
    for r in report.get("results", []):
        rows.append("  %-20s %-7s %s px (limit %s)%s" % (
            r.get("name"), r.get("status"), r.get("diff_pixels", "-"), r.get("threshold", "-"),
            ("  " + r["error"]) if r.get("error") else ""))
    return "\n".join(rows)


def prune_runs(repo):
    runs = sorted((repo.state_dir / "runs").glob("*"))
    for d in runs[:-KEEP_RUNS]:
        shutil.rmtree(str(d), ignore_errors=True)


# ---------------------------------------------------------------- Stop
def self_check(repo, baseline, raw, mode):
    """If this script was changed during the turn, run the start-of-turn version."""
    if os.environ.get("SIBLINGS_GUARD_TRUSTED"):
        return None
    me = Path(__file__).resolve()
    if me != (repo.root / SELF_REL).resolve():
        return None
    ent = repo.entry(baseline, SELF_REL)
    if ent is None:
        return None
    if hashlib.sha1(b"blob %d\0" % me.stat().st_size + me.read_bytes()).hexdigest() == ent[2]:
        return None
    trusted = repo.state_dir / "trusted_guard.py"
    repo.extract(baseline, SELF_REL, trusted)
    env = dict(os.environ)
    env["SIBLINGS_GUARD_TRUSTED"] = "1"
    r = subprocess.run([sys.executable, "-I", str(trusted), mode], input=raw, env=env,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    sys.stdout.buffer.write(r.stdout)
    sys.stderr.buffer.write(r.stderr)
    return r.returncode


def cmd_stop(data, repo):
    sid = data.get("session_id", "")
    st = repo.load_state(sid)
    if not st or not st.get("pending") or not st.get("baseline_tree") or not st.get("enabled", True):
        return 0
    baseline, scope = st["baseline_tree"], st.get("scope", [])
    if data.get("background_tasks"):
        return 0        # background work may still write; the next Stop checks it
    looping = bool(data.get("stop_hook_active"))
    if not looping:
        st["blocks"] = 0

    def allow(user_msg=None, done=True):
        if done:
            st["pending"] = False
        repo.save_state(sid, st)
        if user_msg:
            emit({"systemMessage": user_msg})
        return 0

    def block(reason, user_msg=None):
        if looping and st.get("blocks", 0) >= MAX_BLOCKS:
            return allow((user_msg or reason) + "\n(siblings-guard: stopped blocking after %d "
                         "attempts)" % MAX_BLOCKS)
        st["blocks"] = st.get("blocks", 0) + 1
        repo.save_state(sid, st)
        emit({"decision": "block", "reason": reason})
        return 0

    if repo.head_branch() != st.get("baseline_branch"):
        return allow("siblings-guard: the branch changed during the turn (%s -> %s); alogview/"
                     "geoview check skipped." % (st.get("baseline_branch"), repo.head_branch()))

    current = repo.snapshot()
    if current == st.get("last_checked_tree") and looping:
        res = st.get("last_result")     # nothing changed since our last verdict
        if res in ("pass", "declared-pass", None):
            return allow()
        return allow("siblings-guard: alogview/geoview check result stands: %s%s" % (
            res, " - the change is UNVERIFIED (run tests/visual/siblings/run.sh --rebuild)"
            if res == "error" else ""))

    paths = repo.changes(baseline, current)
    prot = [p for p in paths if is_protected(p) and not unlocked(p, scope)]
    run_id = time.strftime("%Y%m%d-%H%M%S") + "-%d" % os.getpid()
    run_dir = repo.state_dir / "runs" / run_id
    notes = []
    if prot:
        run_dir.mkdir(parents=True, exist_ok=True)
        m = revert(repo, prot, baseline, run_dir / "protected")
        notes.append("siblings-guard: your changes to PROTECTED test files were reverted (never "
                     "edit the goldens, config.json, the fixture, the harness or the hook):\n"
                     + fmt_manifest(m) + "\n  (backup: %s)" % (run_dir / "protected" / "rejected"))
        current = repo.snapshot()
    trig = [p for p in repo.changes(baseline, current) if under(p, TRIGGERS)]
    if not trig:
        st.update(last_checked_tree=current, last_result="pass")
        if notes and not looping:
            return block("\n".join(notes))
        return allow("\n".join(notes) or None)

    declared = [p for p in trig if under(p, scope)]
    undeclared = [p for p in trig if p not in declared]
    if sys.platform == "darwin":
        return allow("siblings-guard: %d file(s) in lib_marineview/alogview/geoview changed, but the "
                     "screenshot test only runs on Linux: UNVERIFIED." % len(trig))

    run_dir.mkdir(parents=True, exist_ok=True)
    try:
        with repo.lock("test.lock"):
            rc, out, report = run_test(repo, baseline, run_dir)
    finally:
        prune_runs(repo)
    after = repo.snapshot()
    table = fmt_report(report)
    diff_dir = repo.root / HARNESS / "diff"
    files_txt = "\n".join("  - %s%s" % (p, " (declared)" if p in declared else "") for p in trig)

    if rc == 0:
        st.update(last_checked_tree=current, last_result="declared-pass" if declared else "pass")
        msg = "siblings-guard: alogview/geoview golden screenshots PASS after changes to:\n" + files_txt
        if notes and not looping:
            return block("\n".join(notes + [msg]))
        return allow("\n".join(notes + [msg]))

    if rc == 2:
        st.update(last_checked_tree=current, last_result="error")
        msg = ("siblings-guard: the alogview/geoview screenshot test could NOT run (exit 2: build, "
               "capture or setup problem). Nothing was reverted; your changes to these files are "
               "UNVERIFIED:\n%s\n--- output tail (full log: %s) ---\n%s"
               % (files_txt, run_dir / "run.log", out))
        return block(msg + "\nIf the build failed, fix the code. If it is the environment (Xvfb, "
                     "venv, display), tell the user; do not use sudo and do not edit "
                     "tests/visual/siblings/.",
                     user_msg="siblings-guard: alogview/geoview check could not run; changes are "
                     "UNVERIFIED. Log: %s" % (run_dir / "run.log"))

    # rc == 1: visual difference
    if not undeclared:
        st.update(last_checked_tree=current, last_result="declared-fail")
        msg = ("siblings-guard: alogview/geoview look CHANGED (golden-screenshot test exit 1) after "
               "your declared changes:\n%s\n%s\nDiff images (golden | actual | highlight): %s, "
               "report: %s. Nothing was reverted because the user declared this scope. Tell the "
               "user which images changed; only the user approves new goldens "
               "(run.sh --update-golden)." % (files_txt, table, diff_dir, diff_dir / "report.json"))
        if not looping:
            return block("\n".join(notes + [msg]))
        return allow(msg)

    moved = set(repo.changes(current, after))       # edited while the test ran
    skipped = [p for p in undeclared if p in moved]
    m = revert(repo, [p for p in undeclared if p not in moved], baseline, run_dir)
    st.update(last_checked_tree=repo.snapshot(), last_result="reverted")
    lines = ["siblings-guard: the alogview/geoview golden-screenshot test FAILED (exit 1) after you "
             "changed shared code outside the declared visual scope (scope: %s)."
             % (", ".join(scope) or "none"),
             table,
             "Your changes of this turn to these files were REVERTED to their start-of-turn state:",
             fmt_manifest(m),
             "Diff images (golden | actual | highlight): %s, report: %s" % (diff_dir, diff_dir / "report.json"),
             "Your rejected versions: %s (the user can restore them with: "
             "python3 .claude/hooks/siblings_guard.py restore %s)." % (run_dir / "rejected", run_id),
             "bin/alogview and bin/geoview were built from the rejected code; rebuild with "
             "make -C build/ivp alogview geoview.",
             "pMarineViewer changes belong in ivp/src/pMarineViewer/ (CLAUDE.md). If changing "
             "alogview/geoview is intended, stop and ask the user to declare it with a line "
             "'visual-scope: <path>' in their next prompt. Do NOT touch the goldens or config.json."]
    if declared:
        lines.append("Declared files were kept and may also cause the difference: " + ", ".join(declared))
    if skipped:
        lines.append("Not reverted because they changed while the test ran: " + ", ".join(skipped))
    return block("\n".join(notes + lines),
                 user_msg="siblings-guard: reverted %d undeclared file(s) after a visual difference; "
                 "see %s" % (len(m), run_dir))


def revert(repo, paths, baseline, run_dir):
    run_dir.mkdir(parents=True, exist_ok=True)
    manifest = [{"path": p, "action": repo.restore_path(p, baseline, run_dir / "rejected")}
                for p in paths]
    (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2))
    return manifest


def fmt_manifest(m):
    return "\n".join("  - %s (%s)" % (x["path"], x["action"]) for x in m)


# ---------------------------------------------------------------- manual
def cmd_status(repo):
    for f in sorted(repo.state_dir.glob("state-*.json")):
        st = json.loads(f.read_text())
        print("%s: scope=%s enabled=%s pending=%s last=%s" % (
            f.name, st.get("scope"), st.get("enabled", True), st.get("pending"), st.get("last_result")))
        if st.get("pending") and st.get("baseline_tree"):
            for p in repo.changes(st["baseline_tree"], repo.snapshot()):
                tag = ("PROTECTED" if is_protected(p) else "trigger" if under(p, TRIGGERS) else "other")
                print("    %-9s %s" % (tag, p))
    runs = sorted((repo.state_dir / "runs").glob("*"))
    if runs:
        print("runs (restore with: restore RUN_ID):", " ".join(d.name for d in runs[-5:]))
    return 0


def cmd_restore(repo, run_id):
    run_dir = repo.state_dir / "runs" / run_id
    found = False
    for sub in (run_dir, run_dir / "protected"):
        mf = sub / "manifest.json"
        if not mf.exists():
            continue
        found = True
        for x in json.loads(mf.read_text()):
            src, dst = sub / "rejected" / x["path"], repo.root / x["path"]
            if x["action"] == "recreated":           # the agent had deleted it
                if dst.exists() or dst.is_symlink():
                    dst.unlink()
            elif src.exists() or src.is_symlink():
                dst.parent.mkdir(parents=True, exist_ok=True)
                if dst.is_symlink():
                    dst.unlink()
                shutil.copy2(str(src), str(dst), follow_symlinks=False)
            print("restored %s" % x["path"])
    if not found:
        print("no manifest in %s" % run_dir, file=sys.stderr)
        return 1
    return 0


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 1
    mode = argv[1]
    if mode in ("status", "restore"):
        repo = Repo(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
        return cmd_status(repo) if mode == "status" else cmd_restore(repo, argv[2])
    raw = sys.stdin.buffer.read()
    if os.environ.get("SIBLINGS_GUARD_DISABLE") == "1":
        return 0
    try:
        data = json.loads(raw.decode() or "{}")
    except ValueError:
        data = {}
    try:
        repo = Repo(os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd") or os.getcwd())
    except GitError:
        return 0
    try:
        if mode == "prompt":
            return cmd_prompt(data, repo)
        if mode == "pretool":
            return cmd_pretool(data, repo)
        if mode == "stop":
            # First of all: if this file was changed during the turn, let the
            # start-of-turn version decide (it also reverts the change).
            st = repo.load_state(data.get("session_id", ""))
            if st.get("pending") and st.get("baseline_tree"):
                rc = self_check(repo, st["baseline_tree"], raw, "stop")
                if rc is not None:
                    return rc
            return cmd_stop(data, repo)
        print("unknown mode %s" % mode, file=sys.stderr)
        return 1
    except Exception as e:          # never wedge the session on a hook bug
        sys.stderr.write("siblings-guard internal error in %s: %r\n" % (mode, e))
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
