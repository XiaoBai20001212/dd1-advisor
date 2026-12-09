use crate::snapshot::{HeroSnapshot, SaveSnapshot, Wallet};
use serde::{Deserialize, Serialize};

/// Dependent building upgrade funded by a shared heirloom exchange action.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct ExchangeDependentUpgrade {
    pub building: String,
    pub tree: String,
    pub min_level: u32,
    pub cost_to_type: u32,
}

/// Pure predicate describing how to detect action completion in a `SaveSnapshot` (14 v2 variants).
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum ChecklistMatcher {
    RecruitHero {
        guid: u32,
    },
    BuildingUpgrade {
        building: String,
        tree: String,
        min_level: u32,
    },
    StressRelief {
        guid: u32,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        expected_activity: Option<String>,
    },
    SanitariumTreatment {
        guid: u32,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        expected_activity: Option<String>,
    },
    DismissHero {
        guid: u32,
    },
    EquipTrinket {
        guid: u32,
        trinket_id: String,
    },
    UnlockSkill {
        guid: u32,
        skill_id: String,
    },
    EmbarkQuest {
        quest_id: String,
    },
    UpgradeWeapon {
        guid: u32,
        min_rank: u32,
    },
    UpgradeArmour {
        guid: u32,
        min_rank: u32,
    },
    /// `min_level` is 0-based (`1-4` corresponds to in-game Lv2-Lv5).
    UpgradeSkill {
        guid: u32,
        skill_id: String,
        min_level: u32,
    },
    BuyNomadTrinket {
        trinket_id: String,
        min_owned_total: u32,
    },
    ExchangeHeirloom {
        from_type: String,
        to_type: String,
        target_to_amount: u32,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        target_building: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        target_tree: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        min_level: Option<u32>,
        #[serde(default, skip_serializing_if = "Vec::is_empty")]
        dependent_upgrades: Vec<ExchangeDependentUpgrade>,
    },
    LockQuirk {
        guid: u32,
        quirk_id: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        expected_activity: Option<String>,
    },
}

impl ChecklistMatcher {
    /// Evaluate whether this action has been completed in the latest snapshot.
    #[must_use]
    pub fn matches(&self, snapshot: &SaveSnapshot) -> bool {
        match self {
            Self::RecruitHero { guid } => snapshot.roster.iter().any(|h| h.guid == *guid),
            Self::BuildingUpgrade {
                building,
                tree,
                min_level,
            } => building_tree_level(snapshot, building, tree).is_some_and(|lv| lv >= *min_level),
            Self::StressRelief {
                guid,
                expected_activity: _,
            } => match_rostered_hero(snapshot, *guid, |h| {
                // Any valid Abbey/Tavern room cures afflictions & relieves stress in 1 week
                // (quirk-forbidden rooms are blocked by DD1 itself); keep `expected_activity` as
                // an advisory hint without blocking checklist completion across valid rooms.
                let in_facility = h.status == "staffed"
                    && matches!(h.building_name.as_str(), "abbey" | "tavern");
                in_facility || (!h.has_affliction() && h.stress <= 30.0)
            }),
            Self::SanitariumTreatment {
                guid,
                expected_activity,
            } => match_rostered_hero(snapshot, *guid, |h| {
                h.status == "staffed"
                    && h.building_name == "sanitarium"
                    && activity_matches(expected_activity.as_deref(), &h.activity_id)
            }),
            Self::DismissHero { guid } => !snapshot.roster.iter().any(|h| h.guid == *guid),
            Self::EquipTrinket { guid, trinket_id } => match_rostered_hero(snapshot, *guid, |h| {
                h.trinkets.iter().any(|t| t == trinket_id)
            }),
            Self::UnlockSkill { guid, skill_id } => match_rostered_hero(snapshot, *guid, |h| {
                h.unlocked_combat_skills.iter().any(|s| s == skill_id)
                    || h.unlocked_camping_skills.iter().any(|s| s == skill_id)
            }),
            Self::EmbarkQuest { .. } => snapshot.in_raid,
            Self::UpgradeWeapon { guid, min_rank } => {
                match_rostered_hero(snapshot, *guid, |h| h.weapon_rank >= *min_rank)
            }
            Self::UpgradeArmour { guid, min_rank } => {
                match_rostered_hero(snapshot, *guid, |h| h.armour_rank >= *min_rank)
            }
            Self::UpgradeSkill {
                guid,
                skill_id,
                min_level,
            } => match_rostered_hero(snapshot, *guid, |h| {
                h.combat_skill_levels
                    .get(skill_id)
                    .is_some_and(|lv| *lv >= *min_level)
            }),
            Self::BuyNomadTrinket {
                trinket_id,
                min_owned_total,
            } => {
                !snapshot
                    .nomad_wagon_trinkets
                    .iter()
                    .any(|t| t.id == *trinket_id)
                    || count_owned_trinkets(snapshot, trinket_id) >= *min_owned_total
            }
            Self::ExchangeHeirloom {
                from_type: _,
                to_type,
                target_to_amount,
                target_building,
                target_tree,
                min_level,
                dependent_upgrades,
            } => matches_exchange_heirloom(
                snapshot,
                to_type,
                *target_to_amount,
                target_building,
                target_tree,
                *min_level,
                dependent_upgrades,
            ),
            Self::LockQuirk {
                guid,
                quirk_id,
                expected_activity,
            } => match_rostered_hero(snapshot, *guid, |h| {
                matches_lock_quirk(h, quirk_id, expected_activity.as_deref())
            }),
        }
    }
}

