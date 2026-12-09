# Deploy and desk test

For the owner. Section 1 is on the Mac; after that every step is on the Pi over
SSH from the Mac.

## 1. Set up the Pi from the Mac, step by step

No keyboard or monitor on the Pi: everything is done from the Mac.
About 30 minutes. Screen labels below are from Raspberry Pi Imager 2.x; older
versions put the same fields in an "Edit settings" window.

### What you need on the desk
- The Pi 5, the microSD (32 or 64 GB, A1/A2, a known brand), its USB-C power
  (27 W Pi supply, or the bank).
- An SD card reader for the Mac (most MacBooks need a USB-C reader or adapter).
- Your home Wi-Fi name and password (2.4 or 5 GHz both work).
- Leave the screen, SSD and card reader **unplugged** from the Pi for now.

### Step 1: Open Terminal on the Mac
Press `Cmd + Space`, type `Terminal`, press Enter. A window with a text prompt opens.
You type (or paste) the commands below there and press Enter after each.

### Step 2: Make your SSH key (your "login key" for the Pi)
Check whether you already have one:
```bash
cat ~/.ssh/id_ed25519.pub
```
- If it prints one line starting `ssh-ed25519 AAAA...`: you have a key. Go to step 3.
- If it says `No such file or directory`: make one:
```bash
ssh-keygen -t ed25519
```
  Press **Enter** at "Enter file in which to save the key" (keeps the default).
  At "Enter passphrase" choose one you will remember (or Enter twice for none;
  a passphrase protects the key if the Mac is stolen). Then run the `cat` line
  again: it now prints your key.

Copy that whole line to the clipboard now (it is safe to share; it is the
*public* half):
```bash
pbcopy < ~/.ssh/id_ed25519.pub
```

### Step 3: Install Raspberry Pi Imager
1. In Safari open **raspberrypi.com/software**, click **Download for macOS**.
2. Open the downloaded `.dmg` in Downloads, drag **Raspberry Pi Imager** into
   **Applications**.
3. Open Applications → Raspberry Pi Imager. If macOS says it was downloaded from
   the internet, click **Open**.

(Or with Homebrew: `brew install --cask raspberry-pi-imager`.)

### Step 4: Put the microSD in the Mac
Insert it in the reader. If macOS asks "initialise" or "the disk you inserted
was not readable", click **Ignore**. Everything on the card will be erased.

### Step 5: Imager: device, OS, storage
1. **Device:** Raspberry Pi 5 → Next.
2. **OS:** Raspberry Pi OS (other) → **Raspberry Pi OS Lite (64-bit)** (Trixie,
   the current release). Lite = no desktop, which is what the rig uses → Next.
3. **Storage:** pick the microSD. **Check the size** (about 31 GB for a 32 GB
   card) so you never pick the Mac's backup disk → Next.

### Step 6: Imager: customisation (all of these matter)
| Page | Enter |
|---|---|
| **Hostname** | A name that doesn't say what it is or whose it is, e.g. `field-07`. This guide writes `ogbpi`; use your name wherever you see `ogbpi.local`. |
| **Localisation** | Your capital city / time zone and keyboard layout. This also sets the Wi-Fi country. |
| **User** | Username: not `pi`, `admin`, `ogbpi-ui` or your name (e.g. `rig`). A strong password (only a fallback; SSH will use your key). |
| **Wi-Fi** | **Network name (SSID)** exactly as written, capitals included, and the **password**. Tick "Hidden" only if your network is hidden. If Imager offers your Mac's current network, accept only if the Pi will use that network. |
| **Remote access** | **Enable SSH** → **Use public key authentication** → paste your key (`Cmd + V`; it is on the clipboard from step 2). Imager may fill it in itself. |
| **Raspberry Pi Connect** | **Off** (skip). The rig is reached by SSH only. |

Then **Write**. Confirm erasing the card, enter your **Mac password** when asked.
It writes, then verifies (5–10 minutes). When it says finished, it ejects the
card. Remove it.

### Step 7: First boot
1. microSD into the Pi (slot underneath, contacts facing the board).
2. Plug in power. The red LED lights, the green LED flickers.
3. **Wait 3–5 minutes.** The first boot sets everything up and restarts once.

### Step 8: Log in from the Mac
In Terminal (replace `ogbpi` with your hostname, `rig` with your username):
```bash
ping -c 3 ogbpi.local
```
Replies with "64 bytes from …" mean the Pi is on the network. Then:
```bash
ssh rig@ogbpi.local
```
It asks "Are you sure you want to continue connecting?" → type `yes`, Enter.
If you set a key passphrase, macOS asks for it. You now see a prompt like
`rig@ogbpi:~ $`: you are on the Pi. (Type `exit` to leave.)

**Check the customisation took** (a known Imager issue can skip some settings).
On the Pi:
```bash
hostname; cat /etc/timezone; ls ~/.ssh/authorized_keys
```
Expect your hostname, your time zone, and the file path (your key is installed).

### If something goes wrong
| Problem | Fix |
|---|---|
| `ping` says "cannot resolve" after 5 min | Look in your router's app/page for a new device, note its IP, use `ssh rig@<ip>`. |
| Not in the router list either | Wi-Fi details were wrong: reflash (step 5) and retype them; or plug the Pi into the router with an Ethernet cable. |
| `Permission denied (publickey)` | The key didn't go in. Reflash and paste the key again in Remote access. |
| "REMOTE HOST IDENTIFICATION HAS CHANGED" (after a reflash) | `ssh-keygen -R ogbpi.local`, then ssh again. |
| Flight mode is on and no Ethernet cable | Card into the Mac → open the **bootfs** disk → create an empty file named `flight-off` (Terminal: `touch /Volumes/bootfs/flight-off`) → eject → card back in the Pi → start. Wi-Fi comes back. |
| Green LED never flickers | Card not seated, or a bad flash: reflash, try another card. |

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

## 4a. Leaving it on for remote testing
Turn the mirror on (`sudo ogbpi-maint mirror on`). An **In field** chip appears
next to the flight icon; double tap it to **Test bed** (amber): the rig then never
powers itself off. Mirror off (`sudo ogbpi-maint mirror off`), a reboot or flight
mode on: back to **field** rules (power off after 15 idle min). Closing the laptop
does not turn the mirror off. After a remote reboot, log in over SSH within 15
minutes and turn the mirror on again (the chip remembers Test bed).

## 4b. Simulated cards (no reader needed, works remotely)
Copy some photos to the Pi (from the Mac), then run the five card scenarios on a
virtual 4 GB card while you watch the mirror. The vault must be plugged in.
```bash
rsync -av ~/Pictures/SomeShoot/ ogbpi@<pi>:simphotos/
```
```bash
sudo ogbpi-simcard
```
1 first backup · 2 same card again · 3 new photos added · 4 formatted with new
photos · 5 blank card. Each prints PASS or CHECK and waits for Enter.

## 5. If something is wrong
```bash
journalctl -u fo-core -u fo-screen -u fo-health -b --no-pager | tail -100
```
`/var/lib/ogbpi/health.log` and, on the vault, `_logs/health.html`. Send me those.

## Not done yet (later)
- 16 GB data partition and read-only OS (`ogbpi-maint off`): after the desk test.
- `fo-ctl publish`, shot checks, geotagging.
