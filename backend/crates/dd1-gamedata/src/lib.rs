//! Darkest Dungeon 1 static ground-truth extractor and read-only live save snapshot assembler.
//!
//! Strictly read-only against game installation and Steam save directories.

pub mod calc_export;
pub mod curio;
mod curio_advice;
mod curio_barehand;
pub mod darkest_parser;
pub mod error;
pub mod hash_dict;
pub mod loader;
mod loader_actors;
mod loader_campaign;
mod loader_combat;
mod loader_rules;
mod loader_world;
pub mod localization;
mod localization_xml;
pub mod snapshot;
mod snapshot_estate;
mod snapshot_hero_stats;
mod snapshot_heroes;
mod snapshot_town;
mod snapshot_upgrades;

pub use calc_export::{
    build_calc_gamedata, calc_gamedata_matches, write_calc_gamedata, CALC_EXPORT_FORMAT_VERSION,
    CALC_LOCALIZATION_PREFIXES,
};
pub use curio::{enrich_curio_def as enrich_curio, load_curios_from_csv, parse_curios_csv_str};
pub use darkest_parser::{
    parse_darkest_line, parse_darkest_str, parse_launch_ranks, DarkestLine, DarkestValue,
};
pub use dd1_model::{GameData, SaveSnapshot};
pub use error::GamedataError;
pub use hash_dict::{build_hash_dictionary, build_sorted_hash_dict};
pub use loader::{
    compute_game_dir_fingerprint, extract_and_save_gamedata, extract_gamedata, load_gamedata,
    save_gamedata, EXTRACTOR_FORMAT_VERSION,
};
pub use localization::{
    clean_localization_text, town_event_fallback_zh, LocalizationRef, LocalizationTable,
    IGNORED_ARENA_DLC_DIR,
};
pub use snapshot::{
    compute_plan_seed, compute_save_fingerprint, load_save_snapshot, CORE_SAVE_FILES,
};
