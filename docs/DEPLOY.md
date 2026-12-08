# Deploy and desk test

For the owner. Every step is on the Pi over SSH from the Mac. About 30 minutes,
most of it the first Rust build.

## 1. Flash the boot card from the Mac (no keyboard or monitor on the Pi)

You need: the 64 GB microSD (boot card), an SD reader on the Mac, the Pi 5's
USB-C power (27 W supply or the bank), and your home Wi-Fi name and password.

**a. SSH key on the Mac** (Terminal). If this prints a key, you have one:
```bash
cat ~/.ssh/id_ed25519.pub
```
If it says "No such file", make one (press Enter at each question):
```bash
ssh-keygen -t ed25519
```

**b. Raspberry Pi Imager**: download from raspberrypi.com/software, or:
```bash
brew install --cask raspberry-pi-imager
```

**c. In Imager** (labels differ a little between Imager versions):
1. Device: **Raspberry Pi 5**.
2. OS: **Raspberry Pi OS (other) → Raspberry Pi OS Lite (64-bit)**, the **Bookworm**
   one. If the top Lite entry says Trixie, look for Bookworm under "Legacy".
   (The rig was built and decided on Bookworm.)
3. Storage: the microSD. **Check the size** so you don't pick another disk.
4. When asked to apply OS customisation: **Edit settings**:
   - hostname `ogbpi`
   - username and password (yours; the password is only a fallback)
   - Wi-Fi: home network name, password, country
   - locale: your time zone, keyboard layout
   - Services: **Enable SSH → Allow public-key authentication only**, and paste
     the key from step a (Imager often fills it in by itself)
5. Save → Yes → enter the Mac password → wait for write and verify. Eject.

**d. First boot**: card into the Pi; screen, SSD and reader **unplugged**; power on.
The first boot takes 2 to 5 minutes (it resizes and reboots once).

**e. Connect from the Mac**:
```bash
ping -c 3 ogbpi.local
```
```bash
ssh <your-username>@ogbpi.local
```
Answer `yes` to the fingerprint question. No answer from `ogbpi.local` after
5 minutes: find the Pi's IP in your router's device list and `ssh <you>@<ip>`.
Still nothing: the Wi-Fi details were wrong; reflash (or plug the Pi into the
router with an Ethernet cable).

After a reflash the Mac warns "host identification has changed". Clear the old
entry, then ssh again:
```bash
ssh-keygen -R ogbpi.local
```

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
