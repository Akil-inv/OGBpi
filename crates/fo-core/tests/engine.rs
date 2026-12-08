//! Engine tests on folders standing in for a mounted card and vault.
//! Faults (bad reads, bad copies, power cuts, full vault, card pulled) are simulated.

use std::fs;
use std::io;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime};

use fo_core::engine::{self, Event, Faults, Job, ReadHook, RunError, Verdict, VerifyHook};
use fo_core::fsutil;
use fo_core::ledger::{Ledger, Recon};

struct Rig {
    _tmp: tempfile::TempDir,
    card: PathBuf,
    vault: PathBuf,
    runs: usize,
}

fn data(seed: u64, len: usize) -> Vec<u8> {
    let mut x = seed.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);
    (0..len)
        .map(|_| {
            x ^= x << 13;
            x ^= x >> 7;
            x ^= x << 17;
            x as u8
        })
        .collect()
}

impl Rig {
    fn new() -> Rig {
        let tmp = tempfile::tempdir().unwrap();
        let card = tmp.path().join("card");
        let vault = tmp.path().join("vault");
        fs::create_dir_all(&card).unwrap();
        fs::create_dir_all(&vault).unwrap();
        Rig {
            _tmp: tmp,
            card,
            vault,
            runs: 0,
        }
    }

    fn shoot(&self, rel: &str, seed: u64, len: usize) {
        let p = self.card.join(rel);
        fs::create_dir_all(p.parent().unwrap()).unwrap();
        fs::write(&p, data(seed, len)).unwrap();
        let t = SystemTime::UNIX_EPOCH + Duration::from_secs(1_766_000_000 + seed);
        fs::File::options()
            .write(true)
            .open(&p)
            .unwrap()
            .set_modified(t)
            .unwrap();
    }

    fn standard_card(&self) {
        self.shoot("DCIM/100NCZ_8/DSC_0001.NEF", 1, 2_500_000);
        self.shoot("DCIM/100NCZ_8/DSC_0002.NEF", 2, 1_200_000);
        self.shoot("DCIM/100NCZ_8/DSC_0003.JPG", 3, 300_000);
        self.shoot("DCIM/101NCZ_8/DSC_0004.NEF", 4, 0);
        self.shoot("NIKON/settings.bin", 5, 4096);
    }

    fn job(&mut self, faults: Faults) -> Job {
        self.runs += 1;
        Job {
            card_root: self.card.clone(),
            vault_root: self.vault.clone(),
            card_id: "exfat-1A2B3C4D-64021856256".into(),
            card_label: "NIKON Z 8".into(),
            session_name: format!("2026-12-20_06{:02}_NIKON-Z8_1A2B3C4D", self.runs),
            started_at: "2026-12-20 06:14 IST".into(),
            reserve_bytes: 0,
            stop: Default::default(),
            faults,
        }
    }

    fn run(&mut self, faults: Faults) -> Result<(engine::Outcome, Vec<Event>), RunError> {
        let job = self.job(faults);
        let events = Mutex::new(Vec::new());
        let r = engine::run(&job, &|e| events.lock().unwrap().push(e))?;
        Ok((r, events.into_inner().unwrap()))
    }

    fn session(&self, o: &engine::Outcome) -> PathBuf {
        self.vault.join(o.session.as_ref().expect("a session"))
    }
}

fn assert_same(a: &Path, b: &Path) {
    assert_eq!(
        fs::read(a).unwrap(),
        fs::read(b).unwrap(),
        "{} vs {}",
        a.display(),
        b.display()
    );
    let ma = fs::metadata(a).unwrap().modified().unwrap();
    let mb = fs::metadata(b).unwrap().modified().unwrap();
    assert_eq!(ma, mb, "modification time kept for {}", b.display());
}

fn parts_in(dir: &Path) -> usize {
    let mut n = 0;
    for e in fs::read_dir(dir).unwrap() {
        let p = e.unwrap().path();
        if p.is_dir() {
            n += parts_in(&p);
        } else if fsutil::is_part(&p) {
            n += 1;
        }
    }
    n
}

#[test]
fn first_backup_is_green_and_exact() {
    let mut rig = Rig::new();
    rig.standard_card();
    let (o, ev) = rig.run(Faults::default()).unwrap();
    assert_eq!(o.verdict, Verdict::Green);
    assert_eq!((o.files_on_card, o.copied, o.already_verified), (5, 5, 0));
    let s = rig.session(&o);
    for rel in [
        "DCIM/100NCZ_8/DSC_0001.NEF",
        "DCIM/100NCZ_8/DSC_0003.JPG",
        "DCIM/101NCZ_8/DSC_0004.NEF",
        "NIKON/settings.bin",
    ] {
        assert_same(&rig.card.join(rel), &s.join(rel));
    }
    assert_eq!(parts_in(&rig.vault), 0, "no temp files left");
    assert!(s.join("SESSION.txt").exists());
    assert!(ev.iter().any(|e| matches!(e, Event::CardDone)));
    let ledger = Ledger::load(&rig.vault, "exfat-1A2B3C4D-64021856256").unwrap();
    assert_eq!(ledger.entries.len(), 5);
}

