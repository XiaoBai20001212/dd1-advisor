use dd1_dson::dd_hash;
use dd1_gamedata::{
    build_calc_gamedata, calc_gamedata_matches, clean_localization_text,
    compute_game_dir_fingerprint, compute_plan_seed, compute_save_fingerprint, enrich_curio,
    extract_gamedata, load_gamedata, load_save_snapshot, parse_curios_csv_str, parse_darkest_line,
    parse_darkest_str, parse_launch_ranks, write_calc_gamedata, DarkestValue, LocalizationRef,
    LocalizationTable, CALC_LOCALIZATION_PREFIXES,
};
use dd1_model::{
    BuffDef, BuildingDef, CombatSkillLevel, CurioDef, CurioItemInteraction, CurioOutcome,
    CurioResultEntry, EffectDef, GameData, HeroArmourRank, HeroClassDef, ModeOverrideData,
    QuirkDef, TrinketDef, UpgradeTierDef, UpgradeTreeDef, SCHEMA_VERSION,
};
use std::collections::BTreeMap;
use std::fs;
use std::path::PathBuf;

type TestResult = Result<(), Box<dyn std::error::Error>>;

#[test]
fn darkest_parser_handles_types_percentages_quotes_and_dirty_tokens() -> TestResult {
    let sample = r#"
// Comment line ignored
resistances: .stun 40% .poison 30% .death_blow 67% // trailing comment
combat_skill: .id "bulwark_of_faith" .level 0 .type "melee" .atk 85% .dmg -40% .crit 6.5% .launch 21 .target  .is_crit_valid True .effect "Crusader Bulwark 1" "Mark" .is_stall_invalidating false
skill: .id "kill_pill" .atk 223.75% .dmg 11 23 .launch 4321 .target 1234.is_user_selected_targets true .can_miss False
effect: .name "Captain Curse 1" .chance 100% .damage_high_multiply -33%.on_hit true .on_miss false.queue true
"#;

    let lines = parse_darkest_str(sample);
    assert_eq!(lines.len(), 4);

    // Percentages & comments
    assert!((lines[0].first_f64("stun").ok_or("missing stun")? - 0.40).abs() < 1e-9);
    assert!((lines[0].first_f64("death_blow").ok_or("missing db")? - 0.67).abs() < 1e-9);

    // Empty .target, quoted multi-value .effect, mixed-case booleans, decimal percentage 6.5%
    assert_eq!(
        lines[1].first_str("id").as_deref(),
        Some("bulwark_of_faith")
    );
    assert!((lines[1].first_f64("dmg").ok_or("missing dmg")? - (-0.40)).abs() < 1e-9);
    assert!((lines[1].first_f64("crit").ok_or("missing crit")? - 0.065).abs() < 1e-9);
    assert_eq!(lines[1].values("target"), &[]);
    assert_eq!(lines[1].first_bool("is_crit_valid"), Some(true));
    assert_eq!(lines[1].first_bool("is_stall_invalidating"), Some(false));
    assert_eq!(
        lines[1].all_strings("effect"),
        vec!["Crusader Bulwark 1", "Mark"]
    );
    assert_eq!(parse_launch_ranks("4321"), vec![4, 3, 2, 1]);

    // Dirty missing-space token `1234.is_user_selected_targets` without breaking `223.75%`
    assert!((lines[2].first_f64("atk").ok_or("missing atk")? - 2.2375).abs() < 1e-9);
    assert_eq!(lines[2].first_str("target").as_deref(), Some("1234"));
    assert_eq!(lines[2].first_bool("is_user_selected_targets"), Some(true));
    assert_eq!(lines[2].first_bool("can_miss"), Some(false));
    assert_eq!(lines[2].all_i32("dmg"), vec![11, 23]);

    // Dirty `-33%.on_hit` and `false.queue`
    assert!(
        (lines[3]
            .first_f64("damage_high_multiply")
            .ok_or("missing mult")?
            - (-0.33))
            .abs()
            < 1e-9
    );
    assert_eq!(lines[3].first_bool("on_hit"), Some(true));
    assert_eq!(lines[3].first_bool("on_miss"), Some(false));
    assert_eq!(lines[3].first_bool("queue"), Some(true));

    // Direct single-line parse ignores blank/comment
    assert!(parse_darkest_line("   // just comment").is_none());
    assert_eq!(
        lines[2].values("is_user_selected_targets"),
        &[DarkestValue::Bool(true)]
    );
    Ok(())
}

#[test]
fn localization_parses_schinese_strips_comments_and_applies_pc_overrides() {
    let xml = r#"<?xml version="1.0" encoding="UTF-8"?>
<root>
  <language id="english">
    <entry id="hero_class_name_crusader"><![CDATA[Crusader]]></entry>
  </language>
  <language id="schinese">
    <entry id="hero_class_name_crusader"><![CDATA[十字军]]></entry>
    <entry id="combat_skill_name_crusader_smite"><![CDATA[惩戒]]></entry>
    <entry id="camping_skill_name_encourage"><![CDATA[鼓舞]]></entry>
    <entry id="str_inventory_title_trinketblight_charm"><![CDATA[抗毒挂坠]]></entry>
    <entry id="str_quirk_name_kleptomaniac"><![CDATA[盗窃癖]]></entry>
    <entry id="str_quirk_description_kleptomaniac"><![CDATA[{?curio_tag}有可能会偷东西。]]></entry>
    <entry id="str_monstername_skeleton_common_A"><![CDATA[骸骨暴民]]></entry>
    <entry id="dungeon_name_crypts"><![CDATA[遗迹]]></entry>
    <entry id="town_name_stage_coach"><![CDATA[驿站马车]]></entry>
    <entry id="str_curio_title_stack_of_books"><![CDATA[书堆]]></entry>
    <entry id="str_help_town_0"><![CDATA[基础提示]]></entry>
    <entry id="[ps4]str_help_town_0"><![CDATA[PS4提示]]></entry>
    <entry id="[xb1]str_help_town_0"><![CDATA[XB1提示]]></entry>
    <entry id="[pc]str_help_town_0"><![CDATA[{colour_start|town_activity_log_positive_result}[右键点击]{colour_end}{?hero_name}查看详情]]></entry>
    <entry id="bark_dup"><![CDATA[台词一]]></entry>
    <entry id="bark_dup"><![CDATA[台词二]]></entry>
  </language>
</root>"#;

    let loc = LocalizationTable::parse_xml_str(xml);
    assert_eq!(loc.hero_name("crusader"), Some("十字军"));
    assert_eq!(loc.combat_skill_name("crusader", "smite"), Some("惩戒"));
    assert_eq!(loc.camping_skill_name("encourage"), Some("鼓舞"));
    assert_eq!(loc.trinket_name("blight_charm"), Some("抗毒挂坠"));
    assert_eq!(loc.quirk_name("kleptomaniac"), Some("盗窃癖"));
    assert_eq!(loc.quirk_desc("kleptomaniac"), Some("有可能会偷东西。"));
    assert_eq!(loc.monster_name("skeleton_common_A"), Some("骸骨暴民"));
    assert_eq!(loc.dungeon_name("crypts"), Some("遗迹"));
    assert_eq!(loc.building_name("stage_coach"), Some("驿站马车"));
    assert_eq!(loc.curio_name("stack_of_books"), Some("书堆"));

    // `[pc]` overrides base key; console keys filtered out
    assert_eq!(loc.first("str_help_town_0"), Some("[右键点击]查看详情"));
    assert!(loc.first("[ps4]str_help_town_0").is_none());
    assert!(loc.first("[xb1]str_help_town_0").is_none());

    // Duplicate IDs preserved as Vec<String>
    assert_eq!(
        loc.all("bark_dup"),
        Some(&["台词一".to_owned(), "台词二".to_owned()][..])
    );

    assert_eq!(
        clean_localization_text("{?hero_names}{colour_start|notable}%s{colour_end}获胜"),
        "%s获胜"
    );
}

