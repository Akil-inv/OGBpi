//! The core service's state: vault slot, cards, queue, questions, runs.
//!
//! One `Core` per rig. Disk events come from udev (through `fo-ctl`), answers
//! and actions from the screen (through `fo-ctl`). Every change is published to
//! `status.json` for the screen and `fo-health`.

use std::collections::{BTreeMap, VecDeque};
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
use crate::question::Questions;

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
}

impl Paths {
    /// The usual layout: data on the boot card, status in RAM.
    pub fn new(data_dir: &Path, run_dir: &Path) -> Paths {
        Paths {
            data_dir: data_dir.into(),
            mount_base: run_dir.join("mnt"),
            status_file: run_dir.join("status.json"),
            rfkill_dir: PathBuf::from(crate::flight::SYSFS),
        }
    }
    fn heartbeats(&self) -> PathBuf {
        self.status_file.parent().unwrap_or(Path::new("/")).join("hb")
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct Alert {
    pub level: &'static str,
    pub text: String,
    pub at: u64,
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
    queue: VecDeque<String>,
    questions: Questions,
    run: Option<RunView>,
    last: Vec<LastRun>,
    alerts: Vec<Alert>,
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
}

pub struct Core {
    st: Mutex<State>,
    idle: Condvar,
    ops: Arc<dyn DiskOps>,
    paths: Paths,
    cfg: Mutex<Config>,
    /// Test hooks passed to every backup run.
    pub faults: Mutex<Faults>,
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
        let core = Arc::new(Core {
            st: Mutex::new(State::default()),
            idle: Condvar::new(),
            ops,
            paths,
            cfg: Mutex::new(cfg),
            faults: Mutex::new(Faults::default()),
        });
        core.publish(&mut core.st.lock().unwrap(), true);
        core
    }

    pub fn config(&self) -> Config {
        self.cfg.lock().unwrap().clone()
    }

    fn alert(st: &mut State, level: &'static str, text: impl Into<String>) {
        st.alerts.push(Alert {
            level,
            text: text.into(),
            at: now(),
        });
        if st.alerts.len() > 50 {
            st.alerts.remove(0);
        }
    }

    // ---- disk events ------------------------------------------------------------------

    /// A disk appeared (from udev). Never writes to it.
    pub fn disk_added(self: &Arc<Self>, dev: &Path) -> Result<Value, String> {
        let devs = dev.to_string_lossy().into_owned();
        let mut st = self.st.lock().unwrap();
        if st.stopping {
            return Err("shutting down: not accepting disks".into());
        }
        if st.cards.contains_key(&devs)
            || st.pending.contains_key(&devs)
            || st.vault.as_ref().map(|v| v.dev == devs) == Some(true)
        {
            return Ok(json!({"already": true}));
        }
        let probe = match self.ops.probe(dev) {
            Ok(p) => p,
            Err(e) => {
                Self::alert(&mut st, "red", format!("Can't read disk {}: {e}", dev_name(&devs)));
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
                Self::alert(&mut st, "red", format!("Can't read card {}: {e}", probe.label));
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
        st.questions.cancel_for(&devs);
        if let Some(p) = st.pending.remove(&devs) {
            self.ops.detach(&p.mount);
        }
        st.ignored.remove(&devs);
        if let Some(c) = st.cards.remove(&devs) {
            st.queue.retain(|d| d != &devs);
            if c.state == CardState::Running {
                Self::alert(&mut st, "red", format!("Card {} removed during backup", c.label));
            }
            self.ops.detach(&c.mount);
        }
        if st.vault.as_ref().map(|v| v.dev == devs) == Some(true) {
            let v = st.vault.take().unwrap();
            if st.run.is_some() {
                Self::alert(&mut st, "red", "Vault removed during backup");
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
        let txt = fs::read_to_string(dir.join("SESSION.txt")).map_err(|e| e.to_string())?;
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
        st.queue.clear();
        // Wait for the run to stop cleanly.
        while st.run.is_some() {
            st = self.idle.wait(st).unwrap();
        }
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
                Event::CardDone => r.phase = "card_done",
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
        };
        match r {
            Ok(o) => {
                if o.verdict == Verdict::Green {
                    if let Ok(mut reg) = Registry::load(&self.paths.data_dir) {
                        reg.note_backup(&card.card_id, &vault.marker.vault_id, t);
                        let _ = reg.save(&self.paths.data_dir);
                    }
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
                Self::alert(&mut st, "red", e.to_string());
            }
        }
        log_line(&self.paths.data_dir, &json!({"run": last}));
        st.last.insert(0, last);
        st.last.truncate(20);
        st.run = None;
        if let Some(c) = st.cards.get_mut(dev) {
            c.state = CardState::Done;
        }
        self.publish(&mut st, true);
        self.idle.notify_all();
        drop(st);
        self.kick();
    }

    /// Block until no run is active and the queue is empty (tests, shutdown).
    pub fn wait_idle(&self) {
        let mut st = self.st.lock().unwrap();
        while st.run.is_some() || !st.queue.is_empty() {
            st = self.idle.wait(st).unwrap();
        }
    }

    // ---- status -------------------------------------------------------------------------

    pub fn status(&self) -> Value {
        Self::status_of(&self.st.lock().unwrap(), &self.config())
    }

    fn status_of(st: &State, cfg: &Config) -> Value {
        let vault = st.vault.as_ref().map(|v| {
            let free = fsutil::free_bytes(&v.root).unwrap_or(0);
            json!({
                "dev": v.dev, "label": v.probe.label, "vault_id": v.marker.vault_id,
                "size": v.probe.size, "free": free, "reserve": cfg.reserve_bytes(),
                "usable": free.saturating_sub(cfg.reserve_bytes()),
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
            "queue": st.queue,
            "run": st.run,
            "last": st.last,
            "alerts": st.alerts,
            "users": cfg.users,
            "flight": st.flight,
            "health": st.health,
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
        let v = Self::status_of(st, &self.config());
        let mut data = serde_json::to_vec_pretty(&v).unwrap_or_default();
        data.push(b'\n');
        let _ = fsutil::atomic_write(&self.paths.status_file, &data);
    }
}

impl Core {
    // ---- flight mode --------------------------------------------------------------------

    /// Radios off (`on`) or on, saved for the next boot and confirmed by read-back.
    pub fn flight(&self, on: bool) -> Result<Value, String> {
        flight::save(&self.paths.data_dir, on).map_err(|e| format!("flight mode not saved: {e}"))?;
        Ok(self.flight_apply(on))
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
        let busy = st.run.is_some() || !st.queue.is_empty() || st.stopping;
        let busy = busy || busy_heartbeats(&self.paths.heartbeats()) || ssh_sessions() > 0;
        let t = st.last_active.get_or_insert_with(Instant::now);
        if busy {
            *t = Instant::now();
            return None;
        }
        Some(t.elapsed())
    }

    /// True when the idle limit (`idle_shutdown_min`, 0 = never) is reached.
    pub fn idle_shutdown_due(&self) -> bool {
        let min = self.config().settings.idle_shutdown_min as u64;
        min > 0 && self.idle_for().is_some_and(|d| d.as_secs() >= min * 60)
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
        let changed = st.health != comps || !events.is_empty();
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
            let c = String::from_utf8_lossy(&c);
            (c.starts_with("sshd: ") || c.starts_with("sshd-session: ")) && c.contains('@')
        })
        .count()
}

/// Append to the core's log on the boot card data partition.
fn log_line(data_dir: &Path, v: &Value) {
    let line = json!({"at": now(), "event": v}).to_string();
    let _ = fsutil::append_line_durable(&data_dir.join("core.log"), &line);
}
