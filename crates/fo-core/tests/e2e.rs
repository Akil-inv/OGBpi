//! End to end with the real programs and real (loop) disks: fo-core + fo-ctl.
//! Needs root: `sudo FO_DISK_TESTS=1 cargo test --test e2e`.

use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Child, Command};
use std::time::{Duration, Instant};

use fo_core::disk::{self, MountMode};
use serde_json::Value;

fn enabled() -> bool {
    std::env::var("FO_DISK_TESTS").as_deref() == Ok("1")
}

fn sh(cmd: &str, args: &[&str]) -> String {
    let o = Command::new(cmd).args(args).output().unwrap();
    assert!(
        o.status.success(),
        "{cmd} {args:?}: {}",
        String::from_utf8_lossy(&o.stderr)
    );
    String::from_utf8_lossy(&o.stdout).trim().to_string()
}

struct Loop(PathBuf);
impl Loop {
    fn new(img: &Path, mb: u64) -> Loop {
        sh("truncate", &["-s", &format!("{mb}M"), img.to_str().unwrap()]);
        let dev = PathBuf::from(sh("losetup", &["-f", "--show", img.to_str().unwrap()]));
        let _ = disk::set_readonly(&dev, false);
        sh("mkfs.ext4", &["-q", "-F", dev.to_str().unwrap()]);
        Loop(dev)
    }
}
impl Drop for Loop {
    fn drop(&mut self) {
        let _ = disk::set_readonly(&self.0, false);
        let _ = Command::new("losetup").arg("-d").arg(&self.0).status();
    }
}

struct Daemon(Child);
impl Drop for Daemon {
    fn drop(&mut self) {
        let _ = self.0.kill();
    }
}

fn ctl(sock: &Path, args: &[&str], as_nobody: bool) -> (i32, Value) {
    let bin = env!("CARGO_BIN_EXE_fo-ctl");
    let mut c = if as_nobody {
        let mut c = Command::new("setpriv");
        c.args(["--reuid=65534", "--regid=65534", "--clear-groups", bin]);
        c
    } else {
        Command::new(bin)
    };
    let o = c.args(args).env("FO_SOCKET", sock).output().unwrap();
    let v = serde_json::from_slice(&o.stdout).unwrap_or(Value::Null);
    (o.status.code().unwrap_or(-1), v)
}

fn wait_for(sock: &Path, what: impl Fn(&Value) -> bool) -> Value {
    let t = Instant::now();
    loop {
        let (_, v) = ctl(sock, &["status"], false);
        if what(&v["result"]) {
            return v["result"].clone();
        }
        assert!(t.elapsed() < Duration::from_secs(20), "timed out; last status {v}");
        std::thread::sleep(Duration::from_millis(100));
    }
}

