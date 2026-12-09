use crate::darkest_parser::{parse_darkest_str, DarkestLine, DarkestValue};
use crate::error::GamedataError;
use dd1_model::{BuffDef, EffectDef, MonsterBrainDef};
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};

/// Load monster AI decision brains (`<root>/raid/ai/*.monster_brains.json`).
pub(crate) fn load_monster_brains(
    roots: &[PathBuf],
) -> Result<BTreeMap<String, MonsterBrainDef>, GamedataError> {
    let mut brains = BTreeMap::new();
    for root in roots {
        let dir = root.join("raid").join("ai");
        for file in sorted_files_matching(&dir, |n| n.ends_with(".monster_brains.json")) {
            let val = read_json_value(&file)?;
            let Some(arr) = val
                .get("monster_brains")
                .and_then(serde_json::Value::as_array)
            else {
                continue;
            };
            for item in arr {
                if let Some(brain) = parse_monster_brain(item) {
                    brains.insert(brain.id.clone(), brain);
                }
            }
        }
    }
    Ok(brains)
}

fn parse_monster_brain(item: &serde_json::Value) -> Option<MonsterBrainDef> {
    let id = item.get("id")?.as_str()?.to_owned();
    let mut skill_cooldowns = BTreeMap::new();
    if let Some(cds) = item
        .get("skill_cooldowns")
        .and_then(serde_json::Value::as_array)
    {
        for cd in cds {
            if let (Some(sid), Some(amt)) = (
                cd.get("combat_skill_id")
                    .and_then(serde_json::Value::as_str),
                cd.get("amount").and_then(serde_json::Value::as_u64),
            ) {
                skill_cooldowns.insert(sid.to_owned(), amt as u32);
            }
        }
    }
    let skill_selection_desires = item
        .get("skill_selection_desires")
        .and_then(serde_json::Value::as_array)
        .cloned()
        .unwrap_or_default();
    let target_selection_desires = item
        .get("target_selection_desires")
        .and_then(serde_json::Value::as_array)
        .cloned()
        .unwrap_or_default();

    Some(MonsterBrainDef {
        id,
        skill_cooldowns,
        skill_selection_desires,
        target_selection_desires,
    })
}

/// Load all combat/curio effects (`<root>/effects/*.effects.darkest`).
pub(crate) fn load_effects(
    roots: &[PathBuf],
) -> Result<BTreeMap<String, EffectDef>, GamedataError> {
    let mut effects = BTreeMap::new();
    for root in roots {
        let dir = root.join("effects");
        for file in sorted_files_matching(&dir, |n| n.ends_with(".effects.darkest")) {
            let text = read_text(&file)?;
            for line in parse_darkest_str(&text) {
                if line.section == "effect" {
                    if let Some(eff) = parse_effect_line(&line) {
                        effects.insert(eff.name.clone(), eff);
                    }
                }
            }
        }
    }
    Ok(effects)
}

const STAT_DELTA_KEYS: &[&str] = &[
    "attack_rating_add",
    "defense_rating_add",
    "speed_rating_add",
    "speed_rating",
    "crit_chance_add",
    "critical_rating",
    "protection_rating_add",
];

fn parse_effect_line(line: &DarkestLine) -> Option<EffectDef> {
    let name = line.first_str("name")?;
    let raw_fields = extract_raw_fields(line);
    let stat_deltas = extract_stat_deltas(line);
    let torch_delta = extract_torch_delta(line);

    Some(EffectDef {
        name,
        target: line.first_str("target").unwrap_or_default(),
        chance: line.first_f64("chance").unwrap_or(1.0),
        duration: line.first_u32("duration"),
        stress_amount: line.first_f64("stress"),
        stress_heal: line.first_f64("healstress"),
        dot_poison: line.first_i32("dotPoison"),
        dot_bleed: line.first_i32("dotBleed"),
        stun: line.first_bool("stun"),
        heal: line.first_i32("heal"),
        push: line.first_i32("push"),
        pull: line.first_i32("pull"),
        cure: line.first_bool("cure").unwrap_or(false),
        cure_bleed: line.first_bool("cure_bleed").unwrap_or(false),
        cure_poison: line.first_bool("cure_poison").unwrap_or(false),
        guard: line.first_bool("guard").unwrap_or(false),
        swap_source_and_target: line.first_bool("swap_source_and_target").unwrap_or(false),
        clearguarded: line.first_bool("clearguarded").unwrap_or(false),
        riposte: line.first_bool("riposte").unwrap_or(false),
        stealth: line.first_bool("stealth").unwrap_or(false),
        unstealth: line.first_bool("unstealth").unwrap_or(false),
        tag: line.first_bool("tag").unwrap_or(false),
        torch_delta,
        on_hit: line.first_bool("on_hit"),
        on_miss: line.first_bool("on_miss"),
        buff_ids: line.all_strings("buff_ids"),
        key_status: line.first_str("keyStatus"),
        monster_type: line.first_str("monsterType"),
        damage_low_multiply: line.first_f64("damage_low_multiply"),
        damage_high_multiply: line.first_f64("damage_high_multiply"),
        untag: line.first_bool("untag").unwrap_or(false),
        unstun: line.first_bool("unstun").unwrap_or(false),
        clear_debuff: line.first_bool("clear_debuff").unwrap_or(false),
        clear_guarding: line.first_bool("clearguarding").unwrap_or(false),
        shuffle_target: bare_flag_present(line, "shuffletarget"),
        shuffle_party: bare_flag_present(line, "shuffleparty"),
        dot_stress: line.first_i32("dotStress"),
        clear_dot_stress: line.first_bool("clearDotStress").unwrap_or(false),
        buff_type: line.first_str("buff_type"),
        buff_amount: line.first_f64("buff_amount"),
        buff_duration_type: line.first_str("buff_duration_type"),
        set_mode: line.first_str("set_mode"),
        performer_rank_target: line.first_bool("performer_rank_target").unwrap_or(false),
        capture: line.first_bool("capture").unwrap_or(false),
        control: line.first_i32("control"),
        kill_enemy_types: line.first_str("kill_enemy_types"),
        combat_stat_buff: line.first_bool("combat_stat_buff").unwrap_or(false),
        curio_result_type: line.first_str("curio_result_type"),
        disease: line.first_str("disease"),
        summon_monsters: line.all_strings("summon_monsters"),
        stat_deltas,
        raw_fields,
    })
}

