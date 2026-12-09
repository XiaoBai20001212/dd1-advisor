use crate::error::GamedataError;
use crate::loader::fnv_mix;
use crate::localization::LocalizationRef;
use crate::snapshot_estate::{
    extract_dungeon_levels, extract_enabled_dlcs, extract_quests, extract_trinket_storage,
    extract_wallet,
};
use crate::snapshot_heroes::{decode_roster_heroes, decode_stage_coach_recruits};
use crate::snapshot_town::{
    build_building_snapshots, extract_free_upgrade_tags, extract_nomad_trinkets, extract_town_event,
};
use crate::snapshot_upgrades::{decode_upgrades, extract_building_occupancy};
use dd1_dson::{dd_hash, parse_file, DsonDocument, DsonValue, SourceFormat};
use dd1_model::{is_valid_profile_dir, GameData, ModeOverrideData, SaveSnapshot, UnknownFieldNote};
use std::collections::BTreeMap;
use std::fs;
use std::path::Path;

/// Core `persist.*.json` save files used for snapshot assembly, fingerprinting, and integrity checks.
pub const CORE_SAVE_FILES: &[&str] = &[
    "persist.game.json",
    "persist.campaign_log.json",
    "persist.estate.json",
    "persist.roster.json",
    "persist.town.json",
    "persist.quest.json",
    "persist.upgrades.json",
    "persist.progression.json",
    "persist.town_event.json",
];

/// Strictly read-only load and assemble a live `SaveSnapshot` from a DD1 profile directory.
pub fn load_save_snapshot(
    save_dir: &Path,
    gamedata: &GameData,
) -> Result<SaveSnapshot, GamedataError> {
    if !is_valid_profile_dir(save_dir) {
        return Err(GamedataError::InvalidSaveDir {
            path: save_dir.to_path_buf(),
        });
    }

    let loc = LocalizationRef::new(&gamedata.localization_zh);
    let mut unknown = Vec::new();

    let game_doc = load_required_save_doc(save_dir, "persist.game.json", &mut unknown)?;
    let log_doc = load_optional_save_doc(save_dir, "persist.campaign_log.json", &mut unknown)?;
    let estate_doc = load_optional_save_doc(save_dir, "persist.estate.json", &mut unknown)?;
    let roster_doc = load_optional_save_doc(save_dir, "persist.roster.json", &mut unknown)?;
    let town_doc = load_optional_save_doc(save_dir, "persist.town.json", &mut unknown)?;
    let quest_doc = load_optional_save_doc(save_dir, "persist.quest.json", &mut unknown)?;
    let upgrades_doc = load_optional_save_doc(save_dir, "persist.upgrades.json", &mut unknown)?;
    let prog_doc = load_optional_save_doc(save_dir, "persist.progression.json", &mut unknown)?;
    let event_doc = load_optional_save_doc(save_dir, "persist.town_event.json", &mut unknown)?;

    let game_root = doc_payload(&game_doc);
    let log_root = log_doc.as_ref().map(doc_payload);
    let estate_root = estate_doc.as_ref().map(doc_payload);
    let roster_root = roster_doc.as_ref().map(doc_payload);
    let town_root = town_doc.as_ref().map(doc_payload);
    let quest_root = quest_doc.as_ref().map(doc_payload);
    let upgrades_root = upgrades_doc.as_ref().map(doc_payload);
    let prog_root = prog_doc.as_ref().map(doc_payload);
    let event_root = event_doc.as_ref().map(doc_payload);

    let game_mode = game_root
        .get("game_mode")
        .and_then(DsonValue::as_str)
        .unwrap_or("base")
        .to_owned();
    let resolve_thresholds = mode_u32_table(&game_mode, "resolve_level_thresholds", gamedata)
        .unwrap_or_else(|| gamedata.progression.resolve_level_thresholds.clone());
    let dungeon_thresholds = mode_u32_table(&game_mode, "dungeon_level_threshold_table", gamedata)
        .unwrap_or_else(|| gamedata.progression.dungeon_level_threshold_table.clone());

    let total_quests_finished = prog_root
        .and_then(|v| v.get("total_quests_finished"))
        .and_then(DsonValue::as_i32)
        .unwrap_or(0)
        .max(0) as u32;
    let dungeon_levels = extract_dungeon_levels(prog_root, &dungeon_thresholds);
    let highest_dungeon_level = dungeon_levels.values().copied().max().unwrap_or(0);

    let upgrades = decode_upgrades(upgrades_root, gamedata, &game_mode, &mut unknown);
    let occupancy = extract_building_occupancy(town_root);
    let buildings = build_building_snapshots(
        gamedata,
        &loc,
        &upgrades,
        total_quests_finished,
        highest_dungeon_level,
    );

    let roster = decode_roster_heroes(
        roster_root,
        gamedata,
        &loc,
        &upgrades,
        &occupancy,
        &resolve_thresholds,
        &mut unknown,
    );
    let stage_coach_recruits = decode_stage_coach_recruits(
        town_root,
        gamedata,
        &loc,
        &upgrades,
        &resolve_thresholds,
        &mut unknown,
    );

    let discount_available = event_root
        .and_then(|v| v.get("nomad_wagon_trinket_discount_available"))
        .and_then(DsonValue::as_bool)
        .unwrap_or(false);
    let event_discount = if discount_available {
        event_root
            .and_then(|v| v.get("nomad_wagon_trinket_discount"))
            .and_then(DsonValue::as_f32)
            .unwrap_or(0.0)
    } else {
        0.0
    };
    let nomad_cost_level = upgrades
        .building_tree_levels
        .get("nomad_wagon.cost")
        .copied()
        .unwrap_or(0);

    Ok(SaveSnapshot {
        estate_name: game_root
            .get("estatename")
            .and_then(DsonValue::as_str)
            .unwrap_or("")
            .to_owned(),
        game_mode,
        week: log_root
            .and_then(|v| v.get("total_weeks"))
            .and_then(DsonValue::as_i32)
            .unwrap_or(1)
            .max(1) as u32,
        in_raid: game_root
            .get("inraid")
            .and_then(DsonValue::as_bool)
            .unwrap_or(false),
        total_quests_finished,
        enabled_dlcs: extract_enabled_dlcs(game_root),
        installed_dlcs: gamedata
            .installed_dlcs
            .iter()
            .map(|d| d.id.clone())
            .collect(),
        wallet: extract_wallet(estate_root, &mut unknown),
        dungeon_levels,
        buildings,
        roster,
        stage_coach_recruits,
        trinket_storage: extract_trinket_storage(estate_root, gamedata, &loc, &mut unknown),
        nomad_wagon_trinkets: extract_nomad_trinkets(
            town_root,
            gamedata,
            &loc,
            nomad_cost_level,
            event_discount,
            &mut unknown,
        ),
        quests: extract_quests(quest_root, &loc, &mut unknown),
        town_event: extract_town_event(event_root, gamedata, &loc, &mut unknown),
        active_free_upgrade_tags: extract_free_upgrade_tags(event_root),
        estate_items: BTreeMap::new(),
        raid_live: None,
        unknown_fields: unknown,
    })
}

