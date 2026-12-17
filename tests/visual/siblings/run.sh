#!/usr/bin/env bash
#---------------------------------------------------------------
# Golden-screenshot tests for alogview and geoview (SPEC.md A8):
# the two apps that share lib_marineview with pMarineViewer and
# must look exactly as before.
#
#   run.sh                    capture into actual/ and compare with golden/
#   run.sh --update-golden    capture into golden/ (accept current look)
#   run.sh --compare-only     only compare existing actual/ with golden/
#   run.sh --measure [N]      N captures (default 5), compare all pairs,
#                             print min/mean/max diff -> pick thresholds
#   run.sh --make-fixture     regenerate fixtures/s1_alpha.alog (runs the
#                             s1_alpha mission headless, ~1 min)
#   run.sh --rebuild ...      first rebuild alogview and geoview
#                             (make -C build/ivp), then run the mode
#
# Extra args after the mode go to compare.py (e.g. --tolerance 2).
# Results: diff/<name>.png (golden | actual | highlight), diff/report.json
# Exit: 0 pass, 1 visual difference, 2 could not run (env/build/capture,
#       missing golden or screenshot, any other setup error).
#---------------------------------------------------------------
HERE="$(cd "$(dirname "$0")" && pwd -P)"
# SIBLINGS_REPO: run a copy of this harness (e.g. the hook's trusted copy
# taken at the start of a turn) against the real repo's build.
REPO="${SIBLINGS_REPO:-$(cd "$HERE/../../.." && pwd -P)}"
export SIBLINGS_REPO="$REPO"
set -Eeuo pipefail

# Exit code 1 means "visual difference" and nothing else, so any failure
# that is not a compare.py verdict must end as 2.
fail() { echo "ERROR: $*" >&2; exit 2; }
trap 'echo "ERROR: unexpected failure in run.sh line $LINENO" >&2; exit 2' ERR

# Long steps run as a background child so SIGTERM/SIGINT/SIGHUP reach it
# (bash runs traps only between commands); the child gets SIGTERM by its
# exact PID and is waited for, so capture.py can stop its Xvfb and app.
CHILD=""
on_signal() {
    trap - TERM INT HUP
    echo "run.sh: interrupted ($1)" >&2
    if [ -n "$CHILD" ]; then
        kill -TERM "$CHILD" 2>/dev/null || true
        wait "$CHILD" 2>/dev/null || true
    fi
    exit 2
}
trap 'on_signal TERM' TERM
trap 'on_signal INT' INT
trap 'on_signal HUP' HUP
run_child() {   # run_child CMD... ; returns the command's exit code
    local rc=0
    "$@" &
    CHILD=$!
    wait "$CHILD" || rc=$?
    CHILD=""
    return "$rc"
}

# This repo's build first on PATH; nothing else about the MOOS-IvP
# environment is needed (alogview/geoview are not MOOS apps).
export MOOSIVP_HOME="$REPO"
export PATH="$REPO/bin:$PATH"

if [ "${1:-}" = "--rebuild" ]; then
    shift
    echo "Rebuilding alogview and geoview"
    rc=0
    run_child make -C "$REPO/build/ivp" alogview geoview >"$HERE/.rebuild.log" 2>&1 || rc=$?
    if [ "$rc" -ne 0 ]; then
        tail -30 "$HERE/.rebuild.log" >&2
        fail "build failed (make exit $rc), full log: $HERE/.rebuild.log"
    fi
fi
for app in alogview geoview; do
    [ -x "$REPO/bin/$app" ] || fail "$REPO/bin/$app not found - build the repo first (./build.sh)."
done

VENV="$REPO/.venv"
PY="$VENV/bin/python"
if [ ! -x "$PY" ]; then
    echo "Creating venv $VENV"
    /usr/bin/env python3 -m venv "$VENV" || fail "could not create the venv $VENV"
fi
if ! "$PY" -c "import PIL" 2>/dev/null; then
    "$PY" -m pip install --quiet -r "$HERE/../requirements.txt" ||
        fail "could not install Pillow into $VENV (pip install -r tests/visual/requirements.txt)"
fi

