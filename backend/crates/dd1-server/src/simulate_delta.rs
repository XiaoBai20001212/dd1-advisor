//! Pure counterfactual delta computation shared by `POST /api/simulate` and `dd1-cli whatif`.

use dd1_model::{
    CalcResponse, ChecklistItem, ChecklistMatcher, QuestRecommendation, ScenarioConstraints,
};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};

/// A town action present in the base locked plan that was crowded out or deferred in simulation.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct CrowdedOutAction {
    pub action_id: String,
    pub title_zh: String,
    pub gold_cost: i64,
    pub reason_zh: String,
}

/// A town action newly added in the simulated plan compared to the base locked plan.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct AddedAction {
    pub action_id: String,
    pub title_zh: String,
    pub gold_cost: i64,
}

/// Structured comparison between the locked weekly plan and a What-if simulation (`v2` contract).
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct SimulationDelta {
    pub t1_suppression_base: Option<f64>,
    pub t1_suppression_sim: Option<f64>,
    pub t1_suppression_delta: Option<f64>,
    pub affliction_risk_base: Option<f64>,
    pub affliction_risk_sim: Option<f64>,
    pub affliction_risk_delta: Option<f64>,
    pub deaths_door_risk_base: Option<f64>,
    pub deaths_door_risk_sim: Option<f64>,
    pub deaths_door_risk_delta: Option<f64>,
    pub expected_net_cashflow_base: Option<i32>,
    pub expected_net_cashflow_sim: Option<i32>,
    pub expected_net_cashflow_delta: Option<i32>,
    pub planned_spend_base: i64,
    pub planned_spend_sim: i64,
    pub planned_spend_delta: i64,
    pub remaining_gold_base: i64,
    pub remaining_gold_sim: i64,
    pub remaining_gold_delta: i64,
    pub party_added_guids: Vec<u32>,
    pub party_removed_guids: Vec<u32>,
    pub crowded_out_actions: Vec<CrowdedOutAction>,
    pub added_actions: Vec<AddedAction>,
    pub town_actions_unchanged: bool,
    pub summary_zh: String,
    pub zero_reserve_warning_zh: Option<String>,
}

/// Whether a checklist item represents a town decision (excludes `EmbarkQuest` & trinket equips).
#[must_use]
pub(crate) fn is_town_action(item: &ChecklistItem) -> bool {
    !matches!(
        item.matcher,
        ChecklistMatcher::EmbarkQuest { .. } | ChecklistMatcher::EquipTrinket { .. }
    )
}

/// Canonical stable identifier for comparing town checklist actions across plans.
#[must_use]
pub(crate) fn town_action_key(item: &ChecklistItem) -> String {
    item.action_id
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .unwrap_or(&item.id)
        .to_owned()
}

/// Pure function computing `SimulationDelta` between a base plan and a simulated plan.
///
/// Reused identically by `POST /api/simulate` and `dd1-cli whatif`.
#[must_use]
pub fn compute_simulation_delta(
    base_plan: &CalcResponse,
    sim_plan: &CalcResponse,
    constraints: &ScenarioConstraints,
    base_checklist: &[ChecklistItem],
    sim_checklist: &[ChecklistItem],
) -> SimulationDelta {
    let base_top = base_plan.quest_recommendations.first();
    let sim_top = sim_plan.quest_recommendations.first();

    let (t1_b, t1_s, t1_d) = metric_f64(base_top, sim_top, |r| r.physics_metrics.t1_suppression_pct);
    let (aff_b, aff_s, aff_d) =
        metric_f64(base_top, sim_top, |r| r.physics_metrics.affliction_risk_pct);
    let (dd_b, dd_s, dd_d) =
        metric_f64(base_top, sim_top, |r| r.physics_metrics.deaths_door_risk_pct);
    let (net_b, net_s, net_d) =
        metric_i32(base_top, sim_top, |r| r.physics_metrics.expected_net_cashflow);

    let spend_b = base_plan.budget_summary.planned_spend;
    let spend_s = sim_plan.budget_summary.planned_spend;
    let spend_d = spend_s - spend_b;
    let rem_b = base_plan.budget_summary.remaining_gold;
    let rem_s = sim_plan.budget_summary.remaining_gold;
    let rem_d = rem_s - rem_b;

    let (party_added, party_removed, sim_party_set) = diff_party(base_top, sim_top);
    let (crowded_out, added) = diff_town_actions(
        base_checklist, sim_checklist, constraints, &sim_party_set, sim_plan, spend_d,
    );
    let town_unchanged = crowded_out.is_empty() && added.is_empty();
    let same_quest = base_top.map(|r| r.quest_index) == sim_top.map(|r| r.quest_index);
    let summary_zh = build_delta_summary(
        town_unchanged, same_quest, &party_added, &party_removed,
        &crowded_out, &added, spend_d, rem_s,
    );
    let zero_reserve_warning_zh = (constraints.gold_reserve_floor == Some(0))
        .then(|| "出发前现金将花光，撤退无补给垫底".to_owned());

    SimulationDelta {
        t1_suppression_base: t1_b,
        t1_suppression_sim: t1_s,
        t1_suppression_delta: t1_d,
        affliction_risk_base: aff_b,
        affliction_risk_sim: aff_s,
        affliction_risk_delta: aff_d,
        deaths_door_risk_base: dd_b,
        deaths_door_risk_sim: dd_s,
        deaths_door_risk_delta: dd_d,
        expected_net_cashflow_base: net_b,
        expected_net_cashflow_sim: net_s,
        expected_net_cashflow_delta: net_d,
        planned_spend_base: spend_b,
        planned_spend_sim: spend_s,
        planned_spend_delta: spend_d,
        remaining_gold_base: rem_b,
        remaining_gold_sim: rem_s,
        remaining_gold_delta: rem_d,
        party_added_guids: party_added,
        party_removed_guids: party_removed,
        crowded_out_actions: crowded_out,
        added_actions: added,
        town_actions_unchanged: town_unchanged,
        summary_zh,
        zero_reserve_warning_zh,
    }
}

