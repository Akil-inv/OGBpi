"""Touch: raw events to taps, and the four-corner calibration (rotation, swap, invert in one map)."""

import os
import struct

from ogbpi_screen import touch

EV = struct.Struct("llHHi")


def ev(typ, code, val):
    return EV.pack(0, 0, typ, code, val)


def press(x, y, jitter=0):
    out = ev(1, 330, 1)
    for k in range(5):
        out += ev(3, 0, x + (jitter if k % 2 else -jitter)) + ev(3, 1, y) + ev(0, 0, 0)
    return out + ev(1, 330, 0) + ev(0, 0, 0)


def raw_of(sx, sy):
    """A panel mounted rotated 90°: raw X follows screen Y (inverted), raw Y follows screen X."""
    return 200 + (320 - sy) / 320 * 3700, 150 + sx / 480 * 3800


def test_calibration_learns_a_rotated_panel_and_maps_taps(tmp_path):
    cal = touch.Calibration(str(tmp_path / "cal.json"))
    for sx, sy in touch.TARGETS:
        cal.tap(*raw_of(sx, sy))
    assert cal.done and cal.done["error_px"] < 1
    saved = touch.load_cal(str(tmp_path / "cal.json"))
    r, w = os.pipe()
    t = touch.Touch.__new__(touch.Touch)
    t.fd, t.cal, t.x, t.y, t.down, t.samples = r, saved, None, None, False, []
    rx, ry = raw_of(440, 280)  # where the Power button is
    os.write(w, press(int(rx), int(ry), jitter=20))
    os.set_blocking(r, False)
    (x, y), = t.read()
    assert abs(x - 440) <= 2 and abs(y - 280) <= 2


def test_inconsistent_taps_ask_again(tmp_path):
    cal = touch.Calibration(str(tmp_path / "cal.json"))
    for i, (sx, sy) in enumerate(touch.TARGETS):
        rx, ry = raw_of(sx, sy)
        cal.tap(rx + (900 if i == 2 else 0), ry)  # one tap far off the cross
    assert cal.done is None and cal.raw == [] and cal.msg
    assert not os.path.exists(tmp_path / "cal.json")


def test_without_calibration_swap_and_invert_still_apply():
    t = touch.Touch.__new__(touch.Touch)
    t.cal, t.rx, t.ry, t.swap, t.ix, t.iy = None, (0, 4095), (0, 4095), True, False, True
    assert t.map(0, 4095) == (479, 319)
