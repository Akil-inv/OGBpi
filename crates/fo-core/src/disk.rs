//! Block devices: probe, lock read-only, mount, unmount.
//!
//! The camera card is locked at block level (BLKROSET) and then mounted
//! read-only, so nothing can write to it even by mistake. Note: the read-only
//! flag can stay on a reader's device after the card is swapped, so a disk that
//! becomes the vault is explicitly unlocked before it is mounted read-write.

use std::ffi::CString;
use std::fs::{self, File};
use std::io;
use std::os::unix::ffi::{OsStrExt, OsStringExt};
use std::os::unix::io::AsRawFd;
use std::path::{Path, PathBuf};
use std::process::Command;

/// What the core knows about a disk before deciding anything.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Probe {
    pub dev: PathBuf,
    /// File-system type as reported by blkid, e.g. `exfat`, `vfat`, `ext4`.
    pub fs_type: String,
    /// Volume serial / file-system UUID (exFAT: `1A2B-3C4D`).
    pub uuid: String,
    /// Volume label: shown on screen only, never part of an ID.
    pub label: String,
    /// Size of the partition in bytes.
    pub size: u64,
}

/// Probe a partition with blkid (reads the disk, never writes).
pub fn probe(dev: &Path) -> io::Result<Probe> {
    let out = Command::new("blkid").args(["-p", "-o", "export"]).arg(dev).output()?;
    if !out.status.success() {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "no file system found"));
    }
    let text = String::from_utf8_lossy(&out.stdout);
    let get = |k: &str| {
        text.lines()
            .find_map(|l| l.strip_prefix(k).and_then(|v| v.strip_prefix('=')))
            .map(unescape)
            .unwrap_or_default()
    };
    let fs_type = get("TYPE");
    if fs_type.is_empty() {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "no file system found"));
    }
    Ok(Probe {
        dev: dev.to_path_buf(),
        fs_type,
        uuid: get("UUID"),
        label: get("LABEL"),
        size: size_bytes(dev)?,
    })
}

/// `blkid -o export` escapes spaces and other characters with a backslash
/// (`NIKON\ D750`): drop the backslashes.
fn unescape(v: &str) -> String {
    let mut out = String::with_capacity(v.len());
    let mut esc = false;
    for ch in v.chars() {
        if ch == '\\' && !esc {
            esc = true;
            continue;
        }
        esc = false;
        out.push(ch);
    }
    out
}

#[test]
fn blkid_labels_are_unescaped() {
    assert_eq!(unescape("NIKON\\ D750"), "NIKON D750");
    assert_eq!(unescape("a\\\\b"), "a\\b");
    assert_eq!(unescape("Z_8"), "Z_8");
}

/// Wait up to `wait` for a disk that just appeared to be readable. False when it
/// has no media (size 0: an empty reader slot) or is gone by then.
pub fn settle(dev: &Path, wait: std::time::Duration) -> bool {
    let end = std::time::Instant::now() + wait;
    loop {
        let size = size_bytes(dev).unwrap_or(0);
        let readable = || {
            Command::new("blkid")
                .arg("-p")
                .arg(dev)
                .output()
                .is_ok_and(|o| o.status.success())
        };
        if size > 0 && readable() {
            return true;
        }
        if std::time::Instant::now() >= end {
            // Still there with media: let the probe report what is wrong.
            return size > 0 && dev.exists();
        }
        std::thread::sleep(std::time::Duration::from_millis(250));
    }
}

/// Partition size in bytes from sysfs.
pub fn size_bytes(dev: &Path) -> io::Result<u64> {
    let real = fs::canonicalize(dev)?;
    let name = real.file_name().ok_or_else(|| io::Error::other("bad device"))?;
    let s = fs::read_to_string(Path::new("/sys/class/block").join(name).join("size"))?;
    Ok(s.trim().parse::<u64>().map_err(io::Error::other)? * 512)
}

const BLKROSET: libc::c_ulong = 0x125D;
const BLKROGET: libc::c_ulong = 0x125E;

