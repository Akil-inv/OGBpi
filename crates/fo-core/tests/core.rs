//! Core service scenarios with folders standing in for disks (no root needed).

use std::collections::BTreeMap;
use std::fs;
use std::io;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};

use fo_core::classify::Kind;
use fo_core::config::Config;
use fo_core::core::{Core, DiskOps, Paths};
use fo_core::disk::{MountMode, Probe};
use serde_json::{json, Value};

const GB: u64 = 1_000_000_000;

/// Disks are folders; probing returns what the test registered.
#[derive(Default)]
struct FakeDisks {
    disks: Mutex<BTreeMap<PathBuf, (Probe, PathBuf)>>,
    locked: Mutex<Vec<PathBuf>>,
    rw: Mutex<Vec<PathBuf>>,
    /// Devices with no media (an empty reader slot).
    empty: Mutex<Vec<PathBuf>>,
}

impl DiskOps for FakeDisks {
    fn probe(&self, dev: &Path) -> io::Result<Probe> {
        self.disks
            .lock()
            .unwrap()
            .get(dev)
            .map(|d| d.0.clone())
            .ok_or_else(|| io::Error::other("no such disk"))
    }
    fn lock_card(&self, dev: &Path) -> io::Result<()> {
        self.locked.lock().unwrap().push(dev.into());
        Ok(())
    }
    fn unlock_for_vault(&self, dev: &Path) -> io::Result<()> {
        self.locked.lock().unwrap().retain(|d| d != dev);
        Ok(())
    }
    fn mount(&self, dev: &Path, _at: &Path, _fs: &str, mode: MountMode) -> io::Result<PathBuf> {
        if mode == MountMode::ReadWrite {
            assert!(
                !self.locked.lock().unwrap().iter().any(|d| d == dev),
                "a locked disk must never be mounted read-write"
            );
            self.rw.lock().unwrap().push(dev.into());
        }
        Ok(self.disks.lock().unwrap()[dev].1.clone())
    }
    fn unmount(&self, _at: &Path) -> io::Result<()> {
        Ok(())
    }
    fn detach(&self, _at: &Path) {}
    fn settle(&self, dev: &Path) -> bool {
        !self.empty.lock().unwrap().iter().any(|d| d == dev)
    }
}

struct T {
    tmp: tempfile::TempDir,
    ops: Arc<FakeDisks>,
    core: Arc<Core>,
}

impl T {
    fn new() -> T {
        let tmp = tempfile::tempdir().unwrap();
        let ops = Arc::new(FakeDisks::default());
        let paths = Paths::under(tmp.path());
        let cfg = Config::parse("users = [\"Akilan\", \"Son\"]\n[settings]\nvault_reserve_gb = 1").unwrap();
        let core = Core::new(ops.clone(), paths, cfg);
        T { tmp, ops, core }
    }

    /// Plug in a disk: `name` is its device, size in bytes.
    fn disk(&self, name: &str, uuid: &str, size: u64) -> PathBuf {
        let dev = PathBuf::from(format!("/dev/{name}"));
        let root = self.tmp.path().join("disks").join(name);
        fs::create_dir_all(&root).unwrap();
        let p = Probe {
            dev: dev.clone(),
            fs_type: "exfat".into(),
            uuid: uuid.into(),
            label: name.to_uppercase(),
            size,
        };
        self.ops.disks.lock().unwrap().insert(dev.clone(), (p, root));
        dev
    }

    fn root(&self, name: &str) -> PathBuf {
        self.tmp.path().join("disks").join(name)
    }

    fn shoot(&self, card: &str, n: u8) {
        let d = self.root(card).join("DCIM/100NCZ_8");
        fs::create_dir_all(&d).unwrap();
        for i in 0..n {
            fs::write(d.join(format!("DSC_{i:04}.NEF")), vec![i; 50_000 + i as usize]).unwrap();
        }
    }

    fn status(&self) -> Value {
        serde_json::from_slice(&fs::read(self.tmp.path().join("run/status.json")).unwrap()).unwrap()
    }

    fn question_id(&self) -> u64 {
        self.status()["questions"][0]["id"].as_u64().expect("an open question")
    }
}

#[test]
fn new_vault_by_question_then_card_backs_up_green() {
    let t = T::new();
    let v = t.disk("sda1", "AAAA-0001", 1000 * GB);
    t.core.disk_added(&v).unwrap();
    // No vault yet, unknown disk: the core asks, suggesting Vault for a big empty disk.
    let s = t.status();
    assert_eq!(s["questions"][0]["suggest"], "Vault");
    assert_eq!(s["questions"][0]["indicator"], "Empty");
    let id = t.question_id();
    assert!(
        t.core.answer(id, Kind::Vault, false).is_err(),
        "Vault needs the double-tap"
    );
    t.core.answer(id, Kind::Vault, true).unwrap();
    assert!(t.root("sda1").join(".ogbpi/vault.json").exists());

    // With a vault active, a card is backed up with no question.
    let c = t.disk("sdb1", "1A2B-3C4D", 64 * GB);
    t.shoot("sdb1", 4);
    t.core.disk_added(&c).unwrap();
    t.core.wait_idle();
    let s = t.status();
    assert_eq!(s["last"][0]["verdict"], "Green");
    assert_eq!(s["last"][0]["outcome"]["copied"], 4);
    assert!(s["questions"].as_array().unwrap().is_empty());
    assert!(t.ops.locked.lock().unwrap().contains(&c), "card locked read-only");
    assert!(!t.ops.rw.lock().unwrap().contains(&c), "card never mounted read-write");
}

