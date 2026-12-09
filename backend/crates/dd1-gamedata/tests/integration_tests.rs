use dd1_dson::dd_hash;
use dd1_gamedata::{
    build_calc_gamedata, calc_gamedata_matches, compute_plan_seed, compute_save_fingerprint,
    extract_and_save_gamedata, extract_gamedata, load_gamedata, load_save_snapshot, save_gamedata,
    write_calc_gamedata, LocalizationTable, EXTRACTOR_FORMAT_VERSION,
};
use dd1_model::{discover_steam_paths, SCHEMA_VERSION};
use std::fs;
use std::path::PathBuf;

type TestResult = Result<(), Box<dyn std::error::Error>>;

fn find_real_game_dir() -> Option<PathBuf> {
    discover_steam_paths().game_dir
}

fn find_real_profile_0() -> Option<PathBuf> {
    discover_steam_paths()
        .profiles
        .into_iter()
        .find(|p| p.slot_name == "profile_0")
        .map(|p| p.path)
}

#[test]
fn real_game_dir_extracts_full_static_ground_truth_and_roundtrips() -> TestResult {
    let Some(game_dir) = find_real_game_dir() else {
        eprintln!("SKIP: no local Darkest Dungeon install discovered");
        return Ok(());
    };

    let gd = extract_gamedata(&game_dir)?;
    assert_eq!(EXTRACTOR_FORMAT_VERSION, 3);
    assert_eq!(gd.schema_version, SCHEMA_VERSION);
    assert_eq!(gd.schema_version, 2);
    assert!(!gd.game_fingerprint.is_empty());

    // Non-arena DLC detection
    assert!(gd.installed_dlcs.iter().any(|d| d.id == "musketeer"));
    assert!(!gd
        .installed_dlcs
        .iter()
        .any(|d| d.dir_name == "1117860_arena_mp" || d.id == "arena_mp"));

    // Rules, torch brackets, engine constants, and mode overrides
    assert!((gd.rules.cutoff_always_hit - 0.95).abs() < 1e-9);
    assert_eq!(gd.rules.initiative_base, 8);
    assert_eq!(gd.rules.torch_brackets.len(), 5);
    assert_eq!(gd.rules.torch_brackets[0].min_torch, 76);
    assert_eq!(gd.rules.torch_brackets[0].max_torch, 100);
    assert_eq!(gd.rules.torch_brackets[4].min_torch, 0);
    assert_eq!(gd.rules.torch_brackets[4].max_torch, 0);
    assert!((gd.rules.engine_constants.death_blow_resist_cap - 0.87).abs() < 1e-9);
    assert!(gd.mode_overrides.contains_key("radiant"));
    assert!(gd.mode_overrides.contains_key("new_game_plus"));
    assert!(!gd.mode_overrides["new_game_plus"].rules_patch.is_empty());
    let radiant = &gd.mode_overrides["radiant"];
    assert_eq!(radiant.roster_sizes, vec![9, 12, 16, 21, 25, 30]);
    let rad_recruits = radiant
        .building_upgrades_patch
        .get("stage_coach.upgraded_recruits")
        .ok_or("missing radiant stage_coach.upgraded_recruits patch")?;
    assert_eq!(rad_recruits.tiers.len(), 4);
    assert_eq!(rad_recruits.tiers[3].code, "d");
    assert_eq!(radiant.hero_upgrades_patch.len(), 30);
    let rad_wep: Vec<u32> = radiant.hero_upgrades_patch["crusader.weapon"]
        .tiers
        .iter()
        .map(|t| t.costs.get("gold").copied().unwrap_or(0))
        .collect();
    assert_eq!(rad_wep, vec![750, 1500, 2500, 4000]);
    let ngp = &gd.mode_overrides["new_game_plus"];
    assert_eq!(ngp.hero_upgrades_patch.len(), 30);
    let ngp_wep: Vec<u32> = ngp.hero_upgrades_patch["crusader.weapon"]
        .tiers
        .iter()
        .map(|t| t.costs.get("gold").copied().unwrap_or(0))
        .collect();
    assert_eq!(ngp_wep, vec![750, 2000, 4000, 8000]);

    // 16 hero classes (15 base + musketeer), Antiquarian extra loot/stack
    assert_eq!(gd.heroes.len(), 16, "expected 16 hero classes");
    assert!(gd.heroes.contains_key("musketeer"));
    let crusader = gd.heroes.get("crusader").ok_or("missing crusader")?;
    assert_eq!(crusader.weapons.len(), 5);
    assert_eq!(crusader.armours.len(), 5);
    assert_eq!(crusader.combat_skills.len(), 7);
    assert_eq!(crusader.combat_skills["smite"].len(), 5);

    let antiq = gd.heroes.get("antiquarian").ok_or("missing antiquarian")?;
    assert_eq!(antiq.extra_stack_limit, Some(750));
    assert_eq!(antiq.extra_battle_loot.as_deref(), Some("ANTIQ"));
    assert_eq!(antiq.extra_curio_loot.as_deref(), Some("ANTIQ"));

    // Structured combat skill & effect fields
    let hwm = gd.heroes.get("highwayman").ok_or("missing highwayman")?;
    let duelist_lv0 = &hwm.combat_skills["duelist_advance"][0];
    assert!(duelist_lv0.is_crit_valid);
    assert!(
        duelist_lv0
            .effects
            .iter()
            .any(|eid| gd.effects.get(eid).is_some_and(|e| e.riposte)),
        "duelist_advance must link to an effect with riposte == true"
    );
    let protect_me = &antiq.combat_skills["protect_me"][0];
    assert!(!protect_me.self_target_valid);
    assert!(protect_me.effects.iter().any(|eid| gd
        .effects
        .get(eid)
        .is_some_and(|e| e.guard && e.swap_source_and_target)));
    let abom = gd.heroes.get("abomination").ok_or("missing abomination")?;
    let transform = &abom.combat_skills["transform"][0];
    assert_eq!(transform.valid_modes, vec!["human", "beast"]);
    assert!(transform.is_continue_turn);
    let gr = gd
        .heroes
        .get("grave_robber")
        .ok_or("missing grave_robber")?;
    assert!(gr.combat_skills["pick"][0].ignore_protection);
    let jester = gd.heroes.get("jester").ok_or("missing jester")?;
    assert!(jester.combat_skills["dirk_stab"][0].ignore_guard);
    assert!(antiq.combat_skills["flashpowder"][0].ignore_stealth);
    assert!(!antiq.combat_skills["flashpowder"][0].is_crit_valid);
    assert!(!gd.buildings.contains_key("circus"));

    // 254 monster variants, 165 monster brains, 1,189 effects, 2,020 raw buffs (2,017 unique in base + 2 extra = 2,019)
    assert_eq!(gd.monsters.len(), 254);
    assert_eq!(gd.monster_brains.len(), 165);
    assert_eq!(gd.effects.len(), 1189);
    assert_eq!(gd.buffs.len(), 2019);

    // Promoted EffectDef 24+7 fields, monster spawn_effects, and camping requirements
    assert_eq!(gd.effects.values().filter(|e| e.shuffle_target).count(), 13);
    assert_eq!(gd.effects.values().filter(|e| e.shuffle_party).count(), 6);
    assert_eq!(
        gd.effects
            .values()
            .filter(|e| !e.summon_monsters.is_empty())
            .count(),
        55
    );
    assert!(gd.effects["FlareClear 1"].untag);
    assert!(gd.effects["FlareClear 1"].unstun);
    assert_eq!(
        gd.effects["switch_mode_beast_self"].set_mode.as_deref(),
        Some("beast")
    );
    assert_eq!(gd.effects["Madman Horror 1"].dot_stress, Some(3));
    assert!(gd.effects["laudanum"].clear_dot_stress);
    assert_eq!(
        gd.effects["Bolster 1"].buff_duration_type.as_deref(),
        Some("combat_end")
    );
    assert!(gd.effects["Call of the Deep 1"]
        .stat_deltas
        .contains_key("crit_chance_add"));
    assert_eq!(
        gd.monsters["skeleton_militia_B"].spawn_effects,
        vec!["Stealth2"]
    );
    assert_eq!(
        gd.monsters["brigand_cannon_A"].spawn_effects,
        vec!["CannonArmor1"]
    );
    assert_eq!(
        gd.camping_skills["sanctuary"].effects[1].requirements,
        vec!["has_deaths_door_recovery_buffs"]
    );

    // Dirty `.target 1234.is_user_selected_targets` monster parsed cleanly
    let heart = gd
        .monsters
        .get("ancestor_heart_D")
        .ok_or("missing ancestor_heart_D")?;
    let kill_pill = heart
        .skills
        .iter()
        .find(|s| s.id == "kill_pill")
        .ok_or("missing kill_pill")?;
    assert_eq!(kill_pill.target_spec, "1234");
    assert!((kill_pill.atk - 2.2375).abs() < 1e-6);

    // 495 trinkets (490 base + 5 musketeer), 170 quirks
    assert_eq!(gd.trinkets.len(), 495);
    assert!(gd.trinkets.contains_key("wrathful_hat"));
    assert_eq!(gd.quirks.len(), 170);

    // 60 curios with Chinese names & critical trap warnings
    assert_eq!(gd.curios.len(), 60);
    let books = gd.curios.get("stack_of_books").ok_or("missing books")?;
    assert_eq!(books.name_zh, "书堆");
    assert!(books
        .warnings
        .iter()
        .any(|w| w.contains("火把") && w.contains("100")));

    let relief = gd.curios.get("bas_relief").ok_or("missing bas_relief")?;
    assert_eq!(relief.name_zh, "浮雕");
    assert!(relief
        .warnings
        .iter()
        .any(|w| w.contains("铁铲") && w.contains("100")));

    let altar = gd
        .curios
        .get("shamblers_altar")
        .ok_or("missing shamblers_altar")?;
    assert!(altar
        .warnings
        .iter()
        .any(|w| w.contains("火把") && w.contains("Boss")));

    // Row 10 overflow `CCrave` tags recovered & Brackish Tidepool effect summary accurate
    for cid in ["pile_of_bones", "dinner_cart", "ancestors_knapsack"] {
        let curio = gd.curios.get(cid).ok_or_else(|| format!("missing {cid}"))?;
        assert!(
            curio.tags.contains(&"CCrave".to_owned()),
            "{cid} missing CCrave tag: {:?}",
            curio.tags
        );
    }
    let tidepool = gd
        .curios
        .get("brackish_tidepool")
        .ok_or("missing brackish_tidepool")?;
    assert_eq!(tidepool.barehand_risk, "high");
    assert_eq!(gd.curios["iron_maiden"].barehand_risk, "high");
    assert_eq!(gd.curios["beast_carcass"].barehand_risk, "high");
    assert_eq!(gd.curios["stack_of_books"].barehand_risk, "high");
    assert_eq!(gd.curios["heirloom_chest"].barehand_risk, "mixed");
    let tide_rec = tidepool
        .recommended_interactions
        .iter()
        .find(|r| r.item_id == "antivenom")
        .ok_or("missing brackish_tidepool antivenom rec")?;
    assert!(
        tide_rec.effect_summary.contains("回血") && tide_rec.effect_summary.contains("减压"),
        "unexpected tidepool summary: {}",
        tide_rec.effect_summary
    );
    assert!(
        !tide_rec.effect_summary.contains("清除"),
        "brackish_tidepool must not claim status cure: {}",
        tide_rec.effect_summary
    );

    // 64 camping skills and exact 5 anti-ambush skills
    assert_eq!(gd.camping_skills.len(), 64);
    let mut anti_ambush: Vec<&str> = gd
        .camping_skills
        .values()
        .filter(|s| s.prevents_ambush)
        .map(|s| s.id.as_str())
        .collect();
    anti_ambush.sort_unstable();
    assert_eq!(
        anti_ambush,
        vec![
            "bandits_sense",
            "hounds_watch",
            "sanctuary",
            "unspeakable_commune",
            "zealous_vigil"
        ]
    );

    // Loot overrides, provisions, exchanges, town events (wolf invasion)
    assert!(gd.loot_tables.iter().any(|t| t.id == "A"));
    assert!(gd.loot_tables.iter().any(|t| t.id == "S"));
    assert!(gd.darkness_bonuses.contains_key("battle"));
    assert!(gd
        .provisions
        .hero_class_starting_items
        .contains_key("crusader"));
    assert!(gd
        .provisions
        .hero_class_starting_items
        .contains_key("musketeer"));
    assert_eq!(gd.heirloom_exchanges.len(), 12);
    let wolf = gd
        .town_events
        .get("plot_quest_town_invasion_0")
        .ok_or("missing wolf invasion event")?;
    assert_eq!(wolf.minimum_week, 40);

    // Zero leftover `{?...}` translator comments across all schinese strings
    let mut leftover_comments = 0usize;
    for values in gd.localization_zh.values() {
        for v in values {
            if v.contains("{?") {
                leftover_comments += 1;
            }
        }
    }
    assert_eq!(
        leftover_comments, 0,
        "found unstripped {{?...}} translator comments"
    );

    let loc = LocalizationTable::from_map(gd.localization_zh.clone());
    assert_eq!(loc.hero_name("crusader"), Some("十字军"));
    assert_eq!(loc.hero_name("musketeer"), Some("火枪手"));
    assert_eq!(loc.trinket_name("blight_charm"), Some("抗毒挂坠"));
    assert_eq!(loc.building_name("stage_coach"), Some("驿站马车"));
    // Verify `arena_base.string_table.xml` excluded and post-self-closing entry preserved
    assert!(loc.first("menu_options_element_playfab_sandbox").is_none());
    assert!(loc.first("arena_mode_title").is_none());
    assert!(loc
        .first("str_user_information_already_used_camping_skill")
        .is_some());

    // Hash dictionary coverage
    assert_eq!(
        gd.hash_dict
            .get(&dd_hash(b"crusader.smite"))
            .map(String::as_str),
        Some("crusader.smite")
    );
    assert_eq!(
        gd.hash_dict
            .get(&dd_hash(b"crusader.encourage"))
            .map(String::as_str),
        Some("crusader.encourage")
    );
    assert_eq!(
        gd.hash_dict
            .get(&dd_hash(b"arena_first"))
            .map(String::as_str),
        Some("arena_first")
    );

    // Atomic save & reload roundtrip to a temporary directory
    let mut tmp = std::env::temp_dir();
    tmp.push(format!("dd1_gamedata_roundtrip_{}", std::process::id()));
    let _ = fs::remove_dir_all(&tmp);
    let out_file = tmp.join("gamedata.json");
    extract_and_save_gamedata(&game_dir, &out_file)?;
    let reloaded = load_gamedata(&out_file)?;
    assert_eq!(reloaded.heroes.len(), 16);
    assert_eq!(reloaded.trinkets.len(), 495);
    assert_eq!(reloaded.curios.len(), 60);
    assert_eq!(reloaded.game_fingerprint, gd.game_fingerprint);
    fs::remove_dir_all(&tmp)?;
    Ok(())
}

