//! Card IDs, the vault marker and the boot-card registry.

use std::collections::BTreeMap;
use std::fs;
use std::io::{self, Read};
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};

use crate::disk::Probe;
use crate::fsutil;

/// Card ID = file-system type + volume serial + partition size in bytes.
///
/// Camera-agnostic: every format writes a new serial, so a formatted card is a
/// new card. The label is not part of the ID.
pub fn card_id(p: &Probe) -> String {
    let serial: String = p.uuid.chars().filter(|c| c.is_ascii_alphanumeric()).collect();
    format!("{}-{}-{}", safe(&p.fs_type), serial.to_ascii_uppercase(), p.size)
}

/// Short form for folder names: the serial.
pub fn short_card_id(p: &Probe) -> String {
    let s: String = p.uuid.chars().filter(|c| c.is_ascii_alphanumeric()).collect();
    s.to_ascii_uppercase().chars().take(12).collect()
}

/// Keep only safe characters for anything that becomes part of a path.
pub fn safe(s: &str) -> String {
    let t: String = s
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || c == '-' || c == '_' {
                c
            } else {
                '-'
            }
        })
        .collect();
    let t = t.trim_matches('-').to_string();
    if t.is_empty() {
        "card".into()
    } else {
        t.chars().take(32).collect()
    }
}

pub const MARKER: &str = ".ogbpi/vault.json";

/// The vault's own identity, written on the vault when it is enrolled.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct VaultMarker {
    pub version: u32,
    pub vault_id: String,
    pub fs_uuid: String,
    /// Unix seconds.
    pub enrolled_at: u64,
}

pub fn read_marker(vault_root: &Path) -> io::Result<Option<VaultMarker>> {
    match fs::read(vault_root.join(MARKER)) {
        Ok(b) => serde_json::from_slice(&b).map(Some).map_err(io::Error::other),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(e),
    }
}

/// Write the marker atomically. Called only after the user chose "Vault" with a double-tap.
pub fn enroll_vault(vault_root: &Path, fs_uuid: &str, now: u64) -> io::Result<VaultMarker> {
    let m = VaultMarker {
        version: 1,
        vault_id: random_id()?,
        fs_uuid: fs_uuid.to_string(),
        enrolled_at: now,
    };
    let mut data = serde_json::to_vec_pretty(&m).map_err(io::Error::other)?;
    data.push(b'\n');
    fsutil::atomic_write(&vault_root.join(MARKER), &data)?;
    Ok(m)
}

/// A known vault is the marker plus a matching file-system UUID. A reformatted
/// disk gets a new UUID, so a copied marker can never make it "the same vault".
pub fn marker_matches(m: &VaultMarker, p: &Probe) -> bool {
    !p.uuid.is_empty() && m.fs_uuid == p.uuid
}

fn random_id() -> io::Result<String> {
    let mut b = [0u8; 16];
    fs::File::open("/dev/urandom")?.read_exact(&mut b)?;
    Ok(b.iter().map(|x| format!("{x:02x}")).collect())
}

/// What the rig remembers about vaults and cards (boot card data partition).
#[derive(Debug, Default, Clone, Serialize, Deserialize)]
pub struct Registry {
    pub version: u32,
    pub vaults: BTreeMap<String, VaultRecord>,
    pub cards: BTreeMap<String, CardRecord>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct VaultRecord {
    pub fs_uuid: String,
    pub label: String,
    pub size: u64,
    pub first_seen: u64,
    pub last_seen: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct CardRecord {
    pub label: String,
    pub size: u64,
    pub first_seen: u64,
    pub last_backup: Option<u64>,
    /// Vault IDs that hold folders from this card.
    pub vaults: Vec<String>,
}

impl Registry {
    pub fn path(data_dir: &Path) -> PathBuf {
        data_dir.join("registry.json")
    }

    pub fn load(data_dir: &Path) -> io::Result<Registry> {
        match fs::read(Self::path(data_dir)) {
            Ok(b) => serde_json::from_slice(&b).map_err(io::Error::other),
            Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(Registry {
                version: 1,
                ..Default::default()
            }),
            Err(e) => Err(e),
        }
    }

    pub fn save(&self, data_dir: &Path) -> io::Result<()> {
        let mut data = serde_json::to_vec_pretty(self).map_err(io::Error::other)?;
        data.push(b'\n');
        fsutil::atomic_write(&Self::path(data_dir), &data)
    }

    pub fn note_vault(&mut self, m: &VaultMarker, p: &Probe, now: u64) {
        let r = self.vaults.entry(m.vault_id.clone()).or_insert(VaultRecord {
            fs_uuid: m.fs_uuid.clone(),
            label: p.label.clone(),
            size: p.size,
            first_seen: now,
            last_seen: now,
        });
        r.last_seen = now;
        r.label = p.label.clone();
    }

    pub fn note_card(&mut self, id: &str, p: &Probe, now: u64) {
        self.cards.entry(id.to_string()).or_insert(CardRecord {
            label: p.label.clone(),
            size: p.size,
            first_seen: now,
            last_backup: None,
            vaults: vec![],
        });
    }

    pub fn note_backup(&mut self, id: &str, vault_id: &str, now: u64) {
        if let Some(c) = self.cards.get_mut(id) {
            c.last_backup = Some(now);
            if !c.vaults.iter().any(|v| v == vault_id) {
                c.vaults.push(vault_id.to_string());
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn probe(fs: &str, uuid: &str, size: u64) -> Probe {
        Probe {
            dev: "/dev/sda1".into(),
            fs_type: fs.into(),
            uuid: uuid.into(),
            label: "NIKON Z 8".into(),
            size,
        }
    }

    #[test]
    fn card_id_is_type_serial_size_and_ignores_label() {
        let a = probe("exfat", "1a2b-3c4d", 64_021_856_256);
        let mut b = a.clone();
        b.label = "RENAMED".into();
        assert_eq!(card_id(&a), "exfat-1A2B3C4D-64021856256");
        assert_eq!(card_id(&a), card_id(&b));
        let formatted = probe("exfat", "9F00-1234", 64_021_856_256);
        assert_ne!(card_id(&a), card_id(&formatted));
    }

    #[test]
    fn safe_names() {
        assert_eq!(safe("NIKON Z 8"), "NIKON-Z-8");
        assert_eq!(safe("../../etc"), "etc");
        assert_eq!(safe(""), "card");
    }

    #[test]
    fn marker_round_trip_and_uuid_check() {
        let d = tempfile::tempdir().unwrap();
        let m = enroll_vault(d.path(), "ABCD-1234", 1).unwrap();
        assert_eq!(read_marker(d.path()).unwrap(), Some(m.clone()));
        assert!(marker_matches(&m, &probe("exfat", "ABCD-1234", 1)));
        assert!(
            !marker_matches(&m, &probe("exfat", "FFFF-0000", 1)),
            "reformatted disk is a new vault"
        );
    }

    #[test]
    fn registry_round_trip() {
        let d = tempfile::tempdir().unwrap();
        let mut r = Registry::load(d.path()).unwrap();
        let p = probe("exfat", "1A2B-3C4D", 64);
        r.note_card(&card_id(&p), &p, 5);
        r.note_backup(&card_id(&p), "v1", 6);
        r.save(d.path()).unwrap();
        let r2 = Registry::load(d.path()).unwrap();
        assert_eq!(r2.cards[&card_id(&p)].vaults, vec!["v1".to_string()]);
    }
}
