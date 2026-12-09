use crate::brief_quirks::format_hero_quirks;
use crate::inspect::{
    building_fallback_zh, hero_status_zh, join_or_none, quest_type_zh, InspectResult,
};
use crate::labels::{
    affliction_zh, difficulty_zh, format_cashflow_short, heirloom_zh, length_zh,
    strategy_role_short_zh, virtue_zh,
};
use crate::runtime::AdvisorBundle;
use dd1_gamedata::LocalizationRef;
use dd1_model::{HeroSnapshot, SCHEMA_VERSION};
use std::fmt::Write as _;

/// `inspect roster` — full roster table with living/inactive split and stage-coach summary.
pub(crate) fn inspect_roster(bundle: &AdvisorBundle) -> InspectResult {
    let loc = LocalizationRef::new(&bundle.gamedata.localization_zh);
    let mut living = bundle.living_heroes();
    living.sort_by(|a, b| {
        b.resolve_level
            .cmp(&a.resolve_level)
            .then_with(|| a.stress.total_cmp(&b.stress))
            .then_with(|| a.guid.cmp(&b.guid))
    });
    let inactive: Vec<&HeroSnapshot> = bundle
        .snapshot
        .roster
        .iter()
        .filter(|h| !h.is_living())
        .collect();

    let mut out = String::with_capacity(1024);
    let _ = writeln!(
        out,
        "# 庄园英雄全表（存活 {} / 阵亡或失踪 {} / 马车待招 {}）",
        living.len(),
        inactive.len(),
        bundle.snapshot.stage_coach_recruits.len()
    );

    out.push_str("\n## 存活在编英雄\n");
    if living.is_empty() {
        out.push_str("- 暂无存活在编英雄\n");
    } else {
        for hero in &living {
            write_roster_row(&mut out, hero, &loc, bundle);
        }
    }

    if !inactive.is_empty() {
        let _ = writeln!(out, "\n## 阵亡/失踪/非激活（{}）", inactive.len());
        for hero in &inactive {
            let status = hero_status_zh(&hero.status);
            let _ = writeln!(
                out,
                "- #{} {}（{}）Lv{} [{status}]",
                hero.guid, hero.name, hero.class_name_zh, hero.resolve_level
            );
        }
    }

    if !bundle.snapshot.stage_coach_recruits.is_empty() {
        let _ = writeln!(
            out,
            "\n## 驿站马车待招（{}）",
            bundle.snapshot.stage_coach_recruits.len()
        );
        for recruit in &bundle.snapshot.stage_coach_recruits {
            let hl = bundle
                .plan_state
                .plan
                .hero_quirk_highlights
                .get(&recruit.guid)
                .map(Vec::as_slice);
            let quirks = format_hero_quirks(recruit, hl, bundle.snapshot.in_raid, &bundle.gamedata);
            let _ = writeln!(
                out,
                "- #{} {}（{}）Lv{}{quirks}",
                recruit.guid, recruit.name, recruit.class_name_zh, recruit.resolve_level
            );
        }
    }

    InspectResult {
        schema_version: SCHEMA_VERSION,
        kind: "roster".to_owned(),
        id: "all".to_owned(),
        markdown: out,
        data: serde_json::json!({
            "living_count": living.len(),
            "inactive_count": inactive.len(),
            "living": living,
            "inactive": inactive,
            "stage_coach_recruits": bundle.snapshot.stage_coach_recruits,
        }),
    }
}

