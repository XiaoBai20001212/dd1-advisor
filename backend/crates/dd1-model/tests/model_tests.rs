use dd1_model::{
    atomic_write_json, discover_steam_paths, discover_steam_paths_with_overrides, read_json_file,
    with_file_lock, BuildingSnapshot, CalcRequest, CalcResponse, ChecklistItem, ChecklistMatcher,
    EngineConstants, GameData, HeroSnapshot, ModelError, PlanState, RiskMode, SaveSnapshot,
    SCHEMA_VERSION,
};
use std::collections::BTreeMap;
use std::fs;
use std::path::PathBuf;

type TestResult = Result<(), Box<dyn std::error::Error>>;

const CONTRACT_REQUEST_JSON: &str = r#"{
  "schema_version": 2,
  "seed": 123456789,
  "risk_mode": "balanced",
  "gamedata_path": "data/gamedata.json",
  "snapshot": {
    "estate_name": "极暗",
    "game_mode": "base",
    "week": 3,
    "in_raid": false,
    "total_quests_finished": 2,
    "enabled_dlcs": ["musketeer"],
    "installed_dlcs": ["musketeer"],
    "wallet": { "gold": 11065, "bust": 10, "portrait": 10, "deed": 10, "crest": 24 },
    "dungeon_levels": { "crypts": 1, "weald": 0, "warrens": 0, "cove": 0 },
    "buildings": [
      { "id": "stage_coach", "name_zh": "驿站马车", "unlocked": true, "unlock_hint": "", "upgrades": { "numrecruits": 0, "rostersize": 0 } }
    ],
    "roster": [
      {
        "guid": 1, "name": "Reynauld", "hero_class": "crusader", "class_name_zh": "十字军",
        "resolve_level": 1, "resolve_xp": 4, "xp_to_next": 4,
        "status": "available", "building_name": "",
        "hp": 33.0, "max_hp": 33.0, "stress": 84.0,
        "weapon_rank": 0, "armour_rank": 0,
        "unlocked_combat_skills": ["smite", "zealous_accusation"],
        "selected_combat_skills": ["smite", "zealous_accusation"],
        "unlocked_camping_skills": ["encourage"],
        "selected_camping_skills": ["encourage"],
        "trinkets": ["blight_charm"],
        "quirks": [
          { "id": "kleptomaniac", "name_zh": "盗窃癖", "is_positive": false, "is_disease": false, "is_locked": false, "is_new": false }
        ]
      }
    ],
    "stage_coach_recruits": [],
    "trinket_storage": [ { "id": "blight_charm", "name_zh": "枯萎护符", "rarity": "common", "count": 1 } ],
    "nomad_wagon_trinkets": [ { "id": "blight_amulet", "name_zh": "枯萎护身符", "rarity": "common", "price": 5000 } ],
    "quests": [
      {
        "index": 1, "id": "generated_0", "is_plot_quest": false,
        "dungeon": "crypts", "dungeon_name_zh": "遗迹",
        "quest_type": "cleanse", "difficulty": 1, "length": 2,
        "goal_ids": ["battle_all_rooms"], "resolve_xp": 3,
        "rewards": { "gold": 4500, "heirlooms": { "bust": 2 }, "trinkets": ["medics_boots"] }
      }
    ],
    "town_event": { "id": "arena_first", "name_zh": "竞技场" },
    "unknown_fields": []
  },
  "history": [
    { "week": 2, "gold": 7120, "heirlooms": { "bust": 10, "crest": 20 }, "roster_count": 2, "avg_stress": 13.5, "deaths": 0 }
  ]
}"#;

const CONTRACT_RESPONSE_JSON: &str = r#"{
  "schema_version": 2,
  "week": 3,
  "plan_id": "w3-abc123",
  "generated_at": "2026-12-07T17:30:00+08:00",
  "budget_summary": {
    "starting_gold": 11065,
    "planned_spend": 3150,
    "remaining_gold": 7915,
    "fiscal_stage": "ample",
    "fiscal_stage_zh": "宽裕",
    "cash_buffer_target": 1200,
    "projected_net_cashflow": 3250,
    "breakdown": { "skills_gear": 0, "sanitarium_stress": 1000, "nomad_trinkets": 0, "provisions": 2150 }
  },
  "checklist": [
    {
      "id": "act_upgrade_stage_coach_numrecruits",
      "category": "building",
      "priority": 1,
      "title": "升级驿站马车",
      "reason": "加快前期换血",
      "cost_gold": 0,
      "cost_heirlooms": { "deed": 3, "crest": 4 },
      "matcher": { "kind": "building_upgrade", "building": "stage_coach", "tree": "numrecruits", "min_level": 1 },
      "completed": false
    }
  ],
  "quest_recommendations": [],
  "hamlet_advice": {
    "recruits": [],
    "hero_management": [],
    "building_priorities": [],
    "horizon_warnings": [],
    "endgame_roster_tracker": { "target_lv6_count": 16, "current_lv5_plus": 0, "role_gaps": [] },
    "past_trend_summary": "第 2 周 -> 第 3 周"
  },
  "warnings": []
}"#;

