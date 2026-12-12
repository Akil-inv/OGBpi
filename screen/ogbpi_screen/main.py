"""fo-screen: the screen shell's main loop (user `ogbpi`, started by systemd).

    python3 -m ogbpi_screen.main [--run DIR] [--data DIR] [--apps DIR]
                                 [--fb DEV|none] [--hdmi DEV|none] [--snapshot FILE]

Reads status.json, touch and mirror taps, draws to every output, and writes a
heartbeat for fo-health (`<run>/hb/screen.json`) with the status it last drew.
"""

import argparse
import json
import os
import select
import subprocess
import sys
import time

try:
    import tomllib
except ImportError:
    tomllib = None

from . import outputs, touch, webphotos
from .model import Gate, read_status
from .shell import Shell
from .thumbs import Cache

HERE = os.path.dirname(os.path.abspath(__file__))


def log(*a):
    print("fo-screen:", *a, file=sys.stderr, flush=True)


def load_settings(data):
    try:
        with open(os.path.join(data, "screen.toml"), "rb") as f:
            return tomllib.load(f) if tomllib else {}
    except (OSError, ValueError):
        return {}


def atomic_write(path, data):
    tmp = f"{path}.tmp"
    with open(tmp, "w") as f:
        f.write(data)
    os.replace(tmp, path)


