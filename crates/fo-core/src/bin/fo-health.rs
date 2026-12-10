//! fo-health: watches the rig's programs (root). Separate from fo-core, so the
//! watcher doesn't depend on what it watches. Started by systemd, with a watchdog.
//!
//!   fo-health [--data DIR] [--run DIR] [--interval SECONDS]
//!
//! Each pass: checks the core and every watched program, restarts what's stuck
//! (at most 3 times in 10 minutes), and reports to the core, which shows it in
//! status.json and writes `_logs/health.log` and `health.html` on the vault.
//! Also kept: `/run/ogbpi/health.json` and `<data>/health.log` (boot card).

use std::path::PathBuf;
use std::time::Duration;

use fo_core::core::now;
use fo_core::health::housekeep;
use fo_core::health::{default_watched, Health, Systemd};
use fo_core::metrics::{Collector, Sources};
use fo_core::server::{self, PROTOCOL};
use fo_core::{fallback, fsutil, sd};
use serde_json::json;

fn arg(args: &[String], k: &str) -> Option<String> {
    args.iter().position(|a| a == k).and_then(|i| args.get(i + 1).cloned())
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let data = PathBuf::from(arg(&args, "--data").unwrap_or("/var/lib/ogbpi".into()));
    let run = PathBuf::from(arg(&args, "--run").unwrap_or("/run/ogbpi".into()));
    let every = Duration::from_secs(arg(&args, "--interval").and_then(|s| s.parse().ok()).unwrap_or(15));
    let sock = run.join("core.sock");

    let mut h = Health::new(&run.join("hb"), default_watched());
    // Events already in <data>/health.log (pending ones are resent to the core until accepted).
    let mut logged = 0;
    let mut last_housekeeping = 0u64;
    // Monitoring layer (docs/MONITORING.md): samples every pass, summary every 5 min.
    let mut metrics = Collector::new(Sources::rig(), &data, now());
    sd::notify("READY=1");
    loop {
        metrics.tick(now());
        let status = server::request(&sock, &json!({"v": PROTOCOL, "cmd": "status"}))
            .ok()
            .filter(|r| r["ok"] == true)
            .map(|r| r["result"].clone());
        h.check(&Systemd, status.as_ref(), now());
        // Boot card housekeeping: at start and daily.
        if now().saturating_sub(last_housekeeping) > 24 * 3600 {
            let (state, reason) = housekeep(&data);
            h.set_bootcard(state, reason, now());
            metrics.rotate(now());
            last_housekeeping = now();
        }
        // The screen app is dead: draw the fallback screen (S16) so the verdict is never lost.
        let failed = h.screen_failed();
        if let Some(reason) = &failed {
            let frame = fallback::compose(status.as_ref(), reason);
            for fb in fallback::framebuffers() {
                let _ = fallback::show(&fb, &frame);
            }
        }

        for e in &h.pending[logged..] {
            let _ = fsutil::append_line_durable(&data.join("health.log"), e);
        }
        logged = h.pending.len();
        let mut report = h.report();
        report["findings"] = json!(metrics.findings(now()));
        let _ = fsutil::atomic_write(&run.join("health.json"), report.to_string().as_bytes());
        let sent = server::request(&sock, &json!({"v": PROTOCOL, "cmd": "health-report", "report": report}));
        if sent.map(|r| r["ok"] == true).unwrap_or(false) {
            h.pending.clear();
            logged = 0;
        } else if h.pending.len() > 2000 {
            // Core down for a long time: keep the newest (all are in <data>/health.log).
            let n = h.pending.len();
            h.pending.drain(..n - 2000);
            logged = h.pending.len();
        }
        sd::notify("WATCHDOG=1");
        std::thread::sleep(if failed.is_some() {
            Duration::from_secs(2)
        } else {
            every
        });
    }
}
