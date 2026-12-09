#!/usr/bin/env python3
"""Compare pMarineViewer screenshots against golden images.

For every golden/<name>.png the matching actual/<name>.png is compared pixel
by pixel (masked rects from config.json are ignored). Per image it reports the
number of differing pixels, a similarity score in percent, the largest channel
delta and the bounding box of the change, and writes diff/<name>.png:

    golden | actual | highlight (actual dimmed, changes magenta, masks hatched)

Exit status: 0 if every image is within its threshold, 1 otherwise.

    compare.py                         # golden/ vs actual/
    compare.py --measure DIR           # all pairs of DIR/*/ (determinism check)
"""

import argparse
import itertools
import json
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

HERE = Path(__file__).resolve().parent
CONFIG_PATH = HERE / "config.json"

HEADER_H = 22
MAGENTA = (255, 0, 255)
BBOX_COLOR = (255, 40, 40)
MASK_COLOR = (150, 150, 150)


def load_config(path=CONFIG_PATH):
    with open(path) as f:
        return json.load(f)


def masks_for(cfg, name):
    """Return the list of (x, y, w, h) mask rects that apply to image `name`."""
    masks = cfg.get("masks", {})
    rects = list(masks.get("*", [])) + list(masks.get(name, []))
    return [(int(r["x"]), int(r["y"]), int(r["w"]), int(r["h"])) for r in rects]


def threshold_for(cfg, name):
    th = cfg.get("thresholds", {})
    return int(th.get(name, th.get("default", 0)))


def _mask_image(size, rects):
    """L-mode image, 255 where masked."""
    m = Image.new("L", size, 0)
    d = ImageDraw.Draw(m)
    for x, y, w, h in rects:
        d.rectangle((x, y, x + w - 1, y + h - 1), fill=255)
    return m


def diff_stats(a, b, rects=(), tolerance=0):
    """Compare two same-sized images, ignoring masked rects.

    Returns a dict with diff_pixels, compared_pixels, score, max_delta, bbox and
    'changed' (L image, 255 where a pixel differs by more than `tolerance`).
    """
    a = a.convert("RGB")
    b = b.convert("RGB")
    if a.size != b.size:
        raise ValueError(f"size mismatch: {a.size} vs {b.size}")

    r, g, bl = ImageChops.difference(a, b).split()
    delta = ImageChops.lighter(ImageChops.lighter(r, g), bl)  # max channel delta

    mask = _mask_image(a.size, rects)
    masked_px = mask.histogram()[255]
    delta.paste(0, mask=mask)

    changed = delta.point(lambda v: 255 if v > tolerance else 0)
    diff_px = changed.histogram()[255]
    total = a.size[0] * a.size[1]
    compared = total - masked_px
    score = 100.0 * (1.0 - diff_px / compared) if compared else 100.0

    return {
        "diff_pixels": diff_px,
        "compared_pixels": compared,
        "masked_pixels": masked_px,
        "score": score,
        "max_delta": delta.getextrema()[1],
        "bbox": changed.getbbox(),
        "changed": changed,
    }


def _hatch(img, rect):
    x, y, w, h = rect
    d = ImageDraw.Draw(img)
    d.rectangle((x, y, x + w - 1, y + h - 1), outline=MASK_COLOR)
    tile = img.crop((x, y, x + w, y + h))
    td = ImageDraw.Draw(tile)
    for i in range(-h, w, 6):
        td.line((i, h, i + h, 0), fill=MASK_COLOR)
    img.paste(tile, (x, y))


def make_diff_image(golden, actual, stats, rects, title=""):
    """Build the 3-panel golden | actual | highlight image."""
    golden = golden.convert("RGB")
    actual = actual.convert("RGB")
    w, h = actual.size

    gray = actual.convert("L").convert("RGB")
    highlight = Image.blend(gray, Image.new("RGB", (w, h), (0, 0, 0)), 0.6)
    # Grow changed pixels a little so single-pixel changes stay visible.
    grown = stats["changed"].filter(ImageFilter.MaxFilter(3))
    highlight.paste(MAGENTA, mask=grown)
    for rect in rects:
        _hatch(highlight, rect)
    if stats["bbox"]:
        x0, y0, x1, y1 = stats["bbox"]
        ImageDraw.Draw(highlight).rectangle(
            (max(x0 - 3, 0), max(y0 - 3, 0), min(x1 + 2, w - 1), min(y1 + 2, h - 1)),
            outline=BBOX_COLOR, width=2)

    out = Image.new("RGB", (3 * w + 20, h + HEADER_H), (30, 30, 30))
    d = ImageDraw.Draw(out)
    labels = ["golden", "actual",
              f"diff: {stats['diff_pixels']} px  score {stats['score']:.4f}%  "
              f"max_delta {stats['max_delta']}"]
    for i, (panel, label) in enumerate(zip((golden, actual, highlight), labels)):
        x = i * (w + 10)
        out.paste(panel, (x, HEADER_H))
        d.text((x + 4, 5), (title + "  " if i == 0 and title else "") + label,
               fill=(255, 255, 255))
    return out


