use crate::error::GamedataError;
use crate::loader_campaign::load_upgrade_trees;
use crate::loader_combat::{read_json_value, sorted_subdirs};
use crate::loader_world::{json_f64_array, json_u32_array};
use dd1_model::{EngineConstants, ModeOverrideData, RulesData, TorchBracket, UpgradeTreeDef};
use std::collections::BTreeMap;
use std::path::Path;

/// Parse `shared/rules.json` plus hardcoded engine constants (`SPECS.md` §2.2).
pub(crate) fn load_base_rules(path: &Path) -> Result<RulesData, GamedataError> {
    let val = read_json_value(path)?;
    let raw_rules: BTreeMap<String, serde_json::Value> = val
        .as_object()
        .map(|obj| obj.iter().map(|(k, v)| (k.clone(), v.clone())).collect())
        .unwrap_or_default();

    let player_crit = first_table_value(&val, "player_crit_multiplier_table").unwrap_or(1.5);
    let monster_crit = first_table_value(&val, "monster_crit_multiplier_table").unwrap_or(1.5);

    Ok(RulesData {
        cutoff_always_miss: json_f64_or(&val, "cutoffAlwaysMiss", 0.0),
        cutoff_always_hit: json_f64_or(&val, "cutoffAlwaysHit", 0.95),
        initiative_base: val
            .get("initiative_base")
            .and_then(serde_json::Value::as_i64)
            .unwrap_or(8) as i32,
        player_crit_multiplier: player_crit,
        monster_crit_multiplier: monster_crit,
        quirk_negative_locked_after_turn_count: val
            .get("quirk_negative_locked_after_turn_count")
            .and_then(serde_json::Value::as_u64)
            .unwrap_or(2) as u32,
        quirk_chance_to_lock_negative: json_f64_or(&val, "quirk_chance_to_lock_negative", 0.25),
        torch_brackets: parse_torch_brackets(&val),
        engine_constants: EngineConstants::default(),
        raw_rules,
    })
}

/// Extract per-difficulty override diffs from `modes/<difficulty>/` (`radiant`, `new_game_plus`).
pub(crate) fn load_mode_overrides(
    game_dir: &Path,
    base_rules: &BTreeMap<String, serde_json::Value>,
    base_building_upgrades: &BTreeMap<String, UpgradeTreeDef>,
    base_hero_upgrades: &BTreeMap<String, UpgradeTreeDef>,
) -> Result<BTreeMap<String, ModeOverrideData>, GamedataError> {
    let mut modes = BTreeMap::new();
    for mode_dir in sorted_subdirs(&game_dir.join("modes")) {
        let Some(mode_id) = mode_dir.file_name().and_then(|n| n.to_str()) else {
            continue;
        };
        let mut entry = ModeOverrideData {
            mode_id: mode_id.to_owned(),
            ..Default::default()
        };

        let rules_path = mode_dir.join("shared").join("rules.json");
        if rules_path.is_file() {
            let val = read_json_value(&rules_path)?;
            if let Some(obj) = val.as_object() {
                for (k, v) in obj {
                    if base_rules.get(k) != Some(v) {
                        entry.rules_patch.insert(k.clone(), v.clone());
                    }
                }
            }
        }
        collect_mode_campaign_patches(&mode_dir, &mut entry)?;
        collect_mode_stage_coach_patch(&mode_dir, &mut entry)?;
        collect_mode_upgrade_patches(
            &mode_dir,
            base_building_upgrades,
            base_hero_upgrades,
            &mut entry,
        )?;
        modes.insert(mode_id.to_owned(), entry);
    }
    Ok(modes)
}

fn parse_torch_brackets(val: &serde_json::Value) -> Vec<TorchBracket> {
    const NAMES: &[&str] = &["radiant", "dim", "shadowy", "dark", "black_as_pitch"];
    let Some(table) = val
        .get("darkness")
        .and_then(|d| d.get("range_table"))
        .and_then(serde_json::Value::as_array)
    else {
        return Vec::new();
    };
    let lowest_excluded = val
        .get("darkness")
        .and_then(|d| d.get("lowest_excluded"))
        .and_then(serde_json::Value::as_bool)
        .unwrap_or(true);

    table
        .iter()
        .enumerate()
        .map(|(idx, row)| build_torch_bracket(idx, row, NAMES, lowest_excluded))
        .collect()
}

fn build_torch_bracket(
    idx: usize,
    row: &serde_json::Value,
    names: &[&str],
    lowest_excluded: bool,
) -> TorchBracket {
    let lower = row
        .get("range")
        .and_then(|r| r.get("lower"))
        .and_then(serde_json::Value::as_f64)
        .unwrap_or(0.0);
    let upper = row
        .get("range")
        .and_then(|r| r.get("upper"))
        .and_then(serde_json::Value::as_f64)
        .unwrap_or(100.0);
    let min_torch = if lower < 0.0 {
        0
    } else if lowest_excluded {
        (lower.round() as u32).saturating_add(1)
    } else {
        lower.round() as u32
    };
    let max_torch = if upper > 100.0 {
        100
    } else {
        upper.max(0.0).round() as u32
    };
    let modifiers = row
        .get("value")
        .and_then(serde_json::Value::as_object)
        .map(|obj| obj.iter().map(|(k, v)| (k.clone(), v.clone())).collect())
        .unwrap_or_default();

    TorchBracket {
        id: names.get(idx).copied().unwrap_or("custom").to_owned(),
        min_torch,
        max_torch,
        modifiers,
    }
}

