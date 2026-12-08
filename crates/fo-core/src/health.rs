//! `fo-health` logic: is every part alive, restart it a few times, then report FAILED.
//!
//! Every pass (about every 15 s):
//! - the core: answers on its socket (systemd itself restarts it);
//! - each watched program (screen, checks, ...): its systemd unit is enabled, its
//!   heartbeat in `/run/ogbpi/hb/<name>.json` is fresh; the screen also must have
//!   drawn the latest `status.json` within ~3 s.
//!
//! On a problem: record the exit status and the last 50 log lines, restart at most
//! 3 times in 10 minutes, then mark FAILED and stop restarting. A Python failure
//! never changes a backup verdict: it is shown as an amber alert.

use std::collections::{BTreeMap, VecDeque};
use std::fs;
use std::path::{Path, PathBuf};

use serde::Serialize;
use serde_json::{json, Value};

pub const MAX_RESTARTS: usize = 3;
pub const RESTART_WINDOW: u64 = 600;
/// The screen must draw a new status within this many seconds.
pub const SCREEN_LAG: u64 = 3;

/// What fo-health needs from systemd (faked in tests).
pub trait System {
    fn enabled(&self, unit: &str) -> bool;
    fn restart(&self, unit: &str) -> Result<(), String>;
    /// e.g. "ActiveState=failed ExecMainStatus=1".
    fn exit_info(&self, unit: &str) -> String;
    fn journal_tail(&self, unit: &str, lines: usize) -> Vec<String>;
}

#[derive(Debug, Clone)]
pub struct Watched {
    pub name: &'static str,
    pub unit: &'static str,
    /// Heartbeat older than this: not alive.
    pub max_age: u64,
    /// The screen: must keep up with status.json.
    pub draws_status: bool,
}

/// The programs watched on the rig. (The core is watched through its socket.)
pub fn default_watched() -> Vec<Watched> {
    vec![
        Watched {
            name: "screen",
            unit: "fo-screen.service",
            max_age: 10,
            draws_status: true,
        },
        Watched {
            name: "checks",
            unit: "fo-checks.service",
            max_age: 60,
            draws_status: false,
        },
    ]
}

#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
pub struct CompState {
    pub state: &'static str,
    pub reason: String,
    pub since: u64,
}

#[derive(Default)]
struct Track {
    restarts: VecDeque<u64>,
    /// Do not judge before this time (just restarted, give it time to start).
    grace_until: u64,
    failed: bool,
}

pub struct Health {
    pub hb_dir: PathBuf,
    pub watched: Vec<Watched>,
    track: BTreeMap<&'static str, Track>,
    pub components: BTreeMap<String, CompState>,
    /// Events not yet accepted by the core.
    pub pending: Vec<String>,
}

fn stamp(t: u64) -> String {
    let (d, hm, _) = crate::core::local_time(t);
    format!("{d} {}:{}", &hm[..2], &hm[2..])
}

impl Health {
    pub fn new(hb_dir: &Path, watched: Vec<Watched>) -> Health {
        Health {
            hb_dir: hb_dir.into(),
            watched,
            track: BTreeMap::new(),
            components: BTreeMap::new(),
            pending: Vec::new(),
        }
    }

    fn set(&mut self, name: &str, state: &'static str, reason: String, now: u64) {
        let changed = self
            .components
            .get(name)
            .map(|c| c.state != state || c.reason != reason)
            .unwrap_or(true);
        if changed {
            // ABSENT at first sight is not news.
            if !(state == "ABSENT" && !self.components.contains_key(name)) {
                let r = if reason.is_empty() {
                    String::new()
                } else {
                    format!(": {reason}")
                };
                self.pending.push(format!("{} {name} {state}{r}", stamp(now)));
            }
            let since = if self.components.get(name).map(|c| c.state) == Some(state) {
                self.components[name].since
            } else {
                now
            };
            self.components.insert(name.into(), CompState { state, reason, since });
        }
    }

