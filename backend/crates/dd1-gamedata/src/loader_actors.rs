use crate::darkest_parser::{parse_darkest_str, parse_launch_ranks, DarkestLine};
use crate::error::GamedataError;
use crate::loader_combat::{read_text, sorted_files_matching, sorted_subdirs};
use dd1_model::{
    CombatSkillLevel, HeroArmourRank, HeroClassDef, HeroWeaponRank, MonsterSkillDef,
    MonsterVariantDef, Resistances,
};
use std::collections::BTreeMap;
use std::path::PathBuf;

/// Load extra stack limits (`inventory/*extra_stack_limits*.darkest`), e.g. `antiquarian_gold -> 750`.
pub(crate) fn load_extra_stack_limits(
    roots: &[PathBuf],
) -> Result<BTreeMap<String, i32>, GamedataError> {
    let mut map = BTreeMap::new();
    for root in roots {
        let dir = root.join("inventory");
        for file in sorted_files_matching(&dir, |n| n.ends_with(".extra_stack_limits.darkest")) {
            let text = read_text(&file)?;
            for line in parse_darkest_str(&text) {
                if line.section == "extra_stack_limit" {
                    if let (Some(id), Some(amount)) =
                        (line.first_str("id"), line.first_i32("amount"))
                    {
                        map.insert(id, amount);
                    }
                }
            }
        }
    }
    Ok(map)
}

/// Load all hero class definitions (`<root>/heroes/<id>/<id>.info.darkest`) across layered roots.
pub(crate) fn load_heroes(
    roots: &[PathBuf],
    extra_stacks: &BTreeMap<String, i32>,
) -> Result<BTreeMap<String, HeroClassDef>, GamedataError> {
    let mut heroes = BTreeMap::new();
    for root in roots {
        let heroes_dir = root.join("heroes");
        for hero_dir in sorted_subdirs(&heroes_dir) {
            let Some(hero_id) = hero_dir.file_name().and_then(|n| n.to_str()) else {
                continue;
            };
            let info_path = hero_dir.join(format!("{hero_id}.info.darkest"));
            if !info_path.is_file() {
                continue;
            }
            let text = read_text(&info_path)?;
            let def = parse_hero_darkest(hero_id, &text, extra_stacks);
            heroes.insert(hero_id.to_owned(), def);
        }
    }
    Ok(heroes)
}

fn parse_hero_darkest(
    hero_id: &str,
    text: &str,
    extra_stacks: &BTreeMap<String, i32>,
) -> HeroClassDef {
    let mut hero = HeroClassDef {
        id: hero_id.to_owned(),
        ..Default::default()
    };

    for line in parse_darkest_str(text) {
        match line.section.as_str() {
            "resistances" => hero.resistances = parse_hero_resistances(&line),
            "crit" => hero.crit_effects.extend(line.all_strings("effects")),
            "weapon" => hero
                .weapons
                .push(parse_weapon_rank(&line, hero.weapons.len() as u32)),
            "armour" => hero
                .armours
                .push(parse_armour_rank(&line, hero.armours.len() as u32)),
            "combat_skill" => {
                if let Some(skill) = parse_combat_skill_level(&line) {
                    hero.combat_skills
                        .entry(skill.id.clone())
                        .or_default()
                        .push(skill);
                }
            }
            "tag" => {
                if let Some(tag) = line.first_str("id") {
                    hero.tags.push(tag);
                }
            }
            "id_index" => hero.id_index = line.first_i32("index").unwrap_or(0),
            "extra_stack_limit" => {
                if let Some(stack_id) = line.first_str("id") {
                    hero.extra_stack_limit = extra_stacks.get(&stack_id).copied();
                }
            }
            "extra_battle_loot" => hero.extra_battle_loot = line.first_str("code"),
            "extra_curio_loot" => hero.extra_curio_loot = line.first_str("code"),
            _ => {}
        }
    }

    for levels in hero.combat_skills.values_mut() {
        levels.sort_by_key(|lvl| lvl.level);
    }
    hero
}

