//! fo-core: the core service (root). Started by systemd.
//!
//!   fo-core [--data DIR] [--run DIR] [--config FILE] [--screen-user NAME] [--poweroff CMD...]
//!   fo-core --flight-restore [--data DIR]     apply the saved flight mode and exit (early boot unit)
//!
//! On SIGTERM (systemd stopping it, on every shutdown route) it runs the clean
//! shutdown sequence: stop the run, unmount the card, sync and unmount the vault.
//! It also powers the rig off after the idle limit (`idle_shutdown_min`).

use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;

use fo_core::config::Config;
use fo_core::core::{Core, Paths, RealDisks};
use fo_core::server::{self, Gate};
use fo_core::{disk, flight, sd};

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

    // Early boot, before networking: radios never flash on.
    if args.iter().any(|a| a == "--flight-restore") {
        let boots: Vec<&std::path::Path> = flight::BOOT_DIRS.iter().map(std::path::Path::new).collect();
        if flight::take_override(&data, &boots) {
            eprintln!("fo-core: flight-off file found on the boot partition: flight mode saved OFF");
        }
        let on = flight::saved(&data);
        let r = flight::apply(std::path::Path::new(flight::SYSFS), on);
        println!("{}", serde_json::to_string(&r).unwrap_or_default());
        std::process::exit(if r.confirmed { 0 } else { 1 });
    }

    let config_file =
        PathBuf::from(arg(&args, "--config").unwrap_or_else(|| data.join("ogbpi.toml").to_string_lossy().into()));
    let screen_user = arg(&args, "--screen-user").unwrap_or("ogbpi-ui".into());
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
    let mut paths = Paths::new(&data, &run);
    let mount_base = paths.mount_base.clone();
    paths.config_file = config_file.clone();
    if let Some(r) = arg(&args, "--rfkill") {
        paths.rfkill_dir = r.into();
    }
    let core = Core::new(Arc::new(RealDisks), paths, cfg);
    core.alive_start();
    core.flight_restore();

    let c2 = core.clone();
    std::thread::spawn(move || {
        let mut sig: libc::c_int = 0;
        unsafe { libc::sigwait(&set, &mut sig) };
        eprintln!("fo-core: stopping (signal {sig}): clean shutdown sequence");
        sd::notify("STOPPING=1");
        match c2.shutdown(true) {
            Ok(v) => eprintln!("fo-core: {v}"),
            Err(e) => eprintln!("fo-core: shutdown: {e}"),
        }
        std::process::exit(0);
    });

    // A core that was killed (watchdog, crash) left its disks mounted: release them
    // cleanly first, so they can be taken back (and a mounted vault is never locked).
    for at in disk::release_stale(&mount_base) {
        eprintln!("fo-core: released a mount left by the previous run: {}", at.display());
    }
    // Disks already plugged in at start-up.
    for dev in disk::present_usb_disks() {
        if let Err(e) = core.disk_added(&dev) {
            eprintln!("fo-core: {}: {e}", dev.display());
        }
    }

    let gate = Arc::new(Gate {
        core: core.clone(),
        screen_uid: uid_of(&screen_user),
        poweroff,
        log_dir: data,
    });

    // Power off hook for the overnight check when it is done.
    let g3 = gate.clone();
    *core.power_off.lock().unwrap() = Some(Box::new(move || {
        eprintln!("fo-core: overnight vault check done: powering off");
        let _ = g3.power_off();
    }));

    // System readings every 5 s; overnight check scheduling every minute.
    let c4 = core.clone();
    std::thread::spawn(move || {
        let mut n = 0u64;
        loop {
            c4.refresh_system();
            if n.is_multiple_of(12) {
                c4.vault_check_tick();
            }
            if n > 0 && n.is_multiple_of(180) {
                c4.metrics_to_vault(); // every 15 min: monitoring files to the vault
            }
            if n > 0 && n.is_multiple_of(60) {
                c4.alive_tick(false); // every 5 min: how long a battery lasted, after the fact
            }
            n += 1;
            std::thread::sleep(Duration::from_secs(5));
        }
    });

    // Idle shutdown: checked every 30 s.
    let g2 = gate.clone();
    std::thread::spawn(move || loop {
        std::thread::sleep(Duration::from_secs(30));
        if g2.core.idle_shutdown_due() {
            eprintln!("fo-core: idle limit reached: powering off");
            g2.core
                .log_event(serde_json::json!({"power_off": "idle limit reached"}));
            if let Err(e) = g2.power_off() {
                eprintln!("fo-core: power off: {e}");
            }
            g2.core.touch();
        }
    });

    // systemd watchdog: pinged only while the core's state can be read (not deadlocked).
    if let Some(every) = sd::watchdog_interval() {
        let c3 = core.clone();
        std::thread::spawn(move || loop {
            let _ = c3.status();
            sd::notify("WATCHDOG=1");
            std::thread::sleep(every);
        });
    }

    let sock = run.join("core.sock");
    let l = match server::bind(&sock) {
        Ok(l) => l,
        Err(e) => {
            eprintln!("fo-core: socket {}: {e}", sock.display());
            std::process::exit(1);
        }
    };
    eprintln!("fo-core: listening on {}", sock.display());
    sd::notify("READY=1");
    if let Err(e) = server::serve(gate, l) {
        eprintln!("fo-core: socket: {e}");
        std::process::exit(1);
    }
}
