"""Touch input straight from the kernel (evdev), no extra packages.

The touch controller is found by name (default "ADS7846", the XPT2046 on the
3.5" GPIO screens), not by eventN, which changes between boots. A tap is
reported when the finger lifts, at the average of the last few samples (the
resistive panel is noisy).

Raw values go through a calibration: an affine map from raw (x, y) to the
480x320 screen, fitted from four taps near the corners. It covers rotation,
swapped and inverted axes in one go. Saved in <data>/screen/touch-cal.json;
when it is missing the screen asks for the four taps before anything else.
"""

import fcntl
import glob
import json
import os
import struct

from .kit import H, W

EV_KEY, EV_ABS = 1, 3
BTN_TOUCH = 330
ABS_X, ABS_Y = 0, 1
ABS_MT_X, ABS_MT_Y, ABS_MT_TRACKING_ID = 0x35, 0x36, 0x39
EVENT = struct.Struct("llHHi")
SMOOTH = 4  # samples averaged for a tap
START = 3   # samples averaged for where a touch began
DRAG_PX = 20  # moved this far (screen px): a drag, not a tap

# Where the four calibration targets are drawn (screen pixels).
INSET = 30
TARGETS = [(INSET, INSET), (W - INSET, INSET), (W - INSET, H - INSET), (INSET, H - INSET)]
MAX_ERROR_PX = 25


def _name(n):
    try:
        with open(f"/sys/class/input/{n}/device/name") as f:
            return f.read().strip()
    except OSError:
        return ""


def _has_abs_xy(n):
    try:
        bits = open(f"/sys/class/input/{n}/device/capabilities/abs").read().split()
        low = int(bits[-1], 16)
        return bool(low & 0b11) or bool(low & (1 << ABS_MT_X))
    except (OSError, ValueError, IndexError):
        return False


def find(name="ADS7846"):
    """The touch device: by name first, else the first one with absolute X/Y."""
    devs = sorted(glob.glob("/dev/input/event*"), key=lambda d: int(d.rsplit("event", 1)[1] or 0))
    for dev in devs:
        if name and name.lower() in _name(os.path.basename(dev)).lower():
            return dev
    for dev in devs:
        if _has_abs_xy(os.path.basename(dev)):
            return dev
    return None


def absinfo(fd, axis):
    """(min, max) of an axis (EVIOCGABS)."""
    buf = bytearray(24)
    fcntl.ioctl(fd, 0x80184540 + axis, buf)
    _, mn, mx, _, _, _ = struct.unpack("6i", buf)
    return mn, mx


# ---- calibration --------------------------------------------------------------------------------

def _solve3(m, v):
    """Solve a 3x3 linear system (Cramer's rule). None if singular."""
    def det(a):
        return (a[0][0] * (a[1][1] * a[2][2] - a[1][2] * a[2][1])
                - a[0][1] * (a[1][0] * a[2][2] - a[1][2] * a[2][0])
                + a[0][2] * (a[1][0] * a[2][1] - a[1][1] * a[2][0]))
    d = det(m)
    if abs(d) < 1e-9:
        return None
    out = []
    for i in range(3):
        mi = [row[:] for row in m]
        for r in range(3):
            mi[r][i] = v[r]
        out.append(det(mi) / d)
    return out


def fit(raw, screen):
    """Affine map raw -> screen from point pairs (least squares).

    Returns ([a, b, c], [d, e, f], worst error in px) with sx = a*rx + b*ry + c,
    sy = d*rx + e*ry + f, or None if the points don't determine a map.
    """
    if len(raw) < 3:
        return None
    s = [[0.0] * 3 for _ in range(3)]
    for rx, ry in raw:
        p = (rx, ry, 1.0)
        for i in range(3):
            for j in range(3):
                s[i][j] += p[i] * p[j]
    coefs = []
    for k in range(2):
        v = [0.0] * 3
        for (rx, ry), sc in zip(raw, screen):
            for i, p in enumerate((rx, ry, 1.0)):
                v[i] += p * sc[k]
        c = _solve3(s, v)
        if c is None:
            return None
        coefs.append(c)
    err = max(((coefs[0][0] * rx + coefs[0][1] * ry + coefs[0][2] - sx) ** 2 +
               (coefs[1][0] * rx + coefs[1][1] * ry + coefs[1][2] - sy) ** 2) ** 0.5
              for (rx, ry), (sx, sy) in zip(raw, screen))
    return coefs[0], coefs[1], err


def load_cal(path):
    try:
        with open(path) as f:
            c = json.load(f)
        if len(c["x"]) == 3 and len(c["y"]) == 3:
            return c
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def save_cal(path, cx, cy, err, raw):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"x": cx, "y": cy, "error_px": round(err, 1), "raw": raw, "targets": TARGETS}, f)
    os.replace(tmp, path)


