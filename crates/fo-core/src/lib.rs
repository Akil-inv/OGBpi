//! OGBpi core (L1, runs as root). See docs/DECISIONS.md.
//!
//! - `engine`: the backup run (scan, plan, two-stage copy and proof, verdict).
//! - `disk`: probe, read-only lock, mount.
//! - `identity`: card IDs, vault marker, boot-card registry.
//! - `classify` / `question`: vault or camera card, and asking the user.
//! - `config`: the setup file. `core`: the service state (vault, cards, queue, runs).
//! - `server`: the gate (`fo-ctl` socket). `flight`: radios. `health`: fo-health's checks.
//! - `metrics`: the monitoring layer (docs/MONITORING.md), run by fo-health.

pub mod classify;
pub mod config;
pub mod core;
pub mod disk;
pub mod engine;
pub mod fallback;
#[rustfmt::skip]
pub mod fallback_font;
pub mod flight;
pub mod fsutil;
pub mod health;
pub mod identity;
pub mod ledger;
pub mod metrics;
pub mod question;
pub mod reverify;
pub mod scan;
pub mod sd;
pub mod server;
pub mod sysinfo;
pub mod vaultcheck;
