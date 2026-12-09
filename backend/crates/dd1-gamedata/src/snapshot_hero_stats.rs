use crate::localization::LocalizationRef;
use dd1_dson::DsonValue;
use dd1_model::{GameData, HeroQuirk, UnknownFieldNote};

pub(crate) fn extract_hero_trinkets(
    guid: u32,
    obj: &DsonValue,
    source_file: &str,
    gamedata: &GameData,
    unknown: &mut Vec<UnknownFieldNote>,
) -> Vec<String> {
    let trinkets: Vec<String> = obj
        .get_path(&["trinkets", "items"])
        .and_then(DsonValue::entries)
        .map(|entries| {
            entries
                .iter()
                .filter_map(|(_, item)| {
                    item.get("id")
                        .and_then(DsonValue::as_str)
                        .filter(|id| !id.is_empty())
                        .map(str::to_owned)
                })
                .collect()
        })
        .unwrap_or_default();

    for tid in &trinkets {
        if !gamedata.trinkets.contains_key(tid) {
            unknown.push(UnknownFieldNote {
                source_file: source_file.to_owned(),
                path: format!("hero[{guid}]/trinkets/{tid}"),
                detail: format!("英雄装备未知饰品 ID：{tid}"),
            });
        }
    }
    trinkets
}

pub(crate) fn extract_hero_quirks(
    guid: u32,
    obj: &DsonValue,
    source_file: &str,
    gamedata: &GameData,
    loc: &LocalizationRef<'_>,
    unknown: &mut Vec<UnknownFieldNote>,
) -> Vec<HeroQuirk> {
    let Some(entries) = obj.get("quirks").and_then(DsonValue::entries) else {
        return Vec::new();
    };
    let mut quirks = Vec::with_capacity(entries.len());
    for (id, meta) in entries {
        let def = gamedata.quirks.get(id);
        if def.is_none() {
            unknown.push(UnknownFieldNote {
                source_file: source_file.to_owned(),
                path: format!("hero[{guid}]/quirks/{id}"),
                detail: format!("未知怪癖/疾病 ID：{id}"),
            });
        }
        quirks.push(HeroQuirk {
            id: id.clone(),
            name_zh: loc.quirk_name(id).unwrap_or(id).to_owned(),
            is_positive: def.is_some_and(|d| d.is_positive),
            is_disease: def.is_some_and(|d| d.is_disease),
            is_locked: meta
                .get("is_locked")
                .and_then(DsonValue::as_bool)
                .unwrap_or(false),
            is_new: meta
                .get("is_new")
                .and_then(DsonValue::as_bool)
                .unwrap_or(false),
        });
    }
    quirks
}

pub(crate) fn compute_hero_hp_bounds(
    hero_class: &str,
    armour_rank: u32,
    current_hp: f32,
    quirks: &[HeroQuirk],
    trinkets: &[String],
    gamedata: &GameData,
) -> (f32, f32) {
    let base_max_hp = gamedata
        .heroes
        .get(hero_class)
        .and_then(|h| {
            h.armours
                .iter()
                .find(|a| a.rank == armour_rank)
                .or_else(|| h.armours.first())
        })
        .map_or(current_hp, |a| a.hp as f32);

    let mut mult = 1.0_f64;
    let mut add = 0.0_f64;
    for q in quirks {
        if let Some(def) = gamedata.quirks.get(&q.id) {
            apply_always_max_hp_buffs(&def.buffs, gamedata, &mut mult, &mut add);
        }
    }
    for tid in trinkets {
        if let Some(def) = gamedata.trinkets.get(tid) {
            apply_always_max_hp_buffs(&def.buffs, gamedata, &mut mult, &mut add);
        }
    }
    // Preserve exact floating-point max HP without `.round()` so e.g. 19.8/19.8 is not misread as injured.
    let computed = ((f64::from(base_max_hp) * mult) + add).max(1.0) as f32;
    (base_max_hp, computed.max(current_hp))
}

fn apply_always_max_hp_buffs(
    buff_ids: &[String],
    gamedata: &GameData,
    mult: &mut f64,
    add: &mut f64,
) {
    for bid in buff_ids {
        let Some(buff) = gamedata.buffs.get(bid) else {
            continue;
        };
        if buff.is_false_rule || buff.rule_type != "always" || buff.stat_sub_type != "max_hp" {
            continue;
        }
        if buff.stat_type == "combat_stat_multiply" {
            *mult += buff.amount;
        } else if buff.stat_type == "combat_stat_add" {
            *add += buff.amount;
        }
    }
}

pub(crate) fn compute_resolve_level(xp: u32, thresholds: &[u32]) -> (u32, u32) {
    if thresholds.is_empty() {
        return (0, 0);
    }
    let mut level = 0usize;
    for (idx, &threshold) in thresholds.iter().enumerate() {
        if xp >= threshold {
            level = idx;
        } else {
            break;
        }
    }
    let xp_to_next = thresholds
        .get(level + 1)
        .map_or(0, |&next| next.saturating_sub(xp));
    (level as u32, xp_to_next)
}
