"""Settings (S21): view only. Editing is on the config page over SSH."""

from ogbpi_screen import kit
from ogbpi_screen.kit import RX0, SPLIT


class App:
    def __init__(self, api):
        self.api = api

    def draw(self, c):
        st = self.api.status
        s = st.get("settings") or {}
        kit.title(c, "SETTINGS", "View only", "Edit on the config page over SSH")
        prof = st.get("profile") or {}
        u = (prof.get("until") or "0000-01-01").split("-")
        until = f"{int(u[2])} {'JanFebMarAprMayJunJulAugSepOctNovDec'[3 * int(u[1]) - 3:3 * int(u[1])]}"
        prof_txt = f"Test bed to {until}" if prof.get("name") == "testbed" else "Field"
        rows = [("Profile", prof_txt),
                ("Users", ", ".join(st.get("users") or [])),
                ("Vault reserve", f"{s.get('vault_reserve_gb', '?')} GB"),
                ("Vault suggested from", f"{s.get('vault_min_size_gb', '?')} GB"),
                ("Idle shutdown", f"{s.get('idle_shutdown_min', '?')} min"),
                ("Vault check", (s.get("vault_check_window") or "").replace("-", " – "))]
        for i, (k, v) in enumerate(rows):
            c.text(20, 120 + i * 22, k, 11.5, fill="muted")
            c.text(SPLIT - 14, 120 + i * 22, v, 12, "SemiBold", anchor="ra", max_w=150)
        c.icon(RX0 + 12, 52, "info", 16, fill="muted")
        c.text(RX0 + 12, 76, "Config page:", 10.5, fill="muted")
        c.text(RX0 + 12, 92, "ssh -L 8080:", 10.5, fill="muted")
        c.text(RX0 + 12, 108, "localhost:8080", 10.5, "SemiBold")

    def tap(self, a):
        pass
