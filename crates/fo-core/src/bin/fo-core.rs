//! fo-core: the core service (root). Started by systemd.
//!
//!   fo-core [--data DIR] [--run DIR] [--config FILE] [--screen-user NAME] [--poweroff CMD...]
//!
//! On SIGTERM (systemd stopping it, on every shutdown route) it runs the clean
//! shutdown sequence: stop the run, unmount the card, sync and unmount the vault.

use std::path::PathBuf;
use std::sync::Arc;

use fo_core::config::Config;
use fo_core::core::{Core, Paths, RealDisks};
use fo_core::disk;
use fo_core::server::{self, Gate};

fn arg(args: &[String], k: &str) -> Option<String> {
    args.iter().position(|a| a == k).and_then(|i| args.get(i + 1).cloned())
}

fn uid_of(name: &str) -> Option<u32> {
    let c = std::ffi::CString::new(name).ok()?;
    let p = unsafe { libc::getpwnam(c.as_ptr()) };
    (!p.is_null()).then(|| unsafe { (*p).pw_uid })
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let data = PathBuf::from(arg(&args, "--data").unwrap_or("/var/lib/ogbpi".into()));
    let run = PathBuf::from(arg(&args, "--run").unwrap_or("/run/ogbpi".into()));
    let config_file =
        PathBuf::from(arg(&args, "--config").unwrap_or_else(|| data.join("ogbpi.toml").to_string_lossy().into()));
    let screen_user = arg(&args, "--screen-user").unwrap_or("ogbpi".into());
    let poweroff: Vec<String> = match args.iter().position(|a| a == "--poweroff") {
        Some(i) => args[i + 1..].to_vec(),
        None => vec!["systemctl".into(), "poweroff".into()],
    };

    // Block SIGTERM/SIGINT in every thread; one thread waits for them.
    let mut set: libc::sigset_t = unsafe { std::mem::zeroed() };
    unsafe {
        libc::sigemptyset(&mut set);
        libc::sigaddset(&mut set, libc::SIGTERM);
        libc::sigaddset(&mut set, libc::SIGINT);
        libc::pthread_sigmask(libc::SIG_BLOCK, &set, std::ptr::null_mut());
    }

    let cfg = match Config::load(&config_file) {
        Ok(c) => c,
        Err(e) => {
            eprintln!("fo-core: setup file invalid ({e}); using defaults");
            Config::default()
        }
    };
    let paths = Paths {
        data_dir: data.clone(),
        mount_base: run.join("mnt"),
        status_file: run.join("status.json"),
    };
    let core = Core::new(Arc::new(RealDisks), paths, cfg);

    let c2 = core.clone();
    std::thread::spawn(move || {
        let mut sig: libc::c_int = 0;
        unsafe { libc::sigwait(&set, &mut sig) };
        eprintln!("fo-core: stopping (signal {sig}): clean shutdown sequence");
        match c2.shutdown(true) {
            Ok(v) => eprintln!("fo-core: {v}"),
            Err(e) => eprintln!("fo-core: shutdown: {e}"),
        }
        std::process::exit(0);
    });

    // Disks already plugged in at start-up.
    for dev in disk::present_usb_disks() {
        if let Err(e) = core.disk_added(&dev) {
            eprintln!("fo-core: {}: {e}", dev.display());
        }
    }

    let gate = Arc::new(Gate {
        core,
        screen_uid: uid_of(&screen_user),
        poweroff,
        log_dir: data,
    });
    let sock = run.join("core.sock");
    eprintln!("fo-core: listening on {}", sock.display());
    if let Err(e) = server::serve(gate, &sock) {
        eprintln!("fo-core: socket: {e}");
        std::process::exit(1);
    }
}