    /// One pass. `status` is the core's status, or None if the core didn't answer.
    pub fn check(&mut self, sys: &dyn System, status: Option<&Value>, now: u64) {
        match status {
            Some(_) => self.set("core", "OK", String::new(), now),
            None => self.set("core", "FAILED", "not answering (systemd restarts it)".into(), now),
        }
        for w in self.watched.clone() {
            self.check_one(sys, &w, status, now);
        }
    }

    fn problem(&self, w: &Watched, status: Option<&Value>, now: u64) -> Option<String> {
        let hb = fs::read(self.hb_dir.join(format!("{}.json", w.name)))
            .ok()
            .and_then(|b| serde_json::from_slice::<Value>(&b).ok());
        let Some(hb) = hb else {
            return Some("no heartbeat".into());
        };
        let age = now.saturating_sub(hb["at"].as_u64().unwrap_or(0));
        if age > w.max_age {
            return Some(format!("no heartbeat for {age} s"));
        }
        if let Some(e) = hb["error"].as_str().filter(|e| !e.is_empty()) {
            if hb["fatal"] == true {
                return Some(e.into());
            }
        }
        if w.draws_status {
            if let Some(updated) = status.and_then(|s| s["updated"].as_u64()) {
                let drew = hb["drew"].as_u64().unwrap_or(0);
                if drew < updated && now.saturating_sub(updated) > SCREEN_LAG {
                    return Some(format!(
                        "stuck: last drew the status of {} s ago",
                        now.saturating_sub(drew)
                    ));
                }
            }
        }
        None
    }

    fn check_one(&mut self, sys: &dyn System, w: &Watched, status: Option<&Value>, now: u64) {
        if !sys.enabled(w.unit) {
            self.set(w.name, "ABSENT", "not installed".into(), now);
            return;
        }
        let t = self.track.entry(w.name).or_default();
        if now < t.grace_until {
            return;
        }
        let Some(why) = self.problem(w, status, now) else {
            let t = self.track.get_mut(w.name).unwrap();
            t.failed = false;
            self.set(w.name, "OK", String::new(), now);
            return;
        };
        let t = self.track.get_mut(w.name).unwrap();
        if t.failed {
            return; // FAILED: stop restarting, keep showing why.
        }
        while t
            .restarts
            .front()
            .is_some_and(|&r| now.saturating_sub(r) > RESTART_WINDOW)
        {
            t.restarts.pop_front();
        }
        // Record what happened before restarting.
        let info = sys.exit_info(w.unit);
        let tail = sys.journal_tail(w.unit, 50);
        self.pending
            .push(format!("{} {} problem: {why} ({info})", stamp(now), w.name));
        self.pending.extend(tail.into_iter().map(|l| format!("    {l}")));
        let t = self.track.get_mut(w.name).unwrap();
        if t.restarts.len() >= MAX_RESTARTS {
            t.failed = true;
            let reason = format!("{why}; restarted {MAX_RESTARTS} times in 10 min, stopped trying");
            self.set(w.name, "FAILED", reason, now);
            return;
        }
        t.restarts.push_back(now);
        t.grace_until = now + w.max_age.max(10);
        let n = t.restarts.len();
        let reason = match sys.restart(w.unit) {
            Ok(()) => format!("{why}; restarted ({n}/{MAX_RESTARTS})"),
            Err(e) => format!("{why}; restart failed: {e}"),
        };
        self.set(w.name, "DEGRADED", reason, now);
    }

    /// The report sent to the core (`health-report`), and kept in `/run` as health.json.
    pub fn report(&self) -> Value {
        json!({"components": self.components, "events": self.pending})
    }
}

// ---- boot card housekeeping -------------------------------------------------------

/// Thumbnail cache cap on the boot card data partition.
pub const THUMB_CAP: u64 = 4_000_000_000;
/// Logs on the boot card are rotated (one old copy kept) above this size.
pub const LOG_CAP: u64 = 20_000_000;

