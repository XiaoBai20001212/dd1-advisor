use crate::display_labels::{build_hero_view_meta, HeroViewMeta};
use crate::plan_view::detect_plan_stale_reason;
use crate::runtime::AdvisorBundle;
use crate::simulate_delta::SimulationDelta;
use crate::state::AppState;
use dd1_model::{
    CalcResponse, RiskMode, SaveSnapshot, ScenarioConstraints, Wallet, WarningItem, SCHEMA_VERSION,
};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

/// `GET /api/status` response payload.
#[derive(Debug, Clone, Serialize)]
pub struct StatusResponse {
    pub schema_version: u32,
    pub ready: bool,
    pub init_error: Option<String>,
    pub game_dir: Option<String>,
    pub save_dir: Option<String>,
    pub data_dir: String,
    pub profile_slot: Option<String>,
    pub profile_key: String,
    pub available_profiles: Vec<String>,
    pub port: u16,
    pub risk_mode: RiskMode,
    pub estate_name: String,
    pub game_mode: String,
    pub week: u32,
    pub in_raid: bool,
    pub installed_dlcs: Vec<String>,
    pub enabled_dlcs: Vec<String>,
    pub game_fingerprint: String,
    pub save_fingerprint: String,
    pub plan_id: String,
    pub locked_at: String,
    pub last_synced_at: String,
    pub unknown_fields_count: usize,
    pub warnings_count: usize,
    /// Live calculation worker mode (`"daemon"` | `"oneshot_fallback"`).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub calc_worker_mode: Option<String>,
}

/// Compact snapshot summary nested inside `GET /api/plan`.
#[derive(Debug, Clone, Serialize)]
pub struct SnapshotSummary {
    pub estate_name: String,
    pub game_mode: String,
    pub week: u32,
    pub in_raid: bool,
    pub total_quests_finished: u32,
    pub wallet: Wallet,
    pub roster_count: usize,
    pub avg_stress: f32,
    pub unlocked_buildings: Vec<String>,
    pub checklist_completed: usize,
    pub checklist_total: usize,
}

/// `GET /api/plan` and `POST /api/replan` response payload (v2 contract).
#[derive(Debug, Clone, Serialize)]
pub struct PlanApiResponse {
    pub schema_version: u32,
    pub week: u32,
    pub risk_mode: RiskMode,
    pub locked_at: String,
    pub last_synced_at: String,
    pub save_fingerprint: String,
    pub recalculated: bool,
    pub sync_reason: String,
    pub plan: CalcResponse,
    pub snapshot: SaveSnapshot,
    pub snapshot_summary: SnapshotSummary,
    pub warnings: Vec<WarningItem>,
    pub hero_meta: BTreeMap<u32, HeroViewMeta>,
    pub active_constraints: Option<ScenarioConstraints>,
    #[serde(default)]
    pub plan_stale_reason: Option<String>,
}

/// Optional JSON body for `POST /api/replan`.
#[derive(Debug, Clone, Default, Deserialize)]
pub struct ReplanRequest {
    #[serde(default)]
    pub risk_mode: Option<RiskMode>,
}

/// `POST /api/rescan` response payload.
#[derive(Debug, Clone, Serialize)]
pub struct RescanApiResponse {
    pub schema_version: u32,
    pub game_fingerprint: String,
    pub extracted_at: String,
    pub installed_dlcs: Vec<String>,
    pub heroes_count: usize,
    pub monsters_count: usize,
    pub trinkets_count: usize,
    pub curios_count: usize,
    pub status: StatusResponse,
}

/// `GET /api/brief` response payload (100% same source as `dd1-cli brief`).
#[derive(Debug, Clone, Serialize)]
pub struct BriefApiResponse {
    pub schema_version: u32,
    pub week: u32,
    pub plan_id: String,
    pub char_count: usize,
    pub markdown: String,
}

