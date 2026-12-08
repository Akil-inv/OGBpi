#!/usr/bin/env python3
"""Full-screen status app for the 2.8" DSI touch display.

Reads the status file the backup script updates and shows:
  * Ready: waiting for a card
  * progress: card label and ID, phase, a large bar, MB/s, time left, files
  * full green VERIFIED ... SAFE TO FORMAT, or full red FAILED - DO NOT FORMAT

The result stays up until the rig is unplugged. The backlight dims after
SCREEN_DIM_AFTER seconds on a result and wakes on touch. Buttons: History,
Re-verify this card, Shut down. There is deliberately no format or delete.

The backup never depends on this app: if it crashes, the copy and the LED
carry on. Requests (re-verify, shutdown) go through
/run/field-offload/requests/, handled by field-offload-request.service.
"""

import glob
import os
import sys
import time
import tkinter as tk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import foconfig  # noqa: E402

CONF = foconfig.load()
REQ_DIR = os.path.join(CONF["STATUS_DIR"], "requests")
DIM_AFTER = int(CONF.get("SCREEN_DIM_AFTER", "60") or 60)

BG = "#111111"
FG = "#f2f2f2"
GREEN = "#0a7d32"
RED = "#b3121b"
BLUE = "#2f9be8"
BUSY = ("starting", "copying", "verifying")


def request(name):
    try:
        with open(os.path.join(REQ_DIR, name), "w"):
            pass
        return True
    except OSError:
        return False


