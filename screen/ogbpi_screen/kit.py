"""Widget kit: the only way the shell and apps draw (docs/DECISIONS.md §12).

Everything is drawn at 2x on a 480x320 canvas and scaled down, so edges are smooth
on the small screen; HDMI and the mirror get the same image enlarged. Widgets
that can be tapped register a tap region with an action, so a touch, a mirror tap
and a test all go through the same code.

Design follows design/mockups/make_mockups_v4.py (approved v4 mockups).
"""

import functools
import os
import random

from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H, S = 480, 320, 2
TOP = 36
SPLIT = 298
RX0, RX1 = SPLIT + 6, W - 8
NAV_Y0 = 212
CX = (RX0 + RX1) / 2

FONTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")

I = {  # Material Icons code points
    "history": 0xE889, "flight": 0xE539, "power": 0xE8AC, "check": 0xE86C,
    "error": 0xE000, "warning": 0xE002, "card": 0xE623, "vault": 0xE1DB,
    "sync": 0xE627, "eject": 0xE8FB, "person": 0xE7FD, "shield": 0xE8E8,
    "replay": 0xE042, "help": 0xE887, "schedule": 0xE8B5, "camera": 0xE412,
    "home": 0xE88A, "photos": 0xE413, "menu": 0xE5D2, "lock": 0xE897,
    "thermo": 0xE1FF, "settings": 0xE8B8, "bell": 0xE7F4, "back": 0xE5CB,
    "next": 0xE5CC, "place": 0xE55F, "bt": 0xE1A7, "info": 0xE88E,
    "up": 0xE5CE, "down": 0xE5CF, "star": 0xE838, "folder": 0xE2C7,
    "memory": 0xE322, "bolt": 0xEA0B, "usb": 0xE1E0, "tune": 0xE429,
    "image": 0xE3F4, "close": 0xE5CD,
}

P = {  # palette
    # Made for daylight: black background, pure white text, saturated colours.
    "bg": (0, 0, 0), "surface": (26, 30, 38), "surface2": (52, 58, 70),
    "line": (100, 110, 126), "text": (255, 255, 255), "muted": (196, 205, 218),
    "blue": (90, 165, 255), "blue_bg": (18, 62, 140),
    # Anything you can tap: vivid blue with a bright edge. Nothing else uses these.
    "btn": (0, 96, 230), "btn_line": (150, 200, 255),
    # Where you are / what's chosen: white, dark text.
    "sel": (255, 255, 255), "sel_muted": (60, 70, 85),
    "amber": (255, 180, 0), "amber_bg": (120, 76, 0),
    "green": (40, 230, 110), "green_bg": (0, 120, 56),
    "red": (255, 72, 72), "red_bg": (150, 20, 26),
    "dark": (0, 0, 0),
    # tinted panes and muted text on coloured screens
    "green_pane": (0, 130, 64), "green_soft": (200, 245, 215),
    "amber_pane": (130, 86, 0), "amber_soft": (255, 232, 180),
    "red_pane": (160, 24, 30), "red_soft": (255, 220, 220), "red_row": (190, 40, 46),
}


def s(v):
    return int(round(v * S))


def col(c):
    return P.get(c, c) if isinstance(c, str) else c


@functools.lru_cache(maxsize=64)
def font(size, weight="Medium"):
    return ImageFont.truetype(os.path.join(FONTS, f"Inter-{weight}.otf"), s(size))


@functools.lru_cache(maxsize=32)
def icon_font(size):
    return ImageFont.truetype(os.path.join(FONTS, "MaterialIcons-Regular.ttf"), s(size))


