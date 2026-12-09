use anyhow::Result;
use dd1_model::{
    AppConfig, BudgetBreakdown, BudgetSummary, BuildingSnapshot, CalcRequest, CalcResponse,
    ChecklistItem, ChecklistMatcher, CurioDef, CurioRecommendation, GameData, HamletAdvice,
    HeroManagementAdvice, HeroQuirk, HeroSnapshot, HorizonWarning, PartyMemberPlan, ProvisionPlan,
    ProvisionPlanSet, QuestRecommendation, QuestSnapshot, RiskMode, RoutePhysicsMetrics,
    SaveSnapshot, Wallet, SCHEMA_VERSION,
};
use dd1_server::{
    ensure_gamedata, ensure_week_history, load_app_config, load_history, load_snapshot_with_retry,
    render_brief, render_inspect, render_plan_summary, save_app_config, sync_plan_state,
    AdvisorBundle, AdvisorRuntime, AppState, PlanCalculator, PlanSyncParams, PlanSyncReason,
    ResolvedConfig, RuntimeOverrides,
};
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

type TestResult = Result<(), Box<dyn std::error::Error>>;

struct MockCalculator {
    calls: AtomicUsize,
    last_history_weeks: Mutex<Vec<u32>>,
}

impl MockCalculator {
    fn new() -> Self {
        Self {
            calls: AtomicUsize::new(0),
            last_history_weeks: Mutex::new(Vec::new()),
        }
    }

    fn call_count(&self) -> usize {
        self.calls.load(Ordering::SeqCst)
    }
}

impl PlanCalculator for MockCalculator {
    fn calculate(&self, req: &CalcRequest) -> Result<CalcResponse> {
        let idx = self.calls.fetch_add(1, Ordering::SeqCst) + 1;
        if let Ok(mut guard) = self.last_history_weeks.lock() {
            *guard = req.history.iter().map(|h| h.week).collect();
        }
        Ok(mock_calc_response(req.snapshot.week, idx))
    }
}

fn mock_calc_response(week: u32, seq: usize) -> CalcResponse {
    CalcResponse {
        schema_version: SCHEMA_VERSION,
        week,
        plan_id: format!("w{week}-mock{seq}"),
        generated_at: "2026-12-07T17:30:00+08:00".to_owned(),
        budget_summary: BudgetSummary {
            starting_gold: 10000,
            planned_spend: 2000,
            remaining_gold: 8000,
            fiscal_stage: "ample".into(),
            fiscal_stage_zh: "宽裕".into(),
            breakdown: BudgetBreakdown {
                skills_gear: 0,
                sanitarium_stress: 1000,
                nomad_trinkets: 0,
                provisions: 1000,
            },
            ..Default::default()
        },
        checklist: vec![
            checklist_item(
                "act_recruit",
                1,
                "招募强盗",
                ChecklistMatcher::RecruitHero { guid: 9 },
            ),
            checklist_item(
                "act_upgrade",
                2,
                "升级马车网络",
                ChecklistMatcher::BuildingUpgrade {
                    building: "stage_coach".into(),
                    tree: "numrecruits".into(),
                    min_level: 1,
                },
            ),
            checklist_item(
                "act_relief",
                3,
                "十字军减压",
                ChecklistMatcher::StressRelief {
                    guid: 1,
                    expected_activity: None,
                },
            ),
            checklist_item(
                "act_dismiss",
                4,
                "解雇高压新人",
                ChecklistMatcher::DismissHero { guid: 8 },
            ),
            checklist_item(
                "act_trinket",
                5,
                "装备抗毒挂坠",
                ChecklistMatcher::EquipTrinket {
                    guid: 1,
                    trinket_id: "blight_charm".into(),
                },
            ),
            checklist_item(
                "act_skill",
                6,
                "解锁圣枪冲锋",
                ChecklistMatcher::UnlockSkill {
                    guid: 1,
                    skill_id: "holy_lance".into(),
                },
            ),
            checklist_item(
                "act_embark",
                7,
                "出征遗迹短本",
                ChecklistMatcher::EmbarkQuest {
                    quest_id: "q1".into(),
                },
            ),
        ],
        quest_recommendations: vec![QuestRecommendation {
            rank: 1,
            strategy_role: "steady_progress".into(),
            strategy_label_zh: "稳健推进".into(),
            quest_index: 1,
            quest_id: "q1".into(),
            dungeon: "crypts".into(),
            dungeon_name_zh: "遗迹".into(),
            difficulty: 1,
            length: 1,
            quest_type: "cleanse".into(),
            risk_level: "low".into(),
            summary: "短本低风险且奖励地契与优质饰品".into(),
            physics_metrics: RoutePhysicsMetrics {
                t1_suppression_pct: 85.0,
                affliction_risk_pct: 4.0,
                deaths_door_risk_pct: 0.0,
                expected_net_cashflow: 2800,
                torch_strategy: "radiant".into(),
                expected_gross_loot: 4500,
                expected_provision_cost: 1000,
                expected_repair_cost: 700,
                expected_deaths: 0.0,
            },
            party: vec![PartyMemberPlan {
                position: 1,
                hero_guid: 1,
                name: "Reynauld".into(),
                hero_class: "crusader".into(),
                class_name_zh: "十字军".into(),
                is_recruit_from_coach: false,
                recommended_skills: Vec::new(),
                recommended_trinkets: Vec::new(),
                role_note: "前排主坦".into(),
            }],
            provisions: ProvisionPlanSet {
                steady_plan: ProvisionPlan {
                    total_cost: 1000,
                    items: Vec::new(),
                },
                budget_plan: ProvisionPlan {
                    total_cost: 700,
                    items: Vec::new(),
                },
                ..Default::default()
            },
            ..Default::default()
        }],
        hamlet_advice: HamletAdvice::default(),
        hero_quirk_highlights: BTreeMap::new(),
        warnings: Vec::new(),
    }
}