fn parse_hero_resistances(line: &DarkestLine) -> Resistances {
    Resistances {
        stun: line.first_f64("stun").unwrap_or(0.0),
        poison: line.first_f64("poison").unwrap_or(0.0),
        bleed: line.first_f64("bleed").unwrap_or(0.0),
        disease: line.first_f64("disease").unwrap_or(0.0),
        move_resist: line.first_f64("move").unwrap_or(0.0),
        debuff: line.first_f64("debuff").unwrap_or(0.0),
        death_blow: line.first_f64("death_blow").unwrap_or(0.0),
        trap: line.first_f64("trap").unwrap_or(0.0),
    }
}

fn parse_weapon_rank(line: &DarkestLine, rank: u32) -> HeroWeaponRank {
    let dmg = line.all_i32("dmg");
    HeroWeaponRank {
        rank,
        name: line.first_str("name").unwrap_or_default(),
        atk: line.first_f64("atk").unwrap_or(0.0),
        dmg_min: dmg.first().copied().unwrap_or(0),
        dmg_max: dmg.get(1).copied().unwrap_or(0),
        crit: line.first_f64("crit").unwrap_or(0.0),
        spd: line.first_i32("spd").unwrap_or(0),
    }
}

fn parse_armour_rank(line: &DarkestLine, rank: u32) -> HeroArmourRank {
    HeroArmourRank {
        rank,
        name: line.first_str("name").unwrap_or_default(),
        def: line.first_f64("def").unwrap_or(0.0),
        prot: line.first_f64("prot").unwrap_or(0.0),
        hp: line.first_i32("hp").unwrap_or(0),
        spd: line.first_i32("spd").unwrap_or(0),
    }
}

fn parse_combat_skill_level(line: &DarkestLine) -> Option<CombatSkillLevel> {
    let id = line.first_str("id")?;
    let skill_type = line.first_str("type").unwrap_or_default();
    let target_spec = line.first_str("target").unwrap_or_default();
    let heal = line.all_i32("heal");
    let mv = line.all_i32("move");
    let mut effects = line.all_strings("effect");
    effects.extend(line.all_strings("human_effects"));
    effects.extend(line.all_strings("beast_effects"));

    // Engine rule: attack skills default to `is_crit_valid = true` unless explicitly false;
    // pure healing skills (no attack type) use separate heal-crit rules.
    let default_crit_valid = !skill_type.is_empty() && heal.is_empty();
    let is_crit_valid = line
        .first_bool("is_crit_valid")
        .unwrap_or(default_crit_valid);
    let default_self_target = target_spec.is_empty() || target_spec.starts_with('@');
    let self_target_valid = line
        .first_bool("self_target_valid")
        .unwrap_or(default_self_target);

    Some(CombatSkillLevel {
        id,
        level: line.first_u32("level").unwrap_or(0),
        skill_type,
        atk: line.first_f64("atk").unwrap_or(0.0),
        dmg_mod: line.first_f64("dmg").unwrap_or(0.0),
        crit_mod: line.first_f64("crit").unwrap_or(0.0),
        heal_min: heal.first().copied(),
        heal_max: heal.get(1).copied(),
        launch_ranks: parse_launch_ranks(&line.first_str("launch").unwrap_or_default()),
        target_spec,
        move_back: mv.first().copied().unwrap_or(0),
        move_forward: mv.get(1).copied().unwrap_or(0),
        is_crit_valid,
        is_stall_invalidating: line.first_bool("is_stall_invalidating"),
        per_battle_limit: line.first_u32("per_battle_limit"),
        valid_modes: line.all_strings("valid_modes"),
        ignore_protection: line.first_bool("ignore_protection").unwrap_or(false),
        ignore_guard: line.first_bool("ignore_guard").unwrap_or(false),
        ignore_stealth: line.first_bool("ignore_stealth").unwrap_or(false),
        self_target_valid,
        is_continue_turn: line.first_bool("is_continue_turn").unwrap_or(false),
        effects,
    })
}

