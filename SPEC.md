# SPEC: a modern, tested GUI for pMarineViewer

Jann Heritier, Maximilian von Neukirch, written by Claude · M1 draft · 2026-12-11

**Goal.** Modernise pMarineViewer's look and interaction (theme, anti-aliasing, scale bar, click-for-info,
drag-to-pan, zoom toward the cursor, shortcut help, toolbar) **without changing behaviour that existing missions rely on**,
and leave it with GUI tests it does not have today.

## Acceptance criteria (definition of done)

Each criterion names the check that decides it. *(planned)* = check is written during the slice that needs it.

| # | Criterion | Check | Pass if |
|---|---|---|---|
| A1 | Look does not change unintentionally | `tests/visual/run.sh` (Xvfb, golden PNGs, masks for clock/appcast counters) | every image ≤ threshold differing px. Standard threshold = **5 px** (measured noise: up to 3 px); if an image differs by more, one of us compares it with the golden by hand. Can be overridden in `config.json` if needed. Each of us compares against goldens made on their own machine (Xvfb 1280×1024×24), see the rule for golden images below |
| A2 | The harness catches real changes | seeded bugs: shift one widget 2 px, change one colour, hide one vehicle | **3/3** seeded bugs make A1 fail |
| A3 | Left click unchanged | e2e *(planned)*: headless mission, `xdotool` click at known screen px, `aloggrep MVIEWER_LCLICK` | value matches `x=…,y=…,lat=…,lon=…,vname=…,counter=…`; x/y within ±1 m of the map point under the cursor (zoom 1 and zoom 4) |
| A4 | Shortcuts unchanged | shortcut dump *(planned)*, `diff` of dump on `main@b7a86b833` vs. branch | **0** of ~120 shortcuts changed or removed; new shortcuts only on keys unused before |
| A5 | Layout is sound | layout check *(planned)*: widget rects read in a test build, 4 sizes × 3 InfoCast layouts × {AppCast, RealmCast} | **0** overlapping or cut-off widgets in all 24 combos. Sizes: 700×500 (min), 800×600 (`xsmall`), 1000×750 (`small`), `full_screen=true` |
| A6 | Extracted logic is correct | `ivp/src_unit_tests` testers (`utest`) *(planned)*: screen↔map, zoom toward cursor, scale-bar length, contrast | all cases pass; zoom toward cursor keeps the map point under the cursor within 1 px |
| A7 | Theme is readable | contrast tester (A6) over every text/background pair of each theme | WCAG contrast ≥ **4.5:1** for text, ≥ 3:1 for vehicle shapes vs. map background |
| A8 | alogview and geoview change only on purpose | `tests/visual/siblings/run.sh --rebuild`: golden screenshots of alogview (s1_alpha fixture log) and geoview (`testfile.txt`, with and without image); plus `git diff main -- ivp/src/lib_marineview ivp/src/app_alogview ivp/src/app_geoview` to see if shared code changed at all | all 3 images ≤ **5 px** different (measured noise 0 px; seeded bugs of 34 px and 654 px caught), on every PR that touches shared code. If the PR changes alogview/geoview on purpose (e.g. a fix in `lib_marineview` that all three apps should get): the diff images show **only** the intended change, both of us check them, and a human then regenerates the goldens (rule below) |
| A9 | Builds and CI stay green | `.github/workflows/build.yml` (Ubuntu 24.04, macOS Intel + arm64) | all jobs green; no C++ newer than C++11 in `ivp/` |
| A10 | Old missions still run | `ivp/missions/s1_alpha` and `m2_berta` launched with unchanged `.moos` files | no new config warnings in the pMarineViewer appcast; all old params accepted |
| A11 | Users do better (headline, slice 6) | user study, fixed protocol below | raw success counts and times reported per task, old vs. new; no threshold, no significance claims (n = 6–8) |

