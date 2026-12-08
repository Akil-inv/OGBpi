#!/usr/bin/env python3
"""Render PNG mockups of the 480x320 status screen, one per state.

Design aid only (not the app). Output: design/mockups/png/<state>.png at the
screen's real size, <state>@2x.png for viewing, and contact-sheet.png.

    python3 design/mockups/make_mockups.py
"""

import os
import random

from PIL import Image, ImageDraw, ImageFont

W, H = 480, 320
TOP = 30          # top bar height
BTN = 68          # button bar height
MAIN_Y0, MAIN_Y1 = TOP, H - BTN

FONT_DIR = "/usr/share/fonts/truetype/dejavu"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "png")

C = {
    "bar": (17, 17, 17),
    "text": (242, 242, 242),
    "dim": (170, 170, 170),
    "grey": (58, 63, 69),
    "blue": (24, 86, 160),
    "amber": (201, 138, 0),
    "green": (10, 125, 50),
    "red": (179, 18, 27),
    "btn": (44, 44, 44),
    "btn_edge": (80, 80, 80),
    "armed": (230, 120, 0),
    "ok": (76, 208, 125),
    "warn": (255, 190, 60),
    "bad": (255, 107, 107),
    "track": (20, 20, 20),
    "bar_fill": (90, 170, 255),
}


def font(size, bold=False):
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    return ImageFont.truetype(os.path.join(FONT_DIR, name), size)


def text_c(d, cx, y, s, f, fill):
    w = d.textlength(s, font=f)
    d.text((cx - w / 2, y), s, font=f, fill=fill)


