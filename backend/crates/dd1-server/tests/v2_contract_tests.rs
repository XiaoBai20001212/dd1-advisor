use anyhow::Result;
use axum::body::Body;
use axum::http::{header, Method, Request, StatusCode};
use dd1_gamedata::calc_gamedata_matches;
use dd1_model::{
    BudgetSummary, BuffDef, BuildingSnapshot, CalcRequest, CalcResponse, ChecklistItem,
    ChecklistMatcher, GameData, HamletAdvice, HeroManagementAdvice, HeroQuirk, HeroSnapshot,
    HorizonWarning, NomadTrinketAdvice, PartyMemberPlan, PlanState, ProvisionPlanSet,
    QuestRecommendation, QuirkDef, QuirkHighlight, RiskMode, RoutePhysicsMetrics, SaveSnapshot,
    TownEventRef, UnknownFieldNote, Wallet, WarningItem, SCHEMA_VERSION,
};
use dd1_server::{
    build_router, ensure_gamedata, format_hero_quirks, gamedata_calc_sibling, load_app_config,
    load_history, load_plan_state, pick_fallback_quirks, render_brief, render_inspect,
    sync_plan_state, AdvisorBundle, AdvisorRuntime, AppState, PlanCalculator, PlanSyncParams,
    PlanSyncReason, ResolvedConfig, RuntimeOverrides, BRIEF_MAX_CHARS,
};
use http_body_util::BodyExt;
use serde_json::Value;
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use tower::ServiceExt;

type TestResult = Result<(), Box<dyn std::error::Error>>;

struct RecordingCalculator {
    last_gamedata_path: Mutex<Option<String>>,
}

impl RecordingCalculator {
    fn new() -> Self {
        Self {
            last_gamedata_path: Mutex::new(None),
        }
    }
}

impl PlanCalculator for RecordingCalculator {
    fn calculate(&self, req: &CalcRequest) -> Result<CalcResponse> {
        if let Ok(mut guard) = self.last_gamedata_path.lock() {
            *guard = Some(req.gamedata_path.clone());
        }
        Ok(CalcResponse {
            schema_version: SCHEMA_VERSION,
            week: req.snapshot.week,
            plan_id: format!("w{}-v2-migrated", req.snapshot.week),
            generated_at: "2026-12-08T22:30:00+08:00".into(),
            budget_summary: BudgetSummary::default(),
            checklist: Vec::new(),
            quest_recommendations: Vec::new(),
            hamlet_advice: HamletAdvice::default(),
            hero_quirk_highlights: BTreeMap::new(),
            warnings: Vec::new(),
        })
    }
}

fn unique_temp_dir(tag: &str) -> PathBuf {
    let mut dir = std::env::temp_dir();
    dir.push(format!("dd1_v2_{tag}_{}", std::process::id()));
    let _ = fs::remove_dir_all(&dir);
    dir
}

fn create_minimal_game_dir(root: &Path) -> std::io::Result<()> {
    fs::create_dir_all(root.join("shared"))?;
    fs::write(
        root.join("shared").join("rules.json"),
        r#"{"cutoffAlwaysHit": 0.95, "initiative_base": 8}"#,
    )?;
    fs::create_dir_all(root.join("heroes").join("crusader"))?;
    fs::write(
        root.join("heroes")
            .join("crusader")
            .join("crusader.info.darkest"),
        "id_index: .index 0\n",
    )?;
    fs::create_dir_all(root.join("effects"))?;
    fs::write(
        root.join("effects").join("base.effects.darkest"),
        "effect: .name \"dummy_eff\" .target \"performer\" .chance 100%\n",
    )?;
    fs::create_dir_all(root.join("monsters").join("skeleton").join("skeleton_A"))?;
    fs::write(
        root.join("monsters")
            .join("skeleton")
            .join("skeleton_A")
            .join("skeleton_A.info.darkest"),
        "display: .size 1\n",
    )?;
    fs::create_dir_all(root.join("curios"))?;
    fs::write(
        root.join("curios").join("curio_type_library.csv"),
        ",1,Heirloom Chest\n,,\n,,heirloom_chest\n",
    )
}

fn create_minimal_save_dir(save_dir: &Path) -> std::io::Result<()> {
    fs::create_dir_all(save_dir)?;
    fs::write(
        save_dir.join("persist.game.json"),
        r#"{"version":2,"data":{"estatename":"契约测试","game_mode":"base","inraid":false}}"#,
    )?;
    fs::write(
        save_dir.join("persist.campaign_log.json"),
        r#"{"version":2,"data":{"total_weeks":3}}"#,
    )?;
    fs::write(
        save_dir.join("persist.estate.json"),
        r#"{"version":34,"data":{"wallet":{"0":{"type":"gold","amount":9000}}}}"#,
    )?;
    fs::write(
        save_dir.join("persist.roster.json"),
        r#"{"version":1,"data":{"heroes":{}}}"#,
    )?;
    Ok(())
}

#[test]
fn v1_plan_state_returns_none_and_auto_migrates_to_v2() -> TestResult {
    let tmp = unique_temp_dir("v1_plan_mig");
    let plan_path = tmp.join("profiles").join("p0").join("plan_state.json");
    let calc_gd_path = tmp.join("gamedata_calc.json");
    if let Some(parent) = plan_path.parent() {
        fs::create_dir_all(parent)?;
    }

    // 1. Authentic legacy v1 plan_state.json with old string warnings, buildings_gold, tag & total_score.
    let v1_raw = r#"{
  "schema_version": 1,
  "week": 3,
  "risk_mode": "balanced",
  "locked_at": "2026-12-07T17:30:00+08:00",
  "last_synced_at": "2026-12-07T17:30:00+08:00",
  "save_fingerprint": "old_fp",
  "profile_key": "p0",
  "game_fingerprint": "gd_v1",
  "planned_in_raid": false,
  "plan": {
    "schema_version": 1,
    "week": 3,
    "plan_id": "w3-legacy",
    "generated_at": "2026-12-07T17:30:00+08:00",
    "budget_summary": {
      "starting_gold": 11065,
      "planned_spend": 2000,
      "remaining_gold": 9065,
      "breakdown": { "buildings_gold": 0, "skills_gear": 0, "sanitarium_stress": 1000, "provisions": 1000 }
    },
    "checklist": [],
    "quest_recommendations": [{
      "rank": 1, "tag": "steady", "quest_index": 1, "quest_id": "q1",
      "dungeon": "crypts", "dungeon_name_zh": "遗迹", "difficulty": 1, "length": 1,
      "quest_type": "cleanse", "total_score": 82.0, "risk_level": "low", "summary": "旧版路线",
      "score_breakdown": [], "party": [],
      "provisions": {
        "free_from_heroes": [], "steady_plan": {"total_cost": 1000, "items": []},
        "budget_plan": {"total_cost": 700, "items": []},
        "curio_cheatsheet": {"must_use_item": [], "safe_barehand": [], "avoid": []}
      },
      "boss_checks": [], "unquantified_notes": []
    }],
    "hamlet_advice": {
      "recruits": [], "hero_management": [], "building_priorities": [],
      "horizon_warnings": [], "endgame_roster_tracker": { "target_lv6_count": 16, "current_lv5_plus": 0, "role_gaps": [] },
      "past_trend_summary": ""
    },
    "warnings": ["旧版字符串告警"]
  },
  "manual_overrides": {}
}"#;
    fs::write(&plan_path, v1_raw)?;
    assert!(
        load_plan_state(&plan_path).is_none(),
        "v1 plan_state.json must return None without panicking"
    );

    // 2. Also verify a schema_version=1 file that parses structurally still returns None.
    let v1_empty_warns = r#"{
  "schema_version": 1,
  "week": 3,
  "risk_mode": "balanced",
  "locked_at": "2026-12-07T17:30:00+08:00",
  "last_synced_at": "2026-12-07T17:30:00+08:00",
  "save_fingerprint": "old_fp",
  "profile_key": "p0",
  "game_fingerprint": "gd_v2",
  "planned_in_raid": false,
  "plan": {
    "schema_version": 1,
    "week": 3,
    "plan_id": "w3-legacy-empty",
    "generated_at": "2026-12-07T17:30:00+08:00",
    "budget_summary": {
      "starting_gold": 9000, "planned_spend": 0, "remaining_gold": 9000, "breakdown": {}
    },
    "checklist": [],
    "quest_recommendations": [],
    "hamlet_advice": { "endgame_roster_tracker": { "target_lv6_count": 16, "current_lv5_plus": 0 } },
    "warnings": []
  },
  "manual_overrides": {}
}"#;
    fs::write(&plan_path, v1_empty_warns)?;
    assert!(load_plan_state(&plan_path).is_none());

    // 3. Running sync_plan_state triggers recalculation and atomically overwrites with schema_version=2.
    let calc = RecordingCalculator::new();
    let snap = SaveSnapshot {
        estate_name: "迁移庄园".into(),
        game_mode: "base".into(),
        week: 3,
        ..Default::default()
    };
    let out = sync_plan_state(
        &PlanSyncParams {
            plan_state_path: &plan_path,
            gamedata_path: &calc_gd_path,
            profile_key: "p0",
            game_fingerprint: "gd_v2",
            snapshot: &snap,
            save_fingerprint: "save_fp_v2",
            history: &[],
            default_risk_mode: RiskMode::Balanced,
            requested_risk_mode: None,
            force_replan: false,
        },
        &calc,
    )?;
    assert!(out.recalculated);
    assert_eq!(out.reason, PlanSyncReason::Initial);
    assert_eq!(out.state.schema_version, SCHEMA_VERSION);

    let reloaded = load_plan_state(&plan_path).ok_or("migrated v2 plan_state must load cleanly")?;
    assert_eq!(reloaded.schema_version, SCHEMA_VERSION);
    assert_eq!(reloaded.plan.plan_id, "w3-v2-migrated");

    fs::remove_dir_all(&tmp)?;
    Ok(())
}