/// Three-state guard for post-recruit hero matchers:
/// 1. Still waiting in the Stage Coach -> `false` (never auto-complete before recruiting).
/// 2. Living in the roster -> evaluate `predicate(hero)`.
/// 3. Dead/gone/dismissed (neither living in roster nor in Stage Coach) -> `true` (avoid stuck items).
fn match_rostered_hero(
    snapshot: &SaveSnapshot,
    guid: u32,
    predicate: impl FnOnce(&HeroSnapshot) -> bool,
) -> bool {
    if snapshot.stage_coach_recruits.iter().any(|h| h.guid == guid) {
        return false;
    }
    match snapshot.roster.iter().find(|h| h.guid == guid) {
        Some(hero) if hero.is_living() => predicate(hero),
        _ => true,
    }
}

fn activity_matches(expected: Option<&str>, actual: &str) -> bool {
    let Some(expected) = expected.map(str::trim).filter(|s| !s.is_empty()) else {
        return true;
    };
    let actual = actual.trim();
    actual.is_empty() || actual == expected
}

fn building_tree_level(snapshot: &SaveSnapshot, building: &str, tree: &str) -> Option<u32> {
    snapshot
        .buildings
        .iter()
        .find(|b| b.id == building)
        .and_then(|b| b.upgrades.get(tree))
        .copied()
}

fn count_owned_trinkets(snapshot: &SaveSnapshot, trinket_id: &str) -> u32 {
    let in_storage = snapshot
        .trinket_storage
        .iter()
        .filter(|t| t.id == trinket_id)
        .fold(0u32, |acc, t| acc.saturating_add(t.count));
    let equipped = snapshot
        .roster
        .iter()
        .filter(|h| h.is_living())
        .flat_map(|h| h.trinkets.iter())
        .filter(|t| t.as_str() == trinket_id)
        .fold(0u32, |acc, _| acc.saturating_add(1));
    in_storage.saturating_add(equipped)
}

fn wallet_currency(wallet: &Wallet, kind: &str) -> u32 {
    match kind {
        "bust" => wallet.bust,
        "portrait" => wallet.portrait,
        "deed" => wallet.deed,
        "crest" => wallet.crest,
        other => wallet.extra_currencies.get(other).copied().unwrap_or(0),
    }
}

fn matches_exchange_heirloom(
    snapshot: &SaveSnapshot,
    to_type: &str,
    target_to_amount: u32,
    target_building: &Option<String>,
    target_tree: &Option<String>,
    min_level: Option<u32>,
    dependent_upgrades: &[ExchangeDependentUpgrade],
) -> bool {
    let held = wallet_currency(&snapshot.wallet, to_type);
    if !dependent_upgrades.is_empty() {
        let mut remaining_need = 0u32;
        let mut completed_cost = 0u32;
        for dep in dependent_upgrades {
            if building_tree_level(snapshot, &dep.building, &dep.tree) >= Some(dep.min_level) {
                completed_cost = completed_cost.saturating_add(dep.cost_to_type);
            } else {
                remaining_need = remaining_need.saturating_add(dep.cost_to_type);
            }
        }
        let target_after_completed = target_to_amount.saturating_sub(completed_cost);
        return held >= remaining_need.max(target_after_completed);
    }
    held >= target_to_amount
        || matches_target_building(snapshot, target_building, target_tree, min_level)
}

fn matches_target_building(
    snapshot: &SaveSnapshot,
    building: &Option<String>,
    tree: &Option<String>,
    min_level: Option<u32>,
) -> bool {
    match (building.as_deref(), tree.as_deref(), min_level) {
        (Some(b), Some(t), Some(lv)) => {
            building_tree_level(snapshot, b, t).is_some_and(|cur| cur >= lv)
        }
        _ => false,
    }
}

fn matches_lock_quirk(hero: &HeroSnapshot, quirk_id: &str, expected: Option<&str>) -> bool {
    let required = expected
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .unwrap_or("treatment");
    hero.quirks.iter().any(|q| q.id == quirk_id && q.is_locked)
        || (hero.status == "staffed"
            && hero.building_name == "sanitarium"
            && activity_matches(Some(required), &hero.activity_id))
}