#[test]
fn localization_handles_self_closing_entries_and_filters_arena_and_console_tables() -> TestResult {
    // Self-closing `<entry id="a" />` must never swallow the following entry `b`.
    let xml = r#"<?xml version="1.0" encoding="UTF-8"?>
<root>
  <language id="schinese">
    <!-- <entry id="commented_out"><![CDATA[不应读取]]></entry> -->
    <entry id="a" />
    <entry id="b"><![CDATA[正常词条B]]></entry>
    <entry id="c"/>
    <entry id="d"><![CDATA[正常词条D含</entry>伪闭标签测试]]></entry>
    <entry id="e" note="x>y"><![CDATA[属性含右尖括号]]></entry>
  </language>
</root>"#;
    let loc = LocalizationTable::parse_xml_str(xml);
    assert_eq!(loc.first("commented_out"), None);
    assert_eq!(loc.first("a"), None);
    assert_eq!(loc.first("b"), Some("正常词条B"));
    assert_eq!(loc.first("c"), None);
    assert_eq!(loc.first("d"), Some("正常词条D含</entry>伪闭标签测试"));
    assert_eq!(loc.first("e"), Some("属性含右尖括号"));

    // Directory filter must skip arena_base + console/mobile tables (PSN/switch/xb1/iOS/ps4/vita).
    let tmp = unique_temp_dir("loc_filter");
    let loc_dir = tmp.join("localization");
    fs::create_dir_all(&loc_dir)?;
    let wrap = |id: &str, val: &str| {
        format!(
            r#"<root><language id="schinese"><entry id="{id}"><![CDATA[{val}]]></entry></language></root>"#
        )
    };
    fs::write(
        loc_dir.join("heroes.string_table.xml"),
        wrap("hero_class_name_crusader", "十字军"),
    )?;
    for excluded in [
        "arena_base.string_table.xml",
        "PSN.string_table.xml",
        "switch.string_table.xml",
        "xb1.string_table.xml",
        "iOS.string_table.xml",
        "ps4.string_table.xml",
        "vita.string_table.xml",
    ] {
        fs::write(
            loc_dir.join(excluded),
            wrap(&format!("excluded_{excluded}"), "不应加载"),
        )?;
    }

    let loaded = LocalizationTable::load_from_game_dir(&tmp)?;
    assert_eq!(loaded.hero_name("crusader"), Some("十字军"));
    assert_eq!(loaded.len(), 1, "only PC campaign XML should be loaded");
    fs::remove_dir_all(&tmp)?;
    Ok(())
}

#[test]
fn curio_csv_parser_and_trap_warning_enrichment() -> TestResult {
    let csv = concat!(
        ",7,Stack of Books,,Mixed,,,,,,,,,,,,,,\n",
        ",,ID STRING,,RESULT TYPES,WEIGHT,% CHANCE,RESULT 1,R1 WEIGHT,R1 %,RESULT 2,R2 WEIGHT,R2 %,RESULT 3,R3 WEIGHT,R3 %,,STRING,NOTES\n",
        ",,stack_of_books,,Nothing,2,16.67%,N/A,N/A,N/A,N/A,N/A,N/A,N/A,N/A,N/A,,Dull.,\n",
        ",,REGION FOUND,,Loot,2,16.67%,JOURNALONLY,1,<- # Draws,,,<- # Draws,,,<- # Draws,,,\n",
        ",,ALL,,Quirk,4,33.33%,positive,2,66.67%,negative,1,33.33%,,,,,\n",
        ",,FULL CURIO?,,Effect,4,33.33%,Stress 3,2,66.67%,Darkness 3,1,33.33%,,,,,\n",
        ",,Yes,,Purge,,,,,,,,,,,,,,\n",
        ",,TAGS,,Scouting,,,,,,,,,,,,,,\n",
        ",,Knowledge,All,Teleport,,,,,,,,,,,,,,\n",
        ",,,,Disease,,,,,,,,,,,,,,\n",
        ",,,,,,,,,,,,,,,,,,\n",
        ",,Item Interactions,,ITEM,RESULT TYPE,,RESULT 1,R1 WEIGHT,R1 %,RESULT 2,R2 WEIGHT,R2 %,RESULT 3,R3 WEIGHT,R3 %,,STRING,NOTES\n",
        ",,,,torch,Effect,,Stress 5,1,100.00%,,,,,,,stress,\"Burned knowledge, +100 stress!\",\n",
        ",,,,,,,,,,,,,,,,,,\n",
        ",,,,,,,,,,,,,,,,,,\n",
        ",,,,,,,,,,,,,,,,,,\n",
        ",2,Locked Strongbox,,Mixed,,,,,,,,,,,,,,\n",
        ",,ID STRING,,RESULT TYPES,WEIGHT,% CHANCE,RESULT 1,R1 WEIGHT,R1 %,RESULT 2,R2 WEIGHT,R2 %,RESULT 3,R3 WEIGHT,R3 %,CURIO TRACKER ID,STRING,NOTES\n",
        ",,locked_strongbox,,Nothing,,,N/A,N/A,N/A,N/A,N/A,N/A,N/A,N/A,N/A,,,\n",
        ",,REGION FOUND,,Loot,1,50.00%,A,2,<- # Draws,,,<- # Draws,,,<- # Draws,,,\n",
        ",,ALL,,Quirk,,,,,,,,,,,,,,\n",
        ",,FULL CURIO?,,Effect,1,50.00%,Blight 1,1,50.00%,Bleed 1,1,50.00%,,,,,,\n",
        ",,Yes,,Purge,,,,,,,,,,,,,,\n",
        ",,TAGS,,Scouting,,,,,,,,,,,,,,\n",
        ",,Treasure,All,Teleport,,,,,,,,,,,,,,\n",
        ",,CCrave,,Disease,,,,,,,,,,,,,,\n",
        ",,,,,,,,,,,,,,,,,,\n",
        ",,Item Interactions,,ITEM,RESULT TYPE,,RESULT 1,R1 WEIGHT,R1 %,RESULT 2,R2 WEIGHT,R2 %,RESULT 3,R3 WEIGHT,R3 %,CURIO TRACKER ID,STRING,NOTES\n",
        ",,,,skeleton_key,Loot,,A,3,<- # Draws,,,<- # Draws,,,,loot,Unlocked.,\n",
        ",,,,shovel,Loot,,Nothing,1,50.00%,A,2,<- # Draws,,,,nothing,\"Smashed, risky.\",\n",
    );

    let mut curios = parse_curios_csv_str(csv);
    assert_eq!(curios.len(), 2);

    let loc = LocalizationTable::from_map(BTreeMap::from([
        ("str_curio_title_stack_of_books".into(), vec!["书堆".into()]),
        (
            "str_curio_title_locked_strongbox".into(),
            vec!["上锁的保险箱".into()],
        ),
        (
            "str_inventory_title_supplytorch".into(),
            vec!["火把".into()],
        ),
        (
            "str_inventory_title_supplyskeleton_key".into(),
            vec!["万能钥匙".into()],
        ),
        (
            "str_inventory_title_supplyshovel".into(),
            vec!["铁铲".into()],
        ),
    ]));
    let effects = BTreeMap::from([(
        "Stress 5".into(),
        EffectDef {
            name: "Stress 5".into(),
            stress_amount: Some(100.0),
            ..Default::default()
        },
    )]);
    let quirks: BTreeMap<String, QuirkDef> = BTreeMap::new();

    for c in curios.values_mut() {
        enrich_curio(c, &loc, &effects, &quirks);
    }

    let books = curios.get("stack_of_books").ok_or("missing books")?;
    assert_eq!(books.name_zh, "书堆");
    assert_eq!(books.region, "ALL");
    assert!(books.recommended_interactions.is_empty());
    assert!(books
        .warnings
        .iter()
        .any(|w| w.contains("火把") && w.contains("100")));

    let box_curio = curios.get("locked_strongbox").ok_or("missing strongbox")?;
    assert_eq!(box_curio.name_zh, "上锁的保险箱");
    assert_eq!(box_curio.barehand_risk, "high");
    assert_eq!(box_curio.recommended_interactions.len(), 1);
    assert_eq!(
        box_curio.recommended_interactions[0].item_id,
        "skeleton_key"
    );
    assert!(box_curio.recommended_interactions[0]
        .effect_summary
        .contains("任意战利品×3"));
    assert!(box_curio.warnings.iter().any(|w| w.contains("铁铲")));
    assert!(
        books.warnings.iter().all(|w| !w.contains("Stress 5")),
        "warnings must not leak raw English effect IDs"
    );

    // Verify LocalizationRef zero-copy lookup + fallback Chinese curio titles & pure-Chinese summon/buff descriptions
    let loc_ref = LocalizationRef::new(loc.as_map());
    assert_eq!(loc_ref.curio_name("stack_of_books"), Some("书堆"));

    for (cid, expected_zh) in [
        ("crate", "板条箱"),
        ("discarded_pack", "遗弃的包裹"),
        ("incursion_knapsack", "抢来的背包"),
        ("sack", "麻袋"),
        ("sconce", "壁灯/烛台"),
    ] {
        let mut c = CurioDef {
            id: cid.into(),
            display_name: cid.into(),
            ..Default::default()
        };
        enrich_curio(&mut c, &loc, &effects, &quirks);
        assert_eq!(c.name_zh, expected_zh);
    }

    let mut shambler = CurioDef {
        id: "shamblers_altar".into(),
        display_name: "Shambler's Altar".into(),
        item_interactions: vec![CurioItemInteraction {
            item_id: "torch".into(),
            result_type: "Summon".into(),
            results: vec![CurioResultEntry {
                value: "summon_mash_shambler".into(),
                weight_or_draws: 1.0,
            }],
            tracker_id: "summon".into(),
            ..Default::default()
        }],
        ..Default::default()
    };
    enrich_curio(&mut shambler, &loc, &effects, &quirks);
    assert!(shambler
        .warnings
        .iter()
        .any(|w| w.contains("蹒跚者") && !w.contains("summon_mash_shambler")));

    let mut altar = CurioDef {
        id: "altar_of_light".into(),
        display_name: "Altar of Light".into(),
        item_interactions: vec![CurioItemInteraction {
            item_id: "holy_water".into(),
            result_type: "Effect".into(),
            results: vec![CurioResultEntry {
                value: "Curio Damage BuffStrong".into(),
                weight_or_draws: 1.0,
            }],
            tracker_id: "buff".into(),
            ..Default::default()
        }],
        ..Default::default()
    };
    enrich_curio(&mut altar, &loc, &effects, &quirks);
    assert_eq!(altar.recommended_interactions.len(), 1);
    let eff_desc = &altar.recommended_interactions[0].effect_summary;
    assert!(eff_desc.contains("伤害 +30%") && !eff_desc.contains("Curio Damage BuffStrong"));

    // Verify row 10 `CCrave` tag extraction and accurate `heal_gen` effect descriptions
    // (Brackish Tidepool must NOT claim status cure; Holy Fountain MUST include status cure).
    let tidepool_csv = concat!(
        ",9,Pile of Bones,,Mixed,,,,,,,,,,,,,,\n",
        ",,ID STRING,,RESULT TYPES,WEIGHT,% CHANCE,RESULT 1,R1 WEIGHT,R1 %,,,,,,,,,STRING,NOTES\n",
        ",,pile_of_bones,,Nothing,1,100%,N/A,N/A,N/A,,,,,,,,,\n",
        ",,REGION FOUND,,,,,,,,,,,,,,,,\n",
        ",,Warrens,,,,,,,,,,,,,,,,\n",
        ",,FULL CURIO?,,,,,,,,,,,,,,,,\n",
        ",,Yes,,,,,,,,,,,,,,,,\n",
        ",,TAGS,,,,,,,,,,,,,,,,\n",
        ",,Haunted,Unholy,,,,,,,,,,,,,,,\n",
        ",,All,Body,,,,,,,,,,,,,,,\n",
        ",,CCrave,,,,,,,,,,,,,,,,\n",
        ",,Item Interactions,,,,,,,,,,,,,,,,\n",
    );
    let parsed_bones = parse_curios_csv_str(tidepool_csv);
    let bones = parsed_bones.get("pile_of_bones").ok_or("missing bones")?;
    assert!(
        bones.tags.contains(&"CCrave".to_owned()),
        "row 10 CCrave tag must be parsed: {:?}",
        bones.tags
    );

    let heal_effects = BTreeMap::from([
        (
            "HealSelf 3".into(),
            EffectDef {
                name: "HealSelf 3".into(),
                heal: Some(5),
                ..Default::default()
            },
        ),
        (
            "Heal Stress 3".into(),
            EffectDef {
                name: "Heal Stress 3".into(),
                stress_heal: Some(6.0),
                ..Default::default()
            },
        ),
        (
            "HolyFountainEffectsSuper".into(),
            EffectDef {
                name: "HolyFountainEffectsSuper".into(),
                heal: Some(12),
                stress_heal: Some(20.0),
                cure: true,
                ..Default::default()
            },
        ),
    ]);
    let mut tidepool = CurioDef {
        id: "brackish_tidepool".into(),
        display_name: "Brackish Tidepool".into(),
        item_interactions: vec![CurioItemInteraction {
            item_id: "antivenom".into(),
            result_type: "Effect".into(),
            results: vec![
                CurioResultEntry {
                    value: "HealSelf 3".into(),
                    weight_or_draws: 1.0,
                },
                CurioResultEntry {
                    value: "Heal Stress 3".into(),
                    weight_or_draws: 1.0,
                },
            ],
            tracker_id: "heal_gen".into(),
            ..Default::default()
        }],
        ..Default::default()
    };
    enrich_curio(&mut tidepool, &loc, &heal_effects, &quirks);
    let tide_summary = &tidepool.recommended_interactions[0].effect_summary;
    assert!(tide_summary.contains("回血 5") && tide_summary.contains("减压 6"));
    assert!(
        !tide_summary.contains("清除"),
        "Brackish Tidepool must not falsely advertise status cure: {tide_summary}"
    );

    let mut fountain = CurioDef {
        id: "holy_fountain".into(),
        display_name: "Holy Fountain".into(),
        item_interactions: vec![CurioItemInteraction {
            item_id: "holy_water".into(),
            result_type: "Effect".into(),
            results: vec![CurioResultEntry {
                value: "HolyFountainEffectsSuper".into(),
                weight_or_draws: 1.0,
            }],
            tracker_id: "heal_gen".into(),
            ..Default::default()
        }],
        ..Default::default()
    };
    enrich_curio(&mut fountain, &loc, &heal_effects, &quirks);
    let fountain_summary = &fountain.recommended_interactions[0].effect_summary;
    assert!(
        fountain_summary.contains("回血 12")
            && fountain_summary.contains("减压 20")
            && fountain_summary.contains("清除流血/腐蚀"),
        "Holy Fountain summary inaccurate: {fountain_summary}"
    );
    Ok(())
}