#[test]
fn v1_config_and_history_deserialize_losslessly() -> TestResult {
    let tmp = unique_temp_dir("v1_disk_compat");
    let data_dir = tmp.join("data");
    let hist_dir = data_dir.join("profiles").join("p0").join("history");
    fs::create_dir_all(&hist_dir)?;

    // Exact Wave-1 config.json payload on disk.
    fs::write(
        data_dir.join("config.json"),
        r#"{
  "game_dir": null,
  "save_dir": null,
  "profile_slot": null,
  "port": 18420,
  "risk_preference": "balanced"
}"#,
    )?;
    let cfg = load_app_config(&data_dir)?;
    assert_eq!(cfg.port, 18420);
    assert_eq!(cfg.risk_preference, RiskMode::Balanced);
    assert!(cfg.game_dir.is_none());

    // Exact Wave-1 history/week_003.json payload on disk.
    fs::write(
        hist_dir.join("week_003.json"),
        r#"{
  "week": 3,
  "gold": 11065,
  "heirlooms": {
    "bust": 10,
    "crest": 24,
    "deed": 10,
    "portrait": 10
  },
  "roster_count": 4,
  "avg_stress": 77.8,
  "deaths": 0
}"#,
    )?;
    let hist = load_history(&hist_dir)?;
    assert_eq!(hist.len(), 1);
    assert_eq!(hist[0].week, 3);
    assert_eq!(hist[0].gold, 11065);
    assert_eq!(hist[0].heirlooms.get("crest"), Some(&24));
    assert_eq!(hist[0].roster_count, 4);
    assert!((hist[0].avg_stress - 77.8).abs() < 0.01);
    assert_eq!(hist[0].deaths, 0);

    fs::remove_dir_all(&tmp)?;
    Ok(())
}

#[tokio::test]
async fn get_api_labels_returns_all_14_rarities_8_resistances_official_zh_and_etag_304(
) -> TestResult {
    let real_gd_path = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../data/gamedata.json");
    let gd = if real_gd_path.is_file() {
        dd1_gamedata::load_gamedata(&real_gd_path)?
    } else {
        GameData {
            schema_version: SCHEMA_VERSION,
            game_fingerprint: "synthetic_fp_v2".into(),
            ..Default::default()
        }
    };
    let expected_fp = gd.game_fingerprint.clone();

    let cfg = ResolvedConfig::resolve(&RuntimeOverrides::default())?;
    let bundle = AdvisorBundle {
        config: cfg.clone(),
        gamedata: Arc::new(gd),
        snapshot: SaveSnapshot {
            estate_name: "词典测试".into(),
            game_mode: "base".into(),
            week: 3,
            ..Default::default()
        },
        save_fingerprint: "fp_labels".into(),
        plan_state: PlanState {
            schema_version: SCHEMA_VERSION,
            week: 3,
            risk_mode: RiskMode::Balanced,
            locked_at: "2026-12-08T22:30:00+08:00".into(),
            last_synced_at: "2026-12-08T22:30:00+08:00".into(),
            save_fingerprint: "fp_labels".into(),
            profile_key: cfg.profile_key.clone(),
            game_fingerprint: expected_fp.clone(),
            planned_in_raid: false,
            active_constraints: None,
            plan_stale_reason: None,
            plan: CalcResponse {
                schema_version: SCHEMA_VERSION,
                week: 3,
                plan_id: "w3-labels".into(),
                generated_at: "2026-12-08T22:30:00+08:00".into(),
                budget_summary: BudgetSummary::default(),
                checklist: Vec::new(),
                quest_recommendations: Vec::new(),
                hamlet_advice: HamletAdvice::default(),
                hero_quirk_highlights: BTreeMap::new(),
                warnings: Vec::new(),
            },
            manual_overrides: BTreeMap::new(),
        },
        plan_state_stamp: None,
        history: Vec::new(),
        last_sync_recalculated: false,
        last_sync_reason: "cache_hit".into(),
    };

    let runtime = Arc::new(AdvisorRuntime::with_calculator(
        cfg,
        Arc::new(RecordingCalculator::new()),
    ));
    let router = build_router(AppState::from_bundle(runtime, bundle));

    let resp = router
        .clone()
        .oneshot(
            Request::builder()
                .method(Method::GET)
                .uri("/api/labels")
                .body(Body::empty())?,
        )
        .await?;
    assert_eq!(resp.status(), StatusCode::OK);
    let cache_ctrl = resp
        .headers()
        .get(header::CACHE_CONTROL)
        .and_then(|v| v.to_str().ok())
        .unwrap_or("");
    assert!(
        cache_ctrl.contains("no-cache"),
        "got Cache-Control: {cache_ctrl}"
    );
    let etag = resp
        .headers()
        .get(header::ETAG)
        .and_then(|v| v.to_str().ok())
        .map(str::to_owned)
        .ok_or("missing ETag header")?;
    assert_eq!(etag, format!("\"v{SCHEMA_VERSION}-{expected_fp}\""));

    let bytes = resp.into_body().collect().await?.to_bytes();
    let body: Value = serde_json::from_slice(&bytes)?;
    assert_eq!(body["game_fingerprint"], expected_fp);

    // Official building / dungeon / heirloom names.
    assert_eq!(body["buildings"]["abbey"], "教堂");
    assert_eq!(body["buildings"]["nomad_wagon"], "游牧民货车");
    assert_eq!(body["buildings"]["camping_trainer"], "生存大师");
    assert_eq!(body["dungeons"]["warrens"], "兽窟");
    assert_eq!(body["heirlooms"]["bust"], "雕像");
    assert_eq!(body["heirlooms"]["portrait"], "画像");
    assert_eq!(body["heirlooms"]["deed"], "地契");
    assert_eq!(body["heirlooms"]["crest"], "纹章");
    assert_eq!(body["heirloom_short"]["bust"], "雕");
    assert_eq!(body["heirloom_short"]["portrait"], "画");
    assert_eq!(body["heirloom_short"]["deed"], "契");
    assert_eq!(body["heirloom_short"]["crest"], "纹");

    // All 14 trinket rarities present & localized.
    let rarities = body["trinket_rarities"]
        .as_object()
        .ok_or("trinket_rarities must be object")?;
    assert!(
        rarities.len() >= 14,
        "expected >= 14 rarities, got {}",
        rarities.len()
    );
    for (id, expected) in [
        ("darkest_dungeon", "极暗地牢"),
        ("ancestral", "先祖"),
        ("ancestral_shambler", "先祖"),
        ("trophy", "猎获"),
        ("crow", "尖叫魔"),
        ("very_rare", "非常稀有"),
        ("collector", "非常稀有（收集者）"),
        ("courtier", "非常稀有（侍从）"),
        ("madman", "非常稀有（疯子）"),
        ("rare", "稀有"),
        ("uncommon", "优良"),
        ("common", "普通"),
        ("very_common", "普通"),
        ("kickstarter", "Kickstarter赞助者"),
    ] {
        assert_eq!(
            rarities.get(id).and_then(Value::as_str),
            Some(expected),
            "rarity {id}"
        );
    }

    // All 8 resistances present & localized.
    let resistances = body["resistances"]
        .as_object()
        .ok_or("resistances must be object")?;
    assert!(resistances.len() >= 8);
    for (id, expected) in [
        ("bleed", "流血"),
        ("poison", "腐蚀"),
        ("stun", "眩晕"),
        ("debuff", "减益"),
        ("move", "位移"),
        ("disease", "疾病"),
        ("death_blow", "致死"),
        ("trap", "陷阱"),
    ] {
        assert_eq!(
            resistances.get(id).and_then(Value::as_str),
            Some(expected),
            "res {id}"
        );
    }

    // Annotated discount upgrade trees.
    assert_eq!(body["upgrade_trees"]["blacksmith.cost"], "煅炉（锻造折扣）");
    assert_eq!(body["upgrade_trees"]["guild.cost"], "训练技法（技能折扣）");
    assert_eq!(
        body["upgrade_trees"]["sanitarium.cost"],
        "医学藏书（特质折扣）"
    );
    assert_eq!(
        body["upgrade_trees"]["sanitarium.disease_quirk_cost"],
        "医疗设备（治病折扣）"
    );
    assert_eq!(
        body["upgrade_trees"]["nomad_wagon.cost"],
        "贸易网络（饰品折扣）"
    );
    assert_eq!(
        body["upgrade_trees"]["camping_trainer.cost"],
        "篝火（扎营折扣）"
    );

    // Conditional requests: strong ETag, weak ETag, comma-separated list, and `*` all return 304;
    // mismatched ETag returns fresh 200.
    let weak_etag = format!("W/{etag}");
    let multi_etag = format!("\"v1-old\", {weak_etag}");
    for inm in [etag.as_str(), weak_etag.as_str(), multi_etag.as_str(), "*"] {
        let resp_304 = router
            .clone()
            .oneshot(
                Request::builder()
                    .method(Method::GET)
                    .uri("/api/labels")
                    .header(header::IF_NONE_MATCH, inm)
                    .body(Body::empty())?,
            )
            .await?;
        assert_eq!(
            resp_304.status(),
            StatusCode::NOT_MODIFIED,
            "expected 304 for If-None-Match: {inm}"
        );
    }
    let resp_miss = router
        .oneshot(
            Request::builder()
                .method(Method::GET)
                .uri("/api/labels")
                .header(header::IF_NONE_MATCH, "\"v2-different\"")
                .body(Body::empty())?,
        )
        .await?;
    assert_eq!(resp_miss.status(), StatusCode::OK);
    Ok(())
}

