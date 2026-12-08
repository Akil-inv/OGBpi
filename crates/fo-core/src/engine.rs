//! The backup engine: read the card once, prove every copy, never guess.
//!
//! Steps (docs/DECISIONS.md §8 "Backup run"):
//! 1. Recover from any earlier power cut (remove leftover `.fo-part` files only).
//! 2. Scan the card. Anything unreadable → refuse before writing.
//! 3. Plan against the card's ledger; recon files first.
//! 4. Space check against the vault reserve → refuse before writing.
//! 5. Stage A (thread): card → `.<name>.fo-part` + xxh128 in one pass, fsync.
//!    Stage B (this thread): read the part back past the page cache, compare,
//!    rename, append ledger + manifest. A runs on file N+1 while B checks file N.
//! 6. CARD DONE when stage A has read the last byte.
//! 7. Green only if every file on the card is verified and the recon list is empty.
//!
//! The engine works on mounted paths. Locking and mounting the card read-only
//! is done before it is called.

use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, File, OpenOptions};
use std::io::{self, Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::mpsc;
use std::sync::Arc;
use std::time::{SystemTime, UNIX_EPOCH};

use serde::Serialize;
use xxhash_rust::xxh3::Xxh3;

use crate::fsutil::{self, ReadMethod};
use crate::ledger::{self, Entry, Ledger, Recon, ReconItem};
use crate::scan::{self, CardFile, ScanError};

/// FAT/exFAT store times with 2-second precision.
pub const MTIME_TOLERANCE_NS: i128 = 2_000_000_000;
const CHUNK: usize = 1 << 20;

/// Hook called before each chunk read from the card with (card path, offset).
pub type ReadHook = Arc<dyn Fn(&str, u64) -> io::Result<()> + Send + Sync>;
/// Hook called in stage B with (card path, temp file) just before read-back.
pub type VerifyHook = Arc<dyn Fn(&str, &Path) + Send + Sync>;

/// Test hooks for simulating faults. Never set in production.
#[derive(Default, Clone)]
pub struct Faults {
    /// Return an error to simulate a card read failure.
    pub on_card_read: Option<ReadHook>,
    /// Change the temp file to simulate a bad copy.
    pub before_verify: Option<VerifyHook>,
}

/// One backup of one card.
pub struct Job {
    pub card_root: PathBuf,
    pub vault_root: PathBuf,
    pub card_id: String,
    pub card_label: String,
    /// Folder name under `DUMPS/`, e.g. `2026-12-20_0614_NIKON-Z8_1A2B3C4D`.
    pub session_name: String,
    /// Shown in SESSION.txt, e.g. `2026-12-20 06:14 IST`.
    pub started_at: String,
    /// Space on the vault that is never written into.
    pub reserve_bytes: u64,
    /// Set to stop the run cleanly (shutdown during a backup). Files not yet
    /// proven go on the recon list; the card is not safe to format.
    pub stop: Arc<AtomicBool>,
    pub faults: Faults,
}

#[derive(Debug, Clone, Serialize)]
pub enum Event {
    Planned {
        files_on_card: usize,
        to_copy: usize,
        bytes_to_copy: u64,
        skipped: usize,
        recon_first: usize,
    },
    Progress {
        read_bytes: u64,
        verified_bytes: u64,
    },
    Verified {
        card_path: String,
    },
    Recopy {
        card_path: String,
    },
    Failed {
        card_path: String,
        reason: String,
    },
    CardDone,
    /// The session folder (relative to the vault) this run writes to.
    Session {
        rel: String,
    },
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub enum Verdict {
    /// Every file on the card has a proven copy: safe to format.
    Green,
    /// Something is not proven: do not format.
    Red,
}

#[derive(Debug, Clone, Serialize)]
pub struct Outcome {
    pub verdict: Verdict,
    pub files_on_card: usize,
    pub bytes_on_card: u64,
    pub copied: usize,
    pub copied_bytes: u64,
    pub already_verified: usize,
    pub failed: Vec<ReconItem>,
    /// Recon list after this run (red while not empty).
    pub recon_left: usize,
    /// Same name as a verified file but different size or time (amber alert).
    pub changed: Vec<String>,
    /// Session folder relative to the vault, if any new files were copied.
    pub session: Option<String>,
    pub card_removed: bool,
    pub vault_reserve_reached: bool,
    pub read_back: Option<ReadMethod>,
    pub recovered_parts: usize,
    pub ignored_ledger_lines: usize,
}

/// Refusals before anything is written.
#[derive(Debug)]
pub enum RunError {
    CardUnreadable(ScanError),
    VaultFull { needs: u64, has: u64 },
    Io(io::Error),
}

impl std::fmt::Display for RunError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            RunError::CardUnreadable(e) => write!(f, "card can't be read: {e}"),
            RunError::VaultFull { needs, has } => {
                write!(f, "vault full: needs {needs} bytes, has {has} above the reserve")
            }
            RunError::Io(e) => write!(f, "{e}"),
        }
    }
}