/// Request body for `POST /api/simulate`.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct SimulateRequest {
    #[serde(default)]
    pub risk_mode: Option<RiskMode>,
    #[serde(default)]
    pub constraints: ScenarioConstraints,
}

/// Per-item live completion status for a simulated plan's checklist.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct ChecklistStatus {
    pub id: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub action_id: Option<String>,
    pub completed: bool,
}

/// Response body for `POST /api/simulate` (zero disk writes, never mutates locked plan).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SimulateResponse {
    pub schema_version: u32,
    pub base_plan_id: String,
    pub elapsed_ms: u64,
    pub risk_mode: RiskMode,
    pub constraints: ScenarioConstraints,
    pub simulated_plan: CalcResponse,
    pub checklist_status: Vec<ChecklistStatus>,
    pub hero_meta: BTreeMap<u32, HeroViewMeta>,
    pub delta: SimulationDelta,
}

/// Authoritative commit request body for `POST /api/plan/commit` (never accepts client plans).
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct CommitPlanRequest {
    pub expected_save_fingerprint: String,
    #[serde(default)]
    pub risk_mode: Option<RiskMode>,
    #[serde(default)]
    pub constraints: ScenarioConstraints,
}

/// Compact summary of one risk style's top route and town decisions (`GET /api/plan/style-diff`).
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct StyleSummary {
    pub risk_mode: RiskMode,
    pub label_zh: String,
    pub top_quest_title_zh: Option<String>,
    pub planned_spend: i64,
    pub town_action_ids: Vec<String>,
    pub town_action_titles_zh: Vec<String>,
    pub differs_from_current: bool,
}

/// Response body for `GET /api/plan/style-diff`.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct StyleDiffResponse {
    pub schema_version: u32,
    pub base_plan_id: String,
    pub save_fingerprint: String,
    pub has_divergence: bool,
    pub summary_zh: Option<String>,
    pub styles: Vec<StyleSummary>,
}

