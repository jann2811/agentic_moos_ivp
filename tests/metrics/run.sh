#!/usr/bin/env bash
#---------------------------------------------------------------
# UI metrics for pMarineViewer: shortcuts (from source) and
# screenshot metrics (map share, widget overlaps/cut-offs, font
# sizes, WCAG contrast of text and vehicles).
#
#   run.sh                     metrics of tests/visual/golden/*.png and the
#                              shortcuts, compared with baseline/
#   run.sh IMG|DIR ...         metrics of these screenshots, compared with
#                              baseline/ (images are matched by file name)
#   run.sh --write-baseline    write baseline/ from tests/visual/golden and
#                              the current source
#   run.sh --test              self-tests (synthetic images, no golden needed)
#
# Overlays showing what was detected go to out/<name>.metrics.png;
# full numbers to out/metrics.json and out/metrics.md.
# Exit status 1 if the shortcuts differ from baseline/shortcuts.tsv,
# 2 if there is no baseline yet (it is local, not in git: --write-baseline).
#---------------------------------------------------------------
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd -P)"
REPO="$(cd "$HERE/../.." && pwd -P)"
BASE="$HERE/baseline"
OUT="$HERE/out"

# Python venv in <repo>/.venv, shared with tests/visual
VENV="$REPO/.venv"
PY="$VENV/bin/python"
if [ ! -x "$PY" ]; then
    echo "Creating venv $VENV"
    python3 -m venv "$VENV"
fi
if ! "$PY" -c "import PIL, numpy, scipy" 2>/dev/null; then
    "$PY" -m pip install --quiet -r "$HERE/requirements.txt"
fi

MODE="${1:-}"
case "$MODE" in
    --test)
        exec "$PY" "$HERE/test_metrics.py" -v
        ;;
    --write-baseline)
        mkdir -p "$BASE"
        "$PY" "$HERE/shortcuts.py" --format tsv -o "$BASE/shortcuts.tsv"
        "$PY" "$HERE/shortcuts.py" --format md  -o "$BASE/shortcuts.md"
        "$PY" "$HERE/screen_metrics.py" "$REPO/tests/visual/golden" \
              --json "$BASE/screen_metrics.json" --markdown "$BASE/screen_metrics.md" \
              --annotate "$OUT"
        echo "Baseline written to $BASE - review it (and the overlays in $OUT) before committing."
        ;;
    -h|--help)
        sed -n '2,18p' "$0" | sed 's/^# \{0,1\}//'
        ;;
    *)
        IMAGES=("$@")  # may be empty
        [ $# -eq 0 ] && IMAGES=("$REPO/tests/visual/golden")
        mkdir -p "$OUT"
        BL=()
        [ -f "$BASE/screen_metrics.json" ] && BL=(--baseline "$BASE/screen_metrics.json")
        "$PY" "$HERE/screen_metrics.py" "${IMAGES[@]}" ${BL[@]+"${BL[@]}"} \
              --json "$OUT/metrics.json" --markdown "$OUT/metrics.md" --annotate "$OUT"
        echo
        echo "Shortcuts vs baseline:"
        if [ ! -f "$BASE/shortcuts.tsv" ]; then
            echo "No baseline on this machine yet. Create it once from an unchanged main," >&2
            echo "after the goldens: tests/metrics/run.sh --write-baseline" >&2
            exit 2
        fi
        "$PY" "$HERE/shortcuts.py" --check "$BASE/shortcuts.tsv"
        ;;
esac
