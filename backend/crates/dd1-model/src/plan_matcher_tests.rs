use crate::plan_matcher::{ChecklistMatcher, ExchangeDependentUpgrade};
use crate::snapshot::{
    BuildingSnapshot, HeroQuirk, HeroSnapshot, NomadTrinket, SaveSnapshot, StorageTrinket, Wallet,
};
use std::collections::BTreeMap;

type TestResult = Result<(), Box<dyn std::error::Error>>;

fn test_hero(guid: u32, status: &str, stress: f32, affliction: Option<&str>) -> HeroSnapshot {
    HeroSnapshot {
        guid,
        status: status.into(),
        stress,
        affliction_type_id: affliction.map(str::to_owned),
        ..Default::default()
    }
}

fn post_recruit_matchers(guid: u32) -> [ChecklistMatcher; 8] {
    [
        ChecklistMatcher::StressRelief {
            guid,
            expected_activity: None,
        },
        ChecklistMatcher::SanitariumTreatment {
            guid,
            expected_activity: None,
        },
        ChecklistMatcher::EquipTrinket {
            guid,
            trinket_id: "sun_ring".into(),
        },
        ChecklistMatcher::UnlockSkill {
            guid,
            skill_id: "battle_heal".into(),
        },
        ChecklistMatcher::UpgradeWeapon { guid, min_rank: 1 },
        ChecklistMatcher::UpgradeArmour { guid, min_rank: 1 },
        ChecklistMatcher::UpgradeSkill {
            guid,
            skill_id: "smite".into(),
            min_level: 1,
        },
        ChecklistMatcher::LockQuirk {
            guid,
            quirk_id: "warrior_of_light".into(),
            expected_activity: None,
        },
    ]
}

#[test]
fn stress_relief_requires_no_affliction_and_checks_expected_activity() {
    let mut snap = SaveSnapshot {
        roster: vec![
            test_hero(7, "available", 25.0, Some("abusive")),
            test_hero(8, "available", 25.0, Some("  abusive  ")),
            test_hero(9, "available", 25.0, None),
            test_hero(10, "available", 25.0, Some("")),
            test_hero(11, "available", 25.0, Some("  ")),
            test_hero(12, "available", 25.0, Some("nothing")),
            test_hero(13, "available", 25.0, Some(" Nothing ")),
        ],
        ..Default::default()
    };
    for hero in &snap.roster[..2] {
        assert!(hero.has_affliction());
        assert!(!ChecklistMatcher::StressRelief {
            guid: hero.guid,
            expected_activity: None
        }
        .matches(&snap));
    }
    for hero in &snap.roster[2..] {
        assert!(!hero.has_affliction());
        assert!(ChecklistMatcher::StressRelief {
            guid: hero.guid,
            expected_activity: None
        }
        .matches(&snap));
    }

    snap.roster[0].status = "staffed".into();
    snap.roster[0].building_name = "abbey".into();
    snap.roster[0].activity_id = "prayer".into();
    let want_med = ChecklistMatcher::StressRelief {
        guid: 7,
        expected_activity: Some("meditation".into()),
    };
    // Any valid Abbey/Tavern room satisfies StressRelief even when expected_activity hints another room.
    assert!(want_med.matches(&snap));
    snap.roster[0].building_name = "tavern".into();
    snap.roster[0].activity_id = "gambling".into();
    assert!(want_med.matches(&snap));
    snap.roster[0].building_name = "abbey".into();
    snap.roster[0].activity_id.clear();
    assert!(want_med.matches(&snap));
    // Sanitarium must NEVER falsely satisfy StressRelief.
    snap.roster[0].building_name = "sanitarium".into();
    snap.roster[0].activity_id = "treatment".into();
    assert!(!want_med.matches(&snap));
}

#[test]
fn stage_coach_recruits_never_false_complete_post_recruit_matchers() {
    let snap = SaveSnapshot {
        roster: vec![
            test_hero(3, "dead", 100.0, None),
            test_hero(5, "available", 50.0, None),
        ],
        stage_coach_recruits: vec![test_hero(13, "available", 0.0, None)],
        ..Default::default()
    };
    assert!(post_recruit_matchers(13).iter().all(|m| !m.matches(&snap)));
    assert!(post_recruit_matchers(5).iter().all(|m| !m.matches(&snap)));
    assert!(post_recruit_matchers(3).iter().all(|m| m.matches(&snap)));
    assert!(post_recruit_matchers(99).iter().all(|m| m.matches(&snap)));
}

