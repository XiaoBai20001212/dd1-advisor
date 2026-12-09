use crate::localization::LocalizationRef;
use crate::snapshot_hero_stats::{
    compute_hero_hp_bounds, compute_resolve_level, extract_hero_quirks, extract_hero_trinkets,
};
use crate::snapshot_upgrades::{push_unique_str, BuildingOccupancy, DecodedUpgrades};
use dd1_dson::DsonValue;
use dd1_model::{GameData, HeroSnapshot, UnknownFieldNote};
use std::collections::BTreeMap;

/// Decode all rostered heroes from `persist.roster.json` (handling nested `raw_data` DSON).
pub(crate) fn decode_roster_heroes(
    roster_root: Option<&DsonValue>,
    gamedata: &GameData,
    loc: &LocalizationRef<'_>,
    upgrades: &DecodedUpgrades,
    occupancy: &BTreeMap<u32, BuildingOccupancy>,
    resolve_thresholds: &[u32],
    unknown: &mut Vec<UnknownFieldNote>,
) -> Vec<HeroSnapshot> {
    let Some(heroes) = roster_root
        .and_then(|v| v.get("heroes"))
        .and_then(DsonValue::entries)
    else {
        return Vec::new();
    };

    let mut out = Vec::with_capacity(heroes.len());
    for (guid_str, entry) in heroes {
        let guid = guid_str.parse::<u32>().unwrap_or(0);
        let hero_obj = entry
            .get_path(&["hero_file_data", "raw_data"])
            .unwrap_or(entry);
        out.push(decode_hero_object(
            guid,
            hero_obj,
            "persist.roster.json",
            gamedata,
            loc,
            upgrades,
            occupancy,
            resolve_thresholds,
            unknown,
        ));
    }
    out.sort_by_key(|h| h.guid);
    out
}

/// Decode Stage Coach recruits from `persist.town.json` (inline expanded objects, NOT nested DSON).
pub(crate) fn decode_stage_coach_recruits(
    town_root: Option<&DsonValue>,
    gamedata: &GameData,
    loc: &LocalizationRef<'_>,
    upgrades: &DecodedUpgrades,
    resolve_thresholds: &[u32],
    unknown: &mut Vec<UnknownFieldNote>,
) -> Vec<HeroSnapshot> {
    let Some(generated) = town_root
        .and_then(|v| {
            v.get_path(&[
                "buildings",
                "stage_coach",
                "store",
                "hero_recruit",
                "generated",
            ])
        })
        .and_then(DsonValue::entries)
    else {
        return Vec::new();
    };

    let empty_occ = BTreeMap::new();
    let mut out = Vec::with_capacity(generated.len());
    for (guid_str, hero_obj) in generated {
        let guid = guid_str.parse::<u32>().unwrap_or(0);
        out.push(decode_hero_object(
            guid,
            hero_obj,
            "persist.town.json",
            gamedata,
            loc,
            upgrades,
            &empty_occ,
            resolve_thresholds,
            unknown,
        ));
    }
    out.sort_by_key(|h| h.guid);
    out
}

#[allow(clippy::too_many_arguments)]
fn decode_hero_object(
    guid: u32,
    obj: &DsonValue,
    source_file: &str,
    gamedata: &GameData,
    loc: &LocalizationRef<'_>,
    upgrades: &DecodedUpgrades,
    occupancy: &BTreeMap<u32, BuildingOccupancy>,
    resolve_thresholds: &[u32],
    unknown: &mut Vec<UnknownFieldNote>,
) -> HeroSnapshot {
    let hero_class = obj
        .get("heroClass")
        .and_then(DsonValue::as_str)
        .unwrap_or("")
        .to_owned();
    if !hero_class.is_empty() && !gamedata.heroes.contains_key(&hero_class) {
        unknown.push(UnknownFieldNote {
            source_file: source_file.to_owned(),
            path: format!("hero[{guid}]/heroClass"),
            detail: format!("未知英雄职业：{hero_class}"),
        });
    }

    let name = extract_hero_name(obj, loc);
    let class_name_zh = loc.hero_name(&hero_class).unwrap_or(&hero_class).to_owned();
    let resolve_xp = read_non_neg_u32(obj, "resolveXp");
    let (resolve_level, xp_to_next) = compute_resolve_level(resolve_xp, resolve_thresholds);
    let (status, building_name, activity_id) =
        extract_hero_status(guid, obj, source_file, occupancy, unknown);

    let weapon_rank = read_non_neg_u32(obj, "weapon_rank");
    let armour_rank = read_non_neg_u32(obj, "armour_rank");
    let hp = obj
        .get_path(&["actor", "current_hp"])
        .and_then(DsonValue::as_f32)
        .unwrap_or(0.0);
    let stress = obj
        .get("m_Stress")
        .or_else(|| obj.get("stress"))
        .and_then(DsonValue::as_f32)
        .unwrap_or(0.0);

    let dd_quests_completed = read_non_neg_u32(obj, "number_of_successful_darkest_dungeon_quests");
    let affliction_type_id = read_opt_non_empty_str(obj, "affliction_type_id");
    let virtue_type_id = read_opt_non_empty_str(obj, "virtue_type_id");

    let (
        unlocked_combat_skills,
        combat_skill_levels,
        selected_combat_skills,
        unlocked_camping_skills,
        selected_camping_skills,
    ) = extract_hero_skills(guid, obj, upgrades);

    let trinkets = extract_hero_trinkets(guid, obj, source_file, gamedata, unknown);
    let quirks = extract_hero_quirks(guid, obj, source_file, gamedata, loc, unknown);
    let (base_max_hp, max_hp) =
        compute_hero_hp_bounds(&hero_class, armour_rank, hp, &quirks, &trinkets, gamedata);

    HeroSnapshot {
        guid,
        name,
        hero_class,
        class_name_zh,
        resolve_level,
        resolve_xp,
        xp_to_next,
        status,
        building_name,
        activity_id,
        hp,
        base_max_hp,
        max_hp,
        stress,
        weapon_rank,
        armour_rank,
        dd_quests_completed,
        affliction_type_id,
        virtue_type_id,
        unlocked_combat_skills,
        combat_skill_levels,
        selected_combat_skills,
        unlocked_camping_skills,
        selected_camping_skills,
        trinkets,
        quirks,
    }
}

