# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

MOOS-IvP: C++ autonomy middleware for (mostly marine) robots. Two layers:
- **MOOS** (`MOOS/`, vendored from Oxford): publish/subscribe middleware. `MOOSCore` (MOOSDB, `CMOOSApp`, comms), `MOOSEssentials` (pAntler, pLogger, …), `MOOSToolsUI` (FLTK GUI tools such as uMS, plus `fltkvw`), `MOOSGeodesy` (lat/lon ↔ local/UTM).
- **IvP** (`ivp/src/`): the IvP Helm (behavior-based multi-objective optimization over "interval programming" objective functions) plus ~100 MOOS apps, utilities and log tools.

The code is C++11 (`-std=c++11` is forced in `ivp/src/CMakeLists.txt`), so don't use newer language features in `ivp/`.

## Our project: a modern, tested GUI for pMarineViewer

This repo is a fork (`github.com/jann2811/moos-ivp-gui`) for a course project (milestone 0: 2026-11-23). The goal is to modernise pMarineViewer's look and interaction and give it GUI tests, without breaking how existing missions use it. Most of the code is inherited and untested. An upstream PR is optional.

- **Problem today:** about 120 mostly single-letter shortcuts with no help page, no way to click a vehicle to see its data, no drag-to-pan, jagged drawing, a cramped hand-positioned layout (`PMV_GUI::resizeWidgets()` in `ivp/src/pMarineViewer/PMV_GUI.cpp`), and no GUI tests.
- **Planned features.** Look: theme and colour palette, a fixed set of font sizes, anti-aliasing, scale bar and cursor coordinates, an empty state. Interaction: click a vehicle to see its info, a toolbar with a drag-to-pan mode, zoom toward the cursor, a shortcut help page generated from the menus.
- **Must not break:**
  - The default left click still posts `MVIEWER_LCLICK` with the right coordinates (`PMV_Viewer.cpp`).
  - All ~120 shortcuts stay the same. A shortcut dump taken before and after must show 0 changes.
  - alogview and geoview change only on purpose. Some changes will probably have to go into the shared `lib_marineview` and so change them too; then their golden screenshots (`tests/visual/siblings/run.sh`) must show only the intended change (see the pMarineViewer rule under "Marine viewers" below).
  - CI on Ubuntu and macOS stays green.
- **Tests we are building:**
  - An Xvfb harness with layout checks at four window sizes × all three InfoCast layouts: 0 overlapping or cut-off widgets.
  - Golden-screenshot comparison where it is practical.
  - Unit tests for logic pulled out of the GUI: screen↔map conversion, zoom toward the cursor, scale bar length, contrast.
  - An end-to-end test: run a headless mission, simulate clicks (e.g. `xdotool`), and check the MOOS logs with `aloggrep`.
- **Order of work:** build the test harness and layout checks first, before any layout change. Then go by risk level: (1) theme, (2) info and controls drawn inside the map, (3) new window layout. If (3) doesn't work out, keep the old layout, add only a toolbar strip, and report what broke and why.
- **Main risk:** reworking `resizeWidgets()` (full screen, three InfoCast layouts, AppCast vs. RealmCast) can break layouts unnoticed, especially on macOS, which we can't fully test. OpenGL/FLTK display is unreliable on WSL2; fall back to Xvfb and the CI machines.
- **Later, optional:** a user study with 6–8 students doing the same tasks on the old and new GUI (e.g. "find vehicle X's speed"), measuring success rates, with SUS if time allows.

## Build

Dependencies (Ubuntu, as in CI): `cmake build-essential patch libtiff5-dev libfltk1.3-dev freeglut3-dev libpng-dev libjpeg-dev libxinerama-dev libxft-dev`.

```bash
./build.sh               # MOOS then IvP, everything (runs build-moos.sh -mx && build-ivp.sh -mx)
./build.sh -m            # min-robot build: no GUI apps
./build.sh --clean       # rm -rf build/ bin/ lib/ include/
./build-moos.sh          # MOOS only (must be built before IvP)
./build-ivp.sh           # IvP only; extra args go to make (e.g. ./build-ivp.sh -j1 for readable errors)
./build-ivp.sh --nogui   # skip FLTK/OpenGL libs and apps
./build-check.sh         # report any expected libs/apps that are missing after a build
```