#[test]
fn brief_quirks_prefers_highlights_and_falls_back_deterministically() {
    let mut gd = GameData::default();
    gd.buffs.insert(
        "b_real_1".into(),
        BuffDef {
            id: "b_real_1".into(),
            is_false_rule: false,
            ..Default::default()
        },
    );
    gd.buffs.insert(
        "b_real_2".into(),
        BuffDef {
            id: "b_real_2".into(),
            is_false_rule: false,
            ..Default::default()
        },
    );
    gd.buffs.insert(
        "b_false".into(),
        BuffDef {
            id: "b_false".into(),
            is_false_rule: true,
            ..Default::default()
        },
    );

    gd.quirks.insert(
        "z_keep_loot".into(),
        QuirkDef {
            id: "z_keep_loot".into(),
            keep_loot: true,
            ..Default::default()
        },
    );
    gd.quirks.insert(
        "y_curio_tag".into(),
        QuirkDef {
            id: "y_curio_tag".into(),
            curio_tag: "Treasure".into(),
            ..Default::default()
        },
    );
    gd.quirks.insert(
        "x_neg_buffs".into(),
        QuirkDef {
            id: "x_neg_buffs".into(),
            buffs: vec!["b_real_1".into(), "b_real_2".into()],
            ..Default::default()
        },
    );
    gd.quirks.insert(
        "p_two_buffs".into(),
        QuirkDef {
            id: "p_two_buffs".into(),
            is_positive: true,
            buffs: vec!["b_real_1".into(), "b_real_2".into()],
            ..Default::default()
        },
    );
    gd.quirks.insert(
        "p_false_only".into(),
        QuirkDef {
            id: "p_false_only".into(),
            is_positive: true,
            buffs: vec!["b_false".into()],
            ..Default::default()
        },
    );

    let mk = |id: &str, name: &str, pos: bool, dis: bool, locked: bool| HeroQuirk {
        id: id.into(),
        name_zh: name.into(),
        is_positive: pos,
        is_disease: dis,
        is_locked: locked,
        is_new: false,
    };

    // Negative track hierarchy: keep_loot > curio_tag > is_disease > is_locked > buffs.
    let n_keep = mk("z_keep_loot", "偷财", false, false, false);
    let n_curio = mk("y_curio_tag", "摸箱", false, false, true);
    let n_disease = mk("w_disease", "瘟病", false, true, false);
    let n_locked = mk("v_locked_neg", "锁负", false, false, true);
    let n_buffs = mk("x_neg_buffs", "双减益", false, false, false);
    let n_plain = mk("a_plain_neg", "白板负", false, false, false);

    assert_eq!(
        pick_fallback_quirks(&[n_curio.clone(), n_keep.clone()], &gd)[0].id,
        "z_keep_loot"
    );
    assert_eq!(
        pick_fallback_quirks(&[n_disease.clone(), n_curio.clone()], &gd)[0].id,
        "y_curio_tag"
    );
    assert_eq!(
        pick_fallback_quirks(&[n_locked.clone(), n_disease.clone()], &gd)[0].id,
        "w_disease"
    );
    assert_eq!(
        pick_fallback_quirks(&[n_buffs.clone(), n_locked.clone()], &gd)[0].id,
        "v_locked_neg"
    );
    assert_eq!(
        pick_fallback_quirks(&[n_plain, n_buffs], &gd)[0].id,
        "x_neg_buffs"
    );

    // Positive track hierarchy: is_locked > active buffs (skipping is_false_rule).
    let p_locked = mk("p_locked", "锁定正", true, false, true);
    let p_two = mk("p_two_buffs", "双增正", true, false, false);
    let p_false = mk("p_false_only", "假规则", true, false, false);
    let pos_list = [p_false, p_two, p_locked];
    let picked_pos = pick_fallback_quirks(&pos_list, &gd);
    assert_eq!(picked_pos.len(), 2);
    assert_eq!(picked_pos[0].id, "p_locked");
    assert_eq!(picked_pos[1].id, "p_two_buffs");

    // Prefer Python highlights when !in_raid; fall back when in_raid == true.
    let hero = HeroSnapshot {
        guid: 1,
        quirks: vec![n_keep, mk("p_two_buffs", "双增正", true, false, false)],
        ..Default::default()
    };
    let highlights = vec![
        QuirkHighlight {
            quirk_id: "h1".into(),
            name_zh: "引擎首选正".into(),
            track: "positive".into(),
            tier: "core".into(),
            is_locked: true,
            is_disease: false,
        },
        QuirkHighlight {
            quirk_id: "h2".into(),
            name_zh: "引擎首选病".into(),
            track: "negative".into(),
            tier: "danger".into(),
            is_locked: false,
            is_disease: true,
        },
    ];
    let from_plan = format_hero_quirks(&hero, Some(&highlights), false, &gd);
    assert_eq!(from_plan, " 癖:+引擎首选正*,!引擎首选病");

    let in_raid_fallback = format_hero_quirks(&hero, Some(&highlights), true, &gd);
    assert_eq!(in_raid_fallback, " 癖:+双增正,-偷财");
}