#[test]
fn sanitarium_and_lock_quirk_enforce_activity_ward_precision() {
    let mut hero = test_hero(1, "staffed", 40.0, None);
    hero.building_name = "sanitarium".into();
    hero.activity_id = "disease_treatment".into();
    hero.quirks.push(HeroQuirk {
        id: "warrior_of_light".into(),
        name_zh: "光明战士".into(),
        is_positive: true,
        is_locked: false,
        ..Default::default()
    });
    let mut snap = SaveSnapshot {
        roster: vec![hero],
        ..Default::default()
    };

    let quirk_ward = ChecklistMatcher::SanitariumTreatment {
        guid: 1,
        expected_activity: Some("treatment".into()),
    };
    let disease_ward = ChecklistMatcher::SanitariumTreatment {
        guid: 1,
        expected_activity: Some("disease_treatment".into()),
    };
    let lock_matcher = ChecklistMatcher::LockQuirk {
        guid: 1,
        quirk_id: "warrior_of_light".into(),
        expected_activity: None,
    };

    assert!(!quirk_ward.matches(&snap));
    assert!(disease_ward.matches(&snap));
    assert!(!lock_matcher.matches(&snap));

    snap.roster[0].activity_id = "treatment".into();
    assert!(quirk_ward.matches(&snap));
    assert!(!disease_ward.matches(&snap));
    assert!(lock_matcher.matches(&snap));

    snap.roster[0].status = "available".into();
    snap.roster[0].building_name.clear();
    snap.roster[0].activity_id.clear();
    assert!(!lock_matcher.matches(&snap));
    snap.roster[0].quirks[0].is_locked = true;
    assert!(lock_matcher.matches(&snap));
}

#[test]
fn upgrades_trinkets_exchanges_and_core_matchers_work_across_boundaries() {
    let mut hero = test_hero(2, "available", 20.0, None);
    hero.weapon_rank = 2;
    hero.armour_rank = 1;
    hero.combat_skill_levels.insert("smite".into(), 2);
    hero.unlocked_combat_skills.push("smite".into());
    hero.unlocked_camping_skills.push("peptalk".into());
    hero.trinkets.push("sun_ring".into());

    let mut dead_hero = test_hero(9, "dead", 100.0, None);
    dead_hero.trinkets.push("sun_ring".into());

    let mut guild = BuildingSnapshot {
        id: "guild".into(),
        unlocked: true,
        ..Default::default()
    };
    guild.upgrades.insert("cost".into(), 1);

    let mut snap = SaveSnapshot {
        in_raid: false,
        wallet: Wallet {
            gold: 5000,
            bust: 6,
            portrait: 1,
            deed: 4,
            crest: 10,
            extra_currencies: BTreeMap::from([("shard".into(), 50)]),
        },
        buildings: vec![guild],
        roster: vec![hero, dead_hero],
        trinket_storage: vec![StorageTrinket {
            id: "sun_ring".into(),
            count: 1,
            ..Default::default()
        }],
        nomad_wagon_trinkets: vec![NomadTrinket {
            id: "sun_ring".into(),
            price: 12000,
            ..Default::default()
        }],
        ..Default::default()
    };

    assert!(ChecklistMatcher::RecruitHero { guid: 2 }.matches(&snap));
    assert!(!ChecklistMatcher::RecruitHero { guid: 99 }.matches(&snap));
    assert!(ChecklistMatcher::DismissHero { guid: 99 }.matches(&snap));
    assert!(!ChecklistMatcher::DismissHero { guid: 2 }.matches(&snap));
    assert!(ChecklistMatcher::BuildingUpgrade { building: "guild".into(), tree: "cost".into(), min_level: 1 }.matches(&snap));
    assert!(ChecklistMatcher::EquipTrinket { guid: 2, trinket_id: "sun_ring".into() }.matches(&snap));
    assert!(ChecklistMatcher::UnlockSkill { guid: 2, skill_id: "peptalk".into() }.matches(&snap));
    assert!(!ChecklistMatcher::EmbarkQuest { quest_id: "q1".into() }.matches(&snap));
    snap.in_raid = true;
    assert!(ChecklistMatcher::EmbarkQuest { quest_id: "q1".into() }.matches(&snap));

    assert!(ChecklistMatcher::UpgradeWeapon { guid: 2, min_rank: 2 }.matches(&snap));
    assert!(!ChecklistMatcher::UpgradeWeapon { guid: 2, min_rank: 3 }.matches(&snap));
    assert!(ChecklistMatcher::UpgradeArmour { guid: 2, min_rank: 1 }.matches(&snap));
    assert!(!ChecklistMatcher::UpgradeArmour { guid: 2, min_rank: 2 }.matches(&snap));
    assert!(ChecklistMatcher::UpgradeSkill { guid: 2, skill_id: "smite".into(), min_level: 2 }.matches(&snap));
    assert!(!ChecklistMatcher::UpgradeSkill { guid: 2, skill_id: "smite".into(), min_level: 3 }.matches(&snap));

    // Dead hero trinket is excluded: 1 in storage + 1 on living hero = 2.
    assert!(ChecklistMatcher::BuyNomadTrinket { trinket_id: "sun_ring".into(), min_owned_total: 2 }.matches(&snap));
    assert!(!ChecklistMatcher::BuyNomadTrinket { trinket_id: "sun_ring".into(), min_owned_total: 3 }.matches(&snap));
    snap.nomad_wagon_trinkets.clear();
    assert!(ChecklistMatcher::BuyNomadTrinket { trinket_id: "sun_ring".into(), min_owned_total: 3 }.matches(&snap));

    // ExchangeHeirloom stays checked once target building reaches min_level after spending heirlooms.
    let exchange = ChecklistMatcher::ExchangeHeirloom {
        from_type: "bust".into(),
        to_type: "portrait".into(),
        target_to_amount: 2,
        target_building: Some("guild".into()),
        target_tree: Some("cost".into()),
        min_level: Some(2),
        dependent_upgrades: vec![],
    };
    assert!(!exchange.matches(&snap));
    snap.wallet.portrait = 2;
    assert!(exchange.matches(&snap));
    snap.wallet.portrait = 0;
    snap.buildings[0].upgrades.insert("cost".into(), 2);
    assert!(exchange.matches(&snap));

    let shard_exchange = ChecklistMatcher::ExchangeHeirloom {
        from_type: "crest".into(),
        to_type: "shard".into(),
        target_to_amount: 50,
        target_building: None,
        target_tree: None,
        min_level: None,
        dependent_upgrades: vec![],
    };
    assert!(shard_exchange.matches(&snap));
}

