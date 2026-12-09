use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

/// Static hero class definition parsed from `heroes/<id>/<id>.info.darkest`.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct HeroClassDef {
    pub id: String,
    pub id_index: i32,
    pub resistances: Resistances,
    #[serde(default)]
    pub crit_effects: Vec<String>,
    #[serde(default)]
    pub weapons: Vec<HeroWeaponRank>,
    #[serde(default)]
    pub armours: Vec<HeroArmourRank>,
    #[serde(default)]
    pub combat_skills: BTreeMap<String, Vec<CombatSkillLevel>>,
    #[serde(default)]
    pub tags: Vec<String>,
    #[serde(default)]
    pub extra_stack_limit: Option<i32>,
    #[serde(default)]
    pub extra_battle_loot: Option<String>,
    #[serde(default)]
    pub extra_curio_loot: Option<String>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct Resistances {
    pub stun: f64,
    pub poison: f64,
    pub bleed: f64,
    pub disease: f64,
    pub move_resist: f64,
    pub debuff: f64,
    pub death_blow: f64,
    pub trap: f64,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct HeroWeaponRank {
    pub rank: u32,
    pub name: String,
    pub atk: f64,
    pub dmg_min: i32,
    pub dmg_max: i32,
    pub crit: f64,
    pub spd: i32,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct HeroArmourRank {
    pub rank: u32,
    pub name: String,
    pub def: f64,
    pub prot: f64,
    pub hp: i32,
    pub spd: i32,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct CombatSkillLevel {
    pub id: String,
    pub level: u32,
    pub skill_type: String,
    pub atk: f64,
    pub dmg_mod: f64,
    pub crit_mod: f64,
    #[serde(default)]
    pub heal_min: Option<i32>,
    #[serde(default)]
    pub heal_max: Option<i32>,
    #[serde(default)]
    pub launch_ranks: Vec<u8>,
    #[serde(default)]
    pub target_spec: String,
    #[serde(default)]
    pub move_back: i32,
    #[serde(default)]
    pub move_forward: i32,
    #[serde(default)]
    pub is_crit_valid: bool,
    #[serde(default)]
    pub is_stall_invalidating: Option<bool>,
    #[serde(default)]
    pub per_battle_limit: Option<u32>,
    #[serde(default)]
    pub valid_modes: Vec<String>,
    #[serde(default)]
    pub ignore_protection: bool,
    #[serde(default)]
    pub ignore_guard: bool,
    #[serde(default)]
    pub ignore_stealth: bool,
    #[serde(default)]
    pub self_target_valid: bool,
    #[serde(default)]
    pub is_continue_turn: bool,
    #[serde(default)]
    pub effects: Vec<String>,
}

/// Static monster variant parsed from `monsters/<name>/<variant>/<variant>.info.darkest`.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct MonsterVariantDef {
    pub id: String,
    pub base_class: String,
    pub size: u8,
    #[serde(default)]
    pub enemy_types: Vec<String>,
    pub hp: i32,
    pub def: f64,
    pub prot: f64,
    pub spd: i32,
    pub resistances: Resistances,
    pub turns_per_round: u32,
    pub monster_brain_id: String,
    #[serde(default)]
    pub skills: Vec<MonsterSkillDef>,
    #[serde(default)]
    pub spawn_effects: Vec<String>,
    #[serde(default)]
    pub loot_code: String,
    #[serde(default)]
    pub loot_count: u32,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct MonsterSkillDef {
    pub id: String,
    pub skill_type: String,
    pub atk: f64,
    pub dmg_min: i32,
    pub dmg_max: i32,
    pub crit: f64,
    #[serde(default)]
    pub launch_ranks: Vec<u8>,
    #[serde(default)]
    pub target_spec: String,
    #[serde(default)]
    pub effects: Vec<String>,
}

/// Monster AI decision weights parsed from `raid/ai/base.monster_brains.json`.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct MonsterBrainDef {
    pub id: String,
    #[serde(default)]
    pub skill_cooldowns: BTreeMap<String, u32>,
    #[serde(default)]
    pub skill_selection_desires: Vec<serde_json::Value>,
    #[serde(default)]
    pub target_selection_desires: Vec<serde_json::Value>,
}

/// Combat/curio effect parsed from `effects/base.effects.darkest`.
///
/// Struct-level `#[serde(default)]` guarantees full backward compatibility with v1 JSON payloads.
/// Do NOT attach `skip_serializing_if = "is_false"` to `on_hit` / `on_miss`.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
#[serde(default)]
pub struct EffectDef {
    pub name: String,
    pub target: String,
    pub chance: f64,
    pub duration: Option<u32>,
    pub stress_amount: Option<f64>,
    pub stress_heal: Option<f64>,
    pub dot_poison: Option<i32>,
    pub dot_bleed: Option<i32>,
    pub stun: Option<bool>,
    pub heal: Option<i32>,
    pub push: Option<i32>,
    pub pull: Option<i32>,
    pub cure: bool,
    pub cure_bleed: bool,
    pub cure_poison: bool,
    pub guard: bool,
    pub swap_source_and_target: bool,
    pub clearguarded: bool,
    pub riposte: bool,
    pub stealth: bool,
    pub unstealth: bool,
    pub tag: bool,
    pub torch_delta: Option<i32>,
    pub on_hit: Option<bool>,
    pub on_miss: Option<bool>,
    pub buff_ids: Vec<String>,
    // Promoted combat keys (`WAVE2_DESIGN.md` §4.3).
    pub key_status: Option<String>,
    pub monster_type: Option<String>,
    pub damage_low_multiply: Option<f64>,
    pub damage_high_multiply: Option<f64>,
    pub untag: bool,
    pub unstun: bool,
    pub clear_debuff: bool,
    pub clear_guarding: bool,
    pub shuffle_target: bool,
    pub shuffle_party: bool,
    pub dot_stress: Option<i32>,
    pub clear_dot_stress: bool,
    pub buff_type: Option<String>,
    pub buff_amount: Option<f64>,
    pub buff_duration_type: Option<String>,
    pub set_mode: Option<String>,
    pub performer_rank_target: bool,
    pub capture: bool,
    pub control: Option<i32>,
    pub kill_enemy_types: Option<String>,
    pub combat_stat_buff: bool,
    pub curio_result_type: Option<String>,
    pub disease: Option<String>,
    pub summon_monsters: Vec<String>,
    /// Inline combat stat modifiers (`attack_rating_add`, `defense_rating_add`,
    /// `speed_rating_add`, `speed_rating`, `crit_chance_add`, `critical_rating`,
    /// `protection_rating_add`).
    pub stat_deltas: BTreeMap<String, f64>,
    pub raw_fields: BTreeMap<String, serde_json::Value>,
}

/// Stat modifier parsed from `shared/buffs/base.buffs.json`.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct BuffDef {
    pub id: String,
    pub stat_type: String,
    #[serde(default)]
    pub stat_sub_type: String,
    pub amount: f64,
    #[serde(default)]
    pub rule_type: String,
    #[serde(default)]
    pub is_false_rule: bool,
    #[serde(default)]
    pub rule_float: f64,
    #[serde(default)]
    pub rule_string: String,
}

/// Trinket item definition.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct TrinketDef {
    pub id: String,
    pub rarity: String,
    pub price: u32,
    pub limit: u32,
    #[serde(default)]
    pub origin_dungeon: String,
    #[serde(default)]
    pub hero_class_requirements: Vec<String>,
    #[serde(default)]
    pub buffs: Vec<String>,
    /// Wave 3 extension slot for trinket pair set identifier.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub set_id: Option<String>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct TrinketRarityDef {
    pub id: String,
    pub award_category: String,
}

/// Quirk or disease definition parsed from `shared/quirk/quirk_library.json`.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct QuirkDef {
    pub id: String,
    pub is_positive: bool,
    pub is_disease: bool,
    #[serde(default)]
    pub classification: String,
    #[serde(default)]
    pub curio_tag: String,
    #[serde(default)]
    pub curio_tag_chance: f64,
    #[serde(default)]
    pub keep_loot: bool,
    #[serde(default)]
    pub buffs: Vec<String>,
    #[serde(default)]
    pub incompatible_quirks: Vec<String>,
}
