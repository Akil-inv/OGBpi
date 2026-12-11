"""System (S18 + S21): health on the left, the rig's settings on the right (view only)."""

from ogbpi_screen import kit
from ogbpi_screen.kit import RX0, RX1
from ogbpi_screen.screens import rate


class App:
    def __init__(self, api):
        self.api = api

    def draw(self, c):
        st = self.api.status
        sysd = st.get("system") or {}
        t = sysd.get("temp_c")
        thr = sysd.get("throttled")
        slowing = bool(thr and thr & 0x4)
        if t is None:
            head = "Temperature unknown"
        elif slowing:
            head = "Hot: slowing down"
        elif t >= 70:
            head = "Warm, full speed"
        else:
            head = "Cool, full speed"
        kit.title(c, "SYSTEM", head)
        tc = "red" if slowing else ("amber" if t and t >= 70 else "green")
        kit.bar_row(c, 100, "CPU temperature", min(100, t or 0), f"{t:.0f} °C · slows at 75, resumes at 65"
                    if t is not None else "no sensor", colour=tc, value=f"{t:.0f} °C" if t is not None else "?")
        run = st.get("run")
        if run:
            usb = run.get("card_usb_mbps")
            link = f" · USB {'3' if usb and usb >= 5000 else '2'}" if usb else ""
            kit.bar_row(c, 150, "Card read", min(100, rate(run, "read_bytes") / 4),
                        f"read from the card{link}", value=f"{rate(run, 'read_bytes'):.0f} MB/s")
            kit.bar_row(c, 200, "Vault proof", min(100, rate(run, "verified_bytes") / 4),
                        "file by file, past the cache", colour="green", value=f"{rate(run, 'verified_bytes'):.0f} MB/s")
        else:
            c.text(20, 160, "Speeds show while a card is copying", 11, fill="muted")
        dips = "power dipped since start" if sysd.get("power_dip") else "no power dips"
        up = sysd.get("uptime_s") or 0
        c.text(20, 252, f"{dips} · up {up // 3600} h {up % 3600 // 60} min", 11, fill="muted")
        if thr is not None:
            c.text(20, 270, f"Pi power flags 0x{thr:x}" + (" (all fine)" if thr == 0 else ""), 10.5, fill="muted")
        c.text(20, 288, "Change settings on the config page", 10, fill="muted")
        c.text(RX0 + 12, 48, "Settings", 11, "SemiBold", fill="muted")
        s = st.get("settings") or {}
        prof = st.get("profile") or {}
        users = st.get("users") or []
        rows = [("Profile", "Test bed" if prof.get("name") == "testbed" else "In field"),
                ("Idle off", f"{s.get('idle_shutdown_min', '?')} min"),
                ("Users", str(len(users))),
                ("Reserve", f"{s.get('vault_reserve_gb', '?')} GB"),
                ("Check", (s.get("vault_check_window") or "?")),
                ("Boot card", f"{sysd.get('data_used_pct', '?')}% used"),
                ("Memory", f"{sysd.get('mem_used_mb', '?')} MB")]
        for i, (k, v) in enumerate(rows):
            c.text(RX0 + 12, 66 + i * 20, k, 10.5, fill="muted")
            c.text(RX1 - 12, 66 + i * 20, v, 11, "SemiBold", anchor="ra", max_w=90)

    def tap(self, a):
        pass
