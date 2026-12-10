//! Monitoring layer, phase 1 (docs/MONITORING.md): the rig as a measuring
//! instrument. Run by fo-health (root), separate from the core.
//!
//! Every sample (fo-health's pass, ~15 s) reads power, heat, clocks, memory,
//! boot-card writes, USB devices and kernel messages. Every 5 minutes one
//! `{"kind":"summary"}` line; anything abnormal at once as `{"kind":"event"}`.
//! Both go to `<data>/metrics/YYYY-MM-DD.jsonl` (30 days kept on the boot card).
//! The core copies the files to the vault (`_logs/metrics/<rig>/`) and adds a
//! `{"kind":"run"}` line per backup. Every reading is optional: a missing source
//! (another board, a test machine) is simply left out.

use std::collections::BTreeMap;
use std::fs::{self, File};
use std::io::Read;
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};

use serde_json::{json, Map, Value};

use crate::core::local_time;
use crate::fsutil;

pub const DIR: &str = "metrics";
pub const WINDOW_S: u64 = 300;
pub const KEEP_DAYS: u64 = 30;
/// Kernel messages kept per window (the rest are only counted).
const KMSG_MAX: usize = 20;

/// Kernel message fragments worth an event (lower case).
const KMSG_PATTERNS: &[&str] = &[
    "usb disconnect",
    "reset superspeed",
    "reset high-speed",
    "reset full-speed",
    "i/o error",
    "under-voltage",
    "undervoltage",
    "ext4-fs error",
    "ext4-fs warning",
    "fat-fs (",
    "exfat-fs (",
    "nvme",
    "uas_eh",
    "blk_update_request",
    "watchdog",
    "out of memory",
    "mmc0: timeout",
    "card removed",
];

/// Where readings come from (`/` on the rig; a temp dir in tests).
pub struct Sources {
    pub root: PathBuf,
    /// Run `vcgencmd` (the Pi's firmware tool) for throttle flags and power.
    pub vcgencmd: bool,
    /// Follow kernel messages (`/dev/kmsg`).
    pub kmsg: bool,
}

impl Sources {
    pub fn rig() -> Sources {
        Sources {
            root: PathBuf::from("/"),
            vcgencmd: true,
            kmsg: true,
        }
    }
    fn p(&self, rel: &str) -> PathBuf {
        self.root.join(rel.trim_start_matches('/'))
    }
}

#[derive(Default)]
struct Series {
    n: u32,
    sum: f64,
    min: f64,
    max: f64,
}

impl Series {
    fn add(&mut self, v: f64) {
        if self.n == 0 {
            self.min = v;
            self.max = v;
        }
        self.n += 1;
        self.sum += v;
        self.min = self.min.min(v);
        self.max = self.max.max(v);
    }
    fn json(&self, digits: i32) -> Option<Value> {
        (self.n > 0).then(|| {
            let r = |v: f64| {
                let f = 10f64.powi(digits);
                (v * f).round() / f
            };
            json!({"min": r(self.min), "avg": r(self.sum / self.n as f64), "max": r(self.max)})
        })
    }
}

#[derive(Default)]
struct Window {
    start: u64,
    samples: u32,
    temp_c: Series,
    in_v: Series,
    board_w: Series,
    fan_rpm: Series,
    cpu_mhz: Series,
    load1: Series,
    mem_avail_mb: Series,
    /// OR of every throttle reading in the window (bits 0-3: now).
    throttled_any: u32,
    boot_written_start: Option<u64>,
    boot_written_end: Option<u64>,
    kmsg_dropped: u32,
}

pub struct Collector {
    src: Sources,
    data_dir: PathBuf,
    rig: String,
    w: Window,
    kmsg: Option<File>,
    kmsg_kept: usize,
    usb: Option<BTreeMap<String, String>>,
    throttled_now: Option<u32>,
    ext4_errors: Option<u64>,
    /// Latest readings, for the rules.
    last_temp: Option<f64>,
    last_in_v: Option<f64>,
    /// Storage devices on USB 2 now: port -> product.
    usb_slow: BTreeMap<String, String>,
    /// Findings for the screen (docs/MONITORING.md, Findings), by key.
    active: BTreeMap<String, Finding>,
}

/// Something in the readings the user can act on. Shown as an alert by the core.
#[derive(Debug, Clone, PartialEq, serde::Serialize)]
pub struct Finding {
    pub key: String,
    pub level: &'static str,
    pub text: String,
    pub detail: String,
    /// Cleared after this unless seen again.
    #[serde(skip)]
    pub until: u64,
}

