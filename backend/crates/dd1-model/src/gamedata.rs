pub use crate::gamedata_combat::*;
use crate::gamedata_world::{
    BuildingDef, CampingSkillDef, CurioDef, DarknessBonusDef, HeirloomExchangeRate, LootTableDef,
    ProgressionData, ProvisionRulesData, SupplyItemDef, TownEventDef, UpgradeTreeDef,
};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

/// Normalized static ground-truth database extracted from the local DD1 install (`data/gamedata.json`).
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct GameData {
    pub schema_version: u32,
    pub game_fingerprint: String,
    pub extracted_at: String,
    #[serde(default)]
    pub installed_dlcs: Vec<DlcInfo>,
    pub rules: RulesData,
    #[serde(default)]
    pub mode_overrides: BTreeMap<String, ModeOverrideData>,
    #[serde(default)]
    pub heroes: BTreeMap<String, HeroClassDef>,
    #[serde(default)]
    pub monsters: BTreeMap<String, MonsterVariantDef>,
    #[serde(default)]
    pub monster_brains: BTreeMap<String, MonsterBrainDef>,
    #[serde(default)]
    pub effects: BTreeMap<String, EffectDef>,
    #[serde(default)]
    pub buffs: BTreeMap<String, BuffDef>,
    #[serde(default)]
    pub trinkets: BTreeMap<String, TrinketDef>,
    #[serde(default)]
    pub trinket_rarities: BTreeMap<String, TrinketRarityDef>,
    #[serde(default)]
    pub quirks: BTreeMap<String, QuirkDef>,
    #[serde(default)]
    pub curios: BTreeMap<String, CurioDef>,
    #[serde(default)]
    pub supplies: BTreeMap<String, SupplyItemDef>,
    pub provisions: ProvisionRulesData,
    #[serde(default)]
    pub loot_tables: Vec<LootTableDef>,
    #[serde(default)]
    pub darkness_bonuses: BTreeMap<String, Vec<DarknessBonusDef>>,
    #[serde(default)]
    pub buildings: BTreeMap<String, BuildingDef>,
    #[serde(default)]
    pub building_upgrades: BTreeMap<String, UpgradeTreeDef>,
    #[serde(default)]
    pub hero_upgrades: BTreeMap<String, UpgradeTreeDef>,
    #[serde(default)]
    pub heirloom_exchanges: Vec<HeirloomExchangeRate>,
    #[serde(default)]
    pub camping_skills: BTreeMap<String, CampingSkillDef>,
    #[serde(default)]
    pub town_events: BTreeMap<String, TownEventDef>,
    pub progression: ProgressionData,
    #[serde(default)]
    pub localization_zh: BTreeMap<String, Vec<String>>,
    #[serde(default)]
    pub hash_dict: BTreeMap<i32, String>,
}

/// Discovered non-PVP DLC metadata.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct DlcInfo {
    pub id: String,
    pub dir_name: String,
    pub installed: bool,
}

/// Core combat/stress/torch/quirk constants from `shared/rules.json` plus engine constants.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct RulesData {
    pub cutoff_always_miss: f64,
    pub cutoff_always_hit: f64,
    pub initiative_base: i32,
    pub player_crit_multiplier: f64,
    pub monster_crit_multiplier: f64,
    pub quirk_negative_locked_after_turn_count: u32,
    pub quirk_chance_to_lock_negative: f64,
    #[serde(default)]
    pub torch_brackets: Vec<TorchBracket>,
    pub engine_constants: EngineConstants,
    #[serde(default)]
    pub raw_rules: BTreeMap<String, serde_json::Value>,
}

impl Default for RulesData {
    fn default() -> Self {
        Self {
            cutoff_always_miss: 0.0,
            cutoff_always_hit: 0.95,
            initiative_base: 8,
            player_crit_multiplier: 1.5,
            monster_crit_multiplier: 1.5,
            quirk_negative_locked_after_turn_count: 2,
            quirk_chance_to_lock_negative: 0.25,
            torch_brackets: Vec::new(),
            engine_constants: EngineConstants::default(),
            raw_rules: BTreeMap::new(),
        }
    }
}

