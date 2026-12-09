//! Strictly read-only, anti-fragile save snapshot reader with DSON header validation & retries.

use anyhow::{bail, Result};
use dd1_dson::{parse_bytes, plaintext, DsonError, DsonHeader, DsonValue, SourceFormat};
pub use dd1_gamedata::CORE_SAVE_FILES;
use dd1_gamedata::{compute_save_fingerprint, load_save_snapshot, GamedataError};
use dd1_model::{GameData, SaveSnapshot};
use std::fs;
use std::path::{Path, PathBuf};
use std::thread;
use std::time::Duration;

/// Core files required on any non-initial (established) save to guard against transient unlink
/// during the game's atomic save replacement.
pub const ESTABLISHED_REQUIRED_FILES: &[&str] = &[
    "persist.game.json",
    "persist.campaign_log.json",
    "persist.estate.json",
    "persist.roster.json",
];

const TOWN_PHASE_MARKERS: &[&str] = &[
    "persist.town.json",
    "persist.quest.json",
    "persist.progression.json",
    "persist.town_event.json",
    "persist.campaign_log.json",
];

/// Default retry count for anti-fragile reading of partially written save files.
pub const DEFAULT_SAVE_MAX_RETRIES: usize = 3;

/// Default delay between retries when the game is mid-write on disk.
pub const DEFAULT_SAVE_RETRY_DELAY: Duration = Duration::from_millis(150);

/// Internal error enum allowing precise retry classification for torn save writes.
#[derive(Debug, thiserror::Error)]
pub enum SaveIntegrityError {
    #[error("缺少必需的核心存档文件：{path}")]
    MissingRequired { path: PathBuf },
    #[error("读取存档文件 IO 错误（{path}）：{source}")]
    Io {
        path: PathBuf,
        #[source]
        source: std::io::Error,
    },
    #[error("存档二进制 DSON 头校验失败（{path}）：{source}")]
    Dson {
        path: PathBuf,
        #[source]
        source: DsonError,
    },
    #[error("存档明文 JSON 不完整或损坏（{path}）：{source}")]
    PlaintextJson {
        path: PathBuf,
        #[source]
        source: serde_json::Error,
    },
    #[error("多文件存档读取期间内容发生变动（疑似正在写盘）")]
    ConcurrentWrite,
}

/// Strictly read-only, anti-fragile save snapshot reader with default 3x 150ms retry.
pub fn load_snapshot_resilient(
    save_dir: &Path,
    gamedata: &GameData,
) -> Result<(SaveSnapshot, String)> {
    load_snapshot_resilient_with_mode(save_dir, gamedata, false)
}

/// Strictly read-only, anti-fragile save snapshot reader with explicit `require_established` toggle.
pub fn load_snapshot_resilient_with_mode(
    save_dir: &Path,
    gamedata: &GameData,
    require_established: bool,
) -> Result<(SaveSnapshot, String)> {
    load_snapshot_with_retry_mode(
        save_dir,
        gamedata,
        DEFAULT_SAVE_MAX_RETRIES,
        DEFAULT_SAVE_RETRY_DELAY,
        require_established,
    )
}

/// Anti-fragile save snapshot reader validating DSON magic + integrity equations across all core
/// `persist.*.json` files, checking pre/post fingerprint consistency, and retrying torn writes.
pub fn load_snapshot_with_retry(
    save_dir: &Path,
    gamedata: &GameData,
    max_retries: usize,
    retry_delay: Duration,
) -> Result<(SaveSnapshot, String)> {
    load_snapshot_with_retry_mode(save_dir, gamedata, max_retries, retry_delay, false)
}

/// Same as `load_snapshot_with_retry`, with explicit `require_established` toggle.
pub fn load_snapshot_with_retry_mode(
    save_dir: &Path,
    gamedata: &GameData,
    max_retries: usize,
    retry_delay: Duration,
    require_established: bool,
) -> Result<(SaveSnapshot, String)> {
    if !save_dir.is_dir() {
        bail!("存档目录不存在：{}", save_dir.display());
    }

    let mut last_err: Option<anyhow::Error> = None;
    for attempt in 0..=max_retries {
        match try_read_consistent_snapshot(save_dir, gamedata, require_established) {
            Ok(result) => return Ok(result),
            Err(err) => {
                let retryable = is_retryable_save_error(&err);
                if retryable && attempt < max_retries {
                    tracing::warn!(
                        attempt = attempt + 1,
                        max_retries,
                        error = %err,
                        "检测到存档可能正在写盘或瞬时替换，等待 {}ms 后重试读取",
                        retry_delay.as_millis()
                    );
                    last_err = Some(err);
                    thread::sleep(retry_delay);
                    continue;
                }
                return Err(err.context(format!(
                    "读取存档快照失败（已尝试 {} 次）：{}",
                    attempt + 1,
                    save_dir.display()
                )));
            }
        }
    }

    Err(last_err.unwrap_or_else(|| anyhow::anyhow!("读取存档快照失败：{}", save_dir.display())))
}

