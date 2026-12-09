//! Flight mode: radios (Wi-Fi, Bluetooth) off, confirmed by reading the state back.
//!
//! Uses the kernel's rfkill switches in sysfs (`/sys/class/rfkill/rfkill*/soft`),
//! the same switches `rfkill block all` sets. Ethernet and USB are not radios and
//! are unaffected. The setting is kept on the boot card data partition; if it
//! can't be read, flight mode comes up ON (fail-safe).

use std::fs;
use std::io;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};

use crate::fsutil;

pub const STATE_FILE: &str = "flight.json";
pub const SYSFS: &str = "/sys/class/rfkill";

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct Saved {
    pub on: bool,
}

/// What the radios actually are, read back.
#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
pub struct Report {
    /// What was asked.
    pub on: bool,
    /// The radios read back as asked.
    pub confirmed: bool,
    /// Radios found, e.g. ["phy0 wlan", "hci0 bluetooth"].
    pub radios: Vec<String>,
    /// Radios not in the asked state.
    pub wrong: Vec<String>,
}

fn radios(sysfs: &Path) -> Vec<PathBuf> {
    let mut v: Vec<PathBuf> = fs::read_dir(sysfs)
        .map(|d| d.flatten().map(|e| e.path()).collect())
        .unwrap_or_default();
    v.retain(|p| p.join("soft").exists());
    v.sort();
    v
}

fn name(r: &Path) -> String {
    let rd = |f: &str| fs::read_to_string(r.join(f)).unwrap_or_default().trim().to_string();
    format!("{} {}", rd("name"), rd("type")).trim().to_string()
}

/// Blocked means soft- or hard-blocked (a hardware switch also keeps it off).
fn blocked(r: &Path) -> Option<bool> {
    let rd = |f: &str| fs::read_to_string(r.join(f)).ok().map(|s| s.trim() == "1");
    Some(rd("soft")? || rd("hard").unwrap_or(false))
}

/// Set every radio and read the state back.
pub fn apply(sysfs: &Path, on: bool) -> Report {
    let all = radios(sysfs);
    for r in &all {
        let _ = fs::write(r.join("soft"), if on { "1" } else { "0" });
    }
    let mut wrong = Vec::new();
    for r in &all {
        match blocked(r) {
            Some(b) if b == on => {}
            // Off asked but a hardware switch holds it: not wrong for flight mode,
            // but still reported, since the radio will not come on.
            _ => wrong.push(name(r)),
        }
    }
    Report {
        on,
        confirmed: wrong.is_empty(),
        radios: all.iter().map(|r| name(r)).collect(),
        wrong,
    }
}

/// The saved setting. Anything but a readable "off" means ON (fail-safe): a
/// missing file too, as at early boot before the data partition is mounted.
/// `install.sh` saves OFF once, so a fresh rig has its radios on for setup.
pub fn saved(data_dir: &Path) -> bool {
    fs::read(data_dir.join(STATE_FILE))
        .ok()
        .and_then(|b| serde_json::from_slice::<Saved>(&b).ok())
        .map(|s| s.on)
        .unwrap_or(true)
}

/// The owner's way back in without a cable: an empty file named `flight-off` on
/// the boot card's FAT partition (writable from any Mac) saves flight mode OFF.
/// The file is removed once used; if the partition is read-only it stays and
/// keeps flight mode off at each start until it is deleted.
pub const OVERRIDE_FILE: &str = "flight-off";
pub const BOOT_DIRS: [&str; 2] = ["/boot/firmware", "/boot"];

/// Returns true if an override file was found (and flight mode saved OFF).
pub fn take_override(data_dir: &Path, boot_dirs: &[&Path]) -> bool {
    for d in boot_dirs {
        let f = d.join(OVERRIDE_FILE);
        if f.exists() {
            let _ = save(data_dir, false);
            let _ = fs::remove_file(&f);
            return true;
        }
    }
    false
}

/// The "In field" switch (docs/DECISIONS.md, Power profiles), kept beside flight mode.
/// ON = field rules (powers off when idle); OFF = test bed (never powers off by
/// itself). Anything but a readable "off" means ON, so the trip is the default.
pub const INFIELD_FILE: &str = "infield.json";

pub fn infield_saved(data_dir: &Path) -> bool {
    fs::read(data_dir.join(INFIELD_FILE))
        .ok()
        .and_then(|b| serde_json::from_slice::<Saved>(&b).ok())
        .map(|s| s.on)
        .unwrap_or(true)
}

pub fn save_infield(data_dir: &Path, on: bool) -> io::Result<()> {
    fs::create_dir_all(data_dir)?;
    let data = serde_json::to_vec(&Saved { on }).map_err(io::Error::other)?;
    fsutil::atomic_write(&data_dir.join(INFIELD_FILE), &data)
}

pub fn save(data_dir: &Path, on: bool) -> io::Result<()> {
    fs::create_dir_all(data_dir)?;
    let data = serde_json::to_vec(&Saved { on }).map_err(io::Error::other)?;
    fsutil::atomic_write(&data_dir.join(STATE_FILE), &data)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn override_file_turns_flight_off_once() {
        let d = std::env::temp_dir().join(format!("fo-flight-ovr-{}", std::process::id()));
        let (data, boot) = (d.join("data"), d.join("boot"));
        fs::create_dir_all(&boot).unwrap();
        save(&data, true).unwrap();
        assert!(!take_override(&data, &[&boot]));
        assert!(saved(&data));
        fs::write(boot.join(OVERRIDE_FILE), b"").unwrap();
        assert!(take_override(&data, &[&boot]));
        assert!(!saved(&data));
        assert!(!boot.join(OVERRIDE_FILE).exists());
        let _ = fs::remove_dir_all(&d);
    }

    fn radio(sys: &Path, n: &str, kind: &str, soft: &str) {
        let r = sys.join(n);
        fs::create_dir_all(&r).unwrap();
        fs::write(r.join("name"), format!("{n}\n")).unwrap();
        fs::write(r.join("type"), format!("{kind}\n")).unwrap();
        fs::write(r.join("soft"), soft).unwrap();
        fs::write(r.join("hard"), "0\n").unwrap();
    }

    #[test]
    fn on_off_confirmed() {
        let t = tempfile::tempdir().unwrap();
        radio(t.path(), "rfkill0", "wlan", "0\n");
        radio(t.path(), "rfkill1", "bluetooth", "0\n");
        let r = apply(t.path(), true);
        assert!(r.confirmed && r.on);
        assert_eq!(r.radios.len(), 2);
        assert_eq!(fs::read_to_string(t.path().join("rfkill1/soft")).unwrap(), "1");
        assert!(apply(t.path(), false).confirmed);
    }

    #[test]
    fn not_confirmed_when_a_radio_stays_on() {
        let t = tempfile::tempdir().unwrap();
        radio(t.path(), "rfkill0", "wlan", "0\n");
        // A switch that can't be written (a directory in place of the file).
        let r = t.path().join("rfkill0/soft");
        fs::remove_file(&r).unwrap();
        fs::create_dir(&r).unwrap();
        let rep = apply(t.path(), true);
        assert!(!rep.confirmed);
    }

    #[test]
    fn saved_state_fail_safe() {
        let t = tempfile::tempdir().unwrap();
        assert!(saved(t.path()), "missing: ON");
        save(t.path(), true).unwrap();
        assert!(saved(t.path()));
        save(t.path(), false).unwrap();
        assert!(!saved(t.path()));
        fs::write(t.path().join(STATE_FILE), "garbage").unwrap();
        assert!(saved(t.path()), "unreadable: ON");
    }
}