#[test]
fn ensure_gamedata_validates_dual_files_and_fast_reexports_calc_file() -> TestResult {
    let tmp = unique_temp_dir("dual_gamedata");
    let game_dir = tmp.join("game");
    let save_dir = tmp.join("save").join("profile_0");
    let data_dir = tmp.join("data");
    create_minimal_game_dir(&game_dir)?;
    create_minimal_save_dir(&save_dir)?;

    let gd_path = data_dir.join("gamedata.json");
    let calc_path = gamedata_calc_sibling(&gd_path);

    // 1. Initial scan creates both gamedata.json & gamedata_calc.json.
    let first = ensure_gamedata(&game_dir, &gd_path, false)?;
    assert!(first.rebuilt && first.calc_rebuilt);
    assert!(gd_path.is_file() && calc_path.is_file());
    assert!(calc_gamedata_matches(
        &calc_path,
        SCHEMA_VERSION,
        &first.gamedata.game_fingerprint
    ));

    // 2. Second call hits dual-file cache with zero writes.
    let second = ensure_gamedata(&game_dir, &gd_path, false)?;
    assert!(!second.rebuilt && !second.calc_rebuilt);

    // 3. Removing only gamedata_calc.json re-exports directly from cached GameData (rebuilt == false!).
    fs::remove_file(&calc_path)?;
    assert!(!calc_path.is_file());
    let repaired_missing = ensure_gamedata(&game_dir, &gd_path, false)?;
    assert!(
        !repaired_missing.rebuilt,
        "must NOT rescan game_dir when only gamedata_calc.json is missing"
    );
    assert!(repaired_missing.calc_rebuilt);
    assert!(calc_gamedata_matches(
        &calc_path,
        SCHEMA_VERSION,
        &first.gamedata.game_fingerprint
    ));

    // 4. Stale schema_version in gamedata_calc.json also repairs fast without rescanning game_dir.
    fs::write(
        &calc_path,
        r#"{"schema_version":1,"game_fingerprint":"stale"}"#,
    )?;
    let repaired_stale = ensure_gamedata(&game_dir, &gd_path, false)?;
    assert!(!repaired_stale.rebuilt);
    assert!(repaired_stale.calc_rebuilt);
    assert!(calc_gamedata_matches(
        &calc_path,
        SCHEMA_VERSION,
        &first.gamedata.game_fingerprint
    ));

    // 4b. Corrupt empty-shell gamedata_calc.json (matching fp/schema but missing core maps) must
    //     NOT hit cache and must fast-repair from cached gamedata.json without rescanning game_dir.
    fs::write(
        &calc_path,
        format!(
            r#"{{"schema_version":{SCHEMA_VERSION},"game_fingerprint":"{}"}}"#,
            first.gamedata.game_fingerprint
        ),
    )?;
    assert!(!calc_gamedata_matches(
        &calc_path,
        SCHEMA_VERSION,
        &first.gamedata.game_fingerprint
    ));
    let repaired_shell = ensure_gamedata(&game_dir, &gd_path, false)?;
    assert!(!repaired_shell.rebuilt);
    assert!(repaired_shell.calc_rebuilt);
    assert!(calc_gamedata_matches(
        &calc_path,
        SCHEMA_VERSION,
        &first.gamedata.game_fingerprint
    ));

    // 5. Verify CalcRequest.gamedata_path points to gamedata_calc.json.
    let cfg = ResolvedConfig::resolve(&RuntimeOverrides {
        game_dir: Some(game_dir),
        save_dir: Some(save_dir),
        data_dir: Some(data_dir),
        ..Default::default()
    })?;
    let expected_calc = cfg.gamedata_calc_path();
    let calc = Arc::new(RecordingCalculator::new());
    let rt = AdvisorRuntime::with_calculator(cfg, Arc::clone(&calc) as _);
    let _ = rt.load_bundle(false, None, false)?;
    let recorded = calc
        .last_gamedata_path
        .lock()
        .map_err(|e| e.to_string())?
        .clone();
    assert_eq!(
        recorded.as_deref(),
        Some(expected_calc.to_string_lossy().as_ref())
    );

    fs::remove_dir_all(&tmp)?;
    Ok(())
}

#[tokio::test]
async fn plan_api_hero_meta_and_unified_warnings_sort_danger_first() -> TestResult {
    let cfg = ResolvedConfig::resolve(&RuntimeOverrides::default())?;
    let snap = SaveSnapshot {
        estate_name: "元数据测试".into(),
        game_mode: "base".into(),
        week: 5,
        roster: vec![
            HeroSnapshot {
                guid: 1,
                name: "折磨低压".into(),
                hero_class: "crusader".into(),
                class_name_zh: "十字军".into(),
                status: "available".into(),
                stress: 15.0,
                affliction_type_id: Some("abusive".into()),
                ..Default::default()
            },
            HeroSnapshot {
                guid: 2,
                name: "中压英雄".into(),
                hero_class: "vestal".into(),
                class_name_zh: "修女".into(),
                status: "staffed".into(),
                building_name: "sanitarium".into(),
                activity_id: "disease_treatment".into(),
                stress: 45.0,
                ..Default::default()
            },
            HeroSnapshot {
                guid: 3,
                name: "健康英雄".into(),
                hero_class: "highwayman".into(),
                class_name_zh: "强盗".into(),
                status: "available".into(),
                stress: 12.0,
                ..Default::default()
            },
        ],
        unknown_fields: vec![UnknownFieldNote {
            source_file: "persist.game.json".into(),
            path: "mystery".into(),
            detail: "新字段".into(),
        }],
        ..Default::default()
    };

    let plan = CalcResponse {
        schema_version: SCHEMA_VERSION,
        week: 5,
        plan_id: "w5-meta".into(),
        generated_at: "2026-12-08T22:30:00+08:00".into(),
        budget_summary: BudgetSummary::default(),
        checklist: vec![
            ChecklistItem {
                id: "c1".into(),
                action_id: Some("stress_relief:1:abbey:prayer".into()),
                category: "stress_relief".into(),
                priority: 1,
                title: "送十字军进教堂布道厅".into(),
                reason: "解除折磨".into(),
                cost_gold: 1250,
                cost_heirlooms: BTreeMap::new(),
                matcher: ChecklistMatcher::StressRelief {
                    guid: 1,
                    expected_activity: Some("prayer".into()),
                },
                completed: false,
            },
            ChecklistItem {
                id: "c2".into(),
                action_id: Some("sanitarium_disease:2:rabies".into()),
                category: "sanitarium".into(),
                priority: 2,
                title: "送修女治病".into(),
                reason: "治病".into(),
                cost_gold: 750,
                cost_heirlooms: BTreeMap::new(),
                matcher: ChecklistMatcher::SanitariumTreatment {
                    guid: 2,
                    expected_activity: Some("disease_treatment".into()),
                },
                completed: true,
            },
        ],
        quest_recommendations: Vec::new(),
        hamlet_advice: HamletAdvice {
            hero_management: vec![HeroManagementAdvice {
                guid: 1,
                name: "折磨低压".into(),
                action: "stress_relief".into(),
                reason: "解除暴虐折磨".into(),
                estimated_cost: 1250,
            }],
            nomad_trinket_advice: vec![NomadTrinketAdvice {
                trinket_id: "sun_ring".into(),
                action_id: "nomad_trinket:sun_ring".into(),
                decision: "buy".into(),
                plain_reason_zh: "核心加命中增伤毕业饰品".into(),
            }],
            ..Default::default()
        },
        hero_quirk_highlights: BTreeMap::new(),
        warnings: vec![
            WarningItem {
                severity: "info".into(),
                code: "NOTE_Z".into(),
                message: "普通信息".into(),
            },
            WarningItem {
                severity: "warn".into(),
                code: "WARN_B".into(),
                message: "中度预警".into(),
            },
            WarningItem {
                severity: "danger".into(),
                code: "HERO_AFFLICTED".into(),
                message: "折磨告警".into(),
            },
            WarningItem {
                severity: "danger".into(),
                code: "HERO_AFFLICTED".into(),
                message: "折磨告警".into(),
            },
        ],
    };

    let bundle = AdvisorBundle {
        config: cfg.clone(),
        gamedata: Arc::new(GameData::default()),
        snapshot: snap,
        save_fingerprint: "fp_meta".into(),
        plan_state: PlanState {
            schema_version: SCHEMA_VERSION,
            week: 5,
            risk_mode: RiskMode::Balanced,
            locked_at: "2026-12-08T22:30:00+08:00".into(),
            last_synced_at: "2026-12-08T22:30:00+08:00".into(),
            save_fingerprint: "fp_meta".into(),
            profile_key: cfg.profile_key.clone(),
            game_fingerprint: "gd_meta".into(),
            planned_in_raid: false,
            active_constraints: None,
            plan_stale_reason: None,
            plan,
            manual_overrides: BTreeMap::new(),
        },
        plan_state_stamp: None,
        history: Vec::new(),
        last_sync_recalculated: false,
        last_sync_reason: "cache_hit".into(),
    };

    // Inspect hamlet uses HeroViewMeta & renders nomad_trinket_advice.
    let hamlet_md = render_inspect(&bundle, "hamlet", None)?.markdown;
    assert!(hamlet_md.contains("[送去减压]"));
    assert!(hamlet_md.contains("游牧民货车评估"));
    assert!(hamlet_md.contains("推荐购买"));

    let runtime = Arc::new(AdvisorRuntime::with_calculator(
        cfg,
        Arc::new(RecordingCalculator::new()),
    ));
    let router = build_router(AppState::from_bundle(runtime, bundle));

    let resp_status = router
        .clone()
        .oneshot(
            Request::builder()
                .method(Method::GET)
                .uri("/api/status")
                .body(Body::empty())?,
        )
        .await?;
    let status_val: Value =
        serde_json::from_slice(&resp_status.into_body().collect().await?.to_bytes())?;
    let resp_plan = router
        .oneshot(
            Request::builder()
                .method(Method::GET)
                .uri("/api/plan")
                .body(Body::empty())?,
        )
        .await?;
    let plan_val: Value =
        serde_json::from_slice(&resp_plan.into_body().collect().await?.to_bytes())?;

    // Warnings deduplicated & ordered danger -> warn -> info, exact count parity with StatusResponse.
    let warns = plan_val["warnings"]
        .as_array()
        .ok_or("warnings must be array")?;
    assert_eq!(warns.len(), 4);
    assert_eq!(status_val["warnings_count"], 4);
    assert_eq!(warns[0]["severity"], "danger");
    assert_eq!(warns[0]["code"], "HERO_AFFLICTED");
    assert_eq!(warns[1]["severity"], "warn");
    assert_eq!(warns[2]["severity"], "info");
    assert_eq!(warns[3]["severity"], "info");

    // HeroViewMeta checks: afflicted low-stress hero is strictly "danger".
    let meta1 = &plan_val["hero_meta"]["1"];
    assert_eq!(meta1["stress_tone"], "danger");
    assert_eq!(meta1["affliction_name_zh"], "暴虐");
    assert_eq!(meta1["action_zh"], "送去减压");
    assert_eq!(meta1["action_tone"], "warn");
    assert_eq!(
        meta1["expected_buildings"],
        serde_json::json!(["abbey", "tavern"])
    );
    assert!(
        meta1["expected_activity"].is_null(),
        "StressRelief must not lock a single Abbey/Tavern room in hero_meta, got: {}",
        meta1["expected_activity"]
    );

    let meta2 = &plan_val["hero_meta"]["2"];
    assert_eq!(meta2["stress_tone"], "warn");
    assert_eq!(meta2["building_name_zh"], "疗养院");
    assert_eq!(
        meta2["expected_buildings"],
        serde_json::json!(["sanitarium"])
    );
    assert_eq!(meta2["expected_activity"], "disease_treatment");

    let meta3 = &plan_val["hero_meta"]["3"];
    assert_eq!(meta3["stress_tone"], "safe");
    assert_eq!(meta3["status_zh"], "可出征");
    Ok(())
}

