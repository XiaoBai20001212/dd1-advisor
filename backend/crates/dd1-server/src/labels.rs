use dd1_gamedata::{town_event_fallback_zh, LocalizationRef};
use std::collections::BTreeMap;

/// Format `dungeon_levels` compactly, e.g. `遗1/荒0/兽0/湾0`.
#[must_use]
pub(crate) fn format_dungeon_levels(levels: &BTreeMap<String, u32>) -> String {
    if levels.is_empty() {
        return String::new();
    }
    let standard = [
        ("crypts", "遗"),
        ("weald", "荒"),
        ("warrens", "兽"),
        ("cove", "湾"),
    ];
    let mut parts = Vec::new();
    for (key, short) in standard {
        if let Some(lv) = levels.get(key) {
            parts.push(format!("{short}{lv}"));
        }
    }
    for (key, lv) in levels {
        if *lv > 0 && !standard.iter().any(|(k, _)| *k == key.as_str()) {
            parts.push(format!("{}{lv}", dungeon_short_zh(key)));
        }
    }
    parts.join("/")
}

fn dungeon_short_zh(id: &str) -> &str {
    match id {
        "crypts" => "遗",
        "weald" => "荒",
        "warrens" => "兽",
        "cove" => "湾",
        "darkestdungeon" => "暗",
        "courtyard" => "庭",
        "farmstead" => "农",
        _ => id,
    }
}

#[must_use]
pub(crate) fn town_event_label<'a>(id: &'a str, name_zh: &'a str) -> &'a str {
    if !name_zh.trim().is_empty() && name_zh != id {
        return name_zh;
    }
    if let Some(zh) = town_event_fallback_zh(id) {
        return zh;
    }
    if !name_zh.trim().is_empty() {
        name_zh
    } else {
        id
    }
}

#[must_use]
pub(crate) fn affliction_zh<'a>(id: &'a str, loc: &LocalizationRef<'a>) -> Option<&'a str> {
    let trimmed = id.trim();
    if trimmed.is_empty() || trimmed.eq_ignore_ascii_case("nothing") {
        return None;
    }
    if let Some(zh) = loc.affliction_name(trimmed) {
        return Some(zh);
    }
    Some(match trimmed.to_ascii_lowercase().as_str() {
        "abusive" => "暴虐",
        "depressed" | "hopeless" => "绝望",
        "fearful" => "恐惧",
        "irrational" => "狂乱",
        "masochistic" => "自虐",
        "paranoid" => "偏执",
        "selfish" => "自私",
        "rapturous" => "狂喜",
        "refracted" => "折射",
        _ => trimmed,
    })
}

#[must_use]
pub(crate) fn virtue_zh<'a>(id: &'a str, loc: &LocalizationRef<'a>) -> Option<&'a str> {
    let trimmed = id.trim();
    if trimmed.is_empty() || trimmed.eq_ignore_ascii_case("nothing") {
        return None;
    }
    if let Some(zh) = loc.virtue_name(trimmed) {
        return Some(zh);
    }
    Some(match trimmed.to_ascii_lowercase().as_str() {
        "courageous" => "无畏",
        "focused" => "专注",
        "powerful" => "勇猛",
        "prosperous" => "兴盛",
        "stalwart" => "坚定",
        "vigorous" => "振奋",
        _ => trimmed,
    })
}

#[must_use]
pub(crate) fn horizon_zh(horizon: &str) -> &str {
    match horizon {
        "short_term" => "近期",
        "mid_term" => "中期",
        "long_term" => "远期",
        _ => horizon,
    }
}

/// Shared Chinese label for building upgrade trees (aligned with `web/src/format.ts`).
#[must_use]
pub(crate) fn building_upgrade_tree_zh<'a>(building_id: &str, tree: &'a str) -> &'a str {
    let key = tree.to_ascii_lowercase();
    if key == "cost" {
        return match building_id.to_ascii_lowercase().as_str() {
            "blacksmith" => "锻造折扣",
            "guild" => "学费折扣",
            "sanitarium" => "洗癖折扣",
            "nomad_wagon" => "售价折扣",
            "camping_trainer" => "扎营折扣",
            _ => "费用折扣",
        };
    }
    match key.as_str() {
        "numrecruits" => "马车网络",
        "rostersize" => "英雄兵舍",
        "upgraded_recruits" | "experienced_recruits" => "熟手招募",
        "skill_levels" => "导师水平",
        "weapon" => "武器工匠",
        "armour" => "护甲工匠",
        "slots" | "treatment" | "treatment_ward" => "病房席位",
        "disease" | "disease_slots" | "disease_ward" => "疾病病房",
        "disease_quirk_cost" | "medical_devices" => "医疗设备",
        "bar" => "吧台",
        "gambling" => "赌场",
        "brothel" => "妓院",
        "cloister" | "meditation" => "回廊(冥想)",
        "transept" | "prayer" => "布道厅(祈祷)",
        "penance" | "flagellation" => "忏悔室(苦修)",
        "numitems" => "货车容量",
        _ => tree,
    }
}

