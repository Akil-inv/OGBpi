//! The rig's own state: CPU temperature, power flags, USB link speed, uptime,
//! CPU governor, the green LED, and low priority for background work.
//! Everything degrades to "unknown" where the Pi's files are missing (tests, PCs).

use std::fs;
use std::path::{Path, PathBuf};

use serde::Serialize;

#[derive(Debug, Clone, Default, Serialize)]
pub struct System {
    pub temp_c: Option<f32>,
    /// Raw `get_throttled` flags (0x0 = all fine).
    pub throttled: Option<u32>,
    /// Undervoltage now or since boot (bits 0 and 16).
    pub power_dip: bool,
    /// Slowing down to cool, now or since boot (bits 2/3 and 18/19).
    pub slowed: bool,
    pub uptime_s: u64,
    pub governor: Option<String>,
    pub mem_used_mb: Option<u64>,
    pub data_used_pct: Option<u8>,
    /// The clock can't be trusted: the battery-backed clock lost its time (no RTC
    /// battery, or it is flat) and network time has not set it. None: no RTC here.
    pub clock_lost: Option<bool>,
}

pub fn read_system(data_dir: &Path) -> System {
    let temp_c = fs::read_to_string("/sys/class/thermal/thermal_zone0/temp")
        .ok()
        .and_then(|s| s.trim().parse::<f32>().ok())
        .map(|m| m / 1000.0);
    let throttled = get_throttled();
    let uptime_s = fs::read_to_string("/proc/uptime")
        .ok()
        .and_then(|s| s.split('.').next().and_then(|x| x.parse().ok()))
        .unwrap_or(0);
    let governor = fs::read_to_string("/sys/devices/system/cpu/cpufreq/policy0/scaling_governor")
        .ok()
        .map(|s| s.trim().to_string());
    let mem_used_mb = fs::read_to_string("/proc/meminfo").ok().and_then(|m| {
        let get = |k: &str| {
            m.lines()
                .find(|l| l.starts_with(k))
                .and_then(|l| l.split_whitespace().nth(1))
                .and_then(|v| v.parse::<u64>().ok())
        };
        Some((get("MemTotal:")? - get("MemAvailable:")?) / 1024)
    });
    let data_used_pct = statvfs_used_pct(data_dir);
    System {
        temp_c,
        throttled,
        power_dip: throttled.is_some_and(|t| t & 0x1_0001 != 0),
        slowed: throttled.is_some_and(|t| t & 0xC_000C != 0),
        uptime_s,
        governor,
        mem_used_mb,
        data_used_pct,
        clock_lost: clock_lost(Path::new("/sys/class/rtc/rtc0")),
    }
}

fn statvfs_used_pct(p: &Path) -> Option<u8> {
    let c = std::ffi::CString::new(p.as_os_str().as_encoded_bytes()).ok()?;
    let mut s: libc::statvfs = unsafe { std::mem::zeroed() };
    if unsafe { libc::statvfs(c.as_ptr(), &mut s) } != 0 || s.f_blocks == 0 {
        return None;
    }
    let used = s.f_blocks.saturating_sub(s.f_bfree) as f64;
    Some(((used / s.f_blocks as f64) * 100.0).round() as u8)
}

/// `vcgencmd get_throttled` → `throttled=0x50000`.
/// 2026-01-01: an RTC reading before this means it lost its time.
const RTC_VALID_FROM: u64 = 1_767_225_600;

/// See `System::clock_lost`. The RTC keeps time through power-offs only while the
/// Pi is plugged in or has its battery; network time also rewrites it when synced.
pub fn clock_lost(rtc: &Path) -> Option<bool> {
    if !rtc.exists() {
        return None;
    }
    let rtc_ok = fs::read_to_string(rtc.join("since_epoch"))
        .ok()
        .and_then(|s| s.trim().parse::<u64>().ok())
        .is_some_and(|t| t >= RTC_VALID_FROM);
    Some(!rtc_ok && !network_time_synced())
}

fn network_time_synced() -> bool {
    let mut tx: libc::timex = unsafe { std::mem::zeroed() };
    let r = unsafe { libc::adjtimex(&mut tx) };
    r >= 0 && r != libc::TIME_ERROR && (tx.status & libc::STA_UNSYNC) == 0
}

