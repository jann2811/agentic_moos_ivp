# UI metrics for pMarineViewer

Numbers that describe the current GUI, so that every later change can be compared with it:

| Metric | Source | Script |
|---|---|---|
| Keyboard shortcuts: count, full list, conflicts | C++ source of the menus | `shortcuts.py` |
| Map share, widget overlaps, widgets cut off by the window edge | screenshot | `screen_metrics.py` |
| Font sizes (cap height in px), colliding labels | screenshot | `screen_metrics.py` |
| WCAG contrast of text, and of vehicle shapes against the map | screenshot | `screen_metrics.py` |

`screen_metrics.py` only needs a PNG of the viewer window. It never talks to the app, so screenshots of the old and the new GUI are measured the same way.

## Usage

```bash
tests/metrics/run.sh                     # golden screenshots + shortcuts, compared with baseline/
tests/metrics/run.sh path/to/shots/      # any screenshots; deltas to baseline/ for matching file names
tests/metrics/run.sh --test              # self-tests on synthetic images (no golden needed)
tests/metrics/run.sh --write-baseline    # write baseline/ from tests/visual/golden and the source
```

`baseline/` and `out/` are not in git: screenshots differ between machines (fonts, Mesa), so each machine makes its own
baseline, once, from an unchanged `main`, right after its goldens (`tests/visual/run.sh --update-golden`):
`tests/metrics/run.sh --write-baseline`. Without a baseline, `run.sh` shows the numbers without deltas and the
shortcut check cannot run.

Results go to `out/`: `metrics.md`, `metrics.json` and one `<name>.metrics.png` overlay per screenshot. Check the overlay before you trust a number:

- **Green frame:** the map.
- **Blue boxes:** widgets.
- **Orange boxes:** widgets cut off by the window edge.
- **Green or red boxes:** text lines, labelled `cap height | contrast`. Red means the line is below WCAG AA.
- **Magenta boxes:** colliding labels.
- **Yellow ring:** a vehicle.

The scripts can also be called directly, using the venv that `run.sh` sets up:

```bash
.venv/bin/python tests/metrics/screen_metrics.py shot.png --annotate /tmp/o --json m.json
python3 tests/metrics/shortcuts.py                 # Markdown list (standard library only)
python3 tests/metrics/shortcuts.py --check tests/metrics/baseline/shortcuts.tsv   # exit 1 on any change
```

`shortcuts.py --check` is the "shortcut dump before and after must show 0 changes" check from `CLAUDE.md`.

## Reference numbers (unchanged pMarineViewer, December 2026)

From the three golden screenshots of `tests/visual` (1000×750 window, `gui_size=small`, s1_alpha mission), taken on one
of our machines (Ubuntu, Xvfb). Your own `baseline/` holds the full numbers for your machine. The screenshot numbers may
differ slightly from these, but the shortcut numbers must match exactly.

**Shortcuts** (full list: `baseline/shortcuts.md`, or `python3 tests/metrics/shortcuts.py`):
- **111 menu shortcuts.** 107 exist from startup. 4 are added at runtime: two when the first vehicle reports (ReferencePoint) and two when a scope variable is added.
- Outside the menu there are Tab plus three mouse-wheel bindings.
- 44 shortcuts are bare keys and 14 are Shift+key. That makes 58 that fire without Ctrl or Alt.
- By menu: GeoAttr 33, BackView 32, InfoCasting 20, Vehicles 19, other menus 7.
- **3 key combinations are bound to two items each:**
  - `$`: Toggle Node Pulses / Toggle bearing_lines.
  - `Ctrl+a`: Toggle InfoCasting / Bearing-Absolute.
  - `Ctrl+r`: DropPoints clear last / Bearing-Relative.
- A Space handler in `MarineGUI::handle` is dead code: `PMV_GUI::handle` overrides it.

**Screenshots** (`baseline/screen_metrics.md`):

| Metric | Baseline |
|---|---|
| Map share | 60.1 % (700×645 of 1000×750) |
| Widgets / overlapping / cut off | 35 / 0 / 0 |
| Text collisions (spots) | initial_view 2, vehicle_at_waypoint 0, vehicle_moving 1 |
| Distinct font sizes (cap height on ≥ 2 lines) | 4: 7, 9, 10, 11 px. The smallest, 7 px, is the data fields at the bottom, about a 10 px font. |
| Text below WCAG AA (4.5:1) | 44 of 90 UI lines: all of the white-on-blue (`#5f75b6`) infocast and browser text, at 4.46:1. Map labels are 6.6–15:1. |
| Vehicle fill vs. map | 12–14:1 (yellow on dark water) |
| Vehicle outline vs. map | 1.4–1.6:1 (black on dark water: the outline is invisible) |
| Vehicle covered by its own label | 19–39 %. In `initial_view` the "alpha (DRIVE)" label is drawn across the vehicle. |

## How it measures, and where it can be wrong

The full method is in the docstring of `screen_metrics.py`. In short:

- **Map:** the largest rectangle of "textured" pixels. More than 90 % of FLTK widget pixels equal a neighbour, against about 4 % of map imagery. A map without background imagery is flat and won't be found; pass `--map-rect x,y,w,h` then.
- **Widgets:** FLTK frame lines, which are L-shaped bevel lines in fixed colours. An **overlap** is two framed boxes that intersect without one containing the other. **Cut off** means a frame that runs into the window edge without closing there.
  - Widgets drawn without a frame (`FL_NO_BOX`, `FL_FLAT_BOX`) are invisible to this check.
- **Text:**
  - In the UI, ink is any pixel that differs from the surrounding flat surface.
  - In the map, ink is any pixel that differs from a 15 px median of the imagery, and only single-colour (not anti-aliased) glyphs count.
  - Glyphs are grouped into lines.
  - A few scrollbar arrows and roof tops show up as stray "text". The overlay shows them.
- **Font size:** the cap/ascender height of each line in pixels. One font can show up at two neighbouring heights, because capitals and ascenders differ by about a pixel. Compare the histograms, not just the count.
- **Contrast:**
  - Text contrast uses the WCAG 2.x formula on the median of the 3 % of ink pixels that differ most from the background. For white-on-blue this gives exactly the nominal 4.46.
  - Thin dark text on white (the input fields) comes out lower than its nominal colour: about 9:1 instead of 21:1, because the strokes are never fully black after anti-aliasing.
  - Large text gets the 3:1 limit. Bold text is not detected.
- **Vehicle:** a cluster of black outline pieces in the map. The fill is the platform colour, chosen in preference to grey or white pixels. The background is the imagery median around it, and the pass mark is 3:1 (WCAG 1.4.11).
  - For a different outline colour, use `--vehicle-edge r,g,b`.

The self-tests (`run.sh --test`) build synthetic viewer images with known answers: an overlap, a cut-off widget, grey text of known contrast, a vehicle, and colliding labels. The detectors were also checked on edited goldens: a narrower crop finds the 4 cut-off widgets (menu bar, Val, DEPLOY, RETURN), and a button pasted over the Time field finds the overlap.

Compare screenshots only with a baseline from the same machine.
