#!/usr/bin/env python3
"""Capture reproducible pMarineViewer screenshots from the s1_alpha mission.

Sequence (see config.json for all tunables):
  1. Copy s1_alpha into .work/mission with test overrides (own port, no
     pLogger, pinned viewer settings).
  2. Start a private Xvfb display and launch the mission with pAntler.
  3. Wait for the viewer and the helm (IVPHELM_STATE=PARK), select the
     appcast node/app, click DEPLOY with xdotool and verify DEPLOY=true.
  4. Once the helm drives, freeze the simulator (USM_SIM_PAUSED=true).
  5. For each scenario: teleport the frozen vehicle (USM_RESET, with
     pNodeReporter paused so no half-updated trail point is recorded),
     wait for the state to settle and grab a stable screenshot.

Must run in the environment set up by `moosivp GUI` (run.sh takes care of it).
"""

import argparse
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from PIL import Image, ImageGrab, features

import compare

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
WORK = HERE / ".work"
XVFB_READY_TIMEOUT = 10.0   # s to wait for Xvfb's -displayfd answer per display

MOOS_TOOLS = ["pAntler", "MOOSDB", "pMarineViewer", "uSimMarineV22", "pHelmIvP",
              "pNodeReporter", "uPokeDB", "uQueryDB"]


class CaptureError(RuntimeError):
    pass


def log(msg):
    print(f"[capture {time.strftime('%H:%M:%S')}] {msg}", flush=True)


# ---------------------------------------------------------------------------
# Environment checks
# ---------------------------------------------------------------------------
def check_env():
    home = os.environ.get("MOOSIVP_HOME")
    if not home or Path(home).resolve() != REPO:
        raise CaptureError(f"MOOSIVP_HOME is '{home}', expected {REPO}. "
                           "Run `moosivp GUI` first (run.sh does this for you).")
    bin_dir = (REPO / "bin").resolve()
    for tool in MOOS_TOOLS:
        path = shutil.which(tool)
        if not path:
            raise CaptureError(f"{tool} not found on PATH - is the repo built? Run `moosivp GUI`.")
        if Path(path).resolve().parent != bin_dir:
            raise CaptureError(f"{tool} resolves to {path}, not {bin_dir}. Run `moosivp GUI`.")
    for tool in ["Xvfb", "xdotool"]:
        if not shutil.which(tool):
            raise CaptureError(f"{tool} not installed: sudo apt install xvfb xdotool")


# ---------------------------------------------------------------------------
# Mission generation
# ---------------------------------------------------------------------------
def _sub_once(pattern, repl, text, what):
    new, n = re.subn(pattern, repl, text, flags=re.M)
    if n == 0:
        raise CaptureError(f"could not patch mission: {what}")
    return new


def _param(line):
    """Lower-case parameter name of a 'param = value' config line ('' if none)."""
    line = line.split("//", 1)[0]
    return line.split("=", 1)[0].strip().lower() if "=" in line else ""


def _apply_overrides(text, app, lines, moos_file):
    """Make `lines` the only setting of their params in app's ProcessConfig block.

    Every existing line of an overridden param is removed from the block before
    the overrides are inserted, so the result does not depend on whether the app
    lets the first or the last occurrence of a param win.
    """
    m = re.search(rf"^ProcessConfig\s*=\s*{re.escape(app)}\s*\n\s*\{{[^\n]*\n(.*?)^\s*\}}",
                  text, flags=re.M | re.S)
    if not m:
        raise CaptureError(f"could not find the {app} block in {moos_file}")
    params = {_param(line) for line in lines}
    body = "".join(line for line in m.group(1).splitlines(keepends=True)
                   if _param(line) not in params)
    block = "  // --- visual-test overrides ---\n"
    block += "".join(f"  {line}\n" for line in lines)
    block += "  // --- end of visual-test overrides ---\n\n"
    return text[:m.start(1)] + block + body + text[m.end(1):]


