//! OGBpi core (L1, runs as root). See docs/DECISIONS.md.
//!
//! - `engine`: the backup run (scan, plan, two-stage copy and proof, verdict).
//! - `disk`: probe, read-only lock, mount.
//! - `identity`: card IDs, vault marker, boot-card registry.
//! - `classify` / `question`: vault or camera card, and asking the user.

pub mod classify;
pub mod disk;
pub mod engine;
pub mod fsutil;
pub mod identity;
pub mod ledger;
pub mod question;
pub mod scan;