Outputs: executables in `bin/`, IvP static libs in `lib/`, intermediates in `build/MOOS/*` and `build/ivp`. Put `bin/` on `PATH`: `pAntler` and the test runner find programs through it.

To rebuild one target after an initial build: `make -C build/ivp <target>` (e.g. `pHelmIvP`, `geometry`).

MOOSGeodesy options (via `build.sh`/`build-moos.sh`): `--with-proj=on|off` (default on) and `--fetch-proj=auto|on|off`. With PROJ off, it uses the native UTM implementation in `MOOSGeodesyOriginal.cpp`. With fetch, it downloads PROJ 5.2.0 and patches it (`MOOS/MOOSGeodesy/cmake/proj-5.2.0.patch`) because the code uses the legacy `proj_api.h` API.

## Tests

Two separate test systems.

**IvP unit tests** (`ivp/src_unit_tests/`). These run in CI. Each `testXxx/` directory is a small CLI wrapper around one library function (mostly `lib_geometry`/`lib_mbutil`) and has a `cases.utf` file. The `utest` tool runs every line of the form `args # expected_output` against the command named in `cmd=`.
```bash
./build-utests.sh                          # build into build-utests/, binaries to bin/
cd ivp/src_unit_tests && ./alltest.sh      # run all (needs bin/ on PATH)
cd ivp/src_unit_tests/testAngleDiff && utest cases.utf -v   # run one
testSegRayCPA rx=5 ry=4 ra=90 x1=30 y1=34 x2=90 y2=34       # call a tester directly
```
To add a tester, create the directory and add it to the `APPS` list in `ivp/src_unit_tests/CMakeLists.txt`. A `.skip_test` file in a test directory makes its failure non-fatal.

**MOOSGeodesy CTest** (`MOOS/MOOSGeodesy/tests/NativeUTMTest.cpp`). It is only built when `BUILD_TESTING` is on and `MOOSGEODESY_USE_PROJ` is OFF:
```bash
./build-moos.sh --with-proj=off && (cd build/MOOS/MOOSGeodesy && ctest --output-on-failure)
```

## Architecture

### IvP build graph
`ivp/src/CMakeLists.txt` is the central registry. Libraries and apps are only built if they appear in one of these lists: `IVP_NON_GUI_LIBS`, `IVP_GUI_LIBS`, `ROBOT_APPS`, `IVP_NON_GUI_APPS`, `IVP_GUI_APPS`, `IVP_NON_GUI_APPS_DEPRECATED`. A new lib or app directory must be added to the right list. Every lib directory is put on the include path globally, so headers are included by bare name (`#include "MBUtils.h"`). Libraries are static and linked by short name (`geometry`, `mbutil`, `apputil`, `helmivp`, …) in each app's `CMakeLists.txt`.

### Naming conventions for directories under `ivp/src/`
- `p*`: processes / MOOS apps (pHelmIvP, pMarineViewer, pNodeReporter)
- `u*`: utilities; `uFld*` are field/shoreside simulation and comms apps (uFldNodeComms, uFldShoreBroker)
- `i*`: hardware interface apps
- `app_*`: standalone command-line tools, not MOOS apps (the `alog*` log tools, `nsplug` mission preprocessor, `geoview`, …)
- `lib_*`: libraries
- `dep_*` / `lib_dep_*`: deprecated, still built

### Anatomy of a MOOS app (e.g. `ivp/src/pEchoVar/`)
- `main.cpp` handles `--version/--example/--help/--interface/--web`, the `.moos` mission file and `--alias=`, then runs the app.
- `Xxx.cpp/.h` is the app class. It usually derives from `AppCastingMOOSApp` (`lib_apputil`) rather than raw `CMOOSApp`, and implements `OnNewMail`, `Iterate`, `OnStartUp`, `buildReport` (the appcast shown in uMAC/pMarineViewer) and `registerVariables`.
- `Xxx_Info.cpp/.h` holds the help, example config and interface text that `main.cpp` prints.
- `scripts/GenMOOSApp_AppCasting` and `scripts/GenBehavior` generate skeletons in this style.

### IvP Helm
`pHelmIvP` (app) sits on top of `lib_helmivp` (behavior set, mode logic, behavior factories, platform model), `lib_ivpcore`/`lib_ivpbuild`/`lib_ivpsolve` (building and solving IvP objective functions over heading/speed/depth domains) and `lib_behaviors` (`IvPBehavior` base class).