/// A finding stays an hour after its last sign.
pub const FINDING_HOLD_S: u64 = 3600;

impl Collector {
    pub fn new(src: Sources, data_dir: &Path, now: u64) -> Collector {
        let kmsg = if src.kmsg { open_kmsg_at_end() } else { None };
        let rig = fs::read_to_string(src.p("/proc/sys/kernel/hostname"))
            .map(|s| s.trim().to_string())
            .ok()
            .filter(|s| !s.is_empty())
            .unwrap_or_else(|| "rig".into());
        Collector {
            src,
            data_dir: data_dir.to_path_buf(),
            rig,
            w: Window {
                start: now,
                ..Default::default()
            },
            kmsg,
            kmsg_kept: 0,
            usb: None,
            throttled_now: None,
            ext4_errors: None,
            last_temp: None,
            last_in_v: None,
            usb_slow: BTreeMap::new(),
            active: BTreeMap::new(),
        }
    }

    /// Current findings (expired ones dropped).
    pub fn findings(&mut self, now: u64) -> Vec<Finding> {
        self.active.retain(|_, f| f.until > now);
        self.active.values().cloned().collect()
    }

    fn raise(&mut self, now: u64, key: &str, level: &'static str, text: String, detail: &str) {
        self.active.insert(
            key.to_string(),
            Finding {
                key: key.to_string(),
                level,
                text,
                detail: detail.to_string(),
                until: now + FINDING_HOLD_S,
            },
        );
    }

    /// Turn readings and events into advice the user can act on.
    fn rules(&mut self, now: u64, events: &[Value]) {
        if let Some(t) = self.last_temp.filter(|t| *t >= 70.0) {
            self.raise(
                now,
                "hot",
                "amber",
                format!("Running warm ({t:.0} °C)"),
                "Let air reach the vents; keep it out of the sun",
            );
        }
        let thr = self.throttled_now.unwrap_or(0);
        if thr & 0xC != 0 {
            self.raise(
                now,
                "hot",
                "amber",
                "Slowing down to cool".into(),
                "Let air reach the vents; keep it out of the sun",
            );
        }
        let low_v = self.last_in_v.filter(|v| *v < 4.75);
        if thr & 1 != 0 || low_v.is_some() {
            let text = match low_v {
                Some(v) => format!("Power dipped ({v:.2} V)"),
                None => "Power dipped (undervoltage)".into(),
            };
            self.raise(
                now,
                "power",
                "amber",
                text,
                "Charge the bank, or use a shorter, thicker cable",
            );
        }
        for (port, product) in self.usb_slow.clone() {
            self.raise(
                now,
                &format!("usb2:{port}:{product}"),
                "amber",
                format!("{product} is on USB 2 (slow)"),
                "Reseat the cable, or use a blue USB 3 port",
            );
        }
        for e in events {
            let msg = e["data"]["msg"].as_str().unwrap_or("").to_lowercase();
            match e["what"].as_str() {
                Some("bootcard_fs_errors") => self.raise(
                    now,
                    "bootcard",
                    "red",
                    "Boot card has errors".into(),
                    "Swap in the spare boot card soon",
                ),
                Some("kernel") if msg.contains("reset superspeed") || msg.contains("reset high-speed") => self.raise(
                    now,
                    "usb_reset",
                    "amber",
                    "A USB device reset itself".into(),
                    "Usually a loose cable or weak power: check the cables",
                ),
                Some("kernel") if msg.contains("i/o error") || msg.contains("blk_update_request") => self.raise(
                    now,
                    "io_error",
                    "amber",
                    "Read/write errors on a drive".into(),
                    "Check its cable; if it repeats, the card or drive may be failing",
                ),
                _ => {}
            }
        }
    }

    pub fn rig(&self) -> &str {
        &self.rig
    }

    /// One pass: read everything, write events at once, and the summary when the
    /// window is over. Returns the events written (for tests).
    pub fn tick(&mut self, now: u64) -> Vec<Value> {
        let mut events = Vec::new();
        self.sample(&mut events);
        self.rules(now, &events);
        for e in &events {
            self.write(now, e);
        }
        if now.saturating_sub(self.w.start) >= WINDOW_S {
            let s = self.summary(now);
            self.write(now, &s);
            self.w = Window {
                start: now,
                ..Default::default()
            };
            self.kmsg_kept = 0;
        }
        events
    }