fn diff_town_actions(
    base_checklist: &[ChecklistItem],
    sim_checklist: &[ChecklistItem],
    constraints: &ScenarioConstraints,
    sim_party_set: &BTreeSet<u32>,
    sim_plan: &CalcResponse,
    spend_delta: i64,
) -> (Vec<CrowdedOutAction>, Vec<AddedAction>) {
    let base_town = collect_town_actions(base_checklist);
    let sim_town = collect_town_actions(sim_checklist);
    let deferred: BTreeMap<&str, &str> = sim_plan
        .budget_summary
        .deferred_or_skipped
        .iter()
        .filter(|d| !d.plain_reason_zh.trim().is_empty())
        .map(|d| (d.action_id.as_str(), d.plain_reason_zh.as_str()))
        .collect();

    let crowded_out = base_town
        .iter()
        .filter(|(k, _)| !sim_town.contains_key(k.as_str()))
        .map(|(key, item)| CrowdedOutAction {
            action_id: key.clone(),
            title_zh: item.title.clone(),
            gold_cost: item.cost_gold,
            reason_zh: explain_crowded_out(
                key, item, constraints, &deferred, sim_party_set,
                sim_plan.budget_summary.remaining_gold, spend_delta,
            ),
        })
        .collect();

    let added = sim_town
        .iter()
        .filter(|(k, _)| !base_town.contains_key(k.as_str()))
        .map(|(key, item)| AddedAction {
            action_id: key.clone(),
            title_zh: item.title.clone(),
            gold_cost: item.cost_gold,
        })
        .collect();
    (crowded_out, added)
}

fn collect_town_actions(checklist: &[ChecklistItem]) -> BTreeMap<String, &ChecklistItem> {
    let mut map = BTreeMap::new();
    for item in checklist.iter().filter(|i| is_town_action(i)) {
        map.entry(town_action_key(item)).or_insert(item);
    }
    map
}

fn diff_party(
    base_top: Option<&QuestRecommendation>,
    sim_top: Option<&QuestRecommendation>,
) -> (Vec<u32>, Vec<u32>, BTreeSet<u32>) {
    let base_set: BTreeSet<u32> = base_top
        .map(|r| r.party.iter().map(|m| m.hero_guid).collect())
        .unwrap_or_default();
    let sim_set: BTreeSet<u32> = sim_top
        .map(|r| r.party.iter().map(|m| m.hero_guid).collect())
        .unwrap_or_default();
    let added = sim_set.difference(&base_set).copied().collect();
    let removed = base_set.difference(&sim_set).copied().collect();
    (added, removed, sim_set)
}

fn metric_f64(
    base: Option<&QuestRecommendation>,
    sim: Option<&QuestRecommendation>,
    extract: impl Fn(&QuestRecommendation) -> f64,
) -> (Option<f64>, Option<f64>, Option<f64>) {
    let b = base.map(&extract).map(round1);
    let s = sim.map(&extract).map(round1);
    let d = b.zip(s).map(|(bv, sv)| round1(sv - bv));
    (b, s, d)
}

