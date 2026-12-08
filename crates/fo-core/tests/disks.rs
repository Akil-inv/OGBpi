//! Real block devices (loop devices with ext4 images): probe, lock, mount, back up.
//!
//! Needs root and loop devices, so it runs only with FO_DISK_TESTS=1:
//!   sudo FO_DISK_TESTS=1 cargo test --test disks
//! exFAT cards are checked on the Pi (this kernel may lack the exFAT driver).

use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

use fo_core::classify::{classify, Decision, Facts, Kind};
use fo_core::disk::{self, MountMode};
use fo_core::engine::{self, Faults, Job, Verdict};
use fo_core::identity::{self, Registry};

fn enabled() -> bool {
    std::env::var("FO_DISK_TESTS").as_deref() == Ok("1")
}

fn sh(cmd: &str, args: &[&str]) -> String {
    let o = Command::new(cmd).args(args).output().unwrap();
    assert!(
        o.status.success(),
        "{cmd} {args:?}: {}",
        String::from_utf8_lossy(&o.stderr)
    );
    String::from_utf8_lossy(&o.stdout).trim().to_string()
}

struct Loop {
    dev: PathBuf,
}

impl Loop {
    fn new(img: &Path, mb: u64) -> Loop {
        sh("truncate", &["-s", &format!("{mb}M"), img.to_str().unwrap()]);
        let dev = PathBuf::from(sh("losetup", &["-f", "--show", img.to_str().unwrap()]));
        let _ = disk::set_readonly(&dev, false); // a flag can be left from earlier use
        sh("mkfs.ext4", &["-q", "-F", dev.to_str().unwrap()]);
        Loop { dev }
    }
}

impl Drop for Loop {
    fn drop(&mut self) {
        let _ = disk::set_readonly(&self.dev, false);
        let _ = Command::new("losetup").arg("-d").arg(&self.dev).status();
    }
}

struct Mounted(PathBuf);
impl Drop for Mounted {
    fn drop(&mut self) {
        let _ = disk::unmount(&self.0);
    }
}

#[test]
fn card_is_locked_and_backed_up_to_enrolled_vault() {
    if !enabled() {
        eprintln!("FO_DISK_TESTS not set: skipped");
        return;
    }
    let tmp = tempfile::tempdir().unwrap();
    let t = tmp.path();
    let card = Loop::new(&t.join("card.img"), 64);
    let vault = Loop::new(&t.join("vault.img"), 128);

    // Shoot some files onto the "card", then unmount it.
    let cm = t.join("mnt-card");
    disk::mount(&card.dev, &cm, "ext4", MountMode::ReadWrite).unwrap();
    {
        let _m = Mounted(cm.clone());
        fs::create_dir_all(cm.join("DCIM/100NCZ_8")).unwrap();
        for i in 0..5u8 {
            fs::write(
                cm.join(format!("DCIM/100NCZ_8/DSC_000{i}.NEF")),
                vec![i; 1_000_000 + i as usize],
            )
            .unwrap();
        }
    }
    let before = sh("sha256sum", &[card.dev.to_str().unwrap()]);

    // Probe and classify: no vault yet, small unknown disk with camera files → ask, suggest camera card.
    let pc = disk::probe(&card.dev).unwrap();
    assert_eq!(pc.fs_type, "ext4");
    disk::lock_card(&card.dev).unwrap();
    assert!(disk::is_readonly(&card.dev).unwrap());
    disk::mount(&card.dev, &cm, "ext4", MountMode::ReadOnly).unwrap();
    let _cm = Mounted(cm.clone());
    assert!(fs::write(cm.join("x"), b"x").is_err(), "the card can't be written");
    let facts = Facts {
        size: pc.size,
        used: disk::content_bytes(&cm, 200_000),
        camera_bytes: disk::camera_bytes(&cm),
        ..Default::default()
    };
    assert!(matches!(
        classify(&facts, 512_000_000_000),
        Decision::Ask {
            suggest: Kind::CameraCard,
            ..
        }
    ));

    // The user chose Vault for the other disk (double-tap): unlock, mount read-write, enroll.
    let pv = disk::probe(&vault.dev).unwrap();
    disk::set_readonly(&vault.dev, true).unwrap(); // left over from an earlier card in this reader
    disk::unlock_for_vault(&vault.dev).unwrap();
    let vm = t.join("mnt-vault");
    disk::mount(&vault.dev, &vm, "ext4", MountMode::ReadWrite).unwrap();
    let _vm = Mounted(vm.clone());
    let marker = identity::enroll_vault(&vm, &pv.uuid, 1).unwrap();
    assert!(identity::marker_matches(&marker, &pv));
    let data = t.join("data");
    let mut reg = Registry::load(&data).unwrap();
    reg.note_vault(&marker, &pv, 1);
    let cid = identity::card_id(&pc);
    reg.note_card(&cid, &pc, 1);
    reg.save(&data).unwrap();

    // Back up.
    let job = Job {
        card_root: cm.clone(),
        vault_root: vm.clone(),
        card_id: cid.clone(),
        card_label: pc.label.clone(),
        session_name: format!("2026-12-20_0614_card_{}", identity::short_card_id(&pc)),
        started_at: "2026-12-20 06:14".into(),
        reserve_bytes: 1_000_000,
        stop: Default::default(),
        faults: Faults::default(),
    };
    let o = engine::run(&job, &|_| {}).unwrap();
    assert_eq!(o.verdict, Verdict::Green);
    assert_eq!(o.copied, 5);

    // Known now: a re-attached vault is adopted, the card is a known card.
    let again = Facts {
        known_vault: true,
        has_marker: true,
        ..Default::default()
    };
    assert_eq!(classify(&again, 512_000_000_000), Decision::AdoptVault);

    // The card's bytes did not change at all.
    drop(_cm);
    assert_eq!(sh("sha256sum", &[card.dev.to_str().unwrap()]), before);
}