def build_mission(cfg, mission_dir):
    src = REPO / cfg["mission_dir"]
    if mission_dir.exists():
        shutil.rmtree(mission_dir)
    mission_dir.mkdir(parents=True)

    text = (src / cfg["moos_file"]).read_text()
    text = _sub_once(r"^(\s*ServerPort\s*=\s*)\d+", rf"\g<1>{cfg['moos_port']}", text, "ServerPort")
    text = _sub_once(r"^(\s*MOOSTimeWarp\s*=\s*)\S+", r"\g<1>1", text, "MOOSTimeWarp")
    text = _sub_once(r"^\s*Run\s*=\s*pLogger\b.*\n", "", text, "remove pLogger")
    for app, lines in cfg["overrides"].items():
        text = _apply_overrides(text, app, lines, cfg["moos_file"])

    (mission_dir / cfg["moos_file"]).write_text(text)
    shutil.copy(src / cfg["bhv_file"], mission_dir / cfg["bhv_file"])
    return mission_dir / cfg["moos_file"]


# ---------------------------------------------------------------------------
# Process management
# ---------------------------------------------------------------------------
def read_line(fd, timeout):
    """One line from fd, without the newline. '' on EOF, None on timeout."""
    deadline = time.time() + timeout
    buf = b""
    while b"\n" not in buf:
        left = deadline - time.time()
        if left <= 0 or not select.select([fd], [], [], left)[0]:
            return None
        chunk = os.read(fd, 64)
        if not chunk:
            break
        buf += chunk
    return buf.decode(errors="replace").strip()