def fake_photo(seed, w, h):
    """A photo-like placeholder (sky, ground, an animal-ish blob)."""
    rnd = random.Random(seed)
    img = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(img)
    sky = (rnd.randint(120, 200), rnd.randint(150, 210), rnd.randint(190, 240))
    ground = (rnd.randint(90, 140), rnd.randint(100, 140), rnd.randint(40, 80))
    horizon = int(h * rnd.uniform(0.45, 0.6))
    for y in range(h):
        t = y / h
        base = sky if y < horizon else ground
        k = 0.85 + 0.3 * t
        d.line([(0, y), (w, y)], fill=tuple(min(255, int(c * k)) for c in base))
    bx, by = rnd.randint(w // 5, w // 2), horizon - rnd.randint(h // 8, h // 4)
    bw, bh = rnd.randint(w // 4, w // 2), rnd.randint(h // 5, h // 3)
    d.ellipse([bx, by, bx + bw, by + bh], fill=(rnd.randint(170, 220), rnd.randint(100, 140), 40))
    for _ in range(4):
        sx = rnd.randint(bx, bx + bw - 6)
        d.rectangle([sx, by + 4, sx + 4, max(by + 4, by + bh - 6)], fill=(30, 25, 20))
    return img


# --- chrome -----------------------------------------------------------------

def top_bar(d, vault_free="412 GB free", vault_level="ok", flight=False, alerts=0, zone="IST 14:32"):
    d.rectangle([0, 0, W, TOP], fill=C["bar"])
    f = font(13, True)
    d.text((8, 7), "VAULT", font=f, fill=C["dim"])
    fs = font(13)
    d.text((58, 7), vault_free, font=fs, fill=C["text"])
    dot = {"ok": C["ok"], "warn": C["warn"], "bad": C["bad"], "none": C["dim"]}[vault_level]
    x = 58 + d.textlength(vault_free, font=fs) + 8
    d.ellipse([x, 10, x + 10, 20], fill=dot)
    if flight:
        d.text((222, 4), "✈", font=font(18, True), fill=C["warn"])
    d.text((300, 7), zone, font=fs, fill=C["text"])
    if alerts:
        d.text((410, 6), f"⚠ {alerts}", font=font(14, True), fill=C["warn"])


BUTTONS = ["HISTORY", "RE-VERIFY", "FLIGHT", "SHUT DOWN"]


def button_bar(d, armed=None, disabled=()):
    y0 = H - BTN
    d.rectangle([0, y0, W, H], fill=C["bar"])
    bw = W / len(BUTTONS)
    for i, name in enumerate(BUTTONS):
        x0, x1 = int(i * bw) + 4, int((i + 1) * bw) - 4
        fill = C["armed"] if name == armed else C["btn"]
        d.rounded_rectangle([x0, y0 + 6, x1, H - 6], radius=8, fill=fill, outline=C["btn_edge"])
        col = C["dim"] if name in disabled else C["text"]
        label = "TAP AGAIN" if name == armed else name
        text_c(d, (x0 + x1) / 2, y0 + 24, label, font(14, True), col)


def main_bg(d, colour):
    d.rectangle([0, MAIN_Y0, W, MAIN_Y1], fill=C[colour])


def progress(d, y, pct, x0=24, x1=W - 24, h=22):
    d.rounded_rectangle([x0, y, x1, y + h], radius=11, fill=C["track"])
    fill_x = x0 + (x1 - x0) * pct / 100
    if pct > 0:
        d.rounded_rectangle([x0, y, max(fill_x, x0 + h), y + h], radius=11, fill=C["bar_fill"])


def new():
    img = Image.new("RGB", (W, H), C["bar"])
    return img, ImageDraw.Draw(img)


# --- states -----------------------------------------------------------------

def ready():
    img, d = new()
    top_bar(d)
    main_bg(d, "grey")
    text_c(d, W / 2, 58, "READY", font(40, True), C["text"])
    text_c(d, W / 2, 112, "Insert a card", font(20), C["text"])
    text_c(d, W / 2, 168, "Today: 3 cards · 1,284 files · 342 GB verified", font(13), C["dim"])
    text_c(d, W / 2, 190, "Vault check last night: all OK", font(13), C["dim"])
    button_bar(d, disabled=("RE-VERIFY",))
    return img


def no_vault():
    img, d = new()
    top_bar(d, vault_free="not connected", vault_level="none")
    main_bg(d, "grey")
    text_c(d, W / 2, 62, "NO SSD", font(40, True), C["text"])
    text_c(d, W / 2, 118, "Insert the vault", font(20), C["text"])
    text_c(d, W / 2, 160, "Card waiting: NIKON Z 8 · 1A2B-3C4D", font(14), C["warn"])
    text_c(d, W / 2, 182, "Backup starts when the vault is connected", font(13), C["dim"])
    button_bar(d, disabled=("RE-VERIFY",))
    return img


def question():
    img, d = new()
    top_bar(d, vault_free="not connected", vault_level="none")
    main_bg(d, "blue")
    text_c(d, W / 2, 38, "New disk: what is it?", font(16), C["text"])
    text_c(d, W / 2, 60, "Samsung 1 TB  ·  “Untitled”", font(20, True), C["text"])
    d.rounded_rectangle([20, 92, W - 20, 120], radius=6, fill=C["amber"])
    text_c(d, W / 2, 97, "⚠ Has camera files (64 GB). Looks like a camera card", font(13, True), (20, 20, 20))
    # two big answer buttons inside the main area
    d.rounded_rectangle([20, 132, W / 2 - 8, MAIN_Y1 - 10], radius=10, fill=C["btn"], outline=C["text"], width=3)
    text_c(d, W / 4 + 6, 144, "CAMERA CARD", font(17, True), C["text"])
    text_c(d, W / 4 + 6, 168, "back it up · one tap", font(12), C["dim"])
    d.rounded_rectangle([W / 2 + 8, 132, W - 20, MAIN_Y1 - 10], radius=10, fill=C["btn"], outline=C["btn_edge"])
    text_c(d, 3 * W / 4 - 6, 144, "VAULT", font(17, True), C["text"])
    text_c(d, 3 * W / 4 - 6, 168, "writes to it · double-tap", font(12), C["dim"])
    button_bar(d, disabled=("RE-VERIFY",))
    return img


def owner_strip(img, d, y0):
    d.rectangle([0, y0, W, MAIN_Y1], fill=(14, 52, 100))
    d.text((8, y0 + 4), "Whose photos?", font=font(12, True), fill=C["text"])
    for i in range(3):
        img.paste(fake_photo(10 + i, 46, 31), (8 + i * 50, y0 + 22))
    names = ["AKILAN", "SON"]
    for i, n in enumerate(names):
        x0 = 170 + i * 150
        d.rounded_rectangle([x0, y0 + 6, x0 + 140, MAIN_Y1 - 6], radius=8, fill=C["btn"], outline=C["text"])
        text_c(d, x0 + 70, y0 + 18, n, font(16, True), C["text"])


def copying():
    img, d = new()
    top_bar(d, vault_free="412 GB free")
    main_bg(d, "blue")
    d.text((16, 38), "NIKON Z 8 · 1A2B-3C4D", font=font(14), fill=C["text"])
    d.text((W - 110, 38), "+1 waiting", font=font(13, True), fill=C["warn"])
    d.text((16, 58), "COPYING", font=font(26, True), fill=C["text"])
    d.text((W - 92, 62), "63%", font=font(24, True), fill=C["text"])
    progress(d, 96, 63)
    text_c(d, W / 2, 124, "38.2 of 60.4 GB  ·  362 MB/s  ·  1 min left", font(14), C["text"])
    owner_strip(img, d, 150)
    button_bar(d, disabled=("RE-VERIFY",))
    return img


def card_done():
    img, d = new()
    top_bar(d, vault_free="352 GB free")
    main_bg(d, "amber")
    dark = (20, 20, 20)
    text_c(d, W / 2, 44, "CARD DONE", font(36, True), dark)
    text_c(d, W / 2, 90, "You can remove the card", font(20, True), dark)
    text_c(d, W / 2, 124, "Still proving the last copies on the vault…", font(14), dark)
    progress(d, 150, 92)
    text_c(d, W / 2, 182, "Do not format yet: wait for green", font(14, True), dark)
    button_bar(d, disabled=("RE-VERIFY",))
    return img


def reverifying():
    img, d = new()
    top_bar(d, vault_free="352 GB free")
    main_bg(d, "amber")
    dark = (20, 20, 20)
    d.text((16, 38), "NIKON Z 8 · 1A2B-3C4D", font=font(14), fill=dark)
    text_c(d, W / 2, 62, "RE-VERIFYING", font(30, True), dark)
    progress(d, 112, 41)
    text_c(d, W / 2, 142, "24.8 of 60.4 GB  ·  card + vault  ·  2 min left", font(14), dark)
    text_c(d, W / 2, 168, "Reading both again and comparing every file", font(13), dark)
    button_bar(d, disabled=("RE-VERIFY",))
    return img


def verified():
    img, d = new()
    top_bar(d, vault_free="352 GB free")
    main_bg(d, "green")
    d.text((14, 36), "VERIFIED ✔", font=font(26, True), fill=C["text"])
    d.text((14, 70), "SAFE TO FORMAT", font=font(22, True), fill=C["text"])
    f = font(13)
    rows = [
        ("Card", "412 files · 60.4 GB"),
        ("Vault", "412 verified · 60.4 GB"),
        ("Shots", "06:12 → 11:48"),
        ("Errors", "0"),
        ("Owner", "Akilan"),
    ]
    for i, (k, v) in enumerate(rows):
        d.text((14, 106 + i * 20), k, font=font(13, True), fill=(200, 240, 210))
        d.text((72, 106 + i * 20), v, font=f, fill=C["text"])
    # 2x2 thumbnails from the vault copy
    tw, th = 92, 61
    for i in range(4):
        x = 280 + (i % 2) * (tw + 6)
        y = 40 + (i // 2) * (th + 6)
        img.paste(fake_photo(40 + i, tw, th), (x, y))
    d.text((282, 176), "from the vault copy", font=font(11), fill=(200, 240, 210))
    button_bar(d)
    return img


def failed():
    img, d = new()
    top_bar(d, vault_free="352 GB free", alerts=1)
    main_bg(d, "red")
    text_c(d, W / 2, 36, "FAILED", font(32, True), C["text"])
    text_c(d, W / 2, 76, "DO NOT FORMAT", font(24, True), C["text"])
    text_c(d, W / 2, 112, "2 files could not be verified (card read errors)", font(13), C["text"])
    f = font(13, True)
    d.text((40, 136), "DCIM/100NCZ_8/DSC_4471.NEF", font=f, fill=(255, 220, 220))
    d.text((40, 156), "DCIM/100NCZ_8/DSC_4472.NEF", font=f, fill=(255, 220, 220))
    text_c(d, W / 2, 184, "410 others verified · re-insert card to retry the 2", font(12), C["text"])
    button_bar(d)
    return img


def vault_full():
    img, d = new()
    top_bar(d, vault_free="40 GB free", vault_level="bad", alerts=1)
    main_bg(d, "red")
    text_c(d, W / 2, 40, "VAULT FULL", font(32, True), C["text"])
    text_c(d, W / 2, 84, "Card needs 84 GB · vault has 40 GB", font(16, True), C["text"])
    text_c(d, W / 2, 110, "(10 GB reserve kept free)", font(13), C["text"])
    text_c(d, W / 2, 146, "Nothing was written. Card is untouched.", font(14), C["text"])
    text_c(d, W / 2, 172, "Swap in an empty vault to continue", font(14, True), C["text"])
    button_bar(d, disabled=("RE-VERIFY",))
    return img


def shutdown_armed():
    img = verified()
    d = ImageDraw.Draw(img)
    button_bar(d, armed="SHUT DOWN")
    top_bar(d, vault_free="352 GB free", flight=True)
    return img


def health_alert():
    img, d = new()
    top_bar(d, vault_free="352 GB free", flight=True, alerts=2)
    main_bg(d, "grey")
    text_c(d, W / 2, 40, "READY", font(30, True), C["text"])
    text_c(d, W / 2, 80, "Insert a card", font(18), C["text"])
    d.rounded_rectangle([16, 116, W - 16, 150], radius=6, fill=C["amber"])
    d.text((26, 124), "⚠ Shot checks stopped: exiftool crashed. 214 not checked", font=font(13, True), fill=(20, 20, 20))
    d.rounded_rectangle([16, 158, W - 16, 192], radius=6, fill=C["amber"])
    d.text((26, 166), "⚠ Vault was unplugged without shutdown: checked OK", font=font(13, True), fill=(20, 20, 20))
    button_bar(d, disabled=("RE-VERIFY",))
    return img


STATES = [
    ("01-ready", ready),
    ("02-no-vault", no_vault),
    ("03-question", question),
    ("04-copying", copying),
    ("05-card-done", card_done),
    ("06-reverifying", reverifying),
    ("07-verified", verified),
    ("08-failed", failed),
    ("09-vault-full", vault_full),
    ("10-shutdown-armed", shutdown_armed),
    ("11-alerts", health_alert),
]


def main():
    os.makedirs(OUT, exist_ok=True)
    imgs = []
    for name, fn in STATES:
        img = fn()
        img.save(os.path.join(OUT, f"{name}.png"))
        img.resize((W * 2, H * 2), Image.LANCZOS).save(os.path.join(OUT, f"{name}@2x.png"))
        imgs.append((name, img))
    cols, pad, label = 3, 16, 24
    rows = (len(imgs) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * (W + pad) + pad, rows * (H + pad + label) + pad), (235, 235, 235))
    d = ImageDraw.Draw(sheet)
    for i, (name, img) in enumerate(imgs):
        x = pad + (i % cols) * (W + pad)
        y = pad + (i // cols) * (H + pad + label)
        d.text((x, y), name, font=font(15, True), fill=(30, 30, 30))
        sheet.paste(img, (x, y + label))
    sheet.save(os.path.join(OUT, "contact-sheet.png"))
    print(f"wrote {len(imgs)} states to {OUT}")


if __name__ == "__main__":
    main()