/// Bare flags like `.shuffletarget` / `.shuffleparty` have no value token (`vals` is empty -> `null` in JSON).
fn bare_flag_present(line: &DarkestLine, key: &str) -> bool {
    line.fields.contains_key(key) && line.first_bool(key).unwrap_or(true)
}

fn extract_raw_fields(line: &DarkestLine) -> BTreeMap<String, serde_json::Value> {
    let mut raw_fields = BTreeMap::new();
    for (k, vals) in &line.fields {
        let jv = match vals.as_slice() {
            [] => serde_json::Value::Null,
            [single] => single.to_json_value(),
            many => {
                serde_json::Value::Array(many.iter().map(DarkestValue::to_json_value).collect())
            }
        };
        raw_fields.insert(k.clone(), jv);
    }
    raw_fields
}

fn extract_stat_deltas(line: &DarkestLine) -> BTreeMap<String, f64> {
    let mut deltas = BTreeMap::new();
    for &key in STAT_DELTA_KEYS {
        if let Some(val) = line.first_f64(key) {
            deltas.insert(key.to_owned(), val);
        }
    }
    deltas
}

fn extract_torch_delta(line: &DarkestLine) -> Option<i32> {
    match (
        line.first_i32("torch_increase"),
        line.first_i32("torch_decrease"),
    ) {
        (Some(inc), Some(dec)) => Some(inc - dec),
        (Some(inc), None) => Some(inc),
        (None, Some(dec)) => Some(-dec),
        (None, None) => None,
    }
}

/// Load all buff definitions (`<root>/shared/buffs/*.buffs.json`).
pub(crate) fn load_buffs(roots: &[PathBuf]) -> Result<BTreeMap<String, BuffDef>, GamedataError> {
    let mut buffs = BTreeMap::new();
    for root in roots {
        let dir = root.join("shared").join("buffs");
        for file in sorted_files_matching(&dir, |n| n.ends_with(".buffs.json")) {
            let val = read_json_value(&file)?;
            let Some(arr) = val.get("buffs").and_then(serde_json::Value::as_array) else {
                continue;
            };
            for item in arr {
                if let Some(buff) = parse_buff(item) {
                    buffs.insert(buff.id.clone(), buff);
                }
            }
        }
    }
    Ok(buffs)
}

fn parse_buff(item: &serde_json::Value) -> Option<BuffDef> {
    let id = item.get("id")?.as_str()?.to_owned();
    let rule_data = item.get("rule_data");
    Some(BuffDef {
        id,
        stat_type: json_str(item, "stat_type"),
        stat_sub_type: json_str(item, "stat_sub_type"),
        amount: item
            .get("amount")
            .and_then(serde_json::Value::as_f64)
            .unwrap_or(0.0),
        rule_type: json_str(item, "rule_type"),
        is_false_rule: item
            .get("is_false_rule")
            .and_then(serde_json::Value::as_bool)
            .unwrap_or(false),
        rule_float: rule_data
            .and_then(|rd| rd.get("float"))
            .and_then(serde_json::Value::as_f64)
            .unwrap_or(0.0),
        rule_string: rule_data.map_or_else(String::new, |rd| json_str(rd, "string")),
    })
}

pub(crate) fn sorted_subdirs(dir: &Path) -> Vec<PathBuf> {
    let Ok(entries) = fs::read_dir(dir) else {
        return Vec::new();
    };
    let mut out: Vec<PathBuf> = entries
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.is_dir())
        .collect();
    out.sort();
    out
}

pub(crate) fn sorted_files_matching<F>(dir: &Path, predicate: F) -> Vec<PathBuf>
where
    F: Fn(&str) -> bool,
{
    let Ok(entries) = fs::read_dir(dir) else {
        return Vec::new();
    };
    let mut out: Vec<PathBuf> = entries
        .flatten()
        .map(|e| e.path())
        .filter(|p| {
            p.is_file()
                && p.file_name()
                    .and_then(|n| n.to_str())
                    .is_some_and(&predicate)
        })
        .collect();
    out.sort();
    out
}

pub(crate) fn read_text(path: &Path) -> Result<String, GamedataError> {
    fs::read_to_string(path).map_err(|source| GamedataError::Io {
        path: path.to_path_buf(),
        source,
    })
}

pub(crate) fn read_json_value(path: &Path) -> Result<serde_json::Value, GamedataError> {
    let text = read_text(path)?;
    let cleaned = text.strip_prefix('\u{feff}').unwrap_or(&text);
    serde_json::from_str(cleaned).map_err(|source| GamedataError::Json {
        path: path.to_path_buf(),
        source,
    })
}

pub(crate) fn json_str(v: &serde_json::Value, key: &str) -> String {
    v.get(key)
        .and_then(serde_json::Value::as_str)
        .unwrap_or("")
        .to_owned()
}