/// Set or clear the kernel's read-only flag on a block device.
pub fn set_readonly(dev: &Path, ro: bool) -> io::Result<()> {
    let f = File::open(dev)?;
    let v: libc::c_int = ro as libc::c_int;
    if unsafe { libc::ioctl(f.as_raw_fd(), BLKROSET as _, &v) } != 0 {
        return Err(io::Error::last_os_error());
    }
    if is_readonly(dev)? != ro {
        return Err(io::Error::other("read-only flag did not change"));
    }
    Ok(())
}

pub fn is_readonly(dev: &Path) -> io::Result<bool> {
    let f = File::open(dev)?;
    let mut v: libc::c_int = 0;
    if unsafe { libc::ioctl(f.as_raw_fd(), BLKROGET as _, &mut v) } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(v != 0)
}

/// The whole disk a partition belongs to (`/dev/sda1` → `/dev/sda`), if any.
pub fn parent_disk(dev: &Path) -> Option<PathBuf> {
    let real = fs::canonicalize(dev).ok()?;
    let name = real.file_name()?.to_str()?.to_string();
    let link = fs::canonicalize(Path::new("/sys/class/block").join(&name)).ok()?;
    if !link.join("partition").exists() {
        return None;
    }
    let parent = link.parent()?.file_name()?.to_str()?.to_string();
    Some(PathBuf::from("/dev").join(parent))
}

/// Lock a camera card: the partition and its whole disk become read-only.
pub fn lock_card(dev: &Path) -> io::Result<()> {
    if let Some(disk) = parent_disk(dev) {
        set_readonly(&disk, true)?;
    }
    set_readonly(dev, true)
}

