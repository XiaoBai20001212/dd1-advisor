//! Single-source official Simplified Chinese label dictionary (`GET /api/labels`, `WAVE2_DESIGN` §4.1).

use crate::display_label_defaults::{
    BASE_BUILDINGS, BASE_DUNGEONS, BASE_HEIRLOOMS, BASE_QUEST_TYPES, BASE_RESISTANCES,
    BASE_TRINKET_RARITIES, BASE_UPGRADE_TREES,
};
pub use crate::hero_meta::{build_hero_view_meta, hero_action_meta, HeroViewMeta};
use dd1_gamedata::LocalizationRef;
use dd1_model::GameData;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

/// Static single-source official Simplified Chinese label dictionary served by `GET /api/labels`.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct DisplayLabels {
    pub game_fingerprint: String,
    pub buildings: BTreeMap<String, String>,
    pub dungeons: BTreeMap<String, String>,
    pub heirlooms: BTreeMap<String, String>,
    pub heirloom_short: BTreeMap<String, String>,
    pub trinket_rarities: BTreeMap<String, String>,
    pub upgrade_trees: BTreeMap<String, String>,
    pub resistances: BTreeMap<String, String>,
    pub quest_types: BTreeMap<String, String>,
}

/// Build the full `DisplayLabels` dictionary directly from `gamedata.localization_zh`.
#[must_use]
pub fn build_display_labels(gamedata: &GameData) -> DisplayLabels {
    let loc = LocalizationRef::new(&gamedata.localization_zh);
    let buildings = collect_with_keys(
        BASE_BUILDINGS,
        gamedata.buildings.keys(),
        "town_name_",
        &loc,
    );
    let mut dungeons = collect_prefixed(BASE_DUNGEONS, "dungeon_name_", &loc);
    extend_loc_prefix(&mut dungeons, "dungeon_name_", &gamedata.localization_zh);

    let heirlooms = BASE_HEIRLOOMS
        .iter()
        .map(|&(id, fb, _)| {
            let key = format!("str_inventory_title_heirloom{id}");
            (id.to_owned(), loc.first(&key).unwrap_or(fb).to_owned())
        })
        .collect();
    let heirloom_short = BASE_HEIRLOOMS
        .iter()
        .map(|&(id, _, short)| (id.to_owned(), short.to_owned()))
        .collect();

    let mut trinket_rarities = collect_with_keys(
        BASE_TRINKET_RARITIES,
        gamedata.trinket_rarities.keys(),
        "trinket_rarity_",
        &loc,
    );
    extend_loc_prefix(
        &mut trinket_rarities,
        "trinket_rarity_",
        &gamedata.localization_zh,
    );
    for (id, val) in &mut trinket_rarities {
        *val = format_rarity_zh(id, val);
    }

    let mut upgrade_trees = collect_with_keys(
        BASE_UPGRADE_TREES,
        gamedata.building_upgrades.keys(),
        "upgrade_tree_name_",
        &loc,
    );
    for (key, val) in &mut upgrade_trees {
        *val = annotate_tree_zh(key, val);
    }

    let mut resistances = collect_prefixed(BASE_RESISTANCES, "resistance_name_", &loc);
    extend_loc_prefix(
        &mut resistances,
        "resistance_name_",
        &gamedata.localization_zh,
    );
    let quest_types = BASE_QUEST_TYPES
        .iter()
        .map(|&(k, v)| (k.to_owned(), v.to_owned()))
        .collect();

    DisplayLabels {
        game_fingerprint: gamedata.game_fingerprint.clone(),
        buildings,
        dungeons,
        heirlooms,
        heirloom_short,
        trinket_rarities,
        upgrade_trees,
        resistances,
        quest_types,
    }
}

fn collect_prefixed(
    defaults: &[(&str, &str)],
    prefix: &str,
    loc: &LocalizationRef<'_>,
) -> BTreeMap<String, String> {
    defaults
        .iter()
        .map(|&(id, fb)| {
            let key = format!("{prefix}{id}");
            (id.to_owned(), loc.first(&key).unwrap_or(fb).to_owned())
        })
        .collect()
}

fn collect_with_keys<'a>(
    defaults: &[(&str, &str)],
    extra: impl Iterator<Item = &'a String>,
    prefix: &str,
    loc: &LocalizationRef<'_>,
) -> BTreeMap<String, String> {
    let mut map = collect_prefixed(defaults, prefix, loc);
    for id in extra {
        map.entry(id.clone())
            .or_insert_with(|| loc.first(&format!("{prefix}{id}")).unwrap_or(id).to_owned());
    }
    map
}

fn extend_loc_prefix(
    target: &mut BTreeMap<String, String>,
    prefix: &str,
    loc: &BTreeMap<String, Vec<String>>,
) {
    for (k, vals) in loc {
        if let Some(id) = k.strip_prefix(prefix) {
            if let Some(val) = vals.iter().find(|s| !s.is_empty()) {
                target.entry(id.to_owned()).or_insert_with(|| val.clone());
            }
        }
    }
}

fn format_rarity_zh(id: &str, base: &str) -> String {
    let src = match id {
        "collector" => Some("收集者"),
        "courtier" => Some("侍从"),
        "madman" => Some("疯子"),
        _ => None,
    };
    match src {
        Some(s) if !base.contains('（') => format!("{base}（{s}）"),
        _ => base.to_owned(),
    }
}

fn annotate_tree_zh(key: &str, base: &str) -> String {
    let hint = match key {
        "blacksmith.cost" => Some("锻造折扣"),
        "guild.cost" => Some("技能折扣"),
        "sanitarium.cost" => Some("特质折扣"),
        "sanitarium.disease_quirk_cost" => Some("治病折扣"),
        "nomad_wagon.cost" => Some("饰品折扣"),
        "camping_trainer.cost" => Some("扎营折扣"),
        _ => None,
    };
    match hint {
        Some(h) if !base.contains('（') => format!("{base}（{h}）"),
        _ => base.to_owned(),
    }
}
