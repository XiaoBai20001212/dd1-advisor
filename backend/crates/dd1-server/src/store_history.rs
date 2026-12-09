//! Weekly estate history persistence and safe single-slot legacy migration.

use anyhow::{Context, Result};
use dd1_model::{atomic_write_json, read_json_file, with_file_lock, HistoryPoint, SaveSnapshot};
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};

/// Build a compact `HistoryPoint` from a live `SaveSnapshot` using unified `is_living()` filtering.
#[must_use]
pub fn snapshot_to_history_point(snapshot: &SaveSnapshot) -> HistoryPoint {
    let mut living_count: u32 = 0;
    let mut stress_sum: f64 = 0.0;
    let mut deaths: u32 = 0;

    for hero in &snapshot.roster {
        if hero.status.eq_ignore_ascii_case("dead") {
            deaths = deaths.saturating_add(1);
        } else if hero.is_living() {
            living_count = living_count.saturating_add(1);
            stress_sum += f64::from(hero.stress);
        }
    }

    let avg_stress = if living_count > 0 {
        let mean = stress_sum / f64::from(living_count);
        ((mean * 10.0).round() / 10.0) as f32
    } else {
        0.0
    };

    let heirlooms = BTreeMap::from([
        ("bust".to_owned(), snapshot.wallet.bust),
        ("portrait".to_owned(), snapshot.wallet.portrait),
        ("deed".to_owned(), snapshot.wallet.deed),
        ("crest".to_owned(), snapshot.wallet.crest),
    ]);

    HistoryPoint {
        week: snapshot.week,
        gold: snapshot.wallet.gold,
        heirlooms,
        roster_count: living_count,
        avg_stress,
        deaths,
    }
}

/// Atomically write `<profile_history_dir>/week_<NNN>.json` under a cross-process file lock when
/// encountering a new week number. Returns `Ok(true)` if a new weekly snapshot file was created.
pub fn ensure_week_history(history_dir: &Path, snapshot: &SaveSnapshot) -> Result<bool> {
    let path = week_history_path(history_dir, snapshot.week);
    if path.is_file() {
        return Ok(false);
    }
    let lock_path = history_dir.join(".history.lock");
    with_file_lock(&lock_path, || -> Result<bool> {
        if path.is_file() {
            return Ok(false);
        }
        let point = snapshot_to_history_point(snapshot);
        atomic_write_json(&path, &point).with_context(|| {
            format!(
                "写入第 {} 周历史快照失败：{}",
                snapshot.week,
                path.display()
            )
        })?;
        Ok(true)
    })
}

/// Safely migrate legacy `data/history/week_*.json` into the default single-slot isolated history
/// directory (copy-only, never deleting legacy files, never migrating when multiple profiles exist).
pub fn maybe_migrate_legacy_history(
    data_dir: &Path,
    legacy_history_dir: &Path,
    target_history_dir: &Path,
    available_profiles_count: usize,
    profile_slot: Option<&str>,
) -> Result<usize> {
    if available_profiles_count > 1 || !legacy_history_dir.is_dir() {
        return Ok(0);
    }
    if profile_slot.is_some_and(|slot| slot != "profile_0") {
        return Ok(0);
    }
    if !load_history(target_history_dir)?.is_empty() {
        return Ok(0);
    }

    let profiles_root = data_dir.join("profiles");
    if has_other_populated_profile_history(&profiles_root, target_history_dir) {
        return Ok(0);
    }

    let legacy_points = load_history(legacy_history_dir)?;
    if legacy_points.is_empty() {
        return Ok(0);
    }

    let lock_path = target_history_dir.join(".history.lock");
    with_file_lock(&lock_path, || -> Result<usize> {
        let mut copied = 0usize;
        for point in &legacy_points {
            let dst = week_history_path(target_history_dir, point.week);
            if !dst.is_file() {
                atomic_write_json(&dst, point).with_context(|| {
                    format!("迁移历史快照到槽位隔离目录失败：{}", dst.display())
                })?;
                copied += 1;
            }
        }
        if copied > 0 {
            tracing::info!(
                copied,
                dst = %target_history_dir.display(),
                "已安全将默认单槽旧历史快照迁移至槽位隔离目录"
            );
        }
        Ok(copied)
    })
}

/// Load all persisted weekly history snapshots sorted ascending by week.
pub fn load_history(history_dir: &Path) -> Result<Vec<HistoryPoint>> {
    if !history_dir.is_dir() {
        return Ok(Vec::new());
    }
    let entries = fs::read_dir(history_dir)
        .with_context(|| format!("读取历史快照目录失败：{}", history_dir.display()))?;

    let mut points = Vec::new();
    for entry in entries.flatten() {
        let path = entry.path();
        if !is_week_history_file(&path) {
            continue;
        }
        match read_json_file::<HistoryPoint>(&path) {
            Ok(point) => points.push(point),
            Err(err) => {
                tracing::warn!("跳过损坏的历史快照 {}: {err}", path.display());
            }
        }
    }
    points.sort_by_key(|p| p.week);
    Ok(points)
}

#[must_use]
pub fn week_history_path(history_dir: &Path, week: u32) -> PathBuf {
    history_dir.join(format!("week_{week:03}.json"))
}

fn is_week_history_file(path: &Path) -> bool {
    path.is_file()
        && path
            .file_name()
            .and_then(|n| n.to_str())
            .is_some_and(|name| name.starts_with("week_") && name.ends_with(".json"))
}

fn has_other_populated_profile_history(profiles_root: &Path, target_history_dir: &Path) -> bool {
    let Ok(entries) = fs::read_dir(profiles_root) else {
        return false;
    };
    for entry in entries.flatten() {
        let hist = entry.path().join("history");
        if hist == target_history_dir || !hist.is_dir() {
            continue;
        }
        if let Ok(files) = fs::read_dir(&hist) {
            if files.flatten().any(|f| is_week_history_file(&f.path())) {
                return true;
            }
        }
    }
    false
}
