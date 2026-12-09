//! Shared domain models, cross-language v2 contract types, atomic JSON I/O, and dynamic path discovery.

pub mod constraints;
pub mod error;
pub mod gamedata;
pub mod gamedata_combat;
pub mod gamedata_world;
pub mod io;
pub mod paths;
pub mod plan;
pub mod plan_details;
pub mod plan_matcher;
pub mod snapshot;

#[cfg(test)]
mod contract_v2_tests;
#[cfg(test)]
mod plan_matcher_tests;

use serde::{Deserialize, Serialize};
use std::path::PathBuf;

pub use constraints::*;
pub use error::ModelError;
pub use gamedata::*;
pub use gamedata_world::*;
pub use io::{atomic_write_bytes, atomic_write_json, read_json_file, with_file_lock};
pub use paths::{
    discover_steam_paths, discover_steam_paths_with_overrides, is_valid_game_dir,
    is_valid_profile_dir, resolve_data_dir, DiscoveredPaths, ProfileSlot, ENV_DATA_DIR,
    ENV_GAME_DIR, ENV_PORT, ENV_SAVE_DIR,
};
pub use plan::*;
pub use plan_matcher::ExchangeDependentUpgrade;
pub use snapshot::*;

/// Cross-language JSON contract schema version (`docs/WAVE2_DESIGN.md` §4.2).
pub const SCHEMA_VERSION: u32 = 2;

/// Default loopback port for `dd1-server`.
pub const DEFAULT_SERVER_PORT: u16 = 18420;

/// User configuration persisted in `data/config.json`.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct AppConfig {
    #[serde(default)]
    pub game_dir: Option<PathBuf>,
    #[serde(default)]
    pub save_dir: Option<PathBuf>,
    #[serde(default)]
    pub profile_slot: Option<String>,
    #[serde(default = "default_port")]
    pub port: u16,
    #[serde(default)]
    pub risk_preference: RiskMode,
}

impl Default for AppConfig {
    fn default() -> Self {
        Self {
            game_dir: None,
            save_dir: None,
            profile_slot: None,
            port: DEFAULT_SERVER_PORT,
            risk_preference: RiskMode::Balanced,
        }
    }
}

fn default_port() -> u16 {
    DEFAULT_SERVER_PORT
}