class Backlight:
    """Dims and restores the first backlight device, if it is writable."""

    def __init__(self):
        paths = glob.glob("/sys/class/backlight/*/brightness")
        self.path = paths[0] if paths else None
        self.full = None
        self.dimmed = False
        if self.path:
            try:
                with open(os.path.join(os.path.dirname(self.path), "max_brightness")) as f:
                    self.full = int(f.read())
            except (OSError, ValueError):
                self.path = None

    def _set(self, value):
        if not self.path:
            return
        try:
            with open(self.path, "w") as f:
                f.write(str(value))
        except OSError:
            self.path = None

    def dim(self):
        if not self.dimmed and self.full:
            self._set(max(1, self.full // 10))
            self.dimmed = True

    def wake(self):
        if self.dimmed and self.full:
            self._set(self.full)
            self.dimmed = False


class App:
    def __init__(self, root):
        self.root = root
        self.backlight = Backlight()
        self.last_touch = time.time()
        self.result_since = None
        self.view = "status"  # or "history"
        self.last_key = None

        root.title("On the GO Backup")
        root.configure(bg=BG, cursor="none")
        root.attributes("-fullscreen", True)
        root.bind("<Button-1>", self.on_touch, add="+")
        root.bind("<Escape>", lambda e: root.attributes("-fullscreen", False))

        self.W = root.winfo_screenwidth()
        self.H = root.winfo_screenheight()
        s = min(self.W, self.H)
        self.f_huge = ("DejaVu Sans", max(18, s // 11), "bold")
        self.f_big = ("DejaVu Sans", max(14, s // 17), "bold")
        self.f_mid = ("DejaVu Sans", max(11, s // 26))
        self.f_small = ("DejaVu Sans", max(9, s // 34))

        self.body = tk.Frame(root, bg=BG)
        self.body.pack(fill="both", expand=True)
        self.buttons = tk.Frame(root, bg=BG)
        self.buttons.pack(fill="x", side="bottom")
        for text, cmd in (("History", self.show_history),
                          ("Re-verify", self.confirm_reverify),
                          ("Shut down", self.confirm_shutdown)):
            tk.Button(self.buttons, text=text, command=cmd, font=self.f_mid,
                      bg="#333333", fg=FG, activebackground="#555555",
                      activeforeground=FG, relief="flat", height=2
                      ).pack(side="left", fill="x", expand=True, padx=2, pady=2)
        self.tick()

    # --- helpers -------------------------------------------------------------

    def clear(self, bg):
        for w in self.body.winfo_children():
            w.destroy()
        self.body.configure(bg=bg)

    def label(self, text, font, bg, fg=FG, **pack):
        lbl = tk.Label(self.body, text=text, font=font, bg=bg, fg=fg,
                       wraplength=int(self.W * 0.92), justify="center")
        lbl.pack(**({"pady": 4} | pack))
        return lbl

    def on_touch(self, _event):
        self.last_touch = time.time()
        self.backlight.wake()

    # --- views ---------------------------------------------------------------

    def render_status(self, st):
        state = st.get("state", "idle")
        card = ""
        if st.get("card_label"):
            card = f"{st.get('card_label')} · {st.get('card_id')}"

        if state == "success":
            self.clear(GREEN)
            self.label("VERIFIED ✔", self.f_huge, GREEN, pady=(self.H // 12, 4))
            self.label(st.get("message", ""), self.f_big, GREEN)
            self.label("SAFE TO FORMAT", self.f_huge, GREEN, pady=12)
            self.label(card, self.f_mid, GREEN)
            if st.get("warnings"):
                self.label(st["warnings"], self.f_small, GREEN, fg="#fff2a8")
        elif state == "failed":
            self.clear(RED)
            self.label("FAILED", self.f_huge, RED, pady=(self.H // 12, 4))
            self.label("DO NOT FORMAT", self.f_huge, RED, pady=8)
            self.label(st.get("message", ""), self.f_mid, RED, pady=8)
            self.label(card, self.f_small, RED)
        elif state in BUSY:
            self.clear(BG)
            self.label(card or "Card", self.f_mid, BG, pady=(self.H // 16, 4))
            self.label(st.get("phase") or "Working", self.f_big, BG)
            pct = max(0, min(100, int(st.get("percent") or 0)))
            bw, bh = int(self.W * 0.88), max(28, self.H // 12)
            bar = tk.Canvas(self.body, width=bw, height=bh, bg="#333333", highlightthickness=0)
            bar.pack(pady=10)
            bar.create_rectangle(0, 0, bw * pct // 100, bh, fill=BLUE, width=0)
            self.label(f"{pct}%", self.f_huge, BG)
            eta = int(st.get("eta_s") or 0)
            eta_txt = f"{eta // 60} min left" if eta >= 60 else f"{eta} s left"
            self.label(f"{st.get('mbps', 0)} MB/s · {eta_txt}", self.f_mid, BG)
            self.label(f"{st.get('files_done', 0)} / {st.get('files_total', 0)} files", self.f_mid, BG)
        else:
            self.clear(BG)
            self.label("Ready", self.f_huge, BG, pady=(self.H // 6, 8))
            self.label("Insert a card to start a backup", self.f_mid, BG)

    def show_history(self):
        self.view = "history"
        self.last_key = None
        self.clear(BG)
        self.label("Recent runs", self.f_big, BG)
        rows = foconfig.read_history(CONF, limit=8)
        if not rows:
            self.label("No runs recorded on this SSD yet", self.f_mid, BG)
        for r in rows:
            ok = r.get("result") == "VERIFIED"
            text = (f"{r.get('finished', '')[5:16]}  {r.get('card_label', '')}  "
                    f"{r.get('files_verified', '')}/{r.get('files_on_card', '')}")
            self.label(text, self.f_small, BG, fg="#4cd07d" if ok else "#ff6b6b", pady=1)
        tk.Button(self.body, text="Back", font=self.f_mid, command=self.back,
                  bg="#333333", fg=FG, relief="flat", height=2).pack(fill="x", pady=8)

    def back(self):
        self.view = "status"
        self.last_key = None

    def confirm(self, question, on_yes):
        self.view = "confirm"
        self.last_key = None
        self.clear(BG)
        self.label(question, self.f_big, BG, pady=(self.H // 8, 16))
        row = tk.Frame(self.body, bg=BG)
        row.pack(fill="x")
        tk.Button(row, text="Cancel", font=self.f_mid, command=self.back, bg="#333333",
                  fg=FG, relief="flat", height=2).pack(side="left", expand=True, fill="x", padx=4)
        tk.Button(row, text="Yes", font=self.f_mid, command=on_yes, bg=BLUE,
                  fg=FG, relief="flat", height=2).pack(side="left", expand=True, fill="x", padx=4)

    def confirm_reverify(self):
        st = foconfig.read_status(CONF)
        if st.get("state") in BUSY:
            return
        if not st.get("device"):
            self.flash("No card to re-verify")
            return
        self.confirm("Hash every file on this card again?", self.do_reverify)

    def do_reverify(self):
        self.back()
        if not request("reverify"):
            self.flash("Could not send the request")

    def confirm_shutdown(self):
        if foconfig.read_status(CONF).get("state") in BUSY:
            self.confirm("A backup is running. Shut down anyway?", self.do_shutdown)
        else:
            self.confirm("Shut down the rig?", self.do_shutdown)

    def do_shutdown(self):
        self.clear(BG)
        self.view = "off"
        self.label("Shutting down…\nUnplug when the screen goes dark.", self.f_big, BG,
                   pady=(self.H // 4, 0))
        if not request("shutdown"):
            os.system("systemctl poweroff")

    def flash(self, text):
        self.clear(BG)
        self.view = "confirm"
        self.label(text, self.f_big, BG, pady=(self.H // 4, 0))
        self.root.after(2000, self.back)

    # --- loop ----------------------------------------------------------------

    def tick(self):
        try:
            if self.view == "status":
                st = foconfig.read_status(CONF)
                key = tuple(sorted((k, str(v)) for k, v in st.items() if k not in ("updated", "cpu_temp_c")))
                if key != self.last_key:
                    self.render_status(st)
                    self.last_key = key
                    if st.get("state") in ("success", "failed"):
                        self.result_since = time.time()
                    else:
                        self.result_since = None
                        self.backlight.wake()
                if (self.result_since and time.time() - self.last_touch > DIM_AFTER
                        and time.time() - self.result_since > DIM_AFTER):
                    self.backlight.dim()
        finally:
            self.root.after(1000, self.tick)


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