fn metric_i32(
    base: Option<&QuestRecommendation>,
    sim: Option<&QuestRecommendation>,
    extract: impl Fn(&QuestRecommendation) -> i32,
) -> (Option<i32>, Option<i32>, Option<i32>) {
    let b = base.map(&extract);
    let s = sim.map(&extract);
    let d = b.zip(s).map(|(bv, sv)| sv - bv);
    (b, s, d)
}

fn round1(v: f64) -> f64 {
    let r = (v * 10.0).round() / 10.0;
    if r == 0.0 { 0.0 } else { r }
}

fn explain_crowded_out(
    action_key: &str,
    item: &ChecklistItem,
    constraints: &ScenarioConstraints,
    deferred_reasons: &BTreeMap<&str, &str>,
    sim_party_set: &BTreeSet<u32>,
    remaining_gold_sim: i64,
    planned_spend_delta: i64,
) -> String {
    if constraints.ban_actions.iter().any(|a| a == action_key) {
        return "已在试算中设为「先不做」".to_owned();
    }
    if constraints.skip_town_spending && !matches!(item.matcher, ChecklistMatcher::RecruitHero { .. })
    {
        return "已开启「跳过本周城镇花销」".to_owned();
    }
    if let Some(reason) = deferred_reasons.get(action_key) {
        return (*reason).to_owned();
    }
    if let ChecklistMatcher::DismissHero { guid } = item.matcher {
        if constraints.keep_heroes.contains(&guid) {
            return "已在试算中设为「不踢他」".to_owned();
        }
    }
    if town_care_hero_guid(&item.matcher).is_some_and(|g| sim_party_set.contains(&g)) {
        return "该英雄已改排本周出征，无法同步留镇处理".to_owned();
    }
    if constraints.gold_reserve_floor.is_some() && item.cost_gold > 0 {
        return "为守住试算设定的备用金下限，暂缓执行".to_owned();
    }
    if item.cost_gold > 0 && (remaining_gold_sim < item.cost_gold || planned_spend_delta > 0) {
        return "受试算预算或优先级重排挤出，暂缓至后续周次".to_owned();
    }
    "因试算约束调整，本方案不再安排此项".to_owned()
}

const fn town_care_hero_guid(matcher: &ChecklistMatcher) -> Option<u32> {
    match *matcher {
        ChecklistMatcher::StressRelief { guid, .. }
        | ChecklistMatcher::SanitariumTreatment { guid, .. }
        | ChecklistMatcher::LockQuirk { guid, .. }
        | ChecklistMatcher::DismissHero { guid } => Some(guid),
        _ => None,
    }
}

#[allow(clippy::too_many_arguments)]
fn build_delta_summary(
    town_unchanged: bool,
    same_quest: bool,
    party_added: &[u32],
    party_removed: &[u32],
    crowded_out: &[CrowdedOutAction],
    added: &[AddedAction],
    spend_delta: i64,
    remaining_sim: i64,
) -> String {
    if town_unchanged {
        if same_quest && party_added.is_empty() && party_removed.is_empty() && spend_delta == 0 {
            return "试算结果与当前锁定计划一致，无新增连锁变动".to_owned();
        }
        return if spend_delta == 0 {
            "城镇操作与主推一致，仅路线或编队有调整".to_owned()
        } else {
            format!(
                "城镇操作与主推一致，仅路线/补给有调整（总支出 {spend_delta:+} 金，结余 {remaining_sim} 金）"
            )
        };
    }
    match (added.first(), crowded_out.first()) {
        (Some(a), Some(c)) => format!(
            "改增「{}」等 {} 项，并暂缓「{}」等 {} 项（总支出 {spend_delta:+} 金）",
            a.title_zh,
            added.len(),
            c.title_zh,
            crowded_out.len()
        ),
        (None, Some(c)) => format!(
            "暂缓「{}」{}（总支出 {spend_delta:+} 金）",
            c.title_zh,
            if crowded_out.len() > 1 { format!("等 {} 项", crowded_out.len()) } else { String::new() }
        ),
        (Some(a), None) => format!(
            "新增「{}」{}（总支出 {spend_delta:+} 金）",
            a.title_zh,
            if added.len() > 1 { format!("等 {} 项", added.len()) } else { String::new() }
        ),
        (None, None) => "城镇操作与主推一致".to_owned(),
    }
}