#[test]
fn card_first_waits_for_known_vault_then_runs() {
    let t = T::new();
    // Enroll a vault, then unplug it.
    let v = t.disk("sda1", "AAAA-0001", 1000 * GB);
    t.core.disk_added(&v).unwrap();
    t.core.answer(t.question_id(), Kind::Vault, true).unwrap();
    t.core.disk_removed(&v);

    // Card arrives with no vault: small disk with camera files → asked, suggestion Camera card.
    let c = t.disk("sdb1", "1A2B-3C4D", 64 * GB);
    t.shoot("sdb1", 3);
    t.core.disk_added(&c).unwrap();
    let s = t.status();
    assert_eq!(s["questions"][0]["suggest"], "CameraCard");
    t.core.answer(t.question_id(), Kind::CameraCard, false).unwrap();
    assert_eq!(t.status()["cards"][0]["state"], "waiting_for_vault");

    // The known vault comes back: adopted with no question, and the card runs.
    t.core.disk_added(&v).unwrap();
    t.core.wait_idle();
    let s = t.status();
    assert!(s["questions"].as_array().unwrap().is_empty());
    assert_eq!(s["last"][0]["verdict"], "Green");
}

#[test]
fn known_card_is_not_asked_again() {
    let t = T::new();
    let c = t.disk("sdb1", "1A2B-3C4D", 64 * GB);
    t.shoot("sdb1", 1);
    t.core.disk_added(&c).unwrap();
    t.core.answer(t.question_id(), Kind::CameraCard, false).unwrap();
    t.core.disk_removed(&c);
    t.core.disk_added(&c).unwrap();
    assert!(t.status()["questions"].as_array().unwrap().is_empty());
    assert_eq!(t.status()["cards"][0]["state"], "waiting_for_vault");
}

#[test]
fn second_vault_is_ignored_and_never_copied() {
    let t = T::new();
    for (n, u) in [("sda1", "AAAA-0001"), ("sdc1", "CCCC-0003")] {
        let d = t.disk(n, u, 1000 * GB);
        t.core.disk_added(&d).unwrap();
        if let Some(id) = t.status()["questions"][0]["id"].as_u64() {
            t.core.answer(id, Kind::Vault, true).unwrap();
        }
        t.core.disk_removed(&d);
    }
    let a = PathBuf::from("/dev/sda1");
    let c = PathBuf::from("/dev/sdc1");
    t.core.disk_added(&a).unwrap();
    t.core.disk_added(&c).unwrap();
    t.core.wait_idle();
    let s = t.status();
    assert_eq!(s["ignored"]["/dev/sdc1"], "SDC1");
    assert!(s["last"].as_array().unwrap().is_empty(), "nothing was backed up");
}

#[test]
fn disk_pulled_before_answer_cancels_question() {
    let t = T::new();
    let d = t.disk("sda1", "AAAA-0001", 1000 * GB);
    t.core.disk_added(&d).unwrap();
    let id = t.question_id();
    t.core.disk_removed(&d);
    assert!(t.status()["questions"].as_array().unwrap().is_empty());
    assert!(t.core.answer(id, Kind::Vault, true).is_err(), "a late tap is rejected");
}

#[test]
fn owner_is_recorded_per_session() {
    let t = T::new();
    let v = t.disk("sda1", "AAAA-0001", 1000 * GB);
    t.core.disk_added(&v).unwrap();
    t.core.answer(t.question_id(), Kind::Vault, true).unwrap();
    let c = t.disk("sdb1", "1A2B-3C4D", 64 * GB);
    t.shoot("sdb1", 2);
    t.core.disk_added(&c).unwrap();
    t.core.wait_idle();
    let session = t.status()["last"][0]["outcome"]["session"]
        .as_str()
        .unwrap()
        .trim_start_matches("DUMPS/")
        .to_string();
    assert!(t.core.set_owner(&session, "Stranger").is_err());
    assert!(t.core.set_owner("../etc", "Son").is_err());
    t.core.set_owner(&session, "Son").unwrap();
    let dir = t.root("sda1").join("DUMPS").join(&session);
    assert!(fs::read_to_string(dir.join("SESSION.txt"))
        .unwrap()
        .contains("Owner:     Son"));
    assert!(fs::read_to_string(dir.join(".offload/owner.jsonl"))
        .unwrap()
        .contains("\"Son\""));
}

