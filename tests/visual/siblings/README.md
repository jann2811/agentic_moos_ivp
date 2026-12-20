# Golden screenshots for alogview and geoview

alogview and geoview share `lib_marineview` with pMarineViewer. We change pMarineViewer; some of those changes will
probably have to go into `lib_marineview` and change these two as well. They may only change on purpose (SPEC.md,
criterion A8): for an intended change the diff images must show only that change, and a human then regenerates the goldens. This harness starts each app on a fixed input under Xvfb, grabs its main
window and compares it with `golden/` (comparison code: `../compare.py`, shared with the pMarineViewer harness).

```bash
tests/visual/siblings/run.sh                  # capture + compare, ~15 s. Exit 0 pass, 1 diff, 2 could not run
tests/visual/siblings/run.sh --rebuild        # first `make -C build/ivp alogview geoview`, then test
tests/visual/siblings/run.sh --measure 5      # determinism: 5 captures, diff of all pairs
tests/visual/siblings/run.sh --update-golden  # make your own goldens / accept the current look (humans only)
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
- **Threshold:** 5 px per image (`config.json`). Noise is 0; the smallest seeded bug is 34 px.

## Limits

- Goldens are tied to this rendering stack (Xvfb + Mesa llvmpipe, FLTK 1.3, the fonts installed). So they are
  gitignored, and everyone makes their own set once with `--update-golden`, from the unchanged code (SPEC.md, rule for
  golden images). Without goldens, `run.sh` exits 2. If the noise on your machine (`--measure`) is above 0 px, find out
  why instead of raising the threshold.
- Each scene shows one state. Popup windows (IPF, helm scope, var history), interaction and other alogview
  times are not covered. `geoview_noimg` covers no map drawing at all.
- Tested on Linux (WSL2) only. The fixture generator uses `/proc`; the `-nolisten unix` fallback relies on Linux abstract sockets and is only used when `/tmp/.X11-unix` is read-only. Not run on macOS.

## Claude Code hook (`.claude/hooks/siblings_guard.py`)

A Stop hook, registered in `.claude/settings.json`. It tells Claude and you when alogview or geoview no longer look the same. It never changes or reverts a file.

When Claude ends a turn, the hook compares the watched files with the last version that passed. If they differ, it runs `run.sh --rebuild` (about 20-30 s, longer if a lot has to be rebuilt).

- **Watched sources:** every `ivp/src/lib_*`, `app_alogview`, `app_geoview` and `ivp/src/CMakeLists.txt`. Changes in `ivp/src/pMarineViewer/` never trigger it.
- **Watched test files:** `tests/visual/` (including the goldens, although they are gitignored), `.claude/hooks/` and `.claude/settings.json`. If one of these changed, the message names it, so you can check that you wanted it.

| `run.sh` | What happens |
|---|---|
| 0, pass | You see a short note. This state becomes the new "last pass". |
| 1, visual difference | Claude is told once, with the changed files and the result table. It fixes its mistake, or tells you which images changed if you asked for the change. You see a warning after every turn until it passes. |
| 2, could not run | Same, with the build or setup error. The look is UNVERIFIED. The test is tried again at the next turn. |

**Accept an intended change:** look at `diff/`, then run `run.sh --update-golden` yourself. `.claude/settings.json` denies it to Claude. The hook notices the new goldens and tests again at the end of the next turn.

**First use on a machine:** make your goldens first (see Limits above). The first turn runs the test once. If it has never passed there (e.g. because the goldens are missing), the hook only warns you and doesn't blame Claude.

**Switch it off:** start Claude with `SIBLINGS_GUARD_DISABLE=1 claude`.

**Test the hook** (a few seconds, uses throwaway repos and a fake `run.sh`):
```bash
python3 tests/hooks/test_siblings_guard.py
```

**Limits:**
- It can't tell who made a change: you, Claude or a `git pull`. It only lists the files that differ from the last pass.
- It reports changes to goldens and test files, but doesn't prevent them. For goldens its message is the only sign, because they don't show up in `git status`. Prevention is up to the permission rules in `.claude/settings.json`.
- MOOSGeodesy is not watched, because `run.sh --rebuild` doesn't rebuild it.
- After a change is undone, `bin/alogview` and `bin/geoview` are stale until rebuilt: `make -C build/ivp alogview geoview`.
- While background tasks are running, the check is postponed to a later turn.
- The screenshots only work on Linux. On macOS the result is always UNVERIFIED.