#[test]
fn manifest_checks_with_xxhsum() {
    if Command::new("xxhsum").arg("-V").output().is_err() {
        eprintln!("xxhsum not installed: skipped");
        return;
    }
    let mut rig = Rig::new();
    rig.standard_card();
    let (o, _) = rig.run(Faults::default()).unwrap();
    let out = Command::new("xxhsum")
        .args(["-c", ".offload/manifest.xxh128"])
        .current_dir(rig.session(&o))
        .output()
        .unwrap();
    assert!(out.status.success(), "{}", String::from_utf8_lossy(&out.stdout));
}

#[test]
fn same_card_again_copies_nothing() {
    let mut rig = Rig::new();
    rig.standard_card();
    rig.run(Faults::default()).unwrap();
    let (o, _) = rig.run(Faults::default()).unwrap();
    assert_eq!(o.verdict, Verdict::Green);
    assert_eq!((o.copied, o.already_verified), (0, 5));
    assert!(o.session.is_none(), "no new files, no session folder");
    assert_eq!(fs::read_dir(rig.vault.join("DUMPS")).unwrap().count(), 1);
}

#[test]
fn only_new_files_go_into_the_next_session() {
    let mut rig = Rig::new();
    rig.standard_card();
    rig.run(Faults::default()).unwrap();
    rig.shoot("DCIM/101NCZ_8/DSC_0005.NEF", 6, 800_000);
    let (o, _) = rig.run(Faults::default()).unwrap();
    assert_eq!(o.verdict, Verdict::Green);
    assert_eq!(o.copied, 1);
    let s = rig.session(&o);
    assert_same(
        &rig.card.join("DCIM/101NCZ_8/DSC_0005.NEF"),
        &s.join("DCIM/101NCZ_8/DSC_0005.NEF"),
    );
    assert!(!s.join("DCIM/100NCZ_8/DSC_0001.NEF").exists());
}

#[test]
fn read_error_finishes_the_rest_then_red_then_retry_first() {
    let mut rig = Rig::new();
    rig.standard_card();
    let bad: ReadHook = Arc::new(|p: &str, off| {
        if p.ends_with("DSC_0002.NEF") && off > 0 {
            Err(io::Error::other("simulated read error"))
        } else {
            Ok(())
        }
    });
    let (o, _) = rig
        .run(Faults {
            on_card_read: Some(bad),
            ..Default::default()
        })
        .unwrap();
    assert_eq!(o.verdict, Verdict::Red);
    assert_eq!(o.copied, 4, "the other files are finished");
    assert_eq!(o.failed.len(), 1);
    assert_eq!(o.recon_left, 1);
    assert_eq!(parts_in(&rig.vault), 0);
    let recon = Recon::load(&rig.vault, "exfat-1A2B3C4D-64021856256").unwrap();
    assert_eq!(recon.items[0].card_path, "DCIM/100NCZ_8/DSC_0002.NEF");

    // Re-insert: the failed file is first, lands in the new session, and the card goes green.
    let (o2, ev) = rig.run(Faults::default()).unwrap();
    assert_eq!(o2.verdict, Verdict::Green);
    assert_eq!(o2.copied, 1);
    assert_eq!(o2.recon_left, 0);
    let first = ev.iter().find_map(|e| {
        if let Event::Planned { recon_first, .. } = e {
            Some(*recon_first)
        } else {
            None
        }
    });
    assert_eq!(first, Some(1));
    assert_same(
        &rig.card.join("DCIM/100NCZ_8/DSC_0002.NEF"),
        &rig.session(&o2).join("DCIM/100NCZ_8/DSC_0002.NEF"),
    );
}

#[test]
fn bad_copy_is_copied_once_more() {
    let mut rig = Rig::new();
    rig.standard_card();
    let hits = Arc::new(AtomicUsize::new(0));
    let h = hits.clone();
    let corrupt_once: VerifyHook = Arc::new(move |p: &str, part: &Path| {
        if p.ends_with("DSC_0001.NEF") && h.fetch_add(1, Ordering::SeqCst) == 0 {
            let mut b = fs::read(part).unwrap();
            b[1000] ^= 0xff;
            fs::write(part, b).unwrap();
        }
    });
    let (o, ev) = rig
        .run(Faults {
            before_verify: Some(corrupt_once),
            ..Default::default()
        })
        .unwrap();
    assert_eq!(o.verdict, Verdict::Green);
    assert!(ev.iter().any(|e| matches!(e, Event::Recopy { .. })));
    assert_same(
        &rig.card.join("DCIM/100NCZ_8/DSC_0001.NEF"),
        &rig.session(&o).join("DCIM/100NCZ_8/DSC_0001.NEF"),
    );
}

