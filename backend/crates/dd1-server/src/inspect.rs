use crate::display_labels::hero_action_meta;
use crate::inspect_detail::{inspect_curio, inspect_route, inspect_unknown};
use crate::inspect_hamlet::inspect_hamlet;
use crate::inspect_hero::inspect_hero;
use crate::inspect_overview::{inspect_quests, inspect_roster};
use crate::inspect_trinkets::inspect_trinkets;
use crate::labels::{
    difficulty_zh, heirloom_zh, length_zh, provision_tier_zh, strategy_role_label_zh,
};
use crate::runtime::AdvisorBundle;
use dd1_gamedata::LocalizationRef;
use dd1_model::{QuestRecommendation, QuestSnapshot};
use serde::Serialize;
use std::fmt::Write as _;

/// Structured result for single-point drill-down (`dd1-cli inspect` & `GET /api/inspect/:kind/:id`).
#[derive(Debug, Clone, Serialize)]
pub struct InspectResult {
    pub schema_version: u32,
    pub kind: String,
    pub id: String,
    pub markdown: String,
    pub data: serde_json::Value,
}

/// Typed lookup error allowing HTTP handlers to distinguish 400 vs 404.
#[derive(Debug, thiserror::Error)]
pub enum InspectError {
    #[error("不支持的钻取类型 `{0}`，可选值：hero | quest | route | plan | roster | quests | trinkets | hamlet | curio | unknown")]
    UnsupportedKind(String),
    #[error("{0}")]
    MissingId(String),
    #[error("{0}")]
    NotFound(String),
}

/// Drill down into a single entity without dumping the full save or plan payload.
pub fn render_inspect(
    bundle: &AdvisorBundle,
    kind: &str,
    id: Option<&str>,
) -> Result<InspectResult, InspectError> {
    match kind.trim().to_ascii_lowercase().as_str() {
        "hero" => inspect_hero(
            bundle,
            require_id(id, "请指定英雄 GUID，例如：inspect hero 1")?,
        ),
        "quest" => inspect_quest(
            bundle,
            require_id(id, "请指定副本编号，例如：inspect quest 1")?,
        ),
        "route" | "plan" => inspect_route(
            bundle,
            require_id(id, "请指定路线排名，例如：inspect route 1")?,
        ),
        "roster" => Ok(inspect_roster(bundle)),
        "quests" => Ok(inspect_quests(bundle)),
        "trinkets" => Ok(inspect_trinkets(bundle)),
        "hamlet" => Ok(inspect_hamlet(bundle)),
        "curio" => inspect_curio(bundle, id.filter(|s| !s.trim().is_empty()).unwrap_or("all")),
        "unknown" => Ok(inspect_unknown(bundle)),
        _ => Err(InspectError::UnsupportedKind(kind.to_owned())),
    }
}

fn require_id<'a>(id: Option<&'a str>, msg: &str) -> Result<&'a str, InspectError> {
    id.map(str::trim)
        .filter(|s| !s.is_empty())
        .ok_or_else(|| InspectError::MissingId(msg.to_owned()))
}

fn inspect_quest(bundle: &AdvisorBundle, raw_id: &str) -> Result<InspectResult, InspectError> {
    let quest = find_quest(&bundle.snapshot.quests, raw_id)
        .ok_or_else(|| InspectError::NotFound(format!("未找到副本 `{raw_id}`")))?;

    let loc = LocalizationRef::new(&bundle.gamedata.localization_zh);
    let rec = bundle
        .plan_state
        .plan
        .quest_recommendations
        .iter()
        .find(|r| r.quest_index == quest.index || r.quest_id == quest.id);

    let out = format_quest_markdown(quest, rec, &loc);
    Ok(InspectResult {
        schema_version: dd1_model::SCHEMA_VERSION,
        kind: "quest".to_owned(),
        id: quest.index.to_string(),
        markdown: out,
        data: serde_json::json!({ "quest": quest, "recommendation": rec }),
    })
}

