//! Dual-file gamedata cache synchronization (`gamedata.json` + `gamedata_calc.json`)
//! and re-exports of save-integrity & history storage modules.

use anyhow::{Context, Result};
use dd1_gamedata::{
    calc_gamedata_matches, compute_game_dir_fingerprint, extract_and_save_gamedata, load_gamedata,
    write_calc_gamedata,
};
use dd1_model::{with_file_lock, GameData, SCHEMA_VERSION};
use std::path::{Path, PathBuf};

pub use crate::store_history::{
    ensure_week_history, load_history, maybe_migrate_legacy_history, snapshot_to_history_point,
    week_history_path,
};
pub use crate::store_integrity::{
    load_snapshot_resilient, load_snapshot_resilient_with_mode, load_snapshot_with_retry,
    load_snapshot_with_retry_mode, validate_core_save_files, validate_core_save_files_with_mode,
    SaveIntegrityError, CORE_SAVE_FILES, DEFAULT_SAVE_MAX_RETRIES, DEFAULT_SAVE_RETRY_DELAY,
    ESTABLISHED_REQUIRED_FILES,
};

/// Result of ensuring `data/gamedata.json` and `data/gamedata_calc.json` are up to date.
#[derive(Debug, Clone)]
pub struct GamedataLoadResult {
    pub gamedata: GameData,
    pub rebuilt: bool,
    pub calc_rebuilt: bool,
}

/// Derive the default sibling `gamedata_calc.json` path next to `gamedata.json`.
#[must_use]
pub fn gamedata_calc_sibling(gamedata_path: &Path) -> PathBuf {
    gamedata_path
        .parent()
        .unwrap_or_else(|| Path::new("."))
        .join("gamedata_calc.json")
}

/// Ensure both `gamedata.json` and its sibling `gamedata_calc.json` exist and match
/// `(SCHEMA_VERSION, game_fingerprint)`.
pub fn ensure_gamedata(
    game_dir: &Path,
    gamedata_path: &Path,
    force_rescan: bool,
) -> Result<GamedataLoadResult> {
    let calc_path = gamedata_calc_sibling(gamedata_path);
    ensure_gamedata_with_calc(game_dir, gamedata_path, &calc_path, force_rescan)
}

/// Load `gamedata.json` and verify `gamedata_calc.json` under `.gamedata.lock`.
///
/// - When both files match `(SCHEMA_VERSION, game_fingerprint)`, returns immediately from cache.
/// - When only `gamedata_calc.json` is missing or stale, exports it directly from the in-memory
///   `GameData` without rescanning the game installation directory.
/// - Otherwise rescans the game directory and atomically writes both files under `.gamedata.lock`.
pub fn ensure_gamedata_with_calc(
    game_dir: &Path,
    gamedata_path: &Path,
    calc_path: &Path,
    force_rescan: bool,
) -> Result<GamedataLoadResult> {
    let expected_fp = compute_game_dir_fingerprint(game_dir).with_context(|| {
        format!(
            "计算游戏目录指纹失败（请确认是否为有效《暗黑地牢 1》目录）：{}",
            game_dir.display()
        )
    })?;

    if !force_rescan && calc_gamedata_matches(calc_path, SCHEMA_VERSION, &expected_fp) {
        if let Some(cached) = try_load_matching_gamedata(gamedata_path, &expected_fp) {
            return Ok(GamedataLoadResult {
                gamedata: cached,
                rebuilt: false,
                calc_rebuilt: false,
            });
        }
    }

    let lock_path = sibling_lock_path(gamedata_path, ".gamedata.lock");
    with_file_lock(&lock_path, || -> Result<GamedataLoadResult> {
        if !force_rescan {
            let calc_ok = calc_gamedata_matches(calc_path, SCHEMA_VERSION, &expected_fp);
            if let Some(cached) = try_load_matching_gamedata(gamedata_path, &expected_fp) {
                if calc_ok {
                    return Ok(GamedataLoadResult {
                        gamedata: cached,
                        rebuilt: false,
                        calc_rebuilt: false,
                    });
                }
                tracing::info!(
                    "检测到计算精简真值库缺失或过期，直接从已缓存真值库导出 {}",
                    calc_path.display()
                );
                write_calc_gamedata(&cached, calc_path)
                    .with_context(|| format!("导出计算精简真值库失败：{}", calc_path.display()))?;
                return Ok(GamedataLoadResult {
                    gamedata: cached,
                    rebuilt: false,
                    calc_rebuilt: true,
                });
            }
            if gamedata_path.is_file() {
                tracing::info!(
                    "检测到游戏静态数据指纹变化或缓存无效，将重建双文件 {}",
                    gamedata_path.display()
                );
            }
        }

        let gamedata = extract_and_save_gamedata(game_dir, gamedata_path).with_context(|| {
            format!(
                "提取并写入游戏静态真值库失败：{} -> {}",
                game_dir.display(),
                gamedata_path.display()
            )
        })?;
        write_calc_gamedata(&gamedata, calc_path)
            .with_context(|| format!("提取后导出计算精简真值库失败：{}", calc_path.display()))?;
        Ok(GamedataLoadResult {
            gamedata,
            rebuilt: true,
            calc_rebuilt: true,
        })
    })
}

fn try_load_matching_gamedata(gamedata_path: &Path, expected_fp: &str) -> Option<GameData> {
    if !gamedata_path.is_file() {
        return None;
    }
    match load_gamedata(gamedata_path) {
        Ok(cached)
            if cached.schema_version == SCHEMA_VERSION
                && cached.game_fingerprint == expected_fp =>
        {
            Some(cached)
        }
        Ok(_) => None,
        Err(err) => {
            tracing::warn!("缓存真值库 {} 读取失败：{err}", gamedata_path.display());
            None
        }
    }
}

fn sibling_lock_path(target: &Path, lock_name: &str) -> PathBuf {
    target
        .parent()
        .unwrap_or_else(|| Path::new("."))
        .join(lock_name)
}