impl From<io::Error> for RunError {
    fn from(e: io::Error) -> Self {
        RunError::Io(e)
    }
}

/// Remove leftover temp files from an interrupted run. The only removal on the vault.
pub fn recover_vault(vault: &Path) -> io::Result<usize> {
    let mut n = 0;
    for top in ["DUMPS", ".ogbpi"] {
        let d = vault.join(top);
        if d.is_dir() {
            n += remove_parts_under(&d)?;
        }
    }
    Ok(n)
}

fn remove_parts_under(dir: &Path) -> io::Result<usize> {
    let mut n = 0;
    for ent in fs::read_dir(dir)? {
        let ent = ent?;
        let p = ent.path();
        let ft = ent.file_type()?;
        if ft.is_dir() {
            n += remove_parts_under(&p)?;
        } else if ft.is_file() && fsutil::is_part(&p) {
            fsutil::remove_part(&p)?;
            n += 1;
        }
    }
    if n > 0 {
        fsutil::fsync_dir(dir)?;
    }
    Ok(n)
}

pub fn hash_hex(h: &Xxh3) -> String {
    format!("{:032x}", h.digest128())
}

struct Planned {
    file: CardFile,
    changed: bool,
}

/// Run one backup. Errors are refusals before writing; everything after that
/// ends in an [`Outcome`] (green or red).
pub fn run(job: &Job, on: &(dyn Fn(Event) + Sync)) -> Result<Outcome, RunError> {
    let vault = &job.vault_root;
    let recovered = recover_vault(vault)?;

    let files = scan::scan(&job.card_root).map_err(RunError::CardUnreadable)?;
    let mut ledger = Ledger::load(vault, &job.card_id)?;
    let recon = Recon::load(vault, &job.card_id)?;
    let recon_paths: BTreeSet<&str> = recon.items.iter().map(|r| r.card_path.as_str()).collect();

    // Plan.
    let mut first = Vec::new();
    let mut rest = Vec::new();
    let mut skipped = 0usize;
    for f in &files {
        let (skip, changed) = match ledger.entries.get(&f.rel) {
            Some(e) => {
                let same = e.size == f.size && (e.mtime_ns - f.mtime_ns).abs() <= MTIME_TOLERANCE_NS;
                let copy_ok = fs::metadata(vault.join(&e.vault_path))
                    .map(|m| m.len() == e.size)
                    .unwrap_or(false);
                (same && copy_ok, !same)
            }
            None => (false, false),
        };
        if skip && !recon_paths.contains(f.rel.as_str()) {
            skipped += 1;
        } else if recon_paths.contains(f.rel.as_str()) {
            first.push(Planned {
                file: f.clone(),
                changed,
            });
        } else {
            rest.push(Planned {
                file: f.clone(),
                changed,
            });
        }
    }
    let recon_first = first.len();
    first.extend(rest);
    let plan = first;
    let bytes_to_copy: u64 = plan.iter().map(|p| p.file.size).sum();
    on(Event::Planned {
        files_on_card: files.len(),
        to_copy: plan.len(),
        bytes_to_copy,
        skipped,
        recon_first,
    });

    // Space check before writing anything.
    let free = fsutil::free_bytes(vault)?;
    let has = free.saturating_sub(job.reserve_bytes);
    if bytes_to_copy > has {
        return Err(RunError::VaultFull {
            needs: bytes_to_copy,
            has,
        });
    }

    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let mut out = Outcome {
        verdict: Verdict::Red,
        files_on_card: files.len(),
        bytes_on_card: files.iter().map(|f| f.size).sum(),
        copied: 0,
        copied_bytes: 0,
        already_verified: skipped,
        failed: vec![],
        recon_left: 0,
        changed: plan.iter().filter(|p| p.changed).map(|p| p.file.rel.clone()).collect(),
        session: None,
        card_removed: false,
        vault_reserve_reached: false,
        read_back: None,
        recovered_parts: recovered,
        ignored_ledger_lines: ledger.ignored_lines,
    };

    if !plan.is_empty() {
        let session_rel = unique_session(vault, &job.session_name)?;
        let session_dir = vault.join(&session_rel);
        fsutil::create_dir_all_durable(&session_dir.join(".offload"))?;
        out.session = Some(session_rel.clone());
        on(Event::Session {
            rel: session_rel.clone(),
        });
        pipeline(job, &plan, &session_rel, &mut ledger, &mut out, on)?;
        write_session_txt(job, &session_dir, &out)?;
    } else {
        on(Event::CardDone);
    }

    // Recon list: this run's failures, plus earlier items no longer on the card.
    let on_card: BTreeSet<&str> = files.iter().map(|f| f.rel.as_str()).collect();
    let mut items: BTreeMap<String, ReconItem> = BTreeMap::new();
    for r in &recon.items {
        if !on_card.contains(r.card_path.as_str()) && !ledger.entries.contains_key(&r.card_path) {
            items.insert(
                r.card_path.clone(),
                ReconItem {
                    reason: "missing from card".into(),
                    ..r.clone()
                },
            );
        }
    }
    for f in &out.failed {
        items.insert(
            f.card_path.clone(),
            ReconItem {
                since: now,
                ..f.clone()
            },
        );
    }
    let new_recon = Recon {
        version: 1,
        items: items.into_values().collect(),
    };
    if !new_recon.items.is_empty() || !recon.items.is_empty() {
        new_recon.save(vault, &job.card_id)?;
    }
    out.recon_left = new_recon.items.len();

    let all_proven = files.iter().all(|f| {
        ledger
            .entries
            .get(&f.rel)
            .map(|e| e.size == f.size && (e.mtime_ns - f.mtime_ns).abs() <= MTIME_TOLERANCE_NS)
            .unwrap_or(false)
    });
    out.verdict = if all_proven && out.failed.is_empty() && out.recon_left == 0 {
        Verdict::Green
    } else {
        Verdict::Red
    };
    Ok(out)
}