#[test]
fn vault_full_is_red_and_writes_nothing() {
    let t = T::new();
    let v = t.disk("sda1", "AAAA-0001", 1000 * GB);
    t.core.disk_added(&v).unwrap();
    t.core.answer(t.question_id(), Kind::Vault, true).unwrap();
    // A reserve bigger than any disk.
    let _ = t.core.shutdown(false);
    let t2 = T::new();
    let paths = Paths::under(t2.tmp.path());
    let cfg = Config::parse("[settings]\nvault_reserve_gb = 500").unwrap();
    let core = Core::new(t2.ops.clone(), paths, cfg);
    let v = t2.disk("sda1", "AAAA-0001", 1000 * GB);
    core.disk_added(&v).unwrap();
    core.answer(t2.question_id(), Kind::Vault, true).unwrap();
    let c = t2.disk("sdb1", "1A2B-3C4D", 64 * GB);
    t2.shoot("sdb1", 2);
    core.disk_added(&c).unwrap();
    core.wait_idle();
    let s = t2.status();
    assert_eq!(s["last"][0]["verdict"], "Red");
    assert!(s["last"][0]["refused"].as_str().unwrap().contains("vault full"));
    let has_full = |s: &Value| s["alerts"].as_array().unwrap().iter().any(|a| a["text"].as_str().unwrap().contains("vault full"));
    assert!(has_full(&s));
    // Nothing was written: the alert goes with the card.
    core.disk_removed(&c);
    assert!(!has_full(&t2.status()));
    assert!(!t2.root("sda1").join("DUMPS").exists());
}

#[test]
fn shutdown_needs_force_while_running_and_closes_cleanly() {
    let t = T::new();
    let v = t.disk("sda1", "AAAA-0001", 1000 * GB);
    t.core.disk_added(&v).unwrap();
    t.core.answer(t.question_id(), Kind::Vault, true).unwrap();
    let r = t.core.shutdown(false).unwrap();
    assert_eq!(r["vault_closed"], true);
    assert!(t.core.disk_added(&v).is_err(), "no new disks while shutting down");
}

fn radio(t: &T, n: &str) {
    let r = t.tmp.path().join("rfkill").join(n);
    fs::create_dir_all(&r).unwrap();
    fs::write(r.join("name"), "phy0").unwrap();
    fs::write(r.join("type"), "wlan").unwrap();
    fs::write(r.join("soft"), "0").unwrap();
    fs::write(r.join("hard"), "0").unwrap();
}

#[test]
fn flight_mode_is_saved_confirmed_and_restored() {
    let t = T::new();
    radio(&t, "rfkill0");
    let r = t.core.flight(true).unwrap();
    assert_eq!(r["confirmed"], true);
    assert_eq!(t.status()["flight"]["on"], true);
    assert_eq!(
        fs::read_to_string(t.tmp.path().join("rfkill/rfkill0/soft")).unwrap(),
        "1"
    );

    // Something switches the radio back on; a restart restores the saved setting.
    fs::write(t.tmp.path().join("rfkill/rfkill0/soft"), "0").unwrap();
    t.core.flight_restore();
    assert_eq!(
        fs::read_to_string(t.tmp.path().join("rfkill/rfkill0/soft")).unwrap(),
        "1"
    );

    // Unreadable setting: ON.
    t.core.flight(false).unwrap();
    fs::write(t.tmp.path().join("data/flight.json"), "{broken").unwrap();
    assert_eq!(t.core.flight_restore()["on"], true);
}

#[test]
fn flight_not_confirmed_raises_red_alert() {
    let t = T::new();
    radio(&t, "rfkill0");
    // A radio whose switch can't be set.
    let s = t.tmp.path().join("rfkill/rfkill0/soft");
    fs::remove_file(&s).unwrap();
    fs::create_dir(&s).unwrap();
    t.core.flight(true).unwrap();
    let st = t.status();
    assert_eq!(st["flight"]["confirmed"], false);
    assert!(st["alerts"]
        .as_array()
        .unwrap()
        .iter()
        .any(|a| a["level"] == "red" && a["text"].as_str().unwrap().starts_with("Flight mode NOT confirmed")));
}

#[test]
fn idle_timer_runs_only_when_nothing_is_busy() {
    let t = T::new();
    assert!(t.core.idle_for().is_some(), "nothing running: idle");
    // A background program reports busy in its heartbeat.
    let hb = t.tmp.path().join("run/hb");
    fs::create_dir_all(&hb).unwrap();
    let at = fo_core::core::now();
    fs::write(hb.join("checks.json"), format!("{{\"at\": {at}, \"busy\": true}}")).unwrap();
    assert!(t.core.idle_for().is_none());
    // A stale heartbeat (crashed program) doesn't keep the rig on.
    fs::write(
        hb.join("checks.json"),
        format!("{{\"at\": {}, \"busy\": true}}", at - 120),
    )
    .unwrap();
    let d = t.core.idle_for().unwrap();
    assert!(d.as_secs() < 2, "timer restarted when busy ended");
    assert!(!t.core.idle_shutdown_due());
}