**User-study protocol (fixed now, before the new GUI exists).** Tasks on `ivp/missions/m2_berta` (2 vehicles), max. 90 s each; success = the
participant states the right answer/ends in the right state within the time limit, judged against a written answer key:
T1 "Read vehicle A's current speed", T2 "Pan so the north-east waypoint is centred", T3 "Find the shortcut that toggles trails",
T4 "Zoom in on vehicle B until its name label is readable", T5 "Deploy all vehicles". Learning effects: counterbalanced,
half the participants start with the old GUI, half with the new one (assignment alternates by sign-up order). Optional SUS after each GUI.

## Edge cases and expected results

1. **Click on empty water** → `MVIEWER_LCLICK` posted exactly as today; no info panel opens; an open panel closes.
2. **Click where two vehicle shapes overlap** → info panel shows the vehicle whose centre is closest to the cursor; `MVIEWER_LCLICK` still posted once.
3. **Click on a stale vehicle** (no report > `stale_report_thresh`) → panel opens and marks the data as stale with its age.
4. **Drag starts on a vehicle in pan mode** → map pans, no vehicle is selected, no `MVIEWER_LCLICK` posted; a drag < 3 px counts as a click.
5. **Zoom toward the cursor at min/max zoom** → zoom is clamped; the map does not jump or drift.
6. **No vehicles yet** (viewer started before the first `NODE_REPORT`) → empty-state hint in the map; disappears with the first report.
7. **Window at minimum size 700×500, and toggled to full screen and back** → no widget overlaps or is cut off (A5); the toolbar collapses into the menu, nothing disappears.
8. **Vehicle name of 30 characters** → info panel and node browser truncate with "…", nothing overflows.
9. **A user's `.moos` sets old colour params** (`background`, `vehicles_*_color`) → those values win over the theme.
10. **A new shortcut would collide with an existing key** → rejected by A4's dump diff.

## Out of scope

- Changing the look of alogview and geoview as a goal of its own. Some pMarineViewer changes will probably have to go into the shared
  `lib_marineview` and so change them too; that is allowed, but only on purpose and checked with their golden screenshots (A8).
  Changes to MOOS core or other apps.
- Native Windows; testing on real macOS hardware (CI macOS builds only; no macOS screenshots).
- Replacing FLTK 1.3 or fixed-function OpenGL; HiDPI; translations.
- New MOOS variables or a changed meaning for existing ones.
- Getting the upstream PR merged (we may open one; acceptance is up to the maintainer).

## Slices (in this order; each ends with its criteria passing)

1. **Harness** (A1, A2, A4, A5, A8 checks): golden screenshots with measured noise, seeded-bug proof, shortcut dump, layout check. *No GUI change before this is done.*
2. **Click and coordinates** (A3, A6): e2e `MVIEWER_LCLICK` test; extract screen↔map conversion into a tested function.
3. **Theme / look** (A7, edge 9): palette, fixed font sizes, anti-aliasing, scale bar, cursor coordinates, empty state; goldens re-approved by both of us.
4. **In-map interaction** (A6, edges 1–6): click-for-info panel, zoom toward cursor, drag-to-pan mode.
5. **Shortcut help + toolbar / layout** (A4, A5, edges 7, 10): help page generated from the menus; new layout. Fallback if A5 cannot be met: old layout + toolbar strip only, with a written report of what broke.
6. **User study** (A11): run protocol above on `main@b7a86b833` vs. final branch.

**Rule for golden images.** Text and map rendering differ between machines (about 50,000 px between Max's goldens and Jann's laptop, with
the same code), so goldens are only valid on the machine they were made on. Both of us create our own goldens once, from the unchanged
repo (`main@b7a86b833`), before any GUI change. The `golden/` and `actual/` images of both harnesses stay on each machine (gitignored).
After that, goldens are only re-generated (`run.sh --update-golden`) for an intended visual change, by a human, with the diff images
attached in the PR; once it is approved, each of us re-generates their own set. The agent may not edit the goldens
(`tests/visual/golden/`, `tests/visual/siblings/golden/`) or the thresholds in `config.json`.