fn unique_session(vault: &Path, name: &str) -> io::Result<String> {
    let base = format!("DUMPS/{name}");
    let mut rel = base.clone();
    let mut k = 2;
    while vault.join(&rel).exists() {
        rel = format!("{base}-{k}");
        k += 1;
    }
    Ok(rel)
}

/// Message from stage A to stage B.
enum Copied {
    Ready { idx: usize, hash: String, part: PathBuf },
    Failed { idx: usize, reason: String },
}

fn pipeline(
    job: &Job,
    plan: &[Planned],
    session_rel: &str,
    ledger: &mut Ledger,
    out: &mut Outcome,
    on: &(dyn Fn(Event) + Sync),
) -> Result<(), RunError> {
    let vault = &job.vault_root;
    let read_bytes = AtomicU64::new(0);
    let verified_bytes = AtomicU64::new(0);
    let card_removed = AtomicBool::new(false);
    let reserve_hit = AtomicBool::new(false);
    let final_of = |p: &Planned| vault.join(session_rel).join(&p.file.rel);

    std::thread::scope(|s| -> Result<(), RunError> {
        let (tx, rx) = mpsc::sync_channel::<Copied>(2);
        let (read_bytes, verified_bytes, card_removed, reserve_hit, final_of) =
            (&read_bytes, &verified_bytes, &card_removed, &reserve_hit, &final_of);
        let a = s.spawn(move || {
            for (idx, p) in plan.iter().enumerate() {
                let msg = if job.stop.load(Ordering::SeqCst) {
                    Copied::Failed {
                        idx,
                        reason: "stopped for shutdown".into(),
                    }
                } else if card_removed.load(Ordering::SeqCst) {
                    Copied::Failed {
                        idx,
                        reason: "card removed".into(),
                    }
                } else if reserve_hit.load(Ordering::SeqCst)
                    || fsutil::free_bytes(vault)
                        .map(|f| f < job.reserve_bytes + p.file.size)
                        .unwrap_or(true)
                {
                    reserve_hit.store(true, Ordering::SeqCst);
                    Copied::Failed {
                        idx,
                        reason: "vault reached its reserve".into(),
                    }
                } else {
                    let progress = |n: u64| {
                        let r = read_bytes.fetch_add(n, Ordering::Relaxed) + n;
                        on(Event::Progress {
                            read_bytes: r,
                            verified_bytes: verified_bytes.load(Ordering::Relaxed),
                        });
                    };
                    match copy_to_part(job, &p.file, &final_of(p), &progress) {
                        Ok((hash, part)) => Copied::Ready { idx, hash, part },
                        Err(e) => {
                            if !job.card_root.exists() || fs::read_dir(&job.card_root).is_err() {
                                card_removed.store(true, Ordering::SeqCst);
                                Copied::Failed {
                                    idx,
                                    reason: "card removed".into(),
                                }
                            } else {
                                Copied::Failed {
                                    idx,
                                    reason: format!("card read error: {e}"),
                                }
                            }
                        }
                    }
                };
                if tx.send(msg).is_err() {
                    return;
                }
            }
            // Every byte the card has to give has been read: the card can go back to the camera.
            on(Event::CardDone);
        });

        let mut result = Ok(());
        for msg in rx {
            let (idx, outcome) = match msg {
                Copied::Failed { idx, reason } => (idx, Err(reason)),
                Copied::Ready { idx, hash, part } => {
                    let p = &plan[idx];
                    let r = prove(job, p, &hash, &part, &final_of(p), out).or_else(|reason| {
                        // One more copy from the card, then prove again.
                        on(Event::Recopy {
                            card_path: p.file.rel.clone(),
                        });
                        let _ = fsutil::remove_part(&part);
                        match copy_to_part(job, &p.file, &final_of(p), &|_| {}) {
                            Ok((h2, part2)) => prove(job, p, &h2, &part2, &final_of(p), out),
                            Err(e) => Err(format!("{reason}; copy again failed: {e}")),
                        }
                    });
                    (idx, r.map(|()| hash))
                }
            };
            let p = &plan[idx];
            match outcome {
                Ok(hash) => {
                    let vault_path = format!("{session_rel}/{}", p.file.rel);
                    let entry = Entry {
                        card_path: p.file.rel.clone(),
                        size: p.file.size,
                        mtime_ns: p.file.mtime_ns,
                        hash: hash.clone(),
                        vault_path,
                    };
                    if let Err(e) = ledger::append_manifest(&vault.join(session_rel), &hash, &p.file.rel)
                        .and_then(|()| ledger.append(vault, &job.card_id, entry))
                    {
                        // The vault can't take records any more: stop.
                        result = Err(RunError::Io(e));
                        break;
                    }
                    out.copied += 1;
                    out.copied_bytes += p.file.size;
                    let v = verified_bytes.fetch_add(p.file.size, Ordering::Relaxed) + p.file.size;
                    on(Event::Progress {
                        read_bytes: read_bytes.load(Ordering::Relaxed),
                        verified_bytes: v,
                    });
                    on(Event::Verified {
                        card_path: p.file.rel.clone(),
                    });
                }
                Err(reason) => {
                    let _ = fsutil::remove_part(&fsutil::part_path(&final_of(p)));
                    on(Event::Failed {
                        card_path: p.file.rel.clone(),
                        reason: reason.clone(),
                    });
                    out.failed.push(ReconItem {
                        card_path: p.file.rel.clone(),
                        reason,
                        since: 0,
                    });
                }
            }
        }
        let _ = a.join();
        result
    })?;
    out.card_removed = card_removed.load(Ordering::SeqCst);
    out.vault_reserve_reached = reserve_hit.load(Ordering::SeqCst);
    Ok(())
}