/// Regression tests for R5-02 & R5-03:
/// 1) Early 4-hero Week 3 roster stays fully expanded (all 4 heroes + Top 3 routes + distinct recruits)
///    within `<= 600` chars without prematurely falling into the large-roster folding tier;
/// 2) Large-roster summary distinguishes unstaffed afflicted heroes (`战3折1/休0` vs `战3/休1`);
/// 3) Multiple verbose `danger` alerts are NEVER cut off by tail truncation.
#[test]
fn brief_early_4_hero_stays_expanded_distinguishes_afflicted_and_never_cuts_danger() -> TestResult {
    let cfg = ResolvedConfig::resolve(&RuntimeOverrides::default())?;
    let mk_hero = |guid: u32, name: &str, cls_zh: &str, stress: f32, aff: Option<&str>| {
        HeroSnapshot {
            guid,
            name: name.into(),
            hero_class: "crusader".into(),
            class_name_zh: cls_zh.into(),
            resolve_level: 1,
            hp: 26.0,
            max_hp: 26.0,
            stress,
            status: "available".into(),
            affliction_type_id: aff.map(str::to_owned),
            ..Default::default()
        }
    };
    let mk_route = |rank: u32, idx: u32, role: &str, label: &str, qtype: &str| QuestRecommendation {
        rank,
        strategy_role: role.into(),
        strategy_label_zh: label.into(),
        quest_index: idx,
        quest_id: format!("q_{idx}"),
        dungeon: "crypts".into(),
        dungeon_name_zh: "遗迹".into(),
        difficulty: 1,
        length: 1,
        quest_type: qtype.into(),
        risk_level: "medium".into(),
        summary: "测试推荐路线".into(),
        recommended_provision_tier: "steady".into(),
        physics_metrics: RoutePhysicsMetrics {
            t1_suppression_pct: 52.0,
            affliction_risk_pct: 24.0,
            deaths_door_risk_pct: 4.0,
            expected_net_cashflow: 1100,
            ..Default::default()
        },
        party: vec![
            PartyMemberPlan { position: 4, hero_guid: 8, name: "莫尼特".into(), hero_class: "vestal".into(), class_name_zh: "修女".into(), ..Default::default() },
            PartyMemberPlan { position: 3, hero_guid: 7, name: "昆切尔布斯".into(), hero_class: "plague_doctor".into(), class_name_zh: "瘟疫医生".into(), ..Default::default() },
            PartyMemberPlan { position: 2, hero_guid: 2, name: "Dismas".into(), hero_class: "highwayman".into(), class_name_zh: "强盗".into(), ..Default::default() },
            PartyMemberPlan { position: 1, hero_guid: 1, name: "Reynauld".into(), hero_class: "crusader".into(), class_name_zh: "十字军".into(), ..Default::default() },
        ],
        provisions: ProvisionPlanSet::default(),
        boss_checks: Vec::new(),
        unquantified_notes: Vec::new(),
    };

    let make_bundle = |roster: Vec<HeroSnapshot>, warnings: Vec<WarningItem>| AdvisorBundle {
        config: cfg.clone(),
        gamedata: Arc::new(GameData::default()),
        snapshot: SaveSnapshot {
            estate_name: "极暗".into(),
            game_mode: "base".into(),
            week: 3,
            wallet: Wallet { gold: 11065, bust: 10, portrait: 10, deed: 10, crest: 24, ..Default::default() },
            town_event: Some(TownEventRef { id: "arena_first".into(), name_zh: "马戏团开张".into() }),
            buildings: vec![
                BuildingSnapshot { id: "stage_coach".into(), name_zh: "驿站马车".into(), unlocked: true, ..Default::default() },
                BuildingSnapshot { id: "abbey".into(), name_zh: "教堂".into(), unlocked: true, ..Default::default() },
                BuildingSnapshot { id: "tavern".into(), name_zh: "酒馆".into(), unlocked: true, ..Default::default() },
                BuildingSnapshot { id: "sanitarium".into(), name_zh: "疗养院".into(), unlocked: true, ..Default::default() },
            ],
            dungeon_levels: BTreeMap::from([("crypts".into(), 1)]),
            roster,
            stage_coach_recruits: vec![
                mk_hero(13, "帕米拉", "强盗", 0.0, None),
                mk_hero(14, "帕德里克", "修女", 0.0, None),
            ],
            ..Default::default()
        },
        save_fingerprint: "fp_brief".into(),
        plan_state: PlanState {
            schema_version: SCHEMA_VERSION,
            week: 3,
            risk_mode: RiskMode::Balanced,
            locked_at: "2026-12-08T23:00:00+08:00".into(),
            last_synced_at: "2026-12-08T23:00:00+08:00".into(),
            save_fingerprint: "fp_brief".into(),
            profile_key: cfg.profile_key.clone(),
            game_fingerprint: "gd_brief".into(),
            planned_in_raid: false,
            active_constraints: None,
            plan_stale_reason: None,
            plan: CalcResponse {
                schema_version: SCHEMA_VERSION,
                week: 3,
                plan_id: "w3-brief".into(),
                generated_at: "2026-12-08T23:00:00+08:00".into(),
                budget_summary: BudgetSummary {
                    starting_gold: 11065,
                    planned_spend: 5000,
                    remaining_gold: 6065,
                    fiscal_stage: "ample".into(),
                    fiscal_stage_zh: "宽裕".into(),
                    ..Default::default()
                },
                checklist: vec![
                    ChecklistItem {
                        id: "c1".into(), action_id: None, category: "recruit".into(), priority: 1,
                        title: "从驿站马车招募：帕米拉（强盗，Lv0）".into(), reason: "补强".into(),
                        cost_gold: 0, cost_heirlooms: BTreeMap::new(),
                        matcher: ChecklistMatcher::RecruitHero { guid: 13 }, completed: false,
                    },
                    ChecklistItem {
                        id: "c2".into(), action_id: None, category: "recruit".into(), priority: 2,
                        title: "从驿站马车招募：帕德里克（修女，Lv0）".into(), reason: "补奶".into(),
                        cost_gold: 0, cost_heirlooms: BTreeMap::new(),
                        matcher: ChecklistMatcher::RecruitHero { guid: 14 }, completed: false,
                    },
                ],
                quest_recommendations: vec![
                    mk_route(1, 4, "steady_progress", "稳健推进", "cleanse"),
                    mk_route(2, 3, "cash_or_recovery", "低耗印钞", "explore"),
                    mk_route(3, 2, "high_reward_push", "高回报搏杀", "cleanse"),
                ],
                hamlet_advice: HamletAdvice {
                    horizon_warnings: vec![HorizonWarning {
                        horizon: "short_term".into(),
                        severity: "info".into(),
                        title: "再完成 1 局解锁公会".into(),
                        detail: "解锁技能升级".into(),
                    }],
                    ..Default::default()
                },
                hero_quirk_highlights: BTreeMap::new(),
                warnings,
            },
            manual_overrides: BTreeMap::new(),
        },
        plan_state_stamp: None,
        history: Vec::new(),
        last_sync_recalculated: false,
        last_sync_reason: "cache_hit".into(),
    };

    // 1) Early 4-hero Week 3 roster must show all 4 heroes, Top 3 routes, and distinct recruits.
    let early_roster = vec![
        mk_hero(1, "Reynauld", "十字军", 84.0, None),
        mk_hero(2, "Dismas", "强盗", 42.0, None),
        mk_hero(7, "昆切尔布斯", "瘟疫医生", 94.0, Some("abusive")),
        mk_hero(8, "莫尼特", "修女", 91.0, None),
    ];
    let early_bundle = make_bundle(
        early_roster,
        vec![WarningItem {
            severity: "danger".into(),
            code: "HERO_AFFLICTED".into(),
            message: "#7昆切尔布斯(暴虐)未入减压".into(),
        }],
    );
    let early_md = render_brief(&early_bundle);
    assert!(
        early_md.chars().count() <= BRIEF_MAX_CHARS,
        "early brief exceeded {BRIEF_MAX_CHARS} chars:\n{early_md}"
    );
    for expected in [
        "Reynauld",
        "Dismas",
        "昆切尔布斯",
        "莫尼特",
        "1.[稳健]",
        "2.[印钞]",
        "3.[搏杀]",
        "招:帕米拉",
        "招:帕德里克",
        "[高危]#7昆切尔布斯(暴虐)未入减压",
        "钻取：inspect",
    ] {
        assert!(
            early_md.contains(expected),
            "early 4-hero brief missing `{expected}`:\n{early_md}"
        );
    }
    assert!(
        !early_md.contains("…余1人"),
        "4-hero early roster must NOT fold out hero #4:\n{early_md}"
    );

    // 2) Large roster (10 heroes) distinguishes unstaffed afflicted count (`战8折1/休1`).
    let mut large_roster: Vec<HeroSnapshot> = (1..=10)
        .map(|i| mk_hero(i, &format!("H{i}"), "十字军", 35.0, None))
        .collect();
    large_roster[0].affliction_type_id = Some("abusive".into());
    large_roster[1].status = "staffed".into();
    large_roster[1].building_name = "abbey".into();
    let large_md = render_brief(&make_bundle(large_roster, Vec::new()));
    assert!(large_md.chars().count() <= BRIEF_MAX_CHARS);
    assert!(
        large_md.contains("战8折1/休1"),
        "expected unstaffed afflicted split `战8折1/休1`, got:\n{large_md}"
    );

    // 3) Extreme pressure: 4 verbose danger alerts + 20 heroes must keep ALL 4 `[高危]` alerts & footer.
    let stress_roster: Vec<HeroSnapshot> = (1..=20)
        .map(|i| mk_hero(i, &format!("Hero{i}"), "强盗", 80.0, None))
        .collect();
    let danger_warns: Vec<WarningItem> = (1..=4)
        .map(|i| WarningItem {
            severity: "danger".into(),
            code: format!("DANGER_{i}"),
            message: format!("致命高危警报{i}号：主力队伍高压折磨且金币告急请立刻休整避免团灭"),
        })
        .collect();
    let extreme_md = render_brief(&make_bundle(stress_roster, danger_warns));
    assert!(
        extreme_md.chars().count() <= BRIEF_MAX_CHARS,
        "extreme danger brief exceeded 600 chars ({}):\n{extreme_md}",
        extreme_md.chars().count()
    );
    for i in 1..=4 {
        let marker = format!("[高危]致命高危警报{i}号");
        assert!(
            extreme_md.contains(&marker),
            "danger alert #{i} was truncated or dropped:\n{extreme_md}"
        );
    }
    assert!(
        extreme_md.contains("钻取：inspect"),
        "drill-down footer must survive extreme danger pressure:\n{extreme_md}"
    );
    Ok(())
}

