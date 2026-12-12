#!/bin/bash
# OGBpi installer (L0). Run on the Pi from the cloned repo:
#
#   sudo ./install.sh [--users "Akilan,Son"] [--prebuilt DIR] [--no-firewall]
#
# Safe to run again after `git pull` (updates programs, keeps data and settings).
# What it does, in order:
#   1. packages (python3-pil, nftables), Rust (rustup) unless --prebuilt
#   2. builds fo-core, fo-ctl, fo-health on the Pi (native, release)
#   3. user `ogbpi-ui` (screen; never a login account), folders /var/lib/ogbpi (data) and /opt/ogbpi (programs)
#   4. setup file (first run only), flight mode saved OFF (first run only)
#   5. systemd units, udev rule, tmpfiles, journal in RAM, hardware watchdog
#   6. firmware: usb_max_current_enable=1, checks the RTC charging line is absent,
#      EEPROM POWER_OFF_ON_HALT=1
#   7. Bluetooth off, systemd's own rfkill restore off, firewall (SSH only)
#   8. starts everything
# Not done here (device steps, later): the 16 GB data partition, read-only OS
# (field mode: `ogbpi-maint off`), the screen overlay for the Cytron 3.5".
set -euo pipefail

REPO=$(cd "$(dirname "$0")" && pwd)
USERS="Owner"
PREBUILT=""
FIREWALL=1
while [ $# -gt 0 ]; do
  case "$1" in
    --users) USERS="$2"; shift 2 ;;
    --prebuilt) PREBUILT="$2"; shift 2 ;;
    --no-firewall) FIREWALL=0; shift ;;
    *) sed -n '2,20p' "$0"; exit 2 ;;
  esac
done

say() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
warn() { printf '\033[33mWARNING: %s\033[0m\n' "$*"; }
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 2; }
[ "$(uname -m)" = aarch64 ] || warn "not a 64-bit ARM system ($(uname -m)): this is meant for the Pi 5"

DATA=/var/lib/ogbpi
OPT=/opt/ogbpi
BIN=/usr/local/bin
BOOT=/boot/firmware
[ -d "$BOOT" ] || BOOT=/boot

say "1. Packages"
apt-get update -qq
apt-get install -y -qq python3 python3-pil python3-numpy libimage-exiftool-perl nftables curl ca-certificates build-essential >/dev/null

say "2. Programs (fo-core, fo-ctl, fo-health)"
if [ -n "$PREBUILT" ]; then
  SRC="$PREBUILT"
else
  if ! command -v cargo >/dev/null && [ ! -x /root/.cargo/bin/cargo ]; then
    echo "Installing Rust (rustup, minimal profile)…"
    curl -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal >/dev/null
  fi
  export PATH="/root/.cargo/bin:$PATH"
  (cd "$REPO" && cargo build --release --locked -p fo-core)
  SRC="$REPO/target/release"
fi
for b in fo-core fo-ctl fo-health; do
  install -m 0755 "$SRC/$b" "$BIN/$b.new"
  mv "$BIN/$b.new" "$BIN/$b"
done
install -m 0755 "$REPO/bin/ogbpi-maint" "$BIN/ogbpi-maint"
install -m 0755 "$REPO/bin/ogbpi-app" "$BIN/ogbpi-app"
install -m 0755 "$REPO/bin/ogbpi-simcard" "$BIN/ogbpi-simcard"

say "3. User and folders"
# The screen's own account: no login, no sudo, separate from the owner's login.
SVC=ogbpi-ui
if id "$SVC" >/dev/null 2>&1; then
  if id -nG "$SVC" | tr ' ' '\n' | grep -qx sudo || [ "$(id -u "$SVC")" -ge 1000 ]; then
    echo "The account '$SVC' is a login/admin account. It must be the rig's own account. Stopping."; exit 1
  fi
else
  useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "$SVC"
