//! Lossless slim `gamedata_calc.json` exporter for the Python engine (`WAVE2_DESIGN.md` §4.3).
//!
//! Strips only `effects[].raw_fields`, `hash_dict`, and non-whitelisted `localization_zh` entries
//! while preserving `curios[].barehand_outcomes` and every boolean-false trap (`is_crit_valid`,
//! `is_stall_invalidating`, `on_hit`, `on_miss`, `stun`).

use crate::error::GamedataError;
use dd1_model::{atomic_write_bytes, GameData};
use serde::de::IgnoredAny;
use serde::Deserialize;
use serde_json::{Map, Value};
use std::collections::BTreeMap;
use std::fs::File;
use std::io::BufReader;
use std::path::Path;

/// Independent slim-export rule version mixed into `game_fingerprint` so whitelist or pruning
/// changes automatically invalidate stale `gamedata_calc.json` caches.
pub const CALC_EXPORT_FORMAT_VERSION: u32 = 2;

/// Exact 17 Simplified Chinese localization prefixes required by the Python engine and UI labels.
pub const CALC_LOCALIZATION_PREFIXES: &[&str] = &[
    "hero_class_name_",
    "combat_skill_name_",
    "camping_skill_name_",
    "str_inventory_title_",
    "str_quirk_name_",
    "str_quirk_description_",
    "town_name_",
    "town_activity_name_",
    "dungeon_name_",
    "trinket_rarity_",
    "upgrade_tree_name_",
    "resistance_name_",
    "str_affliction_name_",
    "str_virtue_name_",
    "str_curio_title_",
    "str_monstername_",
    "town_event_title_",
];

/// Build the lossless slim `GameData` projection for `dd1_calc`.
#[must_use]
pub fn build_calc_gamedata(full: &GameData) -> GameData {
    let mut slim = full.clone();
    for effect in slim.effects.values_mut() {
        effect.raw_fields.clear();
    }
    slim.hash_dict.clear();
    slim.localization_zh = filter_calc_localization(&full.localization_zh);
    slim
}

/// Serialize the slim `GameData` as compact (non-pretty) JSON and atomically write it to `path`.
pub fn write_calc_gamedata(full: &GameData, path: &Path) -> Result<(), GamedataError> {
    let slim = build_calc_gamedata(full);
    let bytes = serialize_calc_gamedata_compact(&slim).map_err(|source| GamedataError::Json {
        path: path.to_path_buf(),
        source,
    })?;
    atomic_write_bytes(path, &bytes)?;
    Ok(())
}

/// Lightweight metadata check verifying `gamedata_calc.json` exists, parses as valid JSON,
/// matches `(expected_schema, expected_fingerprint)`, and retains non-empty core tables
/// (`heroes`, `effects`, `monsters`, `curios`) without materializing full entry payloads.
#[must_use]
pub fn calc_gamedata_matches(
    path: &Path,
    expected_schema: u32,
    expected_fingerprint: &str,
) -> bool {
    if expected_fingerprint.is_empty() {
        return false;
    }
    let Ok(file) = File::open(path) else {
        return false;
    };
    let Ok(header) = serde_json::from_reader::<_, CalcGamedataHeader>(BufReader::new(file)) else {
        return false;
    };
    header.schema_version == expected_schema
        && header.game_fingerprint == expected_fingerprint
        && !header.heroes.is_empty()
        && !header.effects.is_empty()
        && !header.monsters.is_empty()
        && !header.curios.is_empty()
}

#[derive(Deserialize)]
struct CalcGamedataHeader {
    schema_version: u32,
    game_fingerprint: String,
    heroes: BTreeMap<String, IgnoredAny>,
    effects: BTreeMap<String, IgnoredAny>,
    monsters: BTreeMap<String, IgnoredAny>,
    curios: BTreeMap<String, IgnoredAny>,
}

fn serialize_calc_gamedata_compact(calc: &GameData) -> Result<Vec<u8>, serde_json::Error> {
    let mut root = serde_json::to_value(calc)?;
    if let Some(obj) = root.as_object_mut() {
        prune_map_objects(obj, "effects", prune_effect_defaults);
        prune_map_objects(obj, "buffs", prune_buff_defaults);
        prune_map_objects(obj, "trinkets", prune_trinket_defaults);
        prune_map_objects(obj, "quirks", prune_quirk_defaults);
        prune_map_objects(obj, "building_upgrades", prune_upgrade_tree_defaults);
        prune_map_objects(obj, "hero_upgrades", prune_upgrade_tree_defaults);
        prune_hero_skill_defaults(obj);
    }
    serde_json::to_vec(&root)
}