    fn sample(&mut self, events: &mut Vec<Value>) {
        let w = &mut self.w;
        w.samples += 1;
        self.last_temp = read_num(&self.src.p("/sys/class/thermal/thermal_zone0/temp")).map(|t| t / 1000.0);
        if let Some(t) = self.last_temp {
            w.temp_c.add(t);
        }
        if let Some(f) = read_num(&self.src.p("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq")) {
            w.cpu_mhz.add(f / 1000.0);
        }
        if let Some(l) = fs::read_to_string(self.src.p("/proc/loadavg"))
            .ok()
            .and_then(|s| s.split_whitespace().next().and_then(|x| x.parse::<f64>().ok()))
        {
            w.load1.add(l);
        }
        if let Some(kb) = fs::read_to_string(self.src.p("/proc/meminfo")).ok().and_then(|m| {
            m.lines()
                .find(|l| l.starts_with("MemAvailable:"))
                .and_then(|l| l.split_whitespace().nth(1)?.parse::<f64>().ok())
        }) {
            w.mem_avail_mb.add(kb / 1024.0);
        }
        if let Some(rpm) = fan_rpm(&self.src.p("/sys/devices/platform/cooling_fan/hwmon")) {
            w.fan_rpm.add(rpm);
        }
        // Boot card: sectors written (field 7 of the block stat), 512 bytes each.
        if let Some(sec) = fs::read_to_string(self.src.p("/sys/block/mmcblk0/stat"))
            .ok()
            .and_then(|s| s.split_whitespace().nth(6)?.parse::<u64>().ok())
        {
            w.boot_written_start.get_or_insert(sec);
            w.boot_written_end = Some(sec);
        }
        // File-system errors on the boot card (ext4 keeps a count).
        if let Some(n) = read_num(&self.src.p("/sys/fs/ext4/mmcblk0p2/errors_count")).map(|v| v as u64) {
            if let Some(prev) = self.ext4_errors {
                if n > prev {
                    events.push(event("bootcard_fs_errors", json!({"count": n, "new": n - prev})));
                }
            }
            self.ext4_errors = Some(n);
        }
        if self.src.vcgencmd {
            if let Some(t) = crate::sysinfo::get_throttled() {
                self.w.throttled_any |= t & 0xF;
                let now_bits = t & 0xF;
                if let Some(prev) = self.throttled_now {
                    if prev != now_bits {
                        events.push(event(
                            "throttle",
                            json!({"from": format!("{prev:#x}"), "to": format!("{now_bits:#x}"),
                                   "undervoltage": now_bits & 1 != 0, "capped": now_bits & 2 != 0,
                                   "throttled": now_bits & 4 != 0, "soft_temp_limit": now_bits & 8 != 0}),
                        ));
                    }
                }
                self.throttled_now = Some(now_bits);
            }
            if let Some(out) = run("vcgencmd", &["pmic_read_adc"]) {
                let (v, watts) = parse_pmic(&out);
                self.last_in_v = v;
                if let Some(v) = v {
                    self.w.in_v.add(v);
                }
                if let Some(p) = watts {
                    self.w.board_w.add(p);
                }
            }
        }
        // USB devices: what is plugged in and at what speed.
        let devs = usb_devices(&self.src.p("/sys/bus/usb/devices"));
        self.usb_slow = devs
            .iter()
            .filter(|(_, d)| d.storage && d.speed > 0 && d.speed < 5000)
            .map(|(k, d)| (k.clone(), d.product.clone()))
            .collect();
        let now_usb: BTreeMap<String, String> = devs.into_iter().map(|(k, d)| (k, d.desc())).collect();
        if let Some(prev) = &self.usb {
            for (k, v) in &now_usb {
                match prev.get(k) {
                    None => events.push(event("usb_added", json!({"port": k, "device": v}))),
                    Some(p) if p != v => events.push(event("usb_changed", json!({"port": k, "from": p, "to": v}))),
                    _ => {}
                }
            }
            for (k, v) in prev {
                if !now_usb.contains_key(k) {
                    events.push(event("usb_removed", json!({"port": k, "device": v})));
                }
            }
        } else {
            events.push(event("usb_present", json!(now_usb)));
        }
        self.usb = Some(now_usb);
        // Kernel messages that matter.
        if let Some(f) = self.kmsg.as_mut() {
            for msg in read_kmsg(f) {
                let low = msg.to_lowercase();
                if KMSG_PATTERNS.iter().any(|p| low.contains(p)) {
                    if self.kmsg_kept < KMSG_MAX {
                        self.kmsg_kept += 1;
                        events.push(event("kernel", json!({"msg": msg})));
                    } else {
                        self.w.kmsg_dropped += 1;
                    }
                }
            }
        }
    }