class Canvas:
    """A screen being drawn. `taps` holds (x0, y0, x1, y1, action) in screen pixels."""

    def __init__(self, bg="bg"):
        self.img = Image.new("RGB", (s(W), s(H)), col(bg))
        self.d = ImageDraw.Draw(self.img)
        self.taps = []

    def rect(self, x0, y0, x1, y1, fill, r=0, outline=None, width=1):
        self.d.rounded_rectangle([s(x0), s(y0), s(x1), s(y1)], radius=s(r),
                                 fill=col(fill) if fill else None,
                                 outline=col(outline) if outline else None, width=s(width))

    def shade(self, x0, y0, x1, y1, alpha=150):
        """Darken a box (e.g. a rejected photo)."""
        box = (s(x0), s(y0), s(x1), s(y1))
        part = self.img.crop(box)
        dark = Image.new(part.mode, part.size, (0, 0, 0))
        self.img.paste(Image.blend(part, dark, alpha / 255), box[:2])

    def text(self, x, y, t, size, weight="Medium", fill="text", anchor="la", max_w=None):
        t = str(t)
        if max_w:
            t = self.fit(t, size, weight, max_w)
        self.d.text((s(x), s(y)), t, font=font(size, weight), fill=col(fill), anchor=anchor)

    def fit(self, t, size, weight, max_w):
        if self.width(t, size, weight) <= max_w:
            return t
        while t and self.width(t + "…", size, weight) > max_w:
            t = t[:-1]
        return t + "…"

    def icon(self, x, y, name, size, fill="text", anchor="la"):
        self.d.text((s(x), s(y)), chr(I[name]), font=icon_font(size), fill=col(fill), anchor=anchor)

    def width(self, t, size, weight="Medium"):
        return self.d.textlength(str(t), font=font(size, weight)) / S

    def paste(self, im, x, y, w=None, h=None, r=6):
        """Paste a picture (any size) into the box x, y, w, h, cropped to fill."""
        w = w or im.width
        h = h or im.height
        tw, th = s(w), s(h)
        scale = max(tw / im.width, th / im.height)
        im = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.Resampling.BILINEAR)
        left, top = (im.width - tw) // 2, (im.height - th) // 2
        im = im.crop((left, top, left + tw, top + th))
        mask = Image.new("L", im.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, im.width - 1, im.height - 1], radius=s(r), fill=255)
        self.img.paste(im.convert("RGB"), (s(x), s(y)), mask)

    def tap(self, x0, y0, x1, y1, action):
        self.taps.append((x0, y0, x1, y1, action))

    def hit(self, x, y):
        """Action at screen point (x, y); the last drawn region wins."""
        for x0, y0, x1, y1, a in reversed(self.taps):
            if x0 <= x <= x1 and y0 <= y <= y1:
                return a
        return None

    def final(self):
        return self.img.resize((W, H), Image.Resampling.LANCZOS)


# --- shell chrome -----------------------------------------------------------------

def top_bar(c, vault="", level="green", flight=False, alerts=0, zone="", time="", temp=None,
            infield=None):
    """Vault chip, temperature chip (only when warm), alerts, In field, flight, zone and time.

    `infield` is None when the switch isn't offered (mirror off), else True/False."""
    c.rect(0, 0, W, TOP, "bg")
    c.rect(8, 6, 136, 30, "surface", r=12)
    c.icon(16, 9, "vault", 18, fill=level if level != "none" else "muted")
    c.text(40, 11, vault, 13, "SemiBold", fill="text" if level != "none" else "muted")
    if level != "none":
        c.text(40 + c.width(vault, 13, "SemiBold") + 5, 12, "free", 12, fill="muted")
    if temp:
        tcol, val = temp
        x = 146
        c.rect(x, 7, x + 62, 29, f"{tcol}_bg", r=11)
        c.icon(x + 4, 9, "thermo", 16, fill=tcol)
        c.text(x + 22, 11, val, 12.5, "Bold", fill=tcol)
        c.tap(x, 0, x + 62, TOP, ("open", "system"))
    x = W - 10
    c.text(x, 11, time, 14, "SemiBold", anchor="ra")
    x -= c.width(time, 14, "SemiBold") + 6
    c.text(x, 12, zone, 12, fill="muted", anchor="ra")
    x -= c.width(zone, 12) + 14
    # Flight chip: always shown when on; tapping it toggles (double-tap).
    fw = 34
    c.rect(x - fw, 7, x, 29, "amber_bg" if flight else "surface", r=11)
    c.icon(x - fw / 2, 9, "flight", 18, fill="amber" if flight else "muted", anchor="ma")
    c.tap(x - fw - 4, 0, x + 4, TOP, ("arm", "flight"))
    x -= fw + 8
    # In field switch: only while the mirror is on; double-tap toggles.
    if infield is not None:
        label = "In field" if infield else "Test bed"
        iw = c.width(label, 12, "Bold") + 16
        c.rect(x - iw, 7, x, 29, "surface" if infield else "amber_bg", r=11)
        c.text(x - iw / 2, 11, label, 12, "Bold", fill="text" if infield else "amber", anchor="ma")
        c.tap(x - iw - 4, 0, x + 4, TOP, ("arm", "infield"))
        x -= iw + 8
    if alerts:
        w = 46
        c.rect(x - w, 7, x, 29, "amber_bg", r=11)
        c.icon(x - w + 6, 9, "warning", 16, fill="amber")
        c.text(x - 10, 11, str(alerts), 13, "Bold", fill="amber", anchor="ra")
        c.tap(x - w, 0, x, TOP, ("open", "alerts"))


