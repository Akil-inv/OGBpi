"""Photos (S10 sessions, S11 grid, S12 viewer). Reads the vault only.

Never shows what isn't there: no vault → "No SSD"; every file is checked on the
vault before it is drawn; previews are keyed by path, size and time.
"""

import os
import time

from ogbpi_screen import kit, thumbs
from ogbpi_screen.kit import CX, RX0, RX1, SPLIT, H, W
from ogbpi_screen.model import day_label, hm, session_files, sessions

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
        self.info = False  # viewer: photo details shown
        self._meta = {}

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
        for k, name in enumerate(self.files[self.page * GRID:(self.page + 1) * GRID]):
            x = 16 + (k % 4) * (tw + g)
            y = 70 + (k // 4) * (th + g)
            im = self.api.thumb(os.path.join(vp, self.session, name))
            if im is not None:
                c.paste(im, x, y, tw, th, r=5)
            else:
                c.rect(x, y, x + tw, y + th, "surface2", r=5)
                c.text(x + tw / 2, y + 15, os.path.splitext(name)[1][1:4].upper(), 9, fill="muted", anchor="ma")
            c.tap(x, y, x + tw, y + th, ("app", "view", self.page * GRID + k))
        c.text(20, 268, f"Page {self.page + 1} of {pages}", 10.5, fill="muted")
        kit.button(c, 50, 92, "back", "Sessions", action=("app", "sessions"))
        if pages > 1:
            kit.button(c, 98, 140, "up", "Prev page", action=("app", "gpage", -1) if self.page > 0 else None)
            kit.button(c, 146, 188, "down", "Next page", action=("app", "gpage", 1) if self.page < pages - 1 else None)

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
        # Tapping the left or right half of the photo also steps (not where the details panel is).
        c.tap(0, 60, W / 2, bar, ("app", "step", -1))
        c.tap(W / 2, 60, W, bar, ("app", "step", 1))
        if n > 1:
            for x, ic, d in ((W - 160, "back", -1), (W - 50, "next", 1)):
                c.rect(x, bar + 6, x + 42, bar + 38, "btn", r=10, outline="btn_line")
                c.icon(x + 9, bar + 10, ic, 24)
                c.tap(x - 4, bar, x + 46, H, ("app", "step", d))
        if self.info:
            self.draw_info(c, path)
        c.rect(W - 52, 8, W - 8, 44, "sel" if self.info else "btn", r=12, outline=None if self.info else "btn_line")
        c.icon(W - 41, 14, "close" if self.info else "info", 22, fill="dark" if self.info else "text")
        c.tap(W - 64, 0, W, 56, ("app", "info"))
        c.rect(8, 8, 96, 44, "btn", r=12, outline="btn_line")
        c.icon(12, 14, "back", 22)
        c.text(34, 17, "Grid", 12.5, "SemiBold")
        c.tap(0, 0, 110, 56, ("app", "grid"))

    def draw_info(self, c, path):
        """Details on the right: what the camera recorded, then what the rig knows."""
        if path not in self._meta:
            self._meta = {path: thumbs.meta(path) if os.path.exists(path) else {}}
        m = self._meta[path]
        expo = " · ".join(v for v in (m.get("shutter"), m.get("aperture"), m.get("iso")) if v)
        size = os.path.getsize(path) / 1e6 if os.path.exists(path) else None
        rows = [("Camera", m.get("camera")), ("Lens", m.get("lens")), ("Exposure", expo),
                ("Focal", m.get("focal")), ("Taken", m.get("taken")),
                ("Owner", self.api.owner_of(self.session) or "Unassigned"),
                ("Size", f"{size:.1f} MB" if size is not None else None)]
        rows = [(k, v) for k, v in rows if v]
        x0, y0 = W - 200, 56
        c.rect(x0, y0, W - 8, y0 + 14 + len(rows) * 28, (0, 0, 0), r=12)
        for i, (k, v) in enumerate(rows):
            y = y0 + 7 + i * 28
            c.text(x0 + 12, y, k, 9.5, fill="muted")
            c.text(x0 + 12, y + 12, v, 11, "SemiBold", max_w=200 - 24)
        if not m:
            c.text(x0 + 12, y0 + 14 + len(rows) * 28, "No camera details in this file", 9.5, fill="muted")
        c.tap(x0, y0, W - 8, y0 + 14 + len(rows) * 28, ("app", "noop"))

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
        elif what == "info":
            self.info = not self.info
        elif what == "grid":
            self.page = self.index // GRID
            self.mode = "grid"