/// Stage A: read the card file once, write the temp file and hash in the same pass.
fn copy_to_part(job: &Job, f: &CardFile, final_path: &Path, progress: &dyn Fn(u64)) -> io::Result<(String, PathBuf)> {
    let dir = final_path.parent().expect("session path has a parent");
    fsutil::create_dir_all_durable(dir)?;
    let part = fsutil::part_path(final_path);
    let _ = fsutil::remove_part(&part);
    let res = (|| {
        let mut src = File::open(job.card_root.join(&f.rel))?;
        let mut dst = OpenOptions::new().write(true).create_new(true).open(&part)?;
        let mut h = Xxh3::new();
        let mut buf = vec![0u8; CHUNK];
        let mut off = 0u64;
        loop {
            if let Some(hook) = &job.faults.on_card_read {
                hook(&f.rel, off)?;
            }
            let n = src.read(&mut buf)?;
            if n == 0 {
                break;
            }
            h.update(&buf[..n]);
            dst.write_all(&buf[..n])?;
            off += n as u64;
            progress(n as u64);
        }
        if off != f.size {
            return Err(io::Error::new(
                io::ErrorKind::UnexpectedEof,
                format!("read {off} of {} bytes", f.size),
            ));
        }
        fsutil::set_mtime(&dst, f.mtime_ns)?;
        dst.sync_all()?;
        Ok(hash_hex(&h))
    })();
    match res {
        Ok(hash) => Ok((hash, part)),
        Err(e) => {
            let _ = fsutil::remove_part(&part);
            Err(e)
        }
    }
}