#[test]
fn synthetic_snapshot_detects_unknown_fields_and_computes_building_unlocks() -> TestResult {
    let tmp = unique_temp_dir("synthetic_save");
    fs::create_dir_all(&tmp)?;

    fs::write(
        tmp.join("persist.game.json"),
        r#"{
            "version": 2,
            "data": {
                "estatename": "测试庄园",
                "game_mode": "base",
                "inraid": false,
                "dlc": { "0": { "name": "arena_mp" }, "1": { "name": "musketeer" } },
                "mystery_future_flag": true
            }
        }"#,
    )?;
    fs::write(
        tmp.join("persist.campaign_log.json"),
        r#"{ "version": 2, "data": { "total_weeks": 5 } }"#,
    )?;
    fs::write(
        tmp.join("persist.progression.json"),
        r#"{
            "version": 2,
            "data": {
                "total_quests_finished": 2,
                "dungeon": { "crypts": { "xp": 2 } }
            }
        }"#,
    )?;
    fs::write(
        tmp.join("persist.estate.json"),
        r#"{
            "version": 34,
            "data": {
                "wallet": {
                    "0": { "type": "gold", "amount": 5000 },
                    "1": { "type": "shards_mod", "amount": 9 }
                }
            }
        }"#,
    )?;

    let mut gd = GameData::default();
    gd.progression.dungeon_level_threshold_table = vec![0, 2, 6, 10];
    gd.buildings.insert(
        "abbey".into(),
        BuildingDef {
            id: "abbey".into(),
            required_quests_finished: 2,
            required_highest_dungeon_level: 0,
            ..Default::default()
        },
    );
    gd.buildings.insert(
        "blacksmith".into(),
        BuildingDef {
            id: "blacksmith".into(),
            required_quests_finished: 3,
            required_highest_dungeon_level: 0,
            ..Default::default()
        },
    );
    gd.buildings.insert(
        "camping_trainer".into(),
        BuildingDef {
            id: "camping_trainer".into(),
            required_quests_finished: 0,
            required_highest_dungeon_level: 2,
            ..Default::default()
        },
    );
    gd.hash_dict
        .insert(dd_hash(b"arena_first"), "arena_first".into());

    let snap = load_save_snapshot(&tmp, &gd)?;
    assert_eq!(snap.estate_name, "测试庄园");
    assert_eq!(snap.week, 5);
    assert_eq!(snap.enabled_dlcs, vec!["musketeer"]);
    assert_eq!(snap.wallet.gold, 5000);
    assert_eq!(snap.dungeon_levels.get("crypts"), Some(&1));

    let abbey = snap
        .buildings
        .iter()
        .find(|b| b.id == "abbey")
        .ok_or("missing abbey")?;
    let smith = snap
        .buildings
        .iter()
        .find(|b| b.id == "blacksmith")
        .ok_or("missing blacksmith")?;
    let trainer = snap
        .buildings
        .iter()
        .find(|b| b.id == "camping_trainer")
        .ok_or("missing camping_trainer")?;
    assert!(abbey.unlocked);
    assert!(!smith.unlocked);
    assert!(smith.unlock_hint.contains("还差 1 次"));
    assert!(!trainer.unlocked);
    assert!(trainer.unlock_hint.contains("2 级"));

    // Must surface both `mystery_future_flag` and `shards_mod` in unknown_fields!
    assert!(snap
        .unknown_fields
        .iter()
        .any(|u| u.path == "mystery_future_flag"));
    assert!(snap
        .unknown_fields
        .iter()
        .any(|u| u.path == "wallet/shards_mod"));

    // Fingerprint & deterministic seed
    let fp1 = compute_save_fingerprint(&tmp)?;
    let fp2 = compute_save_fingerprint(&tmp)?;
    assert_eq!(fp1, fp2);
    assert_eq!(compute_plan_seed(5, &fp1), compute_plan_seed(5, &fp2));

    fs::write(
        tmp.join("persist.campaign_log.json"),
        r#"{ "version": 2, "data": { "total_weeks": 6 } }"#,
    )?;
    let fp3 = compute_save_fingerprint(&tmp)?;
    assert_ne!(fp1, fp3);

    fs::remove_dir_all(&tmp)?;
    Ok(())
}