fn filter_calc_localization(
    full_loc: &BTreeMap<String, Vec<String>>,
) -> BTreeMap<String, Vec<String>> {
    full_loc
        .iter()
        .filter(|(k, _)| CALC_LOCALIZATION_PREFIXES.iter().any(|p| k.starts_with(p)))
        .filter_map(|(k, vals)| {
            vals.iter()
                .find(|s| !s.is_empty())
                .map(|first| (k.clone(), vec![first.clone()]))
        })
        .collect()
}

fn prune_map_objects(
    root: &mut Map<String, Value>,
    field: &str,
    pruner: fn(&mut Map<String, Value>),
) {
    if let Some(map) = root.get_mut(field).and_then(Value::as_object_mut) {
        map.values_mut()
            .filter_map(Value::as_object_mut)
            .for_each(pruner);
    }
}

fn prune_effect_defaults(obj: &mut Map<String, Value>) {
    obj.remove("raw_fields");
    obj.retain(|k, v| match k.as_str() {
        // Keep `chance` (Rust default 0.0 != Python 1.0) and never strip `Some(false)` on Option<bool>.
        "name" | "target" | "chance" => true,
        "on_hit" | "on_miss" | "stun" => !v.is_null(),
        _ => !(matches!(v, Value::Null | Value::Bool(false)) || is_empty_collection(v)),
    });
}

fn prune_buff_defaults(obj: &mut Map<String, Value>) {
    // Keep `rule_type` (Rust default "" != Python "always").
    obj.retain(|k, v| match k.as_str() {
        "stat_sub_type" | "rule_string" => v.as_str() != Some(""),
        "is_false_rule" => v.as_bool() != Some(false),
        "rule_float" => !v.as_f64().is_some_and(|n| n == 0.0),
        _ => true,
    });
}

fn prune_hero_skill_defaults(root: &mut Map<String, Value>) {
    let Some(heroes) = root.get_mut("heroes").and_then(Value::as_object_mut) else {
        return;
    };
    for skills in heroes
        .values_mut()
        .filter_map(|h| h.get_mut("combat_skills").and_then(Value::as_object_mut))
    {
        for arr in skills.values_mut().filter_map(Value::as_array_mut) {
            for item in arr.iter_mut().filter_map(Value::as_object_mut) {
                // Never omit `is_crit_valid` (Python defaults True) or `is_stall_invalidating: false`.
                item.retain(|k, v| match k.as_str() {
                    "is_crit_valid" => true,
                    "is_stall_invalidating" | "heal_min" | "heal_max" | "per_battle_limit" => {
                        !v.is_null()
                    }
                    "move_back" | "move_forward" => v.as_i64() != Some(0),
                    "valid_modes" | "effects" => !is_empty_collection(v),
                    "ignore_protection" | "ignore_guard" | "ignore_stealth"
                    | "self_target_valid" | "is_continue_turn" => v.as_bool() != Some(false),
                    _ => true,
                });
            }
        }
    }
}

fn prune_trinket_defaults(obj: &mut Map<String, Value>) {
    obj.retain(|k, v| match k.as_str() {
        "origin_dungeon" => v.as_str() != Some(""),
        "hero_class_requirements" | "buffs" => !is_empty_collection(v),
        "set_id" => !v.is_null(),
        _ => true,
    });
}

fn prune_quirk_defaults(obj: &mut Map<String, Value>) {
    obj.retain(|k, v| match k.as_str() {
        "classification" | "curio_tag" => v.as_str() != Some(""),
        "curio_tag_chance" => !v.as_f64().is_some_and(|n| n == 0.0),
        "keep_loot" => v.as_bool() != Some(false),
        "buffs" | "incompatible_quirks" => !is_empty_collection(v),
        _ => true,
    });
}

fn prune_upgrade_tree_defaults(obj: &mut Map<String, Value>) {
    if obj.get("tags").is_some_and(is_empty_collection) {
        obj.remove("tags");
    }
    if let Some(tiers) = obj.get_mut("tiers").and_then(Value::as_array_mut) {
        for item in tiers.iter_mut().filter_map(Value::as_object_mut) {
            item.retain(|k, v| {
                !matches!(k.as_str(), "prerequisites" | "costs") || !is_empty_collection(v)
            });
        }
    }
}

fn is_empty_collection(v: &Value) -> bool {
    match v {
        Value::Array(arr) => arr.is_empty(),
        Value::Object(map) => map.is_empty(),
        _ => false,
    }
}
