# Deploy and desk test

For the owner. Every step is on the Pi over SSH from the Mac. About 30 minutes,
most of it the first Rust build.

## 1. Before: the boot card
1. Raspberry Pi Imager: **Raspberry Pi OS Lite (64-bit), Bookworm**. In its settings:
   hostname `ogbpi`, your user, **your Mac's SSH public key**, Wi-Fi (home), time zone.
2. Boot the Pi with the screen, SSD and reader **unplugged**. Wait 2 minutes.
3. From the Mac: `ssh <you>@ogbpi.local`

## 2. Install
```bash
sudo apt-get install -y git
```
```bash
git clone -b claude/loving-brown-0ihvps https://github.com/Akil-inv/OGBpi.git ~/OGBpi
```
```bash
cd ~/OGBpi && sudo ./install.sh --users "Akilan,Son"
```
It prints each step and ends with "core answers". Then `sudo reboot` (applies the
firmware and EEPROM settings). Later updates: `git pull`, then `sudo ./install.sh` again.

Check after the reboot:
```bash
systemctl status fo-core fo-health fo-screen --no-pager
```
```bash
sudo fo-ctl status | head -40
```

## 3. Screen overlay (device step)
The Cytron 3.5" needs its overlay line in `/boot/firmware/config.txt` (from the
Cytron page for the DS-TFT-3.5). Without it the shell still runs (mirror and HDMI).
Then: `ls /dev/fb*` and `cat /sys/class/graphics/fb*/virtual_size`: one should be
480,320. If touch is off-axis, create `/var/lib/ogbpi/screen.toml`:
```toml
rotate = 0              # 0, 90, 180, 270
touch_swap_xy = false
touch_invert_x = false
touch_invert_y = false
# touch_device = "/dev/input/event0"
```
and `sudo systemctl restart fo-screen`.

## 4. Desk test (in this order)
| # | Do | Expect |
|---|---|---|
| 1 | Power on, nothing plugged | Home: "Connect the vault" |
| 2 | Plug the GeIL SSD (new) | Question: Vault or Camera card? → Vault → confirm |
| 3 | Insert a camera card (copy of real shoots) | Backup runs, LED slow blink, then "card done", then green **SAFE TO FORMAT**, LED solid |
| 4 | Insert the same card again | "Already backed up", nothing copied |
| 5 | Take 3 new shots, insert | Only the 3 new files copied |
| 6 | Pull the card mid-copy | Red/amber, DO NOT FORMAT; reinsert → finishes |
| 7 | Menu → Re-verify with the card in | "Re-verified" |
| 8 | Flight mode on, reboot | ✈ still on after boot, Wi-Fi off (`rfkill list`) — test over Ethernet or the screen |
| 9 | `sudo systemctl kill -s KILL fo-screen` ×4 quickly | fo-health restarts it 3×, then the fallback screen with the result |
| 10 | `sudo ogbpi-maint mirror on` | Link works once on the iPad; taps work |
| 11 | Leave idle 15 min | Shuts down; LED double flash then dark |
| 12 | Power → Shut down while a copy runs | Asks; stops cleanly; next start resumes |
| 13 | Format a card in each camera, insert | Asked as a new card (card ID changed) |

Also note: copy speed (System app), `vcgencmd get_throttled` after a full dump
(expect `0x0`), CPU temperature.

## 5. If something is wrong
```bash
journalctl -u fo-core -u fo-screen -u fo-health -b --no-pager | tail -100
```
`/var/lib/ogbpi/health.log` and, on the vault, `_logs/health.html`. Send me those.

## Not done yet (later)
- 16 GB data partition and read-only OS (`ogbpi-maint off`): after the desk test.
- `fo-ctl publish`, shot checks, geotagging.