Concrete behaviors live in `lib_behaviors-marine`, `lib_behaviors-colregs` and `lib_dep_behaviors`. Built-in behaviors are registered **by hand** in `lib_helmivp/BFactoryStatic.cpp`: add both the name check and the `new BHV_Xxx(m_domain)` case. External behaviors load at runtime as shared libraries from directories in `IVP_BEHAVIOR_DIRS` (`BFactoryDynamic`).

### Marine viewers: pMarineViewer, alogview, geoview
These three GUI apps are siblings. None of them depends on another, but all three are built on `ivp/src/lib_marineview` (CMake target `marineview`):
- `MarineViewer` (an `Fl_Gl_Window`, the map canvas) is subclassed by `PMV_Viewer` (pMarineViewer), `NavPlotViewer` (alogview) and `GeoViewer` (geoview). Each subclass calls `MarineViewer::draw()`/`setParam()` and then the protected `draw*` helpers.
- `MarineGUI` (window and base menu `menu_[]`) → `MarineVehiGUI` (vehicle menus) → `PMV_GUI` and `REPLAY_GUI` (alogview). `GEO_GUI` derives from `MarineGUI` directly.
- `lib_geometry`, `lib_contacts`, `lib_mbutil` and MOOSGeodesy sit under all three as well.
- `lib_marineview/viewer_tree.txt` is out of date; trust the code.

**Rule: make pMarineViewer GUI changes in `ivp/src/pMarineViewer/`, not in `lib_marineview`.** That way alogview and geoview stay unchanged. In order of preference:
1. Change it in `PMV_GUI`/`PMV_Viewer`: add menu items in `PMV_GUI::augmentMenu()`; change inherited ones with `removeMenuItem()`/`setMenuAttrib()`/`setMenuItemColor()`; override the virtuals (`draw`, `handle`, `setParam`, `cb_Zoom_i`, `cb_HandleUpDown_i`, `cb_HandleLeftRight_i`, `updateXY`); handle new params in `PMV_Viewer::setParam()` before it falls back to the base class.
2. If a base routine isn't virtual (for example, how a shape type is drawn), copy it into `PMV_Viewer` under a new name and call that copy.
3. Only if 1 and 2 won't work: add an opt-in hook or parameter to `lib_marineview` whose default keeps today's behaviour, and switch it on only from pMarineViewer.
4. Change shared behaviour in `lib_marineview` (or the libs under it) only when all three apps are meant to change. Then run `tests/visual/siblings/run.sh --rebuild`. It will fail; check in its `diff/` images that only the intended change shows up in alogview and geoview, and tell the user what changed. Never regenerate the goldens yourself: a human does that after reviewing the diff images (SPEC.md, rule for golden images).

### Missions
`ivp/missions/` and `ivp/missions-minicourse/` hold runnable example missions. Each has a `.moos` file (process config), a `.bhv` file (helm behaviors) and a `launch.sh`. Run one with `cd ivp/missions/s1_alpha && ./launch.sh 10` (the number sets time warp; `--nogui` skips the viewer). Larger missions template their `.moos`/`.bhv` files through `nsplug`, which writes `targ_*` files. Generated logs and `targ_*` files are gitignored.

**Stopping background processes** (Xvfb, pMarineViewer, MOOSDB, `pAntler`, mission processes): save each PID when you start it (`$!`) and stop only those PIDs. Never kill by process group (`kill -- -PGID`, `kill -9 -PGID`, `kill 0`): the group can include the Claude Code session itself, and killing it ends the session. `.claude/settings.json` denies these forms and asks before any `kill`/`pkill`/`killall`. To stop a mission, use `ktm` (kills only the MOOS processes) or the saved PIDs.

### Docker
`docker/moos-ivp/Dockerfile` builds a min-robot image and `docker/moos-ivp-gui/Dockerfile` a GUI image. CI builds both for amd64 and arm64 and pushes them on `main` and on tags.

## CI and contributing
`.github/workflows/build.yml` runs `./build.sh`, `./build-check.sh`, `./build-utests.sh` and `ivp/src_unit_tests/alltest.sh` on Ubuntu 24.04 and macOS (Intel and arm64). Changes must build on macOS/clang as well as GCC. Contributors must sign the CLA (`docs/licensing/CLA.md`), which a bot enforces on PRs.