#[test]
fn real_profile_0_week3_save_snapshot_is_accurate_and_readonly() -> TestResult {
    let (Some(game_dir), Some(profile_dir)) = (find_real_game_dir(), find_real_profile_0()) else {
        eprintln!("SKIP: local Darkest Dungeon install or profile_0 not discovered");
        return Ok(());
    };

    let gd = extract_gamedata(&game_dir)?;
    let snap = load_save_snapshot(&profile_dir, &gd)?;

    // Campaign basics (live profile_0 advances as the player plays)
    assert!(!snap.estate_name.is_empty());
    assert!(!snap.game_mode.is_empty());
    assert!(snap.week >= 3, "expected week >= 3, got {}", snap.week);
    assert!(snap.total_quests_finished >= 2);
    assert!(snap.enabled_dlcs.contains(&"musketeer".to_owned()));

    // Dungeon levels map is populated
    assert!(snap.dungeon_levels.contains_key("crypts"));
    assert!(snap.dungeon_levels.contains_key("weald"));

    // Dynamic building unlock states match progression rules
    let bldg = |id: &str| {
        snap.buildings
            .iter()
            .find(|b| b.id == id)
            .ok_or_else(|| format!("missing building {id}"))
    };
    assert!(bldg("stage_coach")?.unlocked);
    assert!(bldg("nomad_wagon")?.unlocked);
    assert!(bldg("abbey")?.unlocked);
    assert!(bldg("tavern")?.unlocked);
    assert_eq!(bldg("blacksmith")?.unlocked, snap.total_quests_finished >= 3);
    assert_eq!(bldg("guild")?.unlocked, snap.total_quests_finished >= 3);
    assert_eq!(bldg("sanitarium")?.unlocked, snap.total_quests_finished >= 4);
    if !bldg("sanitarium")?.unlocked {
        assert!(!bldg("sanitarium")?.unlock_hint.is_empty());
    }

    // Roster & Stage Coach structural integrity
    assert!(snap.roster.len() >= 4);
    assert!(snap.roster.iter().all(|h| !h.hero_class.is_empty() && !h.class_name_zh.is_empty()));
    if let Some(reynauld) = snap.roster.iter().find(|h| h.guid == 1) {
        assert_eq!(reynauld.hero_class, "crusader");
        assert_eq!(reynauld.class_name_zh, "十字军");
        assert!(reynauld.base_max_hp >= 30.0);
        assert!(!reynauld.unlocked_combat_skills.is_empty());
        assert!(reynauld.unlocked_combat_skills.contains(&"smite".to_owned()));
        assert!(reynauld.unlocked_camping_skills.contains(&"encourage".to_owned()));
        if reynauld.status == "available" {
            assert!(reynauld.is_living());
            assert!(reynauld.activity_id.is_empty());
        }
    }

    assert!(!snap.stage_coach_recruits.is_empty());
    assert!(snap
        .stage_coach_recruits
        .iter()
        .all(|h| !h.hero_class.is_empty() && !h.class_name_zh.is_empty()));

    // Quests & town event resolution
    assert!(!snap.quests.is_empty());
    assert!(snap.quests.iter().all(|q| !q.dungeon.is_empty() && !q.dungeon_name_zh.is_empty()));
    if let Some(ev) = snap.town_event.as_ref() {
        assert!(!ev.name_zh.is_empty());
        if ev.id == "arena_first" {
            assert_eq!(ev.name_zh, "马戏团开张");
        }
    }

    // Zero opaque or unresolved fields on real profile_0 (including roster.status == 0 after Abbey)!
    assert!(
        snap.unknown_fields.is_empty(),
        "unexpected unknown_fields in profile_0: {:?}",
        snap.unknown_fields
    );

    // Deterministic save fingerprint & planning seed
    let fp1 = compute_save_fingerprint(&profile_dir)?;
    let fp2 = compute_save_fingerprint(&profile_dir)?;
    assert_eq!(fp1, fp2);
    assert_eq!(fp1.len(), 32);
    assert_eq!(
        compute_plan_seed(snap.week, &fp1),
        compute_plan_seed(snap.week, &fp2)
    );
    Ok(())
}

