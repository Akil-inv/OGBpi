#!/usr/bin/env python3
"""Screen mockups, v4: shell + apps, every screen S1-S21 (docs/USER-STORIES.md).

Shell (always there): top bar, status pane (left), action pane (right), nav 2x2
(Home, Photos, Menu, Power). While the core works, Photos and Menu are locked.
Apps draw only inside the two panes through the widget kit.

Output: design/mockups/png-v4/.
"""

import os
import sys

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import make_mockups_v2 as v2  # noqa: E402
from make_mockups_v2 import INTER, Canvas, H, W, photo, progress  # noqa: E402
from make_mockups_v3 import (RX0, RX1, SPLIT, TOP, bar_row, card_header,  # noqa: E402
                             stat_grid, vault_bar)

v2.I.update({
    "home": 0xE88A, "photos": 0xE413, "menu": 0xE5D2, "lock": 0xE897,
    "thermo": 0xE1FF, "settings": 0xE8B8, "bell": 0xE7F4, "back": 0xE5CB,
    "next": 0xE5CC, "place": 0xE55F, "bt": 0xE1A7, "info": 0xE88E,
    "up": 0xE8DC, "down": 0xE8DB, "star": 0xE838, "folder": 0xE2C7,
    "memory": 0xE322, "bolt": 0xEA0B, "usb": 0xE1E0, "tune": 0xE429,
})

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "png-v4")
NAV_Y0 = 212
CX = (RX0 + RX1) / 2
NAV = [("home", "Home"), ("photos", "Photos"), ("menu", "Menu"), ("power", "Power")]


# --- shell -------------------------------------------------------------------

def top_bar(c, temp=None, **kw):
    v2.top_bar(c, **kw)
    if temp:  # temperature chip, only when warm or slowing
        col, val = temp
        x = 146
        c.rect(x, 7, x + 62, 29, f"{col}_bg", r=11)
        c.icon(x + 4, 9, "thermo", 16, fill=col)
        c.text(x + 22, 11, val, 12.5, "Bold", fill=col)


def panes(c, bg="bg", left="surface", right="surface"):
    c.rect(0, TOP, W, H, bg)
    c.rect(8, TOP + 4, SPLIT - 2, H - 8, left, r=16)
    c.rect(RX0, TOP + 4, RX1, H - 8, right, r=16)


