# Agent permissions

*Written by Claude Code (Claude Opus 5.5). We both checked it and changed the relevant parts.*

What the coding agent (Claude Code) may do in this repo, and why. The rules live in
`.claude/settings.json`, which can't hold comments, so the reasons are written down here.
State: commit 7230325e5 plus the rules added on 2026-12-11 (force push, discarding work, pMarineViewer goldens)
and 2026-12-12 (`ask` for all of `tests/visual/`, replacing the four rules for goldens and configs; `allow` for the two
screenshot test runners; `utest` and `alltest.sh` moved from `allow` to `ask`; `deny` for `sudo`, `curl` and `wget`, and for key files, `~/.bashrc` and the Windows drives).

**How the rules work.** `deny` beats `ask`, and `ask` beats `allow`. Anything not listed falls back to
the session's permission mode: normally the agent asks; in auto mode a classifier decides. `Edit(...)`
rules cover every file-writing tool (Edit, Write, MultiEdit). Paths that start with `/` are relative to
the repo root. `Bash(...)` rules match the command text, so they are a speed bump, not a sandbox (see
"Known gaps"). That's why a hook checks the most important requirement (alogview and geoview
change only on purpose) a second time, on the result instead of the command.

## allow: runs without asking (12)

All of them are read-only or build/test only, so they are cheap to run without asking. "Build/test only" isn't harmless, though:
builds and tests execute code that the agent may have just edited (see "Known gaps").

| Rule | Why |
|---|---|
| `Bash(./build.sh *)` | Full MOOS + IvP build. Writes only `build/`, `bin/`, `lib/`, `include/`, all gitignored. |
| `Bash(./build-ivp.sh *)` | IvP-only rebuild, needed after every pMarineViewer change. |
| `Bash(./build-moos.sh *)` | MOOS-only rebuild (needed before IvP after a clean). |
| `Bash(./build-check.sh)` | Read-only: lists missing libs/apps after a build. Same step as CI. |
| `Bash(./build-utests.sh)` | Builds the unit testers into `build-utests/` and `bin/`. Same step as CI. |
| `Bash(make -C build/ivp *)` | Rebuilds a single target (`pMarineViewer`, `alogview`, …); much faster than a full build. |
| `Bash(git status *)` | Read-only. The agent must know the worktree state before it edits. |
| `Bash(git diff *)` | Read-only. Needed to check its own changes and the A8 `git diff main -- …` check. |
| `Bash(git log *)` | Read-only history. |
| `Bash(git show *)` | Read-only: one commit or file version. |
| `Bash(tests/visual/run.sh *)` | pMarineViewer screenshot test (SPEC A1), run after every GUI change, so a prompt each time would only slow us down. A normal run writes only to gitignored folders. `--update-golden` stays denied, because `deny` beats `allow`. |
| `Bash(tests/visual/siblings/run.sh *)` | Same for alogview and geoview (A8). One mode does write a tracked file: `--make-fixture` regenerates `fixtures/s1_alpha.alog`. That shows up in `git status`, and the hook names it. |

## ask: a human confirms each time (18)

Allowed in principle, but each call changes something that is hard to undo or has to stay the same.

