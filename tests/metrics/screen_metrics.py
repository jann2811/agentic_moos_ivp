#!/usr/bin/env python3
"""Measure UI metrics of a pMarineViewer screenshot.

Works on any PNG of the viewer window: no access to the running app is needed,
so old and new GUI versions can be compared on equal terms. Everything is
derived from pixels, by the heuristics described below; run with --annotate to
get an overlay image that shows what was detected, and check it before you
trust a number.

Metrics
-------
map        The map canvas (Fl_Gl_Window) is the largest rectangle of
           "textured" pixels. UI widgets are drawn in flat colours (>90 % of
           their pixels equal a neighbour), the map imagery is not (~4 %).
           map_share = map area / window area. If the map has no imagery
           (flat background) this fails; pass --map-rect x,y,w,h instead.

widgets    Every boxed FLTK widget (input, button, browser, menu bar,
           scrollbar, ...) draws a frame of one or two L-shaped bevel lines in
           fixed colours. Each line is a same-colour component whose bounding
           box is the widget; lines with (nearly) the same box are merged.
             overlaps  pairs of widgets whose boxes intersect (by more than
                       1 px) without one containing the other - what you get
                       when one widget is drawn over part of another. The
                       map rectangle takes part as a widget.
             cut_off   widgets whose frame runs into the window edge but is
                       not closed there: the widget continues beyond the
                       window.

text       Ink = pixels that differ from their background. In the UI the
           background is the exact colour of the surface around the text; in
           the map it is a 15x15 median of the imagery. Ink is split into
           glyph-sized components and grouped into text lines.
             cap height  rows from the top of the tallest glyphs to the
                         baseline of the line. A font's pixel size is about
                         cap height / 0.72 (sans) - reported as est_font_px.
             font sizes  distinct cap heights (seen on >= 2 lines) over all
                         lines with >= 3 glyphs (or as wide as 2.5x their
                         height), not counting lines in a collision. Expect
                         +-1 px of noise: capitals and ascenders differ by
                         about a pixel, so one font can show up as two
                         neighbouring heights. Compare histograms, not
                         just the count.
             collisions  labels printed on top of each other: text lines
                         whose boxes overlap, or map text lines that mix two
                         label colours or are > 1.8x as tall as their cap
                         height (overlapping labels merge into one line;
                         map labels are single-colour, not anti-aliased).
                         Counted as spots: findings that touch count once.

contrast   WCAG 2.x contrast ratio (L1 + 0.05) / (L2 + 0.05) with sRGB
           relative luminance.
             text     foreground = median colour of the 3 % of a line's ink
                      pixels that differ most from the background (the
                      solid stroke; anti-aliased and LCD-filtered edges are
                      ignored),
                      background = median of the surrounding non-ink pixels.
                      Pass mark 4.5:1, or 3:1 for large text (>= 24 px, or
                      >= 18.7 px bold - bold is not detected, so 24 px).
             vehicle  vehicles are closed shapes with an edge in the vehicle
                      edge colour (default black) inside the map. fill =
                      the most common non-edge colour inside the shape,
                      background = 15 px median of the imagery in a ring
                      3-8 px around it (labels next to it do not count).
                      A chromatic fill colour (the platform colour) is
                      preferred over grey/white shading or label pixels.
                      covered_by_text = share of the vehicle's convex hull
                      covered by detected label text.
                      Pass mark 3:1 (WCAG 1.4.11, non-text contrast).

Usage
-----
    screen_metrics.py IMG [IMG ...]               # table to stdout
    screen_metrics.py golden/ --json out.json     # all PNGs of a directory
    screen_metrics.py IMG --annotate outdir/      # write IMG overlays
    screen_metrics.py new/ --baseline base.json   # show deltas to a baseline
"""

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from scipy import ndimage as ndi
from scipy.spatial import ConvexHull

FRAME_MIN_SIDE = 8           # px, smallest widget frame considered
SURFACE_MIN = 120            # px of one colour that make a background surface
MAP_MEDIAN = 15              # px, median window for the map background
MAP_INK_DIST = 90            # RGB distance from map background that counts as ink
UI_INK_DIST = 40             # RGB distance from UI surface that counts as ink
GLYPH_H = (5, 40)            # px, height range of a glyph component
GLYPH_MAX_W = 80
LINE_RUN_H = 25              # px, horizontal ink runs this long are lines, not text
LINE_RUN_V = 18              # px, same for vertical runs
CAP_TO_EM = 0.72             # cap height / em for Helvetica-like fonts
AA_NORMAL, AA_LARGE, NONTEXT = 4.5, 3.0, 3.0
LARGE_TEXT_PX = 24


# ---------------------------------------------------------------------------
# Colour helpers
# ---------------------------------------------------------------------------
def rel_luminance(rgb):
    c = np.asarray(rgb, dtype=float) / 255.0
    c = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * c[..., 0] + 0.7152 * c[..., 1] + 0.0722 * c[..., 2]