/// Clear a read-only flag left on a reader's device before it is used as the vault.
pub fn unlock_for_vault(dev: &Path) -> io::Result<()> {
    if let Some(disk) = parent_disk(dev) {
        set_readonly(&disk, false)?;
    }
    set_readonly(dev, false)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MountMode {
    /// Camera cards, and any disk being inspected before a decision.
    ReadOnly,
    /// The vault only.
    ReadWrite,
}

/// Mount a partition. Never executes anything from it.
pub fn mount(dev: &Path, at: &Path, fs_type: &str, mode: MountMode) -> io::Result<()> {
    fs::create_dir_all(at)?;
    let src = CString::new(dev.as_os_str().as_bytes())?;
    let dst = CString::new(at.as_os_str().as_bytes())?;
    let ty = CString::new(fs_type)?;
    let mut flags = libc::MS_NOSUID | libc::MS_NODEV | libc::MS_NOEXEC | libc::MS_NOATIME;
    if mode == MountMode::ReadOnly {
        flags |= libc::MS_RDONLY;
    }
    // FAT/exFAT have no owners: root owns, the screen's group (`ogbpi-ui`) may read.
    let data = match fs_type {
        "exfat" | "vfat" => {
            let gid = group_id("ogbpi-ui").unwrap_or(0);
            let extra = if fs_type == "vfat" { ",utf8" } else { "" };
            Some(CString::new(format!("uid=0,gid={gid},fmask=0027,dmask=0027{extra}"))?)
        }
        _ => None,
    };
    let dp = data.as_ref().map(|d| d.as_ptr().cast()).unwrap_or(std::ptr::null());
    let r = unsafe { libc::mount(src.as_ptr(), dst.as_ptr(), ty.as_ptr(), flags, dp) };
    if r != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

fn group_id(name: &str) -> Option<u32> {
    let c = CString::new(name).ok()?;
    let g = unsafe { libc::getgrnam(c.as_ptr()) };
    (!g.is_null()).then(|| unsafe { (*g).gr_gid })
}

/// Switch a mounted vault to read-only (used when unmounting hangs at shutdown,
/// or when the vault needs repair).
pub fn remount_readonly(at: &Path) -> io::Result<()> {
    let dst = CString::new(at.as_os_str().as_bytes())?;
    let flags = libc::MS_REMOUNT | libc::MS_RDONLY | libc::MS_NOSUID | libc::MS_NODEV | libc::MS_NOEXEC;
    let r = unsafe {
        libc::mount(
            std::ptr::null(),
            dst.as_ptr(),
            std::ptr::null(),
            flags,
            std::ptr::null(),
        )
    };
    if r != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

pub fn unmount(at: &Path) -> io::Result<()> {
    let dst = CString::new(at.as_os_str().as_bytes())?;
    if unsafe { libc::umount2(dst.as_ptr(), 0) } != 0 {
        let e = io::Error::last_os_error();
        if e.raw_os_error() == Some(libc::EINVAL) {
            return Ok(()); // not mounted
        }
        return Err(e);
    }
    Ok(())
}

/// Mounts from /proc/self/mountinfo: (device, mount point). Octal escapes undone.
fn mounts() -> Vec<(PathBuf, PathBuf)> {
    let unesc = |s: &str| {
        let b = s.as_bytes();
        let mut out = Vec::new();
        let mut i = 0;
        while i < b.len() {
            if b[i] == b'\\' && i + 3 < b.len() {
                if let Ok(n) = u8::from_str_radix(&s[i + 1..i + 4], 8) {
                    out.push(n);
                    i += 4;
                    continue;
                }
            }
            out.push(b[i]);
            i += 1;
        }
        PathBuf::from(std::ffi::OsString::from_vec(out))
    };
    let text = fs::read_to_string("/proc/self/mountinfo").unwrap_or_default();
    text.lines()
        .filter_map(|l| {
            let (left, right) = l.split_once(" - ")?;
            let at = left.split(' ').nth(4)?;
            let src = right.split(' ').nth(1)?;
            Some((unesc(src), unesc(at)))
        })
        .collect()
}

/// Where a device is mounted now, if anywhere.
pub fn mounted_at(dev: &Path) -> Option<PathBuf> {
    let real = fs::canonicalize(dev).ok()?;
    mounts()
        .into_iter()
        .find(|(src, _)| fs::canonicalize(src).ok().as_deref() == Some(real.as_path()))
        .map(|(_, at)| at)
}

/// At start-up: unmount anything a previous core left under `base` (it was killed
/// before its clean shutdown). Deepest first; a busy one is detached lazily.
pub fn release_stale(base: &Path) -> Vec<PathBuf> {
    let mut left: Vec<PathBuf> = mounts()
        .into_iter()
        .map(|(_, at)| at)
        .filter(|at| at.starts_with(base) && at != base)
        .collect();
    left.sort_by_key(|p| std::cmp::Reverse(p.components().count()));
    left.dedup();
    for at in &left {
        if unmount(at).is_err() {
            if let Ok(c) = CString::new(at.as_os_str().as_bytes()) {
                unsafe { libc::umount2(c.as_ptr(), libc::MNT_DETACH) };
            }
        }
    }
    left
}

/// Space used on a mounted file system, in bytes.
pub fn used_bytes(at: &Path) -> io::Result<u64> {
    let c = CString::new(at.as_os_str().as_bytes())?;
    let mut st: libc::statvfs = unsafe { std::mem::zeroed() };
    if unsafe { libc::statvfs(c.as_ptr(), &mut st) } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok((st.f_blocks - st.f_bfree) as u64 * st.f_frsize as u64)
}

/// Folders a file system or a computer creates by itself: not the owner's files.
const SYSTEM_DIRS: &[&str] = &[
    "System Volume Information",
    "$RECYCLE.BIN",
    "lost+found",
    ".Spotlight-V100",
    ".fseventsd",
    ".Trashes",
    ".TemporaryItems",
];

/// Total size of the files on a disk, ignoring system folders and Mac `._*` /
/// `.DS_Store` files. Free-space figures can't tell an empty disk: a fresh file
/// system already uses some space for itself. Stops counting after `max_entries`
/// entries (very large disks are clearly "not empty").
pub fn content_bytes(root: &Path, max_entries: usize) -> u64 {
    fn walk(p: &Path, top: bool, left: &mut usize) -> u64 {
        let Ok(rd) = fs::read_dir(p) else { return 0 };
        let mut sum = 0;
        for e in rd.flatten() {
            if *left == 0 {
                break;
            }
            *left -= 1;
            let name = e.file_name();
            let name = name.to_string_lossy();
            if (top && SYSTEM_DIRS.contains(&name.as_ref())) || name.starts_with("._") || name == ".DS_Store" {
                continue;
            }
            match e.file_type() {
                Ok(t) if t.is_dir() => sum += walk(&e.path(), false, left),
                Ok(t) if t.is_file() => sum += e.metadata().map(|m| m.len()).unwrap_or(0),
                _ => {}
            }
        }
        sum
    }
    let mut left = max_entries;
    walk(root, true, &mut left)
}

/// Total size of the files under `DCIM/` (camera files), if any.
pub fn camera_bytes(root: &Path) -> u64 {
    fn walk(p: &Path) -> u64 {
        let Ok(rd) = fs::read_dir(p) else { return 0 };
        rd.flatten()
            .map(|e| match e.file_type() {
                Ok(t) if t.is_dir() => walk(&e.path()),
                Ok(t) if t.is_file() => e.metadata().map(|m| m.len()).unwrap_or(0),
                _ => 0,
            })
            .sum()
    }
    let dcim = fs::read_dir(root)
        .ok()
        .and_then(|rd| rd.flatten().find(|e| e.file_name().eq_ignore_ascii_case("DCIM")));
    dcim.map(|e| walk(&e.path())).unwrap_or(0)
}

/// Disks present at start-up (USB `sd*`): partitions, or the whole disk if it
/// has none. The core then treats each as if udev had just announced it.
pub fn present_usb_disks() -> Vec<PathBuf> {
    let mut out = Vec::new();
    let Ok(rd) = fs::read_dir("/sys/block") else { return out };
    let mut disks: Vec<String> = rd
        .flatten()
        .map(|e| e.file_name().to_string_lossy().into_owned())
        .filter(|n| n.starts_with("sd"))
        .collect();
    disks.sort();
    for d in disks {
        let base = Path::new("/sys/block").join(&d);
        let mut parts: Vec<String> = fs::read_dir(&base)
            .map(|rd| {
                rd.flatten()
                    .map(|e| e.file_name().to_string_lossy().into_owned())
                    .filter(|n| n.starts_with(&d) && base.join(n).join("partition").exists())
                    .collect()
            })
            .unwrap_or_default();
        parts.sort();
        // An empty reader slot: no media, nothing to look at.
        let size = fs::read_to_string(base.join("size")).unwrap_or_default();
        if size.trim().parse::<u64>().unwrap_or(0) == 0 {
            continue;
        }
        if parts.is_empty() {
            out.push(PathBuf::from("/dev").join(&d));
        } else {
            out.extend(parts.into_iter().map(|p| PathBuf::from("/dev").join(p)));
        }
    }
    out
}

#[cfg(test)]
mod stale_tests {
    use super::*;

    /// Needs root and loop devices (skipped otherwise): a mount left under the base
    /// is found by device and released.
    #[test]
    fn leftover_mount_is_found_and_released() {
        let t = tempfile::tempdir().unwrap();
        let img = t.path().join("d.img");
        let ok = Command::new("truncate")
            .args(["-s", "16M"])
            .arg(&img)
            .status()
            .map(|s| s.success())
            .unwrap_or(false)
            && Command::new("mkfs.ext4")
                .args(["-q", "-F"])
                .arg(&img)
                .status()
                .map(|s| s.success())
                .unwrap_or(false);
        let dev = Command::new("losetup")
            .args(["-f", "--show"])
            .arg(&img)
            .output()
            .ok()
            .filter(|o| o.status.success());
        let (true, Some(dev)) = (ok, dev) else { return };
        let dev = PathBuf::from(String::from_utf8_lossy(&dev.stdout).trim());
        let base = t.path().join("mnt");
        let at = base.join("vault");
        if mount(&dev, &at, "ext4", MountMode::ReadWrite).is_ok() {
            assert_eq!(mounted_at(&dev).as_deref(), Some(at.as_path()));
            assert_eq!(release_stale(&base), vec![at.clone()]);
            assert_eq!(mounted_at(&dev), None);
        }
        let _ = Command::new("losetup").arg("-d").arg(&dev).status();
    }
}
