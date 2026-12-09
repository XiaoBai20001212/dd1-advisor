use crate::constraints::ScenarioConstraints;
pub use crate::plan_details::*;
pub use crate::plan_matcher::ChecklistMatcher;
use crate::snapshot::{HistoryPoint, SaveSnapshot};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

/// Player risk preference controlling scoring and economic risk weights.
#[derive(Debug, Clone, Copy, Default, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum RiskMode {
    Steady,
    #[default]
    Balanced,
    Bold,
}

/// Request payload sent from Rust to the Python calculation engine.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct CalcRequest {
    pub schema_version: u32,
    pub seed: i64,
    pub risk_mode: RiskMode,
    pub gamedata_path: String,
    pub snapshot: SaveSnapshot,
    #[serde(default)]
    pub history: Vec<HistoryPoint>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub constraints: Option<ScenarioConstraints>,
}

/// Deterministic weekly recommendation plan returned by Python (v2 contract).
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct CalcResponse {
    pub schema_version: u32,
    pub week: u32,
    pub plan_id: String,
    pub generated_at: String,
    pub budget_summary: BudgetSummary,
    #[serde(default)]
    pub checklist: Vec<ChecklistItem>,
    #[serde(default)]
    pub quest_recommendations: Vec<QuestRecommendation>,
    pub hamlet_advice: HamletAdvice,
    #[serde(default)]
    pub hero_quirk_highlights: BTreeMap<u32, Vec<QuirkHighlight>>,
    #[serde(default)]
    pub warnings: Vec<WarningItem>,
}

/// Structured warning replacing keyword-regex classification (`severity ∈ {"danger", "warn", "info"}`).
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct WarningItem {
    pub severity: String,
    pub code: String,
    pub message: String,
}

/// Single-source quirk highlight computed by Python (`track ∈ {"positive", "negative"}`).
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct QuirkHighlight {
    pub quirk_id: String,
    pub name_zh: String,
    pub track: String,
    pub tier: String,
    #[serde(default)]
    pub is_locked: bool,
    #[serde(default)]
    pub is_disease: bool,
}

/// Gold budget and multi-week fiscal summary for the current week.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct BudgetSummary {
    pub starting_gold: i64,
    pub planned_spend: i64,
    pub remaining_gold: i64,
    #[serde(default)]
    pub fiscal_stage: String,
    #[serde(default)]
    pub fiscal_stage_zh: String,
    #[serde(default)]
    pub cash_buffer_target: u32,
    #[serde(default)]
    pub projected_net_cashflow: i32,
    pub breakdown: BudgetBreakdown,
    #[serde(default)]
    pub deferred_or_skipped: Vec<DeferredAction>,
}

/// Categorized weekly gold expenditure (`buildings_gold` retired in v2).
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct BudgetBreakdown {
    #[serde(default)]
    pub skills_gear: u32,
    #[serde(default)]
    pub sanitarium_stress: u32,
    #[serde(default)]
    pub nomad_trinkets: u32,
    #[serde(default)]
    pub provisions: u32,
}

/// Restrained explanation for a notable deferred or skipped town action.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct DeferredAction {
    pub action_id: String,
    pub title_zh: String,
    pub decision: String,
    pub plain_reason_zh: String,
}

/// Actionable checklist item auto-checked against live save changes.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct ChecklistItem {
    pub id: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub action_id: Option<String>,
    pub category: String,
    pub priority: u32,
    pub title: String,
    pub reason: String,
    pub cost_gold: i64,
    #[serde(default)]
    pub cost_heirlooms: BTreeMap<String, u32>,
    pub matcher: ChecklistMatcher,
    #[serde(default)]
    pub completed: bool,
}

/// Ranked quest and party recommendation for the current week (v2 physics-based contract).
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct QuestRecommendation {
    pub rank: u32,
    #[serde(default)]
    pub strategy_role: String,
    #[serde(default)]
    pub strategy_label_zh: String,
    pub quest_index: u32,
    pub quest_id: String,
    pub dungeon: String,
    pub dungeon_name_zh: String,
    pub difficulty: u32,
    pub length: u32,
    pub quest_type: String,
    pub risk_level: String,
    pub summary: String,
    #[serde(default = "default_provision_tier")]
    pub recommended_provision_tier: String,
    #[serde(default)]
    pub physics_metrics: RoutePhysicsMetrics,
    #[serde(default)]
    pub party: Vec<PartyMemberPlan>,
    pub provisions: ProvisionPlanSet,
    #[serde(default)]
    pub boss_checks: Vec<BossCheckItem>,
    #[serde(default)]
    pub unquantified_notes: Vec<String>,
}

