#!/usr/bin/env python3
"""Screen mockups, v2: refined visual design for the 480x320 status screen.

Design aid only (not the app). Draws at 2x and downsamples for smooth edges,
the same technique the real app will use. Output: design/mockups/png-v2/.

    python3 design/mockups/make_mockups_v2.py

Needs fonts-inter and fonts-material-design-icons-iconfont.
"""

import os
import random

from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H, S = 480, 320, 2          # screen size, supersampling factor
TOP, NAV = 36, 64              # top bar, bottom nav heights
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "png-v2")

INTER = "/usr/share/fonts/opentype/inter/Inter-{}.otf"
ICONS = "/usr/share/fonts/truetype/material-design-icons-iconfont/MaterialIcons-Regular.ttf"

I = {  # Material Icons code points
    "history": 0xE889, "flight": 0xE539, "power": 0xE8AC, "check": 0xE86C,
    "error": 0xE000, "warning": 0xE002, "card": 0xE623, "vault": 0xE1DB,
    "sync": 0xE627, "eject": 0xE8FB, "person": 0xE7FD, "shield": 0xE8E8,
    "replay": 0xE042, "help": 0xE887, "schedule": 0xE8B5, "camera": 0xE412,
}

P = {  # palette
    "bg": (12, 15, 20), "surface": (24, 29, 37), "surface2": (34, 41, 52),
    "line": (52, 61, 75), "text": (240, 244, 248), "muted": (139, 150, 168),
    "blue": (59, 130, 246), "blue_bg": (14, 34, 66),
    "amber": (245, 158, 11), "amber_bg": (66, 44, 6),
    "green": (34, 197, 94), "green_bg": (8, 74, 40),
    "red": (239, 68, 68), "red_bg": (96, 16, 20),
    "dark": (12, 15, 20),
}


def s(v):
    return int(round(v * S))


def F(size, weight="Medium"):
    return ImageFont.truetype(INTER.format(weight), s(size))


def IC(size):
    return ImageFont.truetype(ICONS, s(size))


class Canvas:
    def __init__(self, bg="bg"):
        self.img = Image.new("RGB", (s(W), s(H)), P[bg])
        self.d = ImageDraw.Draw(self.img)

    # geometry in 1x units
    def rect(self, x0, y0, x1, y1, fill, r=0, outline=None, width=1):
        self.d.rounded_rectangle([s(x0), s(y0), s(x1), s(y1)], radius=s(r),
                                 fill=P.get(fill, fill) if isinstance(fill, str) else fill,
                                 outline=P.get(outline, outline) if isinstance(outline, str) else outline,
                                 width=s(width))

    def text(self, x, y, t, size, weight="Medium", fill="text", anchor="la"):
        self.d.text((s(x), s(y)), t, font=F(size, weight),
                    fill=P.get(fill, fill) if isinstance(fill, str) else fill, anchor=anchor)

    def icon(self, x, y, name, size, fill="text", anchor="la"):
        self.d.text((s(x), s(y)), chr(I[name]), font=IC(size),
                    fill=P.get(fill, fill) if isinstance(fill, str) else fill, anchor=anchor)

    def width(self, t, size, weight="Medium"):
        return self.d.textlength(t, font=F(size, weight)) / S

    def paste(self, im, x, y, r=6):
        im = im.resize((s(im.width), s(im.height)), Image.LANCZOS)
        mask = Image.new("L", im.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, im.width - 1, im.height - 1], radius=s(r), fill=255)
        self.img.paste(im, (s(x), s(y)), mask)

    def final(self):
        return self.img.resize((W, H), Image.LANCZOS)


