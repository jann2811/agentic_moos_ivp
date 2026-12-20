# MOOS-IvP

[MOOS-IvP](https://moos-ivp.org/) is a set of open source C++ modules for providing autonomy on robotic platforms, in particular autonomous marine vehicles.

## From clean clone to code (written by Claud Opus 5.5)

This repository is a fork of MOOS-IvP in which we modernise the pMarineViewer GUI and add GUI tests. The goal and
the acceptance criteria are in [SPEC.md](./SPEC.md). This section takes you from an empty machine to your first
change, with or without the coding agent.

The steps are for **Ubuntu 24.04**, native or under WSL2. macOS builds in CI
([packages](./.github/workflows/build.yml), [notes](./README-OS-X.txt)), but the screenshot tests run on Linux only.

### 1. Install the packages

```bash
sudo apt update
# build
sudo apt install git cmake build-essential patch libtiff5-dev libfltk1.3-dev freeglut3-dev \
                 libpng-dev libjpeg-dev libxinerama-dev libxft-dev
# screenshot tests
sudo apt install xvfb xdotool python3-venv libgl1-mesa-dri fonts-dejavu-core fonts-dejavu-mono
```

The versions we use are listed in [TOOLS.md](./TOOLS.md).

### 2. Clone and build

```bash
git clone git@github.com:jann2811/agentic_moos_ivp.git
cd agentic_moos_ivp
./build.sh          # about 8 minutes on 8 cores; needs internet, because it downloads PROJ 5.2.0
./build-check.sh    # must end with PASS
```

Put this repo's `bin/` first on your `PATH`, because `pAntler` and the unit tests find the programs through it:

```bash
export PATH="$PWD/bin:$PATH"    # for this terminal; for all terminals, add it to ~/.bashrc with the full path
```

If you have another MOOS-IvP checkout, check that `which pAntler` points to this one.

### 3. See it run

```bash
cd ivp/missions/s1_alpha
./launch.sh 10      # 10 = ten times real time
```

pMarineViewer opens with one vehicle. Click **DEPLOY** to start the mission. Press Ctrl-C in the terminal to stop it.

### 4. Run the tests

From the repo root. The golden screenshots are not in git, because fonts and Mesa versions differ between machines. So
first create your own set, once, from an unchanged `main`, **before you change any code**:

```bash
tests/visual/run.sh --update-golden
tests/visual/siblings/run.sh --update-golden
tests/metrics/run.sh --write-baseline      # needs the pMarineViewer goldens from the first line
```

The metrics baseline (`tests/metrics/baseline/`) is not in git either, for the same reason.

Then run the tests:

| Command | What it checks |
|---|---|
| `./build-utests.sh && (cd ivp/src_unit_tests && ./alltest.sh)` | IvP unit tests, as in CI |
| `tests/visual/run.sh` | pMarineViewer looks the same as your golden screenshots |
| `tests/visual/siblings/run.sh` | alogview and geoview, which share code with pMarineViewer, look the same, or differ only where you meant them to |
| `tests/metrics/run.sh` | UI metrics (shortcuts, map share, overlaps, font sizes, contrast) compared with the baseline; see `tests/metrics/README.md` |

- `alltest.sh` lists four failed tests (`testLeftTurn`, `testIncIntString`, `testConvexHull`,
  `testBearingMinMaxToPoly`). They are marked as allowed to fail, so what counts is the exit code (`echo $?`), which must be 0.
- The screenshot tests open no window. The first run creates `.venv/` and installs Pillow into it.
- If a screenshot test fails, look at the images in `diff/` next to its `run.sh`. If it says that
  golden images are missing, create them as shown above. If it fails although you have changed nothing, check whether
  your fonts or Mesa version were updated since you made them. If so, make a new set from an unchanged `main`.

### 5. Start the coding agent

We use [Claude Code](https://code.claude.com/docs/en/setup), in the terminal or as the VS Code extension. Install it,
log in, and start it in the repo root, so that it finds our setup:

```bash
claude
```

It asks once whether you trust the folder. After that it loads these files by itself:

| File | Purpose |
|---|---|
| [CLAUDE.md](./CLAUDE.md) | Project knowledge and rules for the agent |
| [.claude/settings.json](./.claude/settings.json) | What it may do without asking, what it must ask for, and what is blocked. Reasons in [PERMISSIONS.md](./PERMISSIONS.md) |
| [.claude/hooks/siblings_guard.py](./.claude/hooks/siblings_guard.py) | Runs the alogview/geoview screenshot test when the agent finishes a turn and a watched file has changed |
| [.claude/hooks/metrics_guard.py](./.claude/hooks/metrics_guard.py) | Same trigger, for pMarineViewer: rebuilds it, takes fresh screenshots and compares the UI metrics and the shortcut list with `tests/metrics/baseline/`. It fails if a shortcut was added or removed or a metric got worse |

The repo needs no MCP servers or API keys.

A good first prompt, which changes nothing: *"Run the alogview/geoview screenshot test and explain the result."*
The end of the first turn takes longer, because both hooks run their tests once. They should then report
`siblings-guard: alogview and geoview screenshots pass.` and `metrics-guard: PASS - UI metrics are not worse than the baseline.`
If one says UNVERIFIED, its test could not run; the usual reason is that step 2 is not finished, or that the golden
images or the metrics baseline from step 4 are missing.

### 6. Make a change

1. Create a branch: `git switch -c my-change`.
2. Edit the code in [ivp/src/pMarineViewer/](./ivp/src/pMarineViewer/). Change `ivp/src/lib_marineview/` only if alogview and geoview, which use it too, should change as well. Then run `tests/visual/siblings/run.sh --rebuild` and check in its `diff/` images that only the intended change shows up.
3. Rebuild only the viewer, which takes seconds: `make -C build/ivp pMarineViewer`.
4. Run `tests/visual/run.sh`. If you changed the look on purpose, it fails, and the images in `tests/visual/diff/` show what changed.
5. Open a pull request to `main`. CI builds it on Ubuntu and macOS and runs the unit tests, but not the screenshot tests.

For a change of look that you intended, attach the images from `tests/visual/diff/` to the pull request. Once it is
approved, everyone makes a new set on their own machine with `tests/visual/run.sh --update-golden`. The same goes for
alogview and geoview (`tests/visual/siblings/diff/`, `tests/visual/siblings/run.sh --update-golden`). Only a person does
this, never the agent. The golden images are not committed.

## Installation

To install MOOS-IvP from source, clone this repository and follow the setup, dependency, build, and environment instructions for your platform:

* [GNU/Linux](./README-GNULINUX.txt)
* [macOS](./README-OS-X.txt)
* [Windows](./README-WINDOWS.txt)

## Project Objectives and Philosophy

* Platform Independence: The MOOS-IvP software typically runs on a dedicated computer for autonomy and sensing in the vehicle "payload" section.

* Module Independence: MOOS and the IvP Helm provide two architectures that enable the autonomy and sensing system to be built from distinct and independent modules.

* Nested Capabilities: MOOS and IvP Helm architectures both allow a system to be extended without any modifying or recompiling the core, publicly available free software.

## Project Organization

The project is situated at MIT, in the Department of Mechanical Engineering and the Center for Ocean Engineering as part of the Laboratory for Autonomous Marine Sensing Systems (LAMSS). Core developers are also part of the MIT Computer Science and Artificial Intelligence Lab, (CSAIL). Core MOOS software is maintained and distributed by the Oxford Robotics Institute (ORI).

MOOS stands for "Mission Oriented Operating Suite". IvP stands for "Interval Programming". MOOS-IvP is pronounced "moose i-v-p".

## Contributing and Licensing

We welcome contributions to MOOS-IvP! Please reference our [contribution policy](./CONTRIBUTING.md) and CLA for more details.

The MOOS and MOOS-IvP codebases are licensed under a mix of GPLv3, LGPLv3, and optionally, a commercial license. Please reference [COPYING.md](./COPYING.md) for more details.