fn checklist_item(
    id: &str,
    priority: u32,
    title: &str,
    matcher: ChecklistMatcher,
) -> ChecklistItem {
    ChecklistItem {
        id: id.to_owned(),
        action_id: None,
        category: "test".to_owned(),
        priority,
        title: title.to_owned(),
        reason: "测试原因".to_owned(),
        cost_gold: 0,
        cost_heirlooms: BTreeMap::new(),
        matcher,
        completed: false,
    }
}

fn sample_snapshot(week: u32) -> SaveSnapshot {
    SaveSnapshot {
        estate_name: "极暗".into(),
        game_mode: "base".into(),
        week,
        in_raid: false,
        total_quests_finished: 2,
        wallet: Wallet {
            gold: 11065,
            bust: 10,
            portrait: 10,
            deed: 10,
            crest: 24,
            ..Default::default()
        },
        buildings: vec![BuildingSnapshot {
            id: "stage_coach".into(),
            name_zh: "驿站马车".into(),
            unlocked: true,
            unlock_hint: String::new(),
            upgrades: BTreeMap::from([("numrecruits".into(), 0)]),
        }],
        roster: vec![
            HeroSnapshot {
                guid: 1,
                name: "Reynauld".into(),
                hero_class: "crusader".into(),
                class_name_zh: "十字军".into(),
                resolve_level: 1,
                status: "available".into(),
                hp: 33.0,
                max_hp: 33.0,
                stress: 84.0,
                unlocked_combat_skills: vec!["smite".into()],
                selected_combat_skills: vec!["smite".into()],
                quirks: vec![HeroQuirk {
                    id: "kleptomaniac".into(),
                    name_zh: "盗窃癖".into(),
                    is_positive: false,
                    is_disease: false,
                    is_locked: false,
                    is_new: false,
                }],
                ..Default::default()
            },
            HeroSnapshot {
                guid: 8,
                name: "Monet".into(),
                hero_class: "highwayman".into(),
                class_name_zh: "强盗".into(),
                resolve_level: 0,
                status: "available".into(),
                hp: 23.0,
                max_hp: 23.0,
                stress: 91.0,
                ..Default::default()
            },
        ],
        quests: vec![QuestSnapshot {
            index: 1,
            id: "q1".into(),
            dungeon: "crypts".into(),
            dungeon_name_zh: "遗迹".into(),
            quest_type: "cleanse".into(),
            difficulty: 1,
            length: 1,
            resolve_xp: 2,
            ..Default::default()
        }],
        ..Default::default()
    }
}

fn unique_temp_dir(tag: &str) -> PathBuf {
    let mut dir = std::env::temp_dir();
    dir.push(format!("dd1_server_rt_{tag}_{}", std::process::id()));
    let _ = fs::remove_dir_all(&dir);
    dir
}

