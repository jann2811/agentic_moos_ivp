# Agent permissions

*Written by Claude Code (Claude Opus 5.5). Jann Heritier checked it and changed the relevant parts.*

What the coding agent (Claude Code) may do in this repo, and why. The rules live in
`.claude/settings.json`, which can't hold comments, so the reasons are written down here.
State: commit 7230325e5 plus the rules added on 2026-12-11 (force push, discarding work, pMarineViewer goldens)
and 2026-12-12 (`ask` for all of `tests/visual/`, replacing the four rules for goldens and configs).

**How the rules work.** `deny` beats `ask`, and `ask` beats `allow`. Anything not listed falls back to
the session's permission mode: normally the agent asks; in auto mode a classifier decides. `Edit(...)`
rules cover every file-writing tool (Edit, Write, MultiEdit). Paths that start with `/` are relative to
the repo root. `Bash(...)` rules match the command text, so they are a speed bump, not a sandbox (see
"Known gaps"). That's why a hook checks the most important requirement (alogview and geoview
look the same) a second time, on the result instead of the command.

## allow: runs without asking (12)

All of them are read-only or build/test only, so they are cheap to run without asking.

| Rule | Why |
|---|---|
| `Bash(./build.sh *)` | Full MOOS + IvP build. Writes only `build/`, `bin/`, `lib/`, `include/`, all gitignored. |
| `Bash(./build-ivp.sh *)` | IvP-only rebuild, needed after every pMarineViewer change. |
| `Bash(./build-moos.sh *)` | MOOS-only rebuild (needed before IvP after a clean). |
| `Bash(./build-check.sh)` | Read-only: lists missing libs/apps after a build. Same step as CI. |
| `Bash(./build-utests.sh)` | Builds the unit testers into `build-utests/` and `bin/`. Same step as CI. |
| `Bash(make -C build/ivp *)` | Rebuilds a single target (`pMarineViewer`, `alogview`, …); much faster than a full build. |
| `Bash(utest *)` | Runs one unit-test `cases.utf` file. Read-only. |
| `Bash(./alltest.sh)` | Runs all unit tests (CI step). Read-only. |
| `Bash(git status *)` | Read-only. The agent must know the worktree state before it edits. |
| `Bash(git diff *)` | Read-only. Needed to check its own changes and the A8 `git diff main -- …` check. |
| `Bash(git log *)` | Read-only history. |
| `Bash(git show *)` | Read-only: one commit or file version. |

## ask: a human confirms each time (15)

Allowed in principle, but each call changes something that is hard to undo or has to stay the same.

| Rule | Why |
|---|---|
| `Edit(/ivp/src/lib_marineview/**)` | Shared base of pMarineViewer, alogview and geoview. CLAUDE.md says pMarineViewer changes go in `ivp/src/pMarineViewer/`; an edit here changes all three apps (SPEC A8). |
| `Edit(/ivp/src/app_alogview/**)` | alogview must stay unchanged (A8). It's out of scope, so an edit there is almost always a mistake. |
| `Edit(/ivp/src/app_geoview/**)` | Same as alogview. |
| `Edit(/.claude/settings.json)` | The agent must not loosen its own permissions without anyone noticing. |
| `Bash(git commit *)` | Commits go out under our names and are graded. A human reviews the diff and the message first. |
| `Bash(kill *)` | Added after a real incident in a session with Jann Heritier: a process-group kill ended the Claude session itself. A human checks the PID before any kill. CLAUDE.md asks the agent to stop only the PIDs it saved. |
| `Bash(pkill *)` | Kills by name, so it can hit our own pMarineViewer, MOOSDB or an unrelated mission. Same incident. |
| `Bash(killall *)` | Same as `pkill`. |
| `Edit(/tests/visual/**)` | Both screenshot harnesses, pMarineViewer (SPEC A1) and alogview/geoview (A8). Three things in there can make a visual change "pass": the goldens (only humans regenerate them, SPEC rule), the thresholds and masks in `config.json`, and the test code itself (`compare.py`, `capture.py`, `run.sh`). Running the tests doesn't trigger this rule, because the scripts write their output themselves. This rule is the main protection for these files: the hook only reports afterwards that they changed. |
| `Bash(git clean *)` | Deletes untracked files for good, e.g. uncommitted new tests  |
| `Bash(git checkout -- *)` | Overwrites uncommitted changes to the named files with no way back. |
| `Bash(git checkout .*)` | Same, for the whole worktree (`git checkout .`). |
| `Bash(git restore *)` | The newer spelling of `git checkout -- <file>`. |
| `Bash(rm -r*)` | Recursive delete (`rm -rf`, `rm -r -f`). One wrong path removes work that isn't in git. |
| `Bash(rm -fr*)` | Same, with the flags the other way round. |

## deny: never, not even when asked in a session (15)

Edit `settings.json` yourself if you really need one of these.