def compare_dirs(ref_dir, test_dir, diff_dir, cfg, tolerance=0, names=None,
                 max_diff_override=None, ref_label="golden"):
    """Compare every <name>.png in ref_dir with test_dir. Returns result dicts."""
    ref_dir, test_dir, diff_dir = Path(ref_dir), Path(test_dir), Path(diff_dir)
    diff_dir.mkdir(parents=True, exist_ok=True)
    refs = sorted(ref_dir.glob("*.png"))
    if names:
        refs = [p for p in refs if p.stem in names]

    results = []
    for ref_path in refs:
        name = ref_path.stem
        limit = max_diff_override if max_diff_override is not None else threshold_for(cfg, name)
        res = {"name": name, "threshold": limit}
        test_path = test_dir / ref_path.name
        if not test_path.exists():
            res.update(status="MISSING", error=f"{test_path} not found")
            results.append(res)
            continue
        ref_img, test_img = Image.open(ref_path), Image.open(test_path)
        if ref_img.size != test_img.size:
            res.update(status="SIZE", error=f"size {test_img.size} != {ref_label} {ref_img.size}")
            results.append(res)
            continue
        rects = masks_for(cfg, name)
        st = diff_stats(ref_img, test_img, rects, tolerance)
        diff_path = diff_dir / f"{name}.png"
        make_diff_image(ref_img, test_img, st, rects, title=name).save(diff_path)
        res.update(
            status="PASS" if st["diff_pixels"] <= limit else "FAIL",
            diff_pixels=st["diff_pixels"],
            compared_pixels=st["compared_pixels"],
            masked_pixels=st["masked_pixels"],
            score=round(st["score"], 6),
            max_delta=st["max_delta"],
            bbox=st["bbox"],
            diff_image=str(diff_path),
        )
        results.append(res)
    return results


def print_table(results):
    print(f"{'image':<24} {'status':<7} {'diff px':>9} {'limit':>7} {'score %':>11} "
          f"{'max Δ':>6}  bbox")
    for r in results:
        if "diff_pixels" in r:
            print(f"{r['name']:<24} {r['status']:<7} {r['diff_pixels']:>9} {r['threshold']:>7} "
                  f"{r['score']:>11.6f} {r['max_delta']:>6}  {r['bbox']}")
        else:
            print(f"{r['name']:<24} {r['status']:<7} {r.get('error', '')}")


def measure(runs_dir, cfg, tolerance):
    """Compare all pairs of run directories; report per-image diff statistics."""
    runs = sorted(p for p in Path(runs_dir).iterdir() if p.is_dir() and not p.name.startswith("diff"))
    if len(runs) < 2:
        print(f"need at least 2 run dirs in {runs_dir}", file=sys.stderr)
        return 2
    per_image = {}
    for a, b in itertools.combinations(runs, 2):
        out = Path(runs_dir) / f"diff_{a.name}_vs_{b.name}"
        for r in compare_dirs(a, b, out, cfg, tolerance, ref_label=a.name):
            per_image.setdefault(r["name"], []).append((r.get("diff_pixels"), f"{a.name} vs {b.name}", r))

    print(f"\nDeterminism measurement over {len(runs)} runs "
          f"({len(runs) * (len(runs) - 1) // 2} pairs), tolerance={tolerance}")
    print(f"{'image':<24} {'min':>7} {'mean':>9} {'max':>7}  worst pair -> diff image")
    summary = {}
    for name, vals in sorted(per_image.items()):
        nums = [v for v, _, _ in vals if v is not None]
        if not nums:
            print(f"{name:<24} errors: {[r.get('error') for _, _, r in vals]}")
            continue
        worst = max(vals, key=lambda t: t[0] if t[0] is not None else -1)
        mean = sum(nums) / len(nums)
        summary[name] = {"min": min(nums), "mean": mean, "max": max(nums),
                         "worst_pair": worst[1], "worst_diff_image": worst[2].get("diff_image")}
        print(f"{name:<24} {min(nums):>7} {mean:>9.1f} {max(nums):>7}  {worst[1]} -> "
              f"{worst[2].get('diff_image')}")
    with open(Path(runs_dir) / "measure.json", "w") as f:
        json.dump(summary, f, indent=2)
    print("\nSuggested 'thresholds' (= max observed; review the worst diff images first):")
    print(json.dumps({n: s["max"] for n, s in summary.items()}, indent=2))
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--golden-dir", default=HERE / "golden")
    ap.add_argument("--actual-dir", default=HERE / "actual")
    ap.add_argument("--diff-dir", default=HERE / "diff")
    ap.add_argument("--config", default=CONFIG_PATH)
    ap.add_argument("--tolerance", type=int, default=0,
                    help="per-channel delta a pixel may differ by and still count as equal (default 0)")
    ap.add_argument("--max-diff-pixels", type=int, default=None,
                    help="override the per-image thresholds from config.json")
    ap.add_argument("--measure", metavar="RUNS_DIR",
                    help="compare all pairs of capture runs in RUNS_DIR/*/ instead")
    ap.add_argument("names", nargs="*", help="only compare these images (default: all goldens)")
    args = ap.parse_args()

    cfg = load_config(args.config)
    if args.measure:
        return measure(args.measure, cfg, args.tolerance)

    if not list(Path(args.golden_dir).glob("*.png")):
        print(f"No golden images in {args.golden_dir}; run 'run.sh --update-golden' first.",
              file=sys.stderr)
        return 2

    results = compare_dirs(args.golden_dir, args.actual_dir, args.diff_dir, cfg,
                           args.tolerance, args.names or None, args.max_diff_pixels)
    print_table(results)
    with open(Path(args.diff_dir) / "report.json", "w") as f:
        json.dump({"tolerance": args.tolerance, "results": results}, f, indent=2)
    ok = all(r["status"] == "PASS" for r in results)
    print(f"\n{'PASS' if ok else 'FAIL'}: {sum(r['status'] == 'PASS' for r in results)}/{len(results)} "
          f"images within threshold. Diff images: {args.diff_dir}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
