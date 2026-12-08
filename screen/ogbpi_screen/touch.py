"""Touch input straight from the kernel (evdev), no extra packages.

A tap is reported when the finger lifts, at the last position. The touch
controller's raw range is read from the kernel and mapped to 480x320; if the
screen is mounted rotated, `swap_xy` / `invert_x` / `invert_y` in
<data>/screen.toml fix the mapping (to be set on the device).
"""

import fcntl
import glob
import os
import struct

from .kit import H, W

EV_KEY, EV_ABS = 1, 3
BTN_TOUCH = 330
ABS_X, ABS_Y = 0, 1
ABS_MT_X, ABS_MT_Y, ABS_MT_TRACKING_ID = 0x35, 0x36, 0x39
EVENT = struct.Struct("llHHi")


def _has_abs_xy(n):
    try:
        bits = open(f"/sys/class/input/{n}/device/capabilities/abs").read().split()
        low = int(bits[-1], 16)
        return bool(low & 0b11) or bool(low & (1 << ABS_MT_X))
    except (OSError, ValueError, IndexError):
        return False


def find():
    for dev in sorted(glob.glob("/dev/input/event*")):
        n = os.path.basename(dev)
        if _has_abs_xy(n):
            return dev
    return None


def absinfo(fd, axis):
    """(min, max) of an axis (EVIOCGABS)."""
    buf = bytearray(24)
    fcntl.ioctl(fd, 0x80184540 + axis, buf)
    _, mn, mx, _, _, _ = struct.unpack("6i", buf)
    return mn, mx


class Touch:
    def __init__(self, dev, swap_xy=False, invert_x=False, invert_y=False):
        self.fd = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
        self.swap, self.ix, self.iy = swap_xy, invert_x, invert_y
        try:
            self.rx = absinfo(self.fd, ABS_X)
            self.ry = absinfo(self.fd, ABS_Y)
        except OSError:
            self.rx, self.ry = (0, 4095), (0, 4095)
        self.x = self.y = None
        self.down = False

    def fileno(self):
        return self.fd

    def _map(self):
        fx = (self.x - self.rx[0]) / max(1, self.rx[1] - self.rx[0])
        fy = (self.y - self.ry[0]) / max(1, self.ry[1] - self.ry[0])
        if self.swap:
            fx, fy = fy, fx
        if self.ix:
            fx = 1 - fx
        if self.iy:
            fy = 1 - fy
        return int(min(max(fx, 0), 1) * W), int(min(max(fy, 0), 1) * H)

    def read(self):
        """Taps since the last call: list of (x, y)."""
        taps = []
        try:
            data = os.read(self.fd, EVENT.size * 64)
        except BlockingIOError:
            return taps
        for off in range(0, len(data) - EVENT.size + 1, EVENT.size):
            _, _, typ, code, val = EVENT.unpack_from(data, off)
            if typ == EV_ABS and code in (ABS_X, ABS_MT_X):
                self.x = val
            elif typ == EV_ABS and code in (ABS_Y, ABS_MT_Y):
                self.y = val
            elif (typ == EV_KEY and code == BTN_TOUCH) or (typ == EV_ABS and code == ABS_MT_TRACKING_ID):
                pressed = val != 0 if typ == EV_KEY else val != -1
                if self.down and not pressed and self.x is not None and self.y is not None:
                    taps.append(self._map())
                self.down = pressed
        return taps
