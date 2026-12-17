#!/usr/bin/env python3
"""Capture reproducible screenshots of alogview and geoview (see config.json).

For every scene: copy its input files into .work/<scene>/, start the app there
on a private Xvfb display, wait for its main window at the configured size,
grab the window until two consecutive frames match, save <scene>.png, stop
the app. The image comparison is ../compare.py with this directory's config.

Needs this repo's bin/ first on PATH (run.sh takes care of it).
"""

import argparse
import os
import select
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from PIL import Image, ImageGrab, features

HERE = Path(__file__).resolve().parent
# SIBLINGS_REPO (set by run.sh): lets a copy of this harness run against the
# real repo's build, e.g. the hook's trusted copy from the start of a turn.
REPO = Path(os.environ.get("SIBLINGS_REPO") or HERE.parents[2]).resolve()
XVFB_READY_TIMEOUT = 10.0   # s to wait for Xvfb's -displayfd answer per display
WORK = HERE / ".work"
CONFIG_PATH = HERE / "config.json"
sys.path.insert(0, str(HERE.parent))
import compare  # noqa: E402  (shared with the pMarineViewer harness)

APPS = ["alogview", "geoview"]


class CaptureError(RuntimeError):
    pass


def log(msg):
    print(f"[siblings {time.strftime('%H:%M:%S')}] {msg}", flush=True)


def check_env():
    bin_dir = (REPO / "bin").resolve()
    for tool in APPS:
        path = shutil.which(tool)
        if not path:
            raise CaptureError(f"{tool} not found on PATH - build the repo (./build.sh).")
        if Path(path).resolve().parent != bin_dir:
            raise CaptureError(f"{tool} resolves to {path}, not {bin_dir}. Put {bin_dir} first on PATH.")
    for tool in ["Xvfb", "xdotool"]:
        if not shutil.which(tool):
            raise CaptureError(f"{tool} not installed: sudo apt install xvfb xdotool")


def expand(s):
    return s.replace("{repo}", str(REPO)).replace("{here}", str(HERE))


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