/// Engine-hardcoded constants not stored in JSON files (`SPECS.md` §2.2).
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct EngineConstants {
    pub single_heal_crit_chance: f64,
    pub aoe_heal_crit_chance: f64,
    pub heal_crit_multiplier: f64,
    pub death_blow_resist_cap: f64,
    pub heart_attack_stress_threshold: f64,
    pub heart_attack_post_stress: f64,
}

impl Default for EngineConstants {
    fn default() -> Self {
        Self {
            single_heal_crit_chance: 0.12,
            aoe_heal_crit_chance: 0.05,
            heal_crit_multiplier: 2.0,
            death_blow_resist_cap: 0.87,
            heart_attack_stress_threshold: 200.0,
            heart_attack_post_stress: 170.0,
        }
    }
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct TorchBracket {
    pub id: String,
    pub min_torch: u32,
    pub max_torch: u32,
    #[serde(default)]
    pub modifiers: BTreeMap<String, serde_json::Value>,
}

/// Per-difficulty overrides loaded from `modes/<difficulty>/`.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct ModeOverrideData {
    pub mode_id: String,
    #[serde(default)]
    pub rules_patch: BTreeMap<String, serde_json::Value>,
    #[serde(default)]
    pub quest_restriction_patch: Option<Vec<u32>>,
    /// Stage Coach roster capacity table by `stage_coach.rostersize` tier (e.g. radiant `[9,12,16,21,25,30]`).
    #[serde(default)]
    pub roster_sizes: Vec<u32>,
    /// Mode-specific building upgrade tree overrides (e.g. radiant `stage_coach.upgraded_recruits` tier `d`).
    #[serde(default)]
    pub building_upgrades_patch: BTreeMap<String, UpgradeTreeDef>,
    /// Mode-specific hero weapon/armour upgrade tree overrides (e.g. radiant/NGP gold tiers).
    #[serde(default)]
    pub hero_upgrades_patch: BTreeMap<String, UpgradeTreeDef>,
    #[serde(default)]
    pub extra: BTreeMap<String, serde_json::Value>,
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::gamedata_world::CampingEffectDef;

    #[test]
    fn v1_payloads_deserialize_with_promoted_defaults() -> Result<(), serde_json::Error> {
        let eff: EffectDef = serde_json::from_str(r#"{"name":"flare_untag","on_hit":false}"#)?;
        assert_eq!(eff.name, "flare_untag");
        assert_eq!(eff.on_hit, Some(false));
        assert!(!eff.untag);
        assert!(eff.summon_monsters.is_empty());
        assert!(eff.stat_deltas.is_empty());

        let encoded = serde_json::to_string(&eff)?;
        assert!(encoded.contains(r#""on_hit":false"#));

        let skill = CombatSkillLevel {
            id: "bolster".into(),
            is_crit_valid: false,
            is_stall_invalidating: Some(false),
            ..Default::default()
        };
        let skill_json = serde_json::to_string(&skill)?;
        assert!(skill_json.contains(r#""is_crit_valid":false"#));
        assert!(skill_json.contains(r#""is_stall_invalidating":false"#));

        let mode: ModeOverrideData = serde_json::from_str(r#"{"mode_id":"radiant"}"#)?;
        assert!(mode.roster_sizes.is_empty());
        assert!(mode.building_upgrades_patch.is_empty());
        assert!(mode.hero_upgrades_patch.is_empty());

        let camp: CampingEffectDef = serde_json::from_str(
            r#"{"selection":"party","effect_type":"health_heal_max_health_percent","amount":0.5,"chance":1.0}"#,
        )?;
        assert!(camp.requirements.is_empty());
        Ok(())
    }
}