#[test]
fn contract_v1_roundtrip_matches_schema() -> TestResult {
    let req: CalcRequest = serde_json::from_str(CONTRACT_REQUEST_JSON)?;
    assert_eq!(req.schema_version, SCHEMA_VERSION);
    assert_eq!(req.risk_mode, RiskMode::Balanced);
    assert_eq!(req.snapshot.wallet.gold, 11065);
    assert_eq!(req.snapshot.roster.len(), 1);
    let reencoded = serde_json::to_string(&req)?;
    let decoded: CalcRequest = serde_json::from_str(&reencoded)?;
    assert_eq!(req, decoded);

    let resp: CalcResponse = serde_json::from_str(CONTRACT_RESPONSE_JSON)?;
    assert_eq!(resp.schema_version, SCHEMA_VERSION);
    assert_eq!(resp.checklist.len(), 1);
    let resp_reencoded = serde_json::to_string(&resp)?;
    let resp_decoded: CalcResponse = serde_json::from_str(&resp_reencoded)?;
    assert_eq!(resp, resp_decoded);
    Ok(())
}

#[test]
fn checklist_matchers_and_plan_state_sync() -> TestResult {
    let mut snap = SaveSnapshot {
        in_raid: false,
        buildings: vec![BuildingSnapshot {
            id: "stage_coach".to_string(),
            upgrades: BTreeMap::from([("numrecruits".to_string(), 1)]),
            ..Default::default()
        }],
        roster: vec![
            HeroSnapshot {
                guid: 1,
                status: "staffed".to_string(),
                building_name: "abbey".to_string(),
                stress: 65.0,
                trinkets: vec!["speed_stone".to_string()],
                unlocked_combat_skills: vec!["smite".to_string()],
                unlocked_camping_skills: vec!["encourage".to_string()],
                ..Default::default()
            },
            HeroSnapshot {
                guid: 2,
                status: "staffed".to_string(),
                building_name: "sanitarium".to_string(),
                stress: 75.0,
                ..Default::default()
            },
            HeroSnapshot {
                guid: 3,
                status: "dead".to_string(),
                stress: 100.0,
                ..Default::default()
            },
        ],
        ..Default::default()
    };

    assert!(snap.roster[0].is_living());
    assert!(snap.roster[1].is_living());
    assert!(!snap.roster[2].is_living());
    assert!(!HeroSnapshot {
        status: "inactive".into(),
        ..Default::default()
    }
    .is_living());
    assert!(!HeroSnapshot {
        status: "gone".into(),
        ..Default::default()
    }
    .is_living());

    assert!(ChecklistMatcher::RecruitHero { guid: 1 }.matches(&snap));
    assert!(!ChecklistMatcher::RecruitHero { guid: 9 }.matches(&snap));
    assert!(ChecklistMatcher::BuildingUpgrade {
        building: "stage_coach".into(),
        tree: "numrecruits".into(),
        min_level: 1,
    }
    .matches(&snap));
    // StressRelief: abbey counts, sanitarium must NOT falsely complete, dead/missing/dismissed must not stick
    assert!(ChecklistMatcher::StressRelief {
        guid: 1,
        expected_activity: None
    }
    .matches(&snap));
    assert!(!ChecklistMatcher::StressRelief {
        guid: 2,
        expected_activity: None
    }
    .matches(&snap));
    assert!(ChecklistMatcher::StressRelief {
        guid: 3,
        expected_activity: None
    }
    .matches(&snap));
    assert!(ChecklistMatcher::StressRelief {
        guid: 99,
        expected_activity: None
    }
    .matches(&snap));
    // SanitariumTreatment: sanitarium counts, abbey does not, dead/dismissed do not stick
    assert!(ChecklistMatcher::SanitariumTreatment {
        guid: 2,
        expected_activity: None
    }
    .matches(&snap));
    assert!(!ChecklistMatcher::SanitariumTreatment {
        guid: 1,
        expected_activity: None
    }
    .matches(&snap));
    assert!(ChecklistMatcher::SanitariumTreatment {
        guid: 3,
        expected_activity: None
    }
    .matches(&snap));
    assert!(ChecklistMatcher::SanitariumTreatment {
        guid: 99,
        expected_activity: None
    }
    .matches(&snap));
    assert!(ChecklistMatcher::DismissHero { guid: 99 }.matches(&snap));
    assert!(!ChecklistMatcher::DismissHero { guid: 1 }.matches(&snap));
    assert!(ChecklistMatcher::EquipTrinket {
        guid: 1,
        trinket_id: "speed_stone".into(),
    }
    .matches(&snap));
    assert!(ChecklistMatcher::UnlockSkill {
        guid: 1,
        skill_id: "encourage".into(),
    }
    .matches(&snap));
    assert!(!ChecklistMatcher::EmbarkQuest {
        quest_id: "q1".into(),
    }
    .matches(&snap));

    let resp: CalcResponse = serde_json::from_str(CONTRACT_RESPONSE_JSON)?;
    let mut state = PlanState {
        schema_version: SCHEMA_VERSION,
        week: 3,
        risk_mode: RiskMode::Balanced,
        locked_at: "2026-12-07T17:30:00+08:00".into(),
        last_synced_at: "2026-12-07T17:30:00+08:00".into(),
        save_fingerprint: "fp1".into(),
        profile_key: "profile_0".into(),
        game_fingerprint: "gfp1".into(),
        planned_in_raid: false,
        active_constraints: None,
        plan_stale_reason: None,
        plan: resp,
        manual_overrides: BTreeMap::new(),
    };
    state.plan.checklist.push(ChecklistItem {
        id: "act_embark".into(),
        action_id: None,
        category: "quest".into(),
        priority: 2,
        title: "出发".into(),
        reason: "执行任务".into(),
        cost_gold: 0,
        cost_heirlooms: BTreeMap::new(),
        matcher: ChecklistMatcher::EmbarkQuest {
            quest_id: "q1".into(),
        },
        completed: false,
    });

    state.refresh_checklist(&snap);
    assert!(state.plan.checklist[0].completed);
    assert!(!state.plan.checklist[1].completed);

    snap.in_raid = true;
    state.refresh_checklist(&snap);
    assert!(state.plan.checklist[1].completed);
    Ok(())
}

