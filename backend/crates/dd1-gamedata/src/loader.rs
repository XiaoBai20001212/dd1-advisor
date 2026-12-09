use crate::calc_export::CALC_EXPORT_FORMAT_VERSION;
use crate::curio::load_curios_from_csv;
use crate::error::GamedataError;
use crate::hash_dict::build_sorted_hash_dict;
use crate::loader_actors::{load_extra_stack_limits, load_heroes, load_monsters};
use crate::loader_campaign::{
    load_buildings, load_camping_skills, load_heirloom_exchanges, load_progression,
    load_town_events, load_upgrade_trees,
};
use crate::loader_combat::{load_buffs, load_effects, load_monster_brains, sorted_subdirs};
use crate::loader_rules::{load_base_rules, load_mode_overrides};
use crate::loader_world::{load_loot, load_provisions, load_quirks, load_supplies, load_trinkets};
use crate::localization::{
    is_pc_campaign_string_table_xml, LocalizationTable, IGNORED_ARENA_DLC_DIR,
};
use dd1_model::{
    atomic_write_json, is_valid_game_dir, read_json_file, DlcInfo, GameData, SCHEMA_VERSION,
};
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

/// Bump whenever the static extractor output schema/semantics change so cached `gamedata.json`
/// auto-invalidates without manual deletion.
pub const EXTRACTOR_FORMAT_VERSION: u32 = 3;

const FINGERPRINT_SUBDIRS: &[&str] = &[
    "localization",
    "heroes",
    "monsters",
    "campaign",
    "upgrades",
    "modes",
    "curios",
    "loot",
    "effects",
    "trinkets",
    "shared",
    "raid",
    "inventory",
];

/// Extract the full normalized static `GameData` database from a DD1 installation directory.
///
/// Layered priority: `base -> non-arena dlc/* (root + features/*) -> modes/<difficulty>`.
/// Strictly read-only and always skips `dlc/1117860_arena_mp`.
pub fn extract_gamedata(game_dir: &Path) -> Result<GameData, GamedataError> {
    if !is_valid_game_dir(game_dir) {
        return Err(GamedataError::InvalidGameDir {
            path: game_dir.to_path_buf(),
        });
    }

    let (installed_dlcs, content_roots) = discover_content_roots(game_dir);
    let loc = LocalizationTable::load_from_content_roots(&content_roots)?;
    let rules = load_base_rules(&game_dir.join("shared").join("rules.json"))?;

    let extra_stacks = load_extra_stack_limits(&content_roots)?;
    let heroes = load_heroes(&content_roots, &extra_stacks)?;
    let monsters = load_monsters(&content_roots)?;
    let monster_brains = load_monster_brains(&content_roots)?;
    let effects = load_effects(&content_roots)?;
    let buffs = load_buffs(&content_roots)?;
    let (trinkets, trinket_rarities) = load_trinkets(&content_roots)?;
    let quirks = load_quirks(&content_roots)?;
    let curios = load_all_curios(&content_roots, &loc, &effects, &quirks)?;
    let supplies = load_supplies(&content_roots)?;
    let provisions = load_provisions(&content_roots)?;
    let (loot_tables, darkness_bonuses) = load_loot(&content_roots)?;
    let buildings = load_buildings(&content_roots)?;
    let building_upgrades = load_upgrade_trees(&content_roots, "building")?;
    let hero_upgrades = load_upgrade_trees(&content_roots, "heroes")?;
    let mode_overrides = load_mode_overrides(
        game_dir,
        &rules.raw_rules,
        &building_upgrades,
        &hero_upgrades,
    )?;
    let heirloom_exchanges = load_heirloom_exchanges(&content_roots)?;
    let camping_skills = load_camping_skills(&content_roots)?;
    let town_events = load_town_events(&content_roots)?;
    let progression = load_progression(&content_roots)?;

    let game_fingerprint = compute_game_fingerprint(game_dir, &installed_dlcs, &content_roots);
    let mut gamedata = GameData {
        schema_version: SCHEMA_VERSION,
        game_fingerprint,
        extracted_at: format_utc_now(),
        installed_dlcs,
        rules,
        mode_overrides,
        heroes,
        monsters,
        monster_brains,
        effects,
        buffs,
        trinkets,
        trinket_rarities,
        quirks,
        curios,
        supplies,
        provisions,
        loot_tables,
        darkness_bonuses,
        buildings,
        building_upgrades,
        hero_upgrades,
        heirloom_exchanges,
        camping_skills,
        town_events,
        progression,
        localization_zh: loc.into_map(),
        hash_dict: BTreeMap::new(),
    };
    gamedata.hash_dict = build_sorted_hash_dict(&gamedata);
    Ok(gamedata)
}

