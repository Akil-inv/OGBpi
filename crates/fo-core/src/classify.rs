//! Vault or camera card? (docs/DECISIONS.md §7)
//!
//! The core decides only the clear cases. Anything else becomes a question for
//! the user; no answer never means a default.

use serde::Serialize;

/// Facts gathered about a newly attached disk (mounted read-only to look).
#[derive(Debug, Clone, Default)]
pub struct Facts {
    pub vault_active: bool,
    /// The disk carries a vault marker.
    pub has_marker: bool,
    /// The marker matches this disk's file-system UUID and the registry knows it.
    pub known_vault: bool,
    /// The card ID is in the registry.
    pub known_card: bool,
    pub size: u64,
    /// Bytes of files on the disk (not free-space figures).
    pub used: u64,
    /// Bytes of files under DCIM/.
    pub camera_bytes: u64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub enum Kind {
    Vault,
    CameraCard,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub enum Indicator {
    /// "512 GB or smaller: usually a camera card"
    SmallDisk,
    /// "Empty disk"
    Empty,
    /// "Disk has N bytes of files"
    HasFiles(u64),
    /// Info: more camera files than any card holds: probably copied files.
    ManyCameraFiles(u64),
    /// Amber warning: looks like a camera card; choosing Vault will write to it.
    LooksLikeCameraCard(u64),
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub enum Decision {
    /// Known vault: adopted automatically, no screen needed.
    AdoptVault,
    /// Back it up (now if a vault is active, otherwise wait: "Insert the vault").
    CameraCard,
    /// A second vault while one is active: never copied into the active one.
    IgnoreSecondVault,
    /// Ask the user, with a suggestion and an indicator.
    Ask { suggest: Kind, indicator: Indicator },
}

pub fn classify(f: &Facts, vault_min_size: u64) -> Decision {
    if f.vault_active {
        // Rule 1: with a vault active, every new disk is a camera card,
        // except a disk carrying a vault marker.
        return if f.has_marker {
            Decision::IgnoreSecondVault
        } else {
            Decision::CameraCard
        };
    }
    // Rule 2: no vault active.
    if f.known_vault {
        return Decision::AdoptVault;
    }
    if f.known_card && !f.has_marker {
        return Decision::CameraCard;
    }
    let (suggest, indicator) = if f.camera_bytes > 0 {
        if f.camera_bytes > vault_min_size {
            (Kind::Vault, Indicator::ManyCameraFiles(f.camera_bytes))
        } else {
            (Kind::CameraCard, Indicator::LooksLikeCameraCard(f.camera_bytes))
        }
    } else if f.size <= vault_min_size {
        (Kind::CameraCard, Indicator::SmallDisk)
    } else if f.used == 0 {
        (Kind::Vault, Indicator::Empty)
    } else {
        (Kind::Vault, Indicator::HasFiles(f.used))
    };
    Decision::Ask { suggest, indicator }
}

#[cfg(test)]
mod tests {
    use super::*;
    const GB: u64 = 1_000_000_000;
    const MIN: u64 = 512 * GB;

    fn f() -> Facts {
        Facts::default()
    }

    #[test]
    fn vault_active_means_card_without_question() {
        let x = Facts {
            vault_active: true,
            size: 2000 * GB,
            ..f()
        };
        assert_eq!(classify(&x, MIN), Decision::CameraCard);
    }

    #[test]
    fn second_vault_is_ignored() {
        let x = Facts {
            vault_active: true,
            has_marker: true,
            known_vault: true,
            ..f()
        };
        assert_eq!(classify(&x, MIN), Decision::IgnoreSecondVault);
    }

    #[test]
    fn known_vault_adopted_known_card_waits() {
        let v = Facts {
            known_vault: true,
            has_marker: true,
            ..f()
        };
        assert_eq!(classify(&v, MIN), Decision::AdoptVault);
        let c = Facts {
            known_card: true,
            size: 64 * GB,
            ..f()
        };
        assert_eq!(classify(&c, MIN), Decision::CameraCard);
    }

    #[test]
    fn marker_with_wrong_uuid_is_asked_not_adopted() {
        let x = Facts {
            has_marker: true,
            size: 1000 * GB,
            used: 300 * GB,
            ..f()
        };
        assert!(matches!(
            classify(&x, MIN),
            Decision::Ask {
                suggest: Kind::Vault,
                ..
            }
        ));
    }

    #[test]
    fn suggestion_table() {
        let ask = |x: Facts| classify(&x, MIN);
        assert_eq!(
            ask(Facts { size: 256 * GB, ..f() }),
            Decision::Ask {
                suggest: Kind::CameraCard,
                indicator: Indicator::SmallDisk
            }
        );
        assert_eq!(
            ask(Facts { size: 1000 * GB, ..f() }),
            Decision::Ask {
                suggest: Kind::Vault,
                indicator: Indicator::Empty
            }
        );
        assert_eq!(
            ask(Facts {
                size: 1000 * GB,
                used: 120 * GB,
                ..f()
            }),
            Decision::Ask {
                suggest: Kind::Vault,
                indicator: Indicator::HasFiles(120 * GB)
            }
        );
        assert_eq!(
            ask(Facts {
                size: 2000 * GB,
                used: 800 * GB,
                camera_bytes: 740 * GB,
                ..f()
            }),
            Decision::Ask {
                suggest: Kind::Vault,
                indicator: Indicator::ManyCameraFiles(740 * GB)
            }
        );
        assert_eq!(
            ask(Facts {
                size: 1000 * GB,
                used: 70 * GB,
                camera_bytes: 64 * GB,
                ..f()
            }),
            Decision::Ask {
                suggest: Kind::CameraCard,
                indicator: Indicator::LooksLikeCameraCard(64 * GB)
            }
        );
    }
}