fn create_minimal_game_dir(root: &Path) -> std::io::Result<()> {
    fs::create_dir_all(root.join("shared"))?;
    fs::write(
        root.join("shared").join("rules.json"),
        r#"{"cutoffAlwaysHit": 0.95, "initiative_base": 8}"#,
    )
}

#[test]
fn config_roundtrip_and_gamedata_fingerprint_cache() -> TestResult {
    let tmp = unique_temp_dir("cfg_cache");
    let data_dir = tmp.join("data");
    let game_dir = tmp.join("game");
    create_minimal_game_dir(&game_dir)?;

    let cfg = AppConfig {
        game_dir: Some(game_dir.clone()),
        save_dir: None,
        profile_slot: Some("profile_0".into()),
        port: 19001,
        risk_preference: RiskMode::Steady,
    };
    save_app_config(&data_dir, &cfg)?;
    let loaded_cfg = load_app_config(&data_dir)?;
    assert_eq!(loaded_cfg, cfg);

    let gd_path = data_dir.join("gamedata.json");
    let first = ensure_gamedata(&game_dir, &gd_path, false)?;
    assert!(first.rebuilt);
    assert!(gd_path.is_file());

    let second = ensure_gamedata(&game_dir, &gd_path, false)?;
    assert!(!second.rebuilt, "identical game_fingerprint must hit cache");
    assert_eq!(
        second.gamedata.game_fingerprint,
        first.gamedata.game_fingerprint
    );

    let forced = ensure_gamedata(&game_dir, &gd_path, true)?;
    assert!(forced.rebuilt, "force_rescan must rebuild gamedata");

    fs::remove_dir_all(&tmp)?;
    Ok(())
}

#[test]
fn resilient_save_reader_retries_torn_write_and_recovers() -> TestResult {
    let tmp = unique_temp_dir("resilient_read");
    let save_dir = tmp.join("profile_0");
    fs::create_dir_all(&save_dir)?;
    let game_file = save_dir.join("persist.game.json");

    // Start with a truncated binary buffer (invalid DSON header).
    fs::write(&game_file, [0x01u8, 0xb1, 0x00, 0x00, 0x00])?;

    let valid_json =
        r#"{"version":2,"data":{"estatename":"恢复庄园","game_mode":"base","inraid":false}}"#;
    let writer_path = game_file.clone();
    let handle = thread::spawn(move || {
        thread::sleep(Duration::from_millis(35));
        let _ = fs::write(writer_path, valid_json);
    });

    let gd = GameData::default();
    let (snap, fp) = load_snapshot_with_retry(&save_dir, &gd, 4, Duration::from_millis(40))?;
    let _ = handle.join();
    assert_eq!(snap.estate_name, "恢复庄园");
    assert_eq!(fp.len(), 32);

    // Permanently corrupt DSON must fail cleanly after retries without panicking.
    fs::write(&game_file, [0xdeu8, 0xad, 0xbe, 0xef, 0x00])?;
    let err = load_snapshot_with_retry(&save_dir, &gd, 1, Duration::from_millis(10));
    assert!(err.is_err());

    fs::remove_dir_all(&tmp)?;
    Ok(())
}

