//! systemd notifications: READY=1 and the watchdog ping (WATCHDOG=1).
//! Does nothing when not started by systemd.

use std::os::unix::net::UnixDatagram;
use std::time::Duration;

pub fn notify(msg: &str) {
    let Ok(path) = std::env::var("NOTIFY_SOCKET") else {
        return;
    };
    let Ok(s) = UnixDatagram::unbound() else { return };
    if let Some(abs) = path.strip_prefix('@') {
        use std::os::linux::net::SocketAddrExt;
        if let Ok(a) = std::os::unix::net::SocketAddr::from_abstract_name(abs) {
            let _ = s.send_to_addr(msg.as_bytes(), &a);
        }
    } else {
        let _ = s.send_to(msg.as_bytes(), &path);
    }
}

/// Half the watchdog interval systemd asked for, if any.
pub fn watchdog_interval() -> Option<Duration> {
    let us: u64 = std::env::var("WATCHDOG_USEC").ok()?.parse().ok()?;
    Some(Duration::from_micros(us / 2))
}
