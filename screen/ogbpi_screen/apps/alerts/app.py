"""Alerts (S14): warnings with what to do. Alerts never change green / red.

Amber alerts can be dismissed; red and pinned ones (Test bed, clock not set) stay
until their cause is gone. Failed
files are not alerts: they stay on the card's recon list until copied.
"""

from ogbpi_screen import kit
from ogbpi_screen.kit import RX0, SPLIT


class App:
    def __init__(self, api):
        self.api = api
        self.sel = 0
        self.page = 0

    def items(self):
        st = self.api.status
        out = []
        for name, comp in (st.get("health") or {}).items():
            if comp.get("state") in ("FAILED", "DEGRADED"):
                out.append({"level": "red" if comp["state"] == "FAILED" else "amber",
                            "text": f"{name.title()} {comp['state'].lower()}", "detail": comp.get("reason", ""),
                            "kind": "health"})
        for a in reversed(st.get("alerts") or []):
            out.append(dict(a, kind="core"))
        for i, a in enumerate(self.api.local_alerts):
            out.append(dict(a, kind="local", idx=i))
        return out

    def draw(self, c):
        items = self.items()
        kit.title(c, "ALERTS", f"{len(items)} to look at" if items else "All clear")
        self.sel = min(self.sel, max(0, len(items) - 1))
        start = (self.sel // 3) * 3
        for k, a in enumerate(items[start:start + 3]):
            y = 100 + k * 58
            lvl = a.get("level", "amber")
            sel = start + k == self.sel
            c.rect(16, y, SPLIT - 10, y + 52, f"{lvl}_bg", r=12, outline="text" if sel else None)
            c.icon(26, y + 8, "error" if lvl == "red" else "warning", 17, fill=lvl)
            text = a.get("text", "")
            c.text(50, y + 8, text, 11.5, "SemiBold", fill=lvl, max_w=SPLIT - 70)
            detail = a.get("detail") or (text[60:] if len(text) > 60 else "")
            c.text(50, y + 29, detail, 10, fill="amber_soft" if lvl == "amber" else "red_soft", max_w=SPLIT - 70)
            c.tap(16, y, SPLIT - 10, y + 52, ("app", "sel", start + k))
        if len(items) > 3:
            c.text(20, 282, f"{self.sel + 1} of {len(items)} · tap Next for more", 10, fill="muted")
        else:
            c.text(20, 282, "Alerts never change green / red", 10.5, fill="muted")
        cur = items[self.sel] if items else None
        can = cur and cur.get("level") == "amber" and cur["kind"] in ("core", "local") and not cur.get("pinned")
        kit.button(c, 50, 92, "check", "Dismiss", fill="surface2", fg="text" if can else "muted",
                   action=("app", "dismiss") if can else None)
        if len(items) > 1:
            kit.button(c, 98, 140, "next", "Next", action=("app", "next"))
        if cur and not can:
            c.text(RX0 + 12, 150, "Stays until", 10, fill="muted")
            c.text(RX0 + 12, 164, "the cause is fixed", 10, fill="muted")

    def tap(self, a):
        items = self.items()
        if a[0] == "sel":
            self.sel = a[1]
        elif a[0] == "next" and items:
            self.sel = (self.sel + 1) % len(items)
        elif a[0] == "dismiss" and items:
            cur = items[self.sel]
            if cur["kind"] == "core":
                r = self.api.call("dismiss", id=cur["id"])
                if not r.get("ok"):
                    self.api.alert(r.get("error", "not dismissed"))
            elif cur["kind"] == "local":
                self.api.dismiss_local(cur["idx"])
