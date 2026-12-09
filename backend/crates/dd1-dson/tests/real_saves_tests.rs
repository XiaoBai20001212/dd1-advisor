use dd1_dson::{parse_file, DsonValue, SourceFormat};
use dd1_model::discover_steam_paths;
use std::fs;
use std::path::PathBuf;

type TestResult = Result<(), Box<dyn std::error::Error>>;

/// Locate the first real `profile_0` save folder dynamically (never hardcodes local user paths).
fn find_real_profile_0() -> Option<PathBuf> {
    let discovered = discover_steam_paths();
    discovered
        .profiles
        .into_iter()
        .find(|p| p.slot_name == "profile_0")
        .map(|p| p.path)
}

#[test]
fn real_profile_0_all_15_files_parse_cleanly_readonly() -> TestResult {
    let Some(profile_dir) = find_real_profile_0() else {
        eprintln!("SKIP: no local Darkest Dungeon profile_0 discovered");
        return Ok(());
    };

    let mut json_files: Vec<PathBuf> = fs::read_dir(&profile_dir)?
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.is_file() && p.extension().is_some_and(|ext| ext == "json"))
        .collect();
    json_files.sort();
    assert!(
        json_files.len() >= 15,
        "expected >= 15 save files in profile_0, got {}",
        json_files.len()
    );

    for path in &json_files {
        let doc = parse_file(path)?;
        let opaques = doc.root.collect_opaque_paths();
        assert!(
            opaques.is_empty(),
            "unexpected opaque fields in {}: {opaques:?}",
            path.display()
        );
    }

    // 1. persist.campaign_log.json -> total_weeks >= 3
    let log_doc = parse_file(&profile_dir.join("persist.campaign_log.json"))?;
    let total_weeks = log_doc
        .get("total_weeks")
        .and_then(DsonValue::as_i32)
        .ok_or("missing total_weeks in persist.campaign_log.json")?;
    assert!(
        total_weeks >= 3,
        "expected total_weeks >= 3, got {total_weeks}"
    );

    // 2. persist.estate.json -> wallet entry with type == "gold" has amount > 0
    let estate_doc = parse_file(&profile_dir.join("persist.estate.json"))?;
    let wallet_entries = estate_doc
        .get("wallet")
        .and_then(DsonValue::entries)
        .ok_or("missing wallet in persist.estate.json")?;
    let gold = wallet_entries
        .iter()
        .find(|(_, v)| v.get("type").and_then(DsonValue::as_str) == Some("gold"))
        .and_then(|(_, v)| v.get("amount").and_then(DsonValue::as_i32))
        .ok_or("missing gold currency entry in wallet")?;
    assert!(gold > 0, "expected gold > 0, got {gold}");

    // 3. persist.roster.json -> all 4 heroes' nested raw_data decoded cleanly
    let roster_doc = parse_file(&profile_dir.join("persist.roster.json"))?;
    let heroes_entries = roster_doc
        .get("heroes")
        .and_then(DsonValue::entries)
        .ok_or("missing heroes object in persist.roster.json")?;
    assert!(
        heroes_entries.len() >= 4,
        "expected >= 4 heroes, got {}",
        heroes_entries.len()
    );
    for (guid, hero_node) in heroes_entries {
        let raw_file = hero_node
            .get_path(&["hero_file_data", "raw_data"])
            .and_then(DsonValue::as_file)
            .ok_or_else(|| format!("hero {guid} missing embedded raw_data DSON"))?;
        let hero_class = raw_file
            .get("heroClass")
            .and_then(DsonValue::as_str)
            .ok_or_else(|| format!("hero {guid} missing heroClass"))?;
        assert!(!hero_class.is_empty());
        assert!(
            raw_file
                .get_path(&["actor", "current_hp"])
                .and_then(DsonValue::as_f32)
                .is_some(),
            "hero {guid} missing float actor.current_hp"
        );
        assert!(
            raw_file
                .get("m_Stress")
                .and_then(DsonValue::as_f32)
                .is_some(),
            "hero {guid} missing float m_Stress"
        );
    }

    // 4. persist.quest.json -> quests decoded cleanly
    let quest_doc = parse_file(&profile_dir.join("persist.quest.json"))?;
    let quests = quest_doc
        .get("quests")
        .and_then(DsonValue::entries)
        .ok_or("missing quests object in persist.quest.json")?;
    assert!(!quests.is_empty(), "expected non-empty quests list");
    for (idx, q) in quests {
        assert!(
            q.get("dungeon").and_then(DsonValue::as_str).is_some(),
            "quest {idx} missing dungeon"
        );
        assert!(
            q.get("goal_ids").and_then(DsonValue::as_str_vec).is_some(),
            "quest {idx} missing goal_ids StringVector"
        );
    }

    // 5. persist.upgrades.json -> requirement_code decoded as Char, is_purchased as Bool
    let upgrades_doc = parse_file(&profile_dir.join("persist.upgrades.json"))?;
    let purchases = upgrades_doc
        .get("purchases")
        .and_then(DsonValue::entries)
        .ok_or("missing purchases in persist.upgrades.json")?;
    assert!(!purchases.is_empty());
    let (_, first_purchase) = &purchases[0];
    assert!(
        first_purchase
            .get("requirement_code")
            .and_then(DsonValue::as_char)
            .is_some(),
        "upgrade purchase missing Char requirement_code"
    );
    assert!(
        first_purchase
            .get("is_purchased")
            .and_then(DsonValue::as_bool)
            .is_some(),
        "upgrade purchase missing Bool is_purchased"
    );
    Ok(())
}

#[test]
fn real_ng_plus_map_and_plaintext_starting_save_parse_cleanly() -> TestResult {
    let Some(game_dir) = discover_steam_paths().game_dir else {
        eprintln!("SKIP: no local Darkest Dungeon install discovered");
        return Ok(());
    };

    let ng_map = game_dir
        .join("modes")
        .join("new_game_plus")
        .join("scripts")
        .join("starting_save")
        .join("persist.map.json");
    if ng_map.is_file() {
        let map_doc = parse_file(&ng_map)?;
        assert_eq!(map_doc.format, SourceFormat::BinaryDson);
        let opaques = map_doc.root.collect_opaque_paths();
        assert!(
            opaques.is_empty(),
            "unexpected opaque fields in NG+ persist.map.json: {opaques:?}"
        );
        let bounds = map_doc
            .get_path(&["map", "bounds"])
            .and_then(DsonValue::as_f32_slice)
            .ok_or("missing FloatArray map/bounds in NG+ persist.map.json")?;
        assert_eq!(bounds.len(), 4);

        let static_save = map_doc
            .get_path(&["map", "static_dynamic", "static_save"])
            .and_then(DsonValue::as_file)
            .ok_or("missing embedded static_save in NG+ persist.map.json")?;
        let areas = static_save
            .get("areas")
            .and_then(DsonValue::entries)
            .ok_or("missing areas inside embedded static_save")?;
        assert!(!areas.is_empty());
    }

    let plain_game = game_dir
        .join("scripts")
        .join("starting_save")
        .join("persist.game.json");
    if plain_game.is_file() {
        let pdoc = parse_file(&plain_game)?;
        assert_eq!(pdoc.format, SourceFormat::PlaintextJson);
        assert!(pdoc
            .get_path(&["data", "estatename"])
            .and_then(DsonValue::as_str)
            .is_some());
    }
    Ok(())
}