#[test]
fn copy_that_never_matches_is_red_and_never_final() {
    let mut rig = Rig::new();
    rig.standard_card();
    let corrupt: VerifyHook = Arc::new(|p: &str, part: &Path| {
        if p.ends_with("DSC_0003.JPG") {
            let mut b = fs::read(part).unwrap();
            b[0] ^= 1;
            fs::write(part, b).unwrap();
        }
    });
    let (o, _) = rig
        .run(Faults {
            before_verify: Some(corrupt),
            ..Default::default()
        })
        .unwrap();
    assert_eq!(o.verdict, Verdict::Red);
    assert!(
        !rig.session(&o).join("DCIM/100NCZ_8/DSC_0003.JPG").exists(),
        "an unproven copy never gets its real name"
    );
    assert_eq!(parts_in(&rig.vault), 0);
}

#[test]
fn power_cut_leftovers_are_recovered() {
    let mut rig = Rig::new();
    rig.standard_card();
    rig.run(Faults::default()).unwrap();
    // Simulate a power cut in a later run: a half-written temp file and a torn ledger line.
    let s = rig.vault.join("DUMPS/2026-12-20_0602_NIKON-Z8_1A2B3C4D/DCIM/101NCZ_8");
    fs::create_dir_all(&s).unwrap();
    fs::write(s.join(".DSC_0005.NEF.fo-part"), b"half").unwrap();
    let ledger = rig.vault.join(".ogbpi/cards/exfat-1A2B3C4D-64021856256/verified.txt");
    let mut t = fs::read_to_string(&ledger).unwrap();
    t.push_str("DCIM/101NCZ_8/DSC_0005.NEF\t800000\t17");
    fs::write(&ledger, t).unwrap();
    rig.shoot("DCIM/101NCZ_8/DSC_0005.NEF", 6, 800_000);

    let (o, _) = rig.run(Faults::default()).unwrap();
    assert_eq!(o.recovered_parts, 1);
    assert_eq!(o.ignored_ledger_lines, 1);
    assert_eq!(o.verdict, Verdict::Green);
    assert_eq!(o.copied, 1);
    assert_eq!(parts_in(&rig.vault), 0);
}

#[test]
fn vault_full_refuses_before_writing() {
    let mut rig = Rig::new();
    rig.standard_card();
    let mut job = rig.job(Faults::default());
    job.reserve_bytes = u64::MAX / 2;
    match engine::run(&job, &|_| {}) {
        Err(RunError::VaultFull { needs, .. }) => assert!(needs > 0),
        other => panic!("expected VaultFull, got {:?}", other.map(|o| o.verdict)),
    }
    assert!(!rig.vault.join("DUMPS").exists(), "nothing written");
}

#[test]
fn changed_file_with_same_name_is_copied_and_flagged() {
    let mut rig = Rig::new();
    rig.standard_card();
    rig.run(Faults::default()).unwrap();
    rig.shoot("DCIM/100NCZ_8/DSC_0003.JPG", 99, 310_000);
    let (o, _) = rig.run(Faults::default()).unwrap();
    assert_eq!(o.verdict, Verdict::Green);
    assert_eq!(o.changed, vec!["DCIM/100NCZ_8/DSC_0003.JPG".to_string()]);
    assert_same(
        &rig.card.join("DCIM/100NCZ_8/DSC_0003.JPG"),
        &rig.session(&o).join("DCIM/100NCZ_8/DSC_0003.JPG"),
    );
}

#[test]
fn session_moved_to_nas_is_copied_again() {
    let mut rig = Rig::new();
    rig.standard_card();
    let (o, _) = rig.run(Faults::default()).unwrap();
    // The owner moved the session to the NAS and kept the card unformatted.
    let moved = rig.vault.parent().unwrap().join("nas");
    fs::rename(rig.session(&o), &moved).unwrap();
    let (o2, _) = rig.run(Faults::default()).unwrap();
    assert_eq!(o2.verdict, Verdict::Green);
    assert_eq!(o2.copied, 5);
}

#[test]
fn card_pulled_mid_run_is_red_and_resumes() {
    let mut rig = Rig::new();
    rig.standard_card();
    let card = rig.card.clone();
    let hidden = card.with_extension("pulled");
    let (c2, h2) = (card.clone(), hidden.clone());
    let pull: ReadHook = Arc::new(move |p: &str, _| {
        if p.ends_with("DSC_0002.NEF") {
            let _ = fs::rename(&c2, &h2);
            return Err(io::Error::other("No such device"));
        }
        Ok(())
    });
    let (o, _) = rig
        .run(Faults {
            on_card_read: Some(pull),
            ..Default::default()
        })
        .unwrap();
    assert_eq!(o.verdict, Verdict::Red);
    assert!(o.card_removed);
    assert!(o.copied >= 1, "files verified before the pull stay verified");
    fs::rename(&hidden, &card).unwrap();
    let (o2, _) = rig.run(Faults::default()).unwrap();
    assert_eq!(o2.verdict, Verdict::Green);
    assert_eq!(o2.copied + o.copied, 5);
}

#[test]
fn empty_card_is_green_with_no_session() {
    let mut rig = Rig::new();
    let (o, _) = rig.run(Faults::default()).unwrap();
    assert_eq!(o.verdict, Verdict::Green);
    assert!(o.session.is_none());
}
