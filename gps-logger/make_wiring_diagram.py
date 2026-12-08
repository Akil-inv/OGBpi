#!/usr/bin/env python3
"""GPS logger: wiring, housing layout by level, side section, cable plan."""
import os

from PIL import Image, ImageDraw, ImageFont

S = 2                      # supersample
W, H = 1100, 1620          # logical size
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gps-logger-wiring.png")
FONT = "/usr/share/fonts/opentype/inter/Inter-{}.otf"

img = Image.new("RGB", (W * S, H * S), (250, 250, 247))
d = ImageDraw.Draw(img)
C = {"ink": (30, 34, 40), "mut": (105, 112, 122), "line": (200, 204, 210), "pcb": (24, 28, 34),
     "red": (214, 48, 40), "blk": (40, 40, 40), "blu": (40, 100, 215), "yel": (225, 170, 20),
     "grn": (30, 150, 70), "pur": (130, 70, 190), "org": (235, 120, 30), "wht": (150, 150, 150),
     "qt": (60, 60, 60), "new": (30, 150, 70), "card": (255, 255, 255), "amb": (200, 120, 0)}


def f(sz, w="Medium"):
    return ImageFont.truetype(FONT.format(w), int(sz * S))


def col(c):
    return C.get(c, c) if isinstance(c, str) else c


def T(x, y, t, sz=11, w="Medium", c="ink", a="la"):
    d.text((x * S, y * S), t, font=f(sz, w), fill=col(c), anchor=a)


def R(x0, y0, x1, y1, fill=None, out="ink", r=6, wd=1.2, dash=False):
    d.rounded_rectangle([x0 * S, y0 * S, x1 * S, y1 * S], radius=r * S, fill=col(fill) if fill else None,
                        outline=col(out) if out else None, width=int(wd * S))


def L(pts, c, wd=2.2):
    p = [(x * S, y * S) for x, y in pts]
    d.line(p, fill=col(c), width=int(wd * S), joint="curve")
    for x, y in pts[1:-1]:
        d.ellipse([x * S - wd * S / 2, y * S - wd * S / 2, x * S + wd * S / 2, y * S + wd * S / 2], fill=col(c))


def dot(x, y, c="ink", r=3):
    d.ellipse([(x - r) * S, (y - r) * S, (x + r) * S, (y + r) * S], fill=col(c))


def dashed(x0, y0, x1, y1, c="mut", wd=1.2, on=5, off=4):
    import math
    n = math.hypot(x1 - x0, y1 - y0)
    k = 0.0
    while k < n:
        a, b = k / n, min(k + on, n) / n
        d.line([((x0 + (x1 - x0) * a) * S, (y0 + (y1 - y0) * a) * S),
                ((x0 + (x1 - x0) * b) * S, (y0 + (y1 - y0) * b) * S)], fill=col(c), width=int(wd * S))
        k += on + off


def section(y, n, t, sub=None):
    T(30, y, f"{n}", 15, "Bold", "amb")
    T(52, y, t, 15, "Bold")
    if sub:
        T(52, y + 22, sub, 10.5, c="mut")
    d.line([(30 * S, (y - 10) * S), ((W - 30) * S, (y - 10) * S)], fill=col("line"), width=S)


# --- title ---------------------------------------------------------------------
T(30, 24, "GPS logger: wiring and housing plan", 22, "Bold")
T(30, 54, "Adafruit ESP32-S3 Feather · SAM-M10Q GPS · LIS3DH motion · BME280 · PC817 4-ch optocoupler · "
          "2000 mAh LiPo · rocker · camera socket", 11, c="mut")
T(30, 72, "Draft for checking at the bench. Pin numbers are the labels printed on the Feather. "
          "Sizes of GPS, sensor, switch and socket are not yet measured.", 11, c="mut")

# --- 1. wiring -------------------------------------------------------------------
section(110, "1", "What connects to what", "Front of the Feather, USB-C at the bottom.")