def photo(seed, w, h):
    """Photo-like placeholder: soft sky, grass, a blurred subject."""
    rnd = random.Random(seed)
    img = Image.new("RGB", (w * 2, h * 2))
    d = ImageDraw.Draw(img)
    top = (rnd.randint(150, 200), rnd.randint(170, 205), rnd.randint(190, 225))
    mid = (rnd.randint(185, 215), rnd.randint(160, 185), rnd.randint(110, 140))
    grass = (rnd.randint(95, 125), rnd.randint(105, 130), rnd.randint(50, 75))
    hz = int(h * 2 * rnd.uniform(0.5, 0.62))
    for y in range(h * 2):
        if y < hz:
            t = y / hz
            c = tuple(int(top[i] * (1 - t) + mid[i] * t) for i in range(3))
        else:
            t = (y - hz) / (h * 2 - hz)
            c = tuple(int(grass[i] * (1 - 0.35 * t)) for i in range(3))
        d.line([(0, y), (w * 2, y)], fill=c)
    for _ in range(3):  # tree line
        x = rnd.randint(0, w * 2)
        d.ellipse([x - 40, hz - 30, x + 40, hz + 10], fill=(60, 80, 45))
    bx, bw = rnd.randint(w // 2, w), rnd.randint(w // 2, w)
    by, bh = hz - rnd.randint(h // 3, h // 2), rnd.randint(h // 3, h // 2)
    d.ellipse([bx, by, bx + bw, by + bh], fill=(205, 120, 45))
    for k in range(5):
        sx = bx + bw * (k + 1) // 7
        d.line([(sx, by + 6), (sx - 6, by + bh - 6)], fill=(35, 28, 22), width=6)
    img = img.filter(ImageFilter.GaussianBlur(1.6))
    return img.resize((w, h), Image.LANCZOS)


# --- chrome --------------------------------------------------------------------

def top_bar(c, vault="412 GB", level="green", flight=False, alerts=0, zone="IST", time="14:32"):
    c.rect(0, 0, W, TOP, "bg")
    # vault chip
    c.rect(8, 6, 136, 30, "surface", r=12)
    c.icon(16, 9, "vault", 18, fill=level if level != "none" else "muted")
    c.text(40, 11, vault, 13, "SemiBold", fill="text" if level != "none" else "muted")
    c.text(40 + c.width(vault, 13, "SemiBold") + 5, 12, "free" if level != "none" else "", 12, fill="muted")
    x = W - 10
    # time and zone
    c.text(x, 11, time, 14, "SemiBold", anchor="ra")
    x -= c.width(time, 14, "SemiBold") + 6
    c.text(x, 12, zone, 12, fill="muted", anchor="ra")
    x -= c.width(zone, 12) + 14
    if flight:
        c.icon(x, 8, "flight", 20, fill="amber", anchor="ra")
        x -= 30
    if alerts:
        w = 46
        c.rect(x - w, 7, x, 29, "amber_bg", r=11)
        c.icon(x - w + 6, 9, "warning", 16, fill="amber")
        c.text(x - 10, 11, str(alerts), 13, "Bold", fill="amber", anchor="ra")


NAV_ITEMS = [("history", "History"), ("replay", "Re-verify"), ("flight", "Flight"), ("power", "Shut down")]


def nav(c, armed=None, disabled=(), flight_on=False):
    y0 = H - NAV
    c.rect(0, y0, W, H, "bg")
    n = len(NAV_ITEMS)
    gap, pad = 8, 8
    bw = (W - pad * 2 - gap * (n - 1)) / n
    for i, (ic, label) in enumerate(NAV_ITEMS):
        x0 = pad + i * (bw + gap)
        x1 = x0 + bw
        armed_here = label == armed
        on = label == "Flight" and flight_on
        fill = "amber" if armed_here else ("amber_bg" if on else "surface")
        c.rect(x0, y0 + 6, x1, H - 8, fill, r=14)
        col = "dark" if armed_here else ("muted" if label in disabled else ("amber" if on else "text"))
        cx = (x0 + x1) / 2
        c.icon(cx, y0 + 12, ic, 22, fill=col, anchor="ma")
        c.text(cx, y0 + 37, "Tap again" if armed_here else label, 11, "SemiBold", fill=col, anchor="ma")


def progress(c, x0, y, x1, pct, colour="blue", h=12):
    c.rect(x0, y, x1, y + h, "surface2", r=h / 2)
    if pct > 0:
        c.rect(x0, y, x0 + max(h, (x1 - x0) * pct / 100), y + h, colour, r=h / 2)


def hero(c, colour_bg, y0=TOP, y1=H - NAV):
    c.rect(0, y0, W, y1, colour_bg)


# --- states --------------------------------------------------------------------

def ready():
    c = Canvas()
    top_bar(c)
    c.rect(12, TOP + 6, W - 12, H - NAV - 4, "surface", r=18)
    c.icon(W / 2, 62, "card", 44, fill="muted", anchor="ma")
    c.text(W / 2, 116, "Insert a card", 26, "Bold", anchor="ma")
    c.text(W / 2, 150, "Ready to back up", 14, fill="muted", anchor="ma")
    # stat row
    stats = [("3", "cards today"), ("1,284", "files"), ("342 GB", "verified")]
    cw = (W - 48) / 3
    for i, (v, k) in enumerate(stats):
        cx = 24 + cw * i + cw / 2
        c.text(cx, 186, v, 17, "Bold", anchor="ma")
        c.text(cx, 208, k, 11, fill="muted", anchor="ma")
    nav(c, disabled=("Re-verify",))
    return c.final()


def question():
    c = Canvas()
    top_bar(c, vault="No vault", level="none")
    c.text(20, 48, "NEW DISK", 11, "Bold", fill="muted")
    c.text(20, 64, "Samsung 1 TB", 22, "Bold")
    c.text(20 + c.width("Samsung 1 TB", 22, "Bold") + 10, 71, "“Untitled”", 14, fill="muted")
    c.rect(16, 98, W - 16, 126, "amber_bg", r=10)
    c.icon(26, 102, "warning", 18, fill="amber")
    c.text(50, 105, "Has 64 GB of camera files. Looks like a camera card.", 12.5, "SemiBold", fill="amber")
    # answers
    c.rect(16, 138, W / 2 - 6, H - NAV - 8, "blue", r=16)
    c.icon(36, 150, "card", 26, fill="text")
    c.text(36, 186, "Camera card", 17, "Bold")
    c.text(36, 208, "Back it up · tap", 11.5, fill=(220, 232, 255))
    c.rect(W / 2 + 6, 138, W - 16, H - NAV - 8, "surface", r=16, outline="line")
    c.icon(W / 2 + 26, 150, "vault", 26, fill="text")
    c.text(W / 2 + 26, 186, "Vault", 17, "Bold")
    c.text(W / 2 + 26, 208, "Writes to it · double-tap", 11.5, fill="muted")
    nav(c, disabled=("Re-verify",))
    return c.final()


def copying():
    c = Canvas()
    top_bar(c)
    c.icon(16, 46, "card", 18, fill="blue")
    c.text(40, 48, "NIKON Z 8", 13, "SemiBold")
    c.text(40 + c.width("NIKON Z 8", 13, "SemiBold") + 8, 49, "1A2B-3C4D", 12, fill="muted")
    c.rect(W - 98, 44, W - 14, 66, "amber_bg", r=11)
    c.text(W - 56, 48, "+1 waiting", 11.5, "SemiBold", fill="amber", anchor="ma")
    c.text(16, 74, "Copying", 15, "SemiBold", fill="blue")
    c.text(16, 92, "63", 44, "Bold")
    c.text(16 + c.width("63", 44, "Bold") + 2, 104, "%", 22, "Bold", fill="muted")
    c.text(W - 16, 100, "38.2 / 60.4 GB", 15, "SemiBold", anchor="ra")
    c.text(W - 16, 122, "362 MB/s · 1 min left", 12, fill="muted", anchor="ra")
    progress(c, 16, 146, W - 16, 63)
    # owner strip
    y = 172
    c.rect(12, y, W - 12, H - NAV - 4, "surface", r=14)
    c.text(24, y + 9, "Whose photos?", 12, "SemiBold", fill="muted")
    for i in range(3):
        c.paste(photo(10 + i, 44, 30), 24 + i * 50, y + 28, r=6)
    for i, name in enumerate(["Akilan", "Son"]):
        x0 = 186 + i * 140
        c.rect(x0, y + 8, x0 + 130, H - NAV - 12, "surface2", r=12, outline="line")
        c.icon(x0 + 14, y + 22, "person", 20, fill="text")
        c.text(x0 + 40, y + 24, name, 15, "SemiBold")
    nav(c, disabled=("Re-verify",))
    return c.final()


def card_done():
    c = Canvas()
    top_bar(c, vault="352 GB")
    hero(c, "amber_bg")
    c.icon(W / 2, 48, "eject", 40, fill="amber", anchor="ma")
    c.text(W / 2, 98, "Card done", 30, "Bold", fill="amber", anchor="ma")
    c.text(W / 2, 136, "You can remove the card", 16, "SemiBold", anchor="ma")
    progress(c, 60, 172, W - 60, 92, colour="amber", h=10)
    c.text(W / 2, 192, "Proving the last copies · don't format yet", 12, fill=(235, 210, 160), anchor="ma")
    nav(c, disabled=("Re-verify",))
    return c.final()


def verified():
    c = Canvas()
    top_bar(c, vault="352 GB")
    hero(c, "green_bg")
    c.icon(16, 46, "check", 30, fill="green")
    c.text(54, 46, "Verified", 26, "Bold")
    c.text(16, 84, "SAFE TO FORMAT", 15, "Bold", fill="green")
    rows = [("Card", "412 files · 60.4 GB"), ("Vault", "412 verified · 60.4 GB"),
            ("Shots", "06:12 – 11:48"), ("Owner", "Akilan")]
    for i, (k, v) in enumerate(rows):
        y = 114 + i * 22
        c.text(16, y, k, 12, fill=(150, 210, 170))
        c.text(66, y, v, 13, "SemiBold")
    tw, th = 98, 66
    for i in range(4):
        x = W - 16 - 2 * tw - 6 + (i % 2) * (tw + 6)
        y = 46 + (i // 2) * (th + 6)
        c.paste(photo(40 + i, tw, th), x, y, r=8)
    c.text(W - 16, 192, "0 errors · from the vault copy", 11, fill=(150, 210, 170), anchor="ra")
    nav(c)
    return c.final()


def failed():
    c = Canvas()
    top_bar(c, vault="352 GB", alerts=1)
    hero(c, "red_bg")
    c.icon(16, 46, "error", 30, fill="red")
    c.text(54, 46, "Failed", 26, "Bold")
    c.text(16, 84, "DO NOT FORMAT", 15, "Bold", fill="red")
    c.text(16, 110, "2 files couldn't be verified · card read errors", 12.5, fill=(255, 205, 205))
    for i, f in enumerate(["DSC_4471.NEF", "DSC_4472.NEF"]):
        y = 134 + i * 26
        c.rect(16, y, W - 16, y + 22, (120, 26, 30), r=8)
        c.text(26, y + 4, "DCIM/100NCZ_8/", 12, fill=(255, 190, 190))
        c.text(26 + c.width("DCIM/100NCZ_8/", 12), y + 4, f, 12, "Bold")
    c.text(16, 192, "410 others verified · re-insert the card to retry", 11.5, fill=(255, 205, 205))
    nav(c)
    return c.final()


def vault_full():
    c = Canvas()
    top_bar(c, vault="40 GB", level="red", alerts=1)
    hero(c, "red_bg")
    c.icon(16, 46, "vault", 30, fill="red")
    c.text(54, 46, "Vault full", 26, "Bold")
    c.text(16, 86, "Card needs 84 GB · vault has 40 GB", 15, "SemiBold")
    c.text(16, 110, "10 GB reserve kept free", 12, fill=(255, 205, 205))
    c.rect(16, 140, W - 16, 196, (120, 26, 30), r=12)
    c.text(28, 150, "Nothing was written. The card is untouched.", 12.5, "SemiBold")
    c.text(28, 172, "Swap in an empty vault to continue.", 12.5, fill=(255, 205, 205))
    nav(c, disabled=("Re-verify",))
    return c.final()


def alerts_flight():
    c = Canvas()
    top_bar(c, vault="352 GB", flight=True, alerts=2)
    c.rect(12, TOP + 6, W - 12, 112, "surface", r=16)
    c.icon(28, 54, "card", 30, fill="muted")
    c.text(68, 52, "Insert a card", 20, "Bold")
    c.text(68, 80, "Ready to back up", 12, fill="muted")
    for i, (t, sub) in enumerate([("Shot checks stopped", "exiftool crashed · 214 photos not checked"),
                                  ("Vault unplugged without shutdown", "Checked on attach · all OK")]):
        y = 122 + i * 44
        c.rect(12, y, W - 12, y + 38, "amber_bg", r=12)
        c.icon(24, y + 9, "warning", 20, fill="amber")
        c.text(54, y + 5, t, 12.5, "SemiBold", fill="amber")
        c.text(54, y + 21, sub, 11, fill=(235, 210, 160))
    nav(c, disabled=("Re-verify",), flight_on=True)
    return c.final()


def shutdown_armed():
    c = Canvas()
    top_bar(c, vault="352 GB", flight=True)
    hero(c, "green_bg")
    c.icon(16, 46, "check", 30, fill="green")
    c.text(54, 46, "Verified", 26, "Bold")
    c.text(16, 84, "SAFE TO FORMAT", 15, "Bold", fill="green")
    c.text(16, 120, "Shut down?", 18, "Bold")
    c.text(16, 146, "Tap Shut down again within 3 s.", 13, fill=(150, 210, 170))
    c.text(16, 166, "Unplug when the screen goes dark.", 13, fill=(150, 210, 170))
    nav(c, armed="Shut down", flight_on=True)
    return c.final()


STATES = [
    ("01-ready", ready), ("03-question", question), ("04-copying", copying),
    ("05-card-done", card_done), ("07-verified", verified), ("08-failed", failed),
    ("09-vault-full", vault_full), ("10-shutdown-armed", shutdown_armed),
    ("11-alerts", alerts_flight),
]


def main():
    os.makedirs(OUT, exist_ok=True)
    imgs = []
    for name, fn in STATES:
        img = fn()
        img.save(os.path.join(OUT, f"{name}.png"))
        img.resize((W * 2, H * 2), Image.LANCZOS).save(os.path.join(OUT, f"{name}@2x.png"))
        imgs.append((name, img))
    cols, pad, label = 3, 18, 26
    rows = (len(imgs) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * (W + pad) + pad, rows * (H + pad + label) + pad), (228, 231, 236))
    d = ImageDraw.Draw(sheet)
    lf = ImageFont.truetype(INTER.format("SemiBold"), 15)
    for i, (name, img) in enumerate(imgs):
        x = pad + (i % cols) * (W + pad)
        y = pad + (i // cols) * (H + pad + label)
        d.text((x, y), name, font=lf, fill=(40, 44, 52))
        sheet.paste(img, (x, y + label))
    sheet.save(os.path.join(OUT, "contact-sheet.png"))
    print(f"wrote {len(imgs)} states to {OUT}")


if __name__ == "__main__":
    main()
