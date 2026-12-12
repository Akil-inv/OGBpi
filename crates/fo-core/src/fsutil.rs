//! Small file-system helpers with the durability rules the core relies on.
//!
//! Rule: the rig never deletes anything on the vault except its own unfinished
//! temp files (`.<name>.fo-part`). [`remove_part`] is the only removal function
//! in the core and refuses any other name.

use std::ffi::CString;
use std::fs::{self, File, OpenOptions};
use std::io::{self, Read, Write};
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::OpenOptionsExt;
use std::os::unix::io::AsRawFd;
use std::path::{Path, PathBuf};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

/// Suffix of the engine's temp files. The only files the rig may remove on the vault.
pub const PART_SUFFIX: &str = ".fo-part";

/// Temp-file path for a final path: `dir/.<name>.fo-part`.
pub fn part_path(final_path: &Path) -> PathBuf {
    let name = final_path
        .file_name()
        .map(|n| n.to_string_lossy().into_owned())
        .unwrap_or_default();
    final_path.with_file_name(format!(".{name}{PART_SUFFIX}"))
}

/// True if `path` is an engine temp file.
pub fn is_part(path: &Path) -> bool {
    path.file_name()
        .map(|n| {
            let n = n.to_string_lossy();
            n.starts_with('.') && n.ends_with(PART_SUFFIX) && n.len() > 1 + PART_SUFFIX.len()
        })
        .unwrap_or(false)
}

/// Remove an engine temp file. Refuses anything that is not a `.fo-part` file.
pub fn remove_part(path: &Path) -> io::Result<()> {
    if !is_part(path) {
        return Err(io::Error::new(
            io::ErrorKind::PermissionDenied,
            format!("refusing to remove non-temp file {}", path.display()),
        ));
    }
    match fs::remove_file(path) {
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(()),
        r => r,
    }
}

/// fsync a directory so a rename or new entry in it is durable.
pub fn fsync_dir(dir: &Path) -> io::Result<()> {
    File::open(dir)?.sync_all()
}

/// Create a directory tree and fsync each new level's parent.
pub fn create_dir_all_durable(dir: &Path) -> io::Result<()> {
    if dir.is_dir() {
        return Ok(());
    }
    if let Some(parent) = dir.parent() {
        create_dir_all_durable(parent)?;
    }
    match fs::create_dir(dir) {
        Err(e) if e.kind() == io::ErrorKind::AlreadyExists => {}
        r => r?,
    }
    if let Some(parent) = dir.parent() {
        fsync_dir(parent)?;
    }
    Ok(())
}

/// Write a whole file atomically: temp file, fsync, rename, fsync dir.
/// Used for small metadata files (SESSION.txt, recon.json, vault.json), never photos.
pub fn atomic_write(path: &Path, data: &[u8]) -> io::Result<()> {
    let dir = path
        .parent()
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "no parent"))?;
    create_dir_all_durable(dir)?;
    let tmp = part_path(path);
    {
        let mut f = OpenOptions::new().write(true).create(true).truncate(true).open(&tmp)?;
        f.write_all(data)?;
        f.sync_all()?;
    }
    fs::rename(&tmp, path)?;
    fsync_dir(dir)
}

/// Append one line to an append-only file and fsync it.
///
/// If the file ends with a torn line (power cut mid-write), a newline is written
/// first so the torn line stays on its own and is ignored by readers.
pub fn append_line_durable(path: &Path, line: &str) -> io::Result<()> {
    // One line, or several complete lines written (and fsynced) together: never an
    // empty line or a trailing newline.
    debug_assert!(!line.is_empty() && !line.ends_with('\n') && !line.contains("\n\n"));
    if let Some(dir) = path.parent() {
        create_dir_all_durable(dir)?;
    }
    let existed = path.exists();
    let mut f = OpenOptions::new().create(true).append(true).read(true).open(path)?;
    let len = f.metadata()?.len();
    let mut buf = String::with_capacity(line.len() + 2);
    if len > 0 && !ends_with_newline(&mut f, len)? {
        buf.push('\n');
    }
    buf.push_str(line);
    buf.push('\n');
    f.write_all(buf.as_bytes())?;
    f.sync_all()?;
    if !existed {
        if let Some(dir) = path.parent() {
            fsync_dir(dir)?;
        }
    }
    Ok(())
}

fn ends_with_newline(f: &mut File, len: u64) -> io::Result<bool> {
    let mut b = [0u8; 1];
    let n = unsafe { libc::pread(f.as_raw_fd(), b.as_mut_ptr().cast(), 1, (len - 1) as libc::off_t) };
    if n != 1 {
        return Err(io::Error::last_os_error());
    }
    Ok(b[0] == b'\n')
}

/// Bytes available to an unprivileged writer on the file system holding `path`.
pub fn free_bytes(path: &Path) -> io::Result<u64> {
    let c = CString::new(path.as_os_str().as_bytes())?;
    let mut st: libc::statvfs = unsafe { std::mem::zeroed() };
    if unsafe { libc::statvfs(c.as_ptr(), &mut st) } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(st.f_bavail as u64 * st.f_frsize as u64)
}