FX0, FX1, FY0, FY1 = 430, 590, 165, 585
R(FX0, FY0, FX1, FY1, fill="pcb", out=None, r=12)
T((FX0 + FX1) / 2, FY0 + 14, "Feather ESP32-S3", 12, "Bold", (240, 240, 240), "ma")
T((FX0 + FX1) / 2, FY0 + 32, "4 MB flash · 2 MB PSRAM", 9.5, c=(170, 175, 185), a="ma")
LEFT = ["SDA", "SCL", "5", "6", "9", "10", "11", "12", "13", "USB", "EN", "BAT"]
RIGHT = ["TX", "TX", "RX", "MI", "MO", "SCK", "A5", "A4", "A3", "A2", "A1", "A0", "GND", "3V", "3V", "RST"]
pin = {}
used_l = {"5", "9", "10", "11", "12", "EN"}
used_r = {"GND"}
for i, n in enumerate(LEFT):
    y = FY0 + 62 + i * 24
    pin["L" + n] = (FX0 + 10, y)
    dot(FX0 + 10, y, (215, 175, 70) if n in used_l else (110, 100, 70), 4.5)
    T(FX0 + 20, y, n, 10, "SemiBold", (240, 240, 240) if n in used_l else (130, 135, 145), "lm")
for i, n in enumerate(RIGHT):
    y = FY0 + 62 + i * 21
    pin["R" + n + str(i)] = (FX1 - 10, y)
    dot(FX1 - 10, y, (215, 175, 70) if n in used_r else (110, 100, 70), 4.5)
    T(FX1 - 20, y, n, 10, "SemiBold", (240, 240, 240) if n in used_r else (130, 135, 145), "rm")
GND = pin["RGND12"]
# QT port, battery JST, USB-C
QX, QY = 500, 300
R(QX - 16, QY - 9, QX + 16, QY + 9, fill=(235, 235, 230), out=None, r=2)
T(QX, QY - 24, "STEMMA QT", 8.5, "SemiBold", (240, 240, 240), "ma")
JX, JY = 470, 540
R(JX - 18, JY - 10, JX + 18, JY + 10, fill=(235, 235, 230), out=None, r=2)
T(JX, JY - 24, "BAT JST", 8.5, "SemiBold", (240, 240, 240), "ma")
R(495, FY1 - 6, 545, FY1 + 10, fill=(170, 175, 180), out=None, r=4)
T(520, FY1 + 16, "USB-C", 10, "SemiBold", a="ma")


def part(x0, y0, x1, y1, name, sub, new=False):
    R(x0, y0, x1, y1, fill="card", out="new" if new else "ink", wd=2 if new else 1.2, r=8)
    T(x0 + 10, y0 + 9, name, 12, "Bold")
    T(x0 + 10, y0 + 27, sub, 9.5, c="mut")
    if new:
        R(x1 - 40, y0 + 8, x1 - 8, y0 + 24, fill="new", out=None, r=6)
        T(x1 - 24, y0 + 10, "NEW", 9, "Bold", (255, 255, 255), "ma")


# I2C chain on the right
part(700, 150, 1060, 250, "SAM-M10Q GPS (SparkFun)", "41 × 41 mm · I2C 0x42 · antenna side UP", new=True)
part(700, 290, 1060, 380, "LIS3DH motion (Adafruit)", "26 × 18 mm · I2C 0x18 · INT1 wakes the Feather", new=True)
part(700, 420, 1060, 505, "BME280 weather", "I2C 0x76/0x77 · behind the louvres", )
# QT cables
L([(QX + 16, QY), (640, QY), (640, 225), (700, 225)], "qt", 4)
T(598, 310, "QT cable A · 100 mm", 9.5, "SemiBold", "qt")
L([(1020, 250), (1020, 290)], "qt", 4)
T(1012, 264, "QT cable B · 50 mm", 9.5, "SemiBold", "qt", "ra")
L([(1020, 380), (1020, 420)], "qt", 4)
T(1012, 394, "QT-to-socket cable · 150 mm", 9.5, "SemiBold", "qt", "ra")
T(712, 400 - 52 + 10, "", 9)
for x, n, c in [(720, "GND", "blk"), (760, "3V3", "red"), (800, "SDA", "blu"), (840, "SCL", "yel")]:
    dot(x, 505, c, 4)
    T(x, 512, n, 8.5, "SemiBold", c, "ma")