/// `inspect quests` — complete list of available quests for the current week.
pub(crate) fn inspect_quests(bundle: &AdvisorBundle) -> InspectResult {
    let loc = LocalizationRef::new(&bundle.gamedata.localization_zh);
    let mut quests: Vec<_> = bundle.snapshot.quests.iter().collect();
    quests.sort_by_key(|q| q.index);

    let mut out = String::with_capacity(1024);
    let _ = writeln!(
        out,
        "# 本周可选副本全览（第 {} 周，共 {} 个）",
        bundle.snapshot.week,
        quests.len()
    );
    if quests.is_empty() {
        out.push_str("- 当前无可选副本（可能仍在大路教学或副本进行中）\n");
    } else {
        for q in &quests {
            let plot = if q.is_plot_quest {
                " [剧情/首领]"
            } else {
                ""
            };
            let heirlooms: Vec<String> = q
                .rewards
                .heirlooms
                .iter()
                .map(|(k, v)| format!("{v}{}", heirloom_zh(k)))
                .collect();
            let trinkets: Vec<String> = q
                .rewards
                .trinkets
                .iter()
                .map(|t| loc.trinket_name(t).unwrap_or(t).to_owned())
                .collect();
            let rank_note = bundle
                .plan_state
                .plan
                .quest_recommendations
                .iter()
                .find(|r| r.quest_index == q.index || r.quest_id == q.id)
                .map(|r| {
                    let pm = &r.physics_metrics;
                    format!(
                        " | 推荐#{}[{}] 先{:.0}% 折{:.0}% 门{:.0}% 赚{}",
                        r.rank,
                        strategy_role_short_zh(&r.strategy_role, &r.strategy_label_zh),
                        pm.t1_suppression_pct,
                        pm.affliction_risk_pct,
                        pm.deaths_door_risk_pct,
                        format_cashflow_short(pm.expected_net_cashflow)
                    )
                })
                .unwrap_or_default();
            let _ = writeln!(
                out,
                "- #{} {}{plot}（{}·{}·{} | XP+{}）奖励：{}金 / 传家宝:{} / 饰品:{}{rank_note}",
                q.index,
                q.dungeon_name_zh,
                difficulty_zh(q.difficulty),
                length_zh(q.length),
                quest_type_zh(&q.quest_type),
                q.resolve_xp,
                q.rewards.gold,
                join_or_none(&heirlooms),
                join_or_none(&trinkets)
            );
        }
    }

    InspectResult {
        schema_version: SCHEMA_VERSION,
        kind: "quests".to_owned(),
        id: "all".to_owned(),
        markdown: out,
        data: serde_json::json!({
            "week": bundle.snapshot.week,
            "count": quests.len(),
            "quests": quests,
        }),
    }
}

fn write_roster_row(
    out: &mut String,
    hero: &HeroSnapshot,
    loc: &LocalizationRef<'_>,
    bundle: &AdvisorBundle,
) {
    let bldg = if hero.building_name.is_empty() {
        String::new()
    } else {
        format!(
            "@{}",
            loc.building_name(&hero.building_name)
                .unwrap_or_else(|| building_fallback_zh(&hero.building_name))
        )
    };
    let mind_mark = hero
        .affliction_type_id
        .as_deref()
        .and_then(|id| affliction_zh(id, loc))
        .map(|zh| format!(" [折:{zh}]"))
        .or_else(|| {
            hero.virtue_type_id
                .as_deref()
                .and_then(|id| virtue_zh(id, loc))
                .map(|zh| format!(" [德:{zh}]"))
        })
        .unwrap_or_default();
    let trinkets: Vec<String> = hero
        .trinkets
        .iter()
        .map(|tid| loc.trinket_name(tid).unwrap_or(tid).to_owned())
        .collect();
    let trinket_part = if trinkets.is_empty() {
        String::new()
    } else {
        format!(" | 饰:{}", trinkets.join("、"))
    };
    let hl = bundle
        .plan_state
        .plan
        .hero_quirk_highlights
        .get(&hero.guid)
        .map(Vec::as_slice);
    let quirks = format_hero_quirks(hero, hl, bundle.snapshot.in_raid, &bundle.gamedata);
    let _ = writeln!(
        out,
        "- #{} {}（{}）Lv{} 武Lv{}/甲Lv{} 血{:.0}/{:.0} 压{:.0}{mind_mark} [{}{bldg}]{trinket_part}{quirks}",
        hero.guid,
        hero.name,
        hero.class_name_zh,
        hero.resolve_level,
        hero.weapon_rank + 1,
        hero.armour_rank + 1,
        hero.hp,
        hero.max_hp,
        hero.stress,
        hero_status_zh(&hero.status),
    );
}