class Touch:
    def __init__(self, dev, cal=None, swap_xy=False, invert_x=False, invert_y=False):
        self.dev = dev
        self.fd = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
        self.cal = cal
        self.swap, self.ix, self.iy = swap_xy, invert_x, invert_y
        try:
            self.rx = absinfo(self.fd, ABS_X)
            self.ry = absinfo(self.fd, ABS_Y)
        except OSError:
            self.rx, self.ry = (0, 4095), (0, 4095)
        self.x = self.y = None
        self.down = False
        self.samples = []
        self.start = []

    def fileno(self):
        return self.fd

    def close(self):
        os.close(self.fd)

    def map(self, rx, ry):
        """Raw to screen. With a calibration: its affine map. Without: the raw range, plus
        swap / invert from screen.toml (rough, until calibrated)."""
        if self.cal:
            a, b, c = self.cal["x"]
            d, e, f = self.cal["y"]
            sx, sy = a * rx + b * ry + c, d * rx + e * ry + f
            return int(min(max(sx, 0), W - 1)), int(min(max(sy, 0), H - 1))
        fx = (rx - self.rx[0]) / max(1, self.rx[1] - self.rx[0])
        fy = (ry - self.ry[0]) / max(1, self.ry[1] - self.ry[0])
        if self.swap:
            fx, fy = fy, fx
        if self.ix:
            fx = 1 - fx
        if self.iy:
            fy = 1 - fy
        return int(min(max(fx, 0), 1) * (W - 1)), int(min(max(fy, 0), 1) * (H - 1))

    def read_raw(self):
        """Touches since the last call, raw: list of (rx, ry, sx, sy): where the finger lifted
        (averaged) and where it first settled. Raises OSError if the device went away."""
        taps = []
        try:
            data = os.read(self.fd, EVENT.size * 64)
        except BlockingIOError:
            return taps
        if not data:
            raise OSError("touch device closed")
        for off in range(0, len(data) - EVENT.size + 1, EVENT.size):
            _, _, typ, code, val = EVENT.unpack_from(data, off)
            if typ == EV_ABS and code in (ABS_X, ABS_MT_X):
                self.x = val
            elif typ == EV_ABS and code in (ABS_Y, ABS_MT_Y):
                self.y = val
            elif typ == 0 and code == 0 and self.down and self.x is not None and self.y is not None:
                self.samples.append((self.x, self.y))  # SYN_REPORT: one complete sample
                del self.samples[:-SMOOTH]
                if len(self.start) < START:
                    self.start.append((self.x, self.y))
            elif (typ == EV_KEY and code == BTN_TOUCH) or (typ == EV_ABS and code == ABS_MT_TRACKING_ID):
                pressed = val != 0 if typ == EV_KEY else val != -1
                if pressed and not self.down:
                    self.samples, self.start = [], []
                if self.down and not pressed:
                    pts = self.samples or ([(self.x, self.y)] if self.x is not None and self.y is not None else [])
                    if pts:
                        ex, ey = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
                        st = self.start or pts
                        taps.append((ex, ey, sum(p[0] for p in st) / len(st), sum(p[1] for p in st) / len(st)))
                    self.samples, self.start = [], []
                self.down = pressed
        return taps

    def read(self):
        """Taps since the last call, on the screen: list of (x, y)."""
        return [self.map(t[0], t[1]) for t in self.read_raw()]

    def gestures(self):
        """Since the last call, on the screen: ("tap", x, y) or ("drag", x0, y0, x1, y1)."""
        return [gesture(self.map(sx, sy), self.map(rx, ry)) for rx, ry, sx, sy in self.read_raw()]


def gesture(start, end):
    """A touch that moved DRAG_PX or more is a drag; else a tap where it lifted."""
    (x0, y0), (x1, y1) = start, end
    if abs(x1 - x0) >= DRAG_PX or abs(y1 - y0) >= DRAG_PX:
        return ("drag", x0, y0, x1, y1)
    return ("tap", x1, y1)


class Calibration:
    """Four taps on targets near the corners. draw() gives the frame; tap() takes a raw tap."""

    def __init__(self, path):
        self.path = path
        self.raw = []
        self.msg = None
        self.done = None  # the saved calibration when finished

    def target(self):
        return TARGETS[len(self.raw)] if len(self.raw) < len(TARGETS) else None

    def tap(self, rx, ry):
        self.raw.append((rx, ry))
        if len(self.raw) < len(TARGETS):
            return
        r = fit(self.raw, TARGETS)
        if r is None or r[2] > MAX_ERROR_PX:
            self.raw = []
            self.msg = "Those taps didn't line up: once more, on the centre of each cross"
            return
        cx, cy, err = r
        save_cal(self.path, cx, cy, err, self.raw)
        self.done = {"x": cx, "y": cy, "error_px": err}

    def draw(self):
        from .kit import Canvas
        c = Canvas()
        c.rect(0, 0, W, H, "bg")
        t = self.target()
        c.text(W / 2, 120, "Touch calibration", 18, "Bold", anchor="ma")
        c.text(W / 2, 150, f"Tap the centre of the cross · {len(self.raw) + 1} of 4", 12, fill="muted", anchor="ma")
        if self.msg:
            c.text(W / 2, 180, self.msg, 10.5, fill="amber", anchor="ma", max_w=W - 80)
        c.text(W / 2, 205, "Use a fingernail or a stylus", 10.5, fill="muted", anchor="ma")
        if t:
            x, y = t
            c.rect(x - 16, y - 1, x + 16, y + 1, "text")
            c.rect(x - 1, y - 16, x + 1, y + 16, "text")
            c.rect(x - 6, y - 6, x + 6, y + 6, None, r=6, outline="amber", width=2)
        return c