def nav(c, active="Home", locked=False, armed=None):
    gap = 6
    bw = (RX1 - RX0 - 12 - gap) / 2
    bh = (H - 14 - NAV_Y0 - gap) / 2
    for i, (ic, label) in enumerate(NAV):
        x0 = RX0 + 6 + (i % 2) * (bw + gap)
        y0 = NAV_Y0 + (i // 2) * (bh + gap)
        is_locked = locked and label in ("Photos", "Menu")
        here = label == armed
        fill = "amber" if here else ("blue_bg" if label == active and not locked else "surface2")
        c.rect(x0, y0, x0 + bw, y0 + bh, fill, r=12)
        col = "dark" if here else ("muted" if is_locked else ("blue" if label == active and not locked else "text"))
        cx = x0 + bw / 2
        c.icon(cx, y0 + 6, "lock" if is_locked else ic, 20, fill=col, anchor="ma")
        c.text(cx, y0 + 29, "Tap again" if here else label, 10.5, "SemiBold", fill=col, anchor="ma")


def title(c, kicker, big, sub=None, col="text", kcol="muted"):
    c.text(20, 52, kicker, 11, "Bold", fill=kcol)
    c.text(20, 68, big, 20, "Bold", fill=col)
    if sub:
        c.text(20, 96, sub, 11, fill="muted")


def button(c, y0, y1, ic, label, sub=None, fill="surface2", col="text", subcol="muted"):
    c.rect(RX0 + 6, y0, RX1 - 6, y1, fill, r=12, outline="line" if fill == "surface2" else None)
    c.icon(RX0 + 16, y0 + 9, ic, 18, fill=col)
    c.text(RX0 + 40, y0 + 10, label, 12.5, "SemiBold", fill=col)
    if sub:
        c.text(RX0 + 16, y0 + 32, sub, 10, fill=subcol)


def row_list(c, y, rows, x0=20, x1=SPLIT - 14, step=30, sel=None):
    """rows: (left, right, colour or None)."""
    for i, (a, b, col) in enumerate(rows):
        yy = y + i * step
        if i == sel:
            c.rect(14, yy - 5, SPLIT - 8, yy + step - 7, "blue_bg", r=8)
        if col:
            c.rect(x0, yy + 3, x0 + 8, yy + 11, col, r=4)
        c.text(x0 + (14 if col else 0), yy, a, 12, "SemiBold")
        c.text(x1, yy, b, 11, fill="muted", anchor="ra")


def logger_line(c, y, text="Logger · synced 14:05 · 212 photos located", col="green"):
    c.icon(20, y - 1, "place", 15, fill=col)
    c.text(40, y, text, 11, fill="muted")


def shell(c, active="Home", locked=False, armed=None, **top):
    top_bar(c, **top)
    panes(c)
    return c


# --- S1-S9: safety screens (shell) -------------------------------------------

def s01_home():
    c = shell(Canvas())
    title(c, "READY", "Insert a card", "Any slot · backup starts by itself")
    stat_grid(c, 122, [("3", "cards today"), ("1,284", "files"), ("342 GB", "verified")])
    vault_bar(c, 170, 59, "412 GB free of 1 TB")
    c.icon(20, 204, "check", 15, fill="green")
    c.text(40, 205, "Vault check 02:00 · 18,204 files OK", 11, fill="muted")
    c.icon(20, 226, "card", 15, fill="blue")
    c.text(40, 227, "Last card · NIKON Z 8 · 11:48 · verified", 11, fill="muted")
    logger_line(c, 249)
    c.text(20, 276, "Shot checks · done · 3 flagged", 11, fill="muted")
    c.icon(CX, 62, "card", 40, fill="line", anchor="ma")
    c.text(CX, 116, "Nothing to do", 12, "SemiBold", fill="muted", anchor="ma")
    c.text(CX, 134, "Insert a card", 11, fill="muted", anchor="ma")
    nav(c, "Home")
    return c.final()


def s02_insert_vault():
    c = shell(Canvas(), vault="No vault", level="none")
    title(c, "CARD WAITING", "Connect the vault", "NIKON Z 8 · 1A2B-3C4D · 412 files")
    c.rect(16, 124, SPLIT - 10, 188, "blue_bg", r=12)
    c.icon(26, 134, "vault", 20, fill="blue")
    c.text(54, 134, "Backup starts by itself", 12.5, "SemiBold")
    c.text(54, 156, "as soon as the vault is connected", 11, fill="muted")
    c.text(20, 210, "Nothing has been read or written yet", 11, fill="muted")
    c.icon(CX, 62, "vault", 40, fill="blue", anchor="ma")
    c.text(CX, 116, "Plug in", 13, "Bold", anchor="ma")
    c.text(CX, 134, "the vault", 13, "Bold", anchor="ma")
    nav(c, "Home")
    return c.final()


def s03_question():
    c = shell(Canvas(), vault="No vault", level="none")
    title(c, "NEW DISK", "Samsung 1 TB", "Label “Untitled” · exFAT")
    stat_grid(c, 122, [("1 TB", "size"), ("71 GB", "used"), ("64 GB", "camera files")])
    c.rect(16, 172, SPLIT - 10, 230, "amber_bg", r=12)
    c.icon(26, 180, "warning", 18, fill="amber")
    c.text(52, 180, "Looks like a camera card", 12.5, "SemiBold", fill="amber")
    c.text(52, 200, "Choosing Vault will write to it", 11, fill=(235, 210, 160))
    c.text(20, 252, "No vault connected · the core is waiting for you", 11, fill="muted")
    c.text(RX0 + 12, 50, "What is it?", 12, "SemiBold", fill="muted")
    button(c, 70, 132, "card", "Camera card", "Back it up · tap", fill="blue", subcol=(220, 232, 255))
    button(c, 140, 202, "vault", "Vault", "Writes · double-tap")
    nav(c, "Home")
    return c.final()


def s04_copying():
    c = shell(Canvas())
    card_header(c, 50)
    c.text(20, 72, "Copying", 22, "Bold", fill="blue")
    c.text(SPLIT - 14, 80, "1 min left", 12, "SemiBold", fill="muted", anchor="ra")
    bar_row(c, 110, "Copy  · card read", 63, "38.2 / 60.4 GB · 362 MB/s")
    bar_row(c, 160, "Proof · vault read-back", 58, "35.1 / 60.4 GB · file by file", colour="green")
    stat_grid(c, 214, [("260/412", "files"), ("0", "errors"), ("+1", "waiting")])
    vault_bar(c, 262, 65, "352 GB free after this card")
    c.text(RX0 + 12, 50, "Whose photos?", 12, "SemiBold", fill="muted")
    for i in range(3):
        c.paste(photo(10 + i, 50, 34), RX0 + 8 + i * 56, 70, r=6)
    for i, name in enumerate(["Akilan", "Son"]):
        y0 = 112 + i * 48
        c.rect(RX0 + 6, y0, RX1 - 6, y0 + 42, "surface2", r=12, outline="line")
        c.icon(RX0 + 18, y0 + 10, "person", 20)
        c.text(RX0 + 44, y0 + 12, name, 14, "SemiBold")
    nav(c, locked=True)
    return c.final()


def s05_card_done():
    c = Canvas()
    top_bar(c, vault="352 GB")
    a = (84, 58, 10)
    panes(c, bg="amber_bg", left=a, right=a)
    card_header(c, 50, col="amber")
    c.text(20, 72, "Card done", 22, "Bold", fill="amber")
    c.text(20, 100, "Proving the last copies · don't format yet", 11, fill=(235, 210, 160))
    bar_row(c, 124, "Copy  · card read", 100, "60.4 / 60.4 GB · done", colour="amber", muted=(235, 210, 160))
    bar_row(c, 174, "Proof · vault read-back", 92, "55.6 / 60.4 GB · 30 s left", colour="green", muted=(235, 210, 160))
    stat_grid(c, 228, [("380/412", "proven"), ("0", "errors"), ("+1", "waiting")], key_col=(235, 210, 160))
    c.icon(CX, 60, "eject", 44, fill="amber", anchor="ma")
    c.text(CX, 116, "Remove", 16, "Bold", anchor="ma")
    c.text(CX, 138, "the card now", 16, "Bold", anchor="ma")
    c.text(CX, 166, "Give it back to the camera", 10.5, fill=(235, 210, 160), anchor="ma")
    nav(c, locked=True)
    return c.final()


def s06_reverify():
    c = shell(Canvas())
    card_header(c, 50)
    c.text(20, 72, "Re-verifying", 22, "Bold", fill="blue")
    c.text(SPLIT - 14, 80, "3 min left", 12, "SemiBold", fill="muted", anchor="ra")
    bar_row(c, 110, "Card read", 41, "24.8 / 60.4 GB")
    bar_row(c, 160, "Vault read", 41, "24.8 / 60.4 GB", colour="green")
    stat_grid(c, 214, [("170/412", "matched"), ("0", "differ"), ("0", "missing")])
    c.text(20, 262, "Nothing is written · card stays read-only", 11, fill="muted")
    c.icon(CX, 62, "replay", 40, fill="blue", anchor="ma")
    c.text(CX, 116, "Comparing card", 12, "SemiBold", anchor="ma")
    c.text(CX, 134, "and vault again", 12, "SemiBold", anchor="ma")
    c.text(CX, 160, "Stop: Power", 10.5, fill="muted", anchor="ma")
    nav(c, locked=True)
    return c.final()


def s07_verified():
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
        y = 134 + i * 22
        c.text(20, y, k, 11.5, fill=(150, 210, 170))
        c.text(76, y, v, 12.5, "SemiBold")
    vault_bar(c, 254, 65, "352 GB free")
    tw, th = 78, 52
    for i in range(4):
        c.paste(photo(40 + i, tw, th), RX0 + 8 + (i % 2) * (tw + 6), 50 + (i // 2) * (th + 6), r=8)
    c.text(CX, 170, "from the vault copy", 10, fill=(150, 210, 170), anchor="ma")
    nav(c, "Home")
    return c.final()


def s08_failed():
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
    c.icon(RX0 + 14, 54, "replay", 22)
    c.text(RX0 + 14, 86, "Re-insert the", 13, "Bold")
    c.text(RX0 + 14, 104, "card to retry", 13, "Bold")
    for i, t in enumerate(["The 2 files are retried", "first. Card stays", "'Do not format'."]):
        c.text(RX0 + 14, 128 + i * 16, t, 10.5, fill=(255, 205, 205))
    nav(c, "Home")
    return c.final()


def s09_vault_full():
    c = Canvas()
    top_bar(c, vault="38 GB", level="red", alerts=1)
    r = (110, 22, 26)
    panes(c, bg="red_bg", left=r, right=r)
    card_header(c, 50, col="red")
    c.icon(20, 72, "vault", 26, fill="red")
    c.text(52, 72, "Vault full", 22, "Bold")
    c.text(20, 104, "NOTHING WRITTEN", 15, "Bold", fill="red")
    stat_grid(c, 134, [("60.4 GB", "card needs"), ("38 GB", "vault has"), ("10 GB", "kept free")],
              key_col=(255, 205, 205))
    vault_bar(c, 190, 97, "38 GB free of 1 TB", colour="red")
    c.text(20, 236, "The card is untouched. Keep it", 11, fill=(255, 205, 205))
    c.text(20, 252, "unformatted until it's backed up.", 11, fill=(255, 205, 205))
    c.icon(RX0 + 14, 54, "vault", 22)
    c.text(RX0 + 14, 86, "Swap in a", 13, "Bold")
    c.text(RX0 + 14, 104, "vault with", 13, "Bold")
    c.text(RX0 + 14, 122, "33 GB more", 13, "Bold")
    c.text(RX0 + 14, 148, "Backup restarts by itself", 10.5, fill=(255, 205, 205))
    nav(c, "Home")
    return c.final()


# --- S10-S21: apps (drawn through the kit) ------------------------------------

def s10_sessions():
    c = shell(Canvas())
    title(c, "PHOTOS", "Sessions", "Today · 3 sessions · 1,284 photos")
    row_list(c, 124, [("11:48 · Akilan", "412 · Z 8", "green"),
                      ("09:02 · Son", "531 · D750", "green"),
                      ("06:15 · Akilan", "341 · Z 8", "green"),
                      ("Yesterday 17:40", "618 · Z 8", "green"),
                      ("Yesterday 06:30", "702 · D750", "amber")], sel=0)
    c.text(RX0 + 12, 50, "11:48 · NIKON Z 8", 11, "SemiBold", fill="muted")
    c.paste(photo(60, 156, 64), RX0 + 8, 68, r=8)
    button(c, 140, 170, "person", "Akilan")
    c.text(RX0 + 14, 180, "Tap owner to fix it", 10, fill="muted")
    nav(c, "Photos")
    return c.final()


def s11_grid():
    c = shell(Canvas())
    c.text(20, 50, "11:48 · Akilan · 412", 12, "SemiBold", fill="muted")
    tw, th, g = 64, 43, 5
    for i in range(16):
        x = 16 + (i % 4) * (tw + g)
        y = 70 + (i // 4) * (th + g)
        c.paste(photo(70 + i, tw, th), x, y, r=5)
        if i in (5, 11):
            c.rect(x + tw - 14, y + 3, x + tw - 3, y + 14, "amber", r=5)
    c.text(20, 268, "Page 3 of 26 · amber = flagged", 10.5, fill="muted")
    button(c, 50, 92, "back", "Prev page")
    button(c, 98, 140, "next", "Next page")
    button(c, 146, 188, "back", "Sessions")
    nav(c, "Photos")
    return c.final()


def s12_viewer():
    c = Canvas()
    c.paste(photo(75, W, H), 0, 0, r=0)
    c.rect(0, H - 34, W, H, (0, 0, 0))
    c.text(12, H - 25, "DSC_4471.NEF · 1/2000 · f/5.6 · ISO 1600 · 06:42", 11.5, fill=(220, 220, 220))
    c.text(W - 12, H - 25, "37 / 412", 11.5, "SemiBold", anchor="ra")
    c.rect(8, 8, 42, 42, (0, 0, 0, 120), r=12)
    c.icon(14, 12, "back", 24)
    return c.final()


def s13_history():
    c = shell(Canvas())
    title(c, "HISTORY", "Runs", "Today · trip filter off")
    row_list(c, 124, [("11:48 Z 8 · Akilan", "412 · verified", "green"),
                      ("09:02 D750 · Son", "531 · verified", "green"),
                      ("08:55 D750 · Son", "2 failed", "red"),
                      ("06:15 Z 8 · Akilan", "341 · verified", "green"),
                      ("02:00 Vault check", "18,204 OK", "green")])
    button(c, 50, 92, "schedule", "Today")
    button(c, 98, 140, "history", "Whole trip")
    nav(c, "Menu")
    return c.final()


def s14_alerts():
    c = shell(Canvas(), alerts=2)
    title(c, "ALERTS", "2 to look at")
    items = [("amber", "Power dipped during copy", "Backup unaffected. Use the 45 W charger."),
             ("amber", "GPS logger app failed", "Error reading track. Logged; restart the rig.")]
    for i, (col, a, b) in enumerate(items):
        y = 104 + i * 70
        c.rect(16, y, SPLIT - 10, y + 62, "amber_bg", r=12)
        c.icon(26, y + 9, "warning", 17, fill=col)
        c.text(50, y + 9, a, 12, "SemiBold", fill=col)
        c.text(50, y + 31, b, 10, fill=(235, 210, 160))
    c.text(20, 258, "Alerts never change green / red", 10.5, fill="muted")
    button(c, 50, 92, "check", "Dismiss")
    c.text(RX0 + 12, 104, "Failed files can't", 10, fill="muted")
    c.text(RX0 + 12, 118, "be dismissed", 10, fill="muted")
    nav(c, "Menu")
    return c.final()


def s15_shutdown():
    c = Canvas()
    c.icon(W / 2, 80, "power", 56, fill="muted", anchor="ma")
    c.text(W / 2, 160, "Shutting down", 22, "Bold", anchor="ma")
    c.text(W / 2, 194, "Vault closed safely", 13, fill="green", anchor="ma")
    c.text(W / 2, 230, "Safe to unplug when the screen goes dark", 13, fill="muted", anchor="ma")
    return c.final()


def s16_fallback():
    c = Canvas(bg="green_bg")
    c.text(16, 14, "FALLBACK SCREEN", 11, "Bold", fill=(150, 210, 170))
    c.text(16, 40, "VERIFIED · SAFE TO FORMAT", 22, "Bold")
    c.text(16, 80, "NIKON Z 8 1A2B-3C4D · 412 / 412 files · 0 errors", 13)
    c.rect(16, 210, W - 16, 300, (84, 58, 10), r=12)
    c.text(28, 222, "Screen app failed", 14, "Bold", fill="amber")
    c.text(28, 246, "Python error in fo-screen · restarted 3 times", 12, fill=(235, 210, 160))
    c.text(28, 268, "Backups keep working · see health page", 12, fill=(235, 210, 160))
    return c.final()


def s17_review():
    c = shell(Canvas())
    c.text(20, 50, "Burst 7 of 31 · 12 frames", 12, "SemiBold", fill="muted")
    c.paste(photo(90, 268, 140), 16, 70, r=8)
    for i in range(6):
        c.paste(photo(91 + i, 40, 27), 16 + i * 46, 220, r=4)
    c.rect(16 + 2 * 46 - 2, 218, 16 + 2 * 46 + 42, 249, None, r=5, outline="green", width=2)
    c.text(20, 262, "Best: sharpest eye · 2 soft · 1 blurred", 10.5, fill="muted")
    button(c, 50, 92, "up", "Keep")
    button(c, 98, 140, "down", "Reject")
    button(c, 146, 188, "star", "Reject flagged", fill="amber_bg", col="amber")
    nav(c, "Menu")
    return c.final()


def s18_system():
    c = shell(Canvas(), temp=("amber", "72°"))
    title(c, "SYSTEM", "Warm, full speed")
    bar_row(c, 100, "CPU temperature", 72, "72 °C · slows at 75, resumes at 65", colour="amber")
    bar_row(c, 150, "Card read", 90, "362 of ~400 MB/s expected")
    bar_row(c, 200, "Vault write", 85, "340 of ~400 MB/s expected", colour="green")
    c.text(20, 252, "Fan on · USB 3 · 0 power dips · up 6 h", 11, fill="muted")
    c.text(RX0 + 12, 50, "Rig", 11, "SemiBold", fill="muted")
    for i, (k, v) in enumerate([("CPU", "38%"), ("Memory", "1.1 GB"), ("Boot card", "12%"),
                                ("Flight", "off"), ("Zone", "IST")]):
        c.text(RX0 + 12, 70 + i * 24, k, 11, fill="muted")
        c.text(RX1 - 12, 70 + i * 24, v, 11.5, "SemiBold", anchor="ra")
    nav(c, "Menu")
    return c.final()


def s19_location():
    c = shell(Canvas())
    title(c, "LOCATION", "Tadoba · Moharli gate", "Session 06:15 · 341 photos")
    rows = [("Source", "GPS logger track"), ("Matched", "338 of 341"), ("Unmatched", "3 · no point in 2 min"),
            ("Camera clock", "+42 s (Z 8)")]
    for i, (k, v) in enumerate(rows):
        c.text(20, 124 + i * 24, k, 11.5, fill="muted")
        c.text(120, 124 + i * 24, v, 12, "SemiBold")
    logger_line(c, 230, "Logger · synced 14:05 · 3,600 points")
    button(c, 50, 92, "place", "Pick place")
    button(c, 98, 140, "schedule", "Fix clock")
    button(c, 146, 188, "replay", "Re-match")
    nav(c, "Menu")
    return c.final()


def s20_menu():
    c = shell(Canvas(), alerts=2)
    c.text(20, 50, "MENU", 11, "Bold", fill="muted")
    items = [("photos", "Photos"), ("history", "History"), ("bell", "Alerts  2"), ("memory", "System"),
             ("replay", "Re-verify"), ("place", "Sync logger"), ("settings", "Settings"), ("flight", "Flight")]
    for i, (ic, t) in enumerate(items):
        x = 16 + (i % 2) * 138
        y = 70 + (i // 2) * 50
        greyed = t == "Re-verify"
        c.rect(x, y, x + 130, y + 42, "surface2", r=10)
        c.icon(x + 10, y + 11, ic, 18, fill="muted" if greyed else "text")
        c.text(x + 36, y + 13, t, 12, "SemiBold", fill="muted" if greyed else "text")
    c.text(20, 274, "Re-verify needs the card in", 10, fill="muted")
    c.text(RX0 + 12, 50, "Apps", 11, "SemiBold", fill="muted")
    c.text(RX0 + 12, 68, "Photos 1.0 · OK", 10.5)
    c.text(RX0 + 12, 86, "GPS logger 0.3 · OK", 10.5)
    c.text(RX0 + 12, 104, "Review 0.1 · not loaded", 10.5, fill="muted")
    c.icon(RX0 + 12, 130, "info", 15, fill="muted")
    c.text(RX0 + 32, 131, "About · v2.0", 10.5, fill="muted")
    nav(c, "Menu")
    return c.final()


def s21_settings():
    c = shell(Canvas())
    title(c, "SETTINGS", "View only", "Edit on the config page over SSH")
    rows = [("Users", "Akilan, Son"), ("Vault reserve", "10 GB"), ("Idle shutdown", "15 min"),
            ("Vault check", "02:00 – 04:00"), ("Shot checks", "on · thresholds v3"), ("Bluetooth", "off")]
    for i, (k, v) in enumerate(rows):
        c.text(20, 124 + i * 24, k, 11.5, fill="muted")
        c.text(SPLIT - 14, 124 + i * 24, v, 12, "SemiBold", anchor="ra")
    c.icon(RX0 + 12, 52, "info", 16, fill="muted")
    c.text(RX0 + 12, 76, "Config page:", 10.5, fill="muted")
    c.text(RX0 + 12, 92, "ssh -L 8080 →", 10.5, fill="muted")
    c.text(RX0 + 12, 108, "localhost:8080", 10.5, "SemiBold")
    nav(c, "Menu")
    return c.final()


SCREENS = [
    ("S01-home", s01_home), ("S02-insert-vault", s02_insert_vault), ("S03-question", s03_question),
    ("S04-copying-locked", s04_copying), ("S05-card-done", s05_card_done), ("S06-reverify", s06_reverify),
    ("S07-verified", s07_verified), ("S08-failed", s08_failed), ("S09-vault-full", s09_vault_full),
    ("S10-sessions", s10_sessions), ("S11-grid", s11_grid), ("S12-viewer", s12_viewer),
    ("S13-history", s13_history), ("S14-alerts", s14_alerts), ("S15-shutdown", s15_shutdown),
    ("S16-fallback", s16_fallback), ("S17-review-later", s17_review), ("S18-system", s18_system),
    ("S19-location-later", s19_location), ("S20-menu", s20_menu), ("S21-settings", s21_settings),
]


def sheet(imgs, path, cols=3):
    pad, label = 18, 26
    rows = (len(imgs) + cols - 1) // cols
    sh = Image.new("RGB", (cols * (W + pad) + pad, rows * (H + pad + label) + pad), (228, 231, 236))
    d = ImageDraw.Draw(sh)
    lf = ImageFont.truetype(INTER.format("SemiBold"), 15)
    for i, (name, img) in enumerate(imgs):
        x = pad + (i % cols) * (W + pad)
        y = pad + (i // cols) * (H + pad + label)
        d.text((x, y), name, font=lf, fill=(40, 44, 52))
        sh.paste(img, (x, y + label))
    sh.save(path)


def main():
    os.makedirs(OUT, exist_ok=True)
    imgs = []
    for name, fn in SCREENS:
        img = fn()
        img.save(os.path.join(OUT, f"{name}.png"))
        imgs.append((name, img))
    sheet(imgs[:9], os.path.join(OUT, "sheet-1-backup.png"))
    sheet(imgs[9:15], os.path.join(OUT, "sheet-2-browse.png"))
    sheet(imgs[15:], os.path.join(OUT, "sheet-3-system.png"))
    print(f"wrote {len(imgs)} screens to {OUT}")


if __name__ == "__main__":
    main()
