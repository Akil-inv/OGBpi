//! The core service's state: vault slot, cards, queue, questions, runs.
//!
//! One `Core` per rig. Disk events come from udev (through `fo-ctl`), answers
//! and actions from the screen (through `fo-ctl`). Every change is published to
//! `status.json` for the screen and `fo-health`.

use std::collections::{BTreeMap, BTreeSet, VecDeque};
use std::fs;
use std::io;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Condvar, Mutex};
use std::time::{Instant, SystemTime, UNIX_EPOCH};

use serde::Serialize;
use serde_json::{json, Value};

use crate::classify::{classify, Decision, Facts, Kind};
use crate::config::Config;
use crate::disk::{self, MountMode, Probe};
use crate::engine::{self, Event, Faults, Job, Outcome, RunError, Verdict};
use crate::flight;
use crate::fsutil;
use crate::identity::{self, Registry, VaultMarker};
use crate::metrics;
use crate::question::Questions;
use crate::reverify::{self, ReverifyJob, ReverifyOutcome, ReverifyResult};
use crate::sysinfo::{self, Led, LedPath};
use crate::vaultcheck::{self, CheckOutcome};

pub const STATUS_VERSION: u32 = 1;

/// Everything that touches real block devices, so the core can be tested with folders.
pub trait DiskOps: Send + Sync {
    fn probe(&self, dev: &Path) -> io::Result<Probe>;
    fn lock_card(&self, dev: &Path) -> io::Result<()>;
    fn unlock_for_vault(&self, dev: &Path) -> io::Result<()>;
    /// Mount and return the folder to use as the disk's root.
    fn mount(&self, dev: &Path, at: &Path, fs_type: &str, mode: MountMode) -> io::Result<PathBuf>;
    fn unmount(&self, at: &Path) -> io::Result<()>;
    /// Unmount a disk that was pulled out (lazy).
    fn detach(&self, at: &Path);
    /// Where the device is mounted now, if anywhere.
    fn mounted_at(&self, _dev: &Path) -> Option<PathBuf> {
        None
    }
    /// Give a disk that just appeared a moment to settle (a reader announces its
    /// slots before a card is in, and a card being pulled is still listed).
    /// False: no media, or the device is gone; nothing to report.
    fn settle(&self, _dev: &Path) -> bool {
        true
    }
}

/// The real thing.
pub struct RealDisks;

impl DiskOps for RealDisks {
    fn probe(&self, dev: &Path) -> io::Result<Probe> {
        disk::probe(dev)
    }
    fn lock_card(&self, dev: &Path) -> io::Result<()> {
        disk::lock_card(dev)
    }
    fn unlock_for_vault(&self, dev: &Path) -> io::Result<()> {
        disk::unlock_for_vault(dev)
    }
    fn mount(&self, dev: &Path, at: &Path, fs_type: &str, mode: MountMode) -> io::Result<PathBuf> {
        disk::mount(dev, at, fs_type, mode)?;
        Ok(at.to_path_buf())
    }
    fn unmount(&self, at: &Path) -> io::Result<()> {
        disk::unmount(at)
    }
    fn mounted_at(&self, dev: &Path) -> Option<PathBuf> {
        disk::mounted_at(dev)
    }
    fn settle(&self, dev: &Path) -> bool {
        disk::settle(dev, std::time::Duration::from_secs(3))
    }
    fn detach(&self, at: &Path) {
        if let Ok(c) = std::ffi::CString::new(at.as_os_str().as_encoded_bytes()) {
            unsafe { libc::umount2(c.as_ptr(), libc::MNT_DETACH) };
        }
    }
}

pub struct Paths {
    /// Boot card data partition (registry, ...).
    pub data_dir: PathBuf,
    /// Where disks are mounted.
    pub mount_base: PathBuf,
    /// `status.json` (in RAM, /run). Heartbeats are in `hb/` next to it.
    pub status_file: PathBuf,
    /// Radio switches (`/sys/class/rfkill`).
    pub rfkill_dir: PathBuf,
    /// The setup file (`ogbpi.toml`), replaced by `config apply`.
    pub config_file: PathBuf,
    /// The green LED, if any.
    pub led: Option<PathBuf>,
    /// Act on the real system (CPU governor, freezing background programs). Off in tests.
    pub hw: bool,
}

impl Paths {
    /// The usual layout: data on the boot card, status in RAM.
    pub fn new(data_dir: &Path, run_dir: &Path) -> Paths {
        Paths {
            data_dir: data_dir.into(),
            mount_base: run_dir.join("mnt"),
            status_file: run_dir.join("status.json"),
            rfkill_dir: PathBuf::from(crate::flight::SYSFS),
            config_file: data_dir.join("ogbpi.toml"),
            led: LedPath::find().0,
            hw: true,
        }
    }
    /// For tests: everything under one folder, no hardware.
    pub fn under(dir: &Path) -> Paths {
        Paths {
            data_dir: dir.join("data"),
            mount_base: dir.join("mnt"),
            status_file: dir.join("run/status.json"),
            rfkill_dir: dir.join("rfkill"),
            config_file: dir.join("data/ogbpi.toml"),
            led: None,
            hw: false,
        }
    }
    fn heartbeats(&self) -> PathBuf {
        self.status_file.parent().unwrap_or(Path::new("/")).join("hb")
    }
}

/// The alert shown while the clock can't be trusted (docs/DECISIONS.md, Time).
const CLOCK_ALERT: &str = "Clock not set";

/// Alerts about the power profile all start with this (kept in step with the switch).
const PROFILE_ALERT: &str = "Profile: ";

/// The power profile (docs/DECISIONS.md, Power profiles): **test bed** (never
/// powers off by itself) only while the mirror is on and "In field" is switched
/// off; **field** otherwise.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Profile {
    Field,
    Testbed,
}

