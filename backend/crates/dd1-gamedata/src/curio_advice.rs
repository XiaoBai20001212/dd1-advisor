use crate::curio_barehand::evaluate_barehand;
use crate::localization::LocalizationTable;
use dd1_model::{
    CurioDef, CurioItemInteraction, CurioRecommendation, CurioResultEntry, EffectDef, QuirkDef,
};
use std::collections::BTreeMap;

/// Enrich a parsed `CurioDef` with Chinese name, recommended items, barehand risk, and trap warnings.
pub fn enrich_curio(
    curio: &mut CurioDef,
    loc: &LocalizationTable,
    effects: &BTreeMap<String, EffectDef>,
    quirks: &BTreeMap<String, QuirkDef>,
) {
    curio.name_zh = loc
        .curio_name(&curio.id)
        .or_else(|| curio_fallback_name_zh(&curio.id))
        .unwrap_or(&curio.display_name)
        .to_owned();

    let mut recommendations = Vec::new();
    let mut warnings = Vec::new();

    for interaction in &curio.item_interactions {
        classify_interaction(
            interaction,
            loc,
            effects,
            quirks,
            &mut recommendations,
            &mut warnings,
        );
    }

    let (risk, summary, barehand_warn) =
        evaluate_barehand(&curio.barehand_outcomes, effects, quirks);
    curio.barehand_risk = risk;
    curio.barehand_summary = summary;
    if let Some(warn) = barehand_warn {
        warnings.push(warn);
    }
    curio.recommended_interactions = recommendations;
    curio.warnings = warnings;
}

fn classify_interaction(
    inter: &CurioItemInteraction,
    loc: &LocalizationTable,
    effects: &BTreeMap<String, EffectDef>,
    quirks: &BTreeMap<String, QuirkDef>,
    recommendations: &mut Vec<CurioRecommendation>,
    warnings: &mut Vec<String>,
) {
    let item_zh = loc.supply_name(&inter.item_id).unwrap_or(&inter.item_id);

    if inter.result_type.eq_ignore_ascii_case("Summon") {
        let target_id = inter.results.first().map_or("", |r| r.value.as_str());
        let target_zh = summon_target_zh(target_id);
        warnings.push(format!(
            "高危警告：严禁随意使用{item_zh}，会直接召唤{target_zh}！"
        ));
        return;
    }

    if let Some(warning) = detect_trap_warning(inter, item_zh, loc, effects, quirks) {
        warnings.push(warning);
        return;
    }

    if inter.tracker_id == "nothing" {
        warnings.push(format!(
            "注意：使用{item_zh}存在损毁战利品/空手风险，优先使用更稳妥道具。"
        ));
        return;
    }

    recommendations.push(CurioRecommendation {
        item_id: inter.item_id.clone(),
        item_name_zh: item_zh.to_owned(),
        effect_summary: summarize_beneficial_interaction(inter, effects),
    });
}

fn detect_trap_warning(
    inter: &CurioItemInteraction,
    item_zh: &str,
    loc: &LocalizationTable,
    effects: &BTreeMap<String, EffectDef>,
    quirks: &BTreeMap<String, QuirkDef>,
) -> Option<String> {
    if inter.tracker_id == "stress" {
        let eff_name = inter.results.first().map_or("", |r| r.value.as_str());
        let stress = effects
            .get(eff_name)
            .and_then(|e| e.stress_amount)
            .unwrap_or(0.0);
        if stress > 0.0 {
            return Some(format!("严禁使用{item_zh}：直接 +{stress:.0} 压力！"));
        }
        return Some(format!("严禁使用{item_zh}：触发高额压力惩罚！"));
    }

    if inter.tracker_id == "quirk_neg" {
        let qid = inter.results.first().map_or("", |r| r.value.as_str());
        let qname = loc
            .quirk_name(qid)
            .or_else(|| quirks.get(qid).map(|q| q.id.as_str()))
            .unwrap_or(qid);
        return Some(format!(
            "避坑警告：使用{item_zh}会强制染上负面怪癖【{qname}】！"
        ));
    }

    if inter.tracker_id == "debuff" {
        let eff_name = inter.results.first().map_or("", |r| r.value.as_str());
        let desc = describe_curio_effect_zh(eff_name, effects, false);
        return Some(format!("避坑警告：使用{item_zh}会施加{desc}！"));
    }

    if inter.result_type.eq_ignore_ascii_case("Effect") {
        let eff_name = inter.results.first().map_or("", |r| r.value.as_str());
        if let Some(eff) = effects.get(eff_name) {
            if let Some(stress) = eff.stress_amount.filter(|&s| s >= 25.0) {
                return Some(format!("严禁使用{item_zh}：直接 +{stress:.0} 压力！"));
            }
        }
    }
    None
}

