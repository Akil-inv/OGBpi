#!/usr/bin/env python3
"""Screen mockups, v3: split layout.

Left pane (status): state, progress bars (Copy, Proof), statistics.
Right pane (actions): context actions and selections, plus the nav as a 2x2 grid.
The whole background still turns green/red for the verdict.

Reuses the drawing helpers from make_mockups_v2.py. Output: design/mockups/png-v3/.
"""

import os
import sys

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from make_mockups_v2 import INTER, P, Canvas, H, W, photo, progress, top_bar  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "png-v3")
TOP = 36
SPLIT = 298                 # left pane width
RX0, RX1 = SPLIT + 6, W - 8  # right pane
NAV_Y0 = 212                 # nav grid top


def panes(c, bg="bg", left="surface", right="surface"):
    c.rect(0, TOP, W, H, bg)
    c.rect(8, TOP + 4, SPLIT - 2, H - 8, left, r=16)
    c.rect(RX0, TOP + 4, RX1, H - 8, right, r=16)


NAV = [("history", "History"), ("replay", "Re-verify"), ("flight", "Flight"), ("power", "Shut down")]


def nav_grid(c, disabled=(), armed=None, flight_on=False):
    gap = 6
    bw = (RX1 - RX0 - 12 - gap) / 2
    bh = (H - 14 - NAV_Y0 - gap) / 2
    for i, (ic, label) in enumerate(NAV):
        x0 = RX0 + 6 + (i % 2) * (bw + gap)
        y0 = NAV_Y0 + (i // 2) * (bh + gap)
        armed_here = label == armed
        on = label == "Flight" and flight_on
        fill = "amber" if armed_here else ("amber_bg" if on else "surface2")
        c.rect(x0, y0, x0 + bw, y0 + bh, fill, r=12)
        col = "dark" if armed_here else ("muted" if label in disabled else ("amber" if on else "text"))
        cx = x0 + bw / 2
        c.icon(cx, y0 + 6, ic, 20, fill=col, anchor="ma")
        c.text(cx, y0 + 29, "Tap again" if armed_here else label, 10.5, "SemiBold", fill=col, anchor="ma")


def bar_row(c, y, label, pct, detail, colour="blue", x0=20, x1=SPLIT - 14, muted="muted"):
    c.text(x0, y, label, 12, "SemiBold")
    c.text(x1, y, f"{pct}%", 12, "Bold", anchor="ra")
    progress(c, x0, y + 18, x1, pct, colour=colour, h=10)
    c.text(x0, y + 33, detail, 10.5, fill=muted)


def stat_grid(c, y, items, x0=20, x1=SPLIT - 14, val_col="text", key_col="muted"):
    cw = (x1 - x0) / len(items)
    for i, (v, k) in enumerate(items):
        x = x0 + i * cw
        c.text(x, y, v, 15, "Bold", fill=val_col)
        c.text(x, y + 20, k, 10, fill=key_col)


def vault_bar(c, y, used_pct, label, x0=20, x1=SPLIT - 14, colour="green"):
    c.text(x0, y, "Vault", 11, "SemiBold", fill="muted")
    c.text(x1, y, label, 11, fill="muted", anchor="ra")
    progress(c, x0, y + 16, x1, used_pct, colour=colour, h=6)


def card_header(c, y, name="NIKON Z 8", cid="1A2B-3C4D", col="blue"):
    c.icon(20, y, "card", 16, fill=col)
    c.text(42, y + 1, name, 12.5, "SemiBold")
    c.text(42 + c.width(name, 12.5, "SemiBold") + 6, y + 2, cid, 11, fill="muted")


# --- states --------------------------------------------------------------------

def ready():
    c = Canvas()
    top_bar(c)
    panes(c)
    c.text(20, 52, "READY", 11, "Bold", fill="muted")
    c.text(20, 68, "Insert a card", 22, "Bold")
    c.text(20, 98, "Any slot · backup starts by itself", 11, fill="muted")
    stat_grid(c, 132, [("3", "cards today"), ("1,284", "files"), ("342 GB", "verified")])
    vault_bar(c, 186, 59, "412 GB free of 1 TB")
    c.text(20, 222, "Vault check last night", 11, fill="muted")
    c.icon(20, 240, "check", 16, fill="green")
    c.text(42, 241, "All 18,204 files OK", 12, "SemiBold")
    c.text(20, 270, "Last card", 11, fill="muted")
    c.text(20, 286, "NIKON Z 8 · 11:48 · verified", 12, "SemiBold")
    # right: nothing to choose; quiet hint
    c.icon((RX0 + RX1) / 2, 70, "card", 40, fill="line", anchor="ma")
    c.text((RX0 + RX1) / 2, 124, "Nothing to do", 12, "SemiBold", fill="muted", anchor="ma")
    c.text((RX0 + RX1) / 2, 142, "Insert a card", 11, fill="muted", anchor="ma")
    nav_grid(c, disabled=("Re-verify",))
    return c.final()


def question():
    c = Canvas()
    top_bar(c, vault="No vault", level="none")
    panes(c)
    c.text(20, 52, "NEW DISK", 11, "Bold", fill="muted")
    c.text(20, 68, "Samsung 1 TB", 20, "Bold")
    c.text(20, 96, "Label “Untitled” · exFAT", 11, fill="muted")
    stat_grid(c, 124, [("1 TB", "size"), ("71 GB", "used"), ("64 GB", "camera files")])
    c.rect(16, 178, SPLIT - 10, 236, "amber_bg", r=12)
    c.icon(26, 186, "warning", 18, fill="amber")
    c.text(52, 186, "Looks like a camera card", 12.5, "SemiBold", fill="amber")
    c.text(52, 206, "Choosing Vault will write to it", 11, fill=(235, 210, 160))
    c.text(20, 256, "No vault connected · a card waits", 11, fill="muted")
    # right: the two answers
    c.text(RX0 + 12, 50, "What is it?", 12, "SemiBold", fill="muted")
    c.rect(RX0 + 6, 70, RX1 - 6, 132, "blue", r=14)
    c.icon(RX0 + 18, 80, "card", 20, fill="text")
    c.text(RX0 + 44, 82, "Camera card", 13.5, "Bold")
    c.text(RX0 + 18, 108, "Back it up · tap", 10.5, fill=(220, 232, 255))
    c.rect(RX0 + 6, 140, RX1 - 6, 202, "surface2", r=14, outline="line")
    c.icon(RX0 + 18, 150, "vault", 20, fill="text")
    c.text(RX0 + 44, 152, "Vault", 13.5, "Bold")
    c.text(RX0 + 18, 178, "Writes · double-tap", 10.5, fill="muted")
    nav_grid(c, disabled=("Re-verify",))
    return c.final()


def copying():
    c = Canvas()
    top_bar(c)
    panes(c)
    card_header(c, 50)
    c.text(20, 72, "Copying", 22, "Bold", fill="blue")
    c.text(SPLIT - 14, 80, "1 min left", 12, "SemiBold", fill="muted", anchor="ra")
    bar_row(c, 110, "Copy  · card read", 63, "38.2 / 60.4 GB · 362 MB/s")
    bar_row(c, 160, "Proof · vault read-back", 58, "35.1 / 60.4 GB · checked file by file", colour="green")
    stat_grid(c, 214, [("260/412", "files"), ("0", "errors"), ("+1", "waiting")])
    vault_bar(c, 262, 65, "352 GB free after this card")
    # right: owner picker
    c.text(RX0 + 12, 50, "Whose photos?", 12, "SemiBold", fill="muted")
    for i in range(3):
        c.paste(photo(10 + i, 50, 34), RX0 + 8 + i * 56, 70, r=6)
    for i, name in enumerate(["Akilan", "Son"]):
        y0 = 112 + i * 48
        c.rect(RX0 + 6, y0, RX1 - 6, y0 + 42, "surface2", r=12, outline="line")
        c.icon(RX0 + 18, y0 + 10, "person", 20, fill="text")
        c.text(RX0 + 44, y0 + 12, name, 14, "SemiBold")
    nav_grid(c, disabled=("Re-verify",))
    return c.final()


def card_done():
    c = Canvas()
    top_bar(c, vault="352 GB")
    panes(c, bg="amber_bg", left=(84, 58, 10), right=(84, 58, 10))
    card_header(c, 50, col="amber")
    c.text(20, 72, "Card done", 22, "Bold", fill="amber")
    c.text(20, 100, "Proving the last copies · don't format yet", 11, fill=(235, 210, 160))
    bar_row(c, 124, "Copy  · card read", 100, "60.4 / 60.4 GB · done", colour="amber", muted=(235, 210, 160))
    bar_row(c, 174, "Proof · vault read-back", 92, "55.6 / 60.4 GB · 30 s left", colour="green", muted=(235, 210, 160))
    stat_grid(c, 228, [("380/412", "proven"), ("0", "errors"), ("+1", "waiting")], key_col=(235, 210, 160))
    # right: big instruction
    cx = (RX0 + RX1) / 2
    c.icon(cx, 64, "eject", 44, fill="amber", anchor="ma")
    c.text(cx, 122, "Remove", 16, "Bold", anchor="ma")
    c.text(cx, 144, "the card now", 16, "Bold", anchor="ma")
    c.text(cx, 172, "Give it back to the camera", 10.5, fill=(235, 210, 160), anchor="ma")
    nav_grid(c, disabled=("Re-verify",))
    return c.final()


def verified():
    c = Canvas()
    top_bar(c, vault="352 GB")
    g = (10, 96, 52)
    panes(c, bg="green_bg", left=g, right=g)
    card_header(c, 50, col="green")
    c.icon(20, 72, "check", 26, fill="green")
    c.text(52, 72, "Verified", 22, "Bold")
    c.text(20, 104, "SAFE TO FORMAT", 15, "Bold", fill="green")
    rows = [("Card", "412 files · 60.4 GB"), ("Vault", "412 proven · 60.4 GB"),
            ("Shots", "06:12 – 11:48"), ("Errors", "0"), ("Owner", "Akilan")]
    for i, (k, v) in enumerate(rows):
        y = 136 + i * 22
        c.text(20, y, k, 11.5, fill=(150, 210, 170))
        c.text(76, y, v, 12.5, "SemiBold")
    vault_bar(c, 254, 65, "352 GB free")
    # right: thumbnails from the vault copy
    tw, th = 78, 52
    for i in range(4):
        x = RX0 + 8 + (i % 2) * (tw + 6)
        y = 50 + (i // 2) * (th + 6)
        c.paste(photo(40 + i, tw, th), x, y, r=8)
    c.text((RX0 + RX1) / 2, 170, "from the vault copy", 10, fill=(150, 210, 170), anchor="ma")
    nav_grid(c)
    return c.final()


def failed():
    c = Canvas()
    top_bar(c, vault="352 GB", alerts=1)
    r = (110, 22, 26)
    panes(c, bg="red_bg", left=r, right=r)
    card_header(c, 50, col="red")
    c.icon(20, 72, "error", 26, fill="red")
    c.text(52, 72, "Failed", 22, "Bold")
    c.text(20, 104, "DO NOT FORMAT", 15, "Bold", fill="red")
    c.text(20, 132, "2 files couldn't be verified (card read errors)", 11, fill=(255, 205, 205))
    for i, f in enumerate(["DSC_4471.NEF", "DSC_4472.NEF"]):
        y = 154 + i * 26
        c.rect(16, y, SPLIT - 10, y + 22, (140, 32, 36), r=8)
        c.text(26, y + 4, "100NCZ_8/", 11.5, fill=(255, 190, 190))
        c.text(26 + c.width("100NCZ_8/", 11.5), y + 4, f, 11.5, "Bold")
    stat_grid(c, 220, [("410", "verified"), ("2", "on recon list"), ("0", "vault errors")], key_col=(255, 205, 205))
    # right: what to do
    c.icon(RX0 + 14, 54, "replay", 22, fill="text")
    c.text(RX0 + 14, 86, "Re-insert the", 13, "Bold")
    c.text(RX0 + 14, 104, "card to retry", 13, "Bold")
    c.text(RX0 + 14, 128, "The 2 files are retried", 10.5, fill=(255, 205, 205))
    c.text(RX0 + 14, 144, "first. Card stays", 10.5, fill=(255, 205, 205))
    c.text(RX0 + 14, 160, "'Do not format'.", 10.5, fill=(255, 205, 205))
    nav_grid(c)
    return c.final()


STATES = [("01-ready", ready), ("03-question", question), ("04-copying", copying),
          ("05-card-done", card_done), ("07-verified", verified), ("08-failed", failed)]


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
