//! OGBpi core (L1, runs as root). See docs/DECISIONS.md.
//!
//! Milestone 1: the backup engine (scan, plan, two-stage copy and proof,
//! ledger, manifest, recon list, power-cut recovery).

pub mod engine;
pub mod fsutil;
pub mod ledger;
pub mod scan;