def contrast(a, b):
    la, lb = float(rel_luminance(a)), float(rel_luminance(b))
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def hexcol(rgb):
    return "#%02x%02x%02x" % tuple(int(round(v)) for v in rgb)


def color_dist(a, b):
    d = a.astype(np.int32) - b.astype(np.int32)
    return np.sqrt((d * d).sum(-1))


# ---------------------------------------------------------------------------
# Map rectangle
# ---------------------------------------------------------------------------
def flat_mask(a):
    """True where a pixel equals its right or lower neighbour exactly."""
    eqr = (a[:, 1:] == a[:, :-1]).all(-1)
    eqd = (a[1:] == a[:-1]).all(-1)
    flat = np.ones(a.shape[:2], bool)
    flat[:-1, :-1] = eqr[:-1, :] | eqd[:, :-1]
    return flat


def largest_rectangle(mask):
    """(x, y, w, h) of the largest all-True axis-aligned rectangle."""
    h, w = mask.shape
    heights = np.zeros(w, dtype=np.int32)
    best = (0, 0, 0, 0, 0)
    for y in range(h):
        heights = np.where(mask[y], heights + 1, 0)
        stack = []
        for x in range(w + 1):
            cur = heights[x] if x < w else 0
            start = x
            while stack and stack[-1][1] >= cur:
                sx, sh = stack.pop()
                area = sh * (x - sx)
                if area > best[0]:
                    best = (area, sx, y - sh + 1, x - sx, sh)
                start = sx
            stack.append((start, cur))
    return best[1:]


def detect_map(a, flat):
    textured = ndi.uniform_filter((~flat).astype(float), size=9) > 0.5
    # labels, markers and grid lines inside the map are flat: fill those holes
    textured = ndi.binary_fill_holes(textured)
    # work on a 4x downsampled grid for speed, then refine edges at full size
    small = textured[::4, ::4]
    x, y, w, h = largest_rectangle(small)
    if w * h * 16 < 0.05 * flat.size:
        return None
    x0, y0, x1, y1 = x * 4, y * 4, min((x + w) * 4, flat.shape[1]), min((y + h) * 4, flat.shape[0])

    def col_ok(c):
        return textured[y0:y1, c].mean() > 0.5

    def row_ok(r):
        return textured[r, x0:x1].mean() > 0.5

    while x0 > 0 and col_ok(x0 - 1):
        x0 -= 1
    while x0 < x1 - 1 and not col_ok(x0):
        x0 += 1
    while x1 < flat.shape[1] and col_ok(x1):
        x1 += 1
    while x1 > x0 + 1 and not col_ok(x1 - 1):
        x1 -= 1
    while y0 > 0 and row_ok(y0 - 1):
        y0 -= 1
    while y0 < y1 - 1 and not row_ok(y0):
        y0 += 1
    while y1 < flat.shape[0] and row_ok(y1):
        y1 += 1
    while y1 > y0 + 1 and not row_ok(y1 - 1):
        y1 -= 1
    # the 9 px filter blurs the border by up to a pixel: trim flat edge rows/cols
    while x1 - x0 > 2 and (~flat[y0:y1, x0]).mean() < 0.5:
        x0 += 1
    while x1 - x0 > 2 and (~flat[y0:y1, x1 - 1]).mean() < 0.5:
        x1 -= 1
    while y1 - y0 > 2 and (~flat[y0, x0:x1]).mean() < 0.5:
        y0 += 1
    while y1 - y0 > 2 and (~flat[y1 - 1, x0:x1]).mean() < 0.5:
        y1 -= 1
    return (int(x0), int(y0), int(x1 - x0), int(y1 - y0))


# ---------------------------------------------------------------------------
# Surfaces (flat-colour background areas) and widget faces
# ---------------------------------------------------------------------------
def surfaces(a, outside_map):
    """Label image of same-colour connected areas >= SURFACE_MIN px outside the map.

    Returns (labels, colors) with labels 0 = not a surface.
    """
    code = (a[..., 0].astype(np.int32) << 16) | (a[..., 1].astype(np.int32) << 8) | a[..., 2]
    vals, counts = np.unique(code[outside_map], return_counts=True)
    labels = np.zeros(code.shape, np.int32)
    colors = [None]
    for v in vals[counts >= SURFACE_MIN]:
        lab, n = ndi.label((code == v) & outside_map)
        if n == 0:
            continue
        sizes = ndi.sum_labels(np.ones_like(lab), lab, index=np.arange(1, n + 1))
        for i in np.nonzero(sizes >= SURFACE_MIN)[0] + 1:
            colors.append(((v >> 16) & 255, (v >> 8) & 255, v & 255))
            labels[lab == i] = len(colors) - 1
    return labels, colors