#[test]
fn exchange_heirloom_multi_building_conservation_is_order_independent() -> TestResult {
    let mut snap = SaveSnapshot {
        wallet: Wallet { deed: 4, ..Default::default() },
        buildings: vec![
            BuildingSnapshot { id: "stage_coach".into(), unlocked: true, ..Default::default() },
            BuildingSnapshot { id: "blacksmith".into(), unlocked: true, ..Default::default() },
        ],
        ..Default::default()
    };
    let matcher = ChecklistMatcher::ExchangeHeirloom {
        from_type: "crest".into(),
        to_type: "deed".into(),
        target_to_amount: 6,
        target_building: None,
        target_tree: None,
        min_level: None,
        dependent_upgrades: vec![
            ExchangeDependentUpgrade { building: "stage_coach".into(), tree: "rostersize".into(), min_level: 1, cost_to_type: 3 },
            ExchangeDependentUpgrade { building: "blacksmith".into(), tree: "weapon".into(), min_level: 1, cost_to_type: 3 },
        ],
    };

    // Initial 4 deeds < 6 total needed -> false.
    assert!(!matcher.matches(&snap));
    // Spending own deeds to upgrade A first without exchanging (1 deed left < 3 still needed for B) -> false.
    let mut upgrade_a_before_exchange = snap.clone();
    upgrade_a_before_exchange.wallet.deed = 1;
    upgrade_a_before_exchange.buildings[0].upgrades.insert("rostersize".into(), 1);
    assert!(!matcher.matches(&upgrade_a_before_exchange));

    // After exchanging 2 deeds (6 deeds >= 6 needed) -> true.
    snap.wallet.deed = 6;
    assert!(matcher.matches(&snap));
    // After upgrading A first (3 deeds left >= 3 needed for B) -> stays true without regressing.
    snap.wallet.deed = 3;
    snap.buildings[0].upgrades.insert("rostersize".into(), 1);
    assert!(matcher.matches(&snap));
    // After upgrading both A and B (0 deeds left >= 0 needed) -> true.
    snap.wallet.deed = 0;
    snap.buildings[1].upgrades.insert("weapon".into(), 1);
    assert!(matcher.matches(&snap));

    // JSON round-trip preserves dependent_upgrades and omits it when empty.
    let encoded = serde_json::to_string(&matcher)?;
    assert!(encoded.contains("dependent_upgrades"));
    assert_eq!(serde_json::from_str::<ChecklistMatcher>(&encoded)?, matcher);
    Ok(())
}

