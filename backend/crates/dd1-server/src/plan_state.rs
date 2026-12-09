use crate::calc_bridge::PlanCalculator;
use crate::config::now_rfc3339;
use crate::plan_view::detect_plan_stale_reason;
use anyhow::{Context, Result};
use dd1_gamedata::compute_plan_seed;
use dd1_model::{
    atomic_write_json, read_json_file, with_file_lock, CalcRequest, CalcResponse, HistoryPoint,
    PlanState, RiskMode, SaveSnapshot, ScenarioConstraints, SCHEMA_VERSION,
};
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::SystemTime;

/// Lightweight file metadata stamp (`mtime` + byte size) used to detect cross-process updates to
/// `plan_state.json` between `dd1-cli` and `dd1-server` without re-parsing JSON on every read.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PlanFileStamp {
    pub modified: SystemTime,
    pub len: u64,
}

/// Why the plan state machine either reused the cached weekly plan or recalculated.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PlanSyncReason {
    CacheHit,
    Initial,
    NewWeek,
    ManualReplan,
    RiskModeChanged,
    ProfileChanged,
    GameDataChanged,
    RaidStateChanged,
    WhatIfCommit,
}

impl PlanSyncReason {
    #[must_use]
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::CacheHit => "cache_hit",
            Self::Initial => "initial",
            Self::NewWeek => "new_week",
            Self::ManualReplan => "manual_replan",
            Self::RiskModeChanged => "risk_mode_changed",
            Self::ProfileChanged => "profile_changed",
            Self::GameDataChanged => "gamedata_changed",
            Self::RaidStateChanged => "raid_state_changed",
            Self::WhatIfCommit => "whatif_commit",
        }
    }

    #[must_use]
    pub const fn label_zh(self) -> &'static str {
        match self {
            Self::CacheHit => "缓存命中（仅刷新打勾）",
            Self::Initial => "首次生成并锁定",
            Self::NewWeek => "进入新周自动规划",
            Self::ManualReplan => "手动重新规划",
            Self::RiskModeChanged => "切换风险偏好重算",
            Self::ProfileChanged => "存档槽位变更重算",
            Self::GameDataChanged => "游戏静态真值库更新重算",
            Self::RaidStateChanged => "从地牢返回城镇重算",
            Self::WhatIfCommit => "确认应用试算方案",
        }
    }
}

/// Inputs required to decide whether an existing `PlanState` can be reused safely.
#[derive(Debug, Clone, Copy)]
pub struct PlanValidationContext<'a> {
    pub week: u32,
    pub profile_key: &'a str,
    pub game_fingerprint: &'a str,
    pub in_raid: bool,
    pub requested_risk: Option<RiskMode>,
    pub force_replan: bool,
}

/// Output of one synchronization step in the eyes-vs-brain state machine.
#[derive(Debug, Clone)]
pub struct PlanSyncOutcome {
    pub state: PlanState,
    pub recalculated: bool,
    pub reason: PlanSyncReason,
    pub file_stamp: Option<PlanFileStamp>,
}

/// Parameters controlling a plan synchronization cycle.
pub struct PlanSyncParams<'a> {
    pub plan_state_path: &'a Path,
    pub gamedata_path: &'a Path,
    pub profile_key: &'a str,
    pub game_fingerprint: &'a str,
    pub snapshot: &'a SaveSnapshot,
    pub save_fingerprint: &'a str,
    pub history: &'a [HistoryPoint],
    pub default_risk_mode: RiskMode,
    pub requested_risk_mode: Option<RiskMode>,
    pub force_replan: bool,
}

/// Read file metadata stamp (`mtime` + length) of `plan_state.json` if it exists.
#[must_use]
pub fn read_plan_file_stamp(path: &Path) -> Option<PlanFileStamp> {
    let meta = fs::metadata(path).ok()?;
    let modified = meta.modified().ok()?;
    Some(PlanFileStamp {
        modified,
        len: meta.len(),
    })
}

/// Load an existing locked `PlanState` under cross-process lock if valid and schema-compatible.
#[must_use]
pub fn load_plan_state(path: &Path) -> Option<PlanState> {
    load_plan_state_with_stamp(path).map(|(state, _)| state)
}

/// Load `PlanState` together with its file stamp under cross-process file lock.
#[must_use]
pub fn load_plan_state_with_stamp(path: &Path) -> Option<(PlanState, Option<PlanFileStamp>)> {
    if !path.is_file() {
        return None;
    }
    let lock_path = plan_lock_path(path);
    with_file_lock(&lock_path, || -> Result<Option<(PlanState, Option<PlanFileStamp>)>> {
        Ok(read_plan_state_unlocked(path))
    })
    .ok()
    .flatten()
}

/// Atomically persist `PlanState` to `data/profiles/<profile_key>/plan_state.json` under file lock.
pub fn save_plan_state(path: &Path, state: &PlanState) -> Result<()> {
    let _ = write_committed_plan_state(path, state)?;
    Ok(())
}