T(870, 512, "sockets onto the BME280 pins", 9, c="mut")
# INT1 -> pin 5 (route over the top of the Feather)
p5 = pin["L5"]
L([(700, 355), (670, 355), (670, 148), (400, 148), (400, p5[1]), p5], "grn", 2.4)
dot(700, 355, "grn", 4)
T(710, 355, "INT1", 9.5, "SemiBold", "grn", "lm")
T(405, 143, "INT1 → pin 5 (one soldered wire; wakes the Feather on movement)", 10, "SemiBold", "grn", "ld")

# optocoupler + camera socket on the left
part(150, 270, 345, 450, "PC817 4-ch optocoupler", "inputs from Feather · isolates camera")
for i, (n, c) in enumerate([("IN1", "pur"), ("IN2", "org"), ("IN3", "blu"), ("IN4", "yel")]):
    y = 320 + i * 24
    dot(345, y, c, 4)
    T(337, y, n, 9.5, "SemiBold", a="rm")
    pp = pin["L" + ["9", "10", "11", "12"][i]]
    L([(345, y), (380 + i * 8, y), (380 + i * 8, pp[1]), pp], c, 2.2)
dot(345, 420, "blk", 4)
T(337, 420, "G", 9.5, "SemiBold", a="rm")
GY = 640
L([(345, 420), (372, 420), (372, GY), (640, GY), (640, GND[1]), GND], "blk", 2.2)
T(605, GY + 6, "GND", 9.5, "SemiBold", "blk")
for i in range(4):
    dot(150, 320 + i * 24, "mut", 3.5)
T(158, 410, "outputs", 9, c="mut")
part(20, 300, 125, 400, "Camera", "socket")
T(30, 345, "(cable-end", 9, c="mut")
T(30, 358, " wall)", 9, c="mut")
for i in range(4):
    L([(150, 320 + i * 24), (125, 320 + i * 24 if i < 3 else 385)], "mut", 1.6)
T(20, 412, "Which output goes to which", 9, c="mut")
T(20, 424, "socket pin: per camera cable", 9, c="mut")

# switch EN-GND
part(150, 520, 345, 600, "Rocker switch", "side wall · OFF pulls EN to GND")
pe = pin["LEN"]
L([(345, 545), (395, 545), (395, pe[1]), pe], "wht", 2.2)
T(352, 539, "EN", 9.5, "SemiBold", "wht", "ld")
L([(345, 580), (372, 580), (372, GY)], "blk", 2.2)
dot(372, GY, "blk", 4)

# battery
part(150, 660, 345, 720, "LiPo 2000 mAh", "LP803860 · 3.7 V · JST-PH plug")
L([(345, 675), (458, 675), (458, JY + 10)], "red", 2.4)
L([(345, 690), (472, 690), (472, JY + 10)], "blk", 2.4)
T(700, 655, "Battery % from the Feather's MAX17048 (I2C 0x36)", 10, c="mut")
T(700, 671, "OFF still charges over USB-C", 10, c="mut")
T(700, 703, "USB-C: charge, firmware, pairing with the rig", 10, c="mut")
T(700, 687, "Free pins: 6, 13 (red LED), A0–A5, TX/RX, SPI", 10, c="mut")

# --- 2. housing by level ------------------------------------------------------------
Y2 = 760
section(Y2, "2", "Where everything sits (top view, three levels)",
        "Case inside ~80 × 76 mm. Left edge = cable end (USB-C, camera socket, louvres). Bottom edge = switch wall.")
SC = 3.6
VW, VH = 80 * SC, 76 * SC


def view(ox, oy, name):
    R(ox - 6, oy - 6, ox + VW + 6, oy + VH + 6, fill=(232, 234, 236), out="ink", r=10, wd=2)
    R(ox, oy, ox + VW, oy + VH, fill=(246, 247, 248), out=None, r=6)
    T(ox, oy - 26, name, 12, "Bold")
    # wall features
    R(ox - 9, oy + 47 * SC, ox - 3, oy + 63 * SC, fill="ink", out=None, r=2)          # usb-c
    R(ox - 9, oy + 14 * SC, ox - 3, oy + 26 * SC, fill="mut", out=None, r=2)          # camera socket
    for k in range(4):
        R(ox - 9, oy + (30 + k * 3) * SC, ox - 3, oy + (31.5 + k * 3) * SC, fill="mut", out=None, r=1)
    R(ox + 34 * SC, oy + VH + 2, ox + 48 * SC, oy + VH + 9, fill="ink", out=None, r=2)  # rocker