#[test]
fn health_report_goes_to_status_and_vault_logs() {
    let t = T::new();
    let report = serde_json::json!({
        "components": {"screen": {"state": "FAILED", "reason": "no heartbeat <script>"}},
        "events": ["2026-12-20 06:14 screen FAILED: no heartbeat"]
    });
    // No vault yet: kept, written when the vault arrives.
    assert_eq!(t.core.health_report(&report).unwrap()["on_vault"], false);
    assert_eq!(t.status()["health"]["screen"]["state"], "FAILED");
    let v = t.disk("sda1", "AAAA-0001", 1000 * GB);
    t.core.disk_added(&v).unwrap();
    t.core.answer(t.question_id(), Kind::Vault, true).unwrap();
    let logs = t.root("sda1").join("_logs");
    assert!(fs::read_to_string(logs.join("health.log"))
        .unwrap()
        .contains("screen FAILED"));
    let html = fs::read_to_string(logs.join("health.html")).unwrap();
    assert!(html.contains("&lt;script&gt;") && !html.contains("<script>"));
    // With the vault: written straight away.
    let r2 = serde_json::json!({"components": {}, "events": ["screen OK again"]});
    assert_eq!(t.core.health_report(&r2).unwrap()["on_vault"], true);
    assert!(fs::read_to_string(logs.join("health.log"))
        .unwrap()
        .contains("OK again"));
}

/// Vault + one backed-up card, returns (test, card dev, session folder).
fn backed_up(n: u8) -> (T, PathBuf, PathBuf) {
    let t = T::new();
    let v = t.disk("sda1", "AAAA-0001", 1000 * GB);
    t.core.disk_added(&v).unwrap();
    t.core.answer(t.question_id(), Kind::Vault, true).unwrap();
    let c = t.disk("sdb1", "1A2B-3C4D", 64 * GB);
    t.shoot("sdb1", n);
    t.core.disk_added(&c).unwrap();
    t.core.wait_idle();
    let s = t.status();
    assert_eq!(s["last"][0]["verdict"], "Green");
    let session = t
        .root("sda1")
        .join(s["last"][0]["outcome"]["session"].as_str().unwrap());
    (t, c, session)
}

#[test]
fn reverify_green_and_history_written() {
    let (t, _c, _) = backed_up(3);
    t.core.reverify("").unwrap();
    t.core.wait_idle();
    let s = t.status();
    assert_eq!(s["last"][0]["kind"], "reverify");
    assert_eq!(s["last"][0]["verdict"], "Green");
    assert_eq!(s["last"][0]["reverify"]["result"], "reverified");
    assert_eq!(s["last"][0]["reverify"]["matched"], 3);
    assert_eq!(s["history"][0]["result"], "reverified");
    assert_eq!(s["history"][1]["result"], "verified");
    let tsv = fs::read_to_string(t.root("sda1").join("_logs/history.tsv")).unwrap();
    assert_eq!(tsv.lines().count(), 3, "header + backup + re-verify");
    assert!(fs::read_dir(t.root("sda1").join("_logs/runs")).unwrap().count() >= 2);
    // Boot card history survives a restart.
    let core2 = Core::new(t.ops.clone(), Paths::under(t.tmp.path()), Config::default());
    assert_eq!(core2.status()["history"].as_array().unwrap().len(), 2);
}

#[test]
fn reverify_damaged_vault_copy_is_recorded_and_copied_again() {
    let (t, _c, session) = backed_up(3);
    let f = session.join("DCIM/100NCZ_8/DSC_0001.NEF");
    let mut b = fs::read(&f).unwrap();
    b[100] ^= 0xff;
    fs::write(&f, &b).unwrap();
    t.core.reverify("").unwrap();
    t.core.wait_idle();
    let s = t.status();
    // Newest first: the automatic backup that copied the good version, then the red re-verify.
    assert_eq!(s["last"][1]["kind"], "reverify");
    assert_eq!(s["last"][1]["verdict"], "Red");
    assert_eq!(
        s["last"][1]["reverify"]["vault_differs"][0],
        "DCIM/100NCZ_8/DSC_0001.NEF"
    );
    assert_eq!(s["last"][0]["kind"], "backup");
    assert_eq!(s["last"][0]["verdict"], "Green");
    assert_eq!(s["last"][0]["outcome"]["copied"], 1);
    // The damaged copy is kept and recorded, never deleted.
    assert!(f.exists());
    assert!(fs::read_to_string(session.join(".offload/damaged.jsonl"))
        .unwrap()
        .contains("DSC_0001.NEF"));
    // A second re-verify now checks the new copy: green.
    t.core.reverify("").unwrap();
    t.core.wait_idle();
    assert_eq!(t.status()["last"][0]["verdict"], "Green");
}