#[test]
fn loader_skips_arena_mp_dlc_directory() -> TestResult {
    let tmp = unique_temp_dir("skip_arena");
    fs::create_dir_all(tmp.join("shared"))?;
    fs::write(
        tmp.join("shared").join("rules.json"),
        r#"{"cutoffAlwaysHit": 0.95}"#,
    )?;
    fs::create_dir_all(
        tmp.join("dlc")
            .join("1117860_arena_mp")
            .join("heroes")
            .join("pvp_ghost"),
    )?;
    fs::write(
        tmp.join("dlc")
            .join("1117860_arena_mp")
            .join("heroes")
            .join("pvp_ghost")
            .join("pvp_ghost.info.darkest"),
        "id_index: .index 999\n",
    )?;
    fs::create_dir_all(
        tmp.join("dlc")
            .join("445700_musketeer")
            .join("heroes")
            .join("musketeer"),
    )?;
    fs::write(
        tmp.join("dlc")
            .join("445700_musketeer")
            .join("heroes")
            .join("musketeer")
            .join("musketeer.info.darkest"),
        "id_index: .index 15\n",
    )?;

    let gd = extract_gamedata(&tmp)?;
    assert_eq!(gd.installed_dlcs.len(), 1);
    assert_eq!(gd.installed_dlcs[0].id, "musketeer");
    assert!(gd.heroes.contains_key("musketeer"));
    assert!(!gd.heroes.contains_key("pvp_ghost"));

    // PVP `circus` building must be excluded; fingerprint must react to hero asset changes.
    fs::create_dir_all(
        tmp.join("campaign")
            .join("town")
            .join("buildings")
            .join("circus"),
    )?;
    fs::write(
        tmp.join("campaign")
            .join("town")
            .join("buildings")
            .join("circus")
            .join("circus.building.json"),
        r#"{"requirements": {}, "data": {}}"#,
    )?;
    let gd2 = extract_gamedata(&tmp)?;
    assert!(!gd2.buildings.contains_key("circus"));

    let fp_before = compute_game_dir_fingerprint(&tmp)?;
    fs::write(
        tmp.join("dlc")
            .join("445700_musketeer")
            .join("heroes")
            .join("musketeer")
            .join("musketeer.info.darkest"),
        "id_index: .index 15\ntag: .id \"ranged\"\n",
    )?;
    let fp_after = compute_game_dir_fingerprint(&tmp)?;
    assert_ne!(fp_before, fp_after);

    fs::remove_dir_all(&tmp)?;
    Ok(())
}

#[test]
fn snapshot_heroes_status_skill_levels_exact_hp_dd_quests_and_nomad_discount() -> TestResult {
    let tmp = unique_temp_dir("hero_truth");
    fs::create_dir_all(&tmp)?;

    let smite_hash = dd_hash(b"crusader.smite") as u32;
    fs::write(
        tmp.join("persist.game.json"),
        r#"{"version": 2, "data": {"estatename": "真值测试", "game_mode": "base", "inraid": false}}"#,
    )?;
    fs::write(
        tmp.join("persist.roster.json"),
        r#"{
            "version": 513,
            "data": {
                "heroes": {
                    "1": {
                        "roster.status": 1,
                        "roster.building_name": "",
                        "heroClass": "crusader",
                        "resolveXp": 0,
                        "m_Stress": 10.0,
                        "weapon_rank": 0,
                        "armour_rank": 0,
                        "number_of_successful_darkest_dungeon_quests": 2,
                        "affliction_type_id": "abusive",
                        "virtue_type_id": "",
                        "actor": { "name": "Reynauld", "current_hp": 19.8 },
                        "quirks": {
                            "fragile": { "is_new": false, "is_locked": false },
                            "false_rule_quirk": { "is_new": false, "is_locked": false }
                        },
                        "skills": { "selected_combat_skills": { "smite": 0 } },
                        "trinkets": { "items": { "0": { "id": "mystery_trinket" } } }
                    },
                    "2": {
                        "roster.status": 0,
                        "roster.missing_duration": 0,
                        "roster.building_name": "",
                        "heroClass": "crusader",
                        "actor": { "name": "RecoveredFromAbbey", "current_hp": 22.0 }
                    },
                    "3": {
                        "roster.status": 0,
                        "roster.missing_duration": 1,
                        "roster.building_name": "",
                        "heroClass": "crusader",
                        "actor": { "name": "MissingHero", "current_hp": 22.0 }
                    },
                    "4": {
                        "roster.status": 99,
                        "roster.building_name": "",
                        "heroClass": "crusader",
                        "actor": { "name": "UnknownStatusHero", "current_hp": 22.0 }
                    }
                }
            }
        }"#,
    )?;
    fs::write(
        tmp.join("persist.upgrades.json"),
        format!(
            r#"{{
                "version": 2,
                "data": {{
                    "purchases": {{
                        "0": {{ "instance_number": 1, "tree_id": {smite_hash}, "requirement_code": "0", "is_purchased": true }},
                        "1": {{ "instance_number": 1, "tree_id": {smite_hash}, "requirement_code": "3", "is_purchased": true }}
                    }}
                }}
            }}"#
        ),
    )?;
    fs::write(
        tmp.join("persist.town.json"),
        r#"{
            "version": 2,
            "data": {
                "buildings": {
                    "nomad_wagon": {
                        "store": {
                            "trinket_supply": {
                                "inventory": {
                                    "items": { "0": { "id": "known_ring" } }
                                }
                            }
                        }
                    }
                }
            }
        }"#,
    )?;
    // Discount value is 0.5, but `nomad_wagon_trinket_discount_available` is false -> must NOT discount!
    fs::write(
        tmp.join("persist.town_event.json"),
        r#"{
            "version": 2,
            "data": {
                "nomad_wagon_trinket_discount_available": false,
                "nomad_wagon_trinket_discount": 0.5
            }
        }"#,
    )?;

    let mut gd = GameData::default();
    let mut crusader = HeroClassDef {
        id: "crusader".into(),
        armours: vec![HeroArmourRank {
            rank: 0,
            hp: 22,
            ..Default::default()
        }],
        ..Default::default()
    };
    crusader.combat_skills.insert(
        "smite".into(),
        vec![CombatSkillLevel {
            id: "smite".into(),
            level: 0,
            ..Default::default()
        }],
    );
    gd.heroes.insert("crusader".into(), crusader);
    gd.buffs.insert(
        "hp_minus_10".into(),
        BuffDef {
            id: "hp_minus_10".into(),
            stat_type: "combat_stat_multiply".into(),
            stat_sub_type: "max_hp".into(),
            amount: -0.10,
            rule_type: "always".into(),
            is_false_rule: false,
            ..Default::default()
        },
    );
    gd.buffs.insert(
        "hp_false_rule".into(),
        BuffDef {
            id: "hp_false_rule".into(),
            stat_type: "combat_stat_multiply".into(),
            stat_sub_type: "max_hp".into(),
            amount: 0.50,
            rule_type: "always".into(),
            is_false_rule: true,
            ..Default::default()
        },
    );
    gd.quirks.insert(
        "fragile".into(),
        QuirkDef {
            id: "fragile".into(),
            buffs: vec!["hp_minus_10".into()],
            ..Default::default()
        },
    );
    gd.quirks.insert(
        "false_rule_quirk".into(),
        QuirkDef {
            id: "false_rule_quirk".into(),
            buffs: vec!["hp_false_rule".into()],
            ..Default::default()
        },
    );
    gd.trinkets.insert(
        "known_ring".into(),
        TrinketDef {
            id: "known_ring".into(),
            rarity: "common".into(),
            price: 1000,
            ..Default::default()
        },
    );
    gd.hash_dict
        .insert(dd_hash(b"crusader.smite"), "crusader.smite".into());

    let snap = load_save_snapshot(&tmp, &gd)?;
    let h1 = snap
        .roster
        .iter()
        .find(|h| h.guid == 1)
        .ok_or("missing h1")?;
    assert_eq!(h1.status, "available");
    assert!(h1.is_living());
    assert!((h1.base_max_hp - 22.0).abs() < 1e-4);
    assert!(
        (h1.max_hp - 19.8).abs() < 1e-3,
        "expected exact float max_hp 19.8 (no .round() and ignore is_false_rule), got {}",
        h1.max_hp
    );
    assert_eq!(h1.combat_skill_levels.get("smite"), Some(&3));
    assert_eq!(h1.dd_quests_completed, 2);
    assert_eq!(h1.affliction_type_id.as_deref(), Some("abusive"));
    assert_eq!(h1.virtue_type_id, None);
    assert!(snap
        .unknown_fields
        .iter()
        .any(|u| u.path == "hero[1]/trinkets/mystery_trinket"));

    let h2 = snap
        .roster
        .iter()
        .find(|h| h.guid == 2)
        .ok_or("missing h2")?;
    assert_eq!(h2.status, "available");
    assert!(h2.is_living());
    assert!(!snap
        .unknown_fields
        .iter()
        .any(|u| u.path == "hero[2]/roster.status"));

    let h3 = snap
        .roster
        .iter()
        .find(|h| h.guid == 3)
        .ok_or("missing h3")?;
    assert_eq!(h3.status, "missing");
    assert!(!h3.is_living());

    let h4 = snap
        .roster
        .iter()
        .find(|h| h.guid == 4)
        .ok_or("missing h4")?;
    assert_eq!(h4.status, "unknown_99");
    assert!(snap
        .unknown_fields
        .iter()
        .any(|u| u.path == "hero[4]/roster.status"));

    assert_eq!(snap.nomad_wagon_trinkets.len(), 1);
    assert_eq!(
        snap.nomad_wagon_trinkets[0].price, 1000,
        "inactive discount must not reduce nomad price"
    );

    // Enable discount flag and verify price halves to 500
    fs::write(
        tmp.join("persist.town_event.json"),
        r#"{
            "version": 2,
            "data": {
                "nomad_wagon_trinket_discount_available": true,
                "nomad_wagon_trinket_discount": 0.5
            }
        }"#,
    )?;
    let snap_disc = load_save_snapshot(&tmp, &gd)?;
    assert_eq!(snap_disc.nomad_wagon_trinkets[0].price, 500);

    fs::remove_dir_all(&tmp)?;
    Ok(())
}

