//! Lazy, zero-write style divergence detector (`GET /api/plan/style-diff`, cached by
//! `(save_fingerprint, base_plan_id)`).

pub use crate::api_types::{StyleDiffResponse, StyleSummary};
use crate::config::risk_mode_zh;
use crate::labels::{length_zh, quest_type_short_zh};
use crate::plan_view::detect_plan_stale_reason;
use crate::runtime::{AdvisorBundle, AdvisorRuntime};
use crate::simulate::SimulateError;
use crate::simulate_delta::{is_town_action, town_action_key};
use crate::state::AppState;
use dd1_model::{CalcResponse, ChecklistMatcher, RiskMode, ScenarioConstraints, SCHEMA_VERSION};
use std::collections::{BTreeMap, BTreeSet};
use std::sync::{Arc, Mutex};
use tokio::sync::Mutex as AsyncMutex;

const ALL_RISK_MODES: [RiskMode; 3] = [RiskMode::Steady, RiskMode::Balanced, RiskMode::Bold];

/// In-memory cache for `GET /api/plan/style-diff`, invalidated whenever locked plan changes.
pub(crate) struct StyleDiffCache {
    entry: Mutex<Option<StyleDiffResponse>>,
    compute_lock: AsyncMutex<()>,
}

impl StyleDiffCache {
    pub(crate) fn new() -> Self {
        Self {
            entry: Mutex::new(None),
            compute_lock: AsyncMutex::new(()),
        }
    }

    pub(crate) fn clear(&self) {
        match self.entry.lock() {
            Ok(mut guard) => *guard = None,
            Err(poisoned) => *poisoned.into_inner() = None,
        }
    }

    fn get_cached(&self, save_fingerprint: &str, base_plan_id: &str) -> Option<StyleDiffResponse> {
        let guard = match self.entry.lock() {
            Ok(g) => g,
            Err(poisoned) => poisoned.into_inner(),
        };
        guard
            .as_ref()
            .filter(|c| c.save_fingerprint == save_fingerprint && c.base_plan_id == base_plan_id)
            .cloned()
    }

    fn store(&self, resp: StyleDiffResponse) {
        match self.entry.lock() {
            Ok(mut guard) => *guard = Some(resp),
            Err(poisoned) => *poisoned.into_inner() = Some(resp),
        }
    }

    pub(crate) async fn get_or_compute(
        &self,
        runtime: Arc<AdvisorRuntime>,
        bundle: Arc<AdvisorBundle>,
    ) -> Result<StyleDiffResponse, SimulateError> {
        let fp = bundle.save_fingerprint.clone();
        let plan_id = bundle.plan_state.plan.plan_id.clone();
        if let Some(hit) = self.get_cached(&fp, &plan_id) {
            return Ok(hit);
        }

        let _guard = self.compute_lock.lock().await;
        if let Some(hit) = self.get_cached(&fp, &plan_id) {
            return Ok(hit);
        }

        let computed = tokio::task::spawn_blocking(move || compute_style_diff(&bundle, &runtime))
            .await
            .map_err(|err| {
                SimulateError::Internal(anyhow::anyhow!("风格分叉检测任务异常中止：{err}"))
            })??;
        self.store(computed.clone());
        Ok(computed)
    }
}

impl AppState {
    /// Lazy, zero-write 3-style divergence check cached by `(save_fingerprint, base_plan_id)`.
    pub async fn style_diff(&self) -> Result<StyleDiffResponse, SimulateError> {
        let bundle = self
            .try_snapshot_bundle_async()
            .await
            .map_err(SimulateError::NotReady)?;
        self.inner()
            .style_diff_cache
            .get_or_compute(Arc::clone(self.runtime()), bundle)
            .await
    }
}

