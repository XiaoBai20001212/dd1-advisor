use dd1_model::{AppConfig, PlanState, RiskMode, SCHEMA_VERSION};
use serde_json::Value;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::atomic::{AtomicUsize, Ordering};

type TestResult = Result<(), Box<dyn std::error::Error>>;

fn project_root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .join("..")
}

fn unique_temp_dir(tag: &str) -> Result<PathBuf, std::io::Error> {
    static SEQ: AtomicUsize = AtomicUsize::new(0);
    let n = SEQ.fetch_add(1, Ordering::Relaxed);
    let dir = std::env::temp_dir().join(format!("dd1_cli_whatif_{tag}_{}_{n}", std::process::id()));
    let _ = fs::remove_dir_all(&dir);
    fs::create_dir_all(&dir)?;
    Ok(dir)
}

fn write_realistic_week3_save(save_dir: &Path, in_raid: bool) -> std::io::Result<()> {
    fs::create_dir_all(save_dir)?;
    fs::write(
        save_dir.join("persist.game.json"),
        format!(
            r#"{{"version":2,"data":{{"estatename":"试算庄园","game_mode":"base","inraid":{in_raid}}}}}"#
        ),
    )?;
    fs::write(
        save_dir.join("persist.campaign_log.json"),
        r#"{"version":2,"data":{"total_weeks":3,"chapters":{}}}"#,
    )?;
    fs::write(
        save_dir.join("persist.estate.json"),
        r#"{"version":34,"data":{"wallet":{"0":{"type":"gold","amount":11065},"1":{"type":"bust","amount":10},"2":{"type":"portrait","amount":10},"3":{"type":"deed","amount":10},"4":{"type":"crest","amount":24}}}}"#,
    )?;
    fs::write(
        save_dir.join("persist.town.json"),
        r#"{"version":1,"data":{"buildings":{"stage_coach":{"upgrades":{"numrecruits":0,"rostersize":0}},"abbey":{},"tavern":{},"sanitarium":{}}}}"#,
    )?;
    fs::write(
        save_dir.join("persist.roster.json"),
        r#"{
  "version": 1,
  "data": {
    "heroes": {
      "1": { "hero_file_data": { "raw_data": { "heroClass": "crusader", "name": "Reynauld", "resolveXp": 4, "weapon_rank": 0, "armour_rank": 0, "m_Stress": 84.0, "m_Hp": 33.0, "skills": { "selected_combat_skills": ["smite","zealous_accusation","stunning_blow","inspiring_cry"], "unlocked_combat_skills": ["smite","zealous_accusation","stunning_blow","inspiring_cry"] }, "quirks": { "kleptomaniac": { "is_locked": false } } } } },
      "2": { "hero_file_data": { "raw_data": { "heroClass": "highwayman", "name": "Dismas", "resolveXp": 4, "weapon_rank": 0, "armour_rank": 0, "m_Stress": 22.0, "m_Hp": 23.0, "skills": { "selected_combat_skills": ["wicked_slice","pistol_shot","duelist_advance","point_blank_shot"], "unlocked_combat_skills": ["wicked_slice","pistol_shot","duelist_advance","point_blank_shot"] }, "quirks": {} } } },
      "3": { "hero_file_data": { "raw_data": { "heroClass": "vestal", "name": "Junia", "resolveXp": 4, "weapon_rank": 0, "armour_rank": 0, "m_Stress": 18.0, "m_Hp": 24.0, "skills": { "selected_combat_skills": ["judgement","dazzling_light","divine_grace","gods_comfort"], "unlocked_combat_skills": ["judgement","dazzling_light","divine_grace","gods_comfort"] }, "quirks": {} } } },
      "4": { "hero_file_data": { "raw_data": { "heroClass": "plague_doctor", "name": "Paracelsus", "resolveXp": 4, "weapon_rank": 0, "armour_rank": 0, "m_Stress": 25.0, "m_Hp": 22.0, "skills": { "selected_combat_skills": ["noxious_blast","plague_grenade","blinding_gas","battlefield_medicine"], "unlocked_combat_skills": ["noxious_blast","plague_grenade","blinding_gas","battlefield_medicine"] }, "quirks": {} } } },
      "7": { "hero_file_data": { "raw_data": { "heroClass": "vestal", "name": "昆切尔布斯", "resolveXp": 4, "weapon_rank": 0, "armour_rank": 0, "m_Stress": 95.0, "m_Hp": 24.0, "affliction_type_id": "abusive", "skills": { "selected_combat_skills": ["judgement","dazzling_light","divine_grace","gods_comfort"], "unlocked_combat_skills": ["judgement","dazzling_light","divine_grace","gods_comfort"] }, "quirks": {} } } }
    }
  }
}"#,
    )?;
    fs::write(
        save_dir.join("persist.quest.json"),
        r#"{
  "version": 1,
  "data": {
    "quests": {
      "1": { "id": "q_crypts_1", "type": "cleanse", "dungeon": "crypts", "difficulty": 1, "length": 1, "is_plot_quest": false, "completion_reward": { "resolve_xp": 2, "items_definition": { "items": { "0": { "type": "gold", "amount": 4500 }, "1": { "type": "heirloom", "id": "deed", "amount": 4 } } } } },
      "2": { "id": "q_warrens_1", "type": "explore", "dungeon": "warrens", "difficulty": 1, "length": 1, "is_plot_quest": false, "completion_reward": { "resolve_xp": 2, "items_definition": { "items": { "0": { "type": "gold", "amount": 4000 }, "1": { "type": "heirloom", "id": "portrait", "amount": 3 } } } } }
    }
  }
}"#,
    )?;
    Ok(())
}