#[must_use]
pub(crate) fn quest_type_short_zh(qtype: &str) -> &str {
    match qtype.to_ascii_lowercase().as_str() {
        "cleanse" => "清理",
        "explore" => "探索",
        "kill_boss" => "首领",
        "gather" => "收集",
        "activate" | "inventory_activate" => "奇物",
        "plot_quest" => "主线",
        "tutorial" => "教学",
        _ => qtype,
    }
}

#[must_use]
pub(crate) fn truncate_chars(text: &str, max_chars: usize) -> String {
    let count = text.chars().count();
    if count <= max_chars {
        return text.to_owned();
    }
    let take = max_chars.saturating_sub(1);
    let prefix: String = text.chars().take(take).collect();
    format!("{prefix}…")
}

#[must_use]
pub(crate) fn game_mode_zh(mode: &str) -> &'static str {
    match mode.to_ascii_lowercase().as_str() {
        "radiant" => "光照",
        "new_game_plus" | "stygian" | "ngp" => "冥暗",
        "bloodmoon" => "血月",
        _ => "标准",
    }
}

#[must_use]
pub(crate) fn difficulty_zh(difficulty: u32) -> &'static str {
    match difficulty {
        0 | 1 => "学徒",
        3 => "老兵",
        5 => "冠军",
        6 => "极暗",
        _ => "特殊",
    }
}

#[must_use]
pub(crate) fn length_zh(length: u32) -> &'static str {
    match length {
        1 => "短",
        2 => "中",
        3 => "长",
        _ => "特长",
    }
}

/// Short 2-char Chinese label for a v2 Pareto `strategy_role` (used in `brief` and `inspect quests`).
#[must_use]
pub(crate) fn strategy_role_short_zh<'a>(role: &str, label_zh: &'a str) -> &'a str {
    match role.trim().to_ascii_lowercase().as_str() {
        "steady_progress" => "稳健",
        "cash_or_recovery" => "印钞",
        "high_reward_push" => "搏杀",
        "cautious_transition" => "过渡",
        "high_risk_recovery" => "止损",
        _ if !label_zh.trim().is_empty() => label_zh.trim(),
        _ => "稳健",
    }
}

/// Full Chinese display label for a v2 Pareto `strategy_role`.
#[must_use]
pub(crate) fn strategy_role_label_zh<'a>(role: &str, label_zh: &'a str) -> &'a str {
    if !label_zh.trim().is_empty() {
        return label_zh.trim();
    }
    match role.trim().to_ascii_lowercase().as_str() {
        "steady_progress" => "稳健推进",
        "cash_or_recovery" => "印钞休整",
        "high_reward_push" => "高回报搏杀",
        "cautious_transition" => "高危过渡",
        "high_risk_recovery" => "高压止损",
        _ => "稳健推进",
    }
}

/// Plain-Chinese label for `QuestRecommendation.recommended_provision_tier`.
#[must_use]
pub(crate) fn provision_tier_zh(tier: &str) -> &'static str {
    match tier.trim().to_ascii_lowercase().as_str() {
        "budget" => "省钱",
        "fallback" => "应急零补给",
        _ => "带足",
    }
}

/// Single-character Chinese hero class abbreviation for ultra-compact `brief` lines.
#[must_use]
pub(crate) fn class_short_zh(hero_class: &str, class_name_zh: &str) -> String {
    let known = match hero_class.trim().to_ascii_lowercase().as_str() {
        "crusader" => Some("十"),
        "highwayman" => Some("强"),
        "vestal" => Some("修"),
        "plague_doctor" => Some("瘟"),
        "bounty_hunter" => Some("赏"),
        "hellion" => Some("蛮"),
        "leper" => Some("麻"),
        "man_at_arms" => Some("重"),
        "occultist" => Some("秘"),
        "jester" => Some("丑"),
        "grave_robber" => Some("墓"),
        "arbalest" => Some("弩"),
        "houndmaster" => Some("犬"),
        "antiquarian" => Some("古"),
        "abomination" => Some("憎"),
        "shieldbreaker" => Some("盾"),
        "flagellant" => Some("苦"),
        "musketeer" => Some("火"),
        _ => None,
    };
    if let Some(short) = known {
        return short.to_owned();
    }
    class_name_zh
        .chars()
        .next()
        .map(|c| c.to_string())
        .unwrap_or_else(|| hero_class.to_owned())
}

