"""History (S13): backups and re-verifies, today or the whole trip (boot card record)."""

import time

from ogbpi_screen import kit
from ogbpi_screen.model import day_label, hm

COLOURS = {"verified": "green", "reverified": "green", "card_degrading": "amber", "new_files": "amber",
           "incomplete": "amber", "failed": "red", "refused": "red"}


class App:
    def __init__(self, api):
        self.api = api
        self.today = True
        self.page = 0

    def opened(self, **kw):
        self.page = 0

    def draw(self, c):
        hist = self.api.status.get("history") or []
        if self.today:
            start = time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))
            hist = [h for h in hist if h.get("at", 0) >= start]
        vc = (self.api.status.get("vault_check") or {}).get("last")
        kit.title(c, "HISTORY", "Runs", f"{'Today' if self.today else 'Whole trip'} · {len(hist)} runs")
        rows = []
        for h in hist[self.page * 5:self.page * 5 + 5]:
            res = h.get("result", "")
            what = "Re-verify" if h.get("kind") == "reverify" else (h.get("label") or "card")
            n = h.get("copied") if h.get("kind") == "backup" else h.get("files")
            right = f"{n if n is not None else ''} · {res.replace('_', ' ')}" if res != "failed" else \
                f"{h.get('failed', 0)} failed"
            when = hm(h.get("at")) if self.today else f"{day_label(h.get('at'))} {hm(h.get('at'))}"
            rows.append((f"{when} {what}", right, COLOURS.get(res, "muted")))
        if vc and self.page == 0 and len(rows) < 5:
            bad = len(vc.get("damaged") or [])
            rows.append((f"{hm(vc.get('started'))} Vault check", f"{bad} damaged" if bad else
                         f"{kit.count(vc.get('ok', 0))} OK", "red" if bad else "green"))
        if not rows:
            c.text(20, 130, "Nothing yet", 12, fill="muted")
        kit.row_list(c, 124, rows)
        pages = max(1, (len(hist) + 4) // 5)
        if pages > 1:
            c.text(20, 278, f"Page {self.page + 1} of {pages}", 10.5, fill="muted")
        kit.button(c, 50, 92, "schedule", "Today", fill="blue" if self.today else "surface2",
                   action=("app", "today", True))
        kit.button(c, 98, 140, "history", "Whole trip", fill="surface2" if self.today else "blue",
                   action=("app", "today", False))
        if pages > 1:
            kit.button(c, 146, 188, "next", "More", action=("app", "more"))
        self._pages = pages

    def tap(self, a):
        if a[0] == "today":
            self.today, self.page = a[1], 0
        elif a[0] == "more":
            self.page = (self.page + 1) % getattr(self, "_pages", 1)
