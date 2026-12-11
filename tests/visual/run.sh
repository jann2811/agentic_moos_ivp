#!/usr/bin/env bash
#---------------------------------------------------------------
# Golden-screenshot (visual regression) tests for pMarineViewer.
#
#   run.sh                    capture into actual/ and compare with golden/
#   run.sh --update-golden    capture into golden/ (accept current look)
#   run.sh --compare-only     only compare existing actual/ with golden/
#   run.sh --measure [N]      N captures (default 5), compare all pairs,
#                             print min/mean/max diff -> pick thresholds
#
# Extra args after the mode are passed to compare.py (e.g. --tolerance 2).
# Results: diff/<name>.png (golden | actual | highlight), diff/report.json
#---------------------------------------------------------------
HERE="$(cd "$(dirname "$0")" && pwd -P)"
REPO="$(cd "$HERE/../.." && pwd -P)"

#---------------------------------------------------------------
# 1. MOOS-IvP environment: this repo's build must come first.
#    Use `moosivp GUI` if ~/.bashrc defines it (a script does not
#    read ~/.bashrc, so load just that function); otherwise set
#    MOOSIVP_HOME and PATH directly.
#---------------------------------------------------------------
if [ "$(realpath "${MOOSIVP_HOME:-/nonexistent}" 2>/dev/null)" != "$REPO" ] ||
   [ "$(command -v pAntler)" != "$REPO/bin/pAntler" ]; then
    if ! declare -F moosivp >/dev/null; then
        eval "$(sed -n '/^moosivp()/,/^}/p' "$HOME/.bashrc")"
    fi
    if declare -F moosivp >/dev/null; then
        moosivp GUI || exit 2
    else
        export MOOSIVP_HOME="$REPO"
        export PATH="$REPO/bin:$PATH"
    fi
fi
if [ ! -x "$REPO/bin/pMarineViewer" ]; then
    echo "ERROR: $REPO/bin/pMarineViewer not found - build the repo first (./build.sh)." >&2
    exit 2
fi

#---------------------------------------------------------------
# 1b. WSLg mounts /tmp/.X11-unix read-only. Xvfb then cannot create
#     its socket and retries forever, so make it writable (until the
#     next WSL restart).
#---------------------------------------------------------------
if [ -d /tmp/.X11-unix ] && [ ! -w /tmp/.X11-unix ]; then
    echo "/tmp/.X11-unix is read-only (WSLg) - remounting it read-write for Xvfb (sudo)"
    sudo mount -o remount,rw /tmp/.X11-unix || exit 2
fi

set -euo pipefail

#---------------------------------------------------------------
# 2. Python venv in <repo>/.venv (created on first use)
#---------------------------------------------------------------
VENV="$REPO/.venv"
PY="$VENV/bin/python"
if [ ! -x "$PY" ]; then
    echo "Creating venv $VENV"
    /usr/bin/python3 -m venv "$VENV"
fi
if ! "$PY" -c "import PIL" 2>/dev/null; then
    "$PY" -m pip install --quiet -r "$HERE/requirements.txt"
fi

#---------------------------------------------------------------
# 3. Modes
#---------------------------------------------------------------
MODE="${1:-test}"
[ $# -gt 0 ] && shift

case "$MODE" in
    test)
        rm -f "$HERE"/actual/*.png "$HERE"/diff/*.png
        "$PY" "$HERE/capture.py" --out "$HERE/actual"
        "$PY" "$HERE/compare.py" "$@"
        ;;
    --update-golden)
        "$PY" "$HERE/capture.py" --out "$HERE/golden"
        echo "Golden images updated in $HERE/golden - review them before committing."
        ;;
    --compare-only)
        "$PY" "$HERE/compare.py" "$@"
        ;;
    --measure)
        N=5
        if [[ "${1:-}" =~ ^[0-9]+$ ]]; then N="$1"; shift; fi
        RUNS="$HERE/.work/runs"
        rm -rf "$RUNS"
        for i in $(seq 1 "$N"); do
            echo "=== measurement run $i/$N ==="
            "$PY" "$HERE/capture.py" --out "$RUNS/run$i"
        done
        "$PY" "$HERE/compare.py" --measure "$RUNS" "$@"
        ;;
    -h|--help)
        sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'
        ;;
    *)
        echo "Unknown mode: $MODE (try --help)" >&2
        exit 2
        ;;
esac
