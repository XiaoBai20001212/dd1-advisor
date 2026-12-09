use dd1_dson::dd_hash;
use dd1_model::GameData;
use std::collections::{BTreeMap, HashMap};

/// Well-known region, quest, root, and stat-event tokens referenced by hash in DD1 saves.
const KNOWN_SYSTEM_TOKENS: &[&str] = &[
    "base_root",
    "crypts",
    "weald",
    "warrens",
    "cove",
    "darkestdungeon",
    "town",
    "old_road",
    "tutorial",
    "courtyard",
    "farmstead",
    "plot_tutorial_crypts",
    "plot_darkest_dungeon_1",
    "plot_darkest_dungeon_2",
    "plot_darkest_dungeon_3",
    "plot_darkest_dungeon_4",
    "plot_quest_town_invasion_0",
    "quest_finished",
    "quest_failed",
    "hero_died",
    "monster_killed",
];

/// Build a reverse `dd_hash` lookup dictionary (`HashMap<i32, String>`) covering all known
/// heroes, monsters, combat/camping skills, upgrade trees, areas, buildings, quirks, trinkets,
/// curios, supplies, town events, and system tokens.
#[must_use]
pub fn build_hash_dictionary(gamedata: &GameData) -> HashMap<i32, String> {
    let mut dict = HashMap::with_capacity(8192);

    for &tok in KNOWN_SYSTEM_TOKENS {
        insert_hash(&mut dict, tok);
    }

    insert_hero_hashes(gamedata, &mut dict);
    insert_monster_and_effect_hashes(gamedata, &mut dict);
    insert_world_hashes(gamedata, &mut dict);
    insert_localization_derived_hashes(gamedata, &mut dict);

    dict
}

/// Convert a `HashMap<i32, String>` into deterministic `BTreeMap<i32, String>` for `GameData`.
#[must_use]
pub fn build_sorted_hash_dict(gamedata: &GameData) -> BTreeMap<i32, String> {
    build_hash_dictionary(gamedata).into_iter().collect()
}

fn insert_hero_hashes(gamedata: &GameData, dict: &mut HashMap<i32, String>) {
    for (hero_id, hero) in &gamedata.heroes {
        insert_hash(dict, hero_id);
        insert_hash(dict, &format!("{hero_id}.weapon"));
        insert_hash(dict, &format!("{hero_id}.armour"));
        for skill_id in hero.combat_skills.keys() {
            insert_hash(dict, skill_id);
            insert_hash(dict, &format!("{hero_id}.{skill_id}"));
        }
    }

    for tree_id in gamedata.hero_upgrades.keys() {
        insert_hash(dict, tree_id);
    }

    // Camping skill upgrades in `persist.upgrades.json` hash `<hero_class>.<camping_skill_id>`.
    for (skill_id, skill) in &gamedata.camping_skills {
        insert_hash(dict, skill_id);
        for hero_class in &skill.hero_classes {
            insert_hash(dict, &format!("{hero_class}.{skill_id}"));
        }
    }
}

fn insert_monster_and_effect_hashes(gamedata: &GameData, dict: &mut HashMap<i32, String>) {
    for (variant_id, monster) in &gamedata.monsters {
        insert_hash(dict, variant_id);
        insert_hash(dict, &monster.base_class);
        for skill in &monster.skills {
            insert_hash(dict, &skill.id);
        }
    }
    for brain_id in gamedata.monster_brains.keys() {
        insert_hash(dict, brain_id);
    }
    for effect_name in gamedata.effects.keys() {
        insert_hash(dict, effect_name);
    }
    for buff_id in gamedata.buffs.keys() {
        insert_hash(dict, buff_id);
    }
}

fn insert_world_hashes(gamedata: &GameData, dict: &mut HashMap<i32, String>) {
    for building_id in gamedata.buildings.keys() {
        insert_hash(dict, building_id);
    }
    for tree_id in gamedata.building_upgrades.keys() {
        insert_hash(dict, tree_id);
    }
    for quirk_id in gamedata.quirks.keys() {
        insert_hash(dict, quirk_id);
    }
    for trinket_id in gamedata.trinkets.keys() {
        insert_hash(dict, trinket_id);
    }
    for curio_id in gamedata.curios.keys() {
        insert_hash(dict, curio_id);
    }
    for supply_id in gamedata.supplies.keys() {
        insert_hash(dict, supply_id);
    }
    for event_id in gamedata.town_events.keys() {
        insert_hash(dict, event_id);
    }
}

fn insert_localization_derived_hashes(gamedata: &GameData, dict: &mut HashMap<i32, String>) {
    const PREFIXES: &[&str] = &[
        "town_event_title_",
        "dungeon_name_",
        "town_name_",
        "hero_class_name_",
        "str_curio_title_",
        "str_quirk_name_",
        "str_caretaker_goal_",
    ];
    for key in gamedata.localization_zh.keys() {
        for prefix in PREFIXES {
            if let Some(suffix) = key.strip_prefix(prefix) {
                if !suffix.is_empty() {
                    insert_hash(dict, suffix);
                }
            }
        }
    }
}

fn insert_hash(dict: &mut HashMap<i32, String>, token: &str) {
    dict.entry(dd_hash(token.as_bytes()))
        .or_insert_with(|| token.to_owned());
}