/// Regression test for 2.1-3B2:
/// 1) Line 2 is `[高危]` (or 0 lines when absent) and NEVER truncated across 4/8/16/28 rosters;
/// 2) 4-hero Week 3 scenario preserves all 3 routes + `#7` cure & `#1` relief + exact `| whatif` footer;
/// 3) Risk modes render as `保守` / `标准` / `激进` (never `稳健` / `均衡` / `CVaR` / `/100`).
#[test]
fn brief_line2_danger_budget_first_across_4_8_16_28_rosters() -> TestResult {
    let cfg = ResolvedConfig::resolve(&RuntimeOverrides::default())?;
    let danger_msg = "折磨英雄待休整警示：昆切尔布斯(暴虐，压94) 尚未送入教堂/酒馆休整，请尽快安排休整 1 周即可 100% 解除折磨（切勿带折磨出征）。";
    let mk_hero = |guid: u32, name: &str, cls: &str, cls_zh: &str, stress: f32, aff: Option<&str>| {
        HeroSnapshot {
            guid,
            name: name.into(),
            hero_class: cls.into(),
            class_name_zh: cls_zh.into(),
            resolve_level: 1,
            hp: 26.0,
            max_hp: 26.0,
            stress,
            status: "available".into(),
            affliction_type_id: aff.map(str::to_owned),
            ..Default::default()
        }
    };
    let mk_route = |rank: u32, idx: u32, role: &str, label: &str| QuestRecommendation {
        rank,
        strategy_role: role.into(),
        strategy_label_zh: label.into(),
        quest_index: idx,
        quest_id: format!("q_{idx}"),
        dungeon: "crypts".into(),
        dungeon_name_zh: "遗迹".into(),
        difficulty: 1,
        length: 1,
        quest_type: "cleanse".into(),
        risk_level: "high".into(),
        summary: "测试".into(),
        recommended_provision_tier: "steady".into(),
        physics_metrics: RoutePhysicsMetrics {
            t1_suppression_pct: 23.0 + f64::from(rank),
            affliction_risk_pct: 80.0,
            deaths_door_risk_pct: 34.0,
            expected_net_cashflow: 797 + (rank as i32) * 300,
            ..Default::default()
        },
        party: vec![
            PartyMemberPlan { position: 4, hero_guid: 8, name: "莫尼特".into(), hero_class: "vestal".into(), class_name_zh: "修女".into(), ..Default::default() },
            PartyMemberPlan { position: 3, hero_guid: 14, name: "帕申莱".into(), hero_class: "vestal".into(), class_name_zh: "修女".into(), ..Default::default() },
            PartyMemberPlan { position: 2, hero_guid: 2, name: "Dismas".into(), hero_class: "highwayman".into(), class_name_zh: "强盗".into(), ..Default::default() },
            PartyMemberPlan { position: 1, hero_guid: 13, name: "帕米拉".into(), hero_class: "highwayman".into(), class_name_zh: "强盗".into(), ..Default::default() },
        ],
        provisions: ProvisionPlanSet::default(),
        ..Default::default()
    };

    for roster_size in [4usize, 8, 16, 28] {
        let mut roster = vec![
            mk_hero(1, "Reynauld", "crusader", "十字军", 84.0, None),
            mk_hero(2, "Dismas", "highwayman", "强盗", 42.0, None),
            mk_hero(7, "昆切尔布斯", "plague_doctor", "瘟疫医生", 94.0, Some("abusive")),
            mk_hero(8, "莫尼特", "vestal", "修女", 91.0, None),
        ];
        for extra in 5..=roster_size as u32 {
            roster.push(mk_hero(extra + 20, &format!("Hero{extra:02}"), "crusader", "十字军", 20.0, None));
        }
        let mut bundle = AdvisorBundle {
            config: cfg.clone(),
            gamedata: Arc::new(GameData::default()),
            snapshot: SaveSnapshot {
                estate_name: "极暗".into(),
                game_mode: "base".into(),
                week: 3,
                wallet: Wallet { gold: 11065, bust: 10, portrait: 10, deed: 10, crest: 24, ..Default::default() },
                town_event: Some(TownEventRef { id: "arena_first".into(), name_zh: "马戏团开张".into() }),
                buildings: vec![BuildingSnapshot { id: "stage_coach".into(), name_zh: "驿站马车".into(), unlocked: true, ..Default::default() }],
                dungeon_levels: BTreeMap::from([("crypts".into(), 1)]),
                roster,
                stage_coach_recruits: vec![
                    mk_hero(13, "帕米拉", "highwayman", "强盗", 0.0, None),
                    mk_hero(14, "帕申莱", "vestal", "修女", 0.0, None),
                ],
                ..Default::default()
            },
            save_fingerprint: "fp_sz".into(),
            plan_state: PlanState {
                schema_version: SCHEMA_VERSION,
                week: 3,
                risk_mode: RiskMode::Balanced,
                locked_at: "2026-12-09T22:00:00+08:00".into(),
                last_synced_at: "2026-12-09T22:00:00+08:00".into(),
                save_fingerprint: "fp_sz".into(),
                profile_key: cfg.profile_key.clone(),
                game_fingerprint: "gd_sz".into(),
                planned_in_raid: false,
                active_constraints: None,
                plan_stale_reason: None,
                plan: CalcResponse {
                    schema_version: SCHEMA_VERSION,
                    week: 3,
                    plan_id: "w3-sz".into(),
                    generated_at: "2026-12-09T22:00:00+08:00".into(),
                    budget_summary: BudgetSummary {
                        starting_gold: 11065, planned_spend: 4650, remaining_gold: 6415,
                        fiscal_stage: "balanced".into(), fiscal_stage_zh: "平衡".into(),
                        ..Default::default()
                    },
                    checklist: vec![
                        ChecklistItem {
                            id: "b1".into(), action_id: None, category: "building".into(), priority: 1,
                            title: "升级驿站马车：驿站马车网络（Lv 0 -> 1）".into(), reason: "扩招".into(),
                            cost_gold: 0, cost_heirlooms: BTreeMap::new(),
                            matcher: ChecklistMatcher::BuildingUpgrade { building: "stage_coach".into(), tree: "numrecruits".into(), min_level: 1 },
                            completed: false,
                        },
                        ChecklistItem {
                            id: "b2".into(), action_id: None, category: "building".into(), priority: 2,
                            title: "升级驿站马车：英雄兵舍（Lv 0 -> 1）".into(), reason: "扩容".into(),
                            cost_gold: 0, cost_heirlooms: BTreeMap::new(),
                            matcher: ChecklistMatcher::BuildingUpgrade { building: "stage_coach".into(), tree: "rostersize".into(), min_level: 1 },
                            completed: false,
                        },
                        ChecklistItem {
                            id: "r1".into(), action_id: None, category: "recruit".into(), priority: 3,
                            title: "从驿站马车招募：帕米拉（强盗）".into(), reason: "补强".into(),
                            cost_gold: 0, cost_heirlooms: BTreeMap::new(),
                            matcher: ChecklistMatcher::RecruitHero { guid: 13 }, completed: false,
                        },
                        ChecklistItem {
                            id: "r2".into(), action_id: None, category: "recruit".into(), priority: 4,
                            title: "从驿站马车招募：帕申莱（修女）".into(), reason: "补奶".into(),
                            cost_gold: 0, cost_heirlooms: BTreeMap::new(),
                            matcher: ChecklistMatcher::RecruitHero { guid: 14 }, completed: false,
                        },
                        ChecklistItem {
                            id: "s1".into(), action_id: None, category: "stress_relief".into(), priority: 5,
                            title: "安排 Reynauld 进入教堂（推荐布道厅）休整".into(), reason: "减压".into(),
                            cost_gold: 1250, cost_heirlooms: BTreeMap::new(),
                            matcher: ChecklistMatcher::StressRelief { guid: 1, expected_activity: None }, completed: false,
                        },
                        ChecklistItem {
                            id: "s7".into(), action_id: None, category: "stress_relief".into(), priority: 6,
                            title: "安排 昆切尔布斯 进入教堂（推荐回廊）休整".into(), reason: "解折磨".into(),
                            cost_gold: 1000, cost_heirlooms: BTreeMap::new(),
                            matcher: ChecklistMatcher::StressRelief { guid: 7, expected_activity: None }, completed: false,
                        },
                    ],
                    quest_recommendations: vec![
                        mk_route(1, 4, "cautious_transition", "高危过渡"),
                        mk_route(2, 2, "high_reward_push", "高回报搏杀"),
                        mk_route(3, 3, "high_risk_recovery", "高压止损"),
                    ],
                    hamlet_advice: HamletAdvice::default(),
                    hero_quirk_highlights: BTreeMap::new(),
                    warnings: vec![WarningItem {
                        severity: "danger".into(),
                        code: "HERO_AFFLICTED".into(),
                        message: danger_msg.into(),
                    }],
                },
                manual_overrides: BTreeMap::new(),
            },
            plan_state_stamp: None,
            history: Vec::new(),
            last_sync_recalculated: false,
            last_sync_reason: "cache_hit".into(),
        };

        let md = render_brief(&bundle);
        assert!(md.chars().count() <= BRIEF_MAX_CHARS, "size {roster_size} len={}:\n{md}", md.chars().count());
        let lines: Vec<&str> = md.lines().collect();
        assert_eq!(lines[1], format!("[高危]{danger_msg}"), "size {roster_size} line 2 must be full danger:\n{md}");
        assert!(lines.last().is_some_and(|l| l.contains("| whatif")), "missing | whatif footer:\n{md}");
        assert!(md.contains("先24% 折80% 门34% 赚+1.1k"), "missing spaced physics metrics:\n{md}");
        assert!(!md.contains("CVaR") && !md.contains("/100") && !md.contains("均衡"));
        if roster_size == 4 {
            assert!(md.contains("1.[过渡]") && md.contains("2.[搏杀]") && md.contains("3.[止损]"), "4-hero must keep all 3 routes:\n{md}");
            assert!(md.contains("#7回廊解折1000") && md.contains("#1布道厅减压1250"), "4-hero must keep #7 & #1 relief:\n{md}");
            assert!(md.contains("Reynauld"), "4-hero must keep full Reynauld:\n{md}");
        }

        // Verify risk mode labels & 0-line danger hiding when no danger warnings exist.
        bundle.plan_state.plan.warnings.clear();
        for (risk, label) in [(RiskMode::Steady, "保守"), (RiskMode::Balanced, "标准"), (RiskMode::Bold, "激进")] {
            bundle.plan_state.risk_mode = risk;
            let clean = render_brief(&bundle);
            let clines: Vec<&str> = clean.lines().collect();
            assert!(clines[0].contains(&format!("|{label})")), "header missing {label}:\n{clean}");
            assert!(clines[1].starts_with("资产："), "without danger, line 2 must be assets:\n{clean}");
        }
    }
    Ok(())
}