/// Compute a deterministic content fingerprint over core `persist.*.json` files (strictly read-only).
pub fn compute_save_fingerprint(save_dir: &Path) -> Result<String, GamedataError> {
    if !is_valid_profile_dir(save_dir) {
        return Err(GamedataError::InvalidSaveDir {
            path: save_dir.to_path_buf(),
        });
    }

    let mut h1: u64 = 0xcbf2_9ce4_8422_2325;
    let mut h2: u64 = 0x1000_0000_01b3_c5f1;
    for &file_name in CORE_SAVE_FILES {
        let path = save_dir.join(file_name);
        if !path.is_file() {
            continue;
        }
        let bytes = fs::read(&path).map_err(|source| GamedataError::Io { path, source })?;
        fnv_mix(&mut h1, &mut h2, file_name.as_bytes());
        fnv_mix(&mut h1, &mut h2, &(bytes.len() as u64).to_le_bytes());
        fnv_mix(&mut h1, &mut h2, &bytes);
    }
    Ok(format!("{h1:016x}{h2:016x}"))
}

/// Derive a deterministic zero-jitter planning seed from `week` + `save_fingerprint` (`CONTRACT.md`).
#[must_use]
pub fn compute_plan_seed(week: u32, save_fingerprint: &str) -> i64 {
    let key = format!("{week}:{save_fingerprint}");
    i64::from(dd_hash(key.as_bytes()) as u32)
}

fn load_required_save_doc(
    save_dir: &Path,
    file_name: &str,
    unknown: &mut Vec<UnknownFieldNote>,
) -> Result<DsonDocument, GamedataError> {
    let path = save_dir.join(file_name);
    let doc = parse_file(&path).map_err(|source| GamedataError::Dson { path, source })?;
    audit_unknown_fields(file_name, &doc, unknown);
    Ok(doc)
}

fn load_optional_save_doc(
    save_dir: &Path,
    file_name: &str,
    unknown: &mut Vec<UnknownFieldNote>,
) -> Result<Option<DsonDocument>, GamedataError> {
    let path = save_dir.join(file_name);
    if !path.is_file() {
        return Ok(None);
    }
    let doc = parse_file(&path).map_err(|source| GamedataError::Dson { path, source })?;
    audit_unknown_fields(file_name, &doc, unknown);
    Ok(Some(doc))
}