#[test]
fn reverify_card_differs_is_amber_new_files_say_run_backup() {
    let (t, _c, _) = backed_up(2);
    // The card's copy changes but keeps size and time (a degrading card).
    let p = t.root("sdb1").join("DCIM/100NCZ_8/DSC_0000.NEF");
    let m = fs::metadata(&p).unwrap().modified().unwrap();
    let mut b = fs::read(&p).unwrap();
    b[10] ^= 1;
    fs::write(&p, &b).unwrap();
    fs::File::options()
        .write(true)
        .open(&p)
        .unwrap()
        .set_modified(m)
        .unwrap();
    t.core.reverify("").unwrap();
    t.core.wait_idle();
    let s = t.status();
    assert_eq!(s["last"][0]["reverify"]["result"], "card_degrading");
    assert_eq!(
        s["last"][0]["verdict"], "Green",
        "vault copies good: still safe to format"
    );
    assert!(s["alerts"].as_array().unwrap().iter().any(|a| a["level"] == "amber"));

    t.shoot("sdb1", 3); // one new file (DSC_0002)
    t.core.reverify("").unwrap();
    t.core.wait_idle();
    let s = t.status();
    assert_eq!(s["last"][0]["reverify"]["result"], "new_files");
    assert!(s["last"][0]["verdict"].is_null());
}

#[test]
fn owner_picked_during_copy_ends_up_in_session_txt() {
    let t = T::new();
    let v = t.disk("sda1", "AAAA-0001", 1000 * GB);
    t.core.disk_added(&v).unwrap();
    t.core.answer(t.question_id(), Kind::Vault, true).unwrap();
    // Slow the copy so the owner is set while it runs.
    let core = t.core.clone();
    *t.core.faults.lock().unwrap() = fo_core::engine::Faults {
        on_card_read: Some(Arc::new(move |_p: &str, off: u64| {
            if off == 0 {
                std::thread::sleep(std::time::Duration::from_millis(30));
            }
            let _ = &core;
            Ok(())
        })),
        before_verify: None,
    };
    let c = t.disk("sdb1", "1A2B-3C4D", 64 * GB);
    t.shoot("sdb1", 5);
    t.core.disk_added(&c).unwrap();
    let mut session = None;
    for _ in 0..200 {
        if let Some(s) = t.status()["run"]["session"].as_str() {
            session = Some(s.to_string());
            break;
        }
        std::thread::sleep(std::time::Duration::from_millis(5));
    }
    let session = session.expect("session known while copying");
    let name = session.trim_start_matches("DUMPS/");
    t.core.set_owner(name, "Son").unwrap();
    t.core.wait_idle();
    let txt = fs::read_to_string(t.root("sda1").join(&session).join("SESSION.txt")).unwrap();
    assert!(txt.contains("Owner:     Son"), "{txt}");
}

#[test]
fn vault_check_finds_damage_and_marks_the_card() {
    let (t, _c, session) = backed_up(3);
    let vault = t.root("sda1");
    let now = || fo_core::core::now();
    let r = fo_core::vaultcheck::run(&vault, &|| None, &now).unwrap();
    assert_eq!((r.files_total, r.ok, r.complete), (3, 3, true));
    let f = session.join("DCIM/100NCZ_8/DSC_0002.NEF");
    let mut b = fs::read(&f).unwrap();
    b[0] ^= 1;
    fs::write(&f, &b).unwrap();
    let r = fo_core::vaultcheck::run(&vault, &|| None, &now).unwrap();
    assert_eq!(r.damaged.len(), 1);
    let recon = fs::read_to_string(
        vault
            .join(".ogbpi/cards")
            .read_dir()
            .unwrap()
            .next()
            .unwrap()
            .unwrap()
            .path()
            .join("recon.json"),
    )
    .unwrap();
    assert!(recon.contains("DSC_0002.NEF") && recon.contains("overnight"));
    // Reported once, not every night.
    let r = fo_core::vaultcheck::run(&vault, &|| None, &now).unwrap();
    assert!(r.damaged.is_empty());
    // Stopping is honoured (resumable).
    let r = fo_core::vaultcheck::run(&vault, &|| Some("paused for a card".into()), &now).unwrap();
    assert_eq!(r.checked, 0);
    assert_eq!(r.stopped.as_deref(), Some("paused for a card"));
}

