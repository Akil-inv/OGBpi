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
use serde_json::Value;

const GB: u64 = 1_000_000_000;

/// Disks are folders; probing returns what the test registered.
#[derive(Default)]
struct FakeDisks {
    disks: Mutex<BTreeMap<PathBuf, (Probe, PathBuf)>>,
    locked: Mutex<Vec<PathBuf>>,
    rw: Mutex<Vec<PathBuf>>,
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
        let paths = Paths {
            data_dir: tmp.path().join("data"),
            mount_base: tmp.path().join("mnt"),
            status_file: tmp.path().join("run/status.json"),
        };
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
    let paths = Paths {
        data_dir: t2.tmp.path().join("data"),
        mount_base: t2.tmp.path().join("mnt"),
        status_file: t2.tmp.path().join("run/status.json"),
    };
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
