# system/: Pi setup files (L0)

Installed by `install.sh` (step 5 and 7). Not active anywhere until then.

| File | Goes to | What |
|---|---|---|
| `90-ogbpi.rules` | `/etc/udev/rules.d/` | Disk came/went → `fo-ctl disk added/removed`; late radio → flight restore; backlight writable by group video |
| `ogbpi-tmpfiles.conf` | `/etc/tmpfiles.d/ogbpi.conf` | `/run/ogbpi` (root) and `/run/ogbpi/hb` (group ogbpi-ui) at every boot |
| `fo-flight-restore.service` | `/etc/systemd/system/` | Flight mode applied before networking |
| `fo-core.service` | `/etc/systemd/system/` | The core; clean shutdown when stopped |
| `fo-health.service` | `/etc/systemd/system/` | The watcher; fallback screen |
| `fo-screen.service` | `/etc/systemd/system/` | The screen shell (user ogbpi-ui) |
| `fo-config-web.socket` + `.service` | `/etc/systemd/system/` | Config page on 127.0.0.1:8080, started on demand |
| `nftables.conf` | `/etc/nftables.conf` | Inbound SSH only; mirror port while on |
| `journald-ogbpi.conf` | `/etc/systemd/journald.conf.d/ogbpi.conf` | Journal in RAM, 32 MB |
| `system-ogbpi.conf` | `/etc/systemd/system.conf.d/ogbpi.conf` | Hardware watchdog (15 s) |

To confirm on the Pi (device):
- radios: the rfkill devices exist before NetworkManager starts, or the udev line catches them;
- udev `RUN` for a slow disk finishes well inside udev's time limit;
- `/var/lib/ogbpi` is the 16 GB data partition (not yet: L-1, later).