/// Structured error returned by read-only simulation & style-diff endpoints.
#[derive(Debug, thiserror::Error)]
pub enum SimulateError {
    #[error("{0}")]
    InvalidConstraints(String),
    #[error("已有更新的试算请求，本次旧试算已取消")]
    Superseded,
    #[error("{0}")]
    NotReady(String),
    #[error("试算执行失败：{0:#}")]
    Internal(#[source] anyhow::Error),
}

/// Structured error returned by authoritative `POST /api/plan/commit`.
#[derive(Debug, thiserror::Error)]
pub enum CommitPlanError {
    #[error("{0}")]
    Conflict(String),
    #[error("{0}")]
    InvalidConstraints(String),
    #[error("{0}")]
    NotReady(String),
    #[error("锁定试算方案失败：{0:#}")]
    Internal(#[source] anyhow::Error),
}

pub(crate) fn build_pending_status_response(
    state: &AppState,
    init_error: Option<String>,
) -> StatusResponse {
    let cfg = state.runtime().config();
    StatusResponse {
        schema_version: SCHEMA_VERSION,
        ready: false,
        init_error,
        game_dir: cfg.game_dir.as_ref().map(|p| p.display().to_string()),
        save_dir: cfg.save_dir.as_ref().map(|p| p.display().to_string()),
        data_dir: cfg.data_dir.display().to_string(),
        profile_slot: cfg.profile_slot.clone(),
        profile_key: cfg.profile_key.clone(),
        available_profiles: cfg
            .available_profiles
            .iter()
            .map(|p| p.slot_name.clone())
            .collect(),
        port: cfg.port,
        risk_mode: state.runtime().current_risk_preference(),
        estate_name: String::new(),
        game_mode: String::new(),
        week: 0,
        in_raid: false,
        installed_dlcs: Vec::new(),
        enabled_dlcs: Vec::new(),
        game_fingerprint: String::new(),
        save_fingerprint: String::new(),
        plan_id: String::new(),
        locked_at: String::new(),
        last_synced_at: String::new(),
        unknown_fields_count: 0,
        warnings_count: 0,
        calc_worker_mode: state.runtime().calc_worker_mode().map(str::to_owned),
    }
}

pub(crate) fn build_status_response(
    bundle: &AdvisorBundle,
    worker_mode: Option<&str>,
) -> StatusResponse {
    let snap = &bundle.snapshot;
    let cfg = &bundle.config;
    let unified_warnings = bundle.unified_warnings();
    StatusResponse {
        schema_version: SCHEMA_VERSION,
        ready: true,
        init_error: None,
        game_dir: cfg.game_dir.as_ref().map(|p| p.display().to_string()),
        save_dir: cfg.save_dir.as_ref().map(|p| p.display().to_string()),
        data_dir: cfg.data_dir.display().to_string(),
        profile_slot: cfg.profile_slot.clone(),
        profile_key: cfg.profile_key.clone(),
        available_profiles: cfg
            .available_profiles
            .iter()
            .map(|p| p.slot_name.clone())
            .collect(),
        port: cfg.port,
        risk_mode: bundle.plan_state.risk_mode,
        estate_name: snap.estate_name.clone(),
        game_mode: snap.game_mode.clone(),
        week: snap.week,
        in_raid: snap.in_raid,
        installed_dlcs: snap.installed_dlcs.clone(),
        enabled_dlcs: snap.enabled_dlcs.clone(),
        game_fingerprint: bundle.gamedata.game_fingerprint.clone(),
        save_fingerprint: bundle.save_fingerprint.clone(),
        plan_id: bundle.plan_state.plan.plan_id.clone(),
        locked_at: bundle.plan_state.locked_at.clone(),
        last_synced_at: bundle.plan_state.last_synced_at.clone(),
        unknown_fields_count: snap.unknown_fields.len(),
        warnings_count: unified_warnings.len(),
        calc_worker_mode: worker_mode.map(str::to_owned),
    }
}

pub(crate) fn build_plan_response(bundle: &AdvisorBundle) -> PlanApiResponse {
    let snap = &bundle.snapshot;
    let plan = &bundle.plan_state.plan;
    let living = bundle.living_heroes();
    let avg_stress = if living.is_empty() {
        0.0
    } else {
        let sum: f64 = living.iter().map(|h| f64::from(h.stress)).sum();
        ((sum / living.len() as f64) * 10.0).round() as f32 / 10.0
    };

    let unlocked_buildings: Vec<String> = snap
        .buildings
        .iter()
        .filter(|b| b.unlocked)
        .map(|b| b.name_zh.clone())
        .collect();
    let checklist_completed = plan.checklist.iter().filter(|c| c.completed).count();

    PlanApiResponse {
        schema_version: SCHEMA_VERSION,
        week: bundle.plan_state.week,
        risk_mode: bundle.plan_state.risk_mode,
        locked_at: bundle.plan_state.locked_at.clone(),
        last_synced_at: bundle.plan_state.last_synced_at.clone(),
        save_fingerprint: bundle.save_fingerprint.clone(),
        recalculated: bundle.last_sync_recalculated,
        sync_reason: bundle.last_sync_reason.clone(),
        plan: plan.clone(),
        snapshot: snap.clone(),
        snapshot_summary: SnapshotSummary {
            estate_name: snap.estate_name.clone(),
            game_mode: snap.game_mode.clone(),
            week: snap.week,
            in_raid: snap.in_raid,
            total_quests_finished: snap.total_quests_finished,
            wallet: snap.wallet.clone(),
            roster_count: living.len(),
            avg_stress,
            unlocked_buildings,
            checklist_completed,
            checklist_total: plan.checklist.len(),
        },
        warnings: bundle.unified_warnings(),
        hero_meta: build_hero_view_meta(bundle),
        active_constraints: bundle.plan_state.active_constraints.clone(),
        plan_stale_reason: detect_plan_stale_reason(plan, snap),
    }
}