/// Atomically persist `PlanState` under `.plan_state.lock` and return its freshly read file stamp.
pub fn write_committed_plan_state(
    path: &Path,
    state: &PlanState,
) -> Result<Option<PlanFileStamp>> {
    let lock_path = plan_lock_path(path);
    with_file_lock(&lock_path, || -> Result<Option<PlanFileStamp>> {
        atomic_write_json(path, state)
            .with_context(|| format!("保存锁定计划状态失败：{}", path.display()))?;
        Ok(read_plan_file_stamp(path))
    })
}

/// Pure decision predicate for the eyes-vs-brain separation state machine.
///
/// Returns `None` when the current week's locked plan MUST be reused without calling Python.
/// Validates `profile_key`, `game_fingerprint`, `week`, `planned_in_raid -> town` transition, and
/// `risk_mode` so switching profiles, rescanning gamedata, or returning from the Old Road tutorial
/// never serves a stale or cross-profile plan, while embarking from town (`false -> true`) keeps
/// the locked town plan intact and only auto-checks `EmbarkQuest`.
#[must_use]
pub fn decide_recalculation(
    existing: Option<&PlanState>,
    ctx: &PlanValidationContext<'_>,
) -> Option<PlanSyncReason> {
    if ctx.force_replan {
        return Some(PlanSyncReason::ManualReplan);
    }
    let Some(state) = existing else {
        return Some(PlanSyncReason::Initial);
    };
    if state.profile_key != ctx.profile_key {
        return Some(PlanSyncReason::ProfileChanged);
    }
    if state.game_fingerprint != ctx.game_fingerprint {
        return Some(PlanSyncReason::GameDataChanged);
    }
    if state.week != ctx.week {
        return Some(PlanSyncReason::NewWeek);
    }
    if state.planned_in_raid && !ctx.in_raid {
        return Some(PlanSyncReason::RaidStateChanged);
    }
    if ctx.requested_risk.is_some_and(|risk| risk != state.risk_mode) {
        return Some(PlanSyncReason::RiskModeChanged);
    }
    None
}

/// Synchronize the locked weekly plan against the latest read-only `SaveSnapshot`.
///
/// - Same week & valid profile/gamedata/raid/risk: NEVER invokes Python; refreshes `checklist`
///   purely via `ChecklistMatcher::matches` and persists atomically under cross-process lock if
///   state changed (re-checking disk mtime/content to prevent cross-process clobbering).
/// - Invalidated or manual replan: invokes Python outside the file lock, then atomically persists
///   the locked plan with full `profile_key` / `game_fingerprint` / `planned_in_raid` metadata.
pub fn sync_plan_state(
    params: &PlanSyncParams<'_>,
    calculator: &dyn PlanCalculator,
) -> Result<PlanSyncOutcome> {
    let ctx = PlanValidationContext {
        week: params.snapshot.week,
        profile_key: params.profile_key,
        game_fingerprint: params.game_fingerprint,
        in_raid: params.snapshot.in_raid,
        requested_risk: params.requested_risk_mode,
        force_replan: params.force_replan,
    };

    let loaded = load_plan_state_with_stamp(params.plan_state_path);
    let loaded_stamp = loaded.as_ref().and_then(|(_, st)| *st);
    let prior_risk = loaded
        .as_ref()
        .map(|(s, _)| s)
        .filter(|s| s.profile_key == params.profile_key)
        .map(|s| s.risk_mode);
    let recalc_reason = decide_recalculation(loaded.as_ref().map(|(s, _)| s), &ctx);
    if let (None, Some((state, _))) = (recalc_reason, loaded) {
        return finalize_cache_hit(params, &ctx, state, loaded_stamp);
    }
    let reason = recalc_reason.unwrap_or(PlanSyncReason::Initial);
    let effective_risk = params.requested_risk_mode.or(prior_risk).unwrap_or(params.default_risk_mode);
    let request = build_calc_request(
        params.gamedata_path,
        params.snapshot,
        params.save_fingerprint,
        params.history,
        effective_risk,
        None,
    );
    let plan = calculator.calculate(&request)?;
    let (state, file_stamp) = persist_new_plan_state(
        params.plan_state_path,
        params.profile_key,
        params.game_fingerprint,
        params.snapshot,
        params.save_fingerprint,
        effective_risk,
        None,
        plan,
    )?;
    Ok(PlanSyncOutcome { state, recalculated: true, reason, file_stamp })
}