#[test]
fn snapshot_resolves_arena_town_events_to_chinese_without_arena_table() -> TestResult {
    let tmp = unique_temp_dir("arena_town_event");
    fs::create_dir_all(&tmp)?;
    fs::write(
        tmp.join("persist.game.json"),
        r#"{"version": 2, "data": {"estatename": "事件测试", "game_mode": "base", "inraid": false}}"#,
    )?;

    let mut gd = GameData::default();
    let first_hash = dd_hash(b"arena_first");
    let win_hash = dd_hash(b"arena_win");
    gd.hash_dict.insert(first_hash, "arena_first".into());
    gd.hash_dict.insert(win_hash, "arena_win".into());

    // Even with empty localization_zh (since arena_base.string_table.xml is excluded),
    // SaveSnapshot.town_event.name_zh must resolve cleanly to Chinese without leaking raw IDs.
    fs::write(
        tmp.join("persist.town_event.json"),
        format!(r#"{{"version": 2, "data": {{"current_result_event_id": {first_hash}}}}}"#),
    )?;
    let snap1 = load_save_snapshot(&tmp, &gd)?;
    let ev1 = snap1.town_event.as_ref().ok_or("missing arena_first")?;
    assert_eq!(ev1.id, "arena_first");
    assert_eq!(ev1.name_zh, "马戏团开张");

    fs::write(
        tmp.join("persist.town_event.json"),
        format!(r#"{{"version": 2, "data": {{"current_result_event_id": {win_hash}}}}}"#),
    )?;
    let snap2 = load_save_snapshot(&tmp, &gd)?;
    let ev2 = snap2.town_event.as_ref().ok_or("missing arena_win")?;
    assert_eq!(ev2.id, "arena_win");
    assert_eq!(ev2.name_zh, "嗜血观众");

    fs::remove_dir_all(&tmp)?;
    Ok(())
}

#[test]
fn promoted_effect_fields_spawn_camping_and_mode_overrides_extract_accurately() -> TestResult {
    let tmp = unique_temp_dir("wave20_extractors");
    fs::create_dir_all(tmp.join("shared"))?;
    fs::write(
        tmp.join("shared").join("rules.json"),
        r#"{"cutoffAlwaysHit": 0.95}"#,
    )?;

    // 1) Effects with bare flags, single/multi summon_monsters, camelCase keys, and all 7 stat_deltas.
    fs::create_dir_all(tmp.join("effects"))?;
    fs::write(
        tmp.join("effects").join("base.effects.darkest"),
        concat!(
            "effect: .name \"Shuffle Single\" .target \"target\" .chance 100% .shuffletarget .summon_monsters \"nebula_D\" .untag 1 .unstun 1 .clear_debuff 1 .clearguarding 1 .dotStress 3 .clearDotStress 1 .set_mode \"beast\" .performer_rank_target 1 .capture 1 .control 2 .kill_enemy_types \"corpse\" .combat_stat_buff 1 .curio_result_type \"negative\" .disease \"any\"\n",
            "effect: .name \"Party Buff\" .target \"performer\" .chance 100% .shuffleparty .summon_monsters \"perfect_D\" \"flawed_D\" .keyStatus \"tagged\" .monsterType \"eldritch\" .damage_low_multiply 0.15 .damage_high_multiply 0.25 .buff_type \"hp_heal_received_percent\" .buff_amount 0.20 .buff_duration_type \"combat_end\" .attack_rating_add 10% .defense_rating_add -10% .speed_rating_add 2 .speed_rating -5 .crit_chance_add 5% .critical_rating -10% .protection_rating_add 15%\n",
        ),
    )?;

    // 2) Monster with spawn_effects.
    let mdir = tmp
        .join("monsters")
        .join("militia")
        .join("skeleton_militia_B");
    fs::create_dir_all(&mdir)?;
    fs::write(
        mdir.join("skeleton_militia_B.info.darkest"),
        "display: .size 1\nspawn: .effects Stealth2\n",
    )?;

    // 3) Camping skill with requirements.
    fs::create_dir_all(tmp.join("raid").join("camping"))?;
    fs::write(
        tmp.join("raid")
            .join("camping")
            .join("default.camping_skills.json"),
        r#"{"skills":[{"id":"sanctuary","cost":3,"use_limit":1,"hero_classes":["vestal"],"effects":[{"selection":"party","type":"health_heal_max_health_percent","amount":0.5,"chance":{"amount":1.0},"requirements":["has_deaths_door_recovery_buffs"]}]}]}"#,
    )?;

    // 4) Base + Radiant + NGP upgrade trees & Radiant stage_coach roster_sizes.
    fs::create_dir_all(tmp.join("upgrades").join("building"))?;
    fs::write(
        tmp.join("upgrades")
            .join("building")
            .join("stage_coach.upgrades.json"),
        r#"{"trees":[{"id":"stage_coach.upgraded_recruits","is_instanced":false,"tags":["building"],"requirements":[{"code":"a","currency_cost":[{"type":"bust","amount":9}]}]}]}"#,
    )?;
    fs::create_dir_all(tmp.join("upgrades").join("heroes"))?;
    fs::write(
        tmp.join("upgrades")
            .join("heroes")
            .join("crusader.upgrades.json"),
        r#"{"trees":[{"id":"crusader.weapon","is_instanced":true,"tags":["weapon"],"requirements":[{"code":"0","currency_cost":[{"type":"gold","amount":750}]},{"code":"1","currency_cost":[{"type":"gold","amount":1750}]}]},{"id":"crusader.smite","is_instanced":true,"tags":["combat_skill"],"requirements":[{"code":"0","currency_cost":[{"type":"gold","amount":1000}]}]}]}"#,
    )?;

    let rad_sc = tmp
        .join("modes")
        .join("radiant")
        .join("campaign")
        .join("town")
        .join("buildings")
        .join("stage_coach");
    fs::create_dir_all(&rad_sc)?;
    fs::write(
        rad_sc.join("stage_coach.building.json"),
        r#"{"data":{"stores":[{"id":"hero_recruit","data":{"roster_size_upgrades":[{"amount":9},{"amount":12},{"amount":16},{"amount":21},{"amount":25},{"amount":30}]}}]}}"#,
    )?;
    fs::create_dir_all(
        tmp.join("modes")
            .join("radiant")
            .join("upgrades")
            .join("building"),
    )?;
    fs::write(
        tmp.join("modes")
            .join("radiant")
            .join("upgrades")
            .join("building")
            .join("stage_coach.upgrades.json"),
        r#"{"trees":[{"id":"stage_coach.upgraded_recruits","is_instanced":false,"tags":["building"],"requirements":[{"code":"a","currency_cost":[{"type":"bust","amount":9}]},{"code":"d","currency_cost":[{"type":"bust","amount":18}]}]}]}"#,
    )?;
    fs::create_dir_all(
        tmp.join("modes")
            .join("radiant")
            .join("upgrades")
            .join("heroes"),
    )?;
    fs::write(
        tmp.join("modes")
            .join("radiant")
            .join("upgrades")
            .join("heroes")
            .join("crusader.upgrades.json"),
        r#"{"trees":[{"id":"crusader.weapon","is_instanced":true,"tags":["weapon"],"requirements":[{"code":"0","currency_cost":[{"type":"gold","amount":750}]},{"code":"1","currency_cost":[{"type":"gold","amount":1500}]}]},{"id":"crusader.smite","is_instanced":true,"tags":["combat_skill"],"requirements":[{"code":"0","currency_cost":[{"type":"gold","amount":1000}]}]}]}"#,
    )?;
    fs::create_dir_all(
        tmp.join("modes")
            .join("new_game_plus")
            .join("upgrades")
            .join("heroes"),
    )?;
    fs::write(
        tmp.join("modes")
            .join("new_game_plus")
            .join("upgrades")
            .join("heroes")
            .join("crusader.upgrades.json"),
        r#"{"trees":[{"id":"crusader.weapon","is_instanced":true,"tags":["weapon"],"requirements":[{"code":"0","currency_cost":[{"type":"gold","amount":750}]},{"code":"1","currency_cost":[{"type":"gold","amount":2000}]}]}]}"#,
    )?;

    let gd = extract_gamedata(&tmp)?;
    let eff1 = gd
        .effects
        .get("Shuffle Single")
        .ok_or("missing Shuffle Single")?;
    assert!(eff1.shuffle_target);
    assert!(!eff1.shuffle_party);
    assert_eq!(eff1.summon_monsters, vec!["nebula_D"]);
    assert!(eff1.untag && eff1.unstun && eff1.clear_debuff && eff1.clear_guarding);
    assert_eq!(eff1.dot_stress, Some(3));
    assert!(eff1.clear_dot_stress);
    assert_eq!(eff1.set_mode.as_deref(), Some("beast"));
    assert!(eff1.performer_rank_target && eff1.capture && eff1.combat_stat_buff);
    assert_eq!(eff1.control, Some(2));
    assert_eq!(eff1.kill_enemy_types.as_deref(), Some("corpse"));
    assert_eq!(eff1.curio_result_type.as_deref(), Some("negative"));
    assert_eq!(eff1.disease.as_deref(), Some("any"));
    assert!(eff1.raw_fields.contains_key("shuffletarget"));

    let eff2 = gd.effects.get("Party Buff").ok_or("missing Party Buff")?;
    assert!(!eff2.shuffle_target);
    assert!(eff2.shuffle_party);
    assert_eq!(eff2.summon_monsters, vec!["perfect_D", "flawed_D"]);
    assert_eq!(eff2.key_status.as_deref(), Some("tagged"));
    assert_eq!(eff2.monster_type.as_deref(), Some("eldritch"));
    assert_eq!(eff2.buff_type.as_deref(), Some("hp_heal_received_percent"));
    assert_eq!(eff2.buff_duration_type.as_deref(), Some("combat_end"));
    assert_eq!(eff2.stat_deltas.len(), 7);
    assert!((eff2.stat_deltas["crit_chance_add"] - 0.05).abs() < 1e-9);
    assert!((eff2.stat_deltas["speed_rating"] - (-5.0)).abs() < 1e-9);

    assert_eq!(
        gd.monsters["skeleton_militia_B"].spawn_effects,
        vec!["Stealth2"]
    );
    assert_eq!(
        gd.camping_skills["sanctuary"].effects[0].requirements,
        vec!["has_deaths_door_recovery_buffs"]
    );

    let rad = gd.mode_overrides.get("radiant").ok_or("missing radiant")?;
    assert_eq!(rad.roster_sizes, vec![9, 12, 16, 21, 25, 30]);
    assert!(rad
        .building_upgrades_patch
        .contains_key("stage_coach.upgraded_recruits"));
    assert_eq!(rad.hero_upgrades_patch.len(), 1);
    assert_eq!(
        rad.hero_upgrades_patch["crusader.weapon"].tiers[1].costs["gold"],
        1500
    );

    let ngp = gd
        .mode_overrides
        .get("new_game_plus")
        .ok_or("missing new_game_plus")?;
    assert_eq!(
        ngp.hero_upgrades_patch["crusader.weapon"].tiers[1].costs["gold"],
        2000
    );

    // curio_advice reads promoted stat_deltas & damage_high_multiply even when raw_fields is empty.
    let mut stripped_eff = eff2.clone();
    stripped_eff.raw_fields.clear();
    let eff_map = BTreeMap::from([("Party Buff".to_owned(), stripped_eff)]);
    let mut curio = CurioDef {
        id: "test_shrine".into(),
        display_name: "Test Shrine".into(),
        item_interactions: vec![CurioItemInteraction {
            item_id: "holy_water".into(),
            result_type: "Effect".into(),
            results: vec![CurioResultEntry {
                value: "Party Buff".into(),
                weight_or_draws: 1.0,
            }],
            tracker_id: "buff".into(),
            ..Default::default()
        }],
        ..Default::default()
    };
    enrich_curio(
        &mut curio,
        &LocalizationTable::default(),
        &eff_map,
        &BTreeMap::new(),
    );
    let summary = &curio.recommended_interactions[0].effect_summary;
    assert!(
        summary.contains("伤害 +25%")
            && summary.contains("精准 +10")
            && summary.contains("暴击 +5%")
    );

    fs::remove_dir_all(&tmp)?;
    Ok(())
}

#[test]
fn snapshot_extracts_hero_activity_id_and_free_upgrade_tags() -> TestResult {
    let tmp = unique_temp_dir("activity_and_free_tags");
    fs::create_dir_all(&tmp)?;
    fs::write(
        tmp.join("persist.game.json"),
        r#"{"version": 2, "data": {"estatename": "活动测试", "game_mode": "base", "inraid": false}}"#,
    )?;
    fs::write(
        tmp.join("persist.roster.json"),
        r#"{
            "version": 513,
            "data": {
                "heroes": {
                    "1": { "roster.status": 2, "roster.building_name": "sanitarium", "heroClass": "crusader", "actor": { "name": "A", "current_hp": 30.0 } },
                    "2": { "roster.status": 2, "roster.building_name": "sanitarium", "heroClass": "vestal", "actor": { "name": "B", "current_hp": 24.0 } },
                    "3": { "roster.status": 1, "roster.building_name": "", "heroClass": "highwayman", "actor": { "name": "C", "current_hp": 23.0 } },
                    "4": { "roster.status": 2, "roster.building_name": "tavern", "heroClass": "jester", "actor": { "name": "D", "current_hp": 19.0 } },
                    "5": { "roster.status": 1, "roster.building_name": "", "heroClass": "leper", "actor": { "name": "E", "current_hp": 35.0 } }
                }
            }
        }"#,
    )?;
    fs::write(
        tmp.join("persist.town.json"),
        r#"{
            "version": 2,
            "data": {
                "buildings": {
                    "sanitarium": {
                        "activities": {
                            "treatment": { "0": { "hero": 1 }, "quirk_treatment": { "0": {} } },
                            "disease_treatment": { "0": { "hero": 2 } }
                        }
                    },
                    "abbey": {
                        "activities": {
                            "meditation": { "0": { "hero": 3 } },
                            "prayer": { "0": { "hero": 0 } }
                        }
                    },
                    "tavern": {
                        "activities": {
                            "brothel": { "1": { "hero": 4 } }
                        }
                    }
                }
            }
        }"#,
    )?;
    fs::write(
        tmp.join("persist.town_event.json"),
        r#"{
            "version": 2,
            "data": {
                "free_upgrade_tags": { "weapon": 1, "armour": 0, "0": { "tag": "building", "amount": 1 } }
            }
        }"#,
    )?;

    let mut gd = GameData::default();
    for cls in ["crusader", "vestal", "highwayman", "jester", "leper"] {
        gd.heroes.insert(
            cls.into(),
            HeroClassDef {
                id: cls.into(),
                ..Default::default()
            },
        );
    }

    let snap = load_save_snapshot(&tmp, &gd)?;
    let by_guid = |g: u32| {
        snap.roster
            .iter()
            .find(|h| h.guid == g)
            .ok_or("missing hero")
    };
    assert_eq!(by_guid(1)?.building_name, "sanitarium");
    assert_eq!(by_guid(1)?.activity_id, "treatment");
    assert_eq!(by_guid(2)?.building_name, "sanitarium");
    assert_eq!(by_guid(2)?.activity_id, "disease_treatment");
    assert_eq!(by_guid(3)?.status, "staffed");
    assert_eq!(by_guid(3)?.building_name, "abbey");
    assert_eq!(by_guid(3)?.activity_id, "meditation");
    assert_eq!(by_guid(4)?.building_name, "tavern");
    assert_eq!(by_guid(4)?.activity_id, "brothel");
    assert_eq!(by_guid(5)?.status, "available");
    assert!(by_guid(5)?.activity_id.is_empty());
    assert_eq!(snap.active_free_upgrade_tags, vec!["building", "weapon"]);

    fs::remove_dir_all(&tmp)?;
    Ok(())
}

