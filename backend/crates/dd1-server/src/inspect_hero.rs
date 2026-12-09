use crate::inspect::{
    building_fallback_zh, hero_action_zh, hero_status_zh, join_or_none, InspectError, InspectResult,
};
use crate::labels::{affliction_zh, virtue_zh};
use crate::runtime::AdvisorBundle;
use dd1_gamedata::LocalizationRef;
use dd1_model::HeroSnapshot;
use std::collections::BTreeMap;
use std::fmt::Write as _;

pub(crate) fn inspect_hero(
    bundle: &AdvisorBundle,
    raw_id: &str,
) -> Result<InspectResult, InspectError> {
    let guid = raw_id
        .parse::<u32>()
        .map_err(|_| InspectError::NotFound(format!("英雄 GUID 须为数字，收到：`{raw_id}`")))?;

    let (hero, from_coach) = bundle
        .snapshot
        .roster
        .iter()
        .find(|h| h.guid == guid)
        .map(|h| (h, false))
        .or_else(|| {
            bundle
                .snapshot
                .stage_coach_recruits
                .iter()
                .find(|h| h.guid == guid)
                .map(|h| (h, true))
        })
        .ok_or_else(|| {
            InspectError::NotFound(format!("未找到 GUID={guid} 的在编英雄或马车新人"))
        })?;

    let loc = LocalizationRef::new(&bundle.gamedata.localization_zh);
    let md = format_hero_markdown(hero, from_coach, &loc, bundle);
    let data = build_hero_inspect_data(hero, from_coach, &loc, bundle);

    Ok(InspectResult {
        schema_version: dd1_model::SCHEMA_VERSION,
        kind: "hero".to_owned(),
        id: guid.to_string(),
        markdown: md,
        data,
    })
}

fn build_hero_inspect_data(
    hero: &HeroSnapshot,
    from_coach: bool,
    loc: &LocalizationRef<'_>,
    bundle: &AdvisorBundle,
) -> serde_json::Value {
    let (combat_skills, camping_skills, trinkets) = collect_hero_loadout_json(hero, loc);
    let quirk_descriptions: BTreeMap<&str, String> = hero
        .quirks
        .iter()
        .filter_map(|q| {
            loc.quirk_desc(&q.id)
                .map(|d| (q.id.as_str(), d.replace('\n', " ")))
        })
        .collect();

    let advice = &bundle.plan_state.plan.hamlet_advice;
    let management_advice = advice.hero_management.iter().find(|m| m.guid == hero.guid);
    let recruit_advice = advice.recruits.iter().find(|r| r.guid == hero.guid);
    let affliction_name_zh = hero
        .affliction_type_id
        .as_deref()
        .and_then(|id| affliction_zh(id, loc));
    let virtue_name_zh = hero
        .virtue_type_id
        .as_deref()
        .and_then(|id| virtue_zh(id, loc));

    serde_json::json!({
        "from_stage_coach": from_coach,
        "hero": hero,
        "affliction_name_zh": affliction_name_zh,
        "virtue_name_zh": virtue_name_zh,
        "combat_skills": combat_skills,
        "camping_skills": camping_skills,
        "trinkets": trinkets,
        "quirk_descriptions": quirk_descriptions,
        "management_advice": management_advice,
        "recruit_advice": recruit_advice,
    })
}

fn collect_hero_loadout_json(
    hero: &HeroSnapshot,
    loc: &LocalizationRef<'_>,
) -> (
    Vec<serde_json::Value>,
    Vec<serde_json::Value>,
    Vec<serde_json::Value>,
) {
    let combat_skills = hero
        .unlocked_combat_skills
        .iter()
        .map(|sid| {
            let level = hero.combat_skill_levels.get(sid).copied().unwrap_or(0) + 1;
            serde_json::json!({
                "id": sid,
                "name_zh": loc.combat_skill_name(&hero.hero_class, sid).unwrap_or(sid),
                "level": level,
                "selected": hero.selected_combat_skills.iter().any(|s| s == sid),
            })
        })
        .collect();
    let camping_skills = hero
        .unlocked_camping_skills
        .iter()
        .map(|sid| {
            serde_json::json!({
                "id": sid,
                "name_zh": loc.camping_skill_name(sid).unwrap_or(sid),
                "selected": hero.selected_camping_skills.iter().any(|s| s == sid),
            })
        })
        .collect();
    let trinkets = hero
        .trinkets
        .iter()
        .map(|tid| {
            serde_json::json!({
                "id": tid,
                "name_zh": loc.trinket_name(tid).unwrap_or(tid),
            })
        })
        .collect();
    (combat_skills, camping_skills, trinkets)
}