fn format_quest_markdown(
    quest: &QuestSnapshot,
    rec: Option<&QuestRecommendation>,
    loc: &LocalizationRef<'_>,
) -> String {
    let mut out = String::with_capacity(512);
    let plot_tag = if quest.is_plot_quest {
        " [剧情/主线]"
    } else {
        ""
    };
    let _ = writeln!(
        out,
        "# 副本 #{} {}（{}）{plot_tag}",
        quest.index, quest.dungeon_name_zh, quest.id
    );
    let _ = writeln!(
        out,
        "类型：{} | 难度：{}({}) | 长度：{}({}) | 决心经验：+{}",
        quest_type_zh(&quest.quest_type),
        difficulty_zh(quest.difficulty),
        quest.difficulty,
        length_zh(quest.length),
        quest.length,
        quest.resolve_xp
    );
    if !quest.goal_ids.is_empty() {
        let goals: Vec<String> = quest
            .goal_ids
            .iter()
            .map(|g| quest_goal_zh(g, loc))
            .collect();
        let _ = writeln!(out, "目标：{}", goals.join("、"));
    }

    let heirlooms: Vec<String> = quest
        .rewards
        .heirlooms
        .iter()
        .map(|(k, v)| format!("{v}{}", heirloom_zh(k)))
        .collect();
    let trinkets: Vec<String> = quest
        .rewards
        .trinkets
        .iter()
        .map(|t| loc.trinket_name(t).unwrap_or(t).to_owned())
        .collect();
    let _ = writeln!(
        out,
        "奖励：{} 金 | 传家宝：{} | 饰品：{}",
        quest.rewards.gold,
        join_or_none(&heirlooms),
        join_or_none(&trinkets)
    );

    if let Some(r) = rec {
        let pm = &r.physics_metrics;
        let _ = writeln!(
            out,
            "\n## 军师路线排名：第 {} 名 [{}]（补给推荐：{}）\n首轮压制 {:.0}% | 折磨风险 {:.0}% | 死门风险 {:.0}% | 预计净赚 {:+} 金\n{}",
            r.rank,
            strategy_role_label_zh(&r.strategy_role, &r.strategy_label_zh),
            provision_tier_zh(&r.recommended_provision_tier),
            pm.t1_suppression_pct,
            pm.affliction_risk_pct,
            pm.deaths_door_risk_pct,
            pm.expected_net_cashflow,
            r.summary
        );
    }
    out
}

fn find_quest<'a>(quests: &'a [QuestSnapshot], raw_id: &str) -> Option<&'a QuestSnapshot> {
    if let Ok(index) = raw_id.parse::<u32>() {
        if let Some(q) = quests.iter().find(|q| q.index == index) {
            return Some(q);
        }
    }
    quests.iter().find(|q| q.id == raw_id)
}

pub(crate) fn hero_status_zh(status: &str) -> &str {
    match status.to_ascii_lowercase().as_str() {
        "available" | "idle" | "" => "可出征",
        "staffed" => "休整中",
        "dead" => "已阵亡",
        "missing" => "失踪",
        "gone" => "已离队",
        "inactive" => "非激活",
        _ => status,
    }
}

pub(crate) fn building_fallback_zh(id: &str) -> &str {
    match id.to_ascii_lowercase().as_str() {
        "abbey" => "教堂",
        "tavern" => "酒馆",
        "sanitarium" => "疗养院",
        "stage_coach" => "驿站马车",
        "guild" => "公会",
        "blacksmith" => "铁匠铺",
        "nomad_wagon" => "游牧民货车",
        "camping_trainer" => "生存大师",
        "graveyard" => "墓园",
        "statue" => "先祖回忆录",
        _ => id,
    }
}

pub(crate) fn hero_action_zh(action: &str) -> &str {
    hero_action_meta(action).0
}

pub(crate) fn quest_type_zh(qtype: &str) -> &str {
    match qtype.to_ascii_lowercase().as_str() {
        "cleanse" => "清理战斗",
        "explore" => "探索房间",
        "kill_boss" => "讨伐首领",
        "gather" => "收集物资",
        "activate" | "inventory_activate" => "激活奇物",
        "plot_quest" => "剧情首领",
        "tutorial" => "教学任务",
        _ => qtype,
    }
}

fn quest_goal_zh(goal_id: &str, loc: &LocalizationRef<'_>) -> String {
    if let Some(zh) = loc.first(&format!("str_caretaker_goal_{goal_id}")) {
        return zh.to_owned();
    }
    match goal_id.to_ascii_lowercase().as_str() {
        "battle_all_rooms" => "完成全部房间战斗".to_owned(),
        "explore_all_rooms" | "explore_90" => "探索 90% 房间".to_owned(),
        "kill_boss" => "讨伐区域首领".to_owned(),
        g if g.starts_with("gather_") => "收集指定任务物品".to_owned(),
        g if g.starts_with("activate_") => "激活指定任务奇物".to_owned(),
        g if g.starts_with("kill_") => "击败指定首领目标".to_owned(),
        _ => goal_id.to_owned(),
    }
}

pub(crate) fn join_or_none(items: &[String]) -> String {
    if items.is_empty() {
        "无".to_owned()
    } else {
        items.join("、")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn quest_type_zh_handles_inventory_activate() {
        assert_eq!(quest_type_zh("activate"), "激活奇物");
        assert_eq!(quest_type_zh("inventory_activate"), "激活奇物");
        assert_eq!(quest_type_zh("INVENTORY_ACTIVATE"), "激活奇物");
    }

    #[test]
    fn building_fallback_uses_official_zh_names() {
        assert_eq!(building_fallback_zh("abbey"), "教堂");
        assert_eq!(building_fallback_zh("nomad_wagon"), "游牧民货车");
        assert_eq!(building_fallback_zh("camping_trainer"), "生存大师");
    }
}