def box(ox, oy, x0, y0, x1, y1, fill, label, sub=None, new=False, tc="ink"):
    R(ox + x0 * SC, oy + y0 * SC, ox + x1 * SC, oy + y1 * SC, fill=fill, out="new" if new else "ink",
      wd=2 if new else 1, r=4)
    cx, cy = ox + (x0 + x1) / 2 * SC, oy + (y0 + y1) / 2 * SC
    T(cx, cy - (6 if sub else 0), label, 9.5, "Bold", tc, "mm")
    if sub:
        T(cx, cy + 8, sub, 8, c=tc if tc != "ink" else "mut", a="mm")


ox1, ox2, ox3 = 40, 40 + VW + 60, 40 + 2 * (VW + 60)
oy = Y2 + 70
view(ox1, oy, "Level 1 · floor")
box(ox1, oy, 10, 3, 70, 41, (222, 226, 230), "LiPo 2000 mAh", "in its fences")
box(ox1, oy, 3, 44, 54, 67, (60, 66, 76), "Feather", "USB-C at the wall", tc=(240, 240, 240))
R(ox1 + 44 * SC, oy + 46 * SC, ox1 + 50 * SC, oy + 50 * SC, fill=(235, 235, 230), out=None, r=1)
T(ox1 + 47 * SC, oy + 51 * SC, "QT", 7.5, "Bold", (240, 240, 240), "ma")
R(ox1 + 58 * SC, oy + 50 * SC, ox1 + 76 * SC, oy + 72 * SC, fill=None, out="amb", r=4, wd=1.5)
T(ox1 + 67 * SC, oy + 61 * SC, "deck", 8, "Bold", "amb", "mm")
T(ox1 + 67 * SC, oy + 67 * SC, "opening", 8, "Bold", "amb", "mm")

view(ox2, oy, "Level 2 · deck")
box(ox2, oy, 25, 10, 73, 48, (215, 228, 250), "Optocoupler", "blue = terminal block")
R(ox2 + 65 * SC, oy + 11 * SC, ox2 + 72.5 * SC, oy + 47 * SC, fill=(60, 110, 210), out=None, r=2)
box(ox2, oy, 4, 28, 18, 41, (230, 215, 245), "BME", "louvres")
box(ox2, oy, 28, 50, 54, 68, (220, 240, 225), "LIS3DH", "old GPS spot", new=True)
R(ox2 + 58 * SC, oy + 50 * SC, ox2 + 76 * SC, oy + 72 * SC, fill=None, out="amb", r=4, wd=1.5)
T(ox2 + 67 * SC, oy + 61 * SC, "cables", 8, "Bold", "amb", "mm")
T(ox2 + 67 * SC, oy + 67 * SC, "up/down", 8, "Bold", "amb", "mm")
for k in range(4):  # nylon standoffs for GPS
    sx, sy = [(23, 9), (61, 9), (23, 47), (61, 47)][k]
    dot(ox2 + sx * SC, oy + sy * SC, "new", 4)
T(ox2, oy + VH + 16, "Green dots: 4 nylon standoffs for the GPS board", 9.5, c="new")

view(ox3, oy, "Level 3 · top (under the lid)")
dashed(ox3 + 25 * SC, oy + 10 * SC, ox3 + 73 * SC, oy + 10 * SC)
dashed(ox3 + 73 * SC, oy + 10 * SC, ox3 + 73 * SC, oy + 48 * SC)
dashed(ox3 + 25 * SC, oy + 48 * SC, ox3 + 73 * SC, oy + 48 * SC)
box(ox3, oy, 21, 7, 63, 49, (215, 240, 222), "", None, new=True)
T(ox3 + 42 * SC, oy + 10 * SC, "SAM-M10Q GPS", 9.5, "Bold", a="ma")
T(ox3 + 42 * SC, oy + 15 * SC, "41 × 41 · antenna UP", 8, c="mut", a="ma")
R(ox3 + 35 * SC, oy + 23 * SC, ox3 + 49 * SC, oy + 37 * SC, fill=(200, 190, 160), out="ink", r=2)
T(ox3 + 42 * SC, oy + 40 * SC, "chip antenna", 8, c="mut", a="ma")
T(ox3 + 66 * SC, oy + 55 * SC, "optocoupler", 8, c="mut", a="ma")
T(ox3 + 66 * SC, oy + 63 * SC, "below (dashed)", 8, c="mut", a="ma")
T(ox3, oy + VH + 16, "No metal or wires above the antenna", 9.5, c="new")