# Python exits 1 on an uncaught exception (e.g. a corrupt PNG), which would
# look like a visual difference: run compare.py (shared, unchanged) through
# a shim that turns any exception into exit 2 and keeps its own 0/1/2.
COMPARE_SHIM='import runpy, sys, traceback
sys.argv = sys.argv[1:]
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
except SystemExit:
    raise
except BaseException:
    traceback.print_exc()
    sys.exit(2)'
COMPARE=("$PY" -c "$COMPARE_SHIM" "$HERE/../compare.py" --config "$HERE/config.json"
         --golden-dir "$HERE/golden" --actual-dir "$HERE/actual" --diff-dir "$HERE/diff")

# compare.py only looks at the PNGs in golden/, so a deleted golden or a
# scene that was never captured would silently pass. Check every scene of
# config.json has <dir>/<name>.png and no PNG in golden/ lacks a scene.
SCENES=""
load_scenes() {
    SCENES="$("$PY" -I -c 'import json, sys
for s in json.load(open(sys.argv[1]))["scenes"]:
    print(s["name"])' "$HERE/config.json")" || fail "cannot read the scene list from $HERE/config.json"
    [ -n "$SCENES" ] || fail "no scenes in $HERE/config.json"
}
require_pngs() {   # require_pngs DIR WHAT
    local n
    for n in $SCENES; do
        [ -f "$1/$n.png" ] || fail "$2 $1/$n.png missing (scene '$n' in config.json)"
    done
}
no_orphan_goldens() {
    local f
    for f in "$HERE"/golden/*.png; do
        [ -e "$f" ] || continue
        case " $(echo $SCENES) " in
            *" $(basename "$f" .png) "*) ;;
            *) fail "golden $f has no scene in config.json" ;;
        esac
    done
}
run_compare() {
    local rc=0
    "${COMPARE[@]}" "$@" || rc=$?
    case "$rc" in
        0|1) return "$rc" ;;
        *)   fail "compare.py could not run (exit $rc), see the output above" ;;
    esac
}

# capture.py exits 2 on environment problems; keep that distinct from a diff.
capture() {
    local rc=0
    run_child "$PY" "$HERE/capture.py" "$@" || rc=$?
    [ "$rc" -eq 0 ] || fail "capture.py failed (exit $rc), see the output above"
}

MODE="${1:-test}"
[ $# -gt 0 ] && shift

case "$MODE" in
    test)
        load_scenes
        require_pngs "$HERE/golden" "golden"
        no_orphan_goldens
        mkdir -p "$HERE/actual" "$HERE/diff"
        rm -f "$HERE"/actual/*.png "$HERE"/diff/*.png "$HERE/diff/report.json"
        capture --out "$HERE/actual"
        require_pngs "$HERE/actual" "screenshot"
        rc=0; run_compare "$@" || rc=$?
        exit "$rc"
        ;;
    --update-golden)
        capture --out "$HERE/golden"
        echo "Golden images updated in $HERE/golden - review them before committing."
        ;;
    --compare-only)
        load_scenes
        require_pngs "$HERE/golden" "golden"
        no_orphan_goldens
        require_pngs "$HERE/actual" "screenshot"
        rc=0; run_compare "$@" || rc=$?
        exit "$rc"
        ;;
    --measure)
        N=5
        if [[ "${1:-}" =~ ^[0-9]+$ ]]; then N="$1"; shift; fi
        RUNS="$HERE/.work/runs"
        rm -rf "$RUNS"
        for i in $(seq 1 "$N"); do
            echo "=== measurement run $i/$N ==="
            capture --out "$RUNS/run$i"
        done
        "${COMPARE[@]:0:4}" --config "$HERE/config.json" --measure "$RUNS" "$@" ||
            fail "compare.py --measure failed"
        ;;
    --make-fixture)
        "$PY" "$HERE/make_alog_fixture.py" || fail "make_alog_fixture.py failed"
        echo "Fixture regenerated - re-approve the alogview golden (run.sh --update-golden)."
        ;;
    -h|--help)
        sed -n '2,22p' "$0" | sed 's/^# \{0,1\}//'
        ;;
    *)
        fail "Unknown mode: $MODE (try --help)"
        ;;
esac
