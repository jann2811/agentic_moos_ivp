#!/usr/bin/env python3
"""Self-tests for shortcuts.py and screen_metrics.py (a few seconds).

    .venv/bin/python tests/metrics/test_metrics.py [-v]

The screenshot metrics are checked on synthetic viewer images whose answers
are known (map position, framed widgets, an overlap, a widget cut off by the
window edge, text of known colours, a vehicle, colliding labels). That keeps
the test independent of the local, git-ignored golden screenshots.
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import screen_metrics as sm  # noqa: E402
import shortcuts as sc       # noqa: E402

W, H = 500, 400
MAP = (150, 20, 340, 300)          # x, y, w, h
UI_BG = (192, 192, 192)
GREY_TEXT = (119, 119, 119)


def font(size):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:                       # Pillow without FreeType sizes
        return ImageFont.load_default()


def down_box(d, x, y, w, h, face=(255, 255, 255)):
    """FLTK-like FL_DOWN_BOX: dark top/left, light bottom/right, then the face."""
    d.rectangle((x, y, x + w - 1, y + h - 1), fill=face)
    d.line((x, y, x + w - 1, y), fill=(138, 138, 138))
    d.line((x, y, x, y + h - 1), fill=(138, 138, 138))
    d.line((x, y + h - 1, x + w - 1, y + h - 1), fill=(245, 245, 245))
    d.line((x + w - 1, y, x + w - 1, y + h - 1), fill=(245, 245, 245))


def up_box(d, x, y, w, h, face=UI_BG):
    d.rectangle((x, y, x + w - 1, y + h - 1), fill=face)
    d.line((x, y, x + w - 1, y), fill=(245, 245, 245))
    d.line((x, y, x, y + h - 1), fill=(245, 245, 245))
    d.line((x, y + h - 1, x + w - 1, y + h - 1), fill=(138, 138, 138))
    d.line((x + w - 1, y, x + w - 1, y + h - 1), fill=(138, 138, 138))


def viewer(overlap=False, cut=False, collide=False):
    rng = np.random.default_rng(1)
    a = np.zeros((H, W, 3), np.uint8)
    a[:] = UI_BG
    x, y, w, h = MAP
    a[y:y + h, x:x + w] = rng.integers(20, 60, size=(h, w, 3), dtype=np.uint8)
    im = Image.fromarray(a)
    d = ImageDraw.Draw(im)

    # UI: two input fields with black text, a button, grey label text
    down_box(d, 10, 40, 120, 24)
    d.text((15, 44), "alpha 30.0", fill=(0, 0, 0), font=font(14))
    down_box(d, 10, 80, 120, 24)
    d.text((15, 84), "Speed 3.0", fill=(0, 0, 0), font=font(14))
    up_box(d, 10, 130, 120, 26)
    d.text((20, 134), "DEPLOY now", fill=(0, 0, 0), font=font(14))
    d.text((10, 200), "Hdg: 108.0 deg", fill=GREY_TEXT, font=font(14))
    if overlap:
        down_box(d, 60, 92, 100, 24)        # drawn over the lower half of field 2
    if cut:
        down_box(d, 10, 330, 200, 24)       # runs past the window edge after the crop

    # map: unantialiased labels (as GL draws them) and a vehicle
    d.fontmode = "1"
    d.text((200, 60), "alpha_waypt_survey", fill=(255, 255, 255), font=font(13))
    d.text((330, 152), "alpha (DRIVE)", fill=(255, 255, 255), font=font(13))
    if collide:
        d.text((206, 66), "alpha's nextpt", fill=(255, 255, 0), font=font(13))
    d.polygon([(300, 150), (322, 157), (300, 164)], fill=(255, 255, 0), outline=(0, 0, 0))
    if cut:
        im = im.crop((0, 0, 180, H))        # narrow window: cuts the map and field 3
    return im


def analyse(im):
    with tempfile.TemporaryDirectory() as t:
        p = Path(t) / "x.png"
        im.save(p)
        return sm.analyse(p)[:2]


class ScreenMetrics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s, cls.d = analyse(viewer())

    def test_map_rect_and_share(self):
        self.assertEqual(tuple(self.s["map_rect"]), MAP)
        self.assertAlmostEqual(self.s["map_share"], MAP[2] * MAP[3] / (W * H), places=3)

    def test_widgets_found_no_overlap_no_cut(self):
        self.assertGreaterEqual(self.s["widgets"], 3)
        self.assertEqual(self.s["widget_overlaps"], 0, self.d["overlaps"])
        self.assertEqual(self.s["widgets_cut_off"], 0, self.d["cut_off"])

    def test_overlap_detected(self):
        s, d = analyse(viewer(overlap=True))
        self.assertGreaterEqual(s["widget_overlaps"], 1)

    def test_cut_off_detected(self):
        s, d = analyse(viewer(cut=True))
        self.assertGreaterEqual(s["widgets_cut_off"], 1)

    def test_text_contrast(self):
        ui = [t for t in self.d["text"] if t["where"] == "ui"]
        self.assertTrue(any(t["contrast"] >= 15 for t in ui), ui)      # black on white
        grey = [t for t in ui if t["y"] >= 195]
        self.assertTrue(grey, ui)
        expect = sm.contrast(GREY_TEXT, UI_BG)                          # about 2.4
        self.assertTrue(all(abs(t["contrast"] - expect) < 0.4 for t in grey), (expect, grey))
        self.assertTrue(all(not t["passes_aa"] for t in grey))

    def test_map_text(self):
        self.assertGreaterEqual(self.s["text_map"]["lines"], 2)
        self.assertGreater(self.s["text_map"]["contrast"]["min"], 7)
        self.assertEqual(self.s["text_collisions"], 0)

    def test_collision_detected(self):
        s, _ = analyse(viewer(collide=True))
        self.assertGreaterEqual(s["text_collisions"], 1)

    def test_font_sizes(self):
        self.assertGreaterEqual(self.s["distinct_font_sizes"], 1)
        self.assertTrue(all(5 <= k <= 15 for k in self.s["font_cap_heights"]), self.s["font_cap_heights"])

    def test_vehicle(self):
        self.assertEqual(self.s["vehicles"], 1, self.d["vehicles"])
        v = self.d["vehicles"][0]
        self.assertEqual(v["fill"], "#ffff00")
        self.assertGreater(v["fill_contrast"], 9)
        self.assertLess(v["edge_contrast"], 2)

    def test_wcag_formula(self):
        self.assertAlmostEqual(sm.contrast((255, 255, 255), (0, 0, 0)), 21.0, places=2)
        self.assertAlmostEqual(sm.contrast((119, 119, 119), (255, 255, 255)), 4.48, places=2)


class Shortcuts(unittest.TestCase):
    def test_parse(self):
        cases = {"FL_CTRL+'a'": "Ctrl+a", "'P'": "Shift+p", "FL_ALT + FL_Up": "Alt+Up",
                 "' '": "Space", "'+'": "+", "FL_CTRL+FL_ALT+'m'": "Ctrl+Alt+m",
                 "FL_SHIFT+'n'": "Shift+n", "0": ""}
        for expr, want in cases.items():
            self.assertEqual(sc.parse_shortcut(expr)[0], want, expr)

    def test_source(self):
        r = sc.build_report()
        lines = sc.tsv_lines(r)
        self.assertGreaterEqual(r["summary"]["shortcuts_total"], 100)
        self.assertEqual(r["summary"]["unparsed"], [])
        self.assertIn("Ctrl+q\tFile/Quit", lines)
        self.assertIn("Ctrl+a", r["conflicts"])

    def test_check_against_itself(self):
        with tempfile.TemporaryDirectory() as t:
            tsv = Path(t) / "s.tsv"
            subprocess.run([sys.executable, str(HERE / "shortcuts.py"), "--format", "tsv", "-o", str(tsv)],
                           check=True, capture_output=True)
            ok = subprocess.run([sys.executable, str(HERE / "shortcuts.py"), "--check", str(tsv)],
                                capture_output=True, text=True)
            self.assertEqual(ok.returncode, 0, ok.stdout)
            tsv.write_text(tsv.read_text() + "Ctrl+x\tFake/Item\n")
            bad = subprocess.run([sys.executable, str(HERE / "shortcuts.py"), "--check", str(tsv)],
                                 capture_output=True, text=True)
            self.assertEqual(bad.returncode, 1)
            self.assertIn("- Ctrl+x\tFake/Item", bad.stdout)


if __name__ == "__main__":
    unittest.main()
