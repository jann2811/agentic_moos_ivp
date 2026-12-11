# Golden screenshots for alogview and geoview

alogview and geoview share `lib_marineview` with pMarineViewer. We change pMarineViewer, these two must keep
their look (SPEC.md, criterion A8). This harness starts each app on a fixed input under Xvfb, grabs its main
window and compares it with `golden/` (comparison code: `../compare.py`, shared with the pMarineViewer harness).

```bash
tests/visual/siblings/run.sh                  # capture + compare, ~15 s. Exit 0 pass, 1 diff, 2 could not run
tests/visual/siblings/run.sh --rebuild        # first `make -C build/ivp alogview geoview`, then test
tests/visual/siblings/run.sh --measure 5      # determinism: 5 captures, diff of all pairs
tests/visual/siblings/run.sh --update-golden  # accept the current look (humans only, own commit)
tests/visual/siblings/run.sh --make-fixture   # regenerate fixtures/s1_alpha.alog (~1 min)
```

Needs: a built repo (`bin/alogview`, `bin/geoview`), `xvfb`, `xdotool`, and `.venv` with Pillow (created on first run).
No sudo: on WSLg, where `/tmp/.X11-unix` is read-only, Xvfb runs with `-nolisten unix` on a display from `:90` up
and clients connect through the abstract socket.

## Scenes (`config.json`)

| image | app and input | covers |
|---|---|---|
| `alogview_survey` | `alogview fixtures/s1_alpha.alog --geometry=small --nowtime=250` | background image, vehicle shape, trail, seglist + vertices, labels, track/next points, both log plots, replay bar |
| `geoview_testfile` | `geoview ivp/src/app_geoview/testfile.txt` | background image (`MIT_SP.tif`), filled polygon + edges + label, seglist label, menus, text fields |
| `geoview_noimg` | `geoview ivp/src/app_geoview/testfile.txt -noimg` | window frame, menus, text fields (the map is empty in this mode) |

**Fixture.** The repo's own `.alog` files have no `NODE_REPORT`, so alogview would draw no vehicle.
`make_alog_fixture.py` runs `ivp/missions/s1_alpha` once headless (port 9102, time warp 10), deploys the vehicle,
logs the survey and part of the return, drops bulky variables alogview's main window does not draw (`BHV_IPF`,
actuator and helm/DB statistics: 6.4 MB → 2.0 MB) and adds a `REGION_INFO` line. alogview takes its background
image and start view from `REGION_INFO` and overrides `--zoom/--panx/--pany` with it.

## Evidence (2026-12-11, WSL2, Xvfb + Mesa llvmpipe)

- **Determinism:** `run.sh --measure 5` → 0 px difference in all 10 pairs, for all three images.
- **Seeded bugs** (made in `lib_marineview/MarineViewer.cpp`, rebuilt with `--rebuild`, then reverted):

  | seeded bug | alogview_survey | geoview_testfile | geoview_noimg |
  |---|---|---|---|
  | seglist vertices drawn 1 px larger (`glPointSize(vertex_size + 1)`) | **FAIL, 34 px** | pass, 0 | pass, 0 |
  | polygon edge colour 10 % less green (`edge_c.grn() * 0.9`) | pass, 0 | **FAIL, 654 px** | pass, 0 |

  After reverting both: 3/3 pass, 0 px.
- **Threshold:** 10 px per image (`config.json`). Noise is 0; the smallest seeded bug is 34 px.

## Limits

- Goldens are tied to this rendering stack (Xvfb + Mesa llvmpipe, FLTK 1.3, the fonts installed). On another
  machine first run `--measure`; if the goldens differ there, regenerate them on one agreed machine (or CI)
  instead of raising the threshold.
- Each scene shows one state. Popup windows (IPF, helm scope, var history), interaction and other alogview
  times are not covered. `geoview_noimg` covers no map drawing at all.
- Tested on Linux (WSL2) only. The fixture generator uses `/proc`; the `-nolisten unix` fallback relies on Linux abstract sockets and is only used when `/tmp/.X11-unix` is read-only. Not run on macOS.

## Claude Code hook (`.claude/hooks/siblings_guard.py`)

Registered in `.claude/settings.json`. It keeps a Claude Code agent from changing the look of alogview/geoview by accident.

- **UserPromptSubmit:** takes a snapshot of the worktree, including your own uncommitted and untracked files. The snapshot is a git tree built with a private index and object store in `.git/visual-guard/`, so your index, stash and refs are not touched.
- **PreToolUse:** refuses agent edits to `golden/`, `config.json`, `run.sh`, `capture.py`, `fixtures/`, `make_alog_fixture.py` and `.claude/hooks/`, and refuses `--update-golden`.
- **Stop (end of each turn):** diffs the worktree against the snapshot. If anything under `ivp/src/lib_marineview/`, `ivp/src/app_alogview/` or `ivp/src/app_geoview/` changed, it runs `run.sh --rebuild`. This takes about 30 s, mostly build time. The test runs from the copy of the harness, goldens and `../compare.py` taken at the start of the turn, so editing them does not help. Changes elsewhere, e.g. `ivp/src/pMarineViewer/`, never trigger it. Any agent change to the protected files above is reverted.
  - exit 0: passes; you see a short note.
  - exit 1, change not declared: the agent's changes of this turn in those three folders are reverted to the snapshot. Your own earlier edits survive byte for byte. Files the agent created are deleted, and files it deleted come back. Claude is told why: diff images in `diff/` and `diff/report.json`.
  - exit 1, change declared: nothing is reverted. Claude is told once and has to tell you which images changed.
  - exit 2 (build, capture or setup failure): nothing is reverted. Claude is told once, with the compiler errors or log tail. After that it may stop, and you get a warning that the change is UNVERIFIED.

**Declare an intended change** with a line in *your* prompt. The agent cannot do this itself.
```
visual-scope: ivp/src/lib_marineview/            # dirs, files or globs; several separated by spaces
visual-scope: none                               # clear it
```
The scope lasts for the whole session. To let the agent touch protected files, the entry has to point inside them, e.g. `visual-scope: tests/visual/siblings/golden/`. `all` and `tests/` never unlock them. `--update-golden` stays denied by `.claude/settings.json`, so run it yourself.

**Restore rejected changes.** The agent's version of every reverted file is saved under `.git/visual-guard/runs/<RUN_ID>/rejected/`. The block message names the run, and the agent is not allowed to run the restore itself:
```bash
python3 .claude/hooks/siblings_guard.py status            # scope, pending changes, recent runs
python3 .claude/hooks/siblings_guard.py restore <RUN_ID>  # put the rejected versions back
```

**Disable temporarily:** write `visual-guard: off` in a prompt (back on with `visual-guard: on`), start Claude with `SIBLINGS_GUARD_DISABLE=1 claude`, or remove the three `siblings_guard.py` entries under `hooks` in `.claude/settings.json`.

**Limits:**
- It only runs on Linux. On macOS it warns that the change is UNVERIFIED.
- Changes you make in an editor *during* a turn, in those folders, are treated as the agent's. Files that change while the test runs are not reverted.
- If the turn is interrupted with Esc, no Stop happens. The snapshot is kept and checked at the next Stop.
- Ignored files (`build/`, `bin/`) are not snapshotted. After a revert, `bin/alogview` and `bin/geoview` are stale until rebuilt.
- Bash detection in PreToolUse is heuristic. The Stop-time revert of protected files and the trusted harness copy are the real guarantee. A Bash edit of the hook is caught only if it leaves the hook's `main()` intact; in that case the start-of-turn version runs. `.claude/settings.json` itself is not protected.
