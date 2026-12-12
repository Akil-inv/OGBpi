//! The gate (L2): a local Unix socket where `fo-ctl` asks the core to act.
//!
//! One JSON request per line, one JSON reply per line. The caller's user ID
//! comes from the kernel (SO_PEERCRED), not from the request, and decides which
//! commands are allowed. There is no delete, move or format command.

use std::io::{self, BufRead, BufReader, Write};
use std::os::unix::fs::PermissionsExt;
use std::os::unix::io::AsRawFd;
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::{Path, PathBuf};
use std::sync::Arc;

use serde_json::{json, Value};

use crate::classify::Kind;
use crate::core::Core;
use crate::fsutil;

pub const PROTOCOL: u32 = 1;

/// Who may call what.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Caller {
    Root,
    /// The screen and other L3 programs (user `ogbpi-ui`).
    Screen,
    Other,
}

pub struct Gate {
    pub core: Arc<Core>,
    pub screen_uid: Option<u32>,
    /// Command that powers the Pi off (systemd then stops fo-core, which runs the
    /// clean shutdown sequence). Tests use a harmless command.
    pub poweroff: Vec<String>,
    pub log_dir: PathBuf,
}

impl Gate {
    pub fn caller_of(&self, uid: u32) -> Caller {
        if uid == 0 {
            Caller::Root
        } else if Some(uid) == self.screen_uid {
            Caller::Screen
        } else {
            Caller::Other
        }
    }

    /// Handle one request. Returns the reply.
    pub fn handle(&self, uid: u32, req: &Value) -> Value {
        let caller = self.caller_of(uid);
        let cmd = req["cmd"].as_str().unwrap_or("");
        // A person did something: restart the idle timer. (Status polls don't count.)
        if caller != Caller::Other
            && matches!(
                cmd,
                "answer" | "set-owner" | "flight" | "infield" | "activity" | "reverify" | "dismiss"
                    | "eject-vault"
            )
        {
            self.core.touch();
        }
        let r = if req["v"].as_u64() != Some(PROTOCOL as u64) {
            Err(format!("protocol version {PROTOCOL} needed"))
        } else if !allowed(caller, cmd) {
            Err(format!("{cmd:?} is not allowed for this caller"))
        } else {
            self.run(cmd, req)
        };
        let reply = match &r {
            Ok(v) => json!({"ok": true, "result": v}),
            Err(e) => json!({"ok": false, "error": e}),
        };
        let mut args = req.clone();
        if let Some(o) = args.as_object_mut() {
            o.remove("v");
        }
        let line = json!({"at": crate::core::now(), "uid": uid, "request": args, "ok": r.is_ok(), "error": r.err()});
        let _ = fsutil::append_line_durable(&self.log_dir.join("fo-ctl.log"), &line.to_string());
        reply
    }

    /// Start the power-off (systemd then stops fo-core: the clean sequence runs).
    pub fn power_off(&self) -> Result<(), String> {
        let (prog, args) = self.poweroff.split_first().ok_or("no poweroff command")?;
        std::process::Command::new(prog)
            .args(args)
            .spawn()
            .map(|_| ())
            .map_err(|e| e.to_string())
    }

    fn run(&self, cmd: &str, req: &Value) -> Result<Value, String> {
        let s = |k: &str| req[k].as_str().map(str::to_string).ok_or(format!("missing {k}"));
        match cmd {
            "status" => Ok(self.core.status()),
            "disk-added" => self.core.disk_added(Path::new(&s("dev")?)),
            "disk-removed" => {
                self.core.disk_removed(Path::new(&s("dev")?));
                Ok(json!({"ok": true}))
            }
            "answer" => {
                let id = req["id"].as_u64().ok_or("missing id")?;
                let choice = match s("choice")?.as_str() {
                    "camera" => Kind::CameraCard,
                    "vault" => Kind::Vault,
                    o => return Err(format!("unknown choice {o}")),
                };
                self.core.answer(id, choice, req["confirm"].as_bool().unwrap_or(false))
            }
            "set-owner" => self.core.set_owner(&s("session")?, &s("user")?),
            "flight" => match s("mode")?.as_str() {
                "on" => self.core.flight(true),
                "off" => self.core.flight(false),
                o => Err(format!("unknown flight mode {o}")),
            },
            "infield" => match s("mode")?.as_str() {
                "on" => self.core.infield(true),
                "off" => self.core.infield(false),
                o => Err(format!("unknown infield mode {o}")),
            },
            "flight-restore" => Ok(self.core.flight_restore()),
            "activity" => Ok(json!({"ok": true})),
            "reverify" => self.core.reverify(req["dev"].as_str().unwrap_or("")),
            "eject-vault" => self.core.eject_vault(),
            "review-note" => {
                let notes = req["notes"].as_array().ok_or("missing notes")?;
                self.core.review_note(&s("session")?, notes)
            }
            "dismiss" => self.core.dismiss(req["id"].as_u64().ok_or("missing id")?),
            "config-schema" => Ok(self.core.config_schema()),
            "config-apply" => self.core.config_apply(&s("text")?),
            "health-report" => self.core.health_report(&req["report"]),
            "shutdown" => {
                let force = req["force"].as_bool().unwrap_or(false);
                // Refuse here if a run is active and not forced; the sequence itself
                // runs when systemd stops fo-core (every shutdown route takes that path).
                let st = self.core.status();
                if !st["run"].is_null() && !force {
                    return Err("Backup running: stop it and shut down? (needs --force)".into());
                }
                if force {
                    self.core.stop_run();
                }
                self.power_off()?;
                Ok(json!({"ok": true}))
            }
            _ => Err(format!("unknown command {cmd:?}")),
        }
    }
}