/// Compute style divergence across `steady` / `balanced` / `bold` with zero disk writes.
///
/// Propagates the locked plan's `active_constraints` (excluding already-completed pinned actions)
/// across all styles. Reuses the locked plan for `current_risk` when fresh; once any checklist
/// item is completed or the locked plan drifts from live state, simulates all 3 styles against
/// the same live snapshot and compares only unfinished town actions.
pub fn compute_style_diff(
    bundle: &AdvisorBundle,
    runtime: &AdvisorRuntime,
) -> Result<StyleDiffResponse, SimulateError> {
    let current_risk = bundle.plan_state.risk_mode;
    let effective_constraints = build_effective_constraints(bundle);
    let plans_by_mode =
        collect_style_plans(bundle, runtime, current_risk, &effective_constraints)?;

    let current_set = plans_by_mode
        .get(&risk_ord(current_risk))
        .map(town_action_id_set)
        .unwrap_or_default();

    let mut styles = Vec::with_capacity(ALL_RISK_MODES.len());
    for mode in ALL_RISK_MODES {
        let Some(plan) = plans_by_mode.get(&risk_ord(mode)) else {
            continue;
        };
        let (ids, titles) = extract_town_actions(plan);
        let id_set: BTreeSet<&str> = ids.iter().map(String::as_str).collect();
        let differs_from_current = mode != current_risk && id_set != current_set;
        styles.push(StyleSummary {
            risk_mode: mode,
            label_zh: risk_mode_zh(mode).to_owned(),
            top_quest_title_zh: top_quest_title(plan),
            planned_spend: plan.budget_summary.planned_spend,
            town_action_ids: ids,
            town_action_titles_zh: titles,
            differs_from_current,
        });
    }

    let has_divergence = styles.iter().any(|s| s.differs_from_current);
    let summary_zh = has_divergence.then(|| build_divergence_summary(current_risk, &styles));

    Ok(StyleDiffResponse {
        schema_version: SCHEMA_VERSION,
        base_plan_id: bundle.plan_state.plan.plan_id.clone(),
        save_fingerprint: bundle.save_fingerprint.clone(),
        has_divergence,
        summary_zh,
        styles,
    })
}

fn collect_style_plans(
    bundle: &AdvisorBundle,
    runtime: &AdvisorRuntime,
    current_risk: RiskMode,
    effective_constraints: &ScenarioConstraints,
) -> Result<BTreeMap<u8, CalcResponse>, SimulateError> {
    let has_completed = bundle
        .plan_state
        .plan
        .checklist
        .iter()
        .any(|item| item.completed);
    let live_stale = detect_plan_stale_reason(&bundle.plan_state.plan, &bundle.snapshot);
    let became_stale =
        live_stale.is_some() && live_stale != bundle.plan_state.plan_stale_reason;
    let plan_matches_live = bundle.last_sync_recalculated
        || (bundle.plan_state.locked_at == bundle.plan_state.last_synced_at
            && !has_completed
            && !became_stale);

    let mut plans_by_mode: BTreeMap<u8, CalcResponse> = BTreeMap::new();
    for mode in ALL_RISK_MODES {
        let plan = if mode == current_risk && plan_matches_live {
            Some(bundle.plan_state.plan.clone())
        } else {
            match runtime.simulate_once(bundle, Some(mode), effective_constraints) {
                Ok(sim) => Some(sim.simulated_plan),
                Err(SimulateError::InvalidConstraints(reason)) => {
                    tracing::debug!(?mode, "风格分叉检测跳过在当前约束下不可行的风格：{reason}");
                    (mode == current_risk).then(|| {
                        let mut fallback = bundle.plan_state.plan.clone();
                        fallback.checklist.retain(|item| !item.completed);
                        fallback
                    })
                }
                Err(err) => return Err(err),
            }
        };
        if let Some(p) = plan {
            plans_by_mode.insert(risk_ord(mode), p);
        }
    }
    Ok(plans_by_mode)
}

fn build_effective_constraints(bundle: &AdvisorBundle) -> ScenarioConstraints {
    let mut c = bundle
        .plan_state
        .active_constraints
        .clone()
        .unwrap_or_default()
        .normalized();
    if !c.pin_actions.is_empty() {
        let completed_keys: BTreeSet<String> = bundle
            .plan_state
            .plan
            .checklist
            .iter()
            .filter(|item| item.completed)
            .map(town_action_key)
            .collect();
        if !completed_keys.is_empty() {
            c.pin_actions.retain(|aid| !completed_keys.contains(aid));
        }
    }
    if !c.hypothetical_exchanges.is_empty() {
        let completed_ex: BTreeSet<(String, String)> = bundle
            .plan_state
            .plan
            .checklist
            .iter()
            .filter(|item| item.completed)
            .filter_map(|item| match &item.matcher {
                ChecklistMatcher::ExchangeHeirloom {
                    from_type, to_type, ..
                } => Some((from_type.to_ascii_lowercase(), to_type.to_ascii_lowercase())),
                _ => None,
            })
            .collect();
        if !completed_ex.is_empty() {
            c.hypothetical_exchanges.retain(|ex| {
                !completed_ex
                    .contains(&(ex.from_type.to_ascii_lowercase(), ex.to_type.to_ascii_lowercase()))
            });
        }
    }
    c
}