pub fn get_throttled() -> Option<u32> {
    let o = std::process::Command::new("vcgencmd")
        .arg("get_throttled")
        .output()
        .ok()?;
    let s = String::from_utf8_lossy(&o.stdout);
    let hex = s.trim().strip_prefix("throttled=0x")?;
    u32::from_str_radix(hex, 16).ok()
}

/// USB link speed of a block device (Mb/s: 480 = USB 2, 5000 = USB 3), from sysfs.
pub fn usb_speed(dev: &Path) -> Option<u32> {
    let name = dev.file_name()?.to_string_lossy().into_owned();
    let disk = name.trim_end_matches(|c: char| c.is_ascii_digit());
    let mut p: PathBuf = fs::canonicalize(format!("/sys/block/{disk}")).ok()?;
    while p.pop() {
        if let Ok(s) = fs::read_to_string(p.join("speed")) {
            return s.trim().parse().ok();
        }
    }
    None
}

/// CPU governor: "performance" during a dump, "ondemand" otherwise.
pub fn set_governor(g: &str) {
    if let Ok(d) = fs::read_dir("/sys/devices/system/cpu/cpufreq") {
        for e in d.flatten() {
            let _ = fs::write(e.path().join("scaling_governor"), g);
        }
    }
}

/// Lowest CPU priority and idle disk priority for the calling thread.
pub fn background_priority() {
    unsafe {
        let tid = libc::syscall(libc::SYS_gettid) as libc::id_t;
        libc::setpriority(libc::PRIO_PROCESS, tid, 19);
        // ioprio_set(IOPRIO_WHO_PROCESS=1, tid, IOPRIO_CLASS_IDLE=3 << 13)
        libc::syscall(libc::SYS_ioprio_set, 1, tid, 3 << 13);
    }
}

/// The green (ACT) LED. Headless signal (G2):
///
/// | Pattern | Meaning |
/// |---|---|
/// | slow blink (0.5 s on / 0.5 s off) | backup or re-verify running |
/// | short blink every 2 s | card done: remove it, proof finishing |
/// | solid on | last card verified: safe to format |
/// | fast blink (0.1 s) | failed or vault full: do not format |
/// | double flash, then off | shutting down; off = safe to unplug |
/// | off / normal disk activity | idle |
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Led {
    Idle,
    Running,
    CardDone,
    Green,
    Red,
    Shutdown,
}

pub struct LedPath(pub Option<PathBuf>);

impl LedPath {
    pub fn find() -> LedPath {
        for n in ["ACT", "led0"] {
            let p = PathBuf::from("/sys/class/leds").join(n);
            if p.exists() {
                return LedPath(Some(p));
            }
        }
        LedPath(None)
    }

    pub fn set(&self, l: Led) {
        let Some(p) = &self.0 else { return };
        let w = |f: &str, v: &str| {
            let _ = fs::write(p.join(f), v);
        };
        let timer = |on: &str, off: &str| {
            w("trigger", "timer");
            w("delay_on", on);
            w("delay_off", off);
        };
        match l {
            Led::Idle => {
                w("trigger", "none");
                w("brightness", "0");
            }
            Led::Running => timer("500", "500"),
            Led::CardDone => timer("150", "1850"),
            Led::Green => {
                w("trigger", "default-on");
                w("brightness", "1");
            }
            Led::Red => timer("100", "100"),
            Led::Shutdown => {
                for _ in 0..2 {
                    w("trigger", "none");
                    w("brightness", "1");
                    std::thread::sleep(std::time::Duration::from_millis(150));
                    w("brightness", "0");
                    std::thread::sleep(std::time::Duration::from_millis(150));
                }
                w("brightness", "0");
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn clock_lost_reads_the_rtc() {
        let t = tempfile::tempdir().unwrap();
        assert_eq!(clock_lost(&t.path().join("none")), None);
        fs::write(t.path().join("since_epoch"), "1796859276\n").unwrap();
        assert_eq!(clock_lost(t.path()), Some(false));
        // A reset RTC (1970) only counts while network time hasn't set the clock.
        fs::write(t.path().join("since_epoch"), "12\n").unwrap();
        assert_eq!(clock_lost(t.path()), Some(!network_time_synced()));
    }
}