    fn summary(&self, now: u64) -> Value {
        let w = &self.w;
        let mut m = Map::new();
        m.insert("kind".into(), json!("summary"));
        m.insert("t".into(), json!(now));
        m.insert("from".into(), json!(w.start));
        m.insert("samples".into(), json!(w.samples));
        for (k, s, d) in [
            ("temp_c", &w.temp_c, 1),
            ("in_v", &w.in_v, 3),
            ("board_w", &w.board_w, 2),
            ("fan_rpm", &w.fan_rpm, 0),
            ("cpu_mhz", &w.cpu_mhz, 0),
            ("load1", &w.load1, 2),
            ("mem_avail_mb", &w.mem_avail_mb, 0),
        ] {
            if let Some(v) = s.json(d) {
                m.insert(k.into(), v);
            }
        }
        if self.src.vcgencmd {
            m.insert("throttled_any".into(), json!(format!("{:#x}", w.throttled_any)));
        }
        if let (Some(a), Some(b)) = (w.boot_written_start, w.boot_written_end) {
            m.insert("bootcard_written_kb".into(), json!(b.saturating_sub(a) / 2));
        }
        if w.kmsg_dropped > 0 {
            m.insert("kernel_more".into(), json!(w.kmsg_dropped));
        }
        Value::Object(m)
    }

    fn write(&self, now: u64, v: &Value) {
        let mut v = v.clone();
        if v.get("t").is_none() {
            v["t"] = json!(now);
        }
        let _ = write_line(&self.data_dir, now, &v);
    }

    /// Boot card housekeeping: daily files older than KEEP_DAYS go (the vault and
    /// the NAS keep their copies).
    pub fn rotate(&self, now: u64) {
        let dir = self.data_dir.join(DIR);
        let (oldest, _, _) = local_time(now.saturating_sub(KEEP_DAYS * 86400));
        if let Ok(rd) = fs::read_dir(&dir) {
            for e in rd.flatten() {
                let name = e.file_name().to_string_lossy().into_owned();
                if let Some(day) = name.strip_suffix(".jsonl") {
                    if day.len() == 10 && day < oldest.as_str() {
                        let _ = fs::remove_file(e.path());
                    }
                }
            }
        }
    }
}

fn event(what: &str, data: Value) -> Value {
    json!({"kind": "event", "what": what, "data": data})
}

/// Append one line to the day's file (also used by the core for `run` lines).
pub fn write_line(data_dir: &Path, now: u64, v: &Value) -> std::io::Result<()> {
    let dir = data_dir.join(DIR);
    fs::create_dir_all(&dir)?;
    let (day, _, _) = local_time(now);
    fsutil::append_line_durable(&dir.join(format!("{day}.jsonl")), &v.to_string())
}

fn read_num(p: &Path) -> Option<f64> {
    fs::read_to_string(p).ok()?.trim().parse().ok()
}

fn fan_rpm(hwmon: &Path) -> Option<f64> {
    fs::read_dir(hwmon)
        .ok()?
        .flatten()
        .find_map(|e| read_num(&e.path().join("fan1_input")))
}

fn run(cmd: &str, args: &[&str]) -> Option<String> {
    let o = std::process::Command::new(cmd).args(args).output().ok()?;
    o.status
        .success()
        .then(|| String::from_utf8_lossy(&o.stdout).into_owned())
}

/// `vcgencmd pmic_read_adc`: (input voltage EXT5V_V, board power in W = Σ A×V of
/// the rails). Lines look like `  VDD_CORE_A current(7)=0.81A` / `EXT5V_V volt(24)=5.07V`.
pub fn parse_pmic(out: &str) -> (Option<f64>, Option<f64>) {
    let mut amps: BTreeMap<String, f64> = BTreeMap::new();
    let mut volts: BTreeMap<String, f64> = BTreeMap::new();
    let mut ext5v = None;
    for l in out.lines() {
        let mut it = l.split_whitespace();
        let (Some(name), Some(rest)) = (it.next(), it.next()) else {
            continue;
        };
        let Some(val) = rest.split('=').nth(1) else { continue };
        let num: Option<f64> = val.trim_end_matches(['A', 'V']).parse().ok();
        let Some(num) = num else { continue };
        if name == "EXT5V_V" {
            ext5v = Some(num);
        } else if let Some(rail) = name.strip_suffix("_A") {
            amps.insert(rail.to_string(), num);
        } else if let Some(rail) = name.strip_suffix("_V") {
            volts.insert(rail.to_string(), num);
        }
    }
    let watts: f64 = amps.iter().filter_map(|(k, a)| volts.get(k).map(|v| a * v)).sum();
    (ext5v, (!amps.is_empty()).then_some(watts))
}