fn doc_payload(doc: &DsonDocument) -> &DsonValue {
    if doc.format == SourceFormat::PlaintextJson {
        if let Some(data) = doc.root.get("data") {
            return data;
        }
    }
    &doc.root
}

fn audit_unknown_fields(file_name: &str, doc: &DsonDocument, unknown: &mut Vec<UnknownFieldNote>) {
    for (path, len) in doc.root.collect_opaque_paths() {
        unknown.push(UnknownFieldNote {
            source_file: file_name.to_owned(),
            path,
            detail: format!("未识别二进制 Opaque 字段（{len} 字节）"),
        });
    }

    let known = known_top_keys_for(file_name);
    if known.is_empty() {
        return;
    }
    if let Some(entries) = doc_payload(doc).entries() {
        for (key, _) in entries {
            if !known.contains(&key.as_str()) {
                unknown.push(UnknownFieldNote {
                    source_file: file_name.to_owned(),
                    path: key.clone(),
                    detail: "存档顶层存在未纳入建模的新字段".to_owned(),
                });
            }
        }
    }
}

fn known_top_keys_for(file_name: &str) -> &'static [&'static str] {
    match file_name {
        "persist.game.json" => &[
            "version",
            "totalelapsed",
            "inraid",
            "raiddungeon",
            "raid_save",
            "estatename",
            "game_mode",
            "date_time",
            "dd_options_altered",
            "profile_options",
            "persistent_ugcs",
            "presented_dlc",
            "dlc_init",
            "dlc",
        ],
        "persist.campaign_log.json" => &["version", "chapters", "total_weeks"],
        "persist.estate.json" => &[
            "version",
            "tampering",
            "wallet",
            "trinkets",
            "darkest_dungeon_trinket_unlocks",
            "performed_blueprint_correction_check",
            "endless_wave_highscore",
            "was_endless_wave_highscore_tampered",
            "estate_items",
        ],
        "persist.roster.json" => &[
            "version",
            "nextGuid",
            "dismissed_hero_count",
            "heroes",
            "last_party",
            "highest_resolve_xp",
        ],
        "persist.town.json" => &["version", "buildings"],
        "persist.quest.json" => &[
            "version",
            "quests",
            "trinket_retention_ids",
            "plot_quest_total",
        ],
        "persist.upgrades.json" => &["version", "purchases"],
        "persist.progression.json" => &[
            "version",
            "dungeon",
            "completed_plot_quests_data",
            "total_recruited_stage_coach_heroes",
            "total_quests_finished",
            "total_successful_quests_finished",
            "last_quest_played_successfully",
            "last_quest_played_id",
            "last_quest_played_xp",
            "last_raid_success",
            "last_raid_was_a_plot_quest",
            "last_raid_quest_id",
            "achievements",
            "real_achievements",
            "infestation",
            "flashback_completion_counts",
        ],
        "persist.town_event.json" => &[
            "version",
            "last_town_event_week",
            "rng_seed",
            "current_result_event_id",
            "has_unclaimed_interaction",
            "event_cost",
            "bonus_hero_entries",
            "dead_hero_entries",
            "free_upgrade_tags",
            "non_rolled_additional_chances",
            "result_event_history",
            "heirloom_gain_multiplier",
            "nomad_wagon_trinket_discount_available",
            "nomad_wagon_trinket_discount",
        ],
        _ => &[],
    }
}

/// Resolve `ModeOverrideData` with unified casing and difficulty alias normalization
/// (`stygian` / `bloodmoon` / `ngp` -> `new_game_plus`).
pub(crate) fn lookup_mode_override<'a>(
    gamedata: &'a GameData,
    game_mode: &str,
) -> Option<&'a ModeOverrideData> {
    let key = game_mode.trim().to_ascii_lowercase();
    if key.is_empty() {
        return None;
    }
    if let Some(found) = gamedata.mode_overrides.get(key.as_str()) {
        return Some(found);
    }
    match key.as_str() {
        "stygian" | "bloodmoon" | "ngp" => gamedata.mode_overrides.get("new_game_plus"),
        _ => None,
    }
}

fn mode_u32_table(mode: &str, key: &str, gamedata: &GameData) -> Option<Vec<u32>> {
    let arr = lookup_mode_override(gamedata, mode)?
        .extra
        .get(key)?
        .as_array()?;
    let vals: Vec<u32> = arr
        .iter()
        .filter_map(|v| v.as_u64().map(|n| n as u32))
        .collect();
    (!vals.is_empty()).then_some(vals)
}