fn format_hero_markdown(
    hero: &HeroSnapshot,
    from_coach: bool,
    loc: &LocalizationRef<'_>,
    bundle: &AdvisorBundle,
) -> String {
    let mut out = String::with_capacity(512);
    let source_tag = if from_coach {
        "驿站马车待招"
    } else {
        "名册在编"
    };
    let _ = writeln!(
        out,
        "# 英雄 #{} {}（{} | {}）",
        hero.guid, hero.name, hero.class_name_zh, source_tag
    );
    let bldg = if hero.building_name.is_empty() {
        String::new()
    } else {
        format!(
            " @{}",
            loc.building_name(&hero.building_name)
                .unwrap_or_else(|| building_fallback_zh(&hero.building_name))
        )
    };
    let mind_state = format_mind_state(hero, loc);
    let _ = writeln!(
        out,
        "决心 Lv{}（XP {}，距升级差 {}）| 状态：{}{bldg}{mind_state}",
        hero.resolve_level,
        hero.resolve_xp,
        hero.xp_to_next,
        hero_status_zh(&hero.status)
    );
    let _ = writeln!(
        out,
        "生命 {:.0}/{:.0} | 压力 {:.0}/200 | 武器 Lv{} / 护甲 Lv{}",
        hero.hp,
        hero.max_hp,
        hero.stress,
        hero.weapon_rank + 1,
        hero.armour_rank + 1
    );

    write_hero_loadout(&mut out, hero, loc);
    write_hero_quirks_and_advice(&mut out, hero, loc, bundle);
    out
}

fn format_mind_state(hero: &HeroSnapshot, loc: &LocalizationRef<'_>) -> String {
    hero.affliction_type_id
        .as_deref()
        .and_then(|id| affliction_zh(id, loc))
        .map(|zh| format!(" | 折磨：{zh}（进教堂/酒馆休整 1 周即 100% 解除）"))
        .or_else(|| {
            hero.virtue_type_id
                .as_deref()
                .and_then(|id| virtue_zh(id, loc))
                .map(|zh| format!(" | 美德：{zh}"))
        })
        .unwrap_or_default()
}

fn write_hero_loadout(out: &mut String, hero: &HeroSnapshot, loc: &LocalizationRef<'_>) {
    let trinkets: Vec<String> = hero
        .trinkets
        .iter()
        .map(|tid| loc.trinket_name(tid).unwrap_or(tid).to_owned())
        .collect();
    let combat_sel = map_combat_skills_with_levels(hero, &hero.selected_combat_skills, loc);
    let combat_all = map_combat_skills_with_levels(hero, &hero.unlocked_combat_skills, loc);
    let camp_all: Vec<String> = hero
        .unlocked_camping_skills
        .iter()
        .map(|s| loc.camping_skill_name(s).unwrap_or(s).to_owned())
        .collect();

    let _ = writeln!(out, "已装备饰品：{}", join_or_none(&trinkets));
    let _ = writeln!(out, "已选战斗技：{}", join_or_none(&combat_sel));
    let _ = writeln!(out, "已解锁战斗技：{}", join_or_none(&combat_all));
    let _ = writeln!(out, "已解锁扎营技：{}", join_or_none(&camp_all));
}

fn write_hero_quirks_and_advice(
    out: &mut String,
    hero: &HeroSnapshot,
    loc: &LocalizationRef<'_>,
    bundle: &AdvisorBundle,
) {
    let _ = writeln!(out, "\n## 怪癖与疾病（{}）", hero.quirks.len());
    for q in &hero.quirks {
        let kind = if q.is_disease {
            "疾病"
        } else if q.is_positive {
            "正面"
        } else {
            "负面"
        };
        let lock = if q.is_locked { "[锁定]" } else { "" };
        let desc = loc
            .quirk_desc(&q.id)
            .map(|d| format!(" — {}", d.replace('\n', " ")))
            .unwrap_or_default();
        let _ = writeln!(out, "- [{kind}]{lock} {}{desc}", q.name_zh);
    }

    let advice = &bundle.plan_state.plan.hamlet_advice;
    if let Some(m) = advice.hero_management.iter().find(|m| m.guid == hero.guid) {
        let cost_note = if m.estimated_cost > 0 && !m.reason.contains(&m.estimated_cost.to_string())
        {
            format!("（预估 {} 金）", m.estimated_cost)
        } else {
            String::new()
        };
        let _ = writeln!(
            out,
            "\n## 军师处置建议\n- [{}] {}{cost_note}",
            hero_action_zh(&m.action),
            m.reason
        );
    }
    if let Some(r) = advice.recruits.iter().find(|r| r.guid == hero.guid) {
        let _ = writeln!(
            out,
            "\n## 招募评估\n- {}（{:.1}分）：{}",
            r.verdict,
            r.score,
            r.reasons.join("；")
        );
    }
}

fn map_combat_skills_with_levels(
    hero: &HeroSnapshot,
    ids: &[String],
    loc: &LocalizationRef<'_>,
) -> Vec<String> {
    ids.iter()
        .map(|s| {
            let name = loc.combat_skill_name(&hero.hero_class, s).unwrap_or(s);
            let lv = hero.combat_skill_levels.get(s).copied().unwrap_or(0) + 1;
            format!("{name}(Lv{lv})")
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn affliction_note_explains_one_week_town_cure_accurately() {
        let empty = BTreeMap::new();
        let loc = LocalizationRef::new(&empty);
        let hero = HeroSnapshot {
            affliction_type_id: Some("abusive".into()),
            ..Default::default()
        };
        let note = format_mind_state(&hero, &loc);
        assert!(note.contains("折磨：暴虐"));
        assert!(note.contains("进教堂/酒馆休整 1 周即 100% 解除"));
        assert!(!note.contains("清零压力"));
        assert!(!note.contains("修道院"));
    }
}
