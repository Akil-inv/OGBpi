//! Scan a mounted camera card: every file and folder, nothing filtered.

use std::fs;
use std::io;
use std::path::Path;

use crate::fsutil::mtime_ns;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CardFile {
    /// Path relative to the card root, `/`-separated.
    pub rel: String,
    pub size: u64,
    pub mtime_ns: i128,
}

#[derive(Debug)]
pub enum ScanError {
    /// A folder or entry could not be read: a full backup can't be guaranteed.
    Unreadable { path: String, error: io::Error },
    /// An entry that is not a plain file or folder (e.g. a link), or a name that is not valid text.
    Unsupported { path: String, what: &'static str },
}

impl std::fmt::Display for ScanError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            ScanError::Unreadable { path, error } => write!(f, "can't read {path}: {error}"),
            ScanError::Unsupported { path, what } => write!(f, "{path}: {what}"),
        }
    }
}

/// List every file on the card, sorted by path.
pub fn scan(root: &Path) -> Result<Vec<CardFile>, ScanError> {
    let mut out = Vec::new();
    walk(root, "", &mut out)?;
    out.sort_by(|a, b| a.rel.cmp(&b.rel));
    Ok(out)
}

fn walk(root: &Path, rel: &str, out: &mut Vec<CardFile>) -> Result<(), ScanError> {
    let dir = if rel.is_empty() {
        root.to_path_buf()
    } else {
        root.join(rel)
    };
    let shown = if rel.is_empty() {
        "/".to_string()
    } else {
        rel.to_string()
    };
    let rd = fs::read_dir(&dir).map_err(|error| ScanError::Unreadable {
        path: shown.clone(),
        error,
    })?;
    for ent in rd {
        let ent = ent.map_err(|error| ScanError::Unreadable {
            path: shown.clone(),
            error,
        })?;
        let name = ent.file_name();
        let name = name.to_str().ok_or(ScanError::Unsupported {
            path: shown.clone(),
            what: "file name is not valid text",
        })?;
        let child = if rel.is_empty() {
            name.to_string()
        } else {
            format!("{rel}/{name}")
        };
        let ft = ent.file_type().map_err(|error| ScanError::Unreadable {
            path: child.clone(),
            error,
        })?;
        if ft.is_dir() {
            walk(root, &child, out)?;
        } else if ft.is_file() {
            let m = ent.metadata().map_err(|error| ScanError::Unreadable {
                path: child.clone(),
                error,
            })?;
            out.push(CardFile {
                rel: child,
                size: m.len(),
                mtime_ns: mtime_ns(&m),
            });
        } else {
            return Err(ScanError::Unsupported {
                path: child,
                what: "not a plain file or folder",
            });
        }
    }
    Ok(())
}