const fn risk_ord(mode: RiskMode) -> u8 {
    match mode {
        RiskMode::Steady => 0,
        RiskMode::Balanced => 1,
        RiskMode::Bold => 2,
    }
}

fn top_quest_title(plan: &CalcResponse) -> Option<String> {
    let top = plan.quest_recommendations.first()?;
    let dungeon = if top.dungeon_name_zh.trim().is_empty() {
        top.dungeon.as_str()
    } else {
        top.dungeon_name_zh.as_str()
    };
    Some(format!(
        "{dungeon} · {}本{}",
        length_zh(top.length),
        quest_type_short_zh(&top.quest_type)
    ))
}

fn extract_town_actions(plan: &CalcResponse) -> (Vec<String>, Vec<String>) {
    let mut seen = BTreeSet::new();
    let mut ids = Vec::new();
    let mut titles = Vec::new();
    for item in &plan.checklist {
        if !is_town_action(item) {
            continue;
        }
        let key = town_action_key(item);
        if seen.insert(key.clone()) {
            ids.push(key);
            titles.push(item.title.clone());
        }
    }
    (ids, titles)
}

fn town_action_id_set(plan: &CalcResponse) -> BTreeSet<&str> {
    plan.checklist
        .iter()
        .filter(|item| is_town_action(item))
        .map(|item| {
            item.action_id
                .as_deref()
                .map(str::trim)
                .filter(|s| !s.is_empty())
                .unwrap_or(&item.id)
        })
        .collect()
}

fn build_divergence_summary(current_risk: RiskMode, styles: &[StyleSummary]) -> String {
    let current_label = risk_mode_zh(current_risk);
    let current = styles.iter().find(|s| s.risk_mode == current_risk);
    let differing: Vec<&StyleSummary> = styles.iter().filter(|s| s.differs_from_current).collect();
    let diff_labels: Vec<&str> = differing.iter().map(|s| s.label_zh.as_str()).collect();

    match find_example_difference(current, differing.first().copied()) {
        Some(detail) => format!(
            "{}与{}在城镇花钱上有分歧（如：{}）",
            diff_labels.join("/"),
            current_label,
            detail
        ),
        None => format!(
            "{}与{}在城镇操作安排上有分歧",
            diff_labels.join("/"),
            current_label
        ),
    }
}

fn find_example_difference(
    current: Option<&StyleSummary>,
    other: Option<&StyleSummary>,
) -> Option<String> {
    let (cur, oth) = (current?, other?);
    let cur_ids: BTreeSet<&str> = cur.town_action_ids.iter().map(String::as_str).collect();
    let oth_ids: BTreeSet<&str> = oth.town_action_ids.iter().map(String::as_str).collect();

    let only_in_other = oth
        .town_action_ids
        .iter()
        .zip(oth.town_action_titles_zh.iter())
        .find(|(id, _)| !cur_ids.contains(id.as_str()))
        .map(|(_, title)| title.as_str());
    let only_in_current = cur
        .town_action_ids
        .iter()
        .zip(cur.town_action_titles_zh.iter())
        .find(|(id, _)| !oth_ids.contains(id.as_str()))
        .map(|(_, title)| title.as_str());

    match (only_in_other, only_in_current) {
        (Some(o), Some(c)) => Some(format!("「{o}」对比「{c}」")),
        (Some(o), None) => Some(format!("{}多安排了「{o}」", oth.label_zh)),
        (None, Some(c)) => Some(format!("{}略去了「{c}」", oth.label_zh)),
        (None, None) => None,
    }
}