/// Validate DSON magic + header size equations (or valid plaintext JSON) for all core save files.
pub fn validate_core_save_files(save_dir: &Path) -> Result<(), SaveIntegrityError> {
    validate_core_save_files_with_mode(save_dir, false)
}

/// Validate core save files; for non-initial (established) saves, missing `persist.campaign_log.json`,
/// `persist.estate.json`, or `persist.roster.json` is treated as retryable `MissingRequired`.
pub fn validate_core_save_files_with_mode(
    save_dir: &Path,
    require_established: bool,
) -> Result<(), SaveIntegrityError> {
    let game_path = save_dir.join("persist.game.json");
    if !game_path.is_file() {
        return Err(SaveIntegrityError::MissingRequired { path: game_path });
    }
    let game_bytes = read_file_bytes(&game_path)?;
    validate_save_buffer(&game_path, &game_bytes)?;

    let established = require_established || detect_established_save(save_dir, &game_bytes);
    for &file_name in CORE_SAVE_FILES {
        if file_name == "persist.game.json" {
            continue;
        }
        let path = save_dir.join(file_name);
        let required = established && ESTABLISHED_REQUIRED_FILES.contains(&file_name);
        if !path.is_file() {
            if required {
                return Err(SaveIntegrityError::MissingRequired { path });
            }
            continue;
        }
        let bytes = read_file_bytes(&path)?;
        validate_save_buffer(&path, &bytes)?;
    }
    Ok(())
}

fn try_read_consistent_snapshot(
    save_dir: &Path,
    gamedata: &GameData,
    require_established: bool,
) -> Result<(SaveSnapshot, String)> {
    validate_core_save_files_with_mode(save_dir, require_established)?;
    let fp_before = compute_save_fingerprint(save_dir)?;
    let snapshot = load_save_snapshot(save_dir, gamedata)?;
    let fp_after = compute_save_fingerprint(save_dir)?;
    if fp_before != fp_after {
        return Err(SaveIntegrityError::ConcurrentWrite.into());
    }
    Ok((snapshot, fp_after))
}

fn detect_established_save(save_dir: &Path, game_bytes: &[u8]) -> bool {
    if TOWN_PHASE_MARKERS
        .iter()
        .any(|name| save_dir.join(name).is_file())
    {
        return true;
    }
    let has_estate_or_roster = save_dir.join("persist.estate.json").is_file()
        || save_dir.join("persist.roster.json").is_file();
    if !has_estate_or_roster {
        return false;
    }
    if save_dir.join("persist.raid.json").is_file() || is_game_in_raid(game_bytes) {
        return false;
    }
    true
}

fn is_game_in_raid(game_bytes: &[u8]) -> bool {
    let Ok(doc) = parse_bytes(game_bytes) else {
        return false;
    };
    let root = if doc.format == SourceFormat::PlaintextJson {
        doc.root.get("data").unwrap_or(&doc.root)
    } else {
        &doc.root
    };
    root.get("inraid")
        .and_then(DsonValue::as_bool)
        .unwrap_or(false)
}

fn read_file_bytes(path: &Path) -> Result<Vec<u8>, SaveIntegrityError> {
    fs::read(path).map_err(|source| SaveIntegrityError::Io {
        path: path.to_path_buf(),
        source,
    })
}

fn validate_save_buffer(path: &Path, bytes: &[u8]) -> Result<(), SaveIntegrityError> {
    if bytes.is_empty() {
        return Err(SaveIntegrityError::Dson {
            path: path.to_path_buf(),
            source: DsonError::TruncatedHeader { actual: 0 },
        });
    }
    if plaintext::is_plaintext_json(bytes) {
        serde_json::from_slice::<serde_json::Value>(bytes).map_err(|source| {
            SaveIntegrityError::PlaintextJson {
                path: path.to_path_buf(),
                source,
            }
        })?;
        return Ok(());
    }
    DsonHeader::parse_and_validate(bytes).map_err(|source| SaveIntegrityError::Dson {
        path: path.to_path_buf(),
        source,
    })?;
    Ok(())
}

fn is_retryable_save_error(err: &anyhow::Error) -> bool {
    if err.downcast_ref::<SaveIntegrityError>().is_some() {
        return true;
    }
    matches!(
        err.downcast_ref::<GamedataError>(),
        Some(
            GamedataError::Io { .. }
                | GamedataError::Dson { .. }
                | GamedataError::InvalidSaveDir { .. }
        )
    )
}
