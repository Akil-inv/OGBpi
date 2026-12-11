"""Photos (S10 sessions, S11 grid, S12 viewer). Reads the vault only.

Never shows what isn't there: no vault → "No SSD"; every file is checked on the
vault before it is drawn; previews are keyed by path, size and time.
"""

import os
import time

from ogbpi_screen import kit
from ogbpi_screen.kit import CX, RX0, RX1, SPLIT, H, W
from ogbpi_screen.model import day_label, hm, session_files, session_proof, sessions

ROWS = 6
GRID = 16


class App:
    def __init__(self, api):
        self.api = api
        self.mode = "sessions"
        self.sel = 0
        self.page = 0
        self.session = None
        self.files = []
        self.index = 0
        self._cache = (None, 0, [])

    # ---- data ----------------------------------------------------------------------

    def vault(self):
        v = self.api.status.get("vault")
        return v.get("path") if v else None

    def sessions(self):
        vp = self.vault()
        if not vp:
            return []
        try:
            mt = os.stat(os.path.join(vp, "DUMPS")).st_mtime_ns
        except OSError:
            return []
        if self._cache[0] != vp or self._cache[1] != mt or time.time() % 30 < 0.3:
            self._cache = (vp, mt, sessions(vp))
        return self._cache[2]

    def opened(self, **kw):
        self.mode = "sessions"

    def status_lines(self):
        return []

    # ---- drawing ----------------------------------------------------------------------

    @property
    def fullscreen(self):
        return self.mode == "viewer"

    def draw(self, c):
        if not self.vault():
            kit.title(c, "PHOTOS", "No SSD", "Connect the vault to browse")
            c.icon(CX, 62, "vault", 40, fill="line", anchor="ma")
            return
        getattr(self, "draw_" + self.mode)(c)

    def draw_sessions(self, c):
        ss = self.sessions()
        if not ss:
            kit.title(c, "PHOTOS", "No sessions yet", "Back up a card first")
            return
        total = sum(s["files"] or 0 for s in ss)
        c.text(20, 50, f"SESSIONS · {len(ss)} · {kit.count(total)} files", 11, "Bold", fill="muted")
        self.sel = min(self.sel, len(ss) - 1)
        self.page = self.sel // ROWS
        start = self.page * ROWS
        rows = []
        for i, s in enumerate(ss[start:start + ROWS]):
            label = f"{day_label(s['at'])} {hm(s['at'])} · {s['owner']}"
            right = f"{s['files'] if s['files'] is not None else '…'} · {s['card'][:10]}"
            rows.append((label, right, "green" if s["owner"] != "Unassigned" else "amber",
                         ("app", "pick", start + i)))
        kit.row_list(c, 74, rows, step=30, sel=self.sel - start)
        pages = (len(ss) + ROWS - 1) // ROWS
        if pages > 1:
            c.text(20, 262, f"Page {self.page + 1} of {pages}", 10.5, fill="muted")
            c.icon(200, 256, "up", 22, fill="text" if self.page else "muted")
            c.icon(240, 256, "down", 22, fill="text" if self.page < pages - 1 else "muted")
            c.tap(190, 250, 228, 284, ("app", "page", -1))
            c.tap(232, 250, 270, 284, ("app", "page", 1))
        s = ss[self.sel]
        c.text(RX0 + 12, 50, f"{hm(s['at'])} · {s['card']}", 11, "SemiBold", fill="muted", max_w=RX1 - RX0 - 20)
        files = session_files(self.vault(), s["rel"])
        im = self.api.thumb(os.path.join(self.vault(), s["rel"], files[0])) if files else None
        if im is not None:
            c.paste(im, RX0 + 8, 66, RX1 - RX0 - 16, 52, r=8)
        else:
            c.rect(RX0 + 8, 66, RX1 - 8, 118, "surface2", r=8)
            c.icon(CX, 80, "image", 22, fill="muted", anchor="ma")
        c.tap(RX0 + 8, 66, RX1 - 8, 118, ("app", "open", self.sel))
        users = self.api.status.get("users") or []
        y = 124
        for u in users[:3]:
            on = u == s["owner"]
            c.rect(RX0 + 6, y, RX1 - 6, y + 24, "sel" if on else "btn", r=8, outline=None if on else "btn_line")
            fg = "dark" if on else "text"
            c.icon(RX0 + 12, y + 3, "check" if on else "person", 16, fill=fg)
            c.text(RX0 + 34, y + 5, u, 11.5, "SemiBold", fill=fg, max_w=RX1 - RX0 - 46)
            c.tap(RX0 + 6, y, RX1 - 6, y + 24, ("app", "owner", s["rel"], u))
            y += 28

    def draw_grid(self, c):
        vp = self.vault()
        n = len(self.files)
        pages = max(1, (n + GRID - 1) // GRID)
        self.page = max(0, min(self.page, pages - 1))
        owner = self.api.owner_of(self.session) or "Unassigned"
        c.text(20, 50, f"{self.session.split('/')[-1][:16]} · {owner} · {n}", 12, "SemiBold", fill="muted",
               max_w=SPLIT - 34)
        tw, th, g = 64, 43, 5
        chk = self.api.check_of(self.session) or {}
        bursts = {first: n for first, n in chk.get("bursts") or []}
        mf = set(chk.get("manual_focus") or [])
        for k, name in enumerate(self.files[self.page * GRID:(self.page + 1) * GRID]):
            x = 16 + (k % 4) * (tw + g)
            y = 70 + (k // 4) * (th + g)
            im = self.api.thumb(os.path.join(vp, self.session, name))
            if im is not None:
                c.paste(im, x, y, tw, th, r=5)
            else:
                c.rect(x, y, x + tw, y + th, "surface2", r=5)
                c.text(x + tw / 2, y + 15, os.path.splitext(name)[1][1:4].upper(), 9, fill="muted", anchor="ma")
            if name in bursts:  # first frame of a burst
                c.rect(x + 3, y + th - 17, x + 34, y + th - 3, (0, 0, 0), r=6)
                c.text(x + 18, y + th - 16, f"×{bursts[name]}", 9.5, "SemiBold", anchor="ma")
            if name in mf:
                c.rect(x + tw - 24, y + 3, x + tw - 3, y + 17, "amber", r=6)
                c.text(x + tw - 13, y + 4, "MF", 8.5, "Bold", fill="dark", anchor="ma")
            c.tap(x, y, x + tw, y + th, ("app", "view", self.page * GRID + k))
        c.text(20, 268, self.checks_line(chk), 10.5, fill="muted", max_w=SPLIT - 90)
        c.text(SPLIT - 14, 268, f"{self.page + 1}/{pages}", 10.5, fill="muted", anchor="ra")
        kit.button(c, 50, 92, "back", "Sessions", action=("app", "sessions"))
        if pages > 1:
            kit.button(c, 98, 140, "up", "Prev page", action=("app", "gpage", -1) if self.page > 0 else None)
            kit.button(c, 146, 188, "down", "Next page", action=("app", "gpage", 1) if self.page < pages - 1 else None)

    @staticmethod
    def checks_line(chk):
        """One line: what the shot checks found in this session (or that they haven't run yet)."""
        if not chk:
            return "Checks: not run yet"
        parts = []
        for key, word in (("manual_focus", "manual focus"), ("jpeg_only", "JPEG only")):
            if chk.get(key):
                parts.append(f"{len(chk[key])} {word}")
        if chk.get("clock_ahead_s"):
            parts.append("camera clock ahead")
        if chk.get("bursts"):
            parts.append(f"{len(chk['bursts'])} burst{'s' if len(chk['bursts']) != 1 else ''}")
        return "Checks: " + (" · ".join(parts) if parts else "nothing found")

    def draw_viewer(self, c):
        vp = self.vault()
        name = self.files[self.index]
        path = os.path.join(vp, self.session, name)
        im = self.api.thumb(path, "view")
        if im is not None:
            c.paste(im, 0, 0, W, H, r=0)
        else:
            c.text(W / 2, 140, "No preview for this file" if os.path.exists(path) else "File not on the vault",
                   14, "SemiBold", fill="muted", anchor="ma")
        # Bottom bar: name and time, then ‹ n / N ›. Nothing is ever drawn over it.
        bar = H - 44
        c.rect(0, bar, W, H, (0, 0, 0))
        when = time.strftime("%H:%M", time.localtime(os.stat(path).st_mtime)) if os.path.exists(path) else ""
        c.text(12, bar + 15, f"{os.path.basename(name)} · {when}", 11.5, fill=(220, 220, 220), max_w=W - 190)
        n = len(self.files)
        c.text(W - 76, bar + 15, f"{self.index + 1} / {n}", 11.5, "SemiBold", anchor="ma")
        self.draw_proof(c, name, bar)
        # Tapping the left or right half of the photo also steps.
        c.tap(0, 60, W / 2, bar, ("app", "step", -1))
        c.tap(W / 2, 60, W, bar, ("app", "step", 1))
        if n > 1:
            for x, ic, d in ((W - 160, "back", -1), (W - 50, "next", 1)):
                c.rect(x, bar + 6, x + 42, bar + 38, "btn", r=10, outline="btn_line")
                c.icon(x + 9, bar + 10, ic, 24)
                c.tap(x - 4, bar, x + 46, H, ("app", "step", d))
        c.rect(8, 8, 96, 44, "btn", r=12, outline="btn_line")
        c.icon(12, 14, "back", 22)
        c.text(34, 17, "Grid", 12.5, "SemiBold")
        c.tap(0, 0, 110, 56, ("app", "grid"))

    def draw_proof(self, c, name, bar):
        """One line above the bar: what the backup recorded for this photo (never more than it knows)."""
        hashes, damaged = getattr(self, "proof", ({}, {}))
        if name in damaged:
            text, colour, ic = f"Damaged copy · found {day_label(damaged[name].get('at'))}: on the recon list", \
                "red", "error"
        elif name in hashes:
            vc = (self.api.status.get("vault_check") or {}).get("last") or {}
            if vc.get("complete") and vc.get("started", 0) > getattr(self, "copied_at", 0):
                check = f"vault check {day_label(vc['started'])} {hm(vc['started'])} OK"
            else:
                check = "not re-checked yet"
            text, colour, ic = f"Proven · xxh128 {hashes[name][:8]}… · card {getattr(self, 'card', '')} · {check}", \
                "green", "check"
        else:
            text, colour, ic = "No proof record for this file", "amber", "warning"
        c.rect(0, bar - 24, W, bar, (0, 0, 0))
        c.icon(10, bar - 21, ic, 16, fill=colour)
        c.text(32, bar - 19, text, 10.5, fill=(230, 230, 230), max_w=W - 44)

    # ---- taps ------------------------------------------------------------------------------

    def tap(self, a):
        what = a[0]
        ss = self.sessions()
        if what == "pick":
            if a[1] == self.sel:
                return self.tap(("open", a[1]))
            self.sel = a[1]
        elif what == "page":
            self.sel = max(0, min(len(ss) - 1, (self.page + a[1]) * ROWS))
        elif what == "open" and ss:
            self.session = ss[a[1]]["rel"]
            self.files = session_files(self.vault(), self.session)
            self.proof = session_proof(self.vault(), self.session)
            self.card = ss[a[1]]["card"]
            self.copied_at = ss[a[1]]["at"]
            self.page = 0
            self.mode = "grid"
        elif what == "owner":
            r = self.api.call("set-owner", session=a[1].split("/", 1)[-1], user=a[2])
            if not r.get("ok"):
                self.api.alert(r.get("error", "owner not set"))
            self._cache = (None, 0, [])
        elif what == "gpage":
            self.page += a[1]
        elif what == "sessions":
            self.mode = "sessions"
        elif what == "view":
            if a[1] < len(self.files):
                self.index = a[1]
                self.mode = "viewer"
        elif what == "step":
            self.index = (self.index + a[1]) % max(1, len(self.files))
        elif what == "grid":
            self.page = self.index // GRID
            self.mode = "grid"