def _frame_sides(comp):
    """Sides of the bbox that a thin component covers (>= 60 %), or None if not a frame."""
    h, w = comp.shape
    if h < FRAME_MIN_SIDE or w < FRAME_MIN_SIDE:
        return None
    n = comp.sum()
    band = np.zeros_like(comp)
    band[:2, :] = band[-2:, :] = band[:, :2] = band[:, -2:] = True
    if (comp & band).sum() < 0.9 * n:
        return None                       # pixels inside: not a frame line
    cover = {"top": comp[:2].any(0).mean(), "bottom": comp[-2:].any(0).mean(),
             "left": comp[:, :2].any(1).mean(), "right": comp[:, -2:].any(1).mean()}
    sides = {k for k, v in cover.items() if v >= 0.6}
    # an L (two adjacent sides) or more: one colour of a bevelled FLTK frame
    if len(sides) < 2 or sides in ({"top", "bottom"}, {"left", "right"}):
        return None
    return sides


def widget_frames(a, outside_map):
    """Widgets as FLTK draws them: rectangles outlined by bevel/frame lines.

    Every boxed FLTK widget (input, button, browser, menu bar, scrollbar, ...)
    draws its frame as one or two L-shaped lines of fixed colours. Each such
    line is a same-colour component whose bounding box is the widget. Lines
    with (nearly) the same box are merged into one widget.
    """
    code = (a[..., 0].astype(np.int32) << 16) | (a[..., 1].astype(np.int32) << 8) | a[..., 2]
    vals, counts = np.unique(code[outside_map], return_counts=True)
    raw = []
    for v in vals[counts >= 2 * FRAME_MIN_SIDE]:
        lab, n = ndi.label((code == v) & outside_map, structure=np.ones((3, 3)))
        for idx, sl in enumerate(ndi.find_objects(lab), start=1):
            if sl is None:
                continue
            sides = _frame_sides(lab[sl] == idx)
            if sides:
                raw.append([sl[1].start, sl[0].start, sl[1].stop, sl[0].stop, set(sides)])
    merged = []
    for x0, y0, x1, y1, sides in sorted(raw):
        for m in merged:
            if abs(m[0] - x0) <= 3 and abs(m[1] - y0) <= 3 and abs(m[2] - x1) <= 3 and abs(m[3] - y1) <= 3:
                m[0], m[1], m[2], m[3] = min(m[0], x0), min(m[1], y0), max(m[2], x1), max(m[3], y1)
                m[4] |= sides
                break
        else:
            merged.append([x0, y0, x1, y1, set(sides)])
    H, W = a.shape[:2]
    out = []
    for x0, y0, x1, y1, sides in merged:
        edges = [e for e, t in (("left", x0 == 0), ("top", y0 == 0), ("right", x1 == W), ("bottom", y1 == H)) if t]
        out.append(dict(x=int(x0), y=int(y0), w=int(x1 - x0), h=int(y1 - y0), frame=sorted(sides),
                        touches_edge=edges,
                        # the frame runs into the window edge but is not closed
                        # there: the widget continues beyond the window
                        cut_off=any(e not in sides for e in edges)))
    return out


def _intersect(a, b, tol=1):
    """Boxes share more than a tol-pixel strip."""
    return not (a["x"] + a["w"] <= b["x"] + tol or b["x"] + b["w"] <= a["x"] + tol or
                a["y"] + a["h"] <= b["y"] + tol or b["y"] + b["h"] <= a["y"] + tol)


def _contains(a, b, tol=1):
    return (a["x"] - tol <= b["x"] and a["y"] - tol <= b["y"] and
            a["x"] + a["w"] + tol >= b["x"] + b["w"] and a["y"] + a["h"] + tol >= b["y"] + b["h"])


def overlaps(widgets, map_rect):
    boxes = [dict(f, name=f"widget@{f['x']},{f['y']} {f['w']}x{f['h']}") for f in widgets]
    if map_rect:
        x, y, w, h = map_rect
        boxes.append(dict(x=x, y=y, w=w, h=h, name="map"))
    pairs = []
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            a, b = boxes[i], boxes[j]
            if _intersect(a, b) and not _contains(a, b) and not _contains(b, a):
                pairs.append([a["name"], b["name"]])
    return pairs


# ---------------------------------------------------------------------------
# Text
# ---------------------------------------------------------------------------
def ink_and_background(im, a, labels, colors, map_mask):
    """Per-pixel ink mask and background colour estimate."""
    bg = np.zeros_like(a)
    # UI: colour of the nearest surface pixel
    surf = labels > 0
    if surf.any():
        _, (iy, ix) = ndi.distance_transform_edt(~surf, return_indices=True)
        bg[:] = a[iy, ix]
    # map: median of the imagery
    med = np.array(im.filter(ImageFilter.MedianFilter(MAP_MEDIAN)))
    bg[map_mask] = med[map_mask]
    d = color_dist(a, bg)
    ink = np.where(map_mask, d > MAP_INK_DIST, (d > UI_INK_DIST) & ~surf)
    return ink, bg


def _mode_color(px):
    if len(px) == 0:
        return None, 0.0
    cols, cnt = np.unique(px.reshape(-1, 3), axis=0, return_counts=True)
    return cols[cnt.argmax()].astype(int), cnt.max() / len(px)