/// Stage B: read the temp file back from the disk, compare, then make it final.
fn prove(job: &Job, p: &Planned, hash: &str, part: &Path, final_path: &Path, out: &mut Outcome) -> Result<(), String> {
    if let Some(hook) = &job.faults.before_verify {
        hook(&p.file.rel, part);
    }
    let mut h = Xxh3::new();
    let method = fsutil::read_uncached(part, |b| {
        h.update(b);
        Ok(())
    })
    .map_err(|e| format!("vault read-back failed: {e}"))?;
    out.read_back.get_or_insert(method);
    let back = hash_hex(&h);
    if back != hash {
        return Err("copy on the vault does not match the card".into());
    }
    rename_noreplace(part, final_path).map_err(|e| format!("can't finish copy: {e}"))?;
    fsutil::fsync_dir(final_path.parent().expect("parent")).map_err(|e| e.to_string())
}

/// Rename without ever replacing an existing file.
fn rename_noreplace(from: &Path, to: &Path) -> io::Result<()> {
    use std::ffi::CString;
    use std::os::unix::ffi::OsStrExt;
    let a = CString::new(from.as_os_str().as_bytes())?;
    let b = CString::new(to.as_os_str().as_bytes())?;
    // Direct system call: also available in static (musl) builds.
    let r = unsafe {
        libc::syscall(
            libc::SYS_renameat2,
            libc::AT_FDCWD,
            a.as_ptr(),
            libc::AT_FDCWD,
            b.as_ptr(),
            libc::RENAME_NOREPLACE,
        )
    };
    if r == 0 {
        return Ok(());
    }
    let e = io::Error::last_os_error();
    match e.raw_os_error() {
        // File system without RENAME_NOREPLACE (e.g. some exFAT drivers): check, then rename.
        Some(libc::EINVAL) | Some(libc::ENOSYS) => {
            if to.exists() {
                return Err(io::Error::new(
                    io::ErrorKind::AlreadyExists,
                    "a file with this name already exists",
                ));
            }
            fs::rename(from, to)
        }
        _ => Err(e),
    }
}

fn write_session_txt(job: &Job, session_dir: &Path, out: &Outcome) -> io::Result<()> {
    let session = session_dir
        .file_name()
        .map(|n| n.to_string_lossy().into_owned())
        .unwrap_or_default();
    // The owner may have been picked on screen during the copy.
    let owner = fs::read_to_string(session_dir.join(".offload/owner.jsonl"))
        .ok()
        .and_then(|t| {
            t.lines().rev().find_map(|l| {
                serde_json::from_str::<serde_json::Value>(l).ok()?["owner"]
                    .as_str()
                    .map(String::from)
            })
        })
        .unwrap_or_else(|| "Unassigned".into());
    let status = if out.failed.is_empty() {
        "all copies verified"
    } else {
        "NOT complete: see recon list"
    };
    let text = format!(
        "OGBpi backup session\n\
         Session:   {session}\n\
         Owner:     {owner}\n\
         Card:      {label} (ID {id})\n\
         Inserted:  {at}\n\
         Files:     {n} ({bytes} bytes)\n\
         Status:    {status}\n\
         \n\
         Check this folder at home:\n  cd \"{session}\" && xxhsum -c .offload/manifest.xxh128\n",
        label = job.card_label,
        id = job.card_id,
        at = job.started_at,
        n = out.copied,
        bytes = out.copied_bytes,
    );
    fsutil::atomic_write(&session_dir.join("SESSION.txt"), text.as_bytes())
}