fn collect_mode_campaign_patches(
    mode_dir: &Path,
    entry: &mut ModeOverrideData,
) -> Result<(), GamedataError> {
    let qr_path = mode_dir
        .join("campaign")
        .join("quest")
        .join("quest.restriction.json");
    if qr_path.is_file() {
        let val = read_json_value(&qr_path)?;
        if let Some(diff) = val.get("restriction").and_then(|r| r.get("difficulty")) {
            entry.quest_restriction_patch =
                Some(json_u32_array(diff, "resolve_level_threshold_table"));
        }
    }

    let roster_path = mode_dir
        .join("campaign")
        .join("roster")
        .join("roster.variables.json");
    if roster_path.is_file() {
        let val = read_json_value(&roster_path)?;
        entry.extra.insert(
            "resolve_level_thresholds".to_owned(),
            serde_json::json!(json_u32_array(&val, "resolve_level_thresholds")),
        );
        if let Some(heal) = val
            .get("town_visit_town_progression")
            .and_then(|t| t.get("idle_hero_stress_heal"))
        {
            entry
                .extra
                .insert("idle_hero_stress_heal".to_owned(), heal.clone());
        }
    }

    let prog_path = mode_dir
        .join("campaign")
        .join("progression")
        .join("progression.json");
    if prog_path.is_file() {
        let val = read_json_value(&prog_path)?;
        if let Some(d) = val.get("dungeon") {
            entry.extra.insert(
                "dungeon_level_threshold_table".to_owned(),
                serde_json::json!(json_u32_array(d, "level_threshold_table")),
            );
        }
    }

    let estate_path = mode_dir.join("campaign").join("estate").join("estate.json");
    if estate_path.is_file() {
        let val = read_json_value(&estate_path)?;
        entry.extra.insert(
            "hero_activity_cost_multiplier_table".to_owned(),
            serde_json::json!(json_f64_array(&val, "hero_activity_cost_multiplier_table")),
        );
    }
    Ok(())
}

fn collect_mode_stage_coach_patch(
    mode_dir: &Path,
    entry: &mut ModeOverrideData,
) -> Result<(), GamedataError> {
    let sc_path = mode_dir
        .join("campaign")
        .join("town")
        .join("buildings")
        .join("stage_coach")
        .join("stage_coach.building.json");
    if !sc_path.is_file() {
        return Ok(());
    }
    let val = read_json_value(&sc_path)?;
    let Some(stores) = val
        .get("data")
        .and_then(|d| d.get("stores"))
        .and_then(serde_json::Value::as_array)
    else {
        return Ok(());
    };
    let Some(recruit_data) = stores
        .iter()
        .find(|s| s.get("id").and_then(serde_json::Value::as_str) == Some("hero_recruit"))
        .and_then(|s| s.get("data"))
    else {
        return Ok(());
    };

    if let Some(arr) = recruit_data
        .get("roster_size_upgrades")
        .and_then(serde_json::Value::as_array)
    {
        let sizes: Vec<u32> = arr
            .iter()
            .filter_map(|row| row.get("amount").and_then(serde_json::Value::as_u64))
            .map(|n| n as u32)
            .collect();
        if !sizes.is_empty() {
            entry.roster_sizes = sizes;
        }
    }
    if let Some(upgraded) = recruit_data.get("upgraded_recruits_upgrades") {
        entry
            .extra
            .insert("stage_coach_upgraded_recruits".to_owned(), upgraded.clone());
    }
    Ok(())
}

fn collect_mode_upgrade_patches(
    mode_dir: &Path,
    base_building_upgrades: &BTreeMap<String, UpgradeTreeDef>,
    base_hero_upgrades: &BTreeMap<String, UpgradeTreeDef>,
    entry: &mut ModeOverrideData,
) -> Result<(), GamedataError> {
    let mode_roots = [mode_dir.to_path_buf()];
    for (tree_id, tree) in load_upgrade_trees(&mode_roots, "building")? {
        if base_building_upgrades.get(&tree_id) != Some(&tree) {
            entry.building_upgrades_patch.insert(tree_id, tree);
        }
    }
    for (tree_id, tree) in load_upgrade_trees(&mode_roots, "heroes")? {
        if base_hero_upgrades.get(&tree_id) != Some(&tree) {
            entry.hero_upgrades_patch.insert(tree_id, tree);
        }
    }
    Ok(())
}

fn first_table_value(val: &serde_json::Value, key: &str) -> Option<f64> {
    val.get(key)?.as_array()?.first()?.get("value")?.as_f64()
}

fn json_f64_or(v: &serde_json::Value, key: &str, default: f64) -> f64 {
    v.get(key)
        .and_then(serde_json::Value::as_f64)
        .unwrap_or(default)
}