#[test]
fn core_and_ctl_back_up_a_card() {
    if !enabled() {
        eprintln!("FO_DISK_TESTS not set: skipped");
        return;
    }
    let tmp = tempfile::tempdir().unwrap();
    let t = tmp.path();
    fs::set_permissions(t, std::os::unix::fs::PermissionsExt::from_mode(0o755)).unwrap();
    let vault = Loop::new(&t.join("vault.img"), 2048);
    let card = Loop::new(&t.join("card.img"), 64);
    let m = t.join("prep");
    disk::mount(&card.0, &m, "ext4", MountMode::ReadWrite).unwrap();
    fs::create_dir_all(m.join("DCIM/100NCZ_8")).unwrap();
    for i in 0..6u8 {
        fs::write(m.join(format!("DCIM/100NCZ_8/DSC_{i:04}.NEF")), vec![i; 700_000]).unwrap();
    }
    disk::unmount(&m).unwrap();

    fs::create_dir_all(t.join("data")).unwrap();
    let radio = t.join("rfkill/rfkill0");
    fs::create_dir_all(&radio).unwrap();
    for (f, v) in [("name", "phy0"), ("type", "wlan"), ("soft", "0"), ("hard", "0")] {
        fs::write(radio.join(f), v).unwrap();
    }
    fs::write(t.join("data/ogbpi.toml"), "[settings]\nvault_reserve_gb = 1\n").unwrap();
    let run = t.join("run");
    let sock = run.join("core.sock");
    let _d = Daemon(
        Command::new(env!("CARGO_BIN_EXE_fo-core"))
            .args([
                "--data",
                t.join("data").to_str().unwrap(),
                "--run",
                run.to_str().unwrap(),
            ])
            .args(["--rfkill", t.join("rfkill").to_str().unwrap()])
            .args(["--screen-user", "nobody-not-screen", "--poweroff", "true"])
            .spawn()
            .unwrap(),
    );
    let t0 = Instant::now();
    while !sock.exists() {
        assert!(t0.elapsed() < Duration::from_secs(5));
        std::thread::sleep(Duration::from_millis(50));
    }

    // udev announces the vault disk; the core asks.
    let (code, _) = ctl(&sock, &["disk", "added", vault.0.to_str().unwrap()], false);
    assert_eq!(code, 0);
    let s = wait_for(&sock, |s| !s["questions"].as_array().unwrap().is_empty());
    let id = s["questions"][0]["id"].as_u64().unwrap().to_string();

    // A caller that is neither root nor the screen can read status but not answer or add disks.
    assert_eq!(ctl(&sock, &["status"], true).0, 0);
    assert_eq!(ctl(&sock, &["answer", &id, "vault", "--confirm"], true).0, 1);
    assert_eq!(ctl(&sock, &["disk", "added", "/dev/sda1"], true).0, 1);

    // Vault without the double-tap is refused, with it accepted.
    assert_eq!(ctl(&sock, &["answer", &id, "vault"], false).0, 1);
    assert_eq!(ctl(&sock, &["answer", &id, "vault", "--confirm"], false).0, 0);

    // The card: backed up with no question.
    ctl(&sock, &["disk", "added", card.0.to_str().unwrap()], false);
    let s = wait_for(&sock, |s| !s["last"].as_array().unwrap().is_empty());
    assert_eq!(s["last"][0]["verdict"], "Green", "{s}");
    assert_eq!(s["last"][0]["outcome"]["copied"], 6);
    assert!(disk::is_readonly(&card.0).unwrap(), "card stayed locked");

    // Every call was logged.
    let log = fs::read_to_string(t.join("data/fo-ctl.log")).unwrap();
    assert!(log.lines().count() >= 6);

    // Flight mode: not for other users; on and confirmed for root (and the screen).
    assert_eq!(ctl(&sock, &["flight", "on"], true).0, 1);
    let (code, v) = ctl(&sock, &["flight", "on"], false);
    assert_eq!((code, &v["result"]["confirmed"]), (0, &Value::Bool(true)), "{v}");
    assert_eq!(fs::read_to_string(radio.join("soft")).unwrap(), "1");

    // fo-health reports to the core; it lands in status and on the vault.
    let mut health = Daemon(
        Command::new(env!("CARGO_BIN_EXE_fo-health"))
            .args([
                "--data",
                t.join("data").to_str().unwrap(),
                "--run",
                run.to_str().unwrap(),
            ])
            .args(["--interval", "1"])
            .spawn()
            .unwrap(),
    );
    wait_for(&sock, |s| s["health"]["core"]["state"] == "OK");
    let _ = health.0.kill();
    let _ = health.0.wait();
    let vault_logs = run.join("mnt/vault/_logs");
    assert!(fs::read_to_string(vault_logs.join("health.html"))
        .unwrap()
        .contains("core"));

    // SIGTERM (systemd stopping fo-core): clean shutdown, vault unmounted.
    let pid = _d.0.id().to_string();
    sh("kill", &["-TERM", &pid]);
    let t1 = Instant::now();
    while sh("cat", &["/proc/mounts"]).contains(run.join("mnt/vault").to_str().unwrap()) {
        assert!(t1.elapsed() < Duration::from_secs(10), "vault still mounted");
        std::thread::sleep(Duration::from_millis(100));
    }
    // Card mount gone too.
    assert!(!sh("cat", &["/proc/mounts"]).contains(run.join("mnt").to_str().unwrap()));
}