| Rule | Why |
|---|---|
| `Edit(/ivp/src/lib_marineview/**)` | Shared base of pMarineViewer, alogview and geoview. CLAUDE.md says pMarineViewer changes go in `ivp/src/pMarineViewer/`; an edit here changes all three apps. That is sometimes intended, so a human decides; the sibling screenshots then show whether only the intended part changed (SPEC A8). |
| `Edit(/ivp/src/app_alogview/**)` | alogview changes only on purpose (A8). A pMarineViewer change rarely needs an edit there, so a human checks that it's intended. |
| `Edit(/ivp/src/app_geoview/**)` | Same as alogview. |
| `Edit(/.claude/settings.json)` | The agent must not loosen its own permissions without anyone noticing. |
| `Bash(git commit *)` | Commits go out under our names and are graded. A human reviews the diff and the message first. |
| `Bash(kill *)` | Added after a real incident in a session with Jann Heritier: a process-group kill ended the Claude session itself. A human checks the PID before any kill. CLAUDE.md asks the agent to stop only the PIDs it saved. |
| `Bash(pkill *)` | Kills by name, so it can hit our own pMarineViewer, MOOSDB or an unrelated mission. Same incident. |
| `Bash(killall *)` | Same as `pkill`. |
| `Edit(/tests/visual/**)` | Both screenshot harnesses, pMarineViewer (SPEC A1) and alogview/geoview (A8). Three things in there can make a visual change "pass": the goldens (only humans regenerate them, SPEC rule), the thresholds and masks in `config.json`, and the test code itself (`compare.py`, `capture.py`, `run.sh`). Running the tests doesn't trigger this rule, because the scripts write their output themselves. This rule is the main protection for these files: the hook only reports afterwards that they changed. |
| `Edit(/tests/metrics/**)` | The metric testing harness. Three things in there can make a change "pass": the baselines (only humans regenerate them, SPEC rule) and the test code itself (`screen_metrics.py`, `shortcuts.py`, `test_metrics.py`, `run.sh`). Running the tests doesn't trigger this rule, because the scripts write their output themselves. This rule is the main protection for these files: the hook only reports afterwards that they changed. |
| `Bash(git clean *)` | Deletes untracked files for good, e.g. uncommitted new tests  |
| `Bash(git checkout -- *)` | Overwrites uncommitted changes to the named files with no way back. |
| `Bash(git checkout .*)` | Same, for the whole worktree (`git checkout .`). |
| `Bash(git restore *)` | The newer spelling of `git checkout -- <file>`. |
| `Bash(rm -r*)` | Recursive delete (`rm -rf`, `rm -r -f`). One wrong path removes work that isn't in git. |
| `Bash(rm -fr*)` | Same, with the flags the other way round. |
| `Bash(utest *)` | Runs one unit-test `cases.utf` file, and with it whatever command that file names in `cmd=`. A human checks the file first. |
| `Bash(*alltest.sh*)` | `ivp/src_unit_tests/alltest.sh` runs all IvP unit tests (CI step) through `utest`, so the same applies. The pattern matches the script however it is called. |

## deny: never, not even when asked in a session (27)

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
| `Bash(*--update-golden*)` | Regenerating goldens would turn any visual change into the new "expected" look. Only a human runs it, each of us on our own machine (SPEC rule). Covers both `run.sh` scripts. |
| `Bash(sudo *)` | Root can change the whole machine, not just this repo, and git can't undo that. The agent never needs to type it: a human installs packages. No script in `tests/` calls it either. |
| `Bash(curl *)` | Could send code or logs out, or download something and run it. No build or test step calls it directly. |
| `Bash(wget *)` | Same as `curl`; without this rule it would be the obvious way around it. |
| `Read(~/.ssh/**)` | Holds the private SSH key, which can push to our GitHub repo without a password prompt. The agent never needs to see it; `git` reads it by itself. |
| `Read(~/.claude.json)` | Holds the Gemini API key in plain text. Added after the agent printed that key into its session log on 2026-12-12; the key has been replaced. |
| `Read(~/.claude/.credentials.json)` | Holds the Claude login. |
| `Read(//mnt/**)` | The Windows drives (`C:` and others) with private files that have nothing to do with this project. |
| `Edit(~/.ssh/**)` | A changed key or SSH config could lock us out or send pushes to another server. |
| `Edit(~/.bashrc)` | Runs in every new terminal, so a line added there would keep running after the session. `tests/visual/run.sh` also runs a part of it. |
| `Edit(//mnt/**)` | Nothing in this project belongs on the Windows drives, and git can't undo changes there. |
| `Edit(/tests/visual/golden/**)` | Never allow to edit the golden files of the visual regression testing, as it is important that we don't want to change them at all. |
| `Edit(/tests/metrics/baseline/**)` | Never allow to edit the baseline files of the metric testing, as it is important that we don't want to change them at all. |

## Hook: `.claude/hooks/siblings_guard.py`

Settings rules mostly see the command text. The hook looks at what actually changed on disk, whatever tool changed it (SPEC A8). It **detects and reports; it never blocks an edit or reverts a file**. Prevention is the job of the rules above.

| Event | What it does | Why |
|---|---|---|
| `Stop` (timeout 30 min) | Compares the watched files with the last version that passed on this machine. If they differ, it runs `tests/visual/siblings/run.sh --rebuild`. If that fails, the agent is told once, and the user sees a warning after every turn until it passes. | We notice when alogview or geoview looks different in one of the three tested scenes. |

**What it watches:**

- Sources: all `ivp/src/lib_*`, `app_alogview`, `app_geoview` and `ivp/src/CMakeLists.txt`.
- Test and setup files: `tests/visual/` (including the goldens, although they are gitignored), `.claude/hooks/` and `.claude/settings.json`. If one of these changed, the message to the user names it. That exposes the "make the test pass by changing the test" shortcut, but only after the fact.

