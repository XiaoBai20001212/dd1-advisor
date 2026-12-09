use crate::error::ModelError;
use serde::{de::DeserializeOwned, Serialize};
use std::fs::{self, File, OpenOptions};
use std::io::{ErrorKind, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::thread;
use std::time::Duration;

static TMP_COUNTER: AtomicU64 = AtomicU64::new(0);

/// Backoff delays (ms) for retrying `fs::rename` against transient Windows AV/reader locks.
const RENAME_BACKOFF_MS: [u64; 5] = [20, 40, 80, 120, 160];

/// Atomically serialize `value` as pretty JSON to `path` via a sibling temp file + rename.
pub fn atomic_write_json<T: Serialize>(path: &Path, value: &T) -> Result<(), ModelError> {
    let bytes = serde_json::to_vec_pretty(value).map_err(|source| ModelError::Json {
        path: path.to_path_buf(),
        source,
    })?;
    atomic_write_bytes(path, &bytes)
}

/// Atomically write raw bytes to `path` by writing to a unique temp file in the same directory
/// and renaming over the target (with transient Windows backoff retries). Cleans up temp on error.
pub fn atomic_write_bytes(path: &Path, bytes: &[u8]) -> Result<(), ModelError> {
    ensure_parent_dir(path)?;

    let parent = path.parent().unwrap_or_else(|| Path::new("."));
    let tmp_path = unique_sibling_tmp(path, parent)?;
    if let Err(source) = write_and_sync(&tmp_path, bytes) {
        let _ = fs::remove_file(&tmp_path);
        return Err(ModelError::Io {
            path: tmp_path,
            source,
        });
    }

    if let Err(source) = rename_with_retry(&tmp_path, path) {
        let _ = fs::remove_file(&tmp_path);
        return Err(ModelError::Io {
            path: path.to_path_buf(),
            source,
        });
    }
    Ok(())
}

/// Execute `f` while holding an exclusive cross-process OS advisory lock on `lock_path`.
///
/// Uses Rust std `File::lock()` (zero `unsafe`, zero extra dependencies). Automatically unlocks
/// via RAII guard even on error or unwind.
pub fn with_file_lock<T, E>(lock_path: &Path, f: impl FnOnce() -> Result<T, E>) -> Result<T, E>
where
    E: From<ModelError>,
{
    ensure_parent_dir(lock_path).map_err(E::from)?;
    let file = OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .open(lock_path)
        .map_err(|source| {
            E::from(ModelError::Io {
                path: lock_path.to_path_buf(),
                source,
            })
        })?;

    file.lock().map_err(|source| {
        E::from(ModelError::Io {
            path: lock_path.to_path_buf(),
            source,
        })
    })?;
    let _guard = FileLockGuard(&file);
    f()
}

/// Read and deserialize a JSON file into `T`.
pub fn read_json_file<T: DeserializeOwned>(path: &Path) -> Result<T, ModelError> {
    let bytes = fs::read(path).map_err(|source| ModelError::Io {
        path: path.to_path_buf(),
        source,
    })?;
    serde_json::from_slice(&bytes).map_err(|source| ModelError::Json {
        path: path.to_path_buf(),
        source,
    })
}

struct FileLockGuard<'a>(&'a File);

impl Drop for FileLockGuard<'_> {
    fn drop(&mut self) {
        let _ = self.0.unlock();
    }
}

fn ensure_parent_dir(path: &Path) -> Result<(), ModelError> {
    let parent = path.parent().unwrap_or_else(|| Path::new("."));
    if !parent.as_os_str().is_empty() {
        fs::create_dir_all(parent).map_err(|source| ModelError::Io {
            path: parent.to_path_buf(),
            source,
        })?;
    }
    Ok(())
}

fn unique_sibling_tmp(target: &Path, parent: &Path) -> Result<PathBuf, ModelError> {
    let file_name =
        target
            .file_name()
            .and_then(|n| n.to_str())
            .ok_or_else(|| ModelError::InvalidPath {
                path: target.to_path_buf(),
            })?;
    let pid = std::process::id();
    let seq = TMP_COUNTER.fetch_add(1, Ordering::Relaxed);
    Ok(parent.join(format!(".{file_name}.{pid}.{seq}.tmp")))
}

fn write_and_sync(tmp_path: &Path, bytes: &[u8]) -> std::io::Result<()> {
    let mut file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(tmp_path)?;
    file.write_all(bytes)?;
    file.sync_all()?;
    Ok(())
}

fn rename_with_retry(src: &Path, dst: &Path) -> std::io::Result<()> {
    for delay_ms in RENAME_BACKOFF_MS {
        match fs::rename(src, dst) {
            Ok(()) => return Ok(()),
            Err(err) if is_transient_rename_error(&err) => {
                thread::sleep(Duration::from_millis(delay_ms));
            }
            Err(err) => return Err(err),
        }
    }
    fs::rename(src, dst)
}

fn is_transient_rename_error(err: &std::io::Error) -> bool {
    if matches!(
        err.kind(),
        ErrorKind::PermissionDenied | ErrorKind::AlreadyExists
    ) {
        return true;
    }
    #[cfg(windows)]
    {
        // ERROR_ACCESS_DENIED (5), ERROR_SHARING_VIOLATION (32),
        // ERROR_LOCK_VIOLATION (33), ERROR_ALREADY_EXISTS (183).
        if matches!(err.raw_os_error(), Some(5 | 32 | 33 | 183)) {
            return true;
        }
    }
    false
}