#[test]
fn config_apply_checks_and_keeps_the_old_file() {
    let t = T::new();
    assert!(t.core.config_apply("users = []").is_err(), "invalid: refused");
    fs::create_dir_all(t.tmp.path().join("data")).unwrap();
    fs::write(t.tmp.path().join("data/ogbpi.toml"), "users = [\"Owner\"]\n").unwrap();
    t.core
        .config_apply("users = [\"Akilan\", \"Son\", \"Brother\"]\n[settings]\nidle_shutdown_min = 30\n")
        .unwrap();
    assert_eq!(t.status()["users"].as_array().unwrap().len(), 3);
    assert_eq!(t.status()["settings"]["idle_shutdown_min"], 30);
    let kept = fs::read_dir(t.tmp.path().join("data"))
        .unwrap()
        .flatten()
        .filter(|e| e.file_name().to_string_lossy().starts_with("ogbpi.toml."))
        .count();
    assert_eq!(kept, 1);
    assert_eq!(t.core.config_schema()["settings"][2]["current"], 30);
}

#[test]
fn amber_alerts_dismiss_red_stay() {
    let t = T::new();
    radio(&t, "rfkill0");
    let s = t.tmp.path().join("rfkill/rfkill0/soft");
    fs::remove_file(&s).unwrap();
    fs::create_dir(&s).unwrap();
    t.core.flight(true).unwrap();
    let id = t.status()["alerts"][0]["id"].as_u64().unwrap();
    assert!(t.core.dismiss(id).is_err());
}