/// Load all monster variants (`<root>/monsters/<class>/<variant>/<variant>.info.darkest`).
pub(crate) fn load_monsters(
    roots: &[PathBuf],
) -> Result<BTreeMap<String, MonsterVariantDef>, GamedataError> {
    let mut monsters = BTreeMap::new();
    for root in roots {
        let monsters_dir = root.join("monsters");
        for class_dir in sorted_subdirs(&monsters_dir) {
            let Some(base_class) = class_dir.file_name().and_then(|n| n.to_str()) else {
                continue;
            };
            for var_dir in sorted_subdirs(&class_dir) {
                let Some(variant_id) = var_dir.file_name().and_then(|n| n.to_str()) else {
                    continue;
                };
                let info_path = var_dir.join(format!("{variant_id}.info.darkest"));
                if !info_path.is_file() {
                    continue;
                }
                let text = read_text(&info_path)?;
                monsters.insert(
                    variant_id.to_owned(),
                    parse_monster_darkest(base_class, variant_id, &text),
                );
            }
        }
    }
    Ok(monsters)
}

fn parse_monster_darkest(base_class: &str, variant_id: &str, text: &str) -> MonsterVariantDef {
    let mut m = MonsterVariantDef {
        id: variant_id.to_owned(),
        base_class: base_class.to_owned(),
        size: 1,
        turns_per_round: 1,
        ..Default::default()
    };

    for line in parse_darkest_str(text) {
        match line.section.as_str() {
            "display" => m.size = line.first_u32("size").unwrap_or(1) as u8,
            "enemy_type" => {
                if let Some(et) = line.first_str("id") {
                    m.enemy_types.push(et);
                }
            }
            "stats" => apply_monster_stats(&line, &mut m),
            "initiative" => {
                m.turns_per_round = line.first_u32("number_of_turns_per_round").unwrap_or(1);
            }
            "monster_brain" => m.monster_brain_id = line.first_str("id").unwrap_or_default(),
            "skill" => {
                if let Some(skill) = parse_monster_skill(&line) {
                    m.skills.push(skill);
                }
            }
            "spawn" => {
                m.spawn_effects.extend(line.all_strings("effects"));
                m.spawn_effects.extend(line.all_strings("effect"));
            }
            "loot" if m.loot_code.is_empty() => {
                m.loot_code = line.first_str("code").unwrap_or_default();
                m.loot_count = line.first_u32("count").unwrap_or(0);
            }
            _ => {}
        }
    }
    m
}

fn apply_monster_stats(line: &DarkestLine, m: &mut MonsterVariantDef) {
    m.hp = line.first_i32("hp").unwrap_or(0);
    m.def = line.first_f64("def").unwrap_or(0.0);
    m.prot = line.first_f64("prot").unwrap_or(0.0);
    m.spd = line.first_i32("spd").unwrap_or(0);
    m.resistances = Resistances {
        stun: line.first_f64("stun_resist").unwrap_or(0.0),
        poison: line.first_f64("poison_resist").unwrap_or(0.0),
        bleed: line.first_f64("bleed_resist").unwrap_or(0.0),
        disease: line.first_f64("disease_resist").unwrap_or(0.0),
        move_resist: line.first_f64("move_resist").unwrap_or(0.0),
        debuff: line.first_f64("debuff_resist").unwrap_or(0.0),
        death_blow: line.first_f64("death_blow_resist").unwrap_or(0.0),
        trap: line.first_f64("trap_resist").unwrap_or(0.0),
    };
}

fn parse_monster_skill(line: &DarkestLine) -> Option<MonsterSkillDef> {
    let id = line.first_str("id")?;
    let dmg = line.all_i32("dmg");
    Some(MonsterSkillDef {
        id,
        skill_type: line.first_str("type").unwrap_or_default(),
        atk: line.first_f64("atk").unwrap_or(0.0),
        dmg_min: dmg.first().copied().unwrap_or(0),
        dmg_max: dmg.get(1).copied().unwrap_or(0),
        crit: line.first_f64("crit").unwrap_or(0.0),
        launch_ranks: parse_launch_ranks(&line.first_str("launch").unwrap_or_default()),
        target_spec: line.first_str("target").unwrap_or_default(),
        effects: line.all_strings("effect"),
    })
}
