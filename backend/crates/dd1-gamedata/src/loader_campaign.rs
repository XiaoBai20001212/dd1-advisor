use crate::error::GamedataError;
use crate::loader_combat::{json_str, read_json_value, sorted_files_matching, sorted_subdirs};
use crate::loader_world::{json_f64_array, json_str_array, json_u32_array};
use dd1_model::{
    BuildingDef, CampingEffectDef, CampingSkillDef, HeirloomExchangeRate, ProgressionData,
    TownEventDef, UpgradePrerequisite, UpgradeTierDef, UpgradeTreeDef,
};
use std::collections::BTreeMap;
use std::path::PathBuf;

/// Load Hamlet building definitions (`campaign/town/buildings/<name>/<name>.building.json`).
pub(crate) fn load_buildings(
    roots: &[PathBuf],
) -> Result<BTreeMap<String, BuildingDef>, GamedataError> {
    let mut buildings = BTreeMap::new();
    for root in roots {
        let dir = root.join("campaign").join("town").join("buildings");
        for sub in sorted_subdirs(&dir) {
            let Some(name) = sub.file_name().and_then(|n| n.to_str()) else {
                continue;
            };
            // Exclude PVP Butcher's Circus building from single-player Hamlet data.
            if name == "circus" {
                continue;
            }
            let file = sub.join(format!("{name}.building.json"));
            if !file.is_file() {
                continue;
            }
            let val = read_json_value(&file)?;
            let req = val.get("requirements");
            buildings.insert(
                name.to_owned(),
                BuildingDef {
                    id: name.to_owned(),
                    required_quests_finished: req
                        .and_then(|r| r.get("number_of_quests_finished"))
                        .and_then(serde_json::Value::as_u64)
                        .unwrap_or(0) as u32,
                    required_highest_dungeon_level: req
                        .and_then(|r| r.get("highest_dungeon_level"))
                        .and_then(serde_json::Value::as_u64)
                        .unwrap_or(0) as u32,
                    raw_data: val.get("data").cloned().unwrap_or(serde_json::Value::Null),
                },
            );
        }
    }
    Ok(buildings)
}

/// Load upgrade trees from `<root>/upgrades/<subdir>/*.upgrades.json` (`building` or `heroes`).
pub(crate) fn load_upgrade_trees(
    roots: &[PathBuf],
    subdir: &str,
) -> Result<BTreeMap<String, UpgradeTreeDef>, GamedataError> {
    let mut trees = BTreeMap::new();
    for root in roots {
        let dir = root.join("upgrades").join(subdir);
        for file in sorted_files_matching(&dir, |n| n.ends_with(".upgrades.json")) {
            let val = read_json_value(&file)?;
            let Some(arr) = val.get("trees").and_then(serde_json::Value::as_array) else {
                continue;
            };
            for item in arr {
                if let Some(tree) = parse_upgrade_tree(item) {
                    trees.insert(tree.id.clone(), tree);
                }
            }
        }
    }
    Ok(trees)
}

fn parse_upgrade_tree(item: &serde_json::Value) -> Option<UpgradeTreeDef> {
    let id = item.get("id")?.as_str()?.to_owned();
    let tiers = item
        .get("requirements")
        .and_then(serde_json::Value::as_array)
        .map(|list| list.iter().map(parse_upgrade_tier).collect())
        .unwrap_or_default();
    Some(UpgradeTreeDef {
        id,
        is_instanced: item
            .get("is_instanced")
            .and_then(serde_json::Value::as_bool)
            .unwrap_or(false),
        tags: json_str_array(item, "tags"),
        tiers,
    })
}

fn parse_upgrade_tier(req: &serde_json::Value) -> UpgradeTierDef {
    let mut costs = BTreeMap::new();
    if let Some(arr) = req
        .get("currency_cost")
        .and_then(serde_json::Value::as_array)
    {
        for c in arr {
            let kind = json_str(c, "type");
            let amt = c
                .get("amount")
                .and_then(serde_json::Value::as_u64)
                .unwrap_or(0) as u32;
            if !kind.is_empty() && amt > 0 {
                costs.insert(kind, amt);
            }
        }
    }
    let prerequisites = req
        .get("prerequisite_requirements")
        .and_then(serde_json::Value::as_array)
        .map(|arr| {
            arr.iter()
                .map(|p| UpgradePrerequisite {
                    tree_id: json_str(p, "tree_id"),
                    requirement_code: json_str(p, "requirement_code"),
                })
                .collect()
        })
        .unwrap_or_default();

    UpgradeTierDef {
        code: json_str(req, "code"),
        costs,
        prerequisites,
    }
}

