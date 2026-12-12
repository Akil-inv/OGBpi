"""Photos (S10 sessions, S11 grid, S12 viewer). Reads the vault only.

Never shows what isn't there: no vault → "No SSD"; every file is checked on the
vault before it is drawn; previews are keyed by path, size and time.
"""

import io
import os
import time

from PIL import Image

from ogbpi_screen import geotag, imagecheck, kit, marks, thumbs
from ogbpi_screen.kit import CX, RX0, RX1, SPLIT, H, W
from ogbpi_screen.model import day_label, hm, session_files, session_proof, sessions

ROWS = 6
GRID = 16
# What the image checks say, as a badge: (text, fill, text colour). First that applies.
BADGES = {"shake": ("SHAKE?", "amber", "dark"), "soft": ("SOFT", "amber", "dark"),
          "blown": ("BLOWN", "red", "text"), "dark": ("DARK", "surface2", "text"),
          "best": ("★ BEST", "green", "dark")}
ORDER = ["shake", "soft", "blown", "dark", "best"]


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
        self.all_files = []
        self.flagged_only = False
        self.flags = {}       # stem -> [flags] (image checks)
        self.img = {}         # stem -> measures
        self.places = {}      # stem -> [lat, lon, gap]
        self.marks = {}       # stem -> keep | reject
        self.zoom = None      # (name, level, image) while zoomed in
        self.zoom_level = 100
        self.zoom_at = (0.5, 0.5)  # centre of the view, as a share of the photo
        self.img_done = 0
        self.bursts = {}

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
        return self.mode in ("viewer", "zoom")

    # ---- checks and marks of the open session -------------------------------------------

    def load_session_checks(self):
        d = self.api.checks_dir()
        chk = self.api.check_of(self.session) or {}
        img = imagecheck.load(d, self.session) if d else None
        geo = geotag.load(d, self.session) if d else None
        self.img = (img or {}).get("photos") or {}
        self.img_done = sum(1 for m in self.img.values() if m)
        self.flags = imagecheck.flags(img, chk.get("burst_stems")) if img else {}
        self.places = (geo or {}).get("places") or {}
        self.bursts = {s: b for b in chk.get("burst_stems") or [] for s in b}
        self.marks = marks.load(self.marks_root(), self.api.vault_id, self.session)
        self.apply_filter()

    def marks_root(self):
        return os.path.join(self.api.data_dir, "marks")

    def apply_filter(self):
        keep = self.files[self.index] if self.files and self.index < len(self.files) else None
        if self.flagged_only:
            self.files = [n for n in self.all_files
                          if any(f != "best" for f in self.flags.get(stem(n), []))]
        else:
            self.files = list(self.all_files)
        self.index = self.files.index(keep) if keep in self.files else 0

    def mark(self, name, value):
        marks.toggle(self.marks, stem(name), value)
        self.save_marks()

    def save_marks(self):
        try:
            marks.save(self.marks_root(), self.api.vault_id, self.session, self.marks)
        except OSError as e:
            self.api.alert(f"Mark not saved: {e}")
            return
        self.api.review_sync(self.session)  # onto the vault as a review note (append-only)

    def soft_in_burst(self, name):
        """The other frames of this photo's burst flagged soft or shake (never the best)."""
        b = self.bursts.get(stem(name)) or []
        return [s for s in b if s != stem(name) and {"soft", "shake"} & set(self.flags.get(s, []))]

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
        self.marks = marks.load(self.marks_root(), self.api.vault_id, self.session)  # the phone may mark too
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
            fl = self.flags.get(stem(name), [])
            for f in ORDER:
                if f in fl:
                    text, fill, fg = BADGES[f]
                    tw2 = 7 + 5.6 * len(text)
                    c.rect(x + 3, y + 3, x + 3 + tw2, y + 16, fill, r=5)
                    c.text(x + 3 + tw2 / 2, y + 4, text, 7.5, "Bold", fill=fg, anchor="ma")
                    break
            m = self.marks.get(stem(name))
            if m == marks.REJECT:
                c.shade(x, y, x + tw, y + th)
                c.icon(x + tw - 20, y + th - 20, "close", 16, fill="red")
            elif m == marks.KEEP:
                c.icon(x + tw - 20, y + th - 20, "check", 16, fill="green")
            c.tap(x, y, x + tw, y + th, ("app", "view", self.page * GRID + k))
        c.text(20, 268, self.checks_line(chk), 10.5, fill="muted", max_w=SPLIT - 90)
        c.text(SPLIT - 14, 268, f"{self.page + 1}/{pages}", 10.5, fill="muted", anchor="ra")
        if not n and self.flagged_only:
            c.text(20, 110, "Nothing flagged in this session", 12, fill="muted")
        kit.button(c, 46, 82, "back", "Sessions", action=("app", "sessions"))
        n_flag = sum(1 for f in self.flags.values() if any(x != "best" for x in f))
        kit.button(c, 88, 124, "warning" if not self.flagged_only else "photos",
                   "All photos" if self.flagged_only else f"Flagged ({n_flag})",
                   fill="sel" if self.flagged_only else "btn",
                   action=("app", "filter") if (n_flag or self.flagged_only) else None)
        if pages > 1:
            kit.button(c, 130, 166, "up", "Prev page", action=("app", "gpage", -1) if self.page > 0 else None)
            kit.button(c, 172, 206, "down", "Next page", action=("app", "gpage", 1) if self.page < pages - 1 else None)

    def checks_line(self, chk):
        """One line: what the shot checks found in this session (or that they haven't run yet)."""
        if not chk:
            return "Checks: not run yet"
        parts = []
        counts = {}
        for fl in self.flags.values():
            for f in fl:
                counts[f] = counts.get(f, 0) + 1
        for f, word in (("shake", "shake?"), ("soft", "soft"), ("blown", "blown"), ("dark", "dark")):
            if counts.get(f):
                parts.append(f"{counts[f]} {word}")
        total = len(imagecheck.stems(self.all_files))
        if total and self.img_done < total:
            parts.append(f"images {self.img_done}/{total}")
        if self.places:
            parts.append(f"{len(self.places)} placed")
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
        self.marks = marks.load(self.marks_root(), self.api.vault_id, self.session)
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
        self.draw_findings(c, name, bar - 24)
        # Tapping the left or right half of the photo also steps.
        c.tap(0, 60, W / 2, bar - 48, ("app", "step", -1))
        c.tap(W / 2, 60, W, bar - 48, ("app", "step", 1))
        if n > 1:
            for x, ic, d in ((W - 160, "back", -1), (W - 50, "next", 1)):
                c.rect(x, bar + 6, x + 42, bar + 38, "btn", r=10, outline="btn_line")
                c.icon(x + 9, bar + 10, ic, 24)
                c.tap(x - 4, bar, x + 46, H, ("app", "step", d))
        c.rect(8, 8, 96, 44, "btn", r=12, outline="btn_line")
        c.icon(12, 14, "back", 22)
        c.text(34, 17, "Grid", 12.5, "SemiBold")
        c.tap(0, 0, 110, 56, ("app", "grid"))
        if im is not None:
            c.rect(104, 8, 170, 44, "btn", r=12, outline="btn_line")
            c.text(137, 17, "100%", 12.5, "SemiBold", anchor="ma")
            c.tap(100, 0, 174, 56, ("app", "zoom"))
        m = self.marks.get(stem(name))
        for x0, x1, value, ic, label in ((W - 196, W - 104, marks.KEEP, "check", "Keep"),
                                         (W - 98, W - 8, marks.REJECT, "close", "Reject")):
            on = m == value
            c.rect(x0, 8, x1, 44, "sel" if on else "btn", r=12, outline=None if on else "btn_line")
            fg = "dark" if on else "text"
            c.icon(x0 + 8, 15, ic, 20, fill=("green" if value == marks.KEEP else "red") if on else fg)
            c.text(x0 + 32, 17, label, 12.5, "SemiBold", fill=fg)
            c.tap(x0 - 3, 0, x1 + 3, 56, ("app", "mark", value))

    def draw_findings(self, c, name, y1):
        """One line above the proof: what the image checks and geotag say. Nothing if neither ran."""
        st = stem(name)
        fl = self.flags.get(st, [])
        parts = [BADGES[f][0] for f in ORDER if f in fl]
        m = self.img.get(st) or {}
        burst = [b for b in self.bursts.get(st) or [] if "sharp" in (self.img.get(b) or {})]
        where = " at the AF point" if m.get("af") else ""
        if "sharp" in m and len(burst) > 1:
            top = max(self.img[b]["sharp"] for b in burst)
            if "best" in fl:
                parts.append(f"sharpest of {len(burst)}")
            elif top and m["sharp"] < top:
                parts.append(f"{100 * m['sharp'] / top:.0f}% of the sharpest frame's detail")
        if m.get("edge"):  # full-size focus: about 2-3 px in focus
            soft = m["edge"] > imagecheck.SOFT_EDGE
            parts.append(f"edges {m['edge']:.1f} px{where}" + (", in focus 2-3" if soft else ""))
        elif where and parts:
            parts[-1] += where
        p = self.places.get(st)
        if p:
            parts.append(f"{p[0]:.5f}, {p[1]:.5f}")
        if not parts:
            return
        c.rect(0, y1 - 24, W, y1, (0, 0, 0))
        c.icon(10, y1 - 21, "place" if p and not fl else "tune", 16, fill="amber" if set(fl) - {"best"} else "muted")
        rest = self.soft_in_burst(name) if "best" in fl else []
        c.text(32, y1 - 19, " · ".join(parts), 10.5, fill=(230, 230, 230), max_w=W - 44 - (150 if rest else 0))
        if rest:
            undone = [s for s in rest if self.marks.get(s) != marks.REJECT]
            label = f"Reject {len(rest)} soft" if undone else f"{len(rest)} rejected"
            c.rect(W - 150, y1 - 23, W - 6, y1 - 1, "btn" if undone else "surface2", r=8,
                   outline="btn_line" if undone else None)
            c.text(W - 78, y1 - 19, label, 10.5, "SemiBold", fill="text" if undone else "muted", anchor="ma")
            if undone:
                c.tap(W - 154, y1 - 26, W, y1 + 2, ("app", "reject_soft"))

    def draw_zoom(self, c):
        """50% or 100%, starting at the focus point (or the sharpest part); drag to move."""
        name = self.files[self.index]
        if not self.zoom or self.zoom[0] != name or self.zoom[1] != self.zoom_level:
            self.zoom = (name, self.zoom_level, self.decode(name, self.zoom_level))
        im = self.zoom[2]
        bar = H - 44
        if im is not None:
            w, h = kit.s(W), kit.s(bar)
            cx, cy = self.zoom_at
            x0 = int(min(max(cx * im.width - w / 2, 0), max(0, im.width - w)))
            y0 = int(min(max(cy * im.height - h / 2, 0), max(0, im.height - h)))
            # Where the view really is (clamped at the edges), so a drag starts from there.
            self.zoom_at = ((x0 + w / 2) / im.width, (y0 + h / 2) / im.height)
            c.paste(im.crop((x0, y0, x0 + w, y0 + h)), 0, 0, W, bar, r=0)
        else:
            c.text(W / 2, 140, "No full-size preview in this file", 14, "SemiBold", fill="muted", anchor="ma")
        c.rect(0, bar, W, H, (0, 0, 0))
        c.rect(8, bar + 6, 96, bar + 38, "btn", r=10, outline="btn_line")
        c.icon(12, bar + 10, "back", 22)
        c.text(34, bar + 13, "Back", 12.5, "SemiBold")
        c.tap(0, bar, 104, H, ("app", "unzoom"))
        for x0, lv in ((W - 168, 50), (W - 86, 100)):
            on = self.zoom_level == lv
            c.rect(x0, bar + 6, x0 + 78, bar + 38, "sel" if on else "btn", r=10, outline=None if on else "btn_line")
            c.text(x0 + 39, bar + 13, f"{lv}%", 12.5, "SemiBold", fill="dark" if on else "text", anchor="ma")
            c.tap(x0 - 3, bar, x0 + 81, H, ("app", "zoomlevel", lv))
        c.text(112, bar + 15, "drag to move", 11, fill=(200, 200, 200))

    def decode(self, name, level):
        """The full-size preview at 100% or 50% (libjpeg decodes at half size directly)."""
        path = os.path.join(self.vault(), self.session, name)
        try:
            data = thumbs.preview_bytes(path)
            if not data:
                return None
            im = Image.open(io.BytesIO(data))
            if level == 50:
                im.draft("RGB", (im.width // 2, im.height // 2))
            return im.convert("RGB")
        except (OSError, ValueError, MemoryError):
            return None

    def drag(self, x0, y0, x1, y1):
        """Move the zoomed photo with the finger. True if it moved."""
        if self.mode != "zoom" or not self.zoom or self.zoom[2] is None:
            return False
        im = self.zoom[2]
        cx, cy = self.zoom_at
        sc = kit.s(1)
        self.zoom_at = (cx - (x1 - x0) * sc / im.width, cy - (y1 - y0) * sc / im.height)
        return True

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
            self.all_files = session_files(self.vault(), self.session)
            self.files = list(self.all_files)
            self.index = 0
            self.proof = session_proof(self.vault(), self.session)
            self.card = ss[a[1]]["card"]
            self.copied_at = ss[a[1]]["at"]
            self.page = 0
            self.mode = "grid"
            self.load_session_checks()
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
        elif what == "filter":
            self.flagged_only = not self.flagged_only
            self.apply_filter()
            self.page = 0
        elif what == "mark" and self.files:
            self.mark(self.files[self.index], a[1])
        elif what == "reject_soft" and self.files:
            name = self.files[self.index]
            for s in self.soft_in_burst(name):
                self.marks[s] = marks.REJECT
            self.marks[stem(name)] = marks.KEEP  # the best frame is kept, never rejected
            self.save_marks()
        elif what == "zoom":
            box = (self.img.get(stem(self.files[self.index])) or {}).get("box") if self.files else None
            self.zoom_at = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2) if box else (0.5, 0.5)
            self.zoom_level = 100
            self.mode = "zoom"
        elif what == "zoomlevel":
            self.zoom_level = a[1]
        elif what == "unzoom":
            self.mode = "viewer"


def stem(name):
    return os.path.splitext(name)[0]
