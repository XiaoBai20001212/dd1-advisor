use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

/// Curio definition parsed from the 60 x 16-row blocks of `curios/curio_type_library.csv`.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct CurioDef {
    pub id: String,
    pub display_name: String,
    #[serde(default)]
    pub name_zh: String,
    #[serde(default)]
    pub region: String,
    #[serde(default)]
    pub tags: Vec<String>,
    #[serde(default)]
    pub barehand_outcomes: Vec<CurioOutcome>,
    #[serde(default)]
    pub item_interactions: Vec<CurioItemInteraction>,
    #[serde(default)]
    pub recommended_interactions: Vec<CurioRecommendation>,
    #[serde(default)]
    pub barehand_risk: String,
    #[serde(default)]
    pub barehand_summary: String,
    #[serde(default)]
    pub warnings: Vec<String>,
}

/// Recommended supply item interaction for a curio.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct CurioRecommendation {
    pub item_id: String,
    pub item_name_zh: String,
    pub effect_summary: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct CurioOutcome {
    pub result_type: String,
    pub weight: f64,
    pub chance: f64,
    #[serde(default)]
    pub results: Vec<CurioResultEntry>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct CurioItemInteraction {
    pub item_id: String,
    pub result_type: String,
    #[serde(default)]
    pub results: Vec<CurioResultEntry>,
    #[serde(default)]
    pub tracker_id: String,
    #[serde(default)]
    pub description: String,
    #[serde(default)]
    pub notes: String,
}

/// Darkness loot bonus bracket from `loot/darkness_overrides.loot.json`.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct DarknessBonusDef {
    pub darkness: u32,
    pub chance: f64,
    #[serde(default)]
    pub codes: Vec<String>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct CurioResultEntry {
    pub value: String,
    /// When `result_type == "Loot"`, represents draw count (`# Draws`); otherwise relative weight.
    pub weight_or_draws: f64,
}

/// Supply or currency/gem item definition.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct SupplyItemDef {
    pub id: String,
    pub item_type: String,
    pub base_stack_limit: u32,
    pub purchase_gold_value: u32,
    pub sell_gold_value: u32,
}

/// Provisioning rules from `campaign/provision/provision.json`.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct ProvisionRulesData {
    #[serde(default)]
    pub starting_by_length: Vec<Vec<ItemAmount>>,
    #[serde(default)]
    pub hero_class_starting_items: BTreeMap<String, Vec<ItemAmount>>,
    #[serde(default)]
    pub store_limits_by_length: Vec<Vec<ItemAmount>>,
    #[serde(default)]
    pub minimum_food_by_length: Vec<u32>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct ItemAmount {
    pub item_type: String,
    pub id: String,
    pub amount: u32,
}

/// Loot table parsed from `loot/loot.json` and overrides.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct LootTableDef {
    pub id: String,
    pub difficulty: i32,
    #[serde(default)]
    pub dungeon: String,
    #[serde(default)]
    pub entries: Vec<LootEntryDef>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct LootEntryDef {
    pub entry_type: String,
    pub chances: f64,
    #[serde(default)]
    pub data: BTreeMap<String, serde_json::Value>,
}

/// Hamlet building definition with unlock requirements and raw service configuration.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct BuildingDef {
    pub id: String,
    pub required_quests_finished: u32,
    pub required_highest_dungeon_level: u32,
    #[serde(default)]
    pub raw_data: serde_json::Value,
}

/// Upgrade tree definition from `upgrades/building/*.upgrades.json`.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct UpgradeTreeDef {
    pub id: String,
    pub is_instanced: bool,
    #[serde(default)]
    pub tags: Vec<String>,
    #[serde(default)]
    pub tiers: Vec<UpgradeTierDef>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct UpgradeTierDef {
    pub code: String,
    #[serde(default)]
    pub costs: BTreeMap<String, u32>,
    #[serde(default)]
    pub prerequisites: Vec<UpgradePrerequisite>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct UpgradePrerequisite {
    pub tree_id: String,
    pub requirement_code: String,
}

/// Heirloom exchange rate from `campaign/heirloom_exchange/heirloom_exchange.json`.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct HeirloomExchangeRate {
    pub from_type: String,
    pub from_amount: u32,
    pub to_type: String,
    pub to_amount: u32,
}

/// Camping skill definition from `raid/camping/default.camping_skills.json`.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct CampingSkillDef {
    pub id: String,
    pub cost: u32,
    pub use_limit: u32,
    pub prevents_ambush: bool,
    #[serde(default)]
    pub hero_classes: Vec<String>,
    pub unlock_gold_cost: u32,
    #[serde(default)]
    pub effects: Vec<CampingEffectDef>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct CampingEffectDef {
    pub selection: String,
    pub effect_type: String,
    #[serde(default)]
    pub sub_type: String,
    pub amount: f64,
    pub chance: f64,
    #[serde(default)]
    pub requirements: Vec<String>,
}

/// Town event definition from `campaign/town_events/base.town_events.events.json`.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct TownEventDef {
    pub id: String,
    pub tone: String,
    pub minimum_week: u32,
    pub dead_heroes: u32,
    #[serde(default)]
    pub hero_level_counts: Vec<serde_json::Value>,
    #[serde(default)]
    pub data: Vec<serde_json::Value>,
}

/// Progression, resolve XP, estate cost multiplier, and quest restriction tables.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct ProgressionData {
    #[serde(default)]
    pub quest_completion_xp_table: Vec<u32>,
    #[serde(default)]
    pub dungeon_level_threshold_table: Vec<u32>,
    #[serde(default)]
    pub resolve_level_thresholds: Vec<u32>,
    pub idle_hero_stress_heal: f64,
    #[serde(default)]
    pub hero_activity_cost_multiplier_table: Vec<f64>,
    #[serde(default)]
    pub quest_resolve_level_thresholds: Vec<u32>,
}