def _is_frame(comp):
    """A rectangle outline or straight line, not a glyph."""
    h, w = comp.shape
    if h < 12 or w < 12:
        return False
    border = np.ones_like(comp)
    border[3:-3, 3:-3] = False          # FLTK box frames are up to 3 px thick
    on_border = (comp & border).sum() / max(1, comp.sum())
    return on_border >= 0.9


def _long_runs(mask, axis, min_len):
    """Pixels of mask that belong to straight runs of >= min_len along axis."""
    m = mask if axis == 1 else mask.T
    out = np.zeros_like(m)
    for r in range(m.shape[0]):
        row = np.concatenate(([0], m[r].astype(np.int8), [0]))
        d = np.diff(row)
        starts, ends = np.nonzero(d == 1)[0], np.nonzero(d == -1)[0]
        for s0, e0 in zip(starts, ends):
            if e0 - s0 >= min_len:
                out[r, s0:e0] = True
    return out if axis == 1 else out.T


def strip_lines(ink):
    """Remove widget frames, separators and drawn lines from the ink mask.

    Glyphs that touch a frame (text in a narrow input field) would otherwise
    merge with it into one big component.
    """
    return ink & ~_long_runs(ink, 1, LINE_RUN_H) & ~_long_runs(ink, 0, LINE_RUN_V)


def text_lines(a, ink, bg, map_mask):
    ink = strip_lines(ink)
    lab, n = ndi.label(ink, structure=np.ones((3, 3)))
    glyphs = []
    for idx, sl in enumerate(ndi.find_objects(lab), start=1):
        h = sl[0].stop - sl[0].start
        w = sl[1].stop - sl[1].start
        if not (GLYPH_H[0] <= h <= GLYPH_H[1]) or w > GLYPH_MAX_W:
            continue
        comp = lab[sl] == idx
        npx = int(comp.sum())
        if (npx > 0.85 * w * h and w > 3) or _is_frame(comp):   # solid blob or outline
            continue
        cy, cx = sl[0].start + h // 2, sl[1].start + w // 2
        in_map = bool(map_mask[cy, cx])
        fg, share = _mode_color(a[sl][comp])
        back = np.median(bg[sl][comp], axis=0)
        # map text is drawn without anti-aliasing: one colour dominates its
        # pixels. Imagery that differs from its median (roofs, rocks) does not.
        if in_map and share < 0.3:
            continue
        glyphs.append(dict(x0=sl[1].start, y0=sl[0].start, x1=sl[1].stop, y1=sl[0].stop,
                           in_map=in_map, fg=fg, bg=back))
    glyphs.sort(key=lambda g: g["x0"])
    lines = []
    for g in glyphs:
        gh = g["y1"] - g["y0"]
        best = None
        for ln in lines:
            if ln["in_map"] != g["in_map"]:
                continue
            if g["in_map"]:
                if color_dist(ln["fg"], g["fg"]) > 60:
                    continue
            elif color_dist(ln["bg"], g["bg"]) > 8:
                continue
            ov = min(ln["y1"], g["y1"]) - max(ln["y0"], g["y0"])
            lh = ln["y1"] - ln["y0"]
            gap = g["x0"] - ln["x1"]
            if ov >= 0.6 * min(gh, lh) and -2 <= gap <= max(4, 1.0 * max(gh, lh)):
                best = ln
                break
        if best:
            best["glyphs"].append(g)
            best["x1"] = max(best["x1"], g["x1"])
            best["y0"] = min(best["y0"], g["y0"])
            best["y1"] = max(best["y1"], g["y1"])
        else:
            lines.append(dict(x0=g["x0"], y0=g["y0"], x1=g["x1"], y1=g["y1"], in_map=g["in_map"],
                              fg=g["fg"], bg=g["bg"], glyphs=[g]))
    keep = []
    for ln in lines:
        w, h = ln["x1"] - ln["x0"], ln["y1"] - ln["y0"]
        # single components: only merged multi-character tokens ("20") in the
        # UI; in the map a lone blob is more likely a marker than text
        if len(ln["glyphs"]) >= 2 or w >= (1.5 if ln["in_map"] else 1.0) * h:
            keep.append(ln)
    return keep


def line_geometry(ln, ink):
    """cap_px: height of the tallest glyph standing on the baseline.

    The baseline is the most common glyph bottom (descenders are a
    minority). Glyphs standing on it are capitals, digits and ascender
    letters, whose height is the font's cap/ascender height. A merged word
    is one glyph; its baseline is the lowest row with >= 25 % of the peak ink.
    """
    sub = ink[ln["y0"]:ln["y1"], ln["x0"]:ln["x1"]]
    rows = sub.sum(1).astype(float)
    if rows.max() == 0:
        return None
    bottoms = [g["y1"] for g in ln["glyphs"]]
    vals, cnt = np.unique(bottoms, return_counts=True)
    if cnt.max() > 1:
        base = int(vals[cnt.argmax()])
        on_base = [g for g in ln["glyphs"] if abs(g["y1"] - base) <= 1]
        cap = max(g["y1"] - g["y0"] for g in on_base)
    else:
        base = ln["y0"] + int(np.nonzero(rows >= 0.25 * rows.max())[0][-1]) + 1
        cap = base - (ln["y0"] + int(np.nonzero(rows > 0)[0][0]))
    return dict(cap_px=int(cap), full_px=int(ln["y1"] - ln["y0"]))


