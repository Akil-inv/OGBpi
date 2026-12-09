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
import sys
import time

try:
    import tomllib
except ImportError:
    tomllib = None

from . import outputs, touch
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

    tdev = cfg.get("touch_device") or touch.find()
    tch = None
    if tdev:
        try:
            tch = touch.Touch(tdev, cfg.get("touch_swap_xy", False), cfg.get("touch_invert_x", False),
                              cfg.get("touch_invert_y", False))
            log("touch", tdev)
        except OSError as e:
            log("touch", tdev, "not usable:", e)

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
        taps = [(x, y, False) for x, y in (tch.read() if tch else [])]
        if mirror:
            while not mirror.taps.empty():
                taps.append((*mirror.taps.get_nowait(), True))
        for x, y, remote in taps:
            if light.dimmed:
                light.wake()   # the first touch only wakes the screen
                dirty = True
                continue
            light.wake()
            if shell.tap(x, y, remote):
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
                        mirror = outputs.Mirror(int(want["port"]), want["code"])
                        outs.append(mirror)
                        log("mirror on, port", want["port"])
                    except OSError as e:
                        log("mirror:", e)
                mirror_conf = want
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
            c = shell.render()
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
                             json.dumps({"at": int(now), "drew": drew,
                                         # Someone watching the mirror keeps the rig awake.
                                         "busy": bool(mirror and mirror.watched()), "apps": apps}))
            except OSError as e:
                log("heartbeat:", e)
        fds = [tch] if tch else []
        select.select(fds, [], [], 0.05)


if __name__ == "__main__":
    main()