#[test]
fn eyes_vs_brain_plan_state_machine_and_history_snapshots() -> TestResult {
    let tmp = unique_temp_dir("plan_state");
    let data_dir = tmp.join("data");
    let plan_path = data_dir.join("plan_state.json");
    let gd_path = data_dir.join("gamedata.json");
    let hist_dir = data_dir.join("history");

    let calc = Arc::new(MockCalculator::new());
    let mut snap = sample_snapshot(3);

    // Record Week 3 history once; second call must be a no-op.
    assert!(ensure_week_history(&hist_dir, &snap)?);
    assert!(!ensure_week_history(&hist_dir, &snap)?);
    assert!(hist_dir.join("week_003.json").is_file());
    let history = load_history(&hist_dir)?;
    assert_eq!(history.len(), 1);
    assert_eq!(history[0].week, 3);

    // Initial sync calls Python once and locks Week 3.
    let out1 = sync_plan_state(
        &PlanSyncParams {
            plan_state_path: &plan_path,
            gamedata_path: &gd_path,
            profile_key: "profile_0_test",
            game_fingerprint: "gd_fp_v1",
            snapshot: &snap,
            save_fingerprint: "fp_w3_a",
            history: &history,
            default_risk_mode: RiskMode::Balanced,
            requested_risk_mode: None,
            force_replan: false,
        },
        calc.as_ref(),
    )?;
    assert!(out1.recalculated);
    assert_eq!(out1.reason, PlanSyncReason::Initial);
    assert_eq!(calc.call_count(), 1);
    assert!(out1.state.plan.checklist.iter().all(|c| !c.completed));

    // Mutate snapshot to complete ALL 7 matcher types within Week 3.
    snap.buildings[0].upgrades.insert("numrecruits".into(), 1);
    snap.roster[0].status = "staffed".into();
    snap.roster[0].building_name = "abbey".into();
    snap.roster[0].trinkets.push("blight_charm".into());
    snap.roster[0]
        .unlocked_combat_skills
        .push("holy_lance".into());
    snap.roster.retain(|h| h.guid != 8);
    snap.roster.push(HeroSnapshot {
        guid: 9,
        name: "Pamela".into(),
        hero_class: "highwayman".into(),
        class_name_zh: "强盗".into(),
        status: "available".into(),
        ..Default::default()
    });
    snap.in_raid = true;

    // Second sync MUST hit cache (0 Python calls) and auto-check all 7 checklist items!
    let out2 = sync_plan_state(
        &PlanSyncParams {
            plan_state_path: &plan_path,
            gamedata_path: &gd_path,
            profile_key: "profile_0_test",
            game_fingerprint: "gd_fp_v1",
            snapshot: &snap,
            save_fingerprint: "fp_w3_b",
            history: &history,
            default_risk_mode: RiskMode::Balanced,
            requested_risk_mode: None,
            force_replan: false,
        },
        calc.as_ref(),
    )?;
    assert!(!out2.recalculated);
    assert_eq!(out2.reason, PlanSyncReason::CacheHit);
    assert_eq!(
        calc.call_count(),
        1,
        "same-week save change must NOT invoke Python"
    );
    assert_eq!(out2.state.plan.plan_id, out1.state.plan.plan_id);
    assert!(
        out2.state.plan.checklist.iter().all(|c| c.completed),
        "all 7 checklist matcher types must auto-check: {:?}",
        out2.state.plan.checklist
    );

    // Switching risk_mode recalculates.
    let out3 = sync_plan_state(
        &PlanSyncParams {
            plan_state_path: &plan_path,
            gamedata_path: &gd_path,
            profile_key: "profile_0_test",
            game_fingerprint: "gd_fp_v1",
            snapshot: &snap,
            save_fingerprint: "fp_w3_b",
            history: &history,
            default_risk_mode: RiskMode::Balanced,
            requested_risk_mode: Some(RiskMode::Steady),
            force_replan: false,
        },
        calc.as_ref(),
    )?;
    assert!(out3.recalculated);
    assert_eq!(out3.reason, PlanSyncReason::RiskModeChanged);
    assert_eq!(calc.call_count(), 2);

    // Manual replan recalculates.
    let out4 = sync_plan_state(
        &PlanSyncParams {
            plan_state_path: &plan_path,
            gamedata_path: &gd_path,
            profile_key: "profile_0_test",
            game_fingerprint: "gd_fp_v1",
            snapshot: &snap,
            save_fingerprint: "fp_w3_b",
            history: &history,
            default_risk_mode: RiskMode::Balanced,
            requested_risk_mode: None,
            force_replan: true,
        },
        calc.as_ref(),
    )?;
    assert!(out4.recalculated);
    assert_eq!(out4.reason, PlanSyncReason::ManualReplan);
    assert_eq!(calc.call_count(), 3);

    // Advancing to Week 4 creates week_004.json, recalculates, and passes ONLY prior week [3] to Python.
    snap.week = 4;
    assert!(ensure_week_history(&hist_dir, &snap)?);
    let hist_w4 = load_history(&hist_dir)?;
    assert_eq!(hist_w4.len(), 2);
    let out5 = sync_plan_state(
        &PlanSyncParams {
            plan_state_path: &plan_path,
            gamedata_path: &gd_path,
            profile_key: "profile_0_test",
            game_fingerprint: "gd_fp_v1",
            snapshot: &snap,
            save_fingerprint: "fp_w4_a",
            history: &hist_w4,
            default_risk_mode: RiskMode::Balanced,
            requested_risk_mode: None,
            force_replan: false,
        },
        calc.as_ref(),
    )?;
    assert!(out5.recalculated);
    assert_eq!(out5.reason, PlanSyncReason::NewWeek);
    assert_eq!(calc.call_count(), 4);
    let passed_weeks = calc
        .last_history_weeks
        .lock()
        .map_err(|e| e.to_string())?
        .clone();
    assert_eq!(
        passed_weeks,
        vec![3],
        "Python must receive strictly prior weeks"
    );

    fs::remove_dir_all(&tmp)?;
    Ok(())
}