#[test]
fn curio_barehand_threshold_040_and_disease_025_boundaries() {
    let loc = LocalizationTable::default();
    let effects = BTreeMap::from([(
        "TrapStress".to_owned(),
        EffectDef {
            name: "TrapStress".into(),
            curio_result_type: Some("negative".into()),
            stress_amount: Some(25.0),
            ..Default::default()
        },
    )]);
    let quirks = BTreeMap::new();

    let eval = |outcomes: Vec<CurioOutcome>| -> CurioDef {
        let mut c = CurioDef {
            id: "test_curio".into(),
            display_name: "Test".into(),
            barehand_outcomes: outcomes,
            ..Default::default()
        };
        enrich_curio(&mut c, &loc, &effects, &quirks);
        c
    };

    // 39% negative, 0% disease -> mixed (below 0.40)
    let c39 = eval(vec![
        CurioOutcome {
            result_type: "Loot".into(),
            weight: 61.0,
            chance: 0.61,
            results: vec![],
        },
        CurioOutcome {
            result_type: "Effect".into(),
            weight: 39.0,
            chance: 0.39,
            results: vec![CurioResultEntry {
                value: "TrapStress".into(),
                weight_or_draws: 1.0,
            }],
        },
    ]);
    assert_eq!(c39.barehand_risk, "mixed");
    assert!(c39.warnings.is_empty());

    // 40% negative -> high (at 0.40 boundary)
    let c40 = eval(vec![
        CurioOutcome {
            result_type: "Loot".into(),
            weight: 60.0,
            chance: 0.60,
            results: vec![],
        },
        CurioOutcome {
            result_type: "Effect".into(),
            weight: 40.0,
            chance: 0.40,
            results: vec![CurioResultEntry {
                value: "TrapStress".into(),
                weight_or_draws: 1.0,
            }],
        },
    ]);
    assert_eq!(c40.barehand_risk, "high");
    assert!(!c40.warnings.is_empty());

    // 43% negative (e.g. beast_carcass / stack_of_books range) -> high
    let c43 = eval(vec![
        CurioOutcome {
            result_type: "Loot".into(),
            weight: 57.0,
            chance: 0.57,
            results: vec![],
        },
        CurioOutcome {
            result_type: "Effect".into(),
            weight: 43.0,
            chance: 0.43,
            results: vec![CurioResultEntry {
                value: "TrapStress".into(),
                weight_or_draws: 1.0,
            }],
        },
    ]);
    assert_eq!(c43.barehand_risk, "high");

    // 24% disease -> mixed (below 0.25)
    let d24 = eval(vec![
        CurioOutcome {
            result_type: "Loot".into(),
            weight: 76.0,
            chance: 0.76,
            results: vec![],
        },
        CurioOutcome {
            result_type: "Disease".into(),
            weight: 24.0,
            chance: 0.24,
            results: vec![],
        },
    ]);
    assert_eq!(d24.barehand_risk, "mixed");

    // 25% disease (like brackish_tidepool) -> high even though total negative < 40%
    let d25 = eval(vec![
        CurioOutcome {
            result_type: "Loot".into(),
            weight: 75.0,
            chance: 0.75,
            results: vec![],
        },
        CurioOutcome {
            result_type: "Disease".into(),
            weight: 25.0,
            chance: 0.25,
            results: vec![],
        },
    ]);
    assert_eq!(d25.barehand_risk, "high");
    assert!(d25
        .warnings
        .iter()
        .any(|w| w.contains("染病") && w.contains("25%")));
}