fn files_under(dir: &Path, out: &mut Vec<(PathBuf, u64, std::time::SystemTime)>) {
    let Ok(d) = fs::read_dir(dir) else { return };
    for e in d.flatten() {
        let Ok(m) = e.metadata() else { continue };
        if m.is_dir() {
            files_under(&e.path(), out);
        } else if m.is_file() {
            out.push((e.path(), m.len(), m.modified().unwrap_or(std::time::UNIX_EPOCH)));
        }
    }
}

/// Boot card housekeeping (never the vault): cap the thumbnail cache (oldest
/// first, regenerable), rotate big logs, and report free space.
/// Returns (state, reason) for the "bootcard" component.
pub fn housekeep(data_dir: &Path) -> (&'static str, String) {
    let mut thumbs = Vec::new();
    files_under(&data_dir.join("screen/thumbs"), &mut thumbs);
    let total: u64 = thumbs.iter().map(|t| t.1).sum();
    if total > THUMB_CAP {
        thumbs.sort_by_key(|t| t.2);
        let mut size = total;
        for (p, n, _) in thumbs {
            if size <= THUMB_CAP * 8 / 10 {
                break;
            }
            if fs::remove_file(&p).is_ok() {
                size -= n;
            }
        }
    }
    for log in ["core.log", "fo-ctl.log", "health.log"] {
        let p = data_dir.join(log);
        if fs::metadata(&p).map(|m| m.len() > LOG_CAP).unwrap_or(false) {
            let _ = fs::rename(&p, data_dir.join(format!("{log}.1")));
        }
    }
    let c = std::ffi::CString::new(data_dir.as_os_str().as_encoded_bytes()).unwrap_or_default();
    let mut sv: libc::statvfs = unsafe { std::mem::zeroed() };
    if unsafe { libc::statvfs(c.as_ptr(), &mut sv) } != 0 || sv.f_blocks == 0 {
        return ("OK", String::new());
    }
    let free = sv.f_bavail as f64 / sv.f_blocks as f64;
    if free < 0.10 {
        (
            "FAILED",
            format!("boot card data {:.0}% free: shot checks pause", free * 100.0),
        )
    } else if free < 0.20 {
        ("DEGRADED", format!("boot card data {:.0}% free", free * 100.0))
    } else {
        ("OK", String::new())
    }
}

impl Health {
    /// Record the boot card state (from `housekeep`).
    pub fn set_bootcard(&mut self, state: &'static str, reason: String, now: u64) {
        self.set("bootcard", state, reason, now);
    }

    pub fn screen_failed(&self) -> Option<String> {
        self.components
            .get("screen")
            .filter(|c| c.state == "FAILED")
            .map(|c| c.reason.clone())
    }
}

/// The real systemd, through `systemctl` and `journalctl`.
pub struct Systemd;

fn out(cmd: &str, args: &[&str]) -> Result<String, String> {
    let o = std::process::Command::new(cmd)
        .args(args)
        .output()
        .map_err(|e| e.to_string())?;
    if o.status.success() {
        Ok(String::from_utf8_lossy(&o.stdout).trim().to_string())
    } else {
        Err(String::from_utf8_lossy(&o.stderr).trim().to_string())
    }
}

impl System for Systemd {
    fn enabled(&self, unit: &str) -> bool {
        out("systemctl", &["is-enabled", "--quiet", unit]).is_ok()
    }
    fn restart(&self, unit: &str) -> Result<(), String> {
        out("systemctl", &["restart", "--no-block", unit]).map(|_| ())
    }
    fn exit_info(&self, unit: &str) -> String {
        out(
            "systemctl",
            &["show", "-p", "ActiveState,SubState,ExecMainStatus,NRestarts", unit],
        )
        .map(|s| s.replace('\n', " "))
        .unwrap_or_else(|e| e)
    }
    fn journal_tail(&self, unit: &str, lines: usize) -> Vec<String> {
        out(
            "journalctl",
            &["-u", unit, "-n", &lines.to_string(), "--no-pager", "-o", "short-iso"],
        )
        .map(|s| s.lines().map(str::to_string).collect())
        .unwrap_or_default()
    }
}
