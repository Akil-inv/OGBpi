# system/: Pi setup files (L0)

Installed by `install.sh` (step 5). Not active anywhere until then.

| File | Goes to | What |
|---|---|---|
| `90-ogbpi.rules` | `/etc/udev/rules.d/` | Disk came/went → `fo-ctl disk added/removed`; late radio → flight restore |
| `fo-flight-restore.service` | `/etc/systemd/system/` | Flight mode applied before networking |
| `fo-core.service` | `/etc/systemd/system/` | The core; clean shutdown when stopped |
| `fo-health.service` | `/etc/systemd/system/` | The watcher |

To confirm on the Pi (device):
- radios: the rfkill devices exist before NetworkManager starts, or the udev line catches them;
- udev `RUN` for a slow disk finishes well inside udev's time limit;
- `/var/lib/ogbpi` is the 16 GB data partition (install.sh).