class Backlight:
    """Dims after a while with nothing going on; any touch or event wakes it."""

    def __init__(self, dim_after=120):
        paths = [p for p in (os.path.join("/sys/class/backlight", n, "brightness")
                             for n in (os.listdir("/sys/class/backlight") if os.path.isdir("/sys/class/backlight")
                                       else [])) if os.access(p, os.W_OK)]
        self.path = paths[0] if paths else None
        self.max = None
        if self.path:
            try:
                self.max = int(open(os.path.join(os.path.dirname(self.path), "max_brightness")).read())
            except (OSError, ValueError):
                self.max = 1
        self.dim_after = dim_after
        self.dimmed = False
        self.last = time.time()

    def wake(self):
        self.last = time.time()
        if self.dimmed and self.path:
            self._set(self.max)
        self.dimmed = False

    def tick(self, busy):
        if busy:
            self.last = time.time()
        if self.path and not self.dimmed and time.time() - self.last > self.dim_after:
            self._set(max(1, (self.max or 1) // 10))
            self.dimmed = True

    def _set(self, v):
        try:
            with open(self.path, "w") as f:
                f.write(str(v))
        except OSError:
            pass


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default=os.environ.get("OGBPI_RUN", "/run/ogbpi"))
    ap.add_argument("--data", default=os.environ.get("OGBPI_DATA", "/var/lib/ogbpi"))
    ap.add_argument("--apps", default=os.path.join(HERE, "apps"))
    ap.add_argument("--fb", default="auto")
    ap.add_argument("--hdmi", default="auto")
    ap.add_argument("--snapshot", help="also write every frame to this PNG (testing without a screen)")
    args = ap.parse_args(argv)

    cfg = load_settings(args.data)
    screen_data = os.path.join(args.data, "screen")
    os.makedirs(screen_data, exist_ok=True)
    gate = Gate(os.path.join(args.run, "core.sock"))
    shell = Shell(gate, Cache(os.path.join(screen_data, "thumbs")), args.apps, screen_data, log=log)

    small, hdmi = outputs.find_framebuffers() if "auto" in (args.fb, args.hdmi) else (None, None)
    small = None if args.fb == "none" else (small if args.fb == "auto" else args.fb)
    hdmi = None if args.hdmi == "none" else (hdmi if args.hdmi == "auto" else args.hdmi)
    outs = []
    for dev, rot in ((small, cfg.get("rotate", 0)), (hdmi, 0)):
        if dev:
            try:
                outs.append(outputs.Framebuffer(dev, rotate=rot))
                log("output", dev, outputs.fb_info(dev))
            except OSError as e:
                log("output", dev, "not usable:", e)
    if not outs:
        log("no screen found: only the mirror (and --snapshot) will show it")

    cal_path = os.path.join(screen_data, "touch-cal.json")

    def open_touch():
        """Find the touch controller by name (it may appear after the screen starts)."""
        tdev = cfg.get("touch_device") or touch.find(cfg.get("touch_name", "ADS7846"))
        if not tdev:
            return None
        try:
            t = touch.Touch(tdev, touch.load_cal(cal_path), cfg.get("touch_swap_xy", False),
                            cfg.get("touch_invert_x", False), cfg.get("touch_invert_y", False))
            log("touch", tdev, "calibrated" if t.cal else "not calibrated yet")
            return t
        except OSError as e:
            log("touch", tdev, "not usable:", e)
            return None

    tch = open_touch()
    next_touch_try = time.time() + 10
    # No calibration yet: the four-corner calibration comes before anything else.
    calib = touch.Calibration(cal_path) if tch and not tch.cal else None

    light = Backlight(cfg.get("dim_after_s", 120))
    hb_dir = os.path.join(args.run, "hb")
    status_path = os.path.join(args.run, "status.json")
    mirror_file = os.path.join(args.run, "mirror.json")
    mirror, mirror_conf = None, None
    st_mtime = None
    drew = 0
    last_draw = 0.0
    last_hb = 0.0
    last_activity = 0.0
    last_mirror_check = 0.0
    minute = None
    dirty = True
    runner = ChecksRunner(shell, log)
    shell.before_eject = runner.stop
    shell.background = lambda: runner.describe(time.time())

    while True:
        now = time.time()
        # Status from the core.
        try:
            mt = os.stat(status_path).st_mtime_ns
        except OSError:
            mt = None
        if mt != st_mtime:
            st_mtime = mt
            st = read_status(status_path)
            old = shell.status
            shell.update(st)
            if st and old and (st.get("questions") != old.get("questions") or bool(st.get("run")) != bool(old.get("run"))
                               or st.get("last") != old.get("last")):
                light.wake()
            dirty = True
        # Taps: touch and mirror.
        if tch is None and now >= next_touch_try:
            tch = open_touch()
            next_touch_try = now + 10
            if tch and not tch.cal:
                calib, dirty = touch.Calibration(cal_path), True
        try:
            raw = tch.read_raw() if tch else []
        except OSError as e:
            log("touch lost:", e)
            tch.close()
            tch, raw = None, []
        if calib:
            for rx, ry, *_start in raw:
                light.wake()
                calib.tap(rx, ry)
                dirty = True
            if calib.done:
                tch.cal = calib.done
                log("touch calibrated, worst error", round(calib.done["error_px"], 1), "px")
                calib = None
            raw = []
            if mirror:  # the mirror can't calibrate the panel: drop its taps meanwhile
                while not mirror.taps.empty():
                    mirror.taps.get_nowait()
        taps = [(touch.gesture(tch.map(sx, sy), tch.map(rx, ry)), False) for rx, ry, sx, sy in raw]
        if mirror:
            while not mirror.taps.empty():
                taps.append((("tap", *mirror.taps.get_nowait()), True))
        for g, remote in taps:
            if light.dimmed:
                light.wake()   # the first touch only wakes the screen
                dirty = True
                continue
            light.wake()
            if g[0] == "drag" and shell.drag(*g[1:]):
                dirty = True
            elif shell.tap(*(g[1:3] if g[0] == "tap" else g[3:5]), remote):
                dirty = True
            if now - last_activity > 30:
                gate.call("activity")
                last_activity = now
        # The mirror follows mirror.json and flight mode.
        if now - last_mirror_check > 2:
            last_mirror_check = now
            conf = outputs.read_mirror_file(mirror_file)
            flight = bool(((shell.status or {}).get("flight") or {}).get("on"))
            want = conf if conf and not flight else None
            if want != mirror_conf:
                if mirror:
                    mirror.stop()
                    outs.remove(mirror)
                    mirror = None
                    log("mirror off")
                if want:
                    try:
                        mirror = outputs.Mirror(int(want["port"]), want["code"],
                                                paired_file=os.path.join(screen_data, "mirror-paired.json"))
                        mirror.photos = webphotos.PhotoSource(shell)
                        outs.append(mirror)
                        log("mirror on, port", want["port"])
                    except OSError as e:
                        log("mirror:", e)
                mirror_conf = want
                dirty = True
        # Shot checks in the background (stopped while a card is copying).
        if runner.tick(now):
            dirty = True
        # Redraw when needed: changes, the clock, progress, an armed button running out.
        m = time.strftime("%H:%M")
        busy = bool((shell.status or {}).get("run"))
        if m != minute:
            minute = m
            dirty = True
        if shell.armed or (busy and now - last_draw > 0.5):
            dirty = dirty or now - last_draw > 0.5
        if dirty:
            c = calib.draw() if calib else shell.render()
            f1 = c.final()
            for o in list(outs):
                try:
                    o.show(f1, c.img)
                except OSError as e:
                    log("output failed:", e)
                    outs.remove(o)
            if args.snapshot:
                f1.save(args.snapshot + ".tmp.png")
                os.replace(args.snapshot + ".tmp.png", args.snapshot)
            drew = (shell.status or {}).get("updated", 0)
            last_draw = now
            dirty = False
        light.tick(busy)
        # Heartbeat for fo-health.
        if now - last_hb > 2:
            last_hb = now
            try:
                os.makedirs(hb_dir, exist_ok=True)
                apps = {n: ("disabled: " + s.disabled if s.disabled else ("error: " + s.error if s.error else "ok"))
                        for n, s in shell.apps.items()}
                atomic_write(os.path.join(hb_dir, "screen.json"),
                             json.dumps({"at": int(now), "drew": drew, "busy": False, "apps": apps}))
            except OSError as e:
                log("heartbeat:", e)
        fds = [tch] if tch else []
        select.select(fds, [], [], 0.05)


class ChecksRunner:
    """Starts the shot checks (python3 -m ogbpi_screen.checks) when the rig is idle, stops them
    the moment a card goes in or the rig is hot. Lowest CPU and disk priority. Reads the vault only."""

    def __init__(self, shell, log):
        self.shell, self.log = shell, log
        self.proc = None
        self.next_start = 0.0
        self.vault = None
        self.warned = False
        self.up_to_date = None   # the backups (history) the last complete run covered

    @staticmethod
    def busy(st):
        sysd = st.get("system") or {}
        return bool(st.get("run") or st.get("queue") or st.get("questions") or st.get("stopping")
                    or (st.get("vault_check") or {}).get("running") or (sysd.get("temp_c") or 0) >= 70)

    @staticmethod
    def why_busy(st):
        sysd = st.get("system") or {}
        if st.get("run") or st.get("queue"):
            return "backup running"
        if st.get("questions"):
            return "waiting for an answer"
        if (st.get("vault_check") or {}).get("running"):
            return "vault check running"
        if (sysd.get("temp_c") or 0) >= 70:
            return f"rig hot ({sysd['temp_c']:.0f} °C)"
        return None

    @staticmethod
    def backups_key(st):
        h = [x.get("at") for x in st.get("history") or [] if x.get("kind") == "backup"]
        return (len(h), max(h) if h else 0)

    def describe(self, now):
        """(icon, text, colour) for the screen's background line, or None without a vault."""
        st = self.shell.status or {}
        if not (st.get("vault") or {}).get("path"):
            return None
        if (st.get("vault_check") or {}).get("running"):
            return ("sync", "Background: vault check · re-reading every file", "blue")
        if self.proc is not None and self.proc.poll() is None:
            p = {}
            try:
                with open(os.path.join(self.shell.checks_dir() or "", "progress.json")) as f:
                    p = json.load(f)
            except (OSError, ValueError):
                pass
            what = {"images": "checking photos", "camera data": "reading camera data",
                    "places": "placing photos on GPS"}.get(p.get("stage"), "checking photos")
            sess = os.path.basename(p.get("session") or "")
            count = f" {p['done']}/{p['total']}" if p.get("total") else ""
            when = f" · {sess[11:13]}:{sess[13:15]}" if len(sess) >= 15 else ""
            return ("sync", f"Background: {what}{count}{when}", "blue")
        if self.up_to_date == self.backups_key(st):
            return ("check", "Background: all photos checked", "muted")
        why = self.why_busy(st)
        if why:
            return ("schedule", f"Background: photo checks paused · {why}", "amber")
        wait = max(0, int(self.next_start - now))
        return ("schedule", f"Background: photo checks start in {max(1, (wait + 59) // 60)} min", "muted")

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None

    def tick(self, now):
        st = self.shell.status or {}
        v = st.get("vault") or {}
        key = (v.get("vault_id"), v.get("path"))
        if key != self.vault:  # vault changed: stop, reload what is known for this one
            self.stop()
            self.vault = key
            self.shell.load_checks()
            self.next_start = now + 20
        if self.proc is not None:
            if self.busy(st) or not v.get("path"):
                self.stop()
                self.next_start = now + 60
                return
            rc = self.proc.poll()
            if rc is None:
                return
            self.proc = None
            if rc == 0:
                self.up_to_date = self.backups_key(st)
            self.shell.load_checks()
            self.shell.review_sync()
            if rc in (2, 3) and not self.warned:
                self.warned = True
                missing = "exiftool" if rc == 2 else "numpy"
                self.shell.local_alert("Shot checks can't run" if rc == 2 else "Image checks can't run", "amber",
                                       f"{missing} is missing: run the install again")
            self.next_start = now + 300
            return True
        if now < self.next_start or self.busy(st) or not v.get("path") or not self.shell.checks_dir():
            return
        clock_ok = (st.get("system") or {}).get("clock_lost") is not True
        cmd = ["nice", "-n", "19", "ionice", "-c", "3", sys.executable, "-m", "ogbpi_screen.checks",
               v["path"], self.shell.checks_dir()] + (["--clock-ok"] if clock_ok else [])
        try:
            self.proc = subprocess.Popen(cmd, cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:
            self.log("checks:", e)
            self.next_start = now + 300


if __name__ == "__main__":
    main()