#[test]
fn brief_is_compact_and_inspect_covers_all_kinds() -> TestResult {
    let mut gd = GameData::default();
    gd.curios.insert(
        "alchemy_table".into(),
        CurioDef {
            id: "alchemy_table".into(),
            display_name: "Alchemy Table".into(),
            name_zh: "炼金台".into(),
            region: "Ruins".into(),
            barehand_summary: "徒手喜忧参半".into(),
            recommended_interactions: vec![CurioRecommendation {
                item_id: "medicinal_herbs".into(),
                item_name_zh: "药草".into(),
                effect_summary: "稳定战利品（B×2）".into(),
            }],
            ..Default::default()
        },
    );

    let snap = sample_snapshot(3);
    let plan = mock_calc_response(3, 1);
    let cfg = ResolvedConfig::resolve(&RuntimeOverrides::default())?;
    let bundle = AdvisorBundle {
        config: cfg,
        gamedata: Arc::new(gd),
        snapshot: snap,
        save_fingerprint: "fp".into(),
        plan_state: dd1_model::PlanState {
            schema_version: SCHEMA_VERSION,
            week: 3,
            risk_mode: RiskMode::Balanced,
            locked_at: "2026-12-07T17:30:00+08:00".into(),
            last_synced_at: "2026-12-07T17:30:00+08:00".into(),
            save_fingerprint: "fp".into(),
            profile_key: String::new(),
            game_fingerprint: String::new(),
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

    let brief = render_brief(&bundle);
    assert!(!brief.contains("{?"));
    assert!(brief.contains("极暗"));
    assert!(brief.contains("第3周"));
    assert!(brief.contains("Reynauld"));
    assert!(
        brief.chars().count() < 600,
        "brief too long: {}",
        brief.chars().count()
    );

    assert!(render_inspect(&bundle, "hero", Some("1"))?
        .markdown
        .contains("Reynauld"));
    assert!(render_inspect(&bundle, "quest", Some("1"))?
        .markdown
        .contains("遗迹"));
    assert!(render_inspect(&bundle, "route", Some("1"))?
        .markdown
        .contains("推荐路线 #1"));
    assert!(render_inspect(&bundle, "plan", Some("1"))?
        .markdown
        .contains("推荐路线 #1"));
    assert!(render_inspect(&bundle, "curio", Some("crypts"))?
        .markdown
        .contains("炼金台"));
    assert!(render_inspect(&bundle, "curio", Some("遗迹"))?
        .markdown
        .contains("炼金台"));
    assert!(render_inspect(&bundle, "unknown", None)?
        .markdown
        .contains("未知存档字段"));
    assert!(render_inspect(&bundle, "hero", Some("999")).is_err());
    assert!(render_inspect(&bundle, "bogus", Some("1")).is_err());
    Ok(())
}

#[test]
fn persist_risk_preference_toggles_back_and_preserves_manual_edits() -> TestResult {
    let tmp = unique_temp_dir("risk_persist");
    let game_dir = tmp.join("game");
    let save_dir = tmp.join("save").join("profile_0");
    let data_dir = tmp.join("data");
    create_minimal_game_dir(&game_dir)?;
    fs::create_dir_all(&save_dir)?;
    fs::write(
        save_dir.join("persist.game.json"),
        r#"{"version":2,"data":{"estatename":"配置测试","game_mode":"base","inraid":false}}"#,
    )?;
    fs::write(
        save_dir.join("persist.campaign_log.json"),
        r#"{"version":2,"data":{"total_weeks":3}}"#,
    )?;
    fs::write(
        save_dir.join("persist.estate.json"),
        r#"{"version":34,"data":{"wallet":{"0":{"type":"gold","amount":5000}}}}"#,
    )?;
    fs::write(
        save_dir.join("persist.roster.json"),
        r#"{"version":1,"data":{"heroes":{}}}"#,
    )?;

    let initial_cfg = AppConfig {
        game_dir: Some(game_dir.clone()),
        save_dir: Some(save_dir.clone()),
        profile_slot: Some("profile_0".into()),
        port: 18420,
        risk_preference: RiskMode::Balanced,
    };
    save_app_config(&data_dir, &initial_cfg)?;

    let resolved = ResolvedConfig::resolve(&RuntimeOverrides {
        game_dir: Some(game_dir),
        save_dir: Some(save_dir),
        data_dir: Some(data_dir.clone()),
        ..Default::default()
    })?;
    let runtime = AdvisorRuntime::with_calculator(resolved, Arc::new(MockCalculator::new()));

    // User manually edits port in config.json after startup
    let mut manual = load_app_config(&data_dir)?;
    manual.port = 19999;
    save_app_config(&data_dir, &manual)?;

    // Switch Balanced -> Steady: must persist Steady AND preserve manual port=19999
    let _ = runtime.load_bundle(true, Some(RiskMode::Steady), false)?;
    let after_steady = load_app_config(&data_dir)?;
    assert_eq!(after_steady.risk_preference, RiskMode::Steady);
    assert_eq!(after_steady.port, 19999);

    // Switch Steady -> Balanced: must read latest disk config and write Balanced back!
    let _ = runtime.load_bundle(true, Some(RiskMode::Balanced), false)?;
    let after_balanced = load_app_config(&data_dir)?;
    assert_eq!(after_balanced.risk_preference, RiskMode::Balanced);
    assert_eq!(after_balanced.port, 19999);

    fs::remove_dir_all(&tmp)?;
    Ok(())
}

#[test]
fn snapshot_bundle_shares_arc_and_views_localize_all_enums() -> TestResult {
    let mut snap = sample_snapshot(3);
    snap.quests[0].goal_ids = vec!["battle_all_rooms".into()];

    let mut plan = mock_calc_response(3, 1);
    plan.hamlet_advice
        .hero_management
        .push(HeroManagementAdvice {
            guid: 1,
            name: "Reynauld".into(),
            action: "rest_or_dismiss_watch".into(),
            reason: "压力过高".into(),
            estimated_cost: 3000,
        });
    plan.hamlet_advice.horizon_warnings.push(HorizonWarning {
        horizon: "short_term".into(),
        severity: "warn".into(),
        title: "下局解锁公会".into(),
        detail: "预留肖像".into(),
    });

    let cfg = ResolvedConfig::resolve(&RuntimeOverrides::default())?;
    let gd = Arc::new(GameData::default());
    let bundle = AdvisorBundle {
        config: cfg.clone(),
        gamedata: Arc::clone(&gd),
        snapshot: snap,
        save_fingerprint: "fp".into(),
        plan_state: dd1_model::PlanState {
            schema_version: SCHEMA_VERSION,
            week: 3,
            risk_mode: RiskMode::Balanced,
            locked_at: "2026-12-07T17:30:00+08:00".into(),
            last_synced_at: "2026-12-07T17:30:00+08:00".into(),
            save_fingerprint: "fp".into(),
            profile_key: String::new(),
            game_fingerprint: String::new(),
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
    let runtime = Arc::new(AdvisorRuntime::with_calculator(
        cfg,
        Arc::new(MockCalculator::new()),
    ));
    let state = AppState::from_bundle(runtime, bundle);
    let b1 = state.try_snapshot_bundle()?;
    let b2 = state.try_snapshot_bundle()?;
    assert!(
        Arc::ptr_eq(&b1, &b2),
        "snapshot_bundle must be O(1) Arc clone"
    );
    assert!(Arc::ptr_eq(&b1.gamedata, &gd));

    let hero_md = render_inspect(&b1, "hero", Some("1"))?.markdown;
    assert!(hero_md.contains("状态：可出征"));
    assert!(hero_md.contains("[建议观望/换人]"));
    assert!(!hero_md.contains("available"));
    assert!(!hero_md.contains("rest_or_dismiss_watch"));

    let quest_md = render_inspect(&b1, "quest", Some("1"))?.markdown;
    assert!(quest_md.contains("类型：清理战斗"));
    assert!(quest_md.contains("目标：完成全部房间战斗"));
    assert!(!quest_md.contains("cleanse"));
    assert!(!quest_md.contains("battle_all_rooms"));

    let plan_md = render_plan_summary(&b1);
    assert!(plan_md.contains("预警 [近期]"));
    assert!(!plan_md.contains("[short_term]"));
    Ok(())
}