class Session:
    """Owns Xvfb + the MOOS community; tears both down reliably."""

    def __init__(self, cfg, mission_dir, moos_file):
        self.cfg = cfg
        self.mission_dir = mission_dir.resolve()
        self.moos_file = moos_file
        self.xvfb = None
        self.antler = None
        self.display = None
        self.env = None
        self.win = None  # (x, y, w, h)
        self.use_xcb = features.check("xcb")

    # -- setup ---------------------------------------------------------------
    def start_xvfb(self):
        # Same approach as siblings/capture.py. WSLg mounts /tmp/.X11-unix
        # read-only. On Linux, X clients also connect through the abstract
        # socket, so skip the file socket instead of remounting with sudo.
        # Without the file socket, Xvfb's own display search does not see
        # displays that are in use (WSLg's :0), so try numbers from :90 up
        # ourselves. With an explicit number, -displayfd reports it once the
        # server accepts connections (empty if taken).
        no_unix = sys.platform.startswith("linux") and not os.access("/tmp/.X11-unix", os.W_OK)
        for num in range(90, 200):
            if Path(f"/tmp/.X{num}-lock").exists() or Path(f"/tmp/.X11-unix/X{num}").exists():
                continue
            rfd, wfd = os.pipe()
            cmd = ["Xvfb", f":{num}", "-displayfd", str(wfd), "-screen", "0",
                   self.cfg["xvfb_screen"], "-nolisten", "tcp", "+extension", "GLX", "-noreset"]
            if no_unix:
                cmd += ["-nolisten", "unix"]
            self.xvfb = subprocess.Popen(cmd, pass_fds=(wfd,), stdout=subprocess.DEVNULL,
                                         stderr=open(WORK / "xvfb.log", "w"), start_new_session=True)
            os.close(wfd)
            ready = read_line(rfd, XVFB_READY_TIMEOUT)
            os.close(rfd)
            if ready:
                self.display = f":{ready}"
                break
            if ready is None:
                log(f"Xvfb :{num} gave no answer within {XVFB_READY_TIMEOUT:.0f} s - trying the next display")
            self.stop_xvfb()    # display taken after all (or Xvfb hangs) - try the next one
        else:
            raise CaptureError(f"could not start Xvfb on :90-:199, see {WORK / 'xvfb.log'}")

        env = dict(os.environ)
        env["DISPLAY"] = self.display
        env["LIBGL_ALWAYS_SOFTWARE"] = "1"
        env["GALLIUM_DRIVER"] = "llvmpipe"
        for var in ("FLTK_SCHEME", "WAYLAND_DISPLAY", "XAUTHORITY"):
            env.pop(var, None)
        self.env = env
        log(f"Xvfb running on display {self.display} ({self.cfg['xvfb_screen']})")

    def start_mission(self):
        self.antler = subprocess.Popen(
            ["pAntler", self.moos_file.name, "--MOOSTimeWarp=1"],
            cwd=self.mission_dir, env=self.env, stdin=subprocess.DEVNULL,
            stdout=open(WORK / "antler.log", "w"), stderr=subprocess.STDOUT,
            start_new_session=True)
        log(f"pAntler started (pid {self.antler.pid}, port {self.cfg['moos_port']})")

    # -- teardown ------------------------------------------------------------
    def _mission_pids(self):
        """PIDs of every process whose cwd is the generated mission dir.

        pAntler puts each child in its own process group, so killing pAntler's
        group is not enough; this catches anything left behind.
        """
        pids = []
        for p in Path("/proc").iterdir():
            if not p.name.isdigit() or int(p.name) == os.getpid():
                continue
            try:
                if Path(os.readlink(p / "cwd")) == self.mission_dir:
                    pids.append(int(p.name))
            except OSError:
                pass
        return pids

    def stop(self):
        if self.antler and self.antler.poll() is None:
            try:
                os.killpg(self.antler.pid, signal.SIGTERM)  # pAntler terminates its children
            except ProcessLookupError:
                pass
            try:
                self.antler.wait(timeout=8)
            except subprocess.TimeoutExpired:
                pass
        for sig in (signal.SIGTERM, signal.SIGKILL):
            pids = self._mission_pids()
            if not pids:
                break
            for pid in pids:
                try:
                    os.kill(pid, sig)
                except ProcessLookupError:
                    pass
            time.sleep(1.5)
        if self.antler and self.antler.poll() is None:
            os.killpg(self.antler.pid, signal.SIGKILL)
        self.stop_xvfb()
        leftovers = self._mission_pids()
        if leftovers:
            log(f"WARNING: processes still running in {self.mission_dir}: {leftovers}")

    def stop_xvfb(self):
        if self.xvfb and self.xvfb.poll() is None:
            self.xvfb.terminate()
            try:
                self.xvfb.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.xvfb.kill()

    # -- MOOS helpers --------------------------------------------------------
    def _run(self, cmd, timeout):
        return subprocess.run(cmd, cwd=self.mission_dir, env=self.env, timeout=timeout,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True)

    def poke(self, var, value):
        """Post VAR=value to the MOOSDB (always as a string)."""
        r = self._run(["uPokeDB", self.moos_file.name, f"{var}:={value}"], timeout=30)
        if r.returncode not in (0,):
            log(f"uPokeDB {var} returned {r.returncode}")  # its exit code is unreliable
        log(f"poke {var}={value}")

    def wait_for(self, condition, timeout=None):
        """Block until the MOOS logic condition holds; raise on timeout."""
        timeout = timeout or self.cfg["timing"]["query_timeout"]
        r = self._run(["uQueryDB", self.moos_file.name, f"--condition={condition}",
                       f"--wait={timeout}"], timeout=timeout + 20)
        if r.returncode != 0:
            raise CaptureError(f"timed out after {timeout}s waiting for {condition}")
        log(f"condition met: {condition}")

    # -- X helpers -----------------------------------------------------------
    def xdo(self, *args, timeout=15):
        r = subprocess.run(["xdotool", *map(str, args)], env=self.env, timeout=timeout,
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise CaptureError(f"xdotool {' '.join(map(str, args))} failed: {r.stderr.strip()}")
        return r.stdout

    def find_window(self):
        want_w, want_h = self.cfg["window"]["width"], self.cfg["window"]["height"]
        deadline = time.time() + self.cfg["timing"]["startup_timeout"]
        wid, geom = None, None
        while time.time() < deadline:
            if self.antler.poll() is not None:
                raise CaptureError(f"pAntler exited early, see {WORK / 'antler.log'}")
            try:
                out = self.xdo("search", "--onlyvisible", "--name", "pMarineViewer").split()
            except CaptureError:
                out = []
            if out:
                wid = out[0]
                g = dict(line.split("=", 1) for line in
                         self.xdo("getwindowgeometry", "--shell", wid).split())
                geom = (int(g["X"]), int(g["Y"]), int(g["WIDTH"]), int(g["HEIGHT"]))
                if geom[2:] == (want_w, want_h):
                    self.win = geom
                    log(f"viewer window {wid} at {geom}")
                    return
            time.sleep(0.5)
        raise CaptureError(f"viewer window with size {want_w}x{want_h} did not appear "
                           f"(last seen: {geom})")

    def park_pointer(self):
        """Move the pointer outside the viewer window (no tooltips, no hover)."""
        sw, sh = (int(v) for v in self.cfg["xvfb_screen"].split("x")[:2])
        self.xdo("mousemove", "--sync", sw - 1, sh - 1)

    def click(self, name):
        pos = self.cfg["clicks"].get(name)
        if pos is None:
            log(f"click '{name}' not configured - skipped")
            return False
        x, y = self.win[0] + pos[0], self.win[1] + pos[1]
        self.xdo("mousemove", "--sync", x, y, "click", "1")
        log(f"clicked '{name}' at window {tuple(pos)}")
        time.sleep(0.2)
        self.park_pointer()
        time.sleep(self.cfg["timing"]["settle_after_click"])
        return True

    def grab(self):
        x, y, w, h = self.win
        if self.use_xcb:
            img = ImageGrab.grab(bbox=(x, y, x + w, y + h), xdisplay=self.display)
        else:
            tmp = WORK / "grab.png"
            subprocess.run(["import", "-window", "root", "-crop", f"{w}x{h}+{x}+{y}", "+repage",
                            str(tmp)], env=self.env, check=True, timeout=20)
            img = Image.open(tmp)
            img.load()
        return img.convert("RGB")

    def stable_grab(self, name):
        """Grab until two consecutive frames match outside the masks."""
        t = self.cfg["timing"]
        rects = compare.masks_for(self.cfg, name)
        prev = self.grab()
        for _ in range(t["stable_grab_tries"]):
            time.sleep(t["stable_grab_interval"])
            cur = self.grab()
            st = compare.diff_stats(prev, cur, rects)
            if st["diff_pixels"] == 0:
                return cur
            last_bbox = st["bbox"]
            prev = cur
        log(f"WARNING: {name} never became stable; still changing inside bbox {last_bbox} "
            "(a missing mask?). Keeping the last frame.")
        return cur


# ---------------------------------------------------------------------------
# Scenario
# ---------------------------------------------------------------------------
def run_capture(cfg, out_dir, only=None):
    WORK.mkdir(exist_ok=True)
    mission_dir = WORK / "mission"
    moos_file = build_mission(cfg, mission_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    t = cfg["timing"]

    s = Session(cfg, mission_dir, moos_file)
    try:
        s.start_xvfb()
        s.start_mission()
        s.find_window()
        s.park_pointer()
        s.wait_for("IVPHELM_STATE=PARK", t["startup_timeout"])
        time.sleep(t["settle_after_startup"])

        s.click("appcast_node")
        s.click("appcast_app")

        if not s.click("deploy"):
            raise CaptureError("clicks.deploy must be configured")
        try:
            s.wait_for("DEPLOY=true", 10)
        except CaptureError:
            raise CaptureError("DEPLOY click had no effect - update clicks.deploy in config.json "
                               "(window-relative [x, y] of the DEPLOY button)")
        s.wait_for("IVPHELM_STATE=DRIVE")
        s.poke("USM_SIM_PAUSED", "true")
        time.sleep(1.0)

        # start_pos in the sim config counts as reset #1.
        reset_count = 1
        for sc in cfg["scenarios"]:
            if only and sc["name"] not in only:
                continue
            p = sc["pose"]
            s.poke("PNR_PAUSE", "true")
            time.sleep(1.0)
            reset_count += 1
            s.poke("USM_RESET", f"x={p['x']},y={p['y']},heading={p['heading']},speed={p['speed']}")
            s.wait_for(f"USM_RESET_COUNT={reset_count}")
            if sc.get("wait_for"):
                s.wait_for(sc["wait_for"])
            time.sleep(1.0)
            s.poke("PNR_PAUSE", "false")
            time.sleep(t["settle_before_capture"])
            img = s.stable_grab(sc["name"])
            path = out_dir / f"{sc['name']}.png"
            img.save(path)
            log(f"saved {path}")
    finally:
        s.stop()
        log("teardown complete")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=HERE / "actual", type=Path,
                    help="directory for the screenshots (default: actual/)")
    ap.add_argument("--config", default=compare.CONFIG_PATH)
    ap.add_argument("scenarios", nargs="*", help="only capture these scenarios (default: all)")
    args = ap.parse_args()

    # Turn SIGTERM/SIGHUP into an exception so the finally-teardown runs.
    def _raise(signum, _frame):
        raise KeyboardInterrupt(f"signal {signum}")
    signal.signal(signal.SIGTERM, _raise)
    signal.signal(signal.SIGHUP, _raise)

    cfg = compare.load_config(args.config)
    try:
        check_env()
        run_capture(cfg, args.out, args.scenarios or None)
    except CaptureError as e:
        log(f"ERROR: {e}")
        return 2
    except KeyboardInterrupt:
        log("interrupted")
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