/// Load heirloom exchange rates (`campaign/heirloom_exchange/heirloom_exchange.json`).
pub(crate) fn load_heirloom_exchanges(
    roots: &[PathBuf],
) -> Result<Vec<HeirloomExchangeRate>, GamedataError> {
    let mut rates = Vec::new();
    for root in roots {
        let file = root
            .join("campaign")
            .join("heirloom_exchange")
            .join("heirloom_exchange.json");
        if !file.is_file() {
            continue;
        }
        let val = read_json_value(&file)?;
        if let Some(arr) = val
            .get("exchange_rates")
            .and_then(serde_json::Value::as_array)
        {
            rates = arr
                .iter()
                .map(|r| HeirloomExchangeRate {
                    from_type: json_str(r, "exchange_from_type"),
                    from_amount: r
                        .get("exchange_from_amount")
                        .and_then(serde_json::Value::as_u64)
                        .unwrap_or(0) as u32,
                    to_type: json_str(r, "exchange_to_type"),
                    to_amount: r
                        .get("exchange_to_amount")
                        .and_then(serde_json::Value::as_u64)
                        .unwrap_or(0) as u32,
                })
                .collect();
        }
    }
    Ok(rates)
}

/// Load camping skills (`raid/camping/*.camping_skills.json`) and flag anti-ambush skills.
pub(crate) fn load_camping_skills(
    roots: &[PathBuf],
) -> Result<BTreeMap<String, CampingSkillDef>, GamedataError> {
    let mut skills = BTreeMap::new();
    for root in roots {
        let dir = root.join("raid").join("camping");
        for file in sorted_files_matching(&dir, |n| n.ends_with(".camping_skills.json")) {
            let val = read_json_value(&file)?;
            let Some(arr) = val.get("skills").and_then(serde_json::Value::as_array) else {
                continue;
            };
            for item in arr {
                if let Some(skill) = parse_camping_skill(item) {
                    skills.insert(skill.id.clone(), skill);
                }
            }
        }
    }
    Ok(skills)
}

fn parse_camping_skill(item: &serde_json::Value) -> Option<CampingSkillDef> {
    let id = item.get("id")?.as_str()?.to_owned();
    let effects = parse_camping_effects(item);
    let prevents_ambush = effects
        .iter()
        .any(|e| e.effect_type == "reduce_ambush_chance" && e.amount >= 1.0);

    Some(CampingSkillDef {
        id,
        cost: item
            .get("cost")
            .and_then(serde_json::Value::as_u64)
            .unwrap_or(0) as u32,
        use_limit: item
            .get("use_limit")
            .and_then(serde_json::Value::as_u64)
            .unwrap_or(1) as u32,
        prevents_ambush,
        hero_classes: json_str_array(item, "hero_classes"),
        unlock_gold_cost: parse_camping_unlock_cost(item),
        effects,
    })
}

fn parse_camping_effects(item: &serde_json::Value) -> Vec<CampingEffectDef> {
    item.get("effects")
        .and_then(serde_json::Value::as_array)
        .map(|arr| {
            arr.iter()
                .map(|e| CampingEffectDef {
                    selection: json_str(e, "selection"),
                    effect_type: json_str(e, "type"),
                    sub_type: json_str(e, "sub_type"),
                    amount: e
                        .get("amount")
                        .and_then(serde_json::Value::as_f64)
                        .unwrap_or(0.0),
                    chance: e
                        .get("chance")
                        .and_then(|c| c.get("amount"))
                        .and_then(serde_json::Value::as_f64)
                        .unwrap_or(1.0),
                    requirements: json_str_array(e, "requirements"),
                })
                .collect()
        })
        .unwrap_or_default()
}