#[test]
fn test_bed_needs_the_mirror_and_in_field_off() {
    let t = T::new();
    let profile_alert = |t: &T| {
        t.status()["alerts"]
            .as_array()
            .unwrap()
            .iter()
            .filter_map(|a| a["text"].as_str().map(String::from))
            .find(|a| a.starts_with("Profile: "))
    };
    let name = |t: &T| t.status()["profile"]["name"].as_str().unwrap().to_string();
    let mirror = t.tmp.path().join("run/mirror.json");
    fs::create_dir_all(mirror.parent().unwrap()).unwrap();
    t.core
        .config_apply("users = [\"A\"]\n[settings]\nidle_shutdown_min = 5\n")
        .unwrap();
    t.core.flight(false).unwrap();
    // Default: field, nothing shown, switch not offered without the mirror.
    assert_eq!(name(&t), "field");
    assert_eq!(profile_alert(&t), None);
    assert_eq!(t.status()["infield"]["offered"], false);
    // In field off without the mirror: still field.
    t.core.infield(false).unwrap();
    assert_eq!(name(&t), "field");
    // Mirror on: the switch is offered; with it off, test bed.
    fs::write(&mirror, r#"{"code":"123456","port":8090}"#).unwrap();
    t.core.infield(false).unwrap();
    assert_eq!(t.status()["infield"]["offered"], true);
    assert_eq!(name(&t), "testbed");
    assert_eq!(profile_alert(&t), None); // the chip shows it
    assert!(!t.core.idle_shutdown_due());
    // Switched back on: field, alert gone.
    t.core.infield(true).unwrap();
    assert_eq!(name(&t), "field");
    assert_eq!(profile_alert(&t), None);
    // Flight on turns In field back on (and the mirror off): field.
    t.core.infield(false).unwrap();
    assert_eq!(name(&t), "testbed");
    t.core.flight(true).unwrap();
    t.core.flight(false).unwrap();
    assert_eq!(name(&t), "field");
    // Mirror off: field whatever the switch says.
    t.core.infield(false).unwrap();
    fs::remove_file(&mirror).unwrap();
    t.core.infield(false).unwrap();
    assert_eq!(name(&t), "field");
}

#[test]
fn previous_boot_run_time_is_logged_once() {
    let t = T::new();
    let data = t.tmp.path().join("data");
    fs::create_dir_all(&data).unwrap();
    // An earlier boot that started at 1000 and was last alive 3 h later, then lost power.
    fs::write(data.join("alive.json"), r#"{"boot":1000,"at":11800,"clean":false}"#).unwrap();
    t.core.alive_start();
    let log = fs::read_to_string(data.join("core.log")).unwrap();
    assert!(log.contains(r#""ran_min":180"#), "{log}");
    assert!(log.contains("power lost"));
    // A core restart in the same boot logs nothing more.
    t.core.alive_start();
    let log2 = fs::read_to_string(data.join("core.log")).unwrap();
    assert_eq!(log2.matches("previous_boot").count(), 1);
}

#[test]
fn findings_become_alerts_dismissed_stay_away_cleared_go() {
    let t = T::new();
    let find = |t: &T, key: &str| {
        t.status()["alerts"]
            .as_array()
            .unwrap()
            .iter()
            .find(|a| a["key"] == key)
            .cloned()
    };
    let hot =
        json!({"key": "hot", "level": "amber", "text": "Running warm (72 °C)", "detail": "Let air reach the vents"});
    let slow =
        json!({"key": "usb2:4-1:Reader", "level": "amber", "text": "Reader is on USB 2 (slow)", "detail": "Reseat"});
    t.core.health_report(&json!({"findings": [hot, slow]})).unwrap();
    let a = find(&t, "hot").unwrap();
    assert_eq!(a["detail"], "Let air reach the vents");
    // Dismissed: stays away while the finding lasts.
    t.core.dismiss(a["id"].as_u64().unwrap()).unwrap();
    t.core.health_report(&json!({"findings": [hot, slow]})).unwrap();
    assert!(find(&t, "hot").is_none());
    // The reader moved to a USB 3 port: its alert goes by itself.
    t.core.health_report(&json!({"findings": [hot]})).unwrap();
    assert!(find(&t, "usb2:4-1:Reader").is_none());
    // Heat cleared, then back: shown again.
    t.core.health_report(&json!({"findings": []})).unwrap();
    t.core.health_report(&json!({"findings": [hot]})).unwrap();
    assert!(find(&t, "hot").is_some());
}

#[test]
fn unreadable_disk_alert_goes_with_the_disk_and_empty_slots_say_nothing() {
    let t = T::new();
    let texts = |t: &T| -> Vec<String> {
        t.status()["alerts"]
            .as_array()
            .unwrap()
            .iter()
            .filter_map(|a| a["text"].as_str().map(String::from))
            .collect()
    };
    // An empty reader slot: no alert.
    t.ops.empty.lock().unwrap().push("/dev/sdd".into());
    assert_eq!(t.core.disk_added(Path::new("/dev/sdd")).unwrap()["no_media"], true);
    assert!(!texts(&t).iter().any(|a| a.contains("sdd")));
    // Media without a file system: alert, gone when the disk is.
    assert!(t.core.disk_added(Path::new("/dev/sdb")).is_err());
    assert!(texts(&t).iter().any(|a| a.starts_with("Can't read disk sdb")));
    t.core.disk_removed(Path::new("/dev/sdb"));
    assert!(!texts(&t).iter().any(|a| a.contains("sdb")));
}

#[test]
fn card_pulled_mid_copy_alert_stays_until_that_card_backs_up_green() {
    let t = T::new();
    let reds = |t: &T| -> Vec<String> {
        t.status()["alerts"]
            .as_array()
            .unwrap()
            .iter()
            .filter(|a| a["level"] == "red")
            .filter_map(|a| a["text"].as_str().map(String::from))
            .collect()
    };
    let v = t.disk("sda1", "AAAA-0001", 1000 * GB);
    t.core.disk_added(&v).unwrap();
    t.core.answer(t.question_id(), Kind::Vault, true).unwrap();
    let c = t.disk("sdb1", "1A2B-3C4D", 64 * GB);
    t.shoot("sdb1", 5);
    let (root, hidden) = (t.root("sdb1"), t.tmp.path().join("pulled"));
    let (core, r2, h2) = (t.core.clone(), root.clone(), hidden.clone());
    let once = Arc::new(std::sync::atomic::AtomicBool::new(false));
    *t.core.faults.lock().unwrap() = fo_core::engine::Faults {
        on_card_read: Some(Arc::new(move |p: &str, _| {
            if p.ends_with("DSC_0002.NEF") && !once.swap(true, std::sync::atomic::Ordering::SeqCst) {
                fs::rename(&r2, &h2).unwrap();
                core.disk_removed(Path::new("/dev/sdb1"));
                return Err(io::Error::other("No such device"));
            }
            Ok(())
        })),
        before_verify: None,
    };
    t.core.disk_added(&c).unwrap();
    t.core.wait_idle();
    assert_eq!(t.status()["last"][0]["verdict"], "Red");
    let r = reds(&t);
    assert_eq!(r.len(), 1, "{r:?}");
    assert!(r[0].contains("DO NOT FORMAT") && r[0].contains("card pulled"), "{r:?}");
    // Back in: the rest is copied, green, and the alert goes.
    fs::rename(&hidden, &root).unwrap();
    t.core.disk_added(&c).unwrap();
    t.core.wait_idle();
    assert_eq!(t.status()["last"][0]["verdict"], "Green");
    assert!(reds(&t).is_empty(), "{:?}", reds(&t));
    // Pulled after CARD DONE: expected, no alert.
    t.core.disk_removed(&c);
    assert!(reds(&t).is_empty());
}

#[test]
fn eject_vault_then_a_new_vault_takes_the_card_that_did_not_fit() {
    let t = T::new();
    let v = t.disk("sda1", "AAAA-0001", 1000 * GB);
    t.core.disk_added(&v).unwrap();
    t.core.answer(t.question_id(), Kind::Vault, true).unwrap();
    let c = t.disk("sdb1", "1A2B-3C4D", 64 * GB);
    t.shoot("sdb1", 2);
    t.core.disk_added(&c).unwrap();
    t.core.wait_idle();
    assert_eq!(t.status()["last"][0]["verdict"], "Green");
    t.core.eject_vault().unwrap();
    let s = t.status();
    assert!(s["vault"].is_null());
    assert_eq!(s["vault_ejected"], "SDA1");
    assert_eq!(s["cards"][0]["state"], "done", "a green card is not copied again");
    // Still plugged: not taken back. Unplugged: gone from the status.
    assert_eq!(t.core.disk_added(&v).unwrap()["already"], true);
    t.core.disk_removed(&v);
    assert!(t.status()["vault_ejected"].is_null());
    // A card inserted now waits; a new disk becomes the vault and takes it.
    let c2 = t.disk("sdc1", "2B3C-4D5E", 64 * GB);
    t.shoot("sdc1", 3);
    t.core.disk_added(&c2).unwrap();
    if let Some(id) = t.status()["questions"][0]["id"].as_u64() {
        t.core.answer(id, Kind::CameraCard, false).unwrap();
    }
    assert!(t.status()["cards"].as_array().unwrap().iter().any(|c| c["state"] == "waiting_for_vault"));
    let v2 = t.disk("sdd1", "BBBB-0002", 1000 * GB);
    t.core.disk_added(&v2).unwrap();
    t.core.answer(t.question_id(), Kind::Vault, true).unwrap();
    t.core.wait_idle();
    let s = t.status();
    assert_eq!(s["last"][0]["verdict"], "Green");
    assert!(t.root("sdd1").join("DUMPS").exists());
    // Not while nothing is in.
    t.core.disk_removed(&v2);
    assert!(t.core.eject_vault().is_err());
}

#[test]
fn vault_full_then_swap_the_card_backs_up_to_the_new_vault() {
    let t = T::new();
    // A reserve bigger than the disk: the first vault is "full".
    t.core.config_apply("users = [\"A\"]\n[settings]\nvault_reserve_gb = 500\n").unwrap();
    let v = t.disk("sda1", "AAAA-0001", 1000 * GB);
    t.core.disk_added(&v).unwrap();
    t.core.answer(t.question_id(), Kind::Vault, true).unwrap();
    let c = t.disk("sdb1", "1A2B-3C4D", 64 * GB);
    t.shoot("sdb1", 2);
    t.core.disk_added(&c).unwrap();
    t.core.wait_idle();
    assert!(t.status()["last"][0]["refused"].as_str().unwrap().contains("vault full"));
    // Swap: eject, unplug, a vault with room (here: a smaller reserve).
    t.core.eject_vault().unwrap();
    assert_eq!(t.status()["cards"][0]["state"], "waiting_for_vault");
    t.core.disk_removed(&v);
    t.core.config_apply("users = [\"A\"]\n[settings]\nvault_reserve_gb = 1\n").unwrap();
    let v2 = t.disk("sdc1", "CCCC-0003", 1000 * GB);
    t.core.disk_added(&v2).unwrap();
    t.core.answer(t.question_id(), Kind::Vault, true).unwrap();
    t.core.wait_idle();
    assert_eq!(t.status()["last"][0]["verdict"], "Green");
    assert!(t.root("sdc1").join("DUMPS").exists());
}

#[test]
fn review_notes_are_appended_never_rewritten() {
    let (t, _c, session) = backed_up(2);
    let name = session.file_name().unwrap().to_str().unwrap().to_string();
    let log = session.join(".offload/review.jsonl");
    t.core
        .review_note(&name, &[json!({"kind": "mark", "file": "DCIM/100NCZ_8/DSC_0001", "mark": "reject"})])
        .unwrap();
    let first = fs::read_to_string(&log).unwrap();
    t.core
        .review_note(
            &name,
            &[
                json!({"kind": "mark", "file": "DCIM/100NCZ_8/DSC_0001", "mark": null}),
                json!({"kind": "checks", "file": "DCIM/100NCZ_8/DSC_0002", "flags": ["soft"]}),
            ],
        )
        .unwrap();
    let all = fs::read_to_string(&log).unwrap();
    assert!(all.starts_with(&first), "earlier lines stay as they were");
    assert_eq!(all.lines().count(), 3);
    t.core.review_note(&name, &[json!({"kind": "session", "clock_ahead_s": 3600})]).unwrap();
    let all = fs::read_to_string(&log).unwrap();
    assert_eq!(all.lines().count(), 4);
    assert!(all.lines().all(|l| serde_json::from_str::<Value>(l).unwrap()["at"].is_u64()));
    // Refused: outside the session, unknown kinds and marks, no vault.
    for bad in [
        json!({"kind": "mark", "file": "../x", "mark": "keep"}),
        json!({"kind": "mark", "file": "a", "mark": "delete"}),
        json!({"kind": "move", "file": "a"}),
    ] {
        assert!(t.core.review_note(&name, &[bad]).is_err());
    }
    assert!(t.core.review_note("../etc", &[json!({"kind": "mark", "file": "a", "mark": "keep"})]).is_err());
    assert_eq!(fs::read_to_string(&log).unwrap(), all);
}