class Display:
    """A private Xvfb server plus the X helpers the scenes need."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.proc = None
        self.name = None
        self.env = None
        self.use_xcb = features.check("xcb")

    def start(self):
        # WSLg mounts /tmp/.X11-unix read-only. On Linux, X clients also connect
        # through the abstract socket, so skip the file socket instead of
        # remounting with sudo. Without the file socket, Xvfb's own display
        # search does not see displays that are in use (WSLg's :0), so try
        # numbers from :90 up ourselves. With an explicit number, -displayfd
        # reports it once the server accepts connections (empty if taken).
        no_unix = sys.platform.startswith("linux") and not os.access("/tmp/.X11-unix", os.W_OK)
        for num in range(90, 200):
            if Path(f"/tmp/.X{num}-lock").exists() or Path(f"/tmp/.X11-unix/X{num}").exists():
                continue
            rfd, wfd = os.pipe()
            cmd = ["Xvfb", f":{num}", "-displayfd", str(wfd), "-screen", "0",
                   self.cfg["xvfb_screen"], "-nolisten", "tcp", "+extension", "GLX", "-noreset"]
            if no_unix:
                cmd += ["-nolisten", "unix"]
            self.proc = subprocess.Popen(cmd, pass_fds=(wfd,), stdout=subprocess.DEVNULL,
                                         stderr=open(WORK / "xvfb.log", "w"), start_new_session=True)
            os.close(wfd)
            ready = read_line(rfd, XVFB_READY_TIMEOUT)
            os.close(rfd)
            if ready:
                self.name = f":{ready}"
                break
            if ready is None:
                log(f"Xvfb :{num} gave no answer within {XVFB_READY_TIMEOUT:.0f} s - trying the next display")
            self.stop()     # display taken after all (or Xvfb hangs) - try the next one
        else:
            raise CaptureError(f"could not start Xvfb on :90-:199, see {WORK / 'xvfb.log'}")

        env = dict(os.environ)
        env["DISPLAY"] = self.name
        env["LIBGL_ALWAYS_SOFTWARE"] = "1"
        env["GALLIUM_DRIVER"] = "llvmpipe"
        # Background images must come from this build's ivp/data, not a user dir.
        for var in ("FLTK_SCHEME", "WAYLAND_DISPLAY", "XAUTHORITY", "IVP_IMAGE_DIRS"):
            env.pop(var, None)
        self.env = env
        log(f"Xvfb running on display {self.name} ({self.cfg['xvfb_screen']})")
        self.park_pointer()

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    def xdo(self, *args, timeout=15):
        r = subprocess.run(["xdotool", *map(str, args)], env=self.env, timeout=timeout,
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise CaptureError(f"xdotool {' '.join(map(str, args))} failed: {r.stderr.strip()}")
        return r.stdout

    def park_pointer(self):
        """Move the pointer to the screen corner, outside every app window.

        Done once per display: --sync waits for a motion event, which never
        comes if the pointer is already there.
        """
        sw, sh = (int(v) for v in self.cfg["xvfb_screen"].split("x")[:2])
        self.xdo("mousemove", "--sync", sw - 1, sh - 1)

    def find_window(self, scene, app):
        want = (scene["window"]["width"], scene["window"]["height"])
        deadline = time.time() + self.cfg["timing"]["startup_timeout"]
        geom = None
        while time.time() < deadline:
            if app.poll() is not None:
                raise CaptureError(f"{scene['args'][0]} exited early (code {app.returncode}), "
                                   f"see {WORK / scene['name'] / 'app.log'}")
            try:
                wids = self.xdo("search", "--onlyvisible", "--name", scene["window_name"]).split()
            except CaptureError:
                wids = []
            for wid in wids:
                g = dict(line.split("=", 1) for line in
                         self.xdo("getwindowgeometry", "--shell", wid).split())
                geom = (int(g["X"]), int(g["Y"]), int(g["WIDTH"]), int(g["HEIGHT"]))
                if geom[2:] == want:
                    log(f"{scene['name']}: window {wid} at {geom}")
                    return geom
            time.sleep(0.5)
        raise CaptureError(f"{scene['name']}: window '{scene['window_name']}' with size "
                           f"{want[0]}x{want[1]} did not appear (last seen: {geom})")

    def grab(self, win):
        x, y, w, h = win
        if self.use_xcb:
            img = ImageGrab.grab(bbox=(x, y, x + w, y + h), xdisplay=self.name)
        else:
            tmp = WORK / "grab.png"
            subprocess.run(["import", "-window", "root", "-crop", f"{w}x{h}+{x}+{y}", "+repage",
                            str(tmp)], env=self.env, check=True, timeout=20)
            img = Image.open(tmp)
            img.load()
        return img.convert("RGB")

    def stable_grab(self, name, win):
        t = self.cfg["timing"]
        rects = compare.masks_for(self.cfg, name)
        prev = self.grab(win)
        for _ in range(t["stable_grab_tries"]):
            time.sleep(t["stable_grab_interval"])
            cur = self.grab(win)
            st = compare.diff_stats(prev, cur, rects)
            if st["diff_pixels"] == 0:
                return cur
            last_bbox = st["bbox"]
            prev = cur
        log(f"WARNING: {name} never became stable; still changing inside bbox {last_bbox}. "
            "Keeping the last frame.")
        return cur


def stop_app(app):
    if app and app.poll() is None:
        try:
            os.killpg(app.pid, signal.SIGTERM)
            app.wait(timeout=5)
        except ProcessLookupError:
            pass
        except subprocess.TimeoutExpired:
            os.killpg(app.pid, signal.SIGKILL)
            app.wait(timeout=5)


def capture_scene(disp, scene, out_dir):
    cwd = WORK / scene["name"]
    if cwd.exists():
        shutil.rmtree(cwd)      # also drops alogview's *_alvtmp cache of an older fixture
    cwd.mkdir(parents=True)
    for f in scene.get("files", []):
        shutil.copy(expand(f), cwd)

    app = subprocess.Popen([expand(a) for a in scene["args"]], cwd=cwd, env=disp.env,
                           stdin=subprocess.DEVNULL, stdout=open(cwd / "app.log", "w"),
                           stderr=subprocess.STDOUT, start_new_session=True)
    log(f"{scene['name']}: started {scene['args'][0]} (pid {app.pid})")
    try:
        win = disp.find_window(scene, app)
        time.sleep(disp.cfg["timing"]["settle_before_capture"])
        img = disp.stable_grab(scene["name"], win)
        path = out_dir / f"{scene['name']}.png"
        img.save(path)
        log(f"saved {path}")
    finally:
        stop_app(app)


def run_capture(cfg, out_dir, only=None):
    WORK.mkdir(exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    disp = Display(cfg)
    try:
        disp.start()
        for scene in cfg["scenes"]:
            if only and scene["name"] not in only:
                continue
            capture_scene(disp, scene, out_dir)
    finally:
        disp.stop()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=HERE / "actual", type=Path,
                    help="directory for the screenshots (default: actual/)")
    ap.add_argument("--config", default=CONFIG_PATH)
    ap.add_argument("scenes", nargs="*", help="only capture these scenes (default: all)")
    args = ap.parse_args()

    def _raise(signum, _frame):
        raise KeyboardInterrupt(f"signal {signum}")
    signal.signal(signal.SIGTERM, _raise)
    signal.signal(signal.SIGHUP, _raise)

    cfg = compare.load_config(args.config)
    try:
        check_env()
        run_capture(cfg, args.out, args.scenes or None)
    except CaptureError as e:
        log(f"ERROR: {e}")
        return 2
    except KeyboardInterrupt:
        log("interrupted")
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