| Rule | Why |
|---|---|
| `Edit(/docs/licensing/**)` | The CLA and licence texts are legal documents of the upstream project; the agent has no business changing them. |
| `Bash(git push --force*)` | Rewrites the shared fork's history and can destroy the other team member's commits. Plain push is still possible. Covers `--force-with-lease` too. |
| `Bash(git push * --force*)` | Same, with the flag after the remote/branch (`git push origin main --force`). |
| `Bash(git push -f*)` | Same, short flag. |
| `Bash(git push * -f*)` | Same, short flag after the remote/branch. |
| `Bash(git push *+*)` | Same, as a refspec with `+` (`git push origin +main`), which forces without any flag. |
| `Bash(git -C *)` | `git -C <dir> push --force` would get past every rule above, because they all start with `git push`. The agent can `cd` instead. |
| `Bash(git reset --hard*)` | Throws away uncommitted work with no way back. |
| `Bash(kill -- -*)` | Kill by process group. This form ended the Claude session (e8c7e39fc), because the group can include Claude Code itself. |
| `Bash(kill * -- -*)` | Same, with a signal before it (`kill -9 -- -PGID`). |
| `Bash(kill -* -*)` | Same, written without `--` (`kill -9 -PGID`). |
| `Bash(kill 0)` | Signals the whole current process group, including Claude Code. |
| `Bash(kill * 0)` | Same, with a signal (`kill -9 0`). |
| `Edit(/.claude/hooks/**)` | The guard hook must not be weakened by the agent it guards. A human edits it. |
| `Bash(*--update-golden*)` | Regenerating goldens would turn any visual change into the new "expected" look. Only a human runs it, in a commit of its own (SPEC rule). Covers both `run.sh` scripts. |

## Hook: `.claude/hooks/siblings_guard.py`

Settings rules mostly see the command text. The hook looks at what actually changed on disk, whatever tool changed it (SPEC A8). It **detects and reports; it never blocks an edit or reverts a file**. Prevention is the job of the rules above.

| Event | What it does | Why |
|---|---|---|
| `Stop` (timeout 30 min) | Compares the watched files with the last version that passed on this machine. If they differ, it runs `tests/visual/siblings/run.sh --rebuild`. If that fails, the agent is told once, and the user sees a warning after every turn until it passes. | We notice when alogview or geoview looks different in one of the three tested scenes. |

**What it watches:**

- Sources: all `ivp/src/lib_*`, `app_alogview`, `app_geoview` and `ivp/src/CMakeLists.txt`.
- Test and setup files: `tests/visual/`, `.claude/hooks/` and `.claude/settings.json`. If one of these changed, the message to the user names it. That exposes the "make the test pass by changing the test" shortcut, but only after the fact.

**Kill switch.** `SIBLINGS_GUARD_DISABLE=1` in the environment Claude Code is started with. Only someone who starts the session can set it. Nothing in a prompt or in pasted text can switch the hook off.

**Changing a watched file on purpose.** For an intended visual change, a human looks at the diff images and runs `run.sh --update-golden`. A human also edits the hook itself, because `Edit(/.claude/hooks/**)` is denied.

**Why not stricter.** The first version (about 650 lines of code) also blocked edits and reverted changes automatically. We replaced it on 2026-12-12 with about 70 lines, because testing showed that it skipped the check after a branch switch, could revert the user's own golden update, and didn't notice changes in `lib_geometry`. The price is that bad changes now have to be undone by hand. The important thing is though, that changes cannot reain unseen.

Tests: `python3 tests/hooks/test_siblings_guard.py`. Details: `tests/visual/siblings/README.md`.

## Known gaps and proposed changes

The rules match command text, so these get through today:

| Gap | Example that gets through | Proposed fix |
|---|---|---|
| Force push from outside the agent's rules | A force push from a shell script, or from `bash -c "git push -f"` | Branch protection on `main` on GitHub: it holds whatever tool pushes. |
| Test files changed through Bash | A Python script that overwrites a golden, `config.json`, `compare.py` or `run.sh`; the `Edit(...)` rule may not see it | Accepted: the hook names the changed files at the end of the turn, and they show up in review before a commit. |
| Hook switched off through Bash | A script that overwrites `.claude/hooks/siblings_guard.py` or removes its entry from `settings.json`. The hook can't report that it was disabled itself | Accepted: both files are in git, so the change shows up in `git status` and in review. |
| `sudo` and network not covered | `tests/visual/run.sh` calls `sudo mount`; `curl`/`wget` could send code out | Ask for `Bash(sudo *)`; ask for `Bash(curl *)` and `Bash(wget *)`. Remove `sudo` from `run.sh` (as `siblings/run.sh` already does). |
| Our own test runners need a prompt each time | `tests/visual/run.sh`, `tests/visual/siblings/run.sh` | Allow both: they write only to gitignored output folders, and `--update-golden` stays denied. |