/// Regression test for 2.1-3B2 `inspect*.rs` v2 semantics:
/// `inspect route` uses `带足`/`省钱`/`应急零补给` + `recommended_provision_tier`,
/// `inspect hamlet` renders both `nomad_trinket_advice` and `deferred_or_skipped`.
#[test]
fn inspect_v2_semantics_provision_tiers_and_hamlet_deferred_actions() -> TestResult {
    let cfg = ResolvedConfig::resolve(&RuntimeOverrides::default())?;
    let mut bundle = AdvisorBundle {
        config: cfg.clone(),
        gamedata: Arc::new(GameData::default()),
        snapshot: SaveSnapshot {
            estate_name: "语义验收".into(),
            game_mode: "base".into(),
            week: 4,
            quests: vec![dd1_model::QuestSnapshot {
                index: 1,
                id: "q1".into(),
                dungeon: "warrens".into(),
                dungeon_name_zh: "兽窟".into(),
                quest_type: "cleanse".into(),
                difficulty: 1,
                length: 1,
                resolve_xp: 2,
                ..Default::default()
            }],
            ..Default::default()
        },
        save_fingerprint: "fp_v2_ins".into(),
        plan_state: PlanState {
            schema_version: SCHEMA_VERSION,
            week: 4,
            risk_mode: RiskMode::Balanced,
            locked_at: "2026-12-09T22:00:00+08:00".into(),
            last_synced_at: "2026-12-09T22:00:00+08:00".into(),
            save_fingerprint: "fp_v2_ins".into(),
            profile_key: cfg.profile_key.clone(),
            game_fingerprint: "gd_v2_ins".into(),
            planned_in_raid: false,
            active_constraints: None,
            plan_stale_reason: None,
            plan: CalcResponse {
                schema_version: SCHEMA_VERSION,
                week: 4,
                plan_id: "w4-ins".into(),
                generated_at: "2026-12-09T22:00:00+08:00".into(),
                budget_summary: BudgetSummary {
                    starting_gold: 8000,
                    planned_spend: 1800,
                    remaining_gold: 6200,
                    deferred_or_skipped: vec![
                        dd1_model::DeferredAction {
                            action_id: "upgrade_weapon:2:2".into(),
                            title_zh: "Dismas 武器升 Lv3".into(),
                            decision: "defer_next_week".into(),
                            plain_reason_zh: "下周铁匠铺打折后再升立省 500 金".into(),
                        },
                        dd1_model::DeferredAction {
                            action_id: "skip_town_spending".into(),
                            title_zh: "本周城镇花销".into(),
                            decision: "skip_town_spending".into(),
                            plain_reason_zh: "已按「镇上已打点完 · 按现状出发」跳过本周花销".into(),
                        },
                    ],
                    ..Default::default()
                },
                checklist: Vec::new(),
                quest_recommendations: vec![QuestRecommendation {
                    rank: 1,
                    strategy_role: "cash_or_recovery".into(),
                    strategy_label_zh: "印钞休整".into(),
                    quest_index: 1,
                    quest_id: "q1".into(),
                    dungeon: "warrens".into(),
                    dungeon_name_zh: "兽窟".into(),
                    difficulty: 1,
                    length: 1,
                    quest_type: "cleanse".into(),
                    risk_level: "low".into(),
                    summary: "兽窟低耗刷金".into(),
                    recommended_provision_tier: "budget".into(),
                    physics_metrics: RoutePhysicsMetrics {
                        t1_suppression_pct: 82.0,
                        affliction_risk_pct: 5.0,
                        deaths_door_risk_pct: 0.0,
                        expected_net_cashflow: 3600,
                        torch_strategy: "radiant".into(),
                        expected_gross_loot: 5600,
                        expected_provision_cost: 1200,
                        expected_repair_cost: 800,
                        expected_deaths: 0.0,
                    },
                    provisions: ProvisionPlanSet {
                        steady_plan: dd1_model::ProvisionPlan {
                            total_cost: 2100,
                            items: vec![dd1_model::ProvisionItem {
                                item_id: "food".into(),
                                name_zh: "食物".into(),
                                qty: 12,
                                unit_price: 75,
                                reason: "带足档".into(),
                            }],
                        },
                        budget_plan: dd1_model::ProvisionPlan {
                            total_cost: 1200,
                            items: vec![dd1_model::ProvisionItem {
                                item_id: "food".into(),
                                name_zh: "食物".into(),
                                qty: 8,
                                unit_price: 75,
                                reason: "省钱档保底".into(),
                            }],
                        },
                        ..Default::default()
                    },
                    ..Default::default()
                }],
                hamlet_advice: HamletAdvice {
                    nomad_trinket_advice: vec![NomadTrinketAdvice {
                        trinket_id: "sun_ring".into(),
                        action_id: "nomad_trinket:sun_ring".into(),
                        decision: "skip_budget_focus".into(),
                        plain_reason_zh: "先保本周减压与补给现金".into(),
                    }],
                    ..Default::default()
                },
                hero_quirk_highlights: BTreeMap::new(),
                warnings: Vec::new(),
            },
            manual_overrides: BTreeMap::new(),
        },
        plan_state_stamp: None,
        history: Vec::new(),
        last_sync_recalculated: false,
        last_sync_reason: "cache_hit".into(),
    };

    let route_md = render_inspect(&bundle, "route", Some("1"))?.markdown;
    assert!(route_md.contains("推荐：省钱 | 带足 2100 金 / 省钱 1200 金"), "got:\n{route_md}");
    assert!(route_md.contains("省钱档保底"), "budget tier must render budget_plan items:\n{route_md}");
    for banned in ["精简", "总分", "/100", "CVaR", "猪圈"] {
        assert!(!route_md.contains(banned), "route leaked `{banned}`:\n{route_md}");
    }

    let quest_md = render_inspect(&bundle, "quest", Some("1"))?.markdown;
    assert!(quest_md.contains("补给推荐：省钱"), "got:\n{quest_md}");
    assert!(quest_md.contains("首轮压制 82%"));

    let hamlet_res = render_inspect(&bundle, "hamlet", None)?;
    assert!(hamlet_res.markdown.contains("游牧民货车评估") && hamlet_res.markdown.contains("优先保预算"));
    assert!(hamlet_res.markdown.contains("暂缓或放弃事项") && hamlet_res.markdown.contains("顺延下周"));
    assert!(hamlet_res.markdown.contains("跳过城镇花销"), "got:\n{}", hamlet_res.markdown);
    assert!(hamlet_res.markdown.contains("Dismas 武器升 Lv3"));
    assert_eq!(hamlet_res.data["deferred_or_skipped"][0]["action_id"], "upgrade_weapon:2:2");

    // Fallback tier note check (must display high-risk zero-provision warning AND non-empty reference list).
    bundle.plan_state.plan.quest_recommendations[0].recommended_provision_tier = "fallback".into();
    let fb_md = render_inspect(&bundle, "route", Some("1"))?.markdown;
    assert!(fb_md.contains("推荐：应急零补给"), "got:\n{fb_md}");
    assert!(fb_md.contains("零补给应急探荒"), "got:\n{fb_md}");
    assert!(fb_md.contains("省钱档保底"), "fallback must render non-empty reference items:\n{fb_md}");
    Ok(())
}