#[test]
fn exchange_heirloom_excess_target_guards_both_before_and_after_upgrade() {
    let mut snap = SaveSnapshot {
        wallet: Wallet { portrait: 5, ..Default::default() },
        buildings: vec![BuildingSnapshot { id: "guild".into(), unlocked: true, ..Default::default() }],
        ..Default::default()
    };
    let matcher = ChecklistMatcher::ExchangeHeirloom {
        from_type: "bust".into(), to_type: "portrait".into(), target_to_amount: 7,
        target_building: Some("guild".into()), target_tree: Some("cost".into()), min_level: Some(1),
        dependent_upgrades: vec![ExchangeDependentUpgrade { building: "guild".into(), tree: "cost".into(), min_level: 1, cost_to_type: 2 }],
    };
    assert!(!matcher.matches(&snap)); // held=5 < target=7 even though dep needs only 2
    let mut skipped_exchange = snap.clone();
    skipped_exchange.wallet.portrait = 3;
    skipped_exchange.buildings[0].upgrades.insert("cost".into(), 1);
    assert!(!matcher.matches(&skipped_exchange)); // upgrading without exchanging still fails (3 < 7-2)
    snap.wallet.portrait = 7;
    assert!(matcher.matches(&snap)); // exchanged to 7 -> true
    snap.wallet.portrait = 5;
    snap.buildings[0].upgrades.insert("cost".into(), 1);
    assert!(matcher.matches(&snap)); // immediately spending 2 on dep upgrade stays true (5 >= 7-2)
}

#[test]
fn all_14_matcher_variants_roundtrip_with_expected_kind_tags() -> TestResult {
    let payloads = [
        ("recruit_hero", r#"{"kind":"recruit_hero","guid":1}"#),
        ("building_upgrade", r#"{"kind":"building_upgrade","building":"guild","tree":"cost","min_level":1}"#),
        ("stress_relief", r#"{"kind":"stress_relief","guid":1,"expected_activity":"meditation"}"#),
        ("sanitarium_treatment", r#"{"kind":"sanitarium_treatment","guid":1,"expected_activity":"treatment"}"#),
        ("dismiss_hero", r#"{"kind":"dismiss_hero","guid":1}"#),
        ("equip_trinket", r#"{"kind":"equip_trinket","guid":1,"trinket_id":"sun_ring"}"#),
        ("unlock_skill", r#"{"kind":"unlock_skill","guid":1,"skill_id":"smite"}"#),
        ("embark_quest", r#"{"kind":"embark_quest","quest_id":"plot_0"}"#),
        ("upgrade_weapon", r#"{"kind":"upgrade_weapon","guid":1,"min_rank":2}"#),
        ("upgrade_armour", r#"{"kind":"upgrade_armour","guid":1,"min_rank":2}"#),
        ("upgrade_skill", r#"{"kind":"upgrade_skill","guid":1,"skill_id":"smite","min_level":2}"#),
        ("buy_nomad_trinket", r#"{"kind":"buy_nomad_trinket","trinket_id":"sun_ring","min_owned_total":1}"#),
        ("exchange_heirloom", r#"{"kind":"exchange_heirloom","from_type":"bust","to_type":"portrait","target_to_amount":2,"target_building":"guild","target_tree":"cost","min_level":1}"#),
        ("lock_quirk", r#"{"kind":"lock_quirk","guid":1,"quirk_id":"warrior_of_light","expected_activity":"treatment"}"#),
    ];
    for (tag, raw) in payloads {
        let parsed: ChecklistMatcher = serde_json::from_str(raw)?;
        let encoded = serde_json::to_string(&parsed)?;
        assert!(encoded.contains(&format!(r#""kind":"{tag}""#)));
        assert_eq!(serde_json::from_str::<ChecklistMatcher>(&encoded)?, parsed);
    }
    Ok(())
}