#[test]
fn gamedata_defaults_and_atomic_write_overwrite() -> TestResult {
    let mut gd = GameData {
        schema_version: SCHEMA_VERSION,
        game_fingerprint: "test_fp".into(),
        ..Default::default()
    };
    gd.hash_dict.insert(1_183_861_218, "base_root".into());
    let ec = EngineConstants::default();
    assert!((ec.death_blow_resist_cap - 0.87).abs() < 1e-9);
    assert!((ec.single_heal_crit_chance - 0.12).abs() < 1e-9);
    assert!((ec.heart_attack_stress_threshold - 200.0).abs() < 1e-9);

    let temp_dir = unique_temp_dir("atomic_write");
    let target = temp_dir.join("gamedata.json");
    atomic_write_json(&target, &gd)?;
    gd.game_fingerprint = "test_fp_v2".into();
    atomic_write_json(&target, &gd)?;

    let loaded: GameData = read_json_file(&target)?;
    assert_eq!(loaded.game_fingerprint, "test_fp_v2");
    assert_eq!(
        loaded.hash_dict.get(&1_183_861_218).map(String::as_str),
        Some("base_root")
    );

    let entries: Vec<_> = fs::read_dir(&temp_dir)?.collect::<Result<Vec<_>, _>>()?;
    assert_eq!(entries.len(), 1, "no leftover .tmp files should remain");

    // Verify exclusive file lock acquires, executes, and releases cleanly.
    let lock_file = temp_dir.join(".write.lock");
    let locked_val: u32 = with_file_lock(&lock_file, || Ok::<u32, ModelError>(42))?;
    assert_eq!(locked_val, 42);
    let locked_again: u32 = with_file_lock(&lock_file, || Ok::<u32, ModelError>(99))?;
    assert_eq!(locked_again, 99);

    fs::remove_dir_all(&temp_dir)?;
    Ok(())
}

#[test]
fn dynamic_path_discovery_respects_overrides() -> TestResult {
    let temp_dir = unique_temp_dir("path_discovery");
    let fake_game = temp_dir.join("game");
    fs::create_dir_all(fake_game.join("shared"))?;
    fs::write(fake_game.join("shared").join("rules.json"), "{}")?;

    let fake_remote = temp_dir.join("remote");
    let fake_profile = fake_remote.join("profile_0");
    fs::create_dir_all(&fake_profile)?;
    fs::write(fake_profile.join("persist.game.json"), "{}")?;

    let found = discover_steam_paths_with_overrides(Some(&fake_game), Some(&fake_remote));
    assert_eq!(found.game_dir.as_deref(), Some(fake_game.as_path()));
    assert_eq!(found.save_root_dir.as_deref(), Some(fake_remote.as_path()));
    assert_eq!(found.profiles.len(), 1);
    assert_eq!(found.profiles[0].slot_name, "profile_0");

    let direct = discover_steam_paths_with_overrides(Some(&fake_game), Some(&fake_profile));
    assert_eq!(direct.profiles.len(), 1);
    assert_eq!(direct.profiles[0].path, fake_profile);

    // Probing the host environment must never panic even if DD1 is not installed.
    let _host = discover_steam_paths();
    fs::remove_dir_all(&temp_dir)?;
    Ok(())
}

fn unique_temp_dir(tag: &str) -> PathBuf {
    let mut dir = std::env::temp_dir();
    dir.push(format!("dd1_model_test_{tag}_{}", std::process::id()));
    let _ = fs::remove_dir_all(&dir);
    dir
}