/// Build a canonical `CalcRequest` from snapshot, history, risk mode, and optional constraints.
#[must_use]
pub(crate) fn build_calc_request(
    gamedata_path: &Path,
    snapshot: &SaveSnapshot,
    save_fingerprint: &str,
    history: &[HistoryPoint],
    risk_mode: RiskMode,
    constraints: Option<ScenarioConstraints>,
) -> CalcRequest {
    let prior_history = history.iter().filter(|h| h.week < snapshot.week).cloned().collect();
    let abs_gd = std::path::absolute(gamedata_path)
        .unwrap_or_else(|_| gamedata_path.to_path_buf())
        .to_string_lossy()
        .into_owned();
    CalcRequest {
        schema_version: SCHEMA_VERSION,
        seed: compute_plan_seed(snapshot.week, save_fingerprint),
        risk_mode,
        gamedata_path: abs_gd,
        snapshot: snapshot.clone(),
        history: prior_history,
        constraints,
    }
}

/// Construct, refresh, and atomically persist a freshly calculated `PlanState`.
#[allow(clippy::too_many_arguments)]
pub(crate) fn persist_new_plan_state(
    plan_state_path: &Path,
    profile_key: &str,
    game_fingerprint: &str,
    snapshot: &SaveSnapshot,
    save_fingerprint: &str,
    risk_mode: RiskMode,
    active_constraints: Option<ScenarioConstraints>,
    plan: CalcResponse,
) -> Result<(PlanState, Option<PlanFileStamp>)> {
    let now = now_rfc3339();
    let mut state = PlanState {
        schema_version: SCHEMA_VERSION,
        week: snapshot.week,
        risk_mode,
        locked_at: now.clone(),
        last_synced_at: now,
        save_fingerprint: save_fingerprint.to_owned(),
        profile_key: profile_key.to_owned(),
        game_fingerprint: game_fingerprint.to_owned(),
        planned_in_raid: snapshot.in_raid,
        active_constraints,
        plan_stale_reason: None,
        plan,
        manual_overrides: BTreeMap::new(),
    };
    state.refresh_checklist(snapshot);
    state.plan_stale_reason = detect_plan_stale_reason(&state.plan, snapshot);
    let stamp = write_committed_plan_state(plan_state_path, &state)?;
    Ok((state, stamp))
}

fn finalize_cache_hit(
    params: &PlanSyncParams<'_>,
    ctx: &PlanValidationContext<'_>,
    mut state: PlanState,
    initial_stamp: Option<PlanFileStamp>,
) -> Result<PlanSyncOutcome> {
    let prev_checklist = state.plan.checklist.clone();
    let prev_fp = state.save_fingerprint.clone();
    state.refresh_checklist(params.snapshot);
    state.save_fingerprint = params.save_fingerprint.to_owned();

    if state.plan.checklist == prev_checklist && state.save_fingerprint == prev_fp {
        return Ok(PlanSyncOutcome {
            state,
            recalculated: false,
            reason: PlanSyncReason::CacheHit,
            file_stamp: initial_stamp,
        });
    }

    let lock_path = plan_lock_path(params.plan_state_path);
    let (final_state, final_stamp) =
        with_file_lock(&lock_path, || -> Result<(PlanState, Option<PlanFileStamp>)> {
            let mut latest = match read_plan_state_unlocked(params.plan_state_path) {
                Some((disk_state, disk_stamp))
                    if disk_stamp != initial_stamp
                        && decide_recalculation(Some(&disk_state), ctx).is_none() =>
                {
                    disk_state
                }
                _ => state,
            };
            latest.refresh_checklist(params.snapshot);
            latest.save_fingerprint = params.save_fingerprint.to_owned();
            latest.last_synced_at = now_rfc3339();
            atomic_write_json(params.plan_state_path, &latest).with_context(|| {
                format!("保存锁定计划状态失败：{}", params.plan_state_path.display())
            })?;
            Ok((latest, read_plan_file_stamp(params.plan_state_path)))
        })?;
    Ok(PlanSyncOutcome {
        state: final_state,
        recalculated: false,
        reason: PlanSyncReason::CacheHit,
        file_stamp: final_stamp,
    })
}

fn read_plan_state_unlocked(path: &Path) -> Option<(PlanState, Option<PlanFileStamp>)> {
    if !path.is_file() {
        return None;
    }
    let stamp = read_plan_file_stamp(path);
    match read_json_file::<PlanState>(path) {
        Ok(state) if state.schema_version == SCHEMA_VERSION => Some((state, stamp)),
        Ok(state) => {
            tracing::warn!(
                "忽略旧版本计划状态文件 {}（schema_version={}，期望 {}），将自动重算并原子覆写",
                path.display(),
                state.schema_version,
                SCHEMA_VERSION
            );
            None
        }
        Err(err) => {
            tracing::warn!(
                "读取计划状态文件 {} 失败（可能为旧版契约或已损坏），将自动重算并原子覆写：{err}",
                path.display()
            );
            None
        }
    }
}

fn plan_lock_path(plan_state_path: &Path) -> PathBuf {
    plan_state_path
        .parent()
        .unwrap_or_else(|| Path::new("."))
        .join(".plan_state.lock")
}