fn summarize_beneficial_interaction(
    inter: &CurioItemInteraction,
    effects: &BTreeMap<String, EffectDef>,
) -> String {
    match inter.tracker_id.as_str() {
        "loot" => format_loot_draws(&inter.results),
        "purge_neg" => "100% 清除 1 条负面怪癖".to_owned(),
        "quirk_pos" => "100% 获得正面怪癖".to_owned(),
        "heal_stress" | "heal_gen" | "torch_up" => {
            summarize_effect_results(&inter.results, effects, inter.tracker_id.as_str())
        }
        "buff" => {
            let eff = inter.results.first().map_or("", |r| r.value.as_str());
            describe_curio_effect_zh(eff, effects, true)
        }
        _ => match inter.result_type.to_ascii_lowercase().as_str() {
            "scouting" => "必定触发地牢侦察".to_owned(),
            "purge" => "100% 清除 1 条负面怪癖".to_owned(),
            "loot" => format_loot_draws(&inter.results),
            "effect" => {
                summarize_effect_results(&inter.results, effects, inter.tracker_id.as_str())
            }
            _ => "稳定正面收益".to_owned(),
        },
    }
}

fn format_loot_draws(results: &[CurioResultEntry]) -> String {
    if results.is_empty() {
        return "稳定战利品".to_owned();
    }
    let draws: Vec<String> = results
        .iter()
        .map(|r| {
            let label = translate_loot_code_zh(&r.value);
            format!("{label}×{}", r.weight_or_draws.round().max(1.0) as u32)
        })
        .collect();
    format!("稳定战利品（{}）", draws.join(" + "))
}

fn translate_loot_code_zh(code: &str) -> &str {
    match code {
        "A" => "任意战利品",
        "B" => "金币/宝石",
        "C" => "金币",
        "G" => "宝石",
        "H" => "传家宝",
        "J" | "JOURNALONLY" | "THANKS" => "日志残页",
        "P" => "食物",
        "S" => "补给品",
        "T" | "Tbase" => "饰品",
        "CH" => "金币/传家宝",
        "CS" => "金币/补给",
        "CT" => "金币/饰品",
        "GH" => "宝石/传家宝",
        "GT" => "宝石/饰品",
        "SC" => "补给/金币",
        "COLLECTOR" => "收藏家宝藏",
        "T_ANCESTOR" => "先祖饰品",
        "T_INCURSIONSACK" => "高级饰品",
        "TORCHONLY" => "火把",
        "SHOVELONLY" => "铁铲",
        "KEYONLY" => "万能钥匙",
        "HOLYONLY" => "圣水",
        "PEW" => "遗物宝石",
        "ANTIQ" => "古董商文物",
        other => other,
    }
}

fn summarize_effect_results(
    results: &[CurioResultEntry],
    effects: &BTreeMap<String, EffectDef>,
    tracker_id: &str,
) -> String {
    if results.len() == 1 {
        if let Some(eff) = effects.get(&results[0].value) {
            let parts = describe_effect_components(eff);
            if !parts.is_empty() {
                return format!("稳定{}", parts.join("、"));
            }
        }
    } else if results.len() > 1 {
        let total_w: f64 = results.iter().map(|r| r.weight_or_draws.max(0.0)).sum();
        let mut branches = Vec::new();
        for r in results {
            let desc = effects
                .get(&r.value)
                .map(describe_effect_components)
                .filter(|p| !p.is_empty())
                .map(|p| p.join("、"))
                .unwrap_or_else(|| describe_curio_effect_zh(&r.value, effects, true));
            if total_w > 0.0 {
                let pct = (r.weight_or_draws / total_w) * 100.0;
                branches.push(format!("{pct:.0}% {desc}"));
            } else {
                branches.push(desc);
            }
        }
        if !branches.is_empty() {
            return branches.join(" / ");
        }
    }

    match tracker_id {
        "heal_stress" => "稳定减压".to_owned(),
        "torch_up" => "大幅恢复火把光照".to_owned(),
        "heal_gen" => "恢复生命或减压".to_owned(),
        _ => "稳定正面收益".to_owned(),
    }
}