#[test]
fn real_game_dir_calc_export_reduces_size_and_preserves_ground_truth() -> TestResult {
    let Some(game_dir) = find_real_game_dir() else {
        eprintln!("SKIP: no local Darkest Dungeon install discovered");
        return Ok(());
    };

    let gd = extract_gamedata(&game_dir)?;
    assert_eq!(gd.schema_version, 2);
    assert!(gd.trinkets.values().all(|t| t.set_id.is_none()));

    let mut tmp = std::env::temp_dir();
    tmp.push(format!("dd1_gamedata_calc_export_{}", std::process::id()));
    let _ = fs::remove_dir_all(&tmp);
    let full_path = tmp.join("gamedata.json");
    let calc_path = tmp.join("gamedata_calc.json");

    save_gamedata(&gd, &full_path)?;
    write_calc_gamedata(&gd, &calc_path)?;

    let full_size = fs::metadata(&full_path)?.len();
    let calc_size = fs::metadata(&calc_path)?.len();
    let reduction_pct = (1.0 - (calc_size as f64) / (full_size as f64)) * 100.0;
    assert!(
        reduction_pct >= 65.0,
        "expected >= 65% reduction, got {reduction_pct:.2}% ({full_size} -> {calc_size})"
    );

    // Compact JSON & explicit boolean-false preservation on raw wire payload.
    let calc_raw = fs::read_to_string(&calc_path)?;
    assert!(
        !calc_raw.contains('\n'),
        "gamedata_calc.json must be compact"
    );
    assert!(calc_raw.contains(r#""is_crit_valid":false"#));
    assert!(calc_raw.contains(r#""is_stall_invalidating":false"#));
    assert!(calc_raw.contains(r#""on_miss":false"#));

    // Lightweight metadata freshness check.
    assert!(calc_gamedata_matches(&calc_path, 2, &gd.game_fingerprint));
    assert!(!calc_gamedata_matches(&calc_path, 1, &gd.game_fingerprint));
    assert!(!calc_gamedata_matches(&calc_path, 2, "stale_fingerprint"));

    // Lossless reload & structural verification against persisted full gamedata.json.
    let full_reloaded = load_gamedata(&full_path)?;
    let expected = build_calc_gamedata(&full_reloaded);
    let reloaded = load_gamedata(&calc_path)?;
    assert_eq!(reloaded, expected);
    assert_eq!(reloaded.schema_version, 2);
    assert!(reloaded.hash_dict.is_empty());

    // Curios keep barehand_outcomes intact (41/60 in vanilla + musketeer).
    let barehand_count = reloaded
        .curios
        .values()
        .filter(|c| !c.barehand_outcomes.is_empty())
        .count();
    assert!(
        barehand_count >= 40,
        "expected >= 40 curios with barehand_outcomes, got {barehand_count}"
    );

    // Effects strip raw_fields but keep all promoted fields and boolean flags.
    assert!(reloaded.effects.values().all(|e| e.raw_fields.is_empty()));
    assert!(reloaded.effects["FlareClear 1"].untag);
    assert!(reloaded.effects["Call of the Deep 1"]
        .stat_deltas
        .contains_key("crit_chance_add"));
    assert_eq!(
        reloaded
            .effects
            .values()
            .filter(|e| e.shuffle_party)
            .count(),
        6
    );
    assert_eq!(
        reloaded
            .effects
            .values()
            .filter(|e| !e.summon_monsters.is_empty())
            .count(),
        55
    );
    assert!(reloaded.effects.values().any(|e| e.on_miss == Some(false)));

    let crit_false_count = reloaded
        .heroes
        .values()
        .flat_map(|h| h.combat_skills.values())
        .flatten()
        .filter(|lv| !lv.is_crit_valid)
        .count();
    let stall_false_count = reloaded
        .heroes
        .values()
        .flat_map(|h| h.combat_skills.values())
        .flatten()
        .filter(|lv| lv.is_stall_invalidating == Some(false))
        .count();
    assert_eq!(crit_false_count, 120);
    assert_eq!(stall_false_count, 200);

    // Localization includes 16th `str_quirk_description_` and 17th `town_activity_name_` prefixes.
    let quirk_desc_count = reloaded
        .localization_zh
        .keys()
        .filter(|k| k.starts_with("str_quirk_description_"))
        .count();
    assert!(
        quirk_desc_count >= 40,
        "expected str_quirk_description_ entries, got {quirk_desc_count}"
    );
    let activity_name_count = reloaded
        .localization_zh
        .keys()
        .filter(|k| k.starts_with("town_activity_name_"))
        .count();
    assert_eq!(
        activity_name_count, 8,
        "expected 8 town_activity_name_ entries, got {activity_name_count}"
    );
    assert_eq!(
        reloaded.localization_zh.get("town_activity_name_bar"),
        Some(&vec!["吧台".to_owned()])
    );
    assert!(reloaded.localization_zh.values().all(|v| v.len() == 1));

    fs::remove_dir_all(&tmp)?;
    Ok(())
}

#[test]
#[ignore = "Manual maintenance helper: exports latest v2 gamedata.json + gamedata_calc.json to repo data/"]
fn refresh_local_data_v2_gamedata_pair() -> TestResult {
    let Some(game_dir) = find_real_game_dir() else {
        return Err("no local Darkest Dungeon install discovered".into());
    };
    let data_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .join("..")
        .join("data");
    let full_path = data_dir.join("gamedata.json");
    let calc_path = data_dir.join("gamedata_calc.json");

    let gd = extract_gamedata(&game_dir)?;
    save_gamedata(&gd, &full_path)?;
    write_calc_gamedata(&gd, &calc_path)?;

    let full_size = fs::metadata(&full_path)?.len();
    let calc_size = fs::metadata(&calc_path)?.len();
    let reduction_pct = (1.0 - (calc_size as f64) / (full_size as f64)) * 100.0;
    println!(
        "Exported v{} pair: full={} bytes, calc={} bytes (reduction={:.2}%)",
        gd.schema_version, full_size, calc_size, reduction_pct
    );
    Ok(())
}
