//! Live per-hero semantic view metadata (`PlanApiResponse.hero_meta`) computed from the latest
//! `SaveSnapshot` and locked weekly plan (`WAVE2_DESIGN.md` §4.1).

use crate::inspect::{building_fallback_zh, hero_status_zh};
use crate::labels::{affliction_zh, virtue_zh};
use crate::runtime::AdvisorBundle;
use dd1_gamedata::LocalizationRef;
use dd1_model::{ChecklistMatcher, HeroSnapshot};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

/// Live per-hero semantic view metadata attached to `PlanApiResponse.hero_meta[guid]`.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct HeroViewMeta {
    pub stress_tone: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub affliction_name_zh: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub virtue_name_zh: Option<String>,
    pub status_zh: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub building_name_zh: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub action_zh: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub action_tone: Option<String>,
    #[serde(default)]
    pub expected_buildings: Vec<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub expected_activity: Option<String>,
}

/// Compute real-time `HeroViewMeta` for every hero in the live snapshot (`roster` + `stage_coach`).
#[must_use]
pub fn build_hero_view_meta(bundle: &AdvisorBundle) -> BTreeMap<u32, HeroViewMeta> {
    let loc = LocalizationRef::new(&bundle.gamedata.localization_zh);
    let mut map = BTreeMap::new();
    for hero in bundle
        .snapshot
        .roster
        .iter()
        .chain(bundle.snapshot.stage_coach_recruits.iter())
    {
        map.entry(hero.guid)
            .or_insert_with(|| compute_single_hero_meta(hero, bundle, &loc));
    }
    map
}

/// Shared Chinese label + tone for `HeroManagementAdvice.action` (single source across API & inspect).
#[must_use]
pub fn hero_action_meta(action: &str) -> (&str, &'static str) {
    match action {
        "rest_or_dismiss_watch" => ("建议观望/换人", "danger"),
        "dismiss" | "dismiss_hero" => ("建议解雇换人", "danger"),
        "high_stress_caution" => ("高压出征警示", "danger"),
        "stress_relief" => ("送去减压", "warn"),
        "idle_rest_watch" => ("留镇免出战", "warn"),
        "sanitarium_treatment" => ("疗养院洗癖", "accent"),
        "sanitarium_disease" => ("疗养院治病", "accent"),
        "lock_quirk" => ("疗养院锁癖", "accent"),
        other => (other, "accent"),
    }
}

fn compute_single_hero_meta(
    hero: &HeroSnapshot,
    bundle: &AdvisorBundle,
    loc: &LocalizationRef<'_>,
) -> HeroViewMeta {
    let stress_tone = if hero.has_affliction() || hero.stress >= 70.0 {
        "danger"
    } else if hero.stress >= 40.0 {
        "warn"
    } else {
        "safe"
    };
    let affliction_name_zh = hero
        .affliction_type_id
        .as_deref()
        .and_then(|id| affliction_zh(id, loc))
        .map(str::to_owned);
    let virtue_name_zh = hero
        .virtue_type_id
        .as_deref()
        .and_then(|id| virtue_zh(id, loc))
        .map(str::to_owned);
    let building_name_zh = (!hero.building_name.trim().is_empty()).then(|| {
        loc.building_name(&hero.building_name)
            .unwrap_or_else(|| building_fallback_zh(&hero.building_name))
            .to_owned()
    });

    let advice = bundle
        .plan_state
        .plan
        .hamlet_advice
        .hero_management
        .iter()
        .find(|m| m.guid == hero.guid);
    let (action_zh, action_tone) = match advice {
        Some(m) => {
            let (zh, tone) = hero_action_meta(&m.action);
            (Some(zh.to_owned()), Some(tone.to_owned()))
        }
        None => (None, None),
    };
    let (expected_buildings, expected_activity) =
        resolve_expected_facility(hero.guid, advice.map(|m| m.action.as_str()), bundle);

    HeroViewMeta {
        stress_tone: stress_tone.to_owned(),
        affliction_name_zh,
        virtue_name_zh,
        status_zh: hero_status_zh(&hero.status).to_owned(),
        building_name_zh,
        action_zh,
        action_tone,
        expected_buildings,
        expected_activity,
    }
}

fn resolve_expected_facility(
    guid: u32,
    action: Option<&str>,
    bundle: &AdvisorBundle,
) -> (Vec<String>, Option<String>) {
    for item in &bundle.plan_state.plan.checklist {
        match &item.matcher {
            ChecklistMatcher::StressRelief { guid: g, .. } if *g == guid => {
                // Any valid Abbey/Tavern room fulfills stress relief; do not pin a single room ID.
                return (vec!["abbey".to_owned(), "tavern".to_owned()], None);
            }
            ChecklistMatcher::SanitariumTreatment {
                guid: g,
                expected_activity,
            } if *g == guid => {
                return (vec!["sanitarium".to_owned()], expected_activity.clone());
            }
            ChecklistMatcher::LockQuirk {
                guid: g,
                expected_activity,
                ..
            } if *g == guid => {
                return (
                    vec!["sanitarium".to_owned()],
                    expected_activity
                        .clone()
                        .or_else(|| Some("treatment".to_owned())),
                );
            }
            _ => {}
        }
    }
    match action {
        Some("stress_relief") => (vec!["abbey".to_owned(), "tavern".to_owned()], None),
        Some("sanitarium_treatment") => (vec!["sanitarium".to_owned()], None),
        Some("sanitarium_disease") => (
            vec!["sanitarium".to_owned()],
            Some("disease_treatment".to_owned()),
        ),
        Some("lock_quirk") => (vec!["sanitarium".to_owned()], Some("treatment".to_owned())),
        _ => (Vec::new(), None),
    }
}