def panes(c, bg="bg", left="surface", right="surface"):
    c.rect(0, TOP, W, H, bg)
    c.rect(8, TOP + 4, SPLIT - 2, H - 8, left, r=16)
    c.rect(RX0, TOP + 4, RX1, H - 8, right, r=16)


NAV = [("home", "Home"), ("photos", "Photos"), ("menu", "Menu"), ("power", "Power")]


def nav(c, active="Home", locked=False, armed=None):
    """Nav 2x2. While the core works, Photos and Menu are locked."""
    gap = 6
    bw = (RX1 - RX0 - 12 - gap) / 2
    bh = (H - 14 - NAV_Y0 - gap) / 2
    for i, (ic, label) in enumerate(NAV):
        x0 = RX0 + 6 + (i % 2) * (bw + gap)
        y0 = NAV_Y0 + (i // 2) * (bh + gap)
        is_locked = locked and label in ("Photos", "Menu")
        here = (label == "Power" and armed == "power")
        cur = label == active and not locked
        fill = "amber" if here else ("sel" if cur else ("surface2" if is_locked else "btn"))
        c.rect(x0, y0, x0 + bw, y0 + bh, fill, r=12, outline="btn_line" if fill == "btn" else None)
        fc = "dark" if here or cur else ("muted" if is_locked else "text")
        cx = x0 + bw / 2
        c.icon(cx, y0 + 6, "lock" if is_locked else ic, 20, fill=fc, anchor="ma")
        c.text(cx, y0 + 29, "Tap again" if here else label, 10.5, "SemiBold", fill=fc, anchor="ma")
        if not is_locked:
            action = ("arm", "power") if label == "Power" else ("nav", label.lower())
            c.tap(x0, y0, x0 + bw, y0 + bh, action)


def title(c, kicker, big, sub=None, colr="text", kcol="muted"):
    c.text(20, 52, kicker, 11, "Bold", fill=kcol)
    c.text(20, 68, big, 20, "Bold", fill=colr, max_w=SPLIT - 34)
    if sub:
        c.text(20, 96, sub, 11, fill="muted", max_w=SPLIT - 34)


def button(c, y0, y1, ic, label, sub=None, fill="btn", fg="text", subcol="muted", action=None):
    if fill == "btn" and action is None:
        fill, fg = "surface2", "muted"  # not tappable: doesn't look like a button
    if fill in ("sel", "amber") and fg == "text":
        fg, subcol = "dark", "sel_muted"
    c.rect(RX0 + 6, y0, RX1 - 6, y1, fill, r=12, outline="btn_line" if fill == "btn" else None)
    c.icon(RX0 + 16, y0 + 9, ic, 18, fill=fg)
    c.text(RX0 + 40, y0 + 10, label, 12.5, "SemiBold", fill=fg, max_w=RX1 - RX0 - 52)
    if sub:
        c.text(RX0 + 16, y0 + 32, sub, 10, fill=subcol, max_w=RX1 - RX0 - 28)
    if action:
        c.tap(RX0 + 6, y0, RX1 - 6, y1, action)


def nav_row(c, y, ic, label, value, action, h=34, x0=16, x1=SPLIT - 10, value_col="muted"):
    """A row that opens something: icon, name, a live value, chevron. Blue like every tappable thing."""
    c.rect(x0, y, x1, y + h, "btn", r=10, outline="btn_line")
    c.icon(x0 + 10, y + (h - 18) / 2, ic if ic in I else "info", 18)
    c.text(x0 + 36, y + (h - 15) / 2, label, 12.5, "SemiBold", max_w=110)
    c.text(x1 - 26, y + (h - 13) / 2, value, 11, fill=value_col, anchor="ra", max_w=x1 - x0 - 160)
    c.icon(x1 - 22, y + (h - 18) / 2, "next", 18)
    c.tap(x0, y, x1, y + h, action)


def row_list(c, y, rows, x0=20, x1=SPLIT - 14, step=30, sel=None):
    """rows: (left, right, colour or None, action or None)."""
    for i, row in enumerate(rows):
        a, b, dot = row[:3]
        action = row[3] if len(row) > 3 else None
        yy = y + i * step
        fg, mut = "text", "muted"
        if i == sel:
            c.rect(14, yy - 5, SPLIT - 8, yy + step - 7, "sel", r=8)
            fg, mut = "dark", "sel_muted"
        elif action:  # tappable: blue, like every button
            c.rect(14, yy - 5, SPLIT - 8, yy + step - 7, "btn", r=8, outline="btn_line")
        if dot:
            c.rect(x0, yy + 3, x0 + 8, yy + 11, dot, r=4, outline="dark" if i == sel else None)
        lx = x0 + (14 if dot else 0)
        rw = c.width(b, 11)
        c.text(lx, yy, a, 12, "SemiBold", fill=fg, max_w=x1 - lx - rw - 8)
        c.text(x1, yy, b, 11, fill=mut, anchor="ra")
        if action:
            c.tap(14, yy - 5, SPLIT - 8, yy + step - 7, action)


def progress(c, x0, y, x1, pct, colour="blue", h=12):
    c.rect(x0, y, x1, y + h, "surface2", r=h / 2)
    if pct > 0:
        c.rect(x0, y, x0 + max(h, (x1 - x0) * min(pct, 100) / 100), y + h, colour, r=h / 2)


def bar_row(c, y, label, pct, detail, colour="blue", x0=20, x1=SPLIT - 14, muted="muted", value=None):
    c.text(x0, y, label, 12, "SemiBold")
    c.text(x1, y, value if value is not None else f"{int(pct)}%", 12, "Bold", anchor="ra")
    progress(c, x0, y + 18, x1, pct, colour=colour, h=10)
    c.text(x0, y + 33, detail, 10.5, fill=muted, max_w=x1 - x0)


def stat_grid(c, y, items, x0=20, x1=SPLIT - 14, val_col="text", key_col="muted"):
    cw = (x1 - x0) / max(1, len(items))
    for i, (v, k) in enumerate(items):
        x = x0 + i * cw
        c.text(x, y, v, 15, "Bold", fill=val_col, max_w=cw - 4)
        c.text(x, y + 20, k, 10, fill=key_col, max_w=cw - 4)


def vault_bar(c, y, used_pct, label, x0=20, x1=SPLIT - 14, colour="green"):
    c.text(x0, y, "Vault", 11, "SemiBold", fill="muted")
    c.text(x1, y, label, 11, fill="muted", anchor="ra")
    progress(c, x0, y + 16, x1, used_pct, colour=colour, h=6)


def card_header(c, y, name, cid, colour="blue"):
    c.icon(20, y, "card", 16, fill=colour)
    c.text(42, y + 1, name, 12.5, "SemiBold", max_w=150)
    c.text(42 + min(150, c.width(name, 12.5, "SemiBold")) + 6, y + 2, cid, 11, fill="muted")


def info_line(c, y, ic, text, colour="muted"):
    c.icon(20, y - 1, ic, 15, fill=colour)
    c.text(40, y, text, 11, fill="muted", max_w=SPLIT - 54)


def placeholder(seed, w, h):
    """Photo-like placeholder for tests and missing previews."""
    rnd = random.Random(seed)
    img = Image.new("RGB", (w, h), (60, 70, 80))
    d = ImageDraw.Draw(img)
    top = (rnd.randint(150, 200), rnd.randint(170, 205), rnd.randint(190, 225))
    grass = (rnd.randint(95, 125), rnd.randint(105, 130), rnd.randint(50, 75))
    hz = int(h * rnd.uniform(0.5, 0.62))
    d.rectangle([0, 0, w, hz], fill=top)
    d.rectangle([0, hz, w, h], fill=grass)
    bx = rnd.randint(w // 4, w // 2)
    d.ellipse([bx, hz - h // 3, bx + w // 3, hz], fill=(205, 120, 45))
    return img.filter(ImageFilter.GaussianBlur(1))


# --- formatting ---------------------------------------------------------------------

def gb(n, digits=None):
    """Bytes to a short size: 412 GB, 60.4 GB, 1 TB, 38 MB."""
    if n is None:
        return "?"
    if n >= 1e12:
        v = n / 1e12
        return f"{v:.1f} TB".replace(".0 ", " ")
    if n >= 1e9:
        v = n / 1e9
        if digits is None:
            digits = 0 if v >= 100 else 1
        return f"{v:.{digits}f} GB"
    if n >= 1e6:
        return f"{n / 1e6:.0f} MB"
    return f"{n / 1e3:.0f} kB"


def count(n):
    return f"{n:,}" if isinstance(n, int) else str(n)