/// Extract static `GameData` and atomically persist it to `output_path` (e.g., `data/gamedata.json`).
pub fn extract_and_save_gamedata(
    game_dir: &Path,
    output_path: &Path,
) -> Result<GameData, GamedataError> {
    let gamedata = extract_gamedata(game_dir)?;
    save_gamedata(&gamedata, output_path)?;
    Ok(gamedata)
}

/// Atomically persist `GameData` to disk via sibling temp file + rename.
pub fn save_gamedata(gamedata: &GameData, output_path: &Path) -> Result<(), GamedataError> {
    atomic_write_json(output_path, gamedata)?;
    Ok(())
}

/// Load a previously saved `data/gamedata.json`.
pub fn load_gamedata(path: &Path) -> Result<GameData, GamedataError> {
    Ok(read_json_file(path)?)
}

/// Fast-compute the static content fingerprint of a DD1 install directory without full parsing.
pub fn compute_game_dir_fingerprint(game_dir: &Path) -> Result<String, GamedataError> {
    if !is_valid_game_dir(game_dir) {
        return Err(GamedataError::InvalidGameDir {
            path: game_dir.to_path_buf(),
        });
    }
    let (installed_dlcs, content_roots) = discover_content_roots(game_dir);
    Ok(compute_game_fingerprint(
        game_dir,
        &installed_dlcs,
        &content_roots,
    ))
}

/// Discover non-PVP DLCs and layered content roots (`base -> dlc/* -> dlc/*/features/*`).
pub(crate) fn discover_content_roots(game_dir: &Path) -> (Vec<DlcInfo>, Vec<PathBuf>) {
    let mut dlcs = Vec::new();
    let mut roots = vec![game_dir.to_path_buf()];

    for dlc_dir in sorted_subdirs(&game_dir.join("dlc")) {
        let Some(dir_name) = dlc_dir.file_name().and_then(|n| n.to_str()) else {
            continue;
        };
        if dir_name == IGNORED_ARENA_DLC_DIR {
            continue;
        }
        dlcs.push(DlcInfo {
            id: normalize_dlc_id(dir_name),
            dir_name: dir_name.to_owned(),
            installed: true,
        });
        roots.push(dlc_dir.clone());
        for feat_dir in sorted_subdirs(&dlc_dir.join("features")) {
            roots.push(feat_dir);
        }
    }
    (dlcs, roots)
}

fn normalize_dlc_id(dir_name: &str) -> String {
    if let Some((prefix, rest)) = dir_name.split_once('_') {
        if !prefix.is_empty() && prefix.bytes().all(|b| b.is_ascii_digit()) && !rest.is_empty() {
            return rest.to_owned();
        }
    }
    dir_name.to_owned()
}

fn load_all_curios(
    roots: &[PathBuf],
    loc: &LocalizationTable,
    effects: &BTreeMap<String, dd1_model::EffectDef>,
    quirks: &BTreeMap<String, dd1_model::QuirkDef>,
) -> Result<BTreeMap<String, dd1_model::CurioDef>, GamedataError> {
    let mut curios = BTreeMap::new();
    for root in roots {
        let csv_path = root.join("curios").join("curio_type_library.csv");
        if csv_path.is_file() {
            let parsed = load_curios_from_csv(&csv_path, loc, effects, quirks)?;
            curios.extend(parsed);
        }
    }
    Ok(curios)
}