#[test]
fn calc_export_strips_only_whitelisted_payloads_and_preserves_boolean_false_and_barehand(
) -> TestResult {
    assert_eq!(CALC_LOCALIZATION_PREFIXES.len(), 17);

    let mut gd = GameData {
        schema_version: SCHEMA_VERSION,
        game_fingerprint: "abcdef0123456789abcdef0123456789".into(),
        extracted_at: "2026-12-08T00:00:00Z".into(),
        ..Default::default()
    };

    // 1) Promoted EffectDef + non-empty raw_fields + Option<bool> Some(false) trap.
    let mut raw_fields = BTreeMap::new();
    raw_fields.insert("unused_fx".into(), serde_json::json!("fx_test"));
    let mut stat_deltas = BTreeMap::new();
    stat_deltas.insert("crit_chance_add".into(), 0.05);
    gd.effects.insert(
        "flare_clear".into(),
        EffectDef {
            name: "flare_clear".into(),
            target: "target".into(),
            chance: 1.0,
            stun: Some(false),
            on_hit: Some(false),
            on_miss: Some(false),
            untag: true,
            shuffle_party: true,
            set_mode: Some("beast".into()),
            dot_stress: Some(3),
            clear_dot_stress: true,
            buff_duration_type: Some("combat_end".into()),
            summon_monsters: vec!["skeleton_common_A".into()],
            stat_deltas,
            raw_fields,
            ..Default::default()
        },
    );

    // 2) CombatSkillLevel boolean-false traps: is_crit_valid=false & is_stall_invalidating=Some(false).
    let mut skills = BTreeMap::new();
    skills.insert(
        "flashpowder".into(),
        vec![CombatSkillLevel {
            id: "flashpowder".into(),
            level: 0,
            skill_type: "ranged".into(),
            atk: 0.95,
            is_crit_valid: false,
            is_stall_invalidating: Some(false),
            launch_ranks: vec![1, 2, 3, 4],
            target_spec: "1234".into(),
            effects: vec!["flare_clear".into()],
            ..Default::default()
        }],
    );
    gd.heroes.insert(
        "antiquarian".into(),
        HeroClassDef {
            id: "antiquarian".into(),
            combat_skills: skills,
            ..Default::default()
        },
    );

    // 3) Curio with non-empty barehand_outcomes (must stay 100% intact).
    gd.curios.insert(
        "heirloom_chest".into(),
        CurioDef {
            id: "heirloom_chest".into(),
            display_name: "Heirloom Chest".into(),
            name_zh: "传家宝箱".into(),
            barehand_outcomes: vec![CurioOutcome {
                result_type: "Loot".into(),
                weight: 75.0,
                chance: 0.75,
                results: vec![CurioResultEntry {
                    value: "H".into(),
                    weight_or_draws: 2.0,
                }],
            }],
            ..Default::default()
        },
    );

    // 3b) Non-empty monster table required by calc_gamedata_matches integrity check.
    gd.monsters.insert(
        "skeleton_common_A".into(),
        dd1_model::MonsterVariantDef {
            id: "skeleton_common_A".into(),
            base_class: "skeleton_common".into(),
            size: 1,
            turns_per_round: 1,
            ..Default::default()
        },
    );

    // 4) Hash dictionary (must be cleared) & localization_zh (17-prefix whitelist + first non-empty).
    gd.hash_dict.insert(12345, "crusader.smite".into());
    gd.localization_zh.insert(
        "hero_class_name_crusader".into(),
        vec!["十字军".into(), "冗余".into()],
    );
    gd.localization_zh.insert(
        "town_activity_name_bar".into(),
        vec!["吧台".into()],
    );
    gd.localization_zh.insert(
        "str_quirk_description_kleptomaniac".into(),
        vec!["".into(), "强迫互动任何宝物奇物并私吞战利品".into()],
    );
    gd.localization_zh
        .insert("menu_options_title".into(), vec!["不应保留的菜单项".into()]);
    gd.localization_zh.insert(
        "str_caretaker_goal_kill_necromancer".into(),
        vec!["不应保留".into()],
    );

    let slim = build_calc_gamedata(&gd);
    assert!(slim.hash_dict.is_empty());
    assert!(slim.effects["flare_clear"].raw_fields.is_empty());
    assert!(slim.effects["flare_clear"].untag);
    assert!(slim.effects["flare_clear"].shuffle_party);
    assert_eq!(slim.effects["flare_clear"].on_hit, Some(false));
    assert_eq!(slim.effects["flare_clear"].on_miss, Some(false));
    assert_eq!(slim.effects["flare_clear"].stun, Some(false));
    assert_eq!(slim.curios["heirloom_chest"].barehand_outcomes.len(), 1);
    assert_eq!(
        slim.localization_zh.get("hero_class_name_crusader"),
        Some(&vec!["十字军".to_owned()])
    );
    assert_eq!(
        slim.localization_zh.get("town_activity_name_bar"),
        Some(&vec!["吧台".to_owned()])
    );
    assert_eq!(
        slim.localization_zh
            .get("str_quirk_description_kleptomaniac"),
        Some(&vec!["强迫互动任何宝物奇物并私吞战利品".to_owned()])
    );
    assert!(!slim.localization_zh.contains_key("menu_options_title"));
    assert!(!slim
        .localization_zh
        .contains_key("str_caretaker_goal_kill_necromancer"));

    let tmp = unique_temp_dir("calc_export_unit");
    let out_path = tmp.join("gamedata_calc.json");
    write_calc_gamedata(&gd, &out_path)?;

    let raw_text = fs::read_to_string(&out_path)?;
    assert!(
        !raw_text.contains('\n'),
        "gamedata_calc.json must be compact"
    );
    assert!(raw_text.contains(r#""is_crit_valid":false"#));
    assert!(raw_text.contains(r#""is_stall_invalidating":false"#));
    assert!(raw_text.contains(r#""on_hit":false"#));
    assert!(raw_text.contains(r#""on_miss":false"#));
    assert!(raw_text.contains(r#""stun":false"#));
    assert!(!raw_text.contains(r#""raw_fields""#));

    // Lossless deserialization back to Rust GameData must equal build_calc_gamedata(&gd).
    let reloaded = load_gamedata(&out_path)?;
    assert_eq!(reloaded, slim);

    // Lightweight metadata freshness check.
    assert!(calc_gamedata_matches(
        &out_path,
        SCHEMA_VERSION,
        &gd.game_fingerprint
    ));
    assert!(!calc_gamedata_matches(
        &out_path,
        SCHEMA_VERSION + 1,
        &gd.game_fingerprint
    ));
    assert!(!calc_gamedata_matches(
        &out_path,
        SCHEMA_VERSION,
        "wrong_fp"
    ));
    assert!(!calc_gamedata_matches(&out_path, SCHEMA_VERSION, ""));
    assert!(!calc_gamedata_matches(
        &tmp.join("missing.json"),
        SCHEMA_VERSION,
        &gd.game_fingerprint
    ));

    let corrupt_path = tmp.join("corrupt.json");
    fs::write(
        &corrupt_path,
        r#"{"schema_version":2,"game_fingerprint":"abc"#,
    )?;
    assert!(!calc_gamedata_matches(&corrupt_path, SCHEMA_VERSION, "abc"));

    // Empty shell (missing core tables) or empty core maps must NOT falsely match cache.
    let shell_path = tmp.join("shell.json");
    fs::write(
        &shell_path,
        format!(
            r#"{{"schema_version":{SCHEMA_VERSION},"game_fingerprint":"{}"}}"#,
            gd.game_fingerprint
        ),
    )?;
    assert!(!calc_gamedata_matches(
        &shell_path,
        SCHEMA_VERSION,
        &gd.game_fingerprint
    ));

    let empty_tables_path = tmp.join("empty_tables.json");
    fs::write(
        &empty_tables_path,
        format!(
            r#"{{"schema_version":{SCHEMA_VERSION},"game_fingerprint":"{}","heroes":{{}},"effects":{{}},"monsters":{{}},"curios":{{}}}}"#,
            gd.game_fingerprint
        ),
    )?;
    assert!(!calc_gamedata_matches(
        &empty_tables_path,
        SCHEMA_VERSION,
        &gd.game_fingerprint
    ));

    fs::remove_dir_all(&tmp)?;
    Ok(())
}

#[test]
fn mode_alias_normalization_resolves_stygian_bloodmoon_and_radiant_overrides() -> TestResult {
    let mut gd = GameData {
        schema_version: SCHEMA_VERSION,
        ..Default::default()
    };
    gd.progression.resolve_level_thresholds = vec![0, 2, 8, 16, 26, 38, 52];
    gd.progression.dungeon_level_threshold_table = vec![0, 4, 12, 24];

    // Base tree has 3 tiers (a, b, c); Radiant overrides with 4 tiers (a, b, c, d).
    let make_tree = |codes: &[&str]| UpgradeTreeDef {
        id: "stage_coach.upgraded_recruits".into(),
        is_instanced: false,
        tags: vec![],
        tiers: codes
            .iter()
            .map(|c| UpgradeTierDef {
                code: (*c).into(),
                costs: BTreeMap::new(),
                prerequisites: vec![],
            })
            .collect(),
    };
    gd.building_upgrades.insert(
        "stage_coach.upgraded_recruits".into(),
        make_tree(&["a", "b", "c"]),
    );
    gd.buildings.insert(
        "stage_coach".into(),
        BuildingDef {
            id: "stage_coach".into(),
            ..Default::default()
        },
    );
    gd.hash_dict.insert(
        dd_hash(b"stage_coach.upgraded_recruits"),
        "stage_coach.upgraded_recruits".into(),
    );

    let mut ngp_extra = BTreeMap::new();
    ngp_extra.insert(
        "resolve_level_thresholds".into(),
        serde_json::json!([0, 3, 10, 20]),
    );
    ngp_extra.insert(
        "dungeon_level_threshold_table".into(),
        serde_json::json!([0, 2, 6, 12]),
    );
    gd.mode_overrides.insert(
        "new_game_plus".into(),
        ModeOverrideData {
            mode_id: "new_game_plus".into(),
            extra: ngp_extra,
            ..Default::default()
        },
    );

    let mut rad_trees = BTreeMap::new();
    rad_trees.insert(
        "stage_coach.upgraded_recruits".into(),
        make_tree(&["a", "b", "c", "d"]),
    );
    gd.mode_overrides.insert(
        "radiant".into(),
        ModeOverrideData {
            mode_id: "radiant".into(),
            building_upgrades_patch: rad_trees,
            ..Default::default()
        },
    );

    let write_profile = |dir: &PathBuf, mode: &str| -> TestResult {
        fs::create_dir_all(dir)?;
        fs::write(
            dir.join("persist.game.json"),
            format!(
                r#"{{"version":2,"data":{{"estatename":"模式测试","game_mode":"{mode}","inraid":false}}}}"#
            ),
        )?;
        fs::write(
            dir.join("persist.progression.json"),
            r#"{"version":2,"data":{"total_quests_finished":2,"dungeon":{"crypts":{"xp":3}}}}"#,
        )?;
        fs::write(
            dir.join("persist.upgrades.json"),
            format!(
                r#"{{"version":2,"data":{{"purchases":{{"0":{{"tree_id":{},"requirement_code":"d","instance_number":0,"is_purchased":true}}}}}}}}"#,
                dd_hash(b"stage_coach.upgraded_recruits")
            ),
        )?;
        Ok(())
    };

    // 1) "stygian" and "Bloodmoon" alias to "new_game_plus" (crypts xp=3 -> level 1 vs base level 0).
    for alias in ["stygian", "Bloodmoon", "new_game_plus"] {
        let dir = unique_temp_dir(&format!("mode_{alias}"));
        write_profile(&dir, alias)?;
        let snap = load_save_snapshot(&dir, &gd)?;
        assert_eq!(snap.game_mode, alias);
        assert_eq!(
            snap.dungeon_levels.get("crypts"),
            Some(&1),
            "alias {alias} must resolve new_game_plus dungeon threshold table"
        );
        fs::remove_dir_all(&dir)?;
    }

    // 2) "RADIANT" resolves radiant building_upgrades_patch (tier 'd' -> level 4).
    let rad_dir = unique_temp_dir("mode_radiant");
    write_profile(&rad_dir, "RADIANT")?;
    let rad_snap = load_save_snapshot(&rad_dir, &gd)?;
    let sc = rad_snap
        .buildings
        .iter()
        .find(|b| b.id == "stage_coach")
        .ok_or("missing stage_coach")?;
    assert_eq!(
        sc.upgrades.get("upgraded_recruits"),
        Some(&4),
        "RADIANT must resolve radiant 4th tier 'd'"
    );
    fs::remove_dir_all(&rad_dir)?;

    // 3) "base" uses base thresholds (crypts xp=3 -> level 0, tier 'd' not in base 3-tier tree -> 1).
    let base_dir = unique_temp_dir("mode_base");
    write_profile(&base_dir, "base")?;
    let base_snap = load_save_snapshot(&base_dir, &gd)?;
    assert_eq!(base_snap.dungeon_levels.get("crypts"), Some(&0));
    let base_sc = base_snap
        .buildings
        .iter()
        .find(|b| b.id == "stage_coach")
        .ok_or("missing stage_coach")?;
    assert_eq!(base_sc.upgrades.get("upgraded_recruits"), Some(&1));
    fs::remove_dir_all(&base_dir)?;
    Ok(())
}

fn unique_temp_dir(tag: &str) -> PathBuf {
    let mut dir = std::env::temp_dir();
    dir.push(format!("dd1_gamedata_test_{tag}_{}", std::process::id()));
    let _ = fs::remove_dir_all(&dir);
    dir
}
