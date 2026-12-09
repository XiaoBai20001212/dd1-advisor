use crate::display_labels::build_hero_view_meta;
use crate::inspect::{hero_action_zh, InspectResult};
use crate::labels::{
    building_upgrade_tree_zh, format_dungeon_levels, horizon_zh, town_event_label,
};
use crate::runtime::AdvisorBundle;
use dd1_gamedata::LocalizationRef;
use dd1_model::{BuildingSnapshot, SCHEMA_VERSION};
use std::fmt::Write as _;

/// `inspect hamlet` — buildings, town event, dungeon levels, and full Hamlet strategic advice.
pub(crate) fn inspect_hamlet(bundle: &AdvisorBundle) -> InspectResult {
    let snap = &bundle.snapshot;
    let advice = &bundle.plan_state.plan.hamlet_advice;
    let mut out = String::with_capacity(1024);

    let _ = writeln!(
        out,
        "# 庄园经营全览 — {} 第 {} 周",
        if snap.estate_name.trim().is_empty() {
            "庄园"
        } else {
            snap.estate_name.as_str()
        },
        snap.week
    );
    let w = &snap.wallet;
    let _ = writeln!(
        out,
        "资产：{}金 | {}雕 {}画 {}契 {}纹 | 已完成 {} 局",
        w.gold, w.bust, w.portrait, w.deed, w.crest, snap.total_quests_finished
    );
    if let Some(ev) = &snap.town_event {
        let _ = writeln!(
            out,
            "本周城镇事件：{}",
            town_event_label(&ev.id, &ev.name_zh)
        );
    }
    let levels = format_dungeon_levels(&snap.dungeon_levels);
    if !levels.is_empty() {
        let _ = writeln!(out, "各区域等级：{levels}");
    }

    let hero_meta = build_hero_view_meta(bundle);
    write_hamlet_buildings(&mut out, &snap.buildings);
    write_hamlet_advice_sections(&mut out, bundle, &hero_meta);

    InspectResult {
        schema_version: SCHEMA_VERSION,
        kind: "hamlet".to_owned(),
        id: "all".to_owned(),
        markdown: out,
        data: serde_json::json!({
            "wallet": snap.wallet,
            "town_event": snap.town_event,
            "dungeon_levels": snap.dungeon_levels,
            "buildings": snap.buildings,
            "budget_summary": &bundle.plan_state.plan.budget_summary,
            "deferred_or_skipped": &bundle.plan_state.plan.budget_summary.deferred_or_skipped,
            "hamlet_advice": advice,
            "hero_meta": hero_meta,
        }),
    }
}

fn write_hamlet_buildings(out: &mut String, buildings: &[BuildingSnapshot]) {
    out.push_str("\n## 城镇建筑与升级\n");
    for b in buildings {
        if matches!(b.id.as_str(), "arena" | "circus" | "graveyard" | "statue") {
            continue;
        }
        if !b.unlocked {
            let hint = if b.unlock_hint.is_empty() {
                "尚未解锁".to_owned()
            } else {
                b.unlock_hint.clone()
            };
            let _ = writeln!(out, "- {}：未解锁（{hint}）", b.name_zh);
            continue;
        }
        let ups: Vec<String> = b
            .upgrades
            .iter()
            .map(|(k, v)| format!("{} Lv{v}", building_upgrade_tree_zh(&b.id, k)))
            .collect();
        let detail = if ups.is_empty() {
            "已解锁".to_owned()
        } else {
            ups.join(" / ")
        };
        let _ = writeln!(out, "- {}：{detail}", b.name_zh);
    }
}

fn write_hamlet_advice_sections(
    out: &mut String,
    bundle: &AdvisorBundle,
    hero_meta: &std::collections::BTreeMap<u32, crate::display_labels::HeroViewMeta>,
) {
    let advice = &bundle.plan_state.plan.hamlet_advice;
    let loc = LocalizationRef::new(&bundle.gamedata.localization_zh);
    if !advice.past_trend_summary.is_empty() {
        let _ = writeln!(out, "\n## 趋势复盘\n- {}", advice.past_trend_summary);
    }
    if !advice.building_priorities.is_empty() {
        out.push_str("\n## 建筑升级建议\n");
        for bp in &advice.building_priorities {
            let status = if bp.affordable_now {
                "可立即升级"
            } else {
                "传家宝暂缺"
            };
            let _ = writeln!(out, "- {} [{}]：{}", bp.name_zh, status, bp.reason);
        }
    }
    if !advice.nomad_trinket_advice.is_empty() {
        out.push_str("\n## 游牧民货车评估\n");
        for item in &advice.nomad_trinket_advice {
            let name = loc
                .trinket_name(&item.trinket_id)
                .unwrap_or(&item.trinket_id);
            let verdict = match item.decision.as_str() {
                "buy" => "推荐购买",
                "skip_budget_focus" => "优先保预算",
                _ => "性价比偏低",
            };
            let _ = writeln!(out, "- {name} [{verdict}]：{}", item.plain_reason_zh);
        }
    }
    let deferred = &bundle.plan_state.plan.budget_summary.deferred_or_skipped;
    if !deferred.is_empty() {
        out.push_str("\n## 暂缓或放弃事项\n");
        for item in deferred {
            let tag = deferred_decision_zh(&item.decision);
            let _ = writeln!(out, "- {} [{tag}]：{}", item.title_zh, item.plain_reason_zh);
        }
    }
    if !advice.recruits.is_empty() {
        out.push_str("\n## 招募评估\n");
        for rec in &advice.recruits {
            let _ = writeln!(
                out,
                "- #{} {}（{}，{:.0}分）：{} — {}",
                rec.guid,
                rec.name,
                rec.class_name_zh,
                rec.score,
                rec.verdict,
                rec.reasons.join("；")
            );
        }
    }
    if !advice.hero_management.is_empty() {
        out.push_str("\n## 英雄处置建议\n");
        for hm in &advice.hero_management {
            let action_label = hero_meta
                .get(&hm.guid)
                .and_then(|m| m.action_zh.as_deref())
                .unwrap_or_else(|| hero_action_zh(&hm.action));
            let _ = writeln!(
                out,
                "- #{} {} [{action_label}]：{}",
                hm.guid, hm.name, hm.reason
            );
        }
    }
    let tracker = &advice.endgame_roster_tracker;
    if tracker.target_lv6_count > 0 || !tracker.role_gaps.is_empty() {
        let _ = writeln!(
            out,
            "\n## 终局梯队追踪（Lv5+：{}/{}）",
            tracker.current_lv5_plus, tracker.target_lv6_count
        );
        for gap in &tracker.role_gaps {
            let _ = writeln!(
                out,
                "- {}：{}/{} — {}",
                gap.role, gap.current, gap.target, gap.note
            );
        }
    }
    if !advice.horizon_warnings.is_empty() {
        out.push_str("\n## 阶段预警\n");
        for w in &advice.horizon_warnings {
            let _ = writeln!(
                out,
                "- [{}] {}：{}",
                horizon_zh(&w.horizon),
                w.title,
                w.detail
            );
        }
    }
}

fn deferred_decision_zh(decision: &str) -> &'static str {
    match decision.trim().to_ascii_lowercase().as_str() {
        "defer_next_week" => "顺延下周",
        "skip_budget_focus" => "优先保预算",
        "skip_low_roi" => "性价比偏低",
        "skip_town_spending" => "跳过城镇花销",
        "skip_banned" | "banned" => "试算跳过",
        _ => "暂缓",
    }
}