impl Default for QuestRecommendation {
    fn default() -> Self {
        Self {
            rank: 0,
            strategy_role: String::new(),
            strategy_label_zh: String::new(),
            quest_index: 0,
            quest_id: String::new(),
            dungeon: String::new(),
            dungeon_name_zh: String::new(),
            difficulty: 0,
            length: 0,
            quest_type: String::new(),
            risk_level: String::new(),
            summary: String::new(),
            recommended_provision_tier: default_provision_tier(),
            physics_metrics: RoutePhysicsMetrics::default(),
            party: Vec::new(),
            provisions: ProvisionPlanSet::default(),
            boss_checks: Vec::new(),
            unquantified_notes: Vec::new(),
        }
    }
}

/// Physical combat and expedition cashflow metrics (percentages in `0.0-100.0`).
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct RoutePhysicsMetrics {
    pub t1_suppression_pct: f64,
    pub affliction_risk_pct: f64,
    pub deaths_door_risk_pct: f64,
    pub expected_net_cashflow: i32,
    #[serde(default)]
    pub torch_strategy: String,
    pub expected_gross_loot: i32,
    pub expected_provision_cost: i32,
    pub expected_repair_cost: i32,
    pub expected_deaths: f64,
}

/// Strategic Hamlet guidance covering recruits, hero care, buildings, nomad wagon, and endgame prep.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct HamletAdvice {
    #[serde(default)]
    pub recruits: Vec<RecruitAdvice>,
    #[serde(default)]
    pub hero_management: Vec<HeroManagementAdvice>,
    #[serde(default)]
    pub building_priorities: Vec<BuildingPriorityAdvice>,
    #[serde(default)]
    pub nomad_trinket_advice: Vec<NomadTrinketAdvice>,
    #[serde(default)]
    pub horizon_warnings: Vec<HorizonWarning>,
    pub endgame_roster_tracker: EndgameRosterTracker,
    #[serde(default)]
    pub past_trend_summary: String,
}

/// Actionable advice for notable Nomad Wagon trinkets (`decision ∈ {"buy", "skip_low_roi", "skip_budget_focus"}`).
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct NomadTrinketAdvice {
    pub trinket_id: String,
    pub action_id: String,
    pub decision: String,
    pub plain_reason_zh: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct RecruitAdvice {
    pub guid: u32,
    pub name: String,
    pub class_name_zh: String,
    pub score: f64,
    pub verdict: String,
    #[serde(default)]
    pub verdict_tone: String,
    #[serde(default)]
    pub reasons: Vec<String>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct HeroManagementAdvice {
    pub guid: u32,
    pub name: String,
    pub action: String,
    pub reason: String,
    pub estimated_cost: u32,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct BuildingPriorityAdvice {
    pub building_id: String,
    pub tree: String,
    pub name_zh: String,
    #[serde(default)]
    pub cost_heirlooms: BTreeMap<String, u32>,
    pub affordable_now: bool,
    pub reason: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct HorizonWarning {
    pub horizon: String,
    pub severity: String,
    pub title: String,
    pub detail: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct EndgameRosterTracker {
    pub target_lv6_count: u32,
    pub current_lv5_plus: u32,
    #[serde(default = "default_true")]
    pub never_again_enforced: bool,
    #[serde(default)]
    pub recommended_core_count: u32,
    #[serde(default)]
    pub role_gaps: Vec<RoleGap>,
}

impl Default for EndgameRosterTracker {
    fn default() -> Self {
        Self {
            target_lv6_count: 0,
            current_lv5_plus: 0,
            never_again_enforced: true,
            recommended_core_count: 0,
            role_gaps: Vec::new(),
        }
    }
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct RoleGap {
    pub role: String,
    pub current: u32,
    pub target: u32,
    pub note: String,
}

/// Locked weekly plan persisted in `data/profiles/<key>/plan_state.json`.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct PlanState {
    pub schema_version: u32,
    pub week: u32,
    pub risk_mode: RiskMode,
    pub locked_at: String,
    pub last_synced_at: String,
    pub save_fingerprint: String,
    #[serde(default)]
    pub profile_key: String,
    #[serde(default)]
    pub game_fingerprint: String,
    #[serde(default)]
    pub planned_in_raid: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub active_constraints: Option<ScenarioConstraints>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub plan_stale_reason: Option<String>,
    pub plan: CalcResponse,
    #[serde(default)]
    pub manual_overrides: BTreeMap<String, bool>,
}

impl PlanState {
    /// Update every checklist item's `completed` flag from the latest snapshot without replanning.
    pub fn refresh_checklist(&mut self, snapshot: &SaveSnapshot) {
        for item in &mut self.plan.checklist {
            item.completed = self
                .manual_overrides
                .get(&item.id)
                .copied()
                .unwrap_or_else(|| item.matcher.matches(snapshot));
        }
    }
}

const fn default_true() -> bool {
    true
}

fn default_provision_tier() -> String {
    "steady".to_string()
}
