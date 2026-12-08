//! Writes the fallback screen (S16) for a sample status to a PPM file, to look at.
//!   cargo run --example fallback_png -- out.ppm
fn main() {
    let st = serde_json::json!({"vault": {"usable": 352_000_000_000u64},
        "last": [{"label": "NIKON Z 8", "verdict": "Green",
        "outcome": {"files_on_card": 412, "copied": 412, "failed": [], "recon_left": 0}}]});
    let f = fo_core::fallback::compose(Some(&st), "no heartbeat for 40 s; restarted 3 times in 10 min");
    let out = std::env::args().nth(1).unwrap_or("fallback.ppm".into());
    std::fs::write(out, fo_core::fallback::to_ppm(&f)).unwrap();
}
