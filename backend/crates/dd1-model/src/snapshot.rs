use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

/// Live read-only snapshot extracted from a Darkest Dungeon 1 save slot.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct SaveSnapshot {
    pub estate_name: String,
    pub game_mode: String,
    pub week: u32,
    pub in_raid: bool,
    pub total_quests_finished: u32,
    #[serde(default)]
    pub enabled_dlcs: Vec<String>,
    #[serde(default)]
    pub installed_dlcs: Vec<String>,
    pub wallet: Wallet,
    #[serde(default)]
    pub dungeon_levels: BTreeMap<String, u32>,
    #[serde(default)]
    pub buildings: Vec<BuildingSnapshot>,
    #[serde(default)]
    pub roster: Vec<HeroSnapshot>,
    #[serde(default)]
    pub stage_coach_recruits: Vec<HeroSnapshot>,
    #[serde(default)]
    pub trinket_storage: Vec<StorageTrinket>,
    #[serde(default)]
    pub nomad_wagon_trinkets: Vec<NomadTrinket>,
    #[serde(default)]
    pub quests: Vec<QuestSnapshot>,
    #[serde(default)]
    pub town_event: Option<TownEventRef>,
    #[serde(default)]
    pub active_free_upgrade_tags: Vec<String>,
    /// Wave 3 extension slot for DLC estate items (e.g. blood, invitations, scales).
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub estate_items: BTreeMap<String, u32>,
    /// Wave 3 extension slot for live read-only in-raid copilot state.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub raid_live: Option<serde_json::Value>,
    #[serde(default)]
    pub unknown_fields: Vec<UnknownFieldNote>,
}

/// Estate liquid assets and heirlooms.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct Wallet {
    pub gold: i64,
    pub bust: u32,
    pub portrait: u32,
    pub deed: u32,
    pub crest: u32,
    /// Wave 3 extension slot for DLC currencies (e.g. shards, blueprints).
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub extra_currencies: BTreeMap<String, u32>,
}

/// Hamlet building unlock and upgrade levels.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct BuildingSnapshot {
    pub id: String,
    pub name_zh: String,
    pub unlocked: bool,
    #[serde(default)]
    pub unlock_hint: String,
    #[serde(default)]
    pub upgrades: BTreeMap<String, u32>,
}

/// Snapshot of a hero in the estate roster or stage coach.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct HeroSnapshot {
    pub guid: u32,
    pub name: String,
    pub hero_class: String,
    pub class_name_zh: String,
    pub resolve_level: u32,
    pub resolve_xp: u32,
    pub xp_to_next: u32,
    pub status: String,
    #[serde(default)]
    pub building_name: String,
    /// Specific facility activity branch (e.g. `treatment`, `disease_treatment`, `meditation`, `prayer`).
    #[serde(default)]
    pub activity_id: String,
    pub hp: f32,
    #[serde(default)]
    pub base_max_hp: f32,
    pub max_hp: f32,
    pub stress: f32,
    pub weapon_rank: u32,
    pub armour_rank: u32,
    #[serde(default)]
    pub dd_quests_completed: u32,
    #[serde(default)]
    pub affliction_type_id: Option<String>,
    #[serde(default)]
    pub virtue_type_id: Option<String>,
    #[serde(default)]
    pub unlocked_combat_skills: Vec<String>,
    #[serde(default)]
    pub combat_skill_levels: BTreeMap<String, u32>,
    #[serde(default)]
    pub selected_combat_skills: Vec<String>,
    #[serde(default)]
    pub unlocked_camping_skills: Vec<String>,
    #[serde(default)]
    pub selected_camping_skills: Vec<String>,
    #[serde(default)]
    pub trinkets: Vec<String>,
    #[serde(default)]
    pub quirks: Vec<HeroQuirk>,
}

impl HeroSnapshot {
    /// Whether this hero is alive and active in the roster (excludes dead/missing/gone/inactive).
    #[must_use]
    pub fn is_living(&self) -> bool {
        !matches!(
            self.status.as_str(),
            "dead" | "missing" | "gone" | "inactive"
        )
    }

    /// Whether this hero currently has an active affliction (ignores empty/whitespace and `"nothing"`).
    #[must_use]
    pub fn has_affliction(&self) -> bool {
        self.affliction_type_id.as_deref().is_some_and(|s| {
            let trimmed = s.trim();
            !trimmed.is_empty() && !trimmed.eq_ignore_ascii_case("nothing")
        })
    }
}

/// Positive/negative quirk or disease attached to a hero.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct HeroQuirk {
    pub id: String,
    pub name_zh: String,
    pub is_positive: bool,
    pub is_disease: bool,
    pub is_locked: bool,
    pub is_new: bool,
}

/// Trinket stored in the estate chest.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct StorageTrinket {
    pub id: String,
    pub name_zh: String,
    pub rarity: String,
    pub count: u32,
}

/// Trinket offered in the Nomad Wagon store.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct NomadTrinket {
    pub id: String,
    pub name_zh: String,
    pub rarity: String,
    pub price: u32,
}

/// Available quest on the embark map for the current week.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct QuestSnapshot {
    pub index: u32,
    pub id: String,
    pub is_plot_quest: bool,
    pub dungeon: String,
    pub dungeon_name_zh: String,
    pub quest_type: String,
    pub difficulty: u32,
    pub length: u32,
    #[serde(default)]
    pub goal_ids: Vec<String>,
    pub resolve_xp: u32,
    pub rewards: QuestRewards,
}

/// Completion rewards for a quest.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct QuestRewards {
    pub gold: u32,
    #[serde(default)]
    pub heirlooms: BTreeMap<String, u32>,
    #[serde(default)]
    pub trinkets: Vec<String>,
}

/// Active town event reference.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct TownEventRef {
    pub id: String,
    pub name_zh: String,
}

/// Non-fatal notice for any unmodeled or opaque field encountered in a save file.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct UnknownFieldNote {
    pub source_file: String,
    pub path: String,
    pub detail: String,
}

/// Compact weekly history datapoint persisted under `data/history/week_<NNN>.json`.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct HistoryPoint {
    pub week: u32,
    pub gold: i64,
    #[serde(default)]
    pub heirlooms: BTreeMap<String, u32>,
    pub roster_count: u32,
    pub avg_stress: f32,
    pub deaths: u32,
}