fn compute_game_fingerprint(
    game_dir: &Path,
    dlcs: &[DlcInfo],
    content_roots: &[PathBuf],
) -> String {
    let mut h1: u64 = 0xcbf2_9ce4_8422_2325;
    let mut h2: u64 = 0x1000_0000_01b3_c5f1;

    fnv_mix(&mut h1, &mut h2, b"dd1-extractor-v");
    fnv_mix(&mut h1, &mut h2, &EXTRACTOR_FORMAT_VERSION.to_le_bytes());
    fnv_mix(&mut h1, &mut h2, b"dd1-calc-export-v");
    fnv_mix(&mut h1, &mut h2, &CALC_EXPORT_FORMAT_VERSION.to_le_bytes());

    for dlc in dlcs {
        fnv_mix(&mut h1, &mut h2, dlc.dir_name.as_bytes());
    }

    for root in content_roots {
        let rel_root = root
            .strip_prefix(game_dir)
            .unwrap_or(root)
            .to_string_lossy();
        fnv_mix(&mut h1, &mut h2, rel_root.as_bytes());
        for &subdir in FINGERPRINT_SUBDIRS {
            mix_asset_tree(&mut h1, &mut h2, root, &root.join(subdir), subdir);
        }
    }
    format!("{h1:016x}{h2:016x}")
}

fn mix_asset_tree(h1: &mut u64, h2: &mut u64, root: &Path, dir: &Path, top_subdir: &str) {
    let Ok(entries) = fs::read_dir(dir) else {
        return;
    };
    let mut paths: Vec<PathBuf> = entries.flatten().map(|e| e.path()).collect();
    paths.sort();

    for path in paths {
        let Some(name) = path.file_name().and_then(|n| n.to_str()) else {
            continue;
        };
        if path.is_dir() {
            if name == IGNORED_ARENA_DLC_DIR || name == "circus" {
                continue;
            }
            mix_asset_tree(h1, h2, root, &path, top_subdir);
        } else if path.is_file() && is_fingerprint_asset_file(top_subdir, name) {
            let rel = path.strip_prefix(root).unwrap_or(&path).to_string_lossy();
            mix_file_meta(h1, h2, &rel, &path);
        }
    }
}

fn is_fingerprint_asset_file(top_subdir: &str, file_name: &str) -> bool {
    if top_subdir == "localization" {
        return is_pc_campaign_string_table_xml(file_name);
    }
    let lower = file_name.to_ascii_lowercase();
    lower.ends_with(".json") || lower.ends_with(".darkest") || lower.ends_with(".csv")
}

fn mix_file_meta(h1: &mut u64, h2: &mut u64, label: &str, path: &Path) {
    let Ok(meta) = fs::metadata(path) else {
        return;
    };
    fnv_mix(h1, h2, label.as_bytes());
    fnv_mix(h1, h2, &meta.len().to_le_bytes());
    if let Ok(mtime) = meta
        .modified()
        .and_then(|t| t.duration_since(UNIX_EPOCH).map_err(std::io::Error::other))
    {
        fnv_mix(h1, h2, &mtime.as_secs().to_le_bytes());
        fnv_mix(h1, h2, &mtime.subsec_nanos().to_le_bytes());
    }
}

pub(crate) fn fnv_mix(h1: &mut u64, h2: &mut u64, bytes: &[u8]) {
    for &b in bytes {
        *h1 ^= u64::from(b);
        *h1 = h1.wrapping_mul(0x0100_0000_01b3);
        *h2 = h2.wrapping_mul(0x0100_0000_01b3) ^ u64::from(b.wrapping_add(31));
    }
}

fn format_utc_now() -> String {
    let secs = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |d| d.as_secs());
    let days = (secs / 86_400) as i64;
    let rem = secs % 86_400;
    let (year, month, day) = civil_from_days(days);
    format!(
        "{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}Z",
        rem / 3600,
        (rem % 3600) / 60,
        rem % 60
    )
}

fn civil_from_days(days: i64) -> (i64, u32, u32) {
    let z = days + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = (z - era * 146_097) as u64;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe as i64 + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    (y + i64::from(m <= 2), m as u32, d as u32)
}
