//! The overnight vault health check (docs/DECISIONS.md §8 "Re-verify", part 2).
//!
//! Reads the vault only, comparing every copy with its session's manifest.
//! Resumable: the last-checked time of each file is kept in
//! `.ogbpi/vaultcheck.json`, and the least recently checked files go first, so a
//! full vault is covered over several nights. The caller stops it at the end of
//! the window, on a card insert (the backup takes the vault), when hot, or on an
//! undervoltage flag. A damaged copy is recorded in its session's
//! `.offload/damaged.jsonl` (never deleted) and put on its card's recon list
//! ("Re-insert card X"), so the next backup copies the good version from the card.

use std::collections::BTreeMap;
use std::fs;
use std::io;
use std::path::Path;

use serde::{Deserialize, Serialize};
use xxhash_rust::xxh3::Xxh3;

use crate::engine::hash_hex;
use crate::fsutil;
use crate::ledger::{Ledger, Recon, ReconItem};
use crate::reverify::record_damaged;

const STATE: &str = ".ogbpi/vaultcheck.json";

#[derive(Debug, Default, Serialize, Deserialize)]
struct State {
    version: u32,
    /// Vault path → last checked (unix seconds).
    checked: BTreeMap<String, u64>,
    /// Copies already found damaged (recorded once, not reported every night).
    #[serde(default)]
    damaged: std::collections::BTreeSet<String>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct CheckOutcome {
    pub started: u64,
    pub finished: u64,
    pub files_total: usize,
    pub checked: usize,
    pub ok: usize,
    pub damaged: Vec<String>,
    /// In a manifest but not on the vault (single files; whole sessions moved off are skipped).
    pub missing: Vec<String>,
    /// Every file has been checked at least once by the latest pass.
    pub complete: bool,
    pub stopped: Option<String>,
}

/// Parse an xxhsum manifest line: `hash  name`, or `\hash  name` with escapes.
fn parse_manifest_line(l: &str) -> Option<(String, String)> {
    let (esc, l) = match l.strip_prefix('\\') {
        Some(r) => (true, r),
        None => (false, l),
    };
    let (h, name) = l.split_once("  ")?;
    if h.len() != 32 || !h.bytes().all(|b| b.is_ascii_hexdigit()) {
        return None;
    }
    let name = if esc {
        name.replace("\\n", "\n").replace("\\\\", "\\")
    } else {
        name.to_string()
    };
    Some((h.to_string(), name))
}

/// Every (vault path, recorded hash) in the session manifests.
pub fn manifest_files(vault: &Path) -> Vec<(String, String)> {
    let mut v = Vec::new();
    let Ok(d) = fs::read_dir(vault.join("DUMPS")) else {
        return v;
    };
    let mut sessions: Vec<_> = d
        .flatten()
        .map(|e| e.file_name().to_string_lossy().into_owned())
        .collect();
    sessions.sort();
    for s in sessions {
        let m = vault.join("DUMPS").join(&s).join(".offload/manifest.xxh128");
        let Ok(text) = fs::read_to_string(&m) else { continue };
        let complete = text.ends_with('\n');
        let lines: Vec<&str> = text.lines().collect();
        for (i, l) in lines.iter().enumerate() {
            if i + 1 == lines.len() && !complete {
                break; // torn last line
            }
            if let Some((h, name)) = parse_manifest_line(l) {
                v.push((format!("DUMPS/{s}/{name}"), h));
            }
        }
    }
    v
}

/// Run (or continue) the check. `keep_going` is asked before each file; returning
/// `Some(reason)` stops it there. Progress is saved after every file.
pub fn run(vault: &Path, keep_going: &dyn Fn() -> Option<String>, now: &dyn Fn() -> u64) -> io::Result<CheckOutcome> {
    let state_path = vault.join(STATE);
    let mut st: State = fs::read(&state_path)
        .ok()
        .and_then(|b| serde_json::from_slice(&b).ok())
        .unwrap_or_default();
    st.version = 1;
    let files = manifest_files(vault);
    let mut out = CheckOutcome {
        started: now(),
        files_total: files.len(),
        ..Default::default()
    };
    // Least recently checked first.
    let mut order: Vec<&(String, String)> = files.iter().filter(|(p, _)| !st.damaged.contains(p)).collect();
    order.sort_by_key(|(p, _)| st.checked.get(p).copied().unwrap_or(0));
    let pass_start = out.started;
    let mut since_save = 0;
    for (path, hash) in order {
        if let Some(why) = keep_going() {
            out.stopped = Some(why);
            break;
        }
        let full = vault.join(path);
        if !full.exists() {
            // A session moved off the vault is not a failure.
            let session_dir: String = path.splitn(3, '/').take(2).collect::<Vec<_>>().join("/");
            if vault.join(&session_dir).join(".offload").exists() {
                out.missing.push(path.clone());
            }
            st.checked.insert(path.clone(), now());
            continue;
        }
        let mut h = Xxh3::new();
        let r = fsutil::read_uncached(&full, |b| {
            h.update(b);
            Ok(())
        });
        out.checked += 1;
        let found = match r {
            Ok(_) => hash_hex(&h),
            Err(e) => format!("unreadable: {e}"),
        };
        if &found == hash {
            out.ok += 1;
        } else {
            out.damaged.push(path.clone());
            st.damaged.insert(path.clone());
            record_damaged(vault, path, hash, &found);
            put_on_recon(vault, path);
        }
        st.checked.insert(path.clone(), now());
        since_save += 1;
        if since_save >= 50 {
            let _ = save(&state_path, &st);
            since_save = 0;
        }
    }
    st.checked.retain(|p, _| files.iter().any(|(f, _)| f == p));
    save(&state_path, &st)?;
    out.complete = files
        .iter()
        .all(|(p, _)| st.damaged.contains(p) || st.checked.get(p).is_some_and(|&t| t >= pass_start));
    out.finished = now();
    Ok(out)
}

fn save(p: &Path, st: &State) -> io::Result<()> {
    let data = serde_json::to_vec(st).map_err(io::Error::other)?;
    fsutil::atomic_write(p, &data)
}

/// Find the card this copy came from and put the file on its recon list.
fn put_on_recon(vault: &Path, vault_path: &str) {
    let Ok(d) = fs::read_dir(vault.join(".ogbpi/cards")) else {
        return;
    };
    for c in d.flatten() {
        let card_id = c.file_name().to_string_lossy().into_owned();
        let Ok(l) = Ledger::load(vault, &card_id) else { continue };
        if let Some(e) = l.entries.values().find(|e| e.vault_path == vault_path) {
            if let Ok(mut r) = Recon::load(vault, &card_id) {
                if !r.items.iter().any(|i| i.card_path == e.card_path) {
                    r.items.push(ReconItem {
                        card_path: e.card_path.clone(),
                        reason: "vault copy damaged (overnight check): re-insert the card".into(),
                        since: crate::core::now(),
                    });
                    let _ = r.save(vault, &card_id);
                }
            }
            return;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn manifest_lines() {
        let h = "0123456789abcdef0123456789abcdef";
        assert_eq!(
            parse_manifest_line(&format!("{h}  DCIM/A.NEF")),
            Some((h.into(), "DCIM/A.NEF".into()))
        );
        assert_eq!(
            parse_manifest_line(&format!("\\{h}  a\\\\b\\nc")),
            Some((h.into(), "a\\b\nc".into()))
        );
        assert_eq!(parse_manifest_line("junk"), None);
    }
}