fn describe_effect_components(eff: &EffectDef) -> Vec<String> {
    let mut parts = Vec::new();
    if let Some(h) = eff.heal.filter(|&v| v > 0) {
        parts.push(format!("回血 {h}"));
    }
    if let Some(s) = eff.stress_heal.filter(|&v| v > 0.0) {
        parts.push(format!("减压 {s:.0}"));
    }
    if eff.cure {
        parts.push("清除流血/腐蚀".to_owned());
    } else {
        if eff.cure_bleed {
            parts.push("清除流血".to_owned());
        }
        if eff.cure_poison {
            parts.push("清除腐蚀".to_owned());
        }
    }
    if let Some(delta) = eff.torch_delta.filter(|&v| v != 0) {
        parts.push(format!("光照 {delta:+}"));
    }
    collect_stat_modifiers(eff, &mut parts);
    parts
}

fn collect_stat_modifiers(eff: &EffectDef, parts: &mut Vec<String>) {
    if let Some(dmg) = eff
        .damage_high_multiply
        .or(eff.damage_low_multiply)
        .filter(|v| v.abs() > 1e-6)
    {
        parts.push(format!("伤害 {:+.0}%", dmg * 100.0));
    }
    if let Some(def) = eff
        .stat_deltas
        .get("defense_rating_add")
        .copied()
        .filter(|v| v.abs() > 1e-6)
    {
        parts.push(format!("闪避 {:+.0}", def * 100.0));
    }
    if let Some(atk) = eff
        .stat_deltas
        .get("attack_rating_add")
        .copied()
        .filter(|v| v.abs() > 1e-6)
    {
        parts.push(format!("精准 {:+.0}", atk * 100.0));
    }
    if let Some(spd) = eff
        .stat_deltas
        .get("speed_rating_add")
        .or_else(|| eff.stat_deltas.get("speed_rating"))
        .copied()
        .filter(|v| v.abs() > 1e-6)
    {
        parts.push(format!("速度 {:+.0}", spd));
    }
    if let Some(crit) = eff
        .stat_deltas
        .get("crit_chance_add")
        .or_else(|| eff.stat_deltas.get("critical_rating"))
        .copied()
        .filter(|v| v.abs() > 1e-6)
    {
        parts.push(format!("暴击 {:+.0}%", crit * 100.0));
    }
    if let Some(prot) = eff
        .stat_deltas
        .get("protection_rating_add")
        .copied()
        .filter(|v| v.abs() > 1e-6)
    {
        parts.push(format!("防御 {:+.0}%", prot * 100.0));
    }
}

fn curio_fallback_name_zh(id: &str) -> Option<&'static str> {
    match id {
        "crate" => Some("板条箱"),
        "discarded_pack" => Some("遗弃的包裹"),
        "incursion_knapsack" => Some("抢来的背包"),
        "sack" => Some("麻袋"),
        "sconce" => Some("壁灯/烛台"),
        "ancestors_knapsack" => Some("先祖的背包"),
        "thanks_chest" => Some("感谢宝箱"),
        "tutorial_food" => Some("教学食物"),
        "tutorial_holy" => Some("教学圣水"),
        "tutorial_key" => Some("教学钥匙"),
        "tutorial_shovel" => Some("教学铁铲"),
        _ => None,
    }
}

fn summon_target_zh(target_id: &str) -> &'static str {
    let lower = target_id.to_ascii_lowercase();
    if lower.contains("shambler") {
        "蹒跚者 Boss"
    } else if lower.contains("collector") {
        "收藏家 Boss"
    } else {
        "强力隐藏 Boss"
    }
}

fn describe_curio_effect_zh(
    eff_name: &str,
    effects: &BTreeMap<String, EffectDef>,
    is_buff: bool,
) -> String {
    if let Some(eff) = effects.get(eff_name) {
        let parts = describe_effect_components(eff);
        if !parts.is_empty() {
            let prefix = if is_buff {
                "强力战斗增益"
            } else {
                "负面减益"
            };
            return format!("{prefix}（{}）", parts.join("、"));
        }
    }

    match eff_name {
        "Curio Damage BuffStrong" => "强力伤害增益（伤害 +30%）".to_owned(),
        "Fish Idol Damage Buff Small" => "伤害增益（伤害 +18%）".to_owned(),
        "Oyster Dodge Buff" => "闪避增益（闪避 +25）".to_owned(),
        "UnnamedCurse" => "诅咒减益（闪避 -20）".to_owned(),
        _ if is_buff => "强力战斗增益".to_owned(),
        _ => "负面减益".to_owned(),
    }
}