struct UsbDev {
    product: String,
    speed: u32,
    /// Mass storage (card reader, drive): interface class 08.
    storage: bool,
}

impl UsbDev {
    fn desc(&self) -> String {
        format!("{} ({} Mb/s)", self.product, self.speed)
    }
}

/// USB devices by port (`4-1.1`). Hubs and root hubs left out.
fn usb_devices(dir: &Path) -> BTreeMap<String, UsbDev> {
    let mut out = BTreeMap::new();
    let Ok(rd) = fs::read_dir(dir) else { return out };
    for e in rd.flatten() {
        let name = e.file_name().to_string_lossy().into_owned();
        if name.starts_with("usb") || name.contains(':') {
            continue;
        }
        let p = e.path();
        let rd = |f: &str| {
            fs::read_to_string(p.join(f))
                .map(|s| s.trim().to_string())
                .unwrap_or_default()
        };
        if rd("bDeviceClass") == "09" {
            continue; // hub
        }
        let product = {
            let pr = rd("product");
            if pr.is_empty() {
                format!("{}:{}", rd("idVendor"), rd("idProduct"))
            } else {
                pr
            }
        };
        let storage = fs::read_dir(&p)
            .map(|d| {
                d.flatten().any(|i| {
                    i.file_name().to_string_lossy().contains(':')
                        && fs::read_to_string(i.path().join("bInterfaceClass"))
                            .map(|c| c.trim() == "08")
                            .unwrap_or(false)
                })
            })
            .unwrap_or(false);
        out.insert(
            name,
            UsbDev {
                product,
                speed: rd("speed").parse().unwrap_or(0),
                storage,
            },
        );
    }
    out
}

fn open_kmsg_at_end() -> Option<File> {
    let f = fs::OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NONBLOCK)
        .open("/dev/kmsg")
        .ok()?;
    use std::os::unix::io::AsRawFd;
    unsafe { libc::lseek(f.as_raw_fd(), 0, libc::SEEK_END) };
    Some(f)
}

/// New kernel messages since the last read (text only).
fn read_kmsg(f: &mut File) -> Vec<String> {
    let mut out = Vec::new();
    let mut buf = vec![0u8; 8192];
    for _ in 0..2000 {
        match f.read(&mut buf) {
            Ok(0) => break,
            Ok(n) => {
                let rec = String::from_utf8_lossy(&buf[..n]);
                if let Some((_, msg)) = rec.split_once(';') {
                    out.push(msg.lines().next().unwrap_or("").to_string());
                }
            }
            // EPIPE: messages were overwritten before we read them; carry on.
            Err(e) if e.raw_os_error() == Some(libc::EPIPE) => continue,
            Err(_) => break,
        }
    }
    out
}