# --- 3. side section + cable plan --------------------------------------------------
Y3 = oy + VH + 60
section(Y3, "3", "Side view and cable plan", "Heights are estimates until the parts are measured.")
sx0, sy0, SZ = 50, Y3 + 200, 3.6
R(sx0 - 6, sy0 - 34 * SZ, sx0 + 80 * SZ + 6, sy0 + 4, fill=None, out="ink", r=8, wd=2)
def blk(x0, x1, z0, z1, c):
    R(sx0 + x0 * SZ, sy0 - z1 * SZ, sx0 + x1 * SZ, sy0 - z0 * SZ, fill=c, out="ink", r=1.5, wd=0.8)
blk(1, 79, 0, 2.5, (210, 212, 215))
blk(10, 70, 2.5, 10.5, (222, 226, 230))
blk(3, 9, 6.4, 8, (60, 66, 76))
blk(1, 79, 12.5, 14, (190, 194, 200))
blk(25, 64, 14, 19, (215, 228, 250))
blk(65, 73, 14, 25.5, (60, 110, 210))
blk(4, 18, 14, 16, (230, 215, 245))
for x in (23, 61):
    blk(x - 1, x + 1, 14, 21, (30, 150, 70))
blk(21, 63, 21, 22.6, (215, 240, 222))
blk(35, 49, 22.6, 28.9, (200, 190, 160))
blk(1, 79, 30, 32, (230, 232, 234))
for z, lab in [(31, "lid (window over LED)"), (25.7, "GPS module + antenna"),
               (21.8, "GPS board on standoffs"), (16.5, "opto · terminal block · BME"),
               (13.2, "deck plate"), (6.5, "battery · Feather"), (1.2, "floor · Arca rail")]:
    T(sx0 + 80 * SZ + 16, sy0 - z * SZ, lab, 9.5, a="lm")
T(sx0, sy0 + 14, "Estimate: case about 8 mm taller. GPS sits beside the terminal block, not on it.",
  10, "SemiBold", "amb")

px = 580
rules = [
    ("I2C is one chain:", "Feather QT → GPS → LIS3DH → BME280. All plug-in, no soldering."),
    ("QT cable A", "runs up through the deck opening at the Feather's QT port end."),
    ("Soldered wires", "(9): INT1, IN1–IN4, opto G, EN, switch GND (shared GND point)."),
    ("Bundle", "IN1–IN4 + G as one twisted group along the deck edge; tie to deck holes."),
    ("Keep clear", "of the GPS antenna: no cables over level 3; loops stay below the GPS board."),
    ("Service loop", "~20 mm slack on the camera socket and switch wires so the lid lifts."),
    ("Battery lead", "stays on level 1; never crosses the Feather's USB-C opening."),
    ("Wire", "28 AWG silicone, colour as in section 1. Solder to pads, no headers (saves height)."),
]
for i, (a, b) in enumerate(rules):
    y = Y3 + 50 + i * 30
    dot(px, y + 6, "amb", 3.5)
    T(px + 12, y, a, 10.5, "Bold")
    T(px + 12 + d.textlength(a + " ", font=f(10.5, "Bold")) / S, y, b, 10.5)
    if d.textlength(a + " " + b, font=f(10.5)) / S > 480:
        pass

# parts to buy
yb = Y3 + 300
T(px, yb, "To buy", 12, "Bold")
buy = ["SparkFun SAM-M10Q GPS breakout (GPS-21834)", "Adafruit LIS3DH STEMMA QT (2809)",
       "STEMMA QT cable 100 mm + 50 mm", "STEMMA QT to female-socket cable, 150 mm",
       "4 × M2.5 nylon standoffs, ~7 mm, + screws"]
for i, b in enumerate(buy):
    T(px + 12, yb + 22 + i * 18, "· " + b, 10.5)

out = img.resize((W * 2 // 2 * 2 // 1, H * 2 // 2 * 2 // 1), Image.LANCZOS) if False else img
out.save(OUT)
print(OUT, out.size)
