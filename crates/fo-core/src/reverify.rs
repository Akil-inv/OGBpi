//! Re-verify a card (manual, card inserted): a full independent second read.
//!
//! Read-only on both sides. Each file in the card's ledger is read from the card
//! and from the vault (past the page cache) at the same time, and both hashes are
//! compared with the hash recorded at backup (docs/DECISIONS.md §8 "Re-verify"):
//!
//! | card | vault | result |
//! |---|---|---|
//! | match | match | re-verified |
//! | differs | match | card degrading: amber, still safe to format |
//! | match | differs | vault copy damaged: red; recorded in the session's `.offload/damaged.jsonl` (never deleted) and put on the recon list, so the good version is copied from the card into a new session |
//! | differs | differs | red, on the recon list |
//!
//! New files on the card are not part of re-verify ("run backup"); files deleted
//! in the camera are info only. Stopped or card pulled: "incomplete", nothing changes.

use std::collections::{BTreeMap, BTreeSet};
use std::fs::File;
use std::io::{self, Read};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Arc;

use serde::Serialize;
use serde_json::json;
use xxhash_rust::xxh3::Xxh3;

use crate::engine::{hash_hex, Event, RunError, MTIME_TOLERANCE_NS};
use crate::fsutil;
use crate::ledger::{Ledger, Recon, ReconItem};
use crate::scan;