/// Copy the boot card's metric files to the vault's `_logs/metrics/<rig>/` where
/// the vault copy is missing or shorter (the files only grow). Returns how many.
pub fn copy_to_vault(data_dir: &Path, vault_root: &Path, rig: &str) -> usize {
    let src = data_dir.join(DIR);
    let dst = vault_root
        .join("_logs")
        .join("metrics")
        .join(crate::identity::safe(rig));
    let Ok(rd) = fs::read_dir(&src) else { return 0 };
    let mut n = 0;
    for e in rd.flatten() {
        let name = e.file_name();
        if !name.to_string_lossy().ends_with(".jsonl") {
            continue;
        }
        let len = e.metadata().map(|m| m.len()).unwrap_or(0);
        let there = fs::metadata(dst.join(&name)).map(|m| m.len()).unwrap_or(0);
        if len > there {
            if let Ok(data) = fs::read(e.path()) {
                if fsutil::create_dir_all_durable(&dst).is_ok() && fsutil::atomic_write(&dst.join(&name), &data).is_ok()
                {
                    n += 1;
                }
            }
        }
    }
    n
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fake_rig(root: &Path) {
        let w = |rel: &str, s: &str| {
            let p = root.join(rel);
            fs::create_dir_all(p.parent().unwrap()).unwrap();
            fs::write(p, s).unwrap();
        };
        w("proc/sys/kernel/hostname", "OGBpi\n");
        w("sys/class/thermal/thermal_zone0/temp", "52300\n");
        w("sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq", "2400000\n");
        w("proc/loadavg", "0.42 0.30 0.20 1/200 999\n");
        w("proc/meminfo", "MemTotal: 8000000 kB\nMemAvailable: 6000000 kB\n");
        w("sys/block/mmcblk0/stat", "1 2 3 4 5 6 1000 8 9 10 11\n");
        w("sys/fs/ext4/mmcblk0p2/errors_count", "0\n");
        w("sys/bus/usb/devices/4-1/product", "USB3.0 Card Reader\n");
        w("sys/bus/usb/devices/4-1/speed", "5000\n");
        w("sys/bus/usb/devices/4-1/bDeviceClass", "00\n");
        w("sys/bus/usb/devices/4-1/4-1:1.0/bInterfaceClass", "08\n");
        w("sys/bus/usb/devices/usb4/speed", "5000\n");
    }

    #[test]
    fn summary_events_and_rotation() {
        let t = tempfile::tempdir().unwrap();
        let root = t.path().join("root");
        let data = t.path().join("data");
        fake_rig(&root);
        let src = Sources {
            root: root.clone(),
            vcgencmd: false,
            kmsg: false,
        };
        let t0 = 1_796_860_000;
        let mut c = Collector::new(src, &data, t0);
        assert_eq!(c.rig(), "OGBpi");
        let ev = c.tick(t0);
        assert_eq!(ev[0]["what"], "usb_present");
        // Hotter, more written, reader drops to USB 2, a boot-card fs error.
        fs::write(root.join("sys/class/thermal/thermal_zone0/temp"), "61000\n").unwrap();
        fs::write(root.join("sys/block/mmcblk0/stat"), "1 2 3 4 5 6 3048 8 9 10 11\n").unwrap();
        fs::write(root.join("sys/bus/usb/devices/4-1/speed"), "480\n").unwrap();
        fs::write(root.join("sys/fs/ext4/mmcblk0p2/errors_count"), "2\n").unwrap();
        let ev = c.tick(t0 + 15);
        let whats: Vec<&str> = ev.iter().map(|e| e["what"].as_str().unwrap()).collect();
        assert!(
            whats.contains(&"usb_changed") && whats.contains(&"bootcard_fs_errors"),
            "{whats:?}"
        );
        c.tick(t0 + WINDOW_S);
        let (day, _, _) = local_time(t0 + WINDOW_S);
        let text = fs::read_to_string(data.join(DIR).join(format!("{day}.jsonl"))).unwrap();
        let s: Value = text
            .lines()
            .map(|l| serde_json::from_str::<Value>(l).unwrap())
            .find(|v| v["kind"] == "summary")
            .unwrap();
        assert_eq!(s["temp_c"]["max"], 61.0);
        assert_eq!(s["temp_c"]["min"], 52.3);
        assert_eq!(s["bootcard_written_kb"], 1024);
        assert_eq!(s["mem_avail_mb"]["max"], 5859.0);
        // Copy to a vault, twice: the second time nothing changed.
        let vault = t.path().join("vault");
        assert_eq!(copy_to_vault(&data, &vault, "OGBpi"), 1);
        assert_eq!(copy_to_vault(&data, &vault, "OGBpi"), 0);
        assert!(vault.join("_logs/metrics/OGBpi").join(format!("{day}.jsonl")).exists());
        // Rotation: an old day goes, today stays.
        fs::write(data.join(DIR).join("2020-01-01.jsonl"), "{}\n").unwrap();
        c.rotate(t0 + WINDOW_S);
        assert!(!data.join(DIR).join("2020-01-01.jsonl").exists());
        assert!(data.join(DIR).join(format!("{day}.jsonl")).exists());
    }

    #[test]
    fn pmic_power_and_input_voltage() {
        let out = "   3V7_WL_SW_A current(0)=0.10A\n   VDD_CORE_A current(7)=1.00A\n   3V7_WL_SW_V volt(8)=3.70V\n   VDD_CORE_V volt(15)=0.80V\n   EXT5V_V volt(24)=5.08V\n";
        let (v, w) = parse_pmic(out);
        assert_eq!(v, Some(5.08));
        assert!((w.unwrap() - (0.37 + 0.8)).abs() < 1e-9);
    }
}