fi
usermod -a -G video,input "$SVC"
install -d -m 0755 "$DATA" "$OPT"
install -d -m 0755 -o "$SVC" -g "$SVC" "$DATA/screen"
# Screen code: replaced as a whole (apps installed with ogbpi-app are kept).
mkdir -p "$OPT/screen.new"
cp -a "$REPO/screen/ogbpi_screen" "$OPT/screen.new/"
if [ -d "$OPT/screen/ogbpi_screen/apps" ]; then
  for a in "$OPT/screen/ogbpi_screen/apps"/*; do
    n=$(basename "$a")
    case "$n" in settings) continue ;; esac  # built-in apps that were retired (Settings is in System now)
    [ -e "$OPT/screen.new/ogbpi_screen/apps/$n" ] || cp -a "$a" "$OPT/screen.new/ogbpi_screen/apps/"
  done
fi
rm -rf "$OPT/screen.old"
[ -d "$OPT/screen" ] && mv "$OPT/screen" "$OPT/screen.old"
mv "$OPT/screen.new" "$OPT/screen"
rm -rf "$OPT/screen.old"
find "$OPT/screen" -name __pycache__ -prune -exec rm -rf {} +

say "4. Setup file and flight mode (first run only)"
if [ ! -f "$DATA/ogbpi.toml" ]; then
  python3 - "$USERS" > "$DATA/ogbpi.toml" <<'PY'
import json, sys
users = [u.strip() for u in sys.argv[1].split(",") if u.strip()] or ["Owner"]
print("# OGBpi setup file. Edit on the config page (ssh -L 8080:localhost:8080 ...).")
print("users = [" + ", ".join(json.dumps(u) for u in users) + "]")
print()
print("[settings]")
print("vault_min_size_gb = 512")
print("vault_reserve_gb = 10")
print("idle_shutdown_min = 15")
print('vault_check_window = "02:00-04:00"')
PY
  echo "Created $DATA/ogbpi.toml (users: $USERS)"
else
  echo "Kept $DATA/ogbpi.toml"
fi
# Flight mode: anything but a saved OFF comes up ON. A new rig starts with radios on for setup.
[ -f "$DATA/flight.json" ] || echo '{"on":false}' > "$DATA/flight.json"

say "5. Services"
install -m 0644 "$REPO"/system/*.service "$REPO"/system/*.socket /etc/systemd/system/
install -m 0644 "$REPO/system/90-ogbpi.rules" /etc/udev/rules.d/90-ogbpi.rules
install -m 0644 "$REPO/system/ogbpi-tmpfiles.conf" /etc/tmpfiles.d/ogbpi.conf
install -d /etc/systemd/journald.conf.d /etc/systemd/system.conf.d
install -m 0644 "$REPO/system/journald-ogbpi.conf" /etc/systemd/journald.conf.d/ogbpi.conf
install -m 0644 "$REPO/system/system-ogbpi.conf" /etc/systemd/system.conf.d/ogbpi.conf
systemd-tmpfiles --create /etc/tmpfiles.d/ogbpi.conf
udevadm control --reload
systemctl daemon-reload
# systemd's own radio restore would fight flight mode.
systemctl mask --now systemd-rfkill.service systemd-rfkill.socket >/dev/null 2>&1 || true
systemctl enable fo-flight-restore.service fo-core.service fo-health.service fo-screen.service fo-config-web.socket

say "6. Firmware settings"
CFG="$BOOT/config.txt"
if [ -f "$CFG" ]; then
  grep -q '^usb_max_current_enable=1' "$CFG" || printf '\n[all]\n# OGBpi: enough USB current for reader + SSD on the bank\nusb_max_current_enable=1\n' >> "$CFG"
  # Active Cooler: fan from 40 °C (the default waits until 50).
  grep -q '^dtparam=fan_temp0=' "$CFG" || printf '\n[all]\n# OGBpi: fan on from 40 C\ndtparam=fan_temp0=40000\n' >> "$CFG"
  # 3.5" GPIO screen (ILI9486 + XPT2046 touch), landscape. Only added if no piscreen line is there.
  grep -q '^dtoverlay=piscreen' "$CFG" || printf '\n[all]\n# OGBpi: 3.5" GPIO screen, landscape\ndtoverlay=piscreen,drm,speed=16000000,rotate=90\n' >> "$CFG"
  if grep -q '^dtparam=rtc_bbat_vchg' "$CFG"; then
    warn "dtparam=rtc_bbat_vchg is set in $CFG: the CR2032 is NOT rechargeable. Remove that line."
  fi
else
  warn "$CFG not found: set usb_max_current_enable=1 by hand"
fi
if command -v rpi-eeprom-config >/dev/null; then
  cur=$(rpi-eeprom-config 2>/dev/null || true)
  if ! grep -q '^POWER_OFF_ON_HALT=1' <<<"$cur"; then
    tmp=$(mktemp)
    grep -v '^POWER_OFF_ON_HALT=' <<<"$cur" > "$tmp" || true
    echo "POWER_OFF_ON_HALT=1" >> "$tmp"
    rpi-eeprom-config --apply "$tmp" >/dev/null && echo "EEPROM: POWER_OFF_ON_HALT=1 (applies after reboot)" \
      || warn "could not set POWER_OFF_ON_HALT=1 in the EEPROM"
    rm -f "$tmp"
  fi
fi
# Hide the console cursor on the screens.
CMD="$BOOT/cmdline.txt"
if [ -f "$CMD" ] && ! grep -q 'vt.global_cursor_default=0' "$CMD"; then
  sed -i '1 s/$/ vt.global_cursor_default=0/' "$CMD"
fi

say "7. Radios and network"
systemctl disable --now bluetooth.service >/dev/null 2>&1 || true
if [ "$FIREWALL" = 1 ]; then
  install -m 0755 "$REPO/system/nftables.conf" /etc/nftables.conf
  systemctl enable --now nftables.service >/dev/null
  nft -f /etc/nftables.conf
  echo "Firewall: inbound SSH only (the mirror opens its port while on)"
fi
if compgen -G "/home/*/.ssh/authorized_keys" >/dev/null || [ -s /root/.ssh/authorized_keys ]; then
  install -d /etc/ssh/sshd_config.d
  printf 'PasswordAuthentication no\nKbdInteractiveAuthentication no\n' > /etc/ssh/sshd_config.d/ogbpi.conf
  systemctl reload ssh 2>/dev/null || systemctl reload sshd 2>/dev/null || true
  echo "SSH: key only"
else
  warn "no SSH key found in authorized_keys: password login left ON (add a key, then run this again)"
fi

say "8. Start"
systemctl restart fo-core.service
sleep 1
systemctl restart fo-health.service fo-screen.service
systemctl restart fo-config-web.socket
for s in fo-core fo-health fo-screen; do
  printf '  %-10s %s\n' "$s" "$(systemctl is-active $s)"
done
"$BIN/fo-ctl" status >/dev/null && echo "  fo-ctl     core answers" || warn "fo-ctl: core not answering (journalctl -u fo-core)"

cat <<EOF

Installed. Next:
  - Screen in a browser (tablet):   sudo ogbpi-maint mirror on
  - Setup page (users, settings):   ssh -L 8080:localhost:8080 $(logname 2>/dev/null || echo you)@$(hostname).local
                                    then open http://localhost:8080
  - Logs:                           journalctl -u fo-core -u fo-screen -u fo-health -f
  - A reboot applies the firmware settings: sudo reboot
EOF