pub struct ReverifyJob {
    pub card_root: PathBuf,
    pub vault_root: PathBuf,
    pub card_id: String,
    pub stop: Arc<AtomicBool>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum ReverifyResult {
    /// Every recorded file matches on card and vault, nothing new: safe to format.
    Reverified,
    /// Vault copies good, some card files differ from the record: safe to format, card suspect.
    CardDegrading,
    /// Recorded files good, but the card has files not yet backed up: run backup.
    NewFiles,
    /// A vault copy is damaged or missing, or both differ: not safe to format.
    Failed,
    /// Stopped or card pulled: nothing changes.
    Incomplete,
}

#[derive(Debug, Clone, Serialize)]
pub struct ReverifyOutcome {
    pub result: ReverifyResult,
    pub safe_to_format: bool,
    pub checked: usize,
    pub matched: usize,
    pub card_differs: Vec<String>,
    pub vault_differs: Vec<String>,
    pub both_differ: Vec<String>,
    /// Recorded, but the vault copy is gone (moved off the vault?).
    pub vault_missing: Vec<String>,
    pub unreadable: Vec<String>,
    /// On the card but not in the record: not part of re-verify.
    pub new_on_card: usize,
    /// In the record but deleted in the camera: info only.
    pub deleted_on_card: usize,
    pub bytes: u64,
}

fn hash_file(p: &Path, progress: &dyn Fn(u64)) -> io::Result<String> {
    let mut f = File::open(p)?;
    let mut h = Xxh3::new();
    let mut buf = vec![0u8; 1 << 20];
    loop {
        let n = f.read(&mut buf)?;
        if n == 0 {
            return Ok(hash_hex(&h));
        }
        h.update(&buf[..n]);
        progress(n as u64);
    }
}

fn hash_uncached(p: &Path, progress: &dyn Fn(u64)) -> io::Result<String> {
    let mut h = Xxh3::new();
    fsutil::read_uncached(p, |b| {
        h.update(b);
        progress(b.len() as u64);
        Ok(())
    })?;
    Ok(hash_hex(&h))
}

/// Run a re-verify. `Event::Progress` reports card bytes as `read_bytes` and vault
/// bytes as `verified_bytes`.
pub fn reverify(job: &ReverifyJob, on: &(dyn Fn(Event) + Sync)) -> Result<ReverifyOutcome, RunError> {
    let vault = &job.vault_root;
    let files = scan::scan(&job.card_root).map_err(RunError::CardUnreadable)?;
    let ledger = Ledger::load(vault, &job.card_id)?;
    let on_card: BTreeMap<&str, &scan::CardFile> = files.iter().map(|f| (f.rel.as_str(), f)).collect();

    // Recorded files still on the card (same size and time) are re-verified.
    let mut todo = Vec::new();
    let mut new_on_card = 0;
    for f in &files {
        match ledger.entries.get(&f.rel) {
            Some(e) if e.size == f.size && (e.mtime_ns - f.mtime_ns).abs() <= MTIME_TOLERANCE_NS => todo.push(e),
            _ => new_on_card += 1,
        }
    }
    let deleted_on_card = ledger
        .entries
        .keys()
        .filter(|k| !on_card.contains_key(k.as_str()))
        .count();
    let total: u64 = todo.iter().map(|e| e.size).sum();
    on(Event::Planned {
        files_on_card: files.len(),
        to_copy: todo.len(),
        bytes_to_copy: total,
        skipped: new_on_card,
        recon_first: 0,
    });

    let mut out = ReverifyOutcome {
        result: ReverifyResult::Reverified,
        safe_to_format: false,
        checked: 0,
        matched: 0,
        card_differs: vec![],
        vault_differs: vec![],
        both_differ: vec![],
        vault_missing: vec![],
        unreadable: vec![],
        new_on_card,
        deleted_on_card,
        bytes: total,
    };
    let card_bytes = AtomicU64::new(0);
    let vault_bytes = AtomicU64::new(0);
    let report = || {
        on(Event::Progress {
            read_bytes: card_bytes.load(Ordering::Relaxed),
            verified_bytes: vault_bytes.load(Ordering::Relaxed),
        })
    };
    let mut incomplete = false;
    for e in todo {
        if job.stop.load(Ordering::SeqCst) || !job.card_root.exists() {
            incomplete = true;
            break;
        }
        let vpath = vault.join(&e.vault_path);
        if !vpath.exists() {
            out.vault_missing.push(e.card_path.clone());
            card_bytes.fetch_add(e.size, Ordering::Relaxed);
            vault_bytes.fetch_add(e.size, Ordering::Relaxed);
            continue;
        }
        // Card and vault read at the same time (separate USB links).
        let (c, v) = std::thread::scope(|s| {
            let c = s.spawn(|| {
                hash_file(&job.card_root.join(&e.card_path), &|n| {
                    card_bytes.fetch_add(n, Ordering::Relaxed);
                    report();
                })
            });
            let v = hash_uncached(&vpath, &|n| {
                vault_bytes.fetch_add(n, Ordering::Relaxed);
                report();
            });
            (c.join().unwrap_or_else(|_| Err(io::Error::other("reader panicked"))), v)
        });
        out.checked += 1;
        match (c, v) {
            (Err(_), _) if !job.card_root.exists() || std::fs::read_dir(&job.card_root).is_err() => {
                incomplete = true;
                break;
            }
            (Err(_), _) | (_, Err(_)) => out.unreadable.push(e.card_path.clone()),
            (Ok(c), Ok(v)) => match (c == e.hash, v == e.hash) {
                (true, true) => out.matched += 1,
                (false, true) => out.card_differs.push(e.card_path.clone()),
                (true, false) => {
                    out.vault_differs.push(e.card_path.clone());
                    record_damaged(vault, &e.vault_path, &e.hash, &v);
                }
                (false, false) => out.both_differ.push(e.card_path.clone()),
            },
        }
        on(Event::Verified {
            card_path: e.card_path.clone(),
        });
    }

    if incomplete {
        out.result = ReverifyResult::Incomplete;
        return Ok(out);
    }
    // Damaged and doubtful files go on the recon list: the next backup copies them first.
    let bad: BTreeSet<&String> = out
        .vault_differs
        .iter()
        .chain(&out.both_differ)
        .chain(&out.unreadable)
        .collect();
    if !bad.is_empty() {
        let mut recon = Recon::load(vault, &job.card_id)?;
        let now = crate::core::now();
        for p in bad {
            if !recon.items.iter().any(|r| &r.card_path == p) {
                let reason = if out.vault_differs.contains(p) {
                    "vault copy damaged (re-verify)"
                } else if out.both_differ.contains(p) {
                    "card and vault differ from the record (re-verify)"
                } else {
                    "unreadable during re-verify"
                };
                recon.items.push(ReconItem {
                    card_path: p.clone(),
                    reason: reason.into(),
                    since: now,
                });
            }
        }
        recon.save(vault, &job.card_id)?;
    }
    let failed = !out.vault_differs.is_empty()
        || !out.both_differ.is_empty()
        || !out.unreadable.is_empty()
        || !out.vault_missing.is_empty();
    out.result = if failed {
        ReverifyResult::Failed
    } else if out.new_on_card > 0 {
        ReverifyResult::NewFiles
    } else if !out.card_differs.is_empty() {
        ReverifyResult::CardDegrading
    } else {
        ReverifyResult::Reverified
    };
    out.safe_to_format = matches!(out.result, ReverifyResult::Reverified | ReverifyResult::CardDegrading)
        && Recon::load(vault, &job.card_id)
            .map(|r| r.items.is_empty())
            .unwrap_or(false);
    Ok(out)
}

/// The damaged copy is recorded next to it, never deleted.
pub fn record_damaged(vault: &Path, vault_path: &str, recorded: &str, found: &str) {
    // Session folder = first two parts (DUMPS/<session>).
    let parts: Vec<&str> = vault_path.splitn(3, '/').collect();
    if parts.len() < 3 {
        return;
    }
    let off = vault.join(parts[0]).join(parts[1]).join(".offload");
    let line = json!({"file": parts[2], "recorded": recorded, "found": found, "at": crate::core::now()});
    let _ = fsutil::append_line_durable(&off.join("damaged.jsonl"), &line.to_string());
}