/// Modification time as nanoseconds since the Unix epoch.
pub fn mtime_ns(meta: &fs::Metadata) -> i128 {
    match meta.modified() {
        Ok(t) => match t.duration_since(UNIX_EPOCH) {
            Ok(d) => d.as_nanos() as i128,
            Err(e) => -(e.duration().as_nanos() as i128),
        },
        Err(_) => 0,
    }
}

/// Set the modification (and access) time of an open file.
pub fn set_mtime(f: &File, mtime_ns: i128) -> io::Result<()> {
    let t = SystemTime::UNIX_EPOCH + Duration::from_nanos(mtime_ns.max(0) as u64);
    f.set_modified(t)
}

/// Read a file back bypassing the page cache, so the bytes come from the disk.
///
/// Uses O_DIRECT where the file system supports it; otherwise drops the file's
/// cached pages (posix_fadvise DONTNEED) after an fsync and reads normally.
/// Returns which method was used, for the run log.
pub fn read_uncached(path: &Path, mut sink: impl FnMut(&[u8]) -> io::Result<()>) -> io::Result<ReadMethod> {
    const ALIGN: usize = 4096;
    const BUF: usize = 1 << 20;
    match OpenOptions::new().read(true).custom_flags(libc::O_DIRECT).open(path) {
        Ok(f) => {
            let layout = std::alloc::Layout::from_size_align(BUF, ALIGN).expect("layout");
            // SAFETY: layout is non-zero; freed below.
            let ptr = unsafe { std::alloc::alloc(layout) };
            if ptr.is_null() {
                return Err(io::Error::new(io::ErrorKind::OutOfMemory, "buffer"));
            }
            let res = (|| {
                let mut off: libc::off_t = 0;
                loop {
                    let n = unsafe { libc::pread(f.as_raw_fd(), ptr.cast(), BUF, off) };
                    if n < 0 {
                        return Err(io::Error::last_os_error());
                    }
                    if n == 0 {
                        return Ok(());
                    }
                    // SAFETY: n bytes were just written into ptr.
                    sink(unsafe { std::slice::from_raw_parts(ptr, n as usize) })?;
                    off += n as libc::off_t;
                }
            })();
            unsafe { std::alloc::dealloc(ptr, layout) };
            match res {
                Ok(()) => Ok(ReadMethod::Direct),
                // Some file systems accept the flag but reject the read.
                Err(e) if e.raw_os_error() == Some(libc::EINVAL) => read_dropped_cache(path, sink),
                Err(e) => Err(e),
            }
        }
        Err(e) if e.raw_os_error() == Some(libc::EINVAL) => read_dropped_cache(path, sink),
        Err(e) => Err(e),
    }
}

fn read_dropped_cache(path: &Path, mut sink: impl FnMut(&[u8]) -> io::Result<()>) -> io::Result<ReadMethod> {
    let mut f = File::open(path)?;
    f.sync_all()?;
    unsafe { libc::posix_fadvise(f.as_raw_fd(), 0, 0, libc::POSIX_FADV_DONTNEED) };
    let mut buf = vec![0u8; 1 << 20];
    loop {
        let n = f.read(&mut buf)?;
        if n == 0 {
            return Ok(ReadMethod::DroppedCache);
        }
        sink(&buf[..n])?;
    }
}

/// How a read-back avoided the page cache.
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize)]
pub enum ReadMethod {
    Direct,
    DroppedCache,
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn part_names() {
        let p = part_path(Path::new("/v/DUMPS/s/DCIM/DSC_1.NEF"));
        assert_eq!(p, Path::new("/v/DUMPS/s/DCIM/.DSC_1.NEF.fo-part"));
        assert!(is_part(&p));
        assert!(!is_part(Path::new("/v/DSC_1.NEF")));
        assert!(!is_part(Path::new("/v/.fo-part")));
    }

    #[test]
    fn remove_part_refuses_photos() {
        let d = tempfile::tempdir().unwrap();
        let photo = d.path().join("DSC_1.NEF");
        fs::write(&photo, b"x").unwrap();
        assert!(remove_part(&photo).is_err());
        assert!(photo.exists());
        let part = part_path(&photo);
        fs::write(&part, b"x").unwrap();
        remove_part(&part).unwrap();
        assert!(!part.exists());
    }

    #[test]
    fn torn_line_is_isolated() {
        let d = tempfile::tempdir().unwrap();
        let p = d.path().join("l.txt");
        fs::write(&p, b"good\ntorn-no-newline").unwrap();
        append_line_durable(&p, "next").unwrap();
        assert_eq!(fs::read_to_string(&p).unwrap(), "good\ntorn-no-newline\nnext\n");
    }

    #[test]
    fn uncached_read_matches() {
        let d = tempfile::tempdir().unwrap();
        let p = d.path().join("f");
        let data: Vec<u8> = (0..3_000_017u32).map(|i| (i * 7) as u8).collect();
        fs::write(&p, &data).unwrap();
        let mut got = Vec::new();
        read_uncached(&p, |b| {
            got.extend_from_slice(b);
            Ok(())
        })
        .unwrap();
        assert_eq!(got, data);
    }
}
