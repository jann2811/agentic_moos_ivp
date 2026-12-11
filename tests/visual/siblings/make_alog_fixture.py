#!/usr/bin/env python3
"""Generate fixtures/s1_alpha.alog, the log that alogview is tested on.

The repo's own test .alog files contain no NODE_REPORTs, so alogview would draw
no vehicle. This runs the s1_alpha mission once, headless (no pMarineViewer),
on a private port and at a time warp, deploys the vehicle, logs the survey and
part of the return leg with pLogger, and keeps the resulting .alog.

The fixture is committed. It only needs regenerating if you deliberately want
a different log; afterwards re-approve the alogview goldens
(run.sh --update-golden). Must run with this repo's bin/ on PATH (run.sh
--make-fixture takes care of it).
"""

import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
WORK = HERE / ".work" / "fixture_mission"
OUT = HERE / "fixtures" / "s1_alpha.alog"

PORT = 9102
WARP = 10
EXTRA_SIM_SECONDS = 60     # keep logging this long (sim time) after RETURN=true

# Bulky variables that alogview's main window does not draw (objective functions,
# actuator commands, helm/DB statistics). Dropped to keep the committed fixture small.
DROP_VARS = {"BHV_IPF", "DESIRED_THRUST", "DESIRED_RUDDER", "TURN_RATE", "IVPHELM_ITER",
             "IVPHELM_IPF_CNT", "IVPHELM_TOTAL_PCS_FORMED", "IVPHELM_TOTAL_PCS_CACHED",
             "IVPHELM_LEDGER_SUMMARY"}
DROP_PREFIXES = ("DB_", "APPCAST", "IVPHELM_CPU", "IVPHELM_LOOP_CPU", "IVPHELM_CREATE_CPU",
                 "PLOGGER_", "UPROCESSWATCH_", "PMARINEPID", "USIMMARINE", "PHELMIVP_",
                 "PNODEREPORTER_", "PREALM_", "MOOSDB_")

# pMarineViewer normally logs REGION_INFO; alogview takes its background image and
# start view from it and ignores --zoom/--panx/--pany. The mission runs without a
# viewer, so the fixture gets this line (view centred on the survey area).
REGION_INFO = ("lat_datum=43.8253, lon_datum=-70.3304, img_file=forrest19.tif, "
               "zoom=0.7, pan_x=-200, pan_y=-35")


def log(msg):
    print(f"[fixture {time.strftime('%H:%M:%S')}] {msg}", flush=True)


def sub_once(pattern, repl, text, what):
    new, n = re.subn(pattern, repl, text, flags=re.M)
    if n != 1:
        sys.exit(f"could not patch mission ({what}): {n} matches")
    return new


def main():
    src = REPO / "ivp" / "missions" / "s1_alpha"
    for tool in ("pAntler", "pLogger", "uPokeDB", "uQueryDB"):
        path = shutil.which(tool)
        if not path or Path(path).resolve().parent != (REPO / "bin").resolve():
            sys.exit(f"{tool} must come from {REPO / 'bin'} (found: {path})")

    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    text = (src / "alpha.moos").read_text()
    text = sub_once(r"^(\s*ServerPort\s*=\s*)\d+", rf"\g<1>{PORT}", text, "ServerPort")
    text = sub_once(r"^\s*Run\s*=\s*pMarineViewer\b.*\n", "", text, "remove pMarineViewer")
    (WORK / "alpha.moos").write_text(text)
    shutil.copy(src / "alpha.bhv", WORK / "alpha.bhv")

    def run(*cmd, timeout=60):
        return subprocess.run(list(cmd), cwd=WORK, timeout=timeout, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True)

    def wait_for(cond, timeout):
        if run("uQueryDB", "alpha.moos", f"--condition={cond}", f"--wait={timeout}",
               timeout=timeout + 20).returncode != 0:
            raise RuntimeError(f"timed out waiting for {cond}")
        log(f"condition met: {cond}")

    antler = subprocess.Popen(["pAntler", "alpha.moos", f"--MOOSTimeWarp={WARP}"], cwd=WORK,
                              stdin=subprocess.DEVNULL, stdout=open(WORK / "antler.log", "w"),
                              stderr=subprocess.STDOUT, start_new_session=True)
    log(f"pAntler started (pid {antler.pid}, port {PORT}, warp {WARP})")
    try:
        wait_for("IVPHELM_STATE=PARK", 60)
        run("uPokeDB", "alpha.moos", "DEPLOY=true", "MOOS_MANUAL_OVERRIDE=false")
        wait_for("IVPHELM_STATE=DRIVE", 30)
        wait_for("RETURN=true", 120)
        time.sleep(EXTRA_SIM_SECONDS / WARP)
    finally:
        try:
            os.killpg(antler.pid, signal.SIGTERM)
            antler.wait(timeout=10)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            os.killpg(antler.pid, signal.SIGKILL)
        time.sleep(1)
        # pAntler starts each child in its own group: kill whatever is left in WORK.
        for p in Path("/proc").iterdir():
            if p.name.isdigit():
                try:
                    if Path(os.readlink(p / "cwd")) == WORK.resolve():
                        os.kill(int(p.name), signal.SIGKILL)
                except OSError:
                    pass

    alogs = sorted(WORK.glob("MOOSLog_*/*.alog"))
    if len(alogs) != 1:
        sys.exit(f"expected exactly one .alog in {WORK}, found {alogs}")
    OUT.parent.mkdir(exist_ok=True)
    kept = dropped = 0
    region_done = False
    with open(alogs[0], errors="replace") as fin, open(OUT, "w") as fout:
        for line in fin:
            if not region_done and not line.startswith("%"):
                fout.write(f"{0.0:<15.3f} {'REGION_INFO':<20} {'pMarineViewer':<10} {REGION_INFO}\n")
                region_done = True
            parts = line.split(None, 2)
            var = parts[1] if len(parts) > 1 and not line.startswith("%") else ""
            if var and (var in DROP_VARS or var.startswith(DROP_PREFIXES)):
                dropped += 1
                continue
            fout.write(line)
            kept += 1
    log(f"wrote {OUT} ({OUT.stat().st_size // 1024} KiB, {kept} lines kept, {dropped} dropped)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