**Kill switch.** `SIBLINGS_GUARD_DISABLE=1` in the environment Claude Code is started with. Only someone who starts the session can set it. Nothing in a prompt or in pasted text can switch the hook off.

**Changing a watched file on purpose.** For an intended visual change, a human looks at the diff images and runs `run.sh --update-golden`. The hook notices the new goldens and tests again at the end of the next turn. A human also edits the hook itself, because `Edit(/.claude/hooks/**)` is denied.

**Why not stricter.** The first version (about 650 lines of code) also blocked edits and reverted changes automatically. We replaced it on 2026-12-12 with about 70 lines, because testing showed that it skipped the check after a branch switch, could revert the user's own golden update, and didn't notice changes in `lib_geometry`. The price is that bad changes now have to be undone by hand. The important thing is though, that changes cannot reain unseen.

Tests: `python3 tests/hooks/test_siblings_guard.py`. Details: `tests/visual/siblings/README.md`.

## Hook: `.claude/hooks/metrics_guard.py`

Works like the siblings guard: it only reports and never blocks an edit or reverts a file. The result is **PASS**, **FAIL** or **could not run**.

| Event | What it does | Why |
|---|---|---|
| `Stop` (timeout 30 min) | If a watched file changed since the last check, it does four things. It rebuilds pMarineViewer and takes fresh screenshots with `tests/visual/run.sh`. It runs `tests/metrics/run.sh --test` and `tests/metrics/run.sh tests/visual/actual`. Then it compares the measured values with `tests/metrics/baseline/`. On FAIL or "could not run", the agent is told once, and the user sees the result after every turn until it passes. | GUI changes must not make the UI worse without anyone noticing, and the shortcuts must stay exactly the same (CLAUDE.md). |

- **FAIL means:**
  - Any shortcut was added or removed.
  - The self-tests fail.
  - Compared with the baseline, a screenshot has more overlapping widgets, more cut-off widgets, more text collisions, more distinct font sizes, or more text lines below WCAG AA.
  - Fewer vehicles were found, the map share dropped by more than 0.5 points, or the vehicle fill contrast is below 3:1.
  - The rules are the `RULES` list in the hook.
- **Watches:**
  - Sources: `ivp/src/pMarineViewer`, all `ivp/src/lib_*` and `ivp/src/CMakeLists.txt`.
  - Test files: `tests/metrics/` (including the baseline), the pMarineViewer capture files in `tests/visual/`, `.claude/hooks/` and `.claude/settings.json`. If one of these changed, the message names it.
- **State and locking:** the state is kept in `<git-dir>/metrics-guard.json`. The hook takes the same lock as the siblings guard, so the two never run `make` in `build/ivp` at the same time.
- **Kill switch:** `METRICS_GUARD_DISABLE=1`.

## Known gaps and proposed changes

The rules match command text, so these get through today:

| Gap | Example that gets through | Proposed fix |
|---|---|---|
| Force push from outside the agent's rules | A force push from a shell script, or from `bash -c "git push -f"` | Done for `main`: branch protection on GitHub is on, and it holds whatever tool pushes. Other branches are not covered. |
| Test files changed through Bash | A Python script that overwrites `config.json`, `compare.py` or `run.sh`; the `Edit(...)` rule may not see it | Accepted: the hook names the changed files at the end of the turn, and they show up in review before a commit. |
| Goldens changed through Bash | A Python script that overwrites a golden. Since 2026-12-12 the goldens are local and gitignored, so the change doesn't show up in `git status` or in review | Accepted: the hook watches the goldens and names the changed ones at the end of the turn. That message is the only sign, so it has to be read. |
| Hook switched off through Bash | A script that overwrites `.claude/hooks/siblings_guard.py` or removes its entry from `settings.json`. The hook can't report that it was disabled itself | Accepted: both files are in git, so the change shows up in `git status` and in review. |
| `sudo` inside a script | A script that calls `sudo`. The `sudo` rule only sees the command the agent types | Done for our own scripts: `tests/visual/run.sh` no longer calls `sudo mount` (2026-12-12). It starts Xvfb without the file socket, as `siblings/run.sh` does. |
| Network access other than `curl` and `wget` | A Python script that opens a connection | Accepted: the rules only match command text, so they can't stop this. |