def line_contrast(ln, a, ink, bg):
    pad = 2
    y0, y1 = max(0, ln["y0"] - pad), min(a.shape[0], ln["y1"] + pad)
    x0, x1 = max(0, ln["x0"] - pad), min(a.shape[1], ln["x1"] + pad)
    m = ink[y0:y1, x0:x1]
    px = a[y0:y1, x0:x1][m]
    back = bg[y0:y1, x0:x1][m]
    if len(px) == 0:
        return None
    b = np.median(back, axis=0)
    d = color_dist(px, b[None, :])
    strong = px[d >= np.quantile(d, 0.97)]
    f = np.median(strong, axis=0)
    return dict(fg=hexcol(f), bg=hexcol(b), ratio=round(contrast(f, b), 2))


def _box(ln):
    return [int(ln["x0"]), int(ln["y0"]), int(ln["x1"] - ln["x0"]), int(ln["y1"] - ln["y0"])]


def merged_labels(ln, a, ink):
    """Why a map text line looks like several labels printed over each other.

    Overlapping labels merge into one line. Map labels are drawn in one
    colour without anti-aliasing, so a line with two strong colours, or one
    much taller than its own glyph height, is two labels on top of each other.
    """
    sl = np.s_[ln["y0"]:ln["y1"], ln["x0"]:ln["x1"]]
    px = a[sl][ink[sl]]
    cols, cnt = np.unique(px.reshape(-1, 3), axis=0, return_counts=True)
    order = np.argsort(-cnt)
    if len(order) > 1:
        c1 = cols[order[0]]
        for j in order[1:4]:
            if cnt[j] >= 0.25 * cnt[order[0]] and color_dist(cols[j], c1) > 60:
                return "two label colours"
    geo = line_geometry(ln, ink)
    if geo and geo["full_px"] > 1.8 * max(geo["cap_px"], 1) and len(ln["glyphs"]) >= 3:
        return "taller than one text line"
    return None