/// Compact signed net cashflow formatter for low-token `brief` lines (e.g. `+3.3k`, `-800`).
#[must_use]
pub(crate) fn format_cashflow_short(gold: i32) -> String {
    let abs = gold.unsigned_abs();
    if abs >= 1000 {
        let sign = if gold < 0 { "-" } else { "+" };
        let k = f64::from(abs) / 1000.0;
        format!("{sign}{k:.1}k")
    } else if gold >= 0 {
        format!("+{gold}")
    } else {
        gold.to_string()
    }
}

/// Chinese display badge for `WarningItem.severity`.
#[must_use]
pub(crate) fn warning_severity_zh(severity: &str) -> &'static str {
    match severity.trim().to_ascii_lowercase().as_str() {
        "danger" | "error" | "critical" => "高危",
        "warn" | "warning" => "提示",
        _ => "信息",
    }
}

/// Chinese label for `TorchStrategy` wire strings (`radiant` / `dim` / `torchless`).
#[must_use]
pub(crate) fn torch_strategy_zh(strategy: &str) -> &str {
    match strategy.trim().to_ascii_lowercase().as_str() {
        "radiant" => "满亮",
        "dim" => "暗火",
        "torchless" => "无光",
        _ => strategy,
    }
}

#[must_use]
pub(crate) fn risk_level_zh(level: &str) -> &'static str {
    match level.to_ascii_lowercase().as_str() {
        "low" => "低",
        "high" => "高",
        _ => "中",
    }
}

#[must_use]
pub(crate) fn heirloom_zh(id: &str) -> &'static str {
    match id {
        "bust" => "雕",
        "portrait" => "画",
        "deed" => "契",
        "crest" => "纹",
        _ => "传家宝",
    }
}

#[must_use]
pub(crate) fn non_empty<'a>(val: &'a str, fallback: &'a str) -> &'a str {
    if val.trim().is_empty() {
        fallback
    } else {
        val
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn quest_type_short_zh_covers_inventory_activate() {
        assert_eq!(quest_type_short_zh("activate"), "奇物");
        assert_eq!(quest_type_short_zh("inventory_activate"), "奇物");
        assert_eq!(quest_type_short_zh("INVENTORY_ACTIVATE"), "奇物");
    }

    #[test]
    fn official_zh_dungeon_and_heirloom_short_labels() {
        let levels = BTreeMap::from([
            ("crypts".into(), 2),
            ("weald".into(), 1),
            ("warrens".into(), 3),
            ("cove".into(), 0),
        ]);
        assert_eq!(format_dungeon_levels(&levels), "遗2/荒1/兽3/湾0");
        assert_eq!(heirloom_zh("bust"), "雕");
        assert_eq!(heirloom_zh("portrait"), "画");
        assert_eq!(heirloom_zh("deed"), "契");
        assert_eq!(heirloom_zh("crest"), "纹");
    }

    #[test]
    fn game_mode_zh_supports_stygian_and_ngp_aliases() {
        assert_eq!(game_mode_zh("radiant"), "光照");
        assert_eq!(game_mode_zh("new_game_plus"), "冥暗");
        assert_eq!(game_mode_zh("stygian"), "冥暗");
        assert_eq!(game_mode_zh("Stygian"), "冥暗");
        assert_eq!(game_mode_zh("ngp"), "冥暗");
        assert_eq!(game_mode_zh("NGP"), "冥暗");
        assert_eq!(game_mode_zh("bloodmoon"), "血月");
        assert_eq!(game_mode_zh("base"), "标准");
    }

    #[test]
    fn provision_tier_and_strategy_roles_use_v2_plain_chinese() {
        assert_eq!(provision_tier_zh("steady"), "带足");
        assert_eq!(provision_tier_zh("budget"), "省钱");
        assert_eq!(provision_tier_zh("fallback"), "应急零补给");
        assert_eq!(strategy_role_short_zh("cautious_transition", ""), "过渡");
        assert_eq!(strategy_role_short_zh("high_risk_recovery", ""), "止损");
        assert_eq!(strategy_role_label_zh("cautious_transition", ""), "高危过渡");
        assert_eq!(strategy_role_label_zh("high_risk_recovery", ""), "高压止损");
        assert_eq!(class_short_zh("plague_doctor", "瘟疫医生"), "瘟");
        assert_eq!(class_short_zh("vestal", "修女"), "修");
    }
}