fn profile_alert(p: Profile, idle_zero: bool) -> Option<(&'static str, String)> {
    match p {
        // Test bed: the amber chip in the top bar says it; an alert that can't be dismissed was clutter.
        Profile::Testbed => None,
        Profile::Field if idle_zero => Some((
            "amber",
            format!("{PROFILE_ALERT}idle_shutdown_min 0 is no longer used: 15 applies"),
        )),
        Profile::Field => None,
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct Alert {
    pub id: u64,
    pub level: &'static str,
    pub text: String,
    pub at: u64,
    /// What to do about it (findings from the monitoring layer).
    #[serde(skip_serializing_if = "String::is_empty")]
    pub detail: String,
    /// Set for findings: the alert follows the finding of that key.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub key: Option<String>,
    /// Shown while its state lasts (Test bed, clock not set): can't be dismissed.
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    pub pinned: bool,
    /// The device it is about: cleared when that device goes.
    #[serde(skip)]
    pub dev: Option<String>,
    /// The card it is about: cleared when that card next backs up green.
    #[serde(skip)]
    pub card: Option<String>,
}

#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
enum CardState {
    WaitingForVault,
    Queued,
    Running,
    Done,
}

#[derive(Debug, Clone, Serialize)]
struct CardSlot {
    dev: String,
    label: String,
    card_id: String,
    #[serde(skip)]
    root: PathBuf,
    #[serde(skip)]
    mount: PathBuf,
    #[serde(skip)]
    probe: Probe,
    state: CardState,
}

#[derive(Debug, Clone)]
struct VaultSlot {
    dev: String,
    root: PathBuf,
    mount: PathBuf,
    marker: VaultMarker,
    probe: Probe,
}

#[derive(Debug, Clone, Serialize, Default)]
struct RunView {
    /// "backup" or "reverify".
    kind: &'static str,
    /// Session folder (backup), once known.
    session: Option<String>,
    started: u64,
    card_usb_mbps: Option<u32>,
    dev: String,
    card_id: String,
    label: String,
    phase: &'static str,
    files_on_card: usize,
    to_copy: usize,
    bytes_to_copy: u64,
    skipped: usize,
    read_bytes: u64,
    verified_bytes: u64,
    verified_files: usize,
    failed: Vec<String>,
    recopies: usize,
    /// When the card was fully read (backup), for the card read speed.
    card_done_at: Option<u64>,
}

#[derive(Debug, Clone, Serialize)]
struct LastRun {
    card_id: String,
    label: String,
    verdict: Option<Verdict>,
    /// Plain words for the screen when there is no verdict (refused before writing).
    refused: Option<String>,
    outcome: Option<Outcome>,
    finished_at: u64,
    #[serde(default)]
    kind: &'static str,
    reverify: Option<ReverifyOutcome>,
}

struct Pending {
    probe: Probe,
    root: PathBuf,
    mount: PathBuf,
}

#[derive(Default)]
struct State {
    vault: Option<VaultSlot>,
    cards: BTreeMap<String, CardSlot>,
    pending: BTreeMap<String, Pending>,
    ignored: BTreeMap<String, String>,
    /// A vault closed with Eject and still plugged in: (device, label).
    ejected: Option<(String, String)>,
    queue: VecDeque<String>,
    questions: Questions,
    run: Option<RunView>,
    last: Vec<LastRun>,
    alerts: Vec<Alert>,
    /// Finding keys the user dismissed (until the finding clears or a reboot).
    dismissed_findings: BTreeSet<String>,
    stopping: bool,
    stop_flag: Arc<AtomicBool>,
    last_status_write: Option<Instant>,
    flight: Option<flight::Report>,
    /// Last activity, for idle shutdown.
    last_active: Option<Instant>,
    /// Latest report from fo-health.
    health: Value,
    /// Health events waiting for a vault to be written to `_logs/health.log`.
    health_backlog: Vec<String>,
    next_alert: u64,
    /// Cards asked to be re-verified (their next queue turn is a re-verify).
    reverify: BTreeSet<String>,
    system: sysinfo::System,
    history: VecDeque<Value>,
    vault_check: Option<VaultCheckView>,
    throttled_at_start: Option<u32>,
}

#[derive(Debug, Clone, Serialize, Default)]
struct VaultCheckView {
    running: bool,
    last: Option<CheckOutcome>,
    /// Stop flag of the running check.
    #[serde(skip)]
    stop: Arc<AtomicBool>,
}

pub struct Core {
    st: Mutex<State>,
    idle: Condvar,
    /// Held while a finished run's log is written to the vault (outside the state
    /// lock); shutdown and `wait_idle` take it so they never race those writes.
    vault_io: Mutex<()>,
    ops: Arc<dyn DiskOps>,
    paths: Paths,
    cfg: Mutex<Config>,
    /// Test hooks passed to every backup run.
    pub faults: Mutex<Faults>,
    led: LedPath,
    /// Powers the rig off (set by fo-core; the overnight check uses it when done).
    pub power_off: Mutex<Option<Box<dyn Fn() + Send>>>,
}

pub fn now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

#[allow(deprecated)] // libc::time_t on musl
/// Local time parts for folder names: ("2026-12-20", "0614", "06:14 IST").
pub fn local_time(t: u64) -> (String, String, String) {
    let tt = t as libc::time_t;
    let mut tm: libc::tm = unsafe { std::mem::zeroed() };
    unsafe { libc::localtime_r(&tt, &mut tm) };
    let zone = if tm.tm_zone.is_null() {
        String::new()
    } else {
        unsafe { std::ffi::CStr::from_ptr(tm.tm_zone) }
            .to_string_lossy()
            .into_owned()
    };
    (
        format!("{:04}-{:02}-{:02}", tm.tm_year + 1900, tm.tm_mon + 1, tm.tm_mday),
        format!("{:02}{:02}", tm.tm_hour, tm.tm_min),
        format!("{:02}:{:02} {zone}", tm.tm_hour, tm.tm_min).trim().to_string(),
    )
}

fn dev_name(dev: &str) -> String {
    Path::new(dev)
        .file_name()
        .map(|n| n.to_string_lossy().into_owned())
        .unwrap_or_else(|| "disk".into())
}

impl Core {
    pub fn new(ops: Arc<dyn DiskOps>, paths: Paths, cfg: Config) -> Arc<Core> {
        let paths_led = paths.led.clone();
        let core = Arc::new(Core {
            st: Mutex::new(State::default()),
            idle: Condvar::new(),
            vault_io: Mutex::new(()),
            ops,
            paths,
            cfg: Mutex::new(cfg),
            faults: Mutex::new(Faults::default()),
            led: LedPath(paths_led),
            power_off: Mutex::new(None),
        });
        {
            let mut st = core.st.lock().unwrap();
            st.history = load_history(&core.paths.data_dir);
            let last = fs::read(core.paths.data_dir.join(VAULTCHECK_LAST))
                .ok()
                .and_then(|b| serde_json::from_slice(&b).ok());
            st.vault_check = Some(VaultCheckView {
                last,
                ..Default::default()
            });
            core.publish(&mut st, true);
        }
        core.led.set(Led::Idle);
        core
    }

    pub fn config(&self) -> Config {
        self.cfg.lock().unwrap().clone()
    }

    fn pin_last(st: &mut State, detail: &str) {
        if let Some(a) = st.alerts.last_mut() {
            a.pinned = true;
            if !detail.is_empty() {
                a.detail = detail.into();
            }
        }
    }

    fn alert(st: &mut State, level: &'static str, text: impl Into<String>) {
        st.next_alert += 1;
        let id = st.next_alert;
        st.alerts.push(Alert {
            id,
            level,
            text: text.into(),
            at: now(),
            detail: String::new(),
            key: None,
            pinned: false,
            dev: None,
            card: None,
        });
        if st.alerts.len() > 50 {
            st.alerts.remove(0);
        }
    }

    /// An alert about one device: it goes when the device goes.
    fn alert_dev(st: &mut State, dev: &str, text: impl Into<String>) {
        Self::alert(st, "red", text);
        if let Some(a) = st.alerts.last_mut() {
            a.dev = Some(dev.into());
        }
    }

    /// A red alert about a card at risk: it goes when that card backs up green.
    fn alert_card(st: &mut State, card_id: &str, text: impl Into<String>) {
        Self::alert(st, "red", text);
        if let Some(a) = st.alerts.last_mut() {
            a.card = Some(card_id.into());
        }
    }

    // ---- disk events ------------------------------------------------------------------

    /// A disk appeared (from udev). Never writes to it.
    pub fn disk_added(self: &Arc<Self>, dev: &Path) -> Result<Value, String> {
        let devs = dev.to_string_lossy().into_owned();
        // Outside the lock: an empty reader slot or a card being pulled is not news.
        if !self.ops.settle(dev) {
            return Ok(json!({"no_media": true}));
        }
        let mut st = self.st.lock().unwrap();
        if st.stopping {
            return Err("shutting down: not accepting disks".into());
        }
        if st.cards.contains_key(&devs)
            || st.pending.contains_key(&devs)
            || st.vault.as_ref().map(|v| v.dev == devs) == Some(true)
            || st.ejected.as_ref().map(|e| e.0 == devs) == Some(true)
        {
            return Ok(json!({"already": true}));
        }
        // Still mounted (e.g. left by a core that was killed): never lock it read-only
        // under an open file system. Start-up releases our own leftovers first.
        if let Some(at) = self.ops.mounted_at(dev) {
            Self::alert_dev(
                &mut st,
                &devs,
                format!(
                    "Disk {} is already in use ({}): unplug and replug it",
                    dev_name(&devs),
                    at.display()
                ),
            );
            self.publish(&mut st, true);
            return Err(format!("already mounted at {}", at.display()));
        }
        let probe = match self.ops.probe(dev) {
            Ok(p) => p,
            Err(e) => {
                Self::alert_dev(&mut st, &devs, format!("Can't read disk {}: {e}", dev_name(&devs)));
                self.publish(&mut st, true);
                return Err(format!("can't read disk: {e}"));
            }
        };
        // Every new disk is locked and mounted read-only first, whatever it turns out to be.
        let mount = self.paths.mount_base.join(format!("disk-{}", dev_name(&devs)));
        let root = match self
            .ops
            .lock_card(dev)
            .and_then(|()| self.ops.mount(dev, &mount, &probe.fs_type, MountMode::ReadOnly))
        {
            Ok(r) => r,
            Err(e) => {
                Self::alert_dev(&mut st, &devs, format!("Can't read card {}: {e}", probe.label));
                self.publish(&mut st, true);
                return Err(format!("can't read card: {e}"));
            }
        };
        let cfg = self.config();
        let marker = identity::read_marker(&root).ok().flatten();
        let reg = Registry::load(&self.paths.data_dir).map_err(|e| e.to_string())?;
        let cid = identity::card_id(&probe);
        let facts = Facts {
            vault_active: st.vault.is_some(),
            has_marker: marker.is_some(),
            known_vault: marker
                .as_ref()
                .map(|m| identity::marker_matches(m, &probe))
                .unwrap_or(false),
            known_card: reg.cards.contains_key(&cid),
            size: probe.size,
            used: disk::content_bytes(&root, 200_000),
            camera_bytes: disk::camera_bytes(&root),
        };
        let decision = classify(&facts, cfg.vault_min_size());
        let pending = Pending { probe, root, mount };
        let r = match &decision {
            Decision::AdoptVault => {
                self.adopt_vault(&mut st, &devs, pending, marker.expect("known vault has a marker"))
            }
            Decision::CameraCard => self.accept_card(&mut st, &devs, pending),
            Decision::IgnoreSecondVault => {
                let _ = self.ops.unmount(&pending.mount);
                st.ignored.insert(devs.clone(), pending.probe.label.clone());
                Self::alert(&mut st, "amber", "Second vault ignored: only one vault at a time");
                Ok(())
            }
            Decision::Ask { suggest, indicator } => {
                let id = st.questions.ask(
                    &devs,
                    &pending.probe.label,
                    pending.probe.size,
                    facts.camera_bytes,
                    *suggest,
                    indicator.clone(),
                );
                st.pending.insert(devs.clone(), pending);
                let _ = id;
                Ok(())
            }
        };
        self.publish(&mut st, true);
        drop(st);
        self.kick();
        r.map(|()| json!({"decision": decision}))
    }

    /// A disk left (from udev): pulled, or unplugged.
    pub fn disk_removed(self: &Arc<Self>, dev: &Path) {
        let devs = dev.to_string_lossy().into_owned();
        let mut st = self.st.lock().unwrap();
        st.alerts.retain(|a| a.dev.as_deref() != Some(devs.as_str()));
        if st.ejected.as_ref().map(|e| e.0 == devs) == Some(true) {
            st.ejected = None;
        }
        st.questions.cancel_for(&devs);
        if let Some(p) = st.pending.remove(&devs) {
            self.ops.detach(&p.mount);
        }
        st.ignored.remove(&devs);
        if let Some(c) = st.cards.remove(&devs) {
            st.queue.retain(|d| d != &devs);
            // After CARD DONE the card has been read in full: pulling it is expected.
            let read_done = st.run.as_ref().is_some_and(|r| r.dev == devs && r.phase == "card_done");
            if c.state == CardState::Running && !read_done {
                Self::alert_card(&mut st, &c.card_id, format!("Card {} removed during backup", c.label));
            }
            self.ops.detach(&c.mount);
        }
        if st.vault.as_ref().map(|v| v.dev == devs) == Some(true) {
            let v = st.vault.take().unwrap();
            if let Some(id) = st.run.as_ref().map(|r| r.card_id.clone()) {
                Self::alert_card(&mut st, &id, "Vault removed during backup");
            }
            self.ops.detach(&v.mount);
            // Cards present now wait for a vault again.
            for c in st.cards.values_mut() {
                if c.state == CardState::Queued {
                    c.state = CardState::WaitingForVault;
                }
            }
            st.queue.clear();
        }
        self.publish(&mut st, true);
    }

    fn adopt_vault(&self, st: &mut State, dev: &str, p: Pending, marker: VaultMarker) -> Result<(), String> {
        // Remount read-write: unlock first (a reader may still carry a card's read-only flag).
        let _ = self.ops.unmount(&p.mount);
        let vmount = self.paths.mount_base.join("vault");
        let root = self
            .ops
            .unlock_for_vault(Path::new(dev))
            .and_then(|()| {
                self.ops
                    .mount(Path::new(dev), &vmount, &p.probe.fs_type, MountMode::ReadWrite)
            })
            .map_err(|e| {
                Self::alert(st, "red", format!("Vault can't be opened for writing: {e}"));
                e.to_string()
            })?;
        let recovered = engine::recover_vault(&root).map_err(|e| e.to_string())?;
        if recovered > 0 {
            Self::alert(
                st,
                "amber",
                format!("Vault was unplugged mid-copy: {recovered} unfinished copies cleaned up"),
            );
        }
        let mut reg = Registry::load(&self.paths.data_dir).map_err(|e| e.to_string())?;
        reg.note_vault(&marker, &p.probe, now());
        reg.save(&self.paths.data_dir).map_err(|e| e.to_string())?;
        Self::write_health_logs(&root, &st.health, &std::mem::take(&mut st.health_backlog));
        st.vault = Some(VaultSlot {
            dev: dev.into(),
            root,
            mount: vmount,
            marker,
            probe: p.probe,
        });
        for (d, c) in st.cards.iter_mut() {
            if c.state == CardState::WaitingForVault {
                c.state = CardState::Queued;
                st.queue.push_back(d.clone());
            }
        }
        Ok(())
    }

    fn accept_card(&self, st: &mut State, dev: &str, p: Pending) -> Result<(), String> {
        let cid = identity::card_id(&p.probe);
        let mut reg = Registry::load(&self.paths.data_dir).map_err(|e| e.to_string())?;
        reg.note_card(&cid, &p.probe, now());
        reg.save(&self.paths.data_dir).map_err(|e| e.to_string())?;
        let state = if st.vault.is_some() {
            CardState::Queued
        } else {
            CardState::WaitingForVault
        };
        if state == CardState::Queued {
            st.queue.push_back(dev.into());
        }
        st.cards.insert(
            dev.into(),
            CardSlot {
                dev: dev.into(),
                label: p.probe.label.clone(),
                card_id: cid,
                root: p.root,
                mount: p.mount,
                probe: p.probe,
                state,
            },
        );
        Ok(())
    }

    // ---- answers and actions ------------------------------------------------------------

    /// The user's answer to a question. Vault needs `confirm` (double-tap).
    pub fn answer(self: &Arc<Self>, id: u64, choice: Kind, confirm: bool) -> Result<Value, String> {
        let mut st = self.st.lock().unwrap();
        let dev = st.questions.open().iter().find(|q| q.id == id).map(|q| q.dev.clone());
        let present = dev.as_ref().map(|d| st.pending.contains_key(d)).unwrap_or(false);
        let q = st
            .questions
            .answer(id, choice, confirm, present)
            .map_err(|e| e.to_string())?;
        let p = st.pending.remove(&q.dev).ok_or("disk no longer present")?;
        let r = match choice {
            Kind::CameraCard => self.accept_card(&mut st, &q.dev, p),
            Kind::Vault => {
                if st.vault.is_some() {
                    Err("a vault is already active".to_string())
                } else {
                    // Writing the marker needs the disk read-write.
                    let _ = self.ops.unmount(&p.mount);
                    let vmount = self.paths.mount_base.join("vault");
                    match self
                        .ops
                        .unlock_for_vault(Path::new(&q.dev))
                        .and_then(|()| {
                            self.ops
                                .mount(Path::new(&q.dev), &vmount, &p.probe.fs_type, MountMode::ReadWrite)
                        })
                        .and_then(|root| identity::enroll_vault(&root, &p.probe.uuid, now()).map(|m| (root, m)))
                    {
                        Ok((root, marker)) => {
                            let _ = self.ops.unmount(&vmount);
                            let pending = Pending {
                                probe: p.probe,
                                root,
                                mount: vmount,
                            };
                            self.adopt_vault(&mut st, &q.dev, pending, marker)
                        }
                        Err(e) => Err(format!("couldn't set up the vault: {e}")),
                    }
                }
            }
        };
        log_line(
            &self.paths.data_dir,
            &json!({"answer": id, "dev": q.dev, "choice": choice, "indicator": q.indicator, "ok": r.is_ok()}),
        );
        if let Err(e) = &r {
            Self::alert(&mut st, "red", e.clone());
        }
        self.publish(&mut st, true);
        drop(st);
        self.kick();
        r.map(|()| json!({"ok": true}))
    }

    /// Set the owner of a session: appended to `.offload/owner.jsonl`, shown in SESSION.txt.
    pub fn set_owner(&self, session: &str, user: &str) -> Result<Value, String> {
        let cfg = self.config();
        if !cfg.users.iter().any(|u| u == user) {
            return Err(format!("unknown user {user}"));
        }
        if session.is_empty() || session.contains('/') || session.starts_with('.') {
            return Err("bad session name".into());
        }
        let st = self.st.lock().unwrap();
        let vault = st.vault.as_ref().ok_or("no vault")?;
        let dir = vault.root.join("DUMPS").join(session);
        if !dir.join(".offload").is_dir() {
            return Err("no such session".into());
        }
        let line = json!({"owner": user, "at": now()}).to_string();
        fsutil::append_line_durable(&dir.join(".offload").join("owner.jsonl"), &line).map_err(|e| e.to_string())?;
        // During the copy SESSION.txt is not written yet: the engine reads owner.jsonl at the end.
        let Ok(txt) = fs::read_to_string(dir.join("SESSION.txt")) else {
            return Ok(json!({"ok": true}));
        };
        let new: String = txt
            .lines()
            .map(|l| {
                if l.starts_with("Owner:") {
                    format!("Owner:     {user}")
                } else {
                    l.to_string()
                }
            })
            .collect::<Vec<_>>()
            .join("\n")
            + "\n";
        fsutil::atomic_write(&dir.join("SESSION.txt"), new.as_bytes()).map_err(|e| e.to_string())?;
        Ok(json!({"ok": true}))
    }

    /// Review notes from the screen, added to `<session>/.offload/review.jsonl`: one line
    /// per note, never rewritten (the last line about a file is the current one).
    /// `mark`: keep / reject / null (cleared). `checks`: what the shot checks found about a
    /// photo. `session`: about the whole backup.
    pub fn review_note(&self, session: &str, notes: &[Value]) -> Result<Value, String> {
        if session.is_empty() || session.contains('/') || session.starts_with('.') {
            return Err("bad session name".into());
        }
        if notes.is_empty() || notes.len() > 2000 {
            return Err("1 to 2000 notes".into());
        }
        let at = now();
        let mut lines = Vec::with_capacity(notes.len());
        for n in notes {
            if n["kind"] == "session" {
                // About the whole backup (camera clock, frames missing, ...): no file.
                let mut n = n.clone();
                n["at"] = json!(at);
                lines.push(n.to_string());
                continue;
            }
            let file = n["file"].as_str().ok_or("note without file")?;
            if file.is_empty() || file.starts_with('/') || file.split('/').any(|p| p == ".." || p == ".") {
                return Err(format!("bad file {file:?}"));
            }
            match n["kind"].as_str() {
                Some("mark") => {
                    if !(n["mark"].is_null() || n["mark"] == "keep" || n["mark"] == "reject") {
                        return Err("mark is keep, reject or null".into());
                    }
                }
                Some("checks") => {}
                _ => return Err("kind is mark, checks or session".into()),
            }
            let mut n = n.clone();
            n["at"] = json!(at);
            lines.push(n.to_string());
        }
        let st = self.st.lock().unwrap();
        let vault = st.vault.as_ref().ok_or("no vault")?;
        let dir = vault.root.join("DUMPS").join(session).join(".offload");
        if !dir.is_dir() {
            return Err("no such session".into());
        }
        fsutil::append_line_durable(&dir.join("review.jsonl"), &lines.join("\n")).map_err(|e| e.to_string())?;
        Ok(json!({"ok": true, "written": lines.len()}))
    }

    /// Close the vault so it can be unplugged: to swap in one with more space, or to
    /// back up someone else's cards to their own disk. Not while a backup runs.
    /// Cards still in wait for the next vault; one that didn't finish (vault full,
    /// failed) is tried again there.
    pub fn eject_vault(&self) -> Result<Value, String> {
        let mut st = self.st.lock().unwrap();
        if let Some(vc) = st.vault_check.as_ref() {
            vc.stop.store(true, Ordering::SeqCst);
        }
        // Give a vault check up to 10 s to let go of the vault.
        for _ in 0..100 {
            if !st.vault_check.as_ref().is_some_and(|v| v.running) {
                break;
            }
            drop(st);
            std::thread::sleep(std::time::Duration::from_millis(100));
            st = self.st.lock().unwrap();
        }
        if st.run.is_some() {
            return Err("Backup running: eject the vault when it is done".into());
        }
        if st.vault_check.as_ref().is_some_and(|v| v.running) {
            return Err("Vault check still stopping: try again".into());
        }
        drop(self.vault_io.lock().unwrap()); // the last run's vault log is written
        let v = st.vault.take().ok_or("No vault in")?;
        unsafe { libc::sync() };
        let clean = self.ops.unmount(&v.mount).is_ok();
        if !clean {
            // Something still has a file open: read-only first (nothing left to write),
            // then let go of it.
            let _ = disk::remount_readonly(&v.mount);
            self.ops.detach(&v.mount);
        }
        st.ejected = Some((v.dev.clone(), v.probe.label.clone()));
        let unfinished = |st: &State, id: &str| {
            st.last
                .iter()
                .find(|l| l.card_id == id && l.kind == "backup")
                .is_some_and(|l| l.verdict != Some(Verdict::Green))
        };
        let again: Vec<String> = st
            .cards
            .iter()
            .filter(|(_, c)| {
                c.state == CardState::Queued || (c.state == CardState::Done && unfinished(&st, &c.card_id))
            })
            .map(|(d, _)| d.clone())
            .collect();
        for d in again {
            if let Some(c) = st.cards.get_mut(&d) {
                c.state = CardState::WaitingForVault;
            }
        }
        st.queue.clear();
        log_line(&self.paths.data_dir, &json!({"eject_vault": v.probe.label, "clean": clean}));
        self.publish(&mut st, true);
        Ok(json!({"ok": true, "clean": clean}))
    }

    /// Ask the active run to stop cleanly (shutdown during a backup).
    pub fn stop_run(&self) {
        self.st.lock().unwrap().stop_flag.store(true, Ordering::SeqCst);
    }

    /// Clean shutdown sequence (also run on SIGTERM). With a run active, `force` is needed.
    pub fn shutdown(&self, force: bool) -> Result<Value, String> {
        let mut st = self.st.lock().unwrap();
        if st.run.is_some() && !force {
            return Err("Backup running: stop it and shut down? (needs --force)".into());
        }
        st.stopping = true;
        st.stop_flag.store(true, Ordering::SeqCst);
        if let Some(vc) = st.vault_check.as_ref() {
            vc.stop.store(true, Ordering::SeqCst);
        }
        st.queue.clear();
        // Wait for the run to stop cleanly.
        while st.run.is_some() {
            st = self.idle.wait(st).unwrap();
        }
        drop(self.vault_io.lock().unwrap()); // the last run's vault log is written
        for c in std::mem::take(&mut st.cards).into_values() {
            let _ = self.ops.unmount(&c.mount);
        }
        for p in std::mem::take(&mut st.pending).into_values() {
            let _ = self.ops.unmount(&p.mount);
        }
        let mut vault_ok = true;
        if let Some(v) = st.vault.take() {
            unsafe { libc::sync() };
            if self.ops.unmount(&v.mount).is_err() {
                vault_ok = disk::remount_readonly(&v.mount).is_ok();
            }
        }
        self.publish(&mut st, true);
        self.led.set(Led::Shutdown);
        self.alive_tick(true);
        Ok(json!({"ok": true, "vault_closed": vault_ok}))
    }

    // ---- runs ---------------------------------------------------------------------------

    /// Start the next queued card if nothing is running.
    fn kick(self: &Arc<Self>) {
        let mut st = self.st.lock().unwrap();
        if st.run.is_some() || st.stopping {
            return;
        }
        let Some(vault) = st.vault.clone() else { return };
        let Some(dev) = st.queue.pop_front() else { return };
        let Some(card) = st.cards.get_mut(&dev) else { return };
        card.state = CardState::Running;
        let card = card.clone();
        // The overnight check gives way to the card.
        if let Some(vc) = st.vault_check.as_ref() {
            vc.stop.store(true, Ordering::SeqCst);
        }
        st.throttled_at_start = if self.paths.hw { sysinfo::get_throttled() } else { None };
        self.run_starts();
        if st.reverify.remove(&dev) {
            drop(st);
            return self.start_reverify(dev, card, vault);
        }
        let t = now();
        let (date, hm, shown) = local_time(t);
        let session_name = format!(
            "{date}_{hm}_{}_{}",
            identity::safe(&card.label),
            identity::short_card_id(&card.probe)
        );
        let stop = Arc::new(AtomicBool::new(false));
        st.stop_flag = stop.clone();
        st.run = Some(RunView {
            kind: "backup",
            started: t,
            card_usb_mbps: self.usb_speed(&dev),
            dev: dev.clone(),
            card_id: card.card_id.clone(),
            label: card.label.clone(),
            phase: "copying",
            ..Default::default()
        });
        let job = Job {
            card_root: card.root.clone(),
            vault_root: vault.root.clone(),
            card_id: card.card_id.clone(),
            card_label: card.label.clone(),
            session_name,
            started_at: format!("{date} {shown}"),
            reserve_bytes: self.config().reserve_bytes(),
            stop,
            faults: self.faults.lock().unwrap().clone(),
        };
        self.publish(&mut st, true);
        drop(st);
        let me = self.clone();
        std::thread::spawn(move || {
            let r = engine::run(&job, &|e| me.on_event(e));
            me.finish(&dev, &card, &vault, r);
        });
    }

    fn on_event(&self, e: Event) {
        let mut st = self.st.lock().unwrap();
        let force = !matches!(e, Event::Progress { .. });
        if let Some(r) = st.run.as_mut() {
            match e {
                Event::Planned {
                    files_on_card,
                    to_copy,
                    bytes_to_copy,
                    skipped,
                    ..
                } => {
                    r.files_on_card = files_on_card;
                    r.to_copy = to_copy;
                    r.bytes_to_copy = bytes_to_copy;
                    r.skipped = skipped;
                }
                Event::Progress {
                    read_bytes,
                    verified_bytes,
                } => {
                    r.read_bytes = read_bytes;
                    r.verified_bytes = verified_bytes;
                }
                Event::Verified { .. } => r.verified_files += 1,
                Event::Recopy { .. } => r.recopies += 1,
                Event::Failed { card_path, .. } => r.failed.push(card_path),
                Event::CardDone => {
                    r.card_done_at = Some(now());
                    if r.kind == "backup" {
                        r.phase = "card_done";
                        self.led.set(Led::CardDone);
                    }
                }
                Event::Session { rel } => r.session = Some(rel),
            }
        }
        self.publish(&mut st, force);
    }

    fn finish(self: &Arc<Self>, dev: &str, card: &CardSlot, vault: &VaultSlot, r: Result<Outcome, RunError>) {
        let mut st = self.st.lock().unwrap();
        let t = now();
        let mut last = LastRun {
            card_id: card.card_id.clone(),
            label: card.label.clone(),
            verdict: None,
            refused: None,
            outcome: None,
            finished_at: t,
            kind: "backup",
            reverify: None,
        };
        match r {
            Ok(o) => {
                if o.verdict == Verdict::Green {
                    st.alerts.retain(|a| a.card.as_deref() != Some(card.card_id.as_str()));
                    if let Ok(mut reg) = Registry::load(&self.paths.data_dir) {
                        reg.note_backup(&card.card_id, &vault.marker.vault_id, t);
                        let _ = reg.save(&self.paths.data_dir);
                    }
                } else {
                    // One alert per failed card, kept until that card backs up green: the
                    // red screen can be left, the DO NOT FORMAT reminder can't.
                    st.alerts.retain(|a| a.card.as_deref() != Some(card.card_id.as_str()));
                    let n = o.failed.len() + o.recon_left;
                    let why = if o.card_removed { "card pulled during backup" } else { "files failed" };
                    Self::alert_card(
                        &mut st,
                        &card.card_id,
                        format!(
                            "Card {}: DO NOT FORMAT. {n} file(s) not backed up ({why}): re-insert to finish",
                            card.label
                        ),
                    );
                }
                if !o.changed.is_empty() {
                    Self::alert(
                        &mut st,
                        "amber",
                        format!(
                            "{} file(s) with a known name but different content were copied separately",
                            o.changed.len()
                        ),
                    );
                }
                last.verdict = Some(o.verdict);
                last.outcome = Some(o);
            }
            Err(e) => {
                last.verdict = Some(Verdict::Red);
                last.refused = Some(e.to_string());
                if matches!(e, RunError::VaultFull { .. }) {
                    // Refused before writing: nothing at risk, so it goes with the card.
                    Self::alert_dev(&mut st, dev, e.to_string());
                } else {
                    Self::alert_card(&mut st, &card.card_id, e.to_string());
                }
            }
        }
        log_line(&self.paths.data_dir, &json!({"run": last}));
        let perf = self.run_perf(&st, &last, vault);
        self.power_check(&mut st);
        let h = self.record_history(&mut st, &last);
        let vault_log = (vault.root.clone(), last.clone(), h);
        self.led.set(if last.verdict == Some(Verdict::Green) {
            Led::Green
        } else {
            Led::Red
        });
        st.last.insert(0, last);
        st.last.truncate(20);
        st.run = None;
        if let Some(c) = st.cards.get_mut(dev) {
            c.state = CardState::Done;
        }
        if st.queue.is_empty() {
            self.run_ends();
        }
        let io = self.vault_io.lock().unwrap();
        self.publish(&mut st, true);
        self.idle.notify_all();
        drop(st);
        // Vault writes (fsync on a slow USB drive can take many seconds) outside the lock.
        Self::vault_log(&vault_log.0, &vault_log.1, &vault_log.2);
        drop(io);
        let _ = metrics::write_line(&self.paths.data_dir, now(), &perf);
        self.kick();
    }

    /// Block until no run is active and the queue is empty (tests, shutdown).
    pub fn wait_idle(&self) {
        let mut st = self.st.lock().unwrap();
        while st.run.is_some() || !st.queue.is_empty() {
            st = self.idle.wait(st).unwrap();
        }
        drop(st);
        drop(self.vault_io.lock().unwrap());
    }

    // ---- status -------------------------------------------------------------------------

    pub fn status(&self) -> Value {
        let mut v = Self::status_of(&self.st.lock().unwrap(), &self.config());
        self.add_profile(&mut v);
        v
    }

    fn add_profile(&self, v: &mut Value) {
        let p = self.profile();
        v["profile"] = json!({ "name": if p == Profile::Testbed { "testbed" } else { "field" } });
        let run = self.paths.status_file.parent().unwrap_or(Path::new("/"));
        v["infield"] = json!({
            "on": p == Profile::Field,
            // The switch is offered only while the mirror is on and flight mode is off.
            "offered": run.join("mirror.json").exists() && !flight::saved(&self.paths.data_dir),
        });
    }

    /// Test bed only while the mirror is on (`<run>/mirror.json`, gone at reboot),
    /// flight mode is off and the "In field" switch is off; field otherwise.
    pub fn profile(&self) -> Profile {
        let run = self.paths.status_file.parent().unwrap_or(Path::new("/"));
        if run.join("mirror.json").exists()
            && !flight::saved(&self.paths.data_dir)
            && !flight::infield_saved(&self.paths.data_dir)
        {
            Profile::Testbed
        } else {
            Profile::Field
        }
    }

    fn status_of(st: &State, cfg: &Config) -> Value {
        let vault = st.vault.as_ref().map(|v| {
            let free = fsutil::free_bytes(&v.root).unwrap_or(0);
            json!({
                "dev": v.dev, "label": v.probe.label, "vault_id": v.marker.vault_id,
                "size": v.probe.size, "free": free, "reserve": cfg.reserve_bytes(),
                "usable": free.saturating_sub(cfg.reserve_bytes()),
                "path": v.root, "fs_type": v.probe.fs_type,
            })
        });
        json!({
            "version": STATUS_VERSION,
            "updated": now(),
            "stopping": st.stopping,
            "vault": vault,
            "questions": st.questions.open(),
            "cards": st.cards.values().collect::<Vec<_>>(),
            "ignored": st.ignored,
            "vault_ejected": st.ejected.as_ref().map(|e| &e.1),
            "queue": st.queue,
            "run": st.run,
            "last": st.last,
            "alerts": st.alerts,
            "users": cfg.users,
            "flight": st.flight,
            "health": st.health,
            "system": st.system,
            "history": st.history,
            "vault_check": st.vault_check,
            "settings": cfg.settings,
        })
    }

    /// Write status.json atomically. Progress updates are limited to 4 per second.
    fn publish(&self, st: &mut State, force: bool) {
        let t = Instant::now();
        if !force {
            if let Some(last) = st.last_status_write {
                if t.duration_since(last).as_millis() < 250 {
                    return;
                }
            }
        }
        st.last_status_write = Some(t);
        let cfg = self.config();
        // The profile is always shown while it is not plain field use, so it can't be forgotten.
        let prof = self.profile();
        let want = profile_alert(prof, cfg.settings.idle_shutdown_min == 0);
        let have = st
            .alerts
            .iter()
            .find(|a| a.text.starts_with(PROFILE_ALERT))
            .map(|a| a.text.clone());
        if have.as_deref() != want.as_ref().map(|w| w.1.as_str()) {
            st.alerts.retain(|a| !a.text.starts_with(PROFILE_ALERT));
            if let Some((level, text)) = want {
                Self::alert(st, level, text);
                Self::pin_last(st, "Clears when In field is turned on");
            }
        }
        let mut v = Self::status_of(st, &cfg);
        self.add_profile(&mut v);
        let mut data = serde_json::to_vec_pretty(&v).unwrap_or_default();
        data.push(b'\n');
        let _ = fsutil::atomic_write(&self.paths.status_file, &data);
    }
}

impl Core {
    // ---- flight mode --------------------------------------------------------------------

    /// Radios off (`on`) or on, saved for the next boot and confirmed by read-back.
    /// Flight ON also turns "In field" on, so the test bed can't follow the rig on a trip.
    pub fn flight(&self, on: bool) -> Result<Value, String> {
        flight::save(&self.paths.data_dir, on).map_err(|e| format!("flight mode not saved: {e}"))?;
        if on {
            let _ = flight::save_infield(&self.paths.data_dir, true);
        }
        Ok(self.flight_apply(on))
    }

    /// The "In field" switch: on = field rules, off = test bed. Saved; survives reboots.
    pub fn infield(&self, on: bool) -> Result<Value, String> {
        flight::save_infield(&self.paths.data_dir, on).map_err(|e| format!("In field not saved: {e}"))?;
        log_line(&self.paths.data_dir, &json!({"infield": on}));
        let mut st = self.st.lock().unwrap();
        st.last_active = Some(Instant::now());
        self.publish(&mut st, true);
        Ok(json!({"on": on}))
    }

    /// Apply the saved setting (boot, core start). Unreadable: ON.
    pub fn flight_restore(&self) -> Value {
        self.flight_apply(flight::saved(&self.paths.data_dir))
    }

    fn flight_apply(&self, on: bool) -> Value {
        let r = flight::apply(&self.paths.rfkill_dir, on);
        let mut st = self.st.lock().unwrap();
        st.alerts.retain(|a| !a.text.starts_with("Flight mode NOT confirmed"));
        if on && !r.confirmed {
            Self::alert(
                &mut st,
                "red",
                format!("Flight mode NOT confirmed: {} still on", r.wrong.join(", ")),
            );
        }
        log_line(&self.paths.data_dir, &json!({"flight": r}));
        st.flight = Some(r.clone());
        self.publish(&mut st, true);
        json!(r)
    }

    // ---- idle shutdown ------------------------------------------------------------------

    /// Something happened (a touch on the screen, a request): restart the idle timer.
    pub fn touch(&self) {
        self.st.lock().unwrap().last_active = Some(Instant::now());
    }

    /// How long the rig has been idle, or None while something is running
    /// (a backup, a queue, a busy background program or an SSH session).
    pub fn idle_for(&self) -> Option<std::time::Duration> {
        let mut st = self.st.lock().unwrap();
        let busy = st.run.is_some()
            || !st.queue.is_empty()
            || st.stopping
            || st.vault_check.as_ref().is_some_and(|v| v.running);
        let busy = busy || busy_heartbeats(&self.paths.heartbeats()) || ssh_sessions() > 0;
        let t = st.last_active.get_or_insert_with(Instant::now);
        if busy {
            *t = Instant::now();
            return None;
        }
        Some(t.elapsed())
    }

    /// Write one event to the persistent core log (`<data>/core.log`; the journal is in RAM).
    pub fn log_event(&self, v: Value) {
        log_line(&self.paths.data_dir, &v);
    }

    /// True when the idle limit is reached (never in the test bed, i.e. "In field" off).
    pub fn idle_shutdown_due(&self) -> bool {
        let cfg = self.config();
        if self.profile() == Profile::Testbed {
            let _ = self.idle_for(); // keep the timer honest for when the profile ends
            return false;
        }
        let min = match cfg.settings.idle_shutdown_min {
            0 => 15,
            m => m as u64,
        };
        self.idle_for().is_some_and(|d| d.as_secs() >= min * 60)
    }

    // ---- health (from fo-health) --------------------------------------------------------

    /// fo-health's report: `{"components": {...}, "events": ["<line>", ...]}`.
    /// Shown in status.json; events go to the vault's `_logs/health.log` and the
    /// `_logs/health.html` page is rewritten (now, or when a vault is next attached).
    pub fn health_report(&self, report: &Value) -> Result<Value, String> {
        let comps = report.get("components").cloned().unwrap_or(json!({}));
        let events: Vec<String> = report["events"]
            .as_array()
            .map(|a| a.iter().filter_map(|e| e.as_str().map(clean_line)).collect())
            .unwrap_or_default();
        let mut st = self.st.lock().unwrap();
        let mut changed = st.health != comps || !events.is_empty();
        if let Some(f) = report["findings"].as_array() {
            changed |= Self::sync_findings(&mut st, f);
        }
        st.health = comps;
        let mut on_vault = false;
        if changed {
            if let Some(v) = st.vault.as_ref() {
                on_vault = Self::write_health_logs(&v.root, &st.health, &events);
            } else {
                st.health_backlog.extend(events);
                let n = st.health_backlog.len();
                if n > 1000 {
                    st.health_backlog.drain(..n - 1000);
                }
            }
            self.publish(&mut st, true);
        }
        Ok(json!({"ok": true, "on_vault": on_vault}))
    }

    /// Findings from the monitoring layer become alerts (docs/MONITORING.md, Findings).
    /// A dismissed one stays away while its key is unchanged (a new device or a new
    /// reading gives a new key) or until the finding clears; cleared ones go.
    fn sync_findings(st: &mut State, findings: &[Value]) -> bool {
        let mut keys = BTreeSet::new();
        let mut changed = false;
        for f in findings {
            let (Some(key), Some(text)) = (f["key"].as_str(), f["text"].as_str()) else {
                continue;
            };
            let level = if f["level"] == "red" { "red" } else { "amber" };
            keys.insert(key.to_string());
            if st.dismissed_findings.contains(key) {
                continue;
            }
            if let Some(a) = st.alerts.iter_mut().find(|a| a.key.as_deref() == Some(key)) {
                if a.text != text {
                    a.text = clean_line(text);
                    changed = true;
                }
                continue;
            }
            Self::alert(st, level, clean_line(text));
            if let Some(a) = st.alerts.last_mut() {
                a.key = Some(key.to_string());
                a.detail = clean_line(f["detail"].as_str().unwrap_or(""));
            }
            changed = true;
        }
        let before = st.alerts.len();
        st.alerts.retain(|a| a.key.as_ref().is_none_or(|k| keys.contains(k)));
        st.dismissed_findings.retain(|k| keys.contains(k));
        changed || st.alerts.len() != before
    }

    /// Append events to `_logs/health.log` and rewrite `_logs/health.html`.
    fn write_health_logs(root: &Path, comps: &Value, events: &[String]) -> bool {
        let logs = root.join("_logs");
        if fsutil::create_dir_all_durable(&logs).is_err() {
            return false;
        }
        let log = logs.join("health.log");
        let mut ok = events.iter().all(|e| fsutil::append_line_durable(&log, e).is_ok());
        let text = fs::read_to_string(&log).unwrap_or_default();
        let tail: Vec<&str> = text.lines().rev().take(300).collect();
        ok &= fsutil::atomic_write(&logs.join("health.html"), health_html(comps, &tail).as_bytes()).is_ok();
        ok
    }
}

fn clean_line(s: &str) -> String {
    s.chars()
        .map(|c| if c.is_control() { ' ' } else { c })
        .take(2000)
        .collect()
}

fn html_esc(s: &str) -> String {
    s.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
}

/// A static page that opens on a Mac or iPad at home, without the rig.
fn health_html(comps: &Value, newest_first: &[&str]) -> String {
    let (date, hm, _) = local_time(now());
    let mut rows = String::new();
    if let Some(m) = comps.as_object() {
        for (name, c) in m {
            let state = c["state"].as_str().unwrap_or("?");
            let color = match state {
                "OK" => "#1b7f3a",
                "DEGRADED" => "#b26a00",
                "ABSENT" => "#777",
                _ => "#b3261e",
            };
            rows += &format!(
                "<tr><td>{}</td><td style=\"color:{color};font-weight:bold\">{}</td><td>{}</td></tr>\n",
                html_esc(name),
                html_esc(state),
                html_esc(c["reason"].as_str().unwrap_or(""))
            );
        }
    }
    let events: String = newest_first.iter().map(|l| format!("{}\n", html_esc(l))).collect();
    format!(
        "<!DOCTYPE html>\n<html><head><meta charset=\"utf-8\"><title>OGBpi health</title>\
<meta name=\"viewport\" content=\"width=device-width\"><style>body{{font:15px -apple-system,sans-serif;margin:1.5em;max-width:60em}}\
table{{border-collapse:collapse}}td,th{{border:1px solid #ccc;padding:.3em .6em;text-align:left}}pre{{white-space:pre-wrap;font-size:13px}}</style></head>\
<body><h1>On the GO Backup: health</h1><p>Written {date} {hm}.</p><h2>Components</h2><table><tr><th>Part</th><th>State</th><th>Reason</th></tr>\n{rows}</table>\
<h2>Events (newest first)</h2><pre>{events}</pre></body></html>\n"
    )
}

/// Background programs report `"busy": true` in their heartbeat while working.
fn busy_heartbeats(dir: &Path) -> bool {
    let Ok(d) = fs::read_dir(dir) else { return false };
    d.flatten().any(|e| {
        let Ok(b) = fs::read(e.path()) else { return false };
        let Ok(v) = serde_json::from_slice::<Value>(&b) else {
            return false;
        };
        v["busy"] == true && now().saturating_sub(v["at"].as_u64().unwrap_or(0)) < 60
    })
}

/// Open SSH logins (OpenSSH names its per-login process `sshd: user@...` or `sshd-session: user@...`).
pub fn ssh_sessions() -> usize {
    let Ok(d) = fs::read_dir("/proc") else { return 0 };
    d.flatten()
        .filter(|e| e.file_name().to_string_lossy().bytes().all(|b| b.is_ascii_digit()))
        .filter(|e| {
            let c = fs::read(e.path().join("cmdline")).unwrap_or_default();
            let c = String::from_utf8_lossy(&c).replace('\0', " ");
            // OpenSSH: "sshd: user@pts/0". Tailscale SSH: "/usr/sbin/tailscaled be-child ssh ...".
            ((c.starts_with("sshd: ") || c.starts_with("sshd-session: ")) && c.contains('@')) || is_tailscale_ssh(&c)
        })
        .count()
}

fn is_tailscale_ssh(cmdline: &str) -> bool {
    let mut w = cmdline.split_whitespace();
    w.next().is_some_and(|b| b.ends_with("tailscaled")) && w.next() == Some("be-child") && w.next() == Some("ssh")
}

#[test]
fn tailscale_ssh_counts_as_a_session() {
    assert!(is_tailscale_ssh(
        "/usr/sbin/tailscaled be-child ssh --login-shell=/bin/bash"
    ));
    assert!(!is_tailscale_ssh(
        "/usr/sbin/tailscaled --state=/var/lib/tailscale/tailscaled.state"
    ));
}

const VAULTCHECK_LAST: &str = "vaultcheck-last.json";
const HISTORY: &str = "history.jsonl";

impl Core {
    // ---- run helpers --------------------------------------------------------------------

    fn run_starts(&self) {
        self.led.set(Led::Running);
        if self.paths.hw {
            sysinfo::set_governor("performance");
            // Background programs wait (full speed for the card).
            let _ = std::process::Command::new("systemctl")
                .args(["freeze", "fo-checks.service"])
                .stderr(std::process::Stdio::null())
                .status();
        }
    }

    fn run_ends(&self) {
        if self.paths.hw {
            sysinfo::set_governor("ondemand");
            let _ = std::process::Command::new("systemctl")
                .args(["thaw", "fo-checks.service"])
                .stderr(std::process::Stdio::null())
                .status();
        }
    }

    fn usb_speed(&self, dev: &str) -> Option<u32> {
        if self.paths.hw {
            sysinfo::usb_speed(Path::new(dev))
        } else {
            None
        }
    }

    /// A power dip during the run is a warning, never red.
    fn power_check(&self, st: &mut State) {
        if !self.paths.hw {
            return;
        }
        let (Some(a), Some(b)) = (st.throttled_at_start, sysinfo::get_throttled()) else {
            return;
        };
        let dip_now = b & 0x1 != 0;
        let new_dip = b & 0x1_0000 != 0 && a & 0x1_0000 == 0;
        if dip_now || new_dip {
            Self::alert(
                st,
                "amber",
                "Power dipped during the backup. Backup unaffected; use the 45 W charger",
            );
        }
        if b & 0xC_000C != 0 && a & 0xC_0000 == 0 {
            Self::alert(st, "amber", "The rig slowed down to cool during the backup");
        }
    }

    /// One line per run: on the boot card (survives vault swaps, no file names) and on the vault.
    /// One `{"kind":"run"}` metrics line: how fast this card went (speed pillar,
    /// docs/PRODUCT.md). Power and heat during the run are in the 5-minute summaries.
    fn run_perf(&self, st: &State, last: &LastRun, vault: &VaultSlot) -> Value {
        let r = st.run.as_ref();
        let started = r.map(|r| r.started).unwrap_or(last.finished_at);
        let secs = last.finished_at.saturating_sub(started).max(1);
        let o = last.outcome.as_ref();
        let bytes = o.map(|o| o.copied_bytes).unwrap_or(0);
        let mb = bytes as f64 / 1e6;
        let card_s = r.and_then(|r| r.card_done_at).map(|t| t.saturating_sub(started).max(1));
        json!({
            "kind": "run",
            "card_id": last.card_id, "label": last.label,
            "verdict": last.verdict, "refused": last.refused,
            "started": started, "seconds": secs,
            "files": o.map(|o| o.files_on_card), "copied": o.map(|o| o.copied),
            "copied_mb": (mb * 10.0).round() / 10.0,
            "mb_s": ((mb / secs as f64) * 10.0).round() / 10.0,
            "card_read_s": card_s,
            "card_read_mb_s": card_s.map(|c| ((mb / c as f64) * 10.0).round() / 10.0),
            "recopies": r.map(|r| r.recopies), "failed": o.map(|o| o.failed.len()),
            "card_usb_mbps": r.and_then(|r| r.card_usb_mbps),
            "vault_usb_mbps": self.usb_speed(&vault.dev),
            "vault_fs": vault.probe.fs_type,
        })
    }

    /// Every 15 minutes (fo-core): copy the metrics files to the vault, when no
    /// backup or vault check is using it. Outside the state lock (slow drives).
    pub fn metrics_to_vault(&self) {
        let st = self.st.lock().unwrap();
        let busy = st.run.is_some() || st.stopping || st.vault_check.as_ref().is_some_and(|v| v.running);
        let Some(root) = st.vault.as_ref().map(|v| v.root.clone()).filter(|_| !busy) else {
            return;
        };
        let io = self.vault_io.lock().unwrap();
        drop(st);
        let rig = fs::read_to_string("/proc/sys/kernel/hostname")
            .map(|s| s.trim().to_string())
            .unwrap_or_default();
        metrics::copy_to_vault(&self.paths.data_dir, &root, if rig.is_empty() { "rig" } else { &rig });
        drop(io);
    }

    /// Add a run to the history (status and the boot card). Returns the entry; the
    /// vault's own copy is written by `vault_log`, after the state lock is released.
    fn record_history(&self, st: &mut State, last: &LastRun) -> Value {
        let o = last.outcome.as_ref();
        let rv = last.reverify.as_ref();
        let result = match (&last.verdict, rv) {
            (_, Some(r)) => serde_json::to_value(r.result).unwrap_or_default(),
            (Some(Verdict::Green), _) => json!("verified"),
            (Some(Verdict::Red), _) if last.refused.is_some() => json!("refused"),
            _ => json!("failed"),
        };
        let h = json!({
            "at": last.finished_at,
            "kind": last.kind,
            "label": last.label,
            "card_id": last.card_id,
            "result": result,
            "files": o.map(|o| o.files_on_card).or(rv.map(|r| r.checked)),
            "copied": o.map(|o| o.copied),
            "bytes": o.map(|o| o.copied_bytes).or(rv.map(|r| r.bytes)),
            "failed": o.map(|o| o.failed.len() + o.recon_left).unwrap_or(0),
            "session": o.and_then(|o| o.session.clone()),
            "note": last.refused,
        });
        // Card health (shot checks, docs/DECISIONS.md): read speed of the card and retries.
        let mut h = h;
        if let (Some(r), Some(o)) = (st.run.as_ref(), o) {
            let card_s = r.card_done_at.map(|t| t.saturating_sub(r.started).max(1));
            h["card_read_mb_s"] = json!(card_s.map(|c| ((o.copied_bytes as f64 / 1e6 / c as f64) * 10.0).round() / 10.0));
            h["recopies"] = json!(r.recopies);
            h["card_usb_mbps"] = json!(r.card_usb_mbps);
        }
        let _ = fsutil::append_line_durable(&self.paths.data_dir.join(HISTORY), &h.to_string());
        st.history.push_front(h.clone());
        st.history.truncate(200);
        h
    }

    /// The run's line in `_logs/history.tsv` and its `_logs/runs/*.json` on the vault.
    fn vault_log(v: &Path, last: &LastRun, h: &Value) {
        {
            let logs = v.join("_logs");
            let tsv = logs.join("history.tsv");
            let new = !tsv.exists();
            if fsutil::create_dir_all_durable(&logs.join("runs")).is_ok() {
                if new {
                    let _ = fsutil::append_line_durable(
                        &tsv,
                        "time\tkind\tcard\tcard_id\tresult\tfiles\tcopied\tbytes\tfailed\tsession",
                    );
                }
                let (d, hm, _) = local_time(last.finished_at);
                let cell = |v: &Value| match v {
                    Value::Null => String::new(),
                    Value::String(s) => ledger_esc(s),
                    o => o.to_string(),
                };
                let line = [
                    format!("{d} {hm}"),
                    last.kind.to_string(),
                    ledger_esc(&last.label),
                    last.card_id.clone(),
                    cell(&h["result"]),
                    cell(&h["files"]),
                    cell(&h["copied"]),
                    cell(&h["bytes"]),
                    cell(&h["failed"]),
                    cell(&h["session"]),
                ]
                .join("\t");
                let _ = fsutil::append_line_durable(&tsv, &line);
                let name = format!("{d}_{hm}_{}_{}.json", last.kind, identity::safe(&last.label));
                if let Ok(data) = serde_json::to_vec_pretty(last) {
                    let _ = fsutil::atomic_write(&logs.join("runs").join(name), &data);
                }
            }
        }
    }

    // ---- re-verify ----------------------------------------------------------------------

    /// Queue a re-verify of an inserted card (`fo-ctl reverify <dev>`). Nothing else may be running.
    pub fn reverify(self: &Arc<Self>, dev: &str) -> Result<Value, String> {
        let mut st = self.st.lock().unwrap();
        let dev = match dev {
            "" => {
                let mut c = st.cards.keys().cloned();
                match (c.next(), c.next()) {
                    (Some(d), None) => d,
                    (None, _) => return Err("no card inserted".into()),
                    _ => return Err("several cards in: name the card".into()),
                }
            }
            d => d.to_string(),
        };
        if !st.cards.contains_key(&dev) {
            return Err("that card is not inserted".into());
        }
        if st.vault.is_none() {
            return Err("no vault connected".into());
        }
        if st.run.is_some() || !st.queue.is_empty() {
            return Err("busy: wait for the current run to finish".into());
        }
        st.reverify.insert(dev.clone());
        st.queue.push_back(dev);
        drop(st);
        self.kick();
        Ok(json!({"ok": true}))
    }

    fn start_reverify(self: &Arc<Self>, dev: String, card: CardSlot, vault: VaultSlot) {
        let mut st = self.st.lock().unwrap();
        let stop = Arc::new(AtomicBool::new(false));
        st.stop_flag = stop.clone();
        st.run = Some(RunView {
            kind: "reverify",
            started: now(),
            card_usb_mbps: self.usb_speed(&dev),
            dev: dev.clone(),
            card_id: card.card_id.clone(),
            label: card.label.clone(),
            phase: "reverifying",
            ..Default::default()
        });
        self.publish(&mut st, true);
        drop(st);
        let job = ReverifyJob {
            card_root: card.root.clone(),
            vault_root: vault.root.clone(),
            card_id: card.card_id.clone(),
            stop,
        };
        let me = self.clone();
        std::thread::spawn(move || {
            let r = reverify::reverify(&job, &|e| me.on_event(e));
            me.finish_reverify(&dev, &card, &vault, r);
        });
    }

    fn finish_reverify(
        self: &Arc<Self>,
        dev: &str,
        card: &CardSlot,
        vault: &VaultSlot,
        r: Result<ReverifyOutcome, RunError>,
    ) {
        let mut st = self.st.lock().unwrap();
        let mut last = LastRun {
            card_id: card.card_id.clone(),
            label: card.label.clone(),
            verdict: None,
            refused: None,
            outcome: None,
            finished_at: now(),
            kind: "reverify",
            reverify: None,
        };
        let mut backup_next = false;
        match r {
            Ok(o) => {
                match o.result {
                    ReverifyResult::Reverified => last.verdict = Some(Verdict::Green),
                    ReverifyResult::CardDegrading => {
                        last.verdict = Some(Verdict::Green);
                        Self::alert(
                            &mut st,
                            "amber",
                            format!(
                                "Card {}: {} file(s) read differently from the backup. Vault copies are good; \
                                 the card may be failing",
                                card.label,
                                o.card_differs.len()
                            ),
                        );
                    }
                    ReverifyResult::NewFiles => {
                        last.refused = Some(format!("{} new file(s) on the card: run a backup", o.new_on_card));
                    }
                    ReverifyResult::Failed => {
                        last.verdict = Some(Verdict::Red);
                        // Damaged copies are on the recon list: copy the good versions now.
                        backup_next = !o.vault_differs.is_empty() || !o.unreadable.is_empty();
                    }
                    ReverifyResult::Incomplete => last.refused = Some("Re-verify incomplete: nothing changed".into()),
                }
                last.reverify = Some(o);
            }
            Err(e) => {
                last.verdict = Some(Verdict::Red);
                last.refused = Some(e.to_string());
            }
        }
        log_line(&self.paths.data_dir, &json!({"reverify": last}));
        let h = self.record_history(&mut st, &last);
        let vault_log = (vault.root.clone(), last.clone(), h);
        self.led.set(match last.verdict {
            Some(Verdict::Green) => Led::Green,
            Some(Verdict::Red) => Led::Red,
            None => Led::Idle,
        });
        st.last.insert(0, last);
        st.last.truncate(20);
        st.run = None;
        if let Some(c) = st.cards.get_mut(dev) {
            c.state = CardState::Done;
            if backup_next {
                c.state = CardState::Queued;
                st.queue.push_back(dev.to_string());
            }
        }
        if st.queue.is_empty() {
            self.run_ends();
        }
        let io = self.vault_io.lock().unwrap();
        self.publish(&mut st, true);
        self.idle.notify_all();
        drop(st);
        // Vault writes (fsync on a slow USB drive can take many seconds) outside the lock.
        Self::vault_log(&vault_log.0, &vault_log.1, &vault_log.2);
        drop(io);
        self.kick();
    }

    // ---- alerts -------------------------------------------------------------------------

    /// Dismiss an amber alert. Red alerts stay until their cause is gone.
    pub fn dismiss(&self, id: u64) -> Result<Value, String> {
        let mut st = self.st.lock().unwrap();
        let a = st.alerts.iter().find(|a| a.id == id).ok_or("no such alert")?;
        if a.level == "red" {
            return Err("red alerts can't be dismissed".into());
        }
        if a.pinned {
            return Err("shown while its cause lasts".into());
        }
        if let Some(k) = a.key.clone() {
            st.dismissed_findings.insert(k);
        }
        st.alerts.retain(|a| a.id != id);
        self.publish(&mut st, true);
        Ok(json!({"ok": true}))
    }

    // ---- system -------------------------------------------------------------------------

    /// Read temperature, power flags and so on (every few seconds, from fo-core).
    pub fn refresh_system(&self) {
        let sys = sysinfo::read_system(&self.paths.data_dir);
        let mut st = self.st.lock().unwrap();
        // Heat is a finding of the monitoring layer (70 °C, or slowing down to cool).
        // Clock: shown while it can't be trusted, gone as soon as network time sets it.
        let lost = self.paths.hw && sys.clock_lost == Some(true);
        let shown = st.alerts.iter().any(|a| a.text.starts_with(CLOCK_ALERT));
        if lost && !shown {
            Self::alert(
                &mut st,
                "amber",
                format!("{CLOCK_ALERT}: the RTC battery is missing or flat. Times are wrong until Wi-Fi sets them"),
            );
            Self::pin_last(&mut st, "");
        } else if !lost && shown {
            st.alerts.retain(|a| !a.text.starts_with(CLOCK_ALERT));
        }
        st.system = sys;
        self.publish(&mut st, false);
    }

    // ---- overnight vault check ----------------------------------------------------------

    /// Called every minute: start the check inside the window, once per night.
    pub fn vault_check_tick(self: &Arc<Self>) {
        let cfg = self.config();
        let Some((a, b)) = crate::config::parse_window(&cfg.settings.vault_check_window) else {
            return;
        };
        let (date, hm, _) = local_time(now());
        let m = hm[..2].parse::<u32>().unwrap_or(0) * 60 + hm[2..].parse::<u32>().unwrap_or(0);
        if !in_window(m, a, b) {
            return;
        }
        let mut st = self.st.lock().unwrap();
        let Some(vault) = st.vault.clone() else { return };
        if st.run.is_some() || !st.queue.is_empty() || st.stopping {
            return;
        }
        let vc = st.vault_check.get_or_insert_with(Default::default);
        if vc.running {
            return;
        }
        // Done tonight already (complete, or ran until the window closed)?
        if let Some(last) = &vc.last {
            let (ld, _, _) = local_time(last.started);
            let same_night = ld == date || now().saturating_sub(last.started) < 20 * 3600;
            if same_night && (last.complete || last.stopped.as_deref() == Some("window closed")) {
                return;
            }
        }
        let stop = Arc::new(AtomicBool::new(false));
        vc.running = true;
        vc.stop = stop.clone();
        self.publish(&mut st, true);
        drop(st);
        let me = self.clone();
        let hw = self.paths.hw;
        std::thread::spawn(move || {
            if hw {
                sysinfo::background_priority();
            }
            let keep_going = || -> Option<String> {
                if stop.load(Ordering::SeqCst) {
                    return Some("paused for a card".into());
                }
                let (_, hm, _) = local_time(now());
                let m = hm[..2].parse::<u32>().unwrap_or(0) * 60 + hm[2..].parse::<u32>().unwrap_or(0);
                if !in_window(m, a, b) {
                    return Some("window closed".into());
                }
                if hw {
                    if let Some(t) = sysinfo::get_throttled() {
                        if t & 0x1 != 0 {
                            return Some("power low (undervoltage)".into());
                        }
                    }
                    let temp = sysinfo::read_system(Path::new("/")).temp_c;
                    if temp.is_some_and(|t| t >= 75.0) {
                        return Some("too hot".into());
                    }
                }
                None
            };
            let r = vaultcheck::run(&vault.root, &keep_going, &now);
            me.finish_vault_check(&vault, r);
        });
    }

    fn finish_vault_check(&self, vault: &VaultSlot, r: io::Result<CheckOutcome>) {
        let mut st = self.st.lock().unwrap();
        let out = match r {
            Ok(o) => o,
            Err(e) => {
                Self::alert(&mut st, "amber", format!("Vault check could not run: {e}"));
                if let Some(vc) = st.vault_check.as_mut() {
                    vc.running = false;
                }
                self.publish(&mut st, true);
                return;
            }
        };
        if !out.damaged.is_empty() {
            Self::alert(
                &mut st,
                "red",
                format!(
                    "Vault check: {} damaged copy(ies). The cards they came from are marked DO NOT FORMAT: \
                     re-insert them to copy again",
                    out.damaged.len()
                ),
            );
        }
        if !out.missing.is_empty() {
            Self::alert(
                &mut st,
                "amber",
                format!("Vault check: {} file(s) missing from their session", out.missing.len()),
            );
        }
        let _ = fsutil::atomic_write(
            &self.paths.data_dir.join(VAULTCHECK_LAST),
            &serde_json::to_vec(&out).unwrap_or_default(),
        );
        let logs = vault.root.join("_logs");
        if fsutil::create_dir_all_durable(&logs).is_ok() {
            let _ = fsutil::append_line_durable(&logs.join("vaultcheck.log"), &json!(out).to_string());
        }
        log_line(&self.paths.data_dir, &json!({"vault_check": out}));
        let done = out.complete && out.stopped.is_none();
        if let Some(vc) = st.vault_check.as_mut() {
            vc.running = false;
            vc.last = Some(out);
        }
        self.publish(&mut st, true);
        let idle = st.run.is_none() && st.queue.is_empty();
        drop(st);
        // Done: power off to save the bank (only if nothing else is going on).
        let never = self.profile() == Profile::Testbed;
        if done && idle && !never && crate::core::ssh_sessions() == 0 {
            log_line(&self.paths.data_dir, &json!({"power_off": "vault check complete"}));
            if let Some(off) = self.power_off.lock().unwrap().as_ref() {
                off();
            }
        }
    }

    // ---- setup file ---------------------------------------------------------------------

    /// The settings, their allowed values and current values (for the config page).
    pub fn config_schema(&self) -> Value {
        let c = self.config();
        json!({
            "users": {"type": "list", "item": "name", "max_len": 32, "current": c.users},
            "settings": [
                {"key": "vault_min_size_gb", "type": "int", "min": 1, "max": 100000, "unit": "GB",
                 "help": "Disks at least this big are suggested as the vault", "current": c.settings.vault_min_size_gb},
                {"key": "vault_reserve_gb", "type": "int", "min": 1, "max": 500, "unit": "GB",
                 "help": "Space on the vault never written into", "current": c.settings.vault_reserve_gb},
                {"key": "idle_shutdown_min", "type": "int", "min": 5, "max": 240, "unit": "min",
                 "help": "Field profile: power off after this long with nothing going on", "current": c.settings.idle_shutdown_min},
                {"key": "vault_check_window", "type": "window", "pattern": "HH:MM-HH:MM",
                 "help": "When the overnight vault check runs", "current": c.settings.vault_check_window},
            ],
        })
    }

    /// Replace the setup file with `text` after checking it. The old one is kept.
    pub fn config_apply(&self, text: &str) -> Result<Value, String> {
        let cfg = Config::parse(text)?;
        let f = &self.paths.config_file;
        if let Ok(old) = fs::read(f) {
            let keep = f.with_extension(format!("toml.{}", now()));
            fsutil::atomic_write(&keep, &old).map_err(|e| e.to_string())?;
            prune_old_configs(f, 10);
        }
        fsutil::atomic_write(f, text.as_bytes()).map_err(|e| e.to_string())?;
        log_line(
            &self.paths.data_dir,
            &json!({"config_apply": cfg.settings, "users": cfg.users}),
        );
        *self.cfg.lock().unwrap() = cfg;
        let mut st = self.st.lock().unwrap();
        self.publish(&mut st, true);
        Ok(json!({"ok": true, "applies": "from the next run"}))
    }
}

fn in_window(m: u32, a: u32, b: u32) -> bool {
    if a <= b {
        (a..b).contains(&m)
    } else {
        m >= a || m < b
    }
}

fn prune_old_configs(f: &Path, keep: usize) {
    let (Some(dir), Some(name)) = (f.parent(), f.file_name()) else {
        return;
    };
    let prefix = format!("{}.", name.to_string_lossy());
    let mut old: Vec<PathBuf> = fs::read_dir(dir)
        .map(|d| {
            d.flatten()
                .map(|e| e.path())
                .filter(|p| p.file_name().is_some_and(|n| n.to_string_lossy().starts_with(&prefix)))
                .collect()
        })
        .unwrap_or_default();
    old.sort();
    while old.len() > keep {
        // Boot card housekeeping: old setup files are rebuildable history, not photos.
        let _ = fs::remove_file(old.remove(0));
    }
}

fn ledger_esc(s: &str) -> String {
    crate::ledger::esc(s)
}

fn load_history(data_dir: &Path) -> VecDeque<Value> {
    let text = fs::read_to_string(data_dir.join(HISTORY)).unwrap_or_default();
    text.lines()
        .rev()
        .filter_map(|l| serde_json::from_str(l).ok())
        .take(200)
        .collect()
}

/// Append to the core's log on the boot card data partition.
/// When this boot started (seconds since 1970), from /proc/stat.
fn boot_time() -> u64 {
    fs::read_to_string("/proc/stat")
        .ok()
        .and_then(|t| t.lines().find_map(|l| l.strip_prefix("btime ")?.trim().parse().ok()))
        .unwrap_or(0)
}

/// Sign of life on the boot card, every 5 minutes: `{"boot", "at", "clean"}`.
const ALIVE: &str = "alive.json";

impl Core {
    /// At start: if the last sign of life is from an earlier boot, log how long that
    /// boot ran and how it ended (`previous_boot` in core.log). Then mark this boot.
    pub fn alive_start(&self) {
        let boot = boot_time();
        let prev: Option<Value> = fs::read(self.paths.data_dir.join(ALIVE))
            .ok()
            .and_then(|b| serde_json::from_slice(&b).ok());
        if let Some(p) = prev {
            let (pb, at) = (p["boot"].as_u64().unwrap_or(0), p["at"].as_u64().unwrap_or(0));
            if pb != 0 && pb != boot {
                let clean = p["clean"].as_bool().unwrap_or(false);
                log_line(
                    &self.paths.data_dir,
                    &json!({"previous_boot": {
                        "started": pb, "last_alive": at,
                        "ran_min": at.saturating_sub(pb) / 60,
                        "ended": if clean { "clean shutdown" } else { "power lost (within 5 min of last_alive)" },
                    }}),
                );
            }
        }
        self.alive_tick(false);
    }

    /// Write the sign of life (`clean` at the end of the shutdown sequence).
    pub fn alive_tick(&self, clean: bool) {
        let v = json!({"boot": boot_time(), "at": now(), "clean": clean});
        let _ = fsutil::atomic_write(&self.paths.data_dir.join(ALIVE), v.to_string().as_bytes());
    }
}

fn log_line(data_dir: &Path, v: &Value) {
    let line = json!({"at": now(), "event": v}).to_string();
    let _ = fsutil::append_line_durable(&data_dir.join("core.log"), &line);
}
