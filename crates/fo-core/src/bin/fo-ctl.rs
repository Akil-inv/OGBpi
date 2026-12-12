//! fo-ctl: the only way other programs ask the core to act.
//!
//!   fo-ctl status
//!   fo-ctl answer <question-id> camera|vault [--confirm]
//!   fo-ctl set-owner <session> <user>
//!   fo-ctl shutdown [--force]
//!   fo-ctl flight on|off                          radios off (on) / on (off), confirmed
//!   fo-ctl infield on|off                         field rules (on) / test bed while the mirror is on (off)
//!   fo-ctl flight restore                         apply the saved setting (root only)
//!   fo-ctl activity                               a touch on the screen: restart the idle timer
//!   fo-ctl reverify [<device>]                    re-verify the inserted card
//!   fo-ctl vault eject                            close the vault so it can be unplugged
//!   fo-ctl dismiss <alert-id>                     dismiss an amber alert
//!   fo-ctl config schema                          settings, allowed values, current values
//!   fo-ctl config apply <file>                    check and replace ogbpi.toml (old one kept)
//!   fo-ctl disk added|removed <device>          (udev, root only)
//!
//! Prints the core's JSON reply. Exit codes: 0 done, 1 refused, 2 usage,
//! 3 the core is not reachable.

use std::path::PathBuf;

use fo_core::server::{self, PROTOCOL};
use serde_json::{json, Value};

fn usage() -> ! {
    eprintln!(
        "usage: fo-ctl status | answer <id> camera|vault [--confirm] | set-owner <session> <user> \
         | shutdown [--force] | flight on|off|restore | infield on|off | activity | reverify [<device>] | vault eject | dismiss <id> \
         | config schema | config apply <file> | disk added|removed <device>"
    );
    std::process::exit(2)
}

fn main() {
    let a: Vec<String> = std::env::args().skip(1).collect();
    let flag = |f: &str| a.iter().any(|x| x == f);
    let pos: Vec<&str> = a.iter().filter(|x| !x.starts_with("--")).map(String::as_str).collect();
    let req: Value = match pos.as_slice() {
        ["status"] => json!({"cmd": "status"}),
        ["answer", id, choice] => {
            json!({"cmd": "answer", "id": id.parse::<u64>().unwrap_or_else(|_| usage()), "choice": choice, "confirm": flag("--confirm")})
        }
        ["set-owner", session, user] => json!({"cmd": "set-owner", "session": session, "user": user}),
        ["shutdown"] => json!({"cmd": "shutdown", "force": flag("--force")}),
        ["flight", "restore"] => json!({"cmd": "flight-restore"}),
        ["flight", mode @ ("on" | "off")] => json!({"cmd": "flight", "mode": mode}),
        ["infield", mode @ ("on" | "off")] => json!({"cmd": "infield", "mode": mode}),
        ["activity"] => json!({"cmd": "activity"}),
        ["reverify"] => json!({"cmd": "reverify"}),
        ["vault", "eject"] => json!({"cmd": "eject-vault"}),
        ["reverify", dev] => json!({"cmd": "reverify", "dev": dev}),
        ["dismiss", id] => json!({"cmd": "dismiss", "id": id.parse::<u64>().unwrap_or_else(|_| usage())}),
        ["config", "schema"] => json!({"cmd": "config-schema"}),
        ["config", "apply", file] => {
            let text = std::fs::read_to_string(file).unwrap_or_else(|e| {
                eprintln!("fo-ctl: {file}: {e}");
                std::process::exit(2)
            });
            json!({"cmd": "config-apply", "text": text})
        }
        ["disk", "added", dev] => json!({"cmd": "disk-added", "dev": dev}),
        ["disk", "removed", dev] => json!({"cmd": "disk-removed", "dev": dev}),
        _ => usage(),
    };
    let mut req = req;
    req["v"] = json!(PROTOCOL);
    let sock = PathBuf::from(std::env::var("FO_SOCKET").unwrap_or("/run/ogbpi/core.sock".into()));
    match server::request(&sock, &req) {
        Ok(reply) => {
            println!("{}", serde_json::to_string_pretty(&reply).unwrap_or_default());
            std::process::exit(if reply["ok"] == true { 0 } else { 1 });
        }
        Err(e) => {
            eprintln!("fo-ctl: the core is not reachable ({}): {e}", sock.display());
            std::process::exit(3);
        }
    }
}
