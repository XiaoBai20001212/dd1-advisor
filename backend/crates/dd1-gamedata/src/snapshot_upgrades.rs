use crate::snapshot::lookup_mode_override;
use dd1_dson::DsonValue;
use dd1_model::{GameData, UnknownFieldNote};
use std::collections::{BTreeMap, BTreeSet};

/// Decoded purchases from `persist.upgrades.json` split into building trees and per-hero skills.
#[derive(Debug, Default)]
pub(crate) struct DecodedUpgrades {
    /// `tree_id` (e.g. `"stage_coach.numrecruits"`) -> purchased tier count / max level.
    pub building_tree_levels: BTreeMap<String, u32>,
    /// `hero_guid` -> unlocked combat skill IDs.
    pub hero_combat_skills: BTreeMap<u32, Vec<String>>,
    /// `hero_guid` -> (`skill_id` -> highest purchased `requirement_code` 0-4).
    pub hero_combat_skill_levels: BTreeMap<u32, BTreeMap<String, u32>>,
    /// `hero_guid` -> unlocked camping skill IDs.
    pub hero_camping_skills: BTreeMap<u32, Vec<String>>,
}

/// Building and specific facility activity branch occupied by a staffed hero.
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct BuildingOccupancy {
    pub building_id: String,
    pub activity_id: String,
}

/// Decode `persist.upgrades.json` purchases via `gamedata.hash_dict`.
pub(crate) fn decode_upgrades(
    upgrades_root: Option<&DsonValue>,
    gamedata: &GameData,
    game_mode: &str,
    unknown: &mut Vec<UnknownFieldNote>,
) -> DecodedUpgrades {
    let mut decoded = DecodedUpgrades::default();
    let Some(purchases) = upgrades_root
        .and_then(|v| v.get("purchases"))
        .and_then(DsonValue::entries)
    else {
        return decoded;
    };

    let mut building_codes: BTreeMap<String, BTreeSet<char>> = BTreeMap::new();

    for (idx, item) in purchases {
        let is_purchased = item
            .get("is_purchased")
            .and_then(DsonValue::as_bool)
            .unwrap_or(false);
        if !is_purchased {
            continue;
        }
        let instance = item
            .get("instance_number")
            .and_then(DsonValue::as_i32)
            .unwrap_or(0);
        let Some(tree_hash) = item.get("tree_id").and_then(DsonValue::as_i32) else {
            continue;
        };
        let req_code = item
            .get("requirement_code")
            .and_then(DsonValue::as_char)
            .unwrap_or('0');

        let Some(tree_id) = gamedata.hash_dict.get(&tree_hash) else {
            unknown.push(UnknownFieldNote {
                source_file: "persist.upgrades.json".to_owned(),
                path: format!("purchases/{idx}/tree_id"),
                detail: format!("未解析的升级树哈希 {tree_hash} (instance={instance})"),
            });
            continue;
        };

        if gamedata.building_upgrades.contains_key(tree_id) {
            building_codes
                .entry(tree_id.clone())
                .or_default()
                .insert(req_code);
        } else if instance > 0 {
            record_hero_upgrade(instance as u32, tree_id, req_code, gamedata, &mut decoded);
        }
    }

    for (tree_id, codes) in building_codes {
        let level = compute_tree_level(tree_id.as_str(), &codes, gamedata, game_mode);
        decoded.building_tree_levels.insert(tree_id, level);
    }
    decoded
}

fn record_hero_upgrade(
    guid: u32,
    tree_id: &str,
    req_code: char,
    gamedata: &GameData,
    decoded: &mut DecodedUpgrades,
) {
    let Some((hero_class, suffix)) = tree_id.split_once('.') else {
        if gamedata.camping_skills.contains_key(tree_id) {
            push_unique_str(
                decoded.hero_camping_skills.entry(guid).or_default(),
                tree_id,
            );
        }
        return;
    };
    if suffix == "weapon" || suffix == "armour" {
        return;
    }
    if gamedata
        .heroes
        .get(hero_class)
        .is_some_and(|h| h.combat_skills.contains_key(suffix))
    {
        push_unique_str(decoded.hero_combat_skills.entry(guid).or_default(), suffix);
        let level = req_code.to_digit(10).unwrap_or(0);
        decoded
            .hero_combat_skill_levels
            .entry(guid)
            .or_default()
            .entry(suffix.to_owned())
            .and_modify(|cur| *cur = (*cur).max(level))
            .or_insert(level);
    } else if gamedata.camping_skills.contains_key(suffix) {
        push_unique_str(decoded.hero_camping_skills.entry(guid).or_default(), suffix);
    }
}

fn compute_tree_level(
    tree_id: &str,
    codes: &BTreeSet<char>,
    gamedata: &GameData,
    game_mode: &str,
) -> u32 {
    let mode_tree = lookup_mode_override(gamedata, game_mode)
        .and_then(|m| m.building_upgrades_patch.get(tree_id));
    if let Some(tree) = mode_tree.or_else(|| gamedata.building_upgrades.get(tree_id)) {
        let mut max_level = 0u32;
        for (idx, tier) in tree.tiers.iter().enumerate() {
            if tier.code.chars().next().is_some_and(|c| codes.contains(&c)) {
                max_level = max_level.max((idx + 1) as u32);
            }
        }
        if max_level > 0 {
            return max_level;
        }
    }
    codes.len() as u32
}

/// Extract hero occupancy (`hero_guid -> (building_id, activity_id)`) from `persist.town.json`.
pub(crate) fn extract_building_occupancy(
    town_root: Option<&DsonValue>,
) -> BTreeMap<u32, BuildingOccupancy> {
    let mut occupied = BTreeMap::new();
    let Some(buildings) = town_root
        .and_then(|v| v.get("buildings"))
        .and_then(DsonValue::entries)
    else {
        return occupied;
    };

    for (building_id, bldg) in buildings {
        let Some(activities) = bldg.get("activities").and_then(DsonValue::entries) else {
            continue;
        };
        for (activity_id, slots) in activities {
            let Some(slot_list) = slots.entries() else {
                continue;
            };
            for (_, slot) in slot_list {
                if let Some(guid) = slot.get("hero").and_then(DsonValue::as_i32) {
                    if guid > 0 {
                        occupied.insert(
                            guid as u32,
                            BuildingOccupancy {
                                building_id: building_id.clone(),
                                activity_id: activity_id.clone(),
                            },
                        );
                    }
                }
            }
        }
    }
    occupied
}

pub(crate) fn push_unique_str(vec: &mut Vec<String>, item: &str) {
    if !vec.iter().any(|s| s == item) {
        vec.push(item.to_owned());
    }
}
