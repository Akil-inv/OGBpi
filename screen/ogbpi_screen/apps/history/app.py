"""History (S13): runs by day (the last 200 on the boot card), then one day's runs.

A trip of two weeks is about three pages of days, so nothing is more than a few
taps away. Prev and Next stop at the ends: no going round in circles.
"""

import time

from ogbpi_screen import kit
from ogbpi_screen.model import day_label, hm

COLOURS = {"verified": "green", "reverified": "green", "card_degrading": "amber", "new_files": "amber",
           "incomplete": "amber", "failed": "red", "refused": "red"}
RANK = {"green": 0, "muted": 0, "amber": 1, "red": 2}
ROWS = 5


def day_of(ts):
    return time.strftime("%Y-%m-%d", time.localtime(ts or 0))


class App:
    def __init__(self, api):
        self.api = api
        self.day = None  # None: list of days
        self.page = 0

    def opened(self, **kw):
        self.day, self.page = None, 0

    def days(self, hist):
        out = {}
        for h in hist:
            d = out.setdefault(day_of(h.get("at")), {"at": h.get("at", 0), "cards": 0, "files": 0, "worst": "green"})
            if h.get("kind") == "backup":
                d["cards"] += 1
                d["files"] += h.get("copied") or 0
            col = COLOURS.get(h.get("result", ""), "muted")
            if RANK[col] > RANK[d["worst"]]:
                d["worst"] = col
        return sorted(out.items(), reverse=True)

    def draw(self, c):
        hist = sorted(self.api.status.get("history") or [], key=lambda h: h.get("at", 0), reverse=True)
        if self.day is None:
            days = self.days(hist)
            kit.title(c, "HISTORY", "By day", f"{len(days)} day{'s' if len(days) != 1 else ''} · "
                                                 f"{sum(d['cards'] for _, d in days)} cards")
            items = days
        else:
            items = [h for h in hist if day_of(h.get("at")) == self.day]
            kit.title(c, "HISTORY", day_label(items[0]["at"]) if items else self.day, f"{len(items)} runs")
        pages = max(1, (len(items) + ROWS - 1) // ROWS)
        self.page = max(0, min(self.page, pages - 1))
        rows = []
        for i, it in enumerate(items[self.page * ROWS:(self.page + 1) * ROWS]):
            if self.day is None:
                key, d = it
                n = d["cards"]
                rows.append((day_label(d["at"]), f"{n} card{'s' if n != 1 else ''} · {kit.count(d['files'])} files",
                             d["worst"], ("app", "day", key)))
            else:
                res = it.get("result", "")
                what = "Re-verify" if it.get("kind") == "reverify" else (it.get("label") or "card")
                n = it.get("copied") if it.get("kind") == "backup" else it.get("files")
                right = f"{it.get('failed', 0)} failed" if res == "failed" else \
                    f"{n if n is not None else ''} · {res.replace('_', ' ')}"
                rows.append((f"{hm(it.get('at'))} {what}", right, COLOURS.get(res, "muted")))
        if not rows:
            c.text(20, 130, "Nothing yet", 12, fill="muted")
        kit.row_list(c, 124, rows)
        vc = (self.api.status.get("vault_check") or {}).get("last")
        if vc and self.day is None:
            bad = len(vc.get("damaged") or [])
            kit.info_line(c, 274, "error" if bad else "check",
                          f"Vault check {hm(vc.get('started'))} · " +
                          (f"{bad} damaged" if bad else f"{kit.count(vc.get('ok', 0))} OK"), "red" if bad else "green")
        elif pages > 1:
            c.text(20, 278, f"Page {self.page + 1} of {pages}", 10.5, fill="muted")
        if pages > 1 and self.day is None:
            c.text(kit.SPLIT - 14, 278, f"{self.page + 1}/{pages}", 10.5, fill="muted", anchor="ra")
        y = 50
        if self.day is not None:
            kit.button(c, y, y + 42, "back", "All days", action=("app", "days"))
            y += 48
        if pages > 1:  # no page buttons when there is one page
            kit.button(c, y, y + 42, "up", "Prev page", action=("app", "page", -1) if self.page > 0 else None)
            kit.button(c, y + 48, y + 90, "down", "Next page",
                       action=("app", "page", 1) if self.page < pages - 1 else None)

    def tap(self, a):
        if a[0] == "day":
            self.day, self.page = a[1], 0
        elif a[0] == "days":
            self.day, self.page = None, 0
        elif a[0] == "page":
            self.page += a[1]