type HeroSkillsTuple = (
    Vec<String>,
    BTreeMap<String, u32>,
    Vec<String>,
    Vec<String>,
    Vec<String>,
);

fn extract_hero_skills(guid: u32, obj: &DsonValue, upgrades: &DecodedUpgrades) -> HeroSkillsTuple {
    let selected_combat = extract_object_keys(obj, &["skills", "selected_combat_skills"]);
    let selected_camping = extract_object_keys(obj, &["skills", "selected_camping_skills"]);
    let unlocked_combat =
        merge_unlocked_skills(upgrades.hero_combat_skills.get(&guid), &selected_combat);
    let mut skill_levels = upgrades
        .hero_combat_skill_levels
        .get(&guid)
        .cloned()
        .unwrap_or_default();
    for skill in &unlocked_combat {
        skill_levels.entry(skill.clone()).or_insert(0);
    }
    let unlocked_camping =
        merge_unlocked_skills(upgrades.hero_camping_skills.get(&guid), &selected_camping);
    (
        unlocked_combat,
        skill_levels,
        selected_combat,
        unlocked_camping,
        selected_camping,
    )
}

fn read_non_neg_u32(obj: &DsonValue, key: &str) -> u32 {
    obj.get(key).and_then(DsonValue::as_i32).unwrap_or(0).max(0) as u32
}

fn read_opt_non_empty_str(obj: &DsonValue, key: &str) -> Option<String> {
    obj.get(key)
        .and_then(DsonValue::as_str)
        .filter(|s| !s.is_empty())
        .map(str::to_owned)
}

fn extract_hero_name(obj: &DsonValue, loc: &LocalizationRef<'_>) -> String {
    if let Some(name) = obj
        .get_path(&["actor", "name"])
        .and_then(DsonValue::as_str)
        .filter(|s| !s.is_empty())
    {
        return name.to_owned();
    }
    if let Some(name_id) = obj
        .get_path(&["actor", "name_id"])
        .and_then(DsonValue::as_str)
    {
        return loc.first(name_id).unwrap_or(name_id).to_owned();
    }
    String::new()
}

fn extract_hero_status(
    guid: u32,
    obj: &DsonValue,
    source_file: &str,
    occupancy: &BTreeMap<u32, BuildingOccupancy>,
    unknown: &mut Vec<UnknownFieldNote>,
) -> (String, String, String) {
    let occ = occupancy.get(&guid);
    let raw_building = obj
        .get("roster.building_name")
        .and_then(DsonValue::as_str)
        .unwrap_or("");
    let building_name = if !raw_building.is_empty() {
        raw_building.to_owned()
    } else {
        occ.map(|o| o.building_id.clone()).unwrap_or_default()
    };

    let missing_duration = obj
        .get("roster.missing_duration")
        .and_then(DsonValue::as_i32)
        .unwrap_or(0);
    let code = obj.get("roster.status").and_then(DsonValue::as_i32);
    let status = match code {
        // Real save verified (Week 4): heroes returning from Abbey/Tavern/Sanitarium transition
        // from status=2 (staffed) to status=0 (idle in Hamlet, hp/stress restored, fully deployable),
        // while heroes from the last expedition party remain status=1. Both 0 and 1 are available
        // unless currently occupying a building or marked missing.
        None | Some(0 | 1) => {
            if !building_name.is_empty() {
                "staffed".to_owned()
            } else if missing_duration > 0 {
                "missing".to_owned()
            } else {
                "available".to_owned()
            }
        }
        Some(2) => "staffed".to_owned(),
        Some(3) => "dead".to_owned(),
        Some(4) => "missing".to_owned(),
        Some(other) => {
            unknown.push(UnknownFieldNote {
                source_file: source_file.to_owned(),
                path: format!("hero[{guid}]/roster.status"),
                detail: format!("未识别的英雄状态枚举值：{other}"),
            });
            format!("unknown_{other}")
        }
    };
    let activity_id = if status == "staffed" {
        occ.filter(|o| building_name.is_empty() || o.building_id == building_name)
            .map(|o| o.activity_id.clone())
            .unwrap_or_default()
    } else {
        String::new()
    };
    (status, building_name, activity_id)
}

fn extract_object_keys(obj: &DsonValue, path: &[&str]) -> Vec<String> {
    obj.get_path(path)
        .and_then(DsonValue::entries)
        .map(|entries| entries.iter().map(|(k, _)| k.clone()).collect())
        .unwrap_or_default()
}

fn merge_unlocked_skills(from_upgrades: Option<&Vec<String>>, selected: &[String]) -> Vec<String> {
    let mut out = from_upgrades.cloned().unwrap_or_default();
    for s in selected {
        push_unique_str(&mut out, s);
    }
    out
}
