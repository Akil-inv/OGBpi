//! Per-card ledger (`verified.txt`), session manifests and the recon list.
//!
//! All on the vault under `.ogbpi/cards/<card ID>/` (ledger, recon) and in each
//! session's `.offload/` (manifest). Ledger and manifest are append-only; a torn
//! last line after a power cut is ignored.

use std::collections::BTreeMap;
use std::fs;
use std::io;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};

use crate::fsutil;

/// One verified file: where it came from on the card and where its proven copy is.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Entry {
    /// Path relative to the card root.
    pub card_path: String,
    pub size: u64,
    pub mtime_ns: i128,
    /// xxh128, 32 lowercase hex digits (xxhsum's canonical form).
    pub hash: String,
    /// Path of the verified copy relative to the vault root.
    pub vault_path: String,
}

pub const LEDGER_VERSION: &str = "#fo-ledger v1";

/// Folder for one card's records on the vault.
pub fn card_dir(vault: &Path, card_id: &str) -> PathBuf {
    vault.join(".ogbpi").join("cards").join(card_id)
}

fn ledger_path(vault: &Path, card_id: &str) -> PathBuf {
    card_dir(vault, card_id).join("verified.txt")
}

/// Escape a path for a tab-separated line (tab, newline, CR and backslash).
pub fn esc(s: &str) -> String {
    let mut o = String::with_capacity(s.len());
    for c in s.chars() {
        match c {
            '\\' => o.push_str("\\\\"),
            '\t' => o.push_str("\\t"),
            '\n' => o.push_str("\\n"),
            '\r' => o.push_str("\\r"),
            c => o.push(c),
        }
    }
    o
}

pub fn unesc(s: &str) -> Option<String> {
    let mut o = String::with_capacity(s.len());
    let mut it = s.chars();
    while let Some(c) = it.next() {
        if c == '\\' {
            match it.next()? {
                '\\' => o.push('\\'),
                't' => o.push('\t'),
                'n' => o.push('\n'),
                'r' => o.push('\r'),
                _ => return None,
            }
        } else {
            o.push(c);
        }
    }
    Some(o)
}

impl Entry {
    fn to_line(&self) -> String {
        format!(
            "{}\t{}\t{}\t{}\t{}",
            esc(&self.card_path),
            self.size,
            self.mtime_ns,
            self.hash,
            esc(&self.vault_path)
        )
    }

    fn parse(line: &str) -> Option<Entry> {
        let f: Vec<&str> = line.split('\t').collect();
        if f.len() != 5 || f[3].len() != 32 || !f[3].bytes().all(|b| b.is_ascii_hexdigit()) {
            return None;
        }
        Some(Entry {
            card_path: unesc(f[0])?,
            size: f[1].parse().ok()?,
            mtime_ns: f[2].parse().ok()?,
            hash: f[3].to_string(),
            vault_path: unesc(f[4])?,
        })
    }
}

/// The card's ledger as loaded from the vault: latest entry per card path.
#[derive(Debug, Default)]
pub struct Ledger {
    pub entries: BTreeMap<String, Entry>,
    /// Lines that could not be parsed (torn by a power cut, or damaged).
    pub ignored_lines: usize,
}

impl Ledger {
    pub fn load(vault: &Path, card_id: &str) -> io::Result<Ledger> {
        let p = ledger_path(vault, card_id);
        let text = match fs::read(&p) {
            Ok(b) => String::from_utf8_lossy(&b).into_owned(),
            Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(Ledger::default()),
            Err(e) => return Err(e),
        };
        let mut l = Ledger::default();
        let complete = text.ends_with('\n');
        let lines: Vec<&str> = text.split('\n').collect();
        let last = lines.len().saturating_sub(1);
        for (i, line) in lines.iter().enumerate() {
            if line.is_empty() || line.starts_with('#') {
                continue;
            }
            // The final line without a newline is torn: never trust it.
            if i == last && !complete {
                l.ignored_lines += 1;
                continue;
            }
            match Entry::parse(line) {
                Some(e) => {
                    l.entries.insert(e.card_path.clone(), e);
                }
                None => l.ignored_lines += 1,
            }
        }
        Ok(l)
    }

    /// Append a verified entry to the vault ledger (fsynced) and keep it in memory.
    pub fn append(&mut self, vault: &Path, card_id: &str, e: Entry) -> io::Result<()> {
        let p = ledger_path(vault, card_id);
        if !p.exists() {
            fsutil::append_line_durable(&p, LEDGER_VERSION)?;
        }
        fsutil::append_line_durable(&p, &e.to_line())?;
        self.entries.insert(e.card_path.clone(), e);
        Ok(())
    }
}

/// Append one line to a session manifest, in `xxhsum -c` format (two spaces).
pub fn append_manifest(session_dir: &Path, hash: &str, rel_in_session: &str) -> io::Result<()> {
    let p = session_dir.join(".offload").join("manifest.xxh128");
    // xxhsum escapes names containing a backslash or newline with a leading '\'.
    let line = if rel_in_session.contains(['\\', '\n']) {
        format!(
            "\\{hash}  {}",
            rel_in_session.replace('\\', "\\\\").replace('\n', "\\n")
        )
    } else {
        format!("{hash}  {rel_in_session}")
    };
    fsutil::append_line_durable(&p, &line)
}

/// A file that could not be backed up and must be retried on the next insert.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct ReconItem {
    pub card_path: String,
    pub reason: String,
    /// Unix seconds of the run that recorded it.
    pub since: u64,
}

#[derive(Debug, Default, Serialize, Deserialize)]
pub struct Recon {
    pub version: u32,
    pub items: Vec<ReconItem>,
}

impl Recon {
    pub fn path(vault: &Path, card_id: &str) -> PathBuf {
        card_dir(vault, card_id).join("recon.json")
    }

    pub fn load(vault: &Path, card_id: &str) -> io::Result<Recon> {
        match fs::read(Self::path(vault, card_id)) {
            Ok(b) => serde_json::from_slice(&b).map_err(|e| io::Error::new(io::ErrorKind::InvalidData, e)),
            Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(Recon {
                version: 1,
                items: vec![],
            }),
            Err(e) => Err(e),
        }
    }

    pub fn save(&self, vault: &Path, card_id: &str) -> io::Result<()> {
        let mut data = serde_json::to_vec_pretty(self).map_err(io::Error::other)?;
        data.push(b'\n');
        fsutil::atomic_write(&Self::path(vault, card_id), &data)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn escape_round_trip() {
        for s in ["DCIM/100NCZ_8/DSC_1.NEF", "a\tb\\c\nd"] {
            assert_eq!(unesc(&esc(s)).unwrap(), s);
        }
    }

    #[test]
    fn torn_and_damaged_lines_ignored() {
        let d = tempfile::tempdir().unwrap();
        let v = d.path();
        let mut l = Ledger::load(v, "c1").unwrap();
        let e = Entry {
            card_path: "DCIM/A.NEF".into(),
            size: 3,
            mtime_ns: 5,
            hash: "0".repeat(32),
            vault_path: "DUMPS/s/DCIM/A.NEF".into(),
        };
        l.append(v, "c1", e.clone()).unwrap();
        let p = ledger_path(v, "c1");
        let mut text = fs::read_to_string(&p).unwrap();
        text.push_str("garbage line\nDCIM/B.NEF\t9\t9\t");
        fs::write(&p, text).unwrap();
        let l2 = Ledger::load(v, "c1").unwrap();
        assert_eq!(l2.entries.len(), 1);
        assert_eq!(l2.entries["DCIM/A.NEF"], e);
        assert_eq!(l2.ignored_lines, 2);
    }
}