fn parse_camping_unlock_cost(item: &serde_json::Value) -> u32 {
    item.get("upgrade_requirements")
        .and_then(serde_json::Value::as_array)
        .and_then(|arr| arr.first())
        .and_then(|req| req.get("currency_cost"))
        .and_then(serde_json::Value::as_array)
        .and_then(|costs| {
            costs.iter().find_map(|c| {
                if json_str(c, "type") == "gold" {
                    c.get("amount")
                        .and_then(serde_json::Value::as_u64)
                        .map(|n| n as u32)
                } else {
                    None
                }
            })
        })
        .unwrap_or(0)
}

/// Load town events (`campaign/town_events/*.events.json`), including `plot_quest_town_invasion_0`.
pub(crate) fn load_town_events(
    roots: &[PathBuf],
) -> Result<BTreeMap<String, TownEventDef>, GamedataError> {
    let mut events = BTreeMap::new();
    for root in roots {
        let dir = root.join("campaign").join("town_events");
        for file in sorted_files_matching(&dir, |n| n.ends_with(".events.json")) {
            let val = read_json_value(&file)?;
            let Some(arr) = val.get("events").and_then(serde_json::Value::as_array) else {
                continue;
            };
            for item in arr {
                if let Some(ev) = parse_town_event(item) {
                    events.insert(ev.id.clone(), ev);
                }
            }
        }
    }
    Ok(events)
}

fn parse_town_event(item: &serde_json::Value) -> Option<TownEventDef> {
    let id = item.get("id")?.as_str()?.to_owned();
    let req = item.get("requirements");
    Some(TownEventDef {
        id,
        tone: json_str(item, "tone"),
        minimum_week: req
            .and_then(|r| r.get("minimum_week"))
            .and_then(serde_json::Value::as_u64)
            .unwrap_or(0) as u32,
        dead_heroes: req
            .and_then(|r| r.get("dead_heroes"))
            .and_then(serde_json::Value::as_u64)
            .unwrap_or(0) as u32,
        hero_level_counts: req
            .and_then(|r| r.get("hero_level_counts"))
            .and_then(serde_json::Value::as_array)
            .cloned()
            .unwrap_or_default(),
        data: item
            .get("data")
            .and_then(serde_json::Value::as_array)
            .cloned()
            .unwrap_or_default(),
    })
}

/// Load progression, resolve XP thresholds, activity cost multipliers, and quest restrictions.
pub(crate) fn load_progression(roots: &[PathBuf]) -> Result<ProgressionData, GamedataError> {
    let mut data = ProgressionData::default();
    for root in roots {
        let prog_path = root
            .join("campaign")
            .join("progression")
            .join("progression.json");
        if prog_path.is_file() {
            let val = read_json_value(&prog_path)?;
            if let Some(d) = val.get("dungeon") {
                data.quest_completion_xp_table = json_u32_array(d, "quest_completion_xp_table");
                data.dungeon_level_threshold_table = json_u32_array(d, "level_threshold_table");
            }
        }
        let roster_path = root
            .join("campaign")
            .join("roster")
            .join("roster.variables.json");
        if roster_path.is_file() {
            let val = read_json_value(&roster_path)?;
            data.resolve_level_thresholds = json_u32_array(&val, "resolve_level_thresholds");
            data.idle_hero_stress_heal = val
                .get("town_visit_town_progression")
                .and_then(|t| t.get("idle_hero_stress_heal"))
                .and_then(serde_json::Value::as_f64)
                .unwrap_or(5.0);
        }
        let estate_path = root.join("campaign").join("estate").join("estate.json");
        if estate_path.is_file() {
            let val = read_json_value(&estate_path)?;
            data.hero_activity_cost_multiplier_table =
                json_f64_array(&val, "hero_activity_cost_multiplier_table");
        }
        let quest_path = root
            .join("campaign")
            .join("quest")
            .join("quest.restriction.json");
        if quest_path.is_file() {
            let val = read_json_value(&quest_path)?;
            if let Some(diff) = val.get("restriction").and_then(|r| r.get("difficulty")) {
                data.quest_resolve_level_thresholds =
                    json_u32_array(diff, "resolve_level_threshold_table");
            }
        }
    }
    Ok(data)
}