/// The fixed list. Disk events only from root (udev); actions from the screen.
pub fn allowed(c: Caller, cmd: &str) -> bool {
    match cmd {
        "status" => true,
        "disk-added" | "disk-removed" => c == Caller::Root,
        "config-schema" => true,
        "answer" | "set-owner" | "shutdown" | "flight" | "infield" | "activity" | "reverify" | "dismiss"
        | "eject-vault" | "review-note" | "config-apply" => {
            matches!(c, Caller::Root | Caller::Screen)
        }
        // flight-restore (boot unit) and health-report (fo-health): root only.
        _ => c == Caller::Root,
    }
}

/// The user ID of the process at the other end of a Unix socket.
pub fn peer_uid(s: &UnixStream) -> io::Result<u32> {
    let mut cred: libc::ucred = unsafe { std::mem::zeroed() };
    let mut len = std::mem::size_of::<libc::ucred>() as libc::socklen_t;
    let r = unsafe {
        libc::getsockopt(
            s.as_raw_fd(),
            libc::SOL_SOCKET,
            libc::SO_PEERCRED,
            (&mut cred as *mut libc::ucred).cast(),
            &mut len,
        )
    };
    if r != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(cred.uid)
}

/// Create the socket (anyone local may connect; the gate decides what they may do).
pub fn bind(socket: &Path) -> io::Result<UnixListener> {
    let _ = std::fs::remove_file(socket);
    if let Some(d) = socket.parent() {
        std::fs::create_dir_all(d)?;
    }
    let l = UnixListener::bind(socket)?;
    std::fs::set_permissions(socket, std::fs::Permissions::from_mode(0o666))?;
    Ok(l)
}

/// Answer requests, one thread per connection.
pub fn serve(gate: Arc<Gate>, l: UnixListener) -> io::Result<()> {
    for conn in l.incoming() {
        let Ok(conn) = conn else { continue };
        let g = gate.clone();
        std::thread::spawn(move || {
            let _ = handle_conn(&g, conn);
        });
    }
    Ok(())
}

fn handle_conn(g: &Gate, conn: UnixStream) -> io::Result<()> {
    let uid = peer_uid(&conn)?;
    let mut w = conn.try_clone()?;
    let mut r = BufReader::new(conn).take(64 * 1024);
    let mut line = String::new();
    r.read_line(&mut line)?;
    let reply = match serde_json::from_str::<Value>(&line) {
        Ok(req) => g.handle(uid, &req),
        Err(e) => json!({"ok": false, "error": format!("bad request: {e}")}),
    };
    writeln!(w, "{reply}")?;
    Ok(())
}

use std::io::Read as _;

/// Client side, used by `fo-ctl`.
pub fn request(socket: &Path, req: &Value) -> io::Result<Value> {
    let mut s = UnixStream::connect(socket)?;
    // A hung core must not hang the caller (the screen, fo-health).
    s.set_read_timeout(Some(std::time::Duration::from_secs(10)))?;
    writeln!(s, "{req}")?;
    let mut line = String::new();
    BufReader::new(s).read_line(&mut line)?;
    serde_json::from_str(&line).map_err(io::Error::other)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn permissions() {
        assert!(allowed(Caller::Other, "status"));
        assert!(!allowed(Caller::Other, "answer"));
        assert!(!allowed(Caller::Screen, "disk-added"));
        assert!(allowed(Caller::Screen, "answer"));
        assert!(allowed(Caller::Root, "disk-added"));
        assert!(!allowed(Caller::Screen, "anything-new"));
        assert!(allowed(Caller::Screen, "flight"));
        assert!(!allowed(Caller::Screen, "flight-restore"));
        assert!(!allowed(Caller::Screen, "health-report"));
        assert!(!allowed(Caller::Other, "flight"));
    }
}