def collision_spots(coll, gap=2):
    """Number of places with colliding text: collision boxes that touch are one spot."""
    boxes = [b for c in coll for b in c["boxes"]]
    parent = list(range(len(boxes)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i, (x, y, w, h) in enumerate(boxes):
        for j in range(i):
            X, Y, Wd, Hd = boxes[j]
            if x <= X + Wd + gap and X <= x + w + gap and y <= Y + Hd + gap and Y <= y + h + gap:
                parent[find(i)] = find(j)
    return len({find(i) for i in range(len(boxes))})


def collisions(lines, a, ink):
    out = []
    for i in range(len(lines)):
        for j in range(i + 1, len(lines)):
            p, q = lines[i], lines[j]
            if not (p["x1"] <= q["x0"] or q["x1"] <= p["x0"] or p["y1"] <= q["y0"] or q["y1"] <= p["y0"]):
                out.append(dict(kind="boxes overlap", boxes=[_box(p), _box(q)]))
    for ln in lines:
        if ln["in_map"]:
            why = merged_labels(ln, a, ink)
            if why:
                out.append(dict(kind=why, boxes=[_box(ln)]))
    return out


# ---------------------------------------------------------------------------
# Vehicles
# ---------------------------------------------------------------------------
def _hull_mask(ys, xs, shape):
    """Filled convex hull of the given pixel coordinates, as a mask of `shape`."""
    pts = np.c_[xs, ys]
    m = Image.new("L", (shape[1], shape[0]), 0)
    try:
        hull = ConvexHull(pts)
        poly = [tuple(map(int, pts[i])) for i in hull.vertices]
        ImageDraw.Draw(m).polygon(poly, fill=1, outline=1)
    except Exception:          # degenerate (collinear) point set
        for x, y in pts:
            m.putpixel((int(x), int(y)), 1)
    return np.array(m, bool)


def vehicles(a, bg, ink_text, map_rect, edge_rgb, tol=10):
    """Vehicle shapes: clusters of edge-coloured outline pieces in the map.

    Labels drawn across a vehicle cut its outline into pieces, so pieces
    within 4 px of each other are clustered first.
    """
    if not map_rect:
        return []
    x, y, w, h = map_rect
    sub = a[y:y + h, x:x + w]
    subbg = bg[y:y + h, x:x + w]
    subtext = ink_text[y:y + h, x:x + w]
    edge = color_dist(sub, np.array(edge_rgb)[None, None, :]) <= tol
    clusters, _ = ndi.label(ndi.binary_dilation(edge, iterations=4) & ndi.binary_dilation(edge, iterations=4))
    out = []
    for idx, sl in enumerate(ndi.find_objects(clusters), start=1):
        if sl is None:
            continue
        comp = (clusters[sl] == idx) & edge[sl]
        ys, xs = np.nonzero(comp)
        if len(ys) < 8:
            continue
        hh, ww = ys.max() - ys.min() + 1, xs.max() - xs.min() + 1
        if max(hh, ww) < 5 or max(hh, ww) > 200:
            continue
        y0, x0 = sl[0].start + ys.min(), sl[1].start + xs.min()
        y1, x1 = y0 + hh, x0 + ww
        hull = _hull_mask(ys - ys.min(), xs - xs.min(), (hh, ww))
        box = sub[y0:y1, x0:x1]
        ring = np.zeros(edge.shape, bool)
        ring[max(0, y0 - 8):y1 + 8, max(0, x0 - 8):x1 + 8] = True
        ring[max(0, y0 - 3):y1 + 3, max(0, x0 - 3):x1 + 3] = False
        if ring.sum() < 10:
            continue
        # imagery estimate (15 px median), so labels next to the vehicle do not count
        back = np.median(subbg[ring], axis=0)
        inner = hull & ~edge[y0:y1, x0:x1] & (color_dist(box, back[None, None, :]) > 60)
        if inner.sum() < 4:
            continue
        cols, cnt = np.unique(box[inner].reshape(-1, 3), axis=0, return_counts=True)
        share = cnt / cnt.sum()
        # the platform colour: prefer a chromatic colour over the grey/white of
        # labels and shading drawn on top; fall back to the most common one
        chroma = (cols.max(1).astype(int) - cols.min(1)) > 40
        cand = np.nonzero(chroma & (share >= 0.1))[0]
        fill = cols[cand[cnt[cand].argmax()]] if len(cand) else cols[cnt.argmax()]
        covered = float((hull & subtext[y0:y1, x0:x1]).sum()) / max(1, hull.sum())
        out.append(dict(x=int(x + x0), y=int(y + y0), w=int(ww), h=int(hh),
                        fill=hexcol(fill), edge=hexcol(edge_rgb), background=hexcol(back),
                        fill_contrast=round(contrast(fill, back), 2),
                        edge_contrast=round(contrast(edge_rgb, back), 2),
                        interior_colors={hexcol(c): round(float(sh), 2) for c, sh in zip(cols, share) if sh >= 0.1},
                        covered_by_text=round(covered, 2)))
    return out


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------
def _stats(vals):
    if not vals:
        return None
    v = np.array(vals, float)
    return dict(n=len(v), min=round(float(v.min()), 2), p10=round(float(np.quantile(v, 0.1)), 2),
                median=round(float(np.median(v)), 2), max=round(float(v.max()), 2))


def analyse(path, map_rect=None, edge_rgb=(0, 0, 0)):
    im = Image.open(path).convert("RGB")
    a = np.array(im)
    H, W = a.shape[:2]
    flat = flat_mask(a)
    detected = "override" if map_rect else "textured"
    if not map_rect:
        map_rect = detect_map(a, flat)
        if not map_rect:
            detected = "not found"
    map_mask = np.zeros((H, W), bool)
    if map_rect:
        x, y, w, h = map_rect
        map_mask[y:y + h, x:x + w] = True

    labels, colors = surfaces(a, ~map_mask)
    widgets = widget_frames(a, ~map_mask)
    ov = overlaps(widgets, map_rect)
    cut = [f for f in widgets if f["cut_off"]]

    ink, bg = ink_and_background(im, a, labels, colors, map_mask)
    lines = text_lines(a, ink, bg, map_mask)
    ink = strip_lines(ink)
    tl = []
    for ln in lines:
        geo = line_geometry(ln, ink)
        con = line_contrast(ln, a, ink, bg)
        if not geo or not con:
            continue
        est_px = geo["cap_px"] / CAP_TO_EM
        large = est_px >= LARGE_TEXT_PX
        need = AA_LARGE if large else AA_NORMAL
        tl.append(dict(x=int(ln["x0"]), y=int(ln["y0"]), w=int(ln["x1"] - ln["x0"]), h=int(ln["y1"] - ln["y0"]),
                       where="map" if ln["in_map"] else "ui", glyphs=len(ln["glyphs"]),
                       cap_px=geo["cap_px"], est_font_px=round(est_px, 1),
                       fg=con["fg"], bg=con["bg"], contrast=con["ratio"], required=need,
                       passes_aa=con["ratio"] >= need))
    coll = collisions(lines, a, ink)
    in_coll = {tuple(b) for c in coll for b in c["boxes"]}
    # font sizes from text that clearly is a word or more, not from collided labels
    sized = [t for t in tl if (t["glyphs"] >= 3 or t["w"] >= 2.5 * t["h"])
             and (t["x"], t["y"], t["w"], t["h"]) not in in_coll]
    caps, cnts = np.unique([t["cap_px"] for t in sized], return_counts=True) if sized else ([], [])
    text_mask = np.zeros(ink.shape, bool)
    for ln in lines:
        if not ln["in_map"]:
            continue
        sl = np.s_[ln["y0"]:ln["y1"], ln["x0"]:ln["x1"]]
        # only pixels in the label's own colour: a vehicle touching its label
        # is grouped into the same text line
        text_mask[sl] |= ink[sl] & (color_dist(a[sl], np.array(ln["fg"])[None, None, :]) <= 60)
    veh = vehicles(a, bg, text_mask, map_rect, edge_rgb)

    def text_block(sel):
        return dict(lines=len(sel),
                    contrast=_stats([t["contrast"] for t in sel]),
                    below_aa=sum(1 for t in sel if not t["passes_aa"]),
                    below_3=sum(1 for t in sel if t["contrast"] < 3.0))

    by_bg = {}
    for t in tl:
        key = (t["where"], t["bg"] if t["where"] == "ui" else "imagery")
        by_bg.setdefault(key, []).append(t)
    contrast_by_background = [
        dict(where=k[0], bg=k[1], lines=len(v),
             typical_fg=max(set(t["fg"] for t in v), key=[t["fg"] for t in v].count),
             contrast_median=round(float(np.median([t["contrast"] for t in v])), 2),
             contrast_min=round(min(t["contrast"] for t in v), 2),
             below_aa=sum(1 for t in v if not t["passes_aa"]))
        for k, v in sorted(by_bg.items(), key=lambda kv: -len(kv[1]))]

    summary = dict(
        window=[W, H],
        map_rect=list(map_rect) if map_rect else None,
        map_detection=detected,
        map_share=round(map_rect[2] * map_rect[3] / (W * H), 4) if map_rect else None,
        widgets=len(widgets),
        widget_overlaps=len(ov),
        widgets_cut_off=len(cut),
        text_lines=len(tl),
        text_collisions=collision_spots(coll),
        font_cap_heights={int(c): int(n) for c, n in zip(caps, cnts)},
        # a height seen on a single line only is more likely noise than a font
        distinct_font_sizes=int(sum(1 for n in cnts if n >= 2)),
        smallest_cap_px=int(min((c for c, n in zip(caps, cnts) if n >= 2), default=0)) or None,
        text_ui=text_block([t for t in tl if t["where"] == "ui"]),
        text_map=text_block([t for t in tl if t["where"] == "map"]),
        contrast_by_background=contrast_by_background,
        vehicles=len(veh),
        vehicle_fill_contrast=_stats([v["fill_contrast"] for v in veh]),
        vehicle_edge_contrast=_stats([v["edge_contrast"] for v in veh]),
        vehicle_covered_by_text=max([v["covered_by_text"] for v in veh], default=None),
    )
    detail = dict(widgets=widgets, overlaps=ov, cut_off=cut, text=tl, collisions=coll, vehicles=veh)
    return summary, detail, im


def annotate(im, summary, detail, out_path):
    o = Image.blend(im, Image.new("RGB", im.size, (0, 0, 0)), 0.35)
    d = ImageDraw.Draw(o)
    if summary["map_rect"]:
        x, y, w, h = summary["map_rect"]
        d.rectangle((x, y, x + w - 1, y + h - 1), outline=(0, 255, 0), width=2)
    for f in detail["widgets"]:
        c = (255, 140, 0) if f["cut_off"] else (0, 160, 255)
        d.rectangle((f["x"], f["y"], f["x"] + f["w"] - 1, f["y"] + f["h"] - 1), outline=c)
    for t in detail["text"]:
        c = (0, 255, 0) if t["passes_aa"] else (255, 0, 0)
        d.rectangle((t["x"], t["y"], t["x"] + t["w"] - 1, t["y"] + t["h"] - 1), outline=c)
        d.text((t["x"] + t["w"] + 2, t["y"]), f'{t["cap_px"]}|{t["contrast"]:.1f}', fill=c)
    for c in detail["collisions"]:
        for x, y, w, h in c["boxes"]:
            d.rectangle((x - 2, y - 2, x + w + 1, y + h + 1), outline=(255, 0, 255))
    for v in detail["vehicles"]:
        d.ellipse((v["x"] - 6, v["y"] - 6, v["x"] + v["w"] + 6, v["y"] + v["h"] + 6), outline=(255, 255, 0), width=2)
        d.text((v["x"] + v["w"] + 8, v["y"] + v["h"] + 4), f'veh {v["fill_contrast"]:.1f}', fill=(255, 255, 0))
    o.save(out_path)


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
ROWS = [
    ("map share", lambda s: f'{s["map_share"]:.1%}' if s["map_share"] is not None else "n/a", "map_share"),
    ("map rect x,y,w,h", lambda s: ",".join(map(str, s["map_rect"])) if s["map_rect"] else "n/a", None),
    ("widgets (framed boxes)", lambda s: s["widgets"], "widgets"),
    ("widget overlaps", lambda s: s["widget_overlaps"], "widget_overlaps"),
    ("widgets cut off", lambda s: s["widgets_cut_off"], "widgets_cut_off"),
    ("text lines", lambda s: s["text_lines"], "text_lines"),
    ("text collisions", lambda s: s["text_collisions"], "text_collisions"),
    ("distinct font sizes", lambda s: s["distinct_font_sizes"], "distinct_font_sizes"),
    ("smallest cap height px", lambda s: s["smallest_cap_px"], "smallest_cap_px"),
    ("cap heights px (lines)", lambda s: " ".join(f"{k}({v})" for k, v in s["font_cap_heights"].items()), None),
    ("UI text contrast min/med", lambda s: _mm(s["text_ui"]["contrast"]), None),
    ("UI text lines < AA", lambda s: f'{s["text_ui"]["below_aa"]}/{s["text_ui"]["lines"]}', None),
    ("map text contrast min/med", lambda s: _mm(s["text_map"]["contrast"]), None),
    ("map text lines < AA", lambda s: f'{s["text_map"]["below_aa"]}/{s["text_map"]["lines"]}', None),
    ("vehicles found", lambda s: s["vehicles"], "vehicles"),
    ("vehicle fill contrast min", lambda s: s["vehicle_fill_contrast"]["min"] if s["vehicle_fill_contrast"] else "n/a", None),
    ("vehicle edge contrast min", lambda s: s["vehicle_edge_contrast"]["min"] if s["vehicle_edge_contrast"] else "n/a", None),
    ("vehicle covered by label text", lambda s: f'{s["vehicle_covered_by_text"]:.0%}' if s["vehicle_covered_by_text"] is not None else "n/a", "vehicle_covered_by_text"),
]


def _mm(st):
    return f'{st["min"]:.2f} / {st["median"]:.2f}' if st else "n/a"


def table(results, baseline=None):
    names = list(results)
    out = ["| metric | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
    for label, fn, key in ROWS:
        cells = []
        for n in names:
            v = fn(results[n])
            if baseline and key and n in baseline and baseline[n].get(key) is not None:
                old = baseline[n][key]
                new = results[n][key]
                if new != old:
                    v = f"{v} ({'+' if new > old else ''}{round(new - old, 4)})"
            cells.append(str(v))
        out.append(f"| {label} | " + " | ".join(cells) + " |")
    return "\n".join(out) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("images", nargs="+", help="PNG files or directories of PNGs")
    ap.add_argument("--json", help="write summary + details to this file")
    ap.add_argument("--annotate", metavar="DIR", help="write <name>.metrics.png overlays here")
    ap.add_argument("--map-rect", help="x,y,w,h of the map canvas (skip detection)")
    ap.add_argument("--vehicle-edge", default="0,0,0", help="r,g,b of vehicle outlines (default black)")
    ap.add_argument("--baseline", help="JSON written by --json earlier; show deltas")
    ap.add_argument("--markdown", help="also write the table plus per-image contrast breakdown here")
    args = ap.parse_args()

    paths = []
    for p in map(Path, args.images):
        paths += sorted(p.glob("*.png")) if p.is_dir() else [p]
    paths = [p for p in paths if not p.name.endswith(".metrics.png")]
    if not paths:
        ap.error("no PNG files given")
    map_rect = tuple(int(v) for v in args.map_rect.split(",")) if args.map_rect else None
    edge = tuple(int(v) for v in args.vehicle_edge.split(","))

    results, details = {}, {}
    for p in paths:
        s, d, im = analyse(p, map_rect, edge)
        results[p.stem], details[p.stem] = s, d
        if args.annotate:
            Path(args.annotate).mkdir(parents=True, exist_ok=True)
            annotate(im, s, d, Path(args.annotate) / f"{p.stem}.metrics.png")

    baseline = None
    if args.baseline:
        baseline = json.loads(Path(args.baseline).read_text())["summary"]
    text = table(results, baseline)
    sys.stdout.write(text)
    if args.markdown:
        md = ["# Screenshot metrics", "", text]
        for name, r in results.items():
            md += [f"## {name}: text contrast by background", "",
                   "| where | background | lines | typical text colour | median | min | below AA |",
                   "|---|---|---|---|---|---|---|"]
            for c in r["contrast_by_background"]:
                md.append(f'| {c["where"]} | {c["bg"]} | {c["lines"]} | {c["typical_fg"]} | '
                          f'{c["contrast_median"]} | {c["contrast_min"]} | {c["below_aa"]} |')
            md.append("")
        Path(args.markdown).write_text("\n".join(md) + "\n")
        print(f"wrote {args.markdown}", file=sys.stderr)
    if args.json:
        Path(args.json).write_text(json.dumps(dict(summary=results, detail=details), indent=1) + "\n")
        print(f"wrote {args.json}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