fn cli_cmd(game_dir: &Path, save_dir: &Path, data_dir: &Path) -> Command {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_dd1-cli"));
    cmd.arg("--game-dir")
        .arg(game_dir)
        .arg("--save-dir")
        .arg(save_dir)
        .arg("--data-dir")
        .arg(data_dir)
        .arg("--calc-dir")
        .arg(project_root().join("calc"));
    cmd
}

/// Prepare a temp data_dir seeded with real `gamedata.json` & `gamedata_calc.json` matching a
/// tiny fake game_dir fingerprint? Better: use real `data/gamedata.json`'s real game_dir if present,
/// or skip gracefully only when real `data/gamedata_calc.json` is absent.
fn real_game_dir_from_config() -> Option<PathBuf> {
    let root = project_root();
    let cfg_path = root.join("data").join("config.json");
    let cfg = dd1_model::read_json_file::<AppConfig>(&cfg_path).ok();
    let discovered = dd1_model::discover_steam_paths_with_overrides(
        cfg.and_then(|c| c.game_dir).as_deref(),
        None,
    );
    discovered.game_dir
}

#[test]
fn whatif_cli_preview_zero_write_all_flags_and_commit_guard_with_real_gamedata() -> TestResult {
    let root = project_root();
    let real_gd = root.join("data").join("gamedata.json");
    let real_gd_calc = root.join("data").join("gamedata_calc.json");
    let Some(game_dir) = real_game_dir_from_config() else {
        return Ok(());
    };
    if !real_gd.is_file() || !real_gd_calc.is_file() {
        return Ok(());
    }

    let tmp = unique_temp_dir("e2e")?;
    let save_dir = tmp.join("save").join("profile_0");
    let data_dir = tmp.join("data");
    fs::create_dir_all(&data_dir)?;
    fs::copy(&real_gd, data_dir.join("gamedata.json"))?;
    fs::copy(&real_gd_calc, data_dir.join("gamedata_calc.json"))?;
    write_realistic_week3_save(&save_dir, false)?;

    // 1) Preview BEFORE any `plan_state.json` exists -> must NOT create `plan_state.json` or `config.json`!
    let out_cold = cli_cmd(&game_dir, &save_dir, &data_dir)
        .args(["whatif", "--embark-as-is"])
        .output()?;
    assert!(
        out_cold.status.success(),
        "cold whatif failed:\nstdout: {}\nstderr: {}",
        String::from_utf8_lossy(&out_cold.stdout),
        String::from_utf8_lossy(&out_cold.stderr)
    );
    let cold_txt = String::from_utf8(out_cold.stdout)?;
    assert!(
        cold_txt.chars().count() <= 450,
        "whatif output exceeded 450 chars ({}):\n{cold_txt}",
        cold_txt.chars().count()
    );
    assert!(cold_txt.contains("试算预览(未写盘)"));
    assert!(cold_txt.contains("首轮压制") && cold_txt.contains("折磨风险") && cold_txt.contains("死门风险") && cold_txt.contains("预计净赚"));
    assert!(cold_txt.contains("支出") && cold_txt.contains("结余") && cold_txt.contains("城镇："));
    assert!(!cold_txt.contains("CVaR") && !cold_txt.contains("/100"));
    assert!(!data_dir.join("profiles").exists(), "preview whatif must not create profiles/ or plan_state.json");
    assert!(!data_dir.join("config.json").exists(), "preview whatif must not create config.json");

    // 2) Lock baseline plan via `dd1-cli plan`, then verify `whatif` preview leaves `plan_state.json` untouched!
    let out_plan = cli_cmd(&game_dir, &save_dir, &data_dir).arg("plan").output()?;
    assert!(out_plan.status.success(), "plan failed: {}", String::from_utf8_lossy(&out_plan.stderr));
    let profile_key = dd1_server::compute_profile_key(Some("profile_0"), Some(&save_dir));
    let plan_path = data_dir.join("profiles").join(&profile_key).join("plan_state.json");
    assert!(plan_path.is_file(), "expected locked plan at {}", plan_path.display());
    let plan_bytes_before = fs::read(&plan_path)?;

    // Exercise ALL CLI flags + `--json`!
    let out_json = cli_cmd(&game_dir, &save_dir, &data_dir)
        .args([
            "whatif",
            "--quest", "1",
            "--pin", "2",
            "--ban", "7",
            "--keep", "1",
            "--torch", "dim",
            "--reserve", "0",
            "--ban-action", "stress_relief:7",
            "--exchange", "crest:deed:1",
            "--risk", "bold",
            "--json",
        ])
        .output()?;
    assert!(
        out_json.status.success(),
        "all-flags whatif --json failed:\nstdout: {}\nstderr: {}",
        String::from_utf8_lossy(&out_json.stdout),
        String::from_utf8_lossy(&out_json.stderr)
    );
    let parsed: Value = serde_json::from_slice(&out_json.stdout)?;
    assert_eq!(parsed["schema_version"], SCHEMA_VERSION);
    assert_eq!(parsed["risk_mode"], "bold");
    assert_eq!(parsed["constraints"]["pin_quest_index"], 1);
    assert_eq!(parsed["constraints"]["pin_heroes"], serde_json::json!([2]));
    assert_eq!(parsed["constraints"]["ban_heroes"], serde_json::json!([7]));
    assert_eq!(parsed["constraints"]["keep_heroes"], serde_json::json!([1]));
    assert_eq!(parsed["constraints"]["torch_strategy"], "dim");
    assert_eq!(parsed["constraints"]["gold_reserve_floor"], 0);
    assert_eq!(parsed["constraints"]["ban_actions"], serde_json::json!(["stress_relief:7"]));
    assert_eq!(parsed["constraints"]["hypothetical_exchanges"][0]["from_type"], "crest");
    assert_eq!(parsed["constraints"]["hypothetical_exchanges"][0]["to_type"], "deed");
    assert_eq!(parsed["constraints"]["hypothetical_exchanges"][0]["count"], 1);
    assert_eq!(parsed["delta"]["zero_reserve_warning_zh"], "出发前现金将花光，撤退无补给垫底");
    assert_eq!(fs::read(&plan_path)?, plan_bytes_before, "whatif preview must perform 0 writes to plan_state.json");

    // 3) Static conflict & malformed `--exchange` fail cleanly with Chinese error & 0 writes.
    let bad_conflict = cli_cmd(&game_dir, &save_dir, &data_dir)
        .args(["whatif", "--pin", "1", "--ban", "1"])
        .output()?;
    assert!(!bad_conflict.status.success());
    assert!(String::from_utf8_lossy(&bad_conflict.stderr).contains("不能同时锁定出征和排除出征"));

    let bad_exchange = cli_cmd(&game_dir, &save_dir, &data_dir)
        .args(["whatif", "--exchange", "crest:deed"])
        .output()?;
    assert!(!bad_exchange.status.success());
    assert!(String::from_utf8_lossy(&bad_exchange.stderr).contains("--exchange"));

    let bad_action_conflict = cli_cmd(&game_dir, &save_dir, &data_dir)
        .args(["whatif", "--pin-action", "stress_relief:7", "--ban-action", "stress_relief:7"])
        .output()?;
    assert!(!bad_action_conflict.status.success());
    assert!(String::from_utf8_lossy(&bad_action_conflict.stderr).contains("不能同时强制执行和禁止执行"));

    // 3b) R1-01: Oneshot dynamic conflicts (`--quest 999` & nonexistent `--pin-action`) must return
    // clean Chinese errors without Python `Traceback`, INFO log prefix, or local filesystem paths.
    let bad_quest = cli_cmd(&game_dir, &save_dir, &data_dir)
        .args(["whatif", "--quest", "999"])
        .output()?;
    assert!(!bad_quest.status.success());
    let bad_quest_err = String::from_utf8_lossy(&bad_quest.stderr);
    assert!(bad_quest_err.contains("999"), "expected quest #999 reason, got:\n{bad_quest_err}");
    for leaked in ["Traceback", "__main__.py", "[dd1_calc]", "File \""] {
        assert!(!bad_quest_err.contains(leaked), "leaked `{leaked}` in:\n{bad_quest_err}");
    }
    assert!(
        !bad_quest_err.to_ascii_lowercase().contains("dd1-advisor"),
        "leaked local repo path in:\n{bad_quest_err}"
    );

    let bad_pin_action = cli_cmd(&game_dir, &save_dir, &data_dir)
        .args(["whatif", "--pin-action", "building_upgrade:nonexistent.tree:a"])
        .output()?;
    assert!(!bad_pin_action.status.success());
    let bad_pin_err = String::from_utf8_lossy(&bad_pin_action.stderr);
    assert!(
        bad_pin_err.contains("building_upgrade:nonexistent.tree:a") && bad_pin_err.contains("不可执行"),
        "expected clean Chinese conflict reason, got:\n{bad_pin_err}"
    );
    for leaked in ["Traceback", "__main__.py", "[dd1_calc]", "File \""] {
        assert!(!bad_pin_err.contains(leaked), "leaked `{leaked}` in:\n{bad_pin_err}");
    }
    assert!(
        !bad_pin_err.to_ascii_lowercase().contains("dd1-advisor"),
        "leaked local repo path in:\n{bad_pin_err}"
    );

    // 4) `--commit` while `in_raid == true` MUST reject cleanly and preserve `plan_state.json`!
    write_realistic_week3_save(&save_dir, true)?;
    let out_raid = cli_cmd(&game_dir, &save_dir, &data_dir)
        .args(["whatif", "--embark-as-is", "--commit"])
        .output()?;
    assert!(!out_raid.status.success(), "--commit during in_raid must fail");
    assert!(String::from_utf8_lossy(&out_raid.stderr).contains("地牢"));
    assert_eq!(fs::read(&plan_path)?, plan_bytes_before);

    // 5) `--commit` in town overwrites `plan_state.json` (with active_constraints & risk_mode) and `config.json`.
    write_realistic_week3_save(&save_dir, false)?;
    let out_commit = cli_cmd(&game_dir, &save_dir, &data_dir)
        .args(["whatif", "--embark-as-is", "--risk", "steady", "--commit"])
        .output()?;
    assert!(
        out_commit.status.success(),
        "--commit in town failed:\nstdout: {}\nstderr: {}",
        String::from_utf8_lossy(&out_commit.stdout),
        String::from_utf8_lossy(&out_commit.stderr)
    );
    let commit_txt = String::from_utf8(out_commit.stdout)?;
    assert!(commit_txt.chars().count() <= 450, "commit output > 450 chars:\n{commit_txt}");
    assert!(commit_txt.contains("已锁定第3周计划[保守]"), "got:\n{commit_txt}");

    let saved_state: PlanState = dd1_model::read_json_file(&plan_path)?;
    assert_eq!(saved_state.risk_mode, RiskMode::Steady);
    assert_eq!(saved_state.active_constraints.as_ref().map(|c| c.skip_town_spending), Some(true));
    let saved_cfg = dd1_server::load_app_config(&data_dir)?;
    assert_eq!(saved_cfg.risk_preference, RiskMode::Steady);

    fs::remove_dir_all(&tmp)?;
    Ok(())
}
