use anyhow::{bail, Result};
use axum::body::Body;
use axum::http::{Method, Request, StatusCode};
use dd1_model::{
    AppConfig, BudgetBreakdown, BudgetSummary, BuildingSnapshot, CalcRequest, CalcResponse,
    ChecklistItem, ChecklistMatcher, DeferredAction, GameData, HamletAdvice, HeroQuirk,
    HeroSnapshot, PartyMemberPlan, PlanState, ProvisionPlan, ProvisionPlanSet, QuestRecommendation,
    QuestRewards, QuestSnapshot, RiskMode, RoutePhysicsMetrics, SaveSnapshot, ScenarioConstraints,
    Wallet, SCHEMA_VERSION,
};
use dd1_server::{
    build_router, compute_simulation_delta, detect_plan_stale_reason, load_app_config,
    load_plan_state, render_plan_summary, risk_mode_zh, save_app_config, AdvisorBundle,
    AdvisorRuntime, AppState, DaemonConfig, DaemonPythonCalcBridge, PlanCalculator, ResolvedConfig,
    RuntimeOverrides,
};
use http_body_util::BodyExt;
use serde_json::Value;
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::Arc;
use std::thread;
use std::time::Duration;
use tower::ServiceExt;

type TestResult = Result<(), Box<dyn std::error::Error>>;

fn project_root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .join("..")
}

fn real_gamedata_calc_path() -> PathBuf {
    project_root().join("data").join("gamedata_calc.json")
}

fn calc_dir() -> PathBuf {
    project_root().join("calc")
}

fn unique_temp_dir(tag: &str) -> Result<PathBuf> {
    static SEQ: AtomicUsize = AtomicUsize::new(0);
    let n = SEQ.fetch_add(1, Ordering::Relaxed);
    let dir =
        std::env::temp_dir().join(format!("dd1_sim_commit_{tag}_{}_{n}", std::process::id()));
    let _ = fs::remove_dir_all(&dir);
    fs::create_dir_all(&dir)?;
    Ok(dir)
}

fn setup_fake_env(root: &Path) -> std::io::Result<(PathBuf, PathBuf, PathBuf, PathBuf)> {
    let game_dir = root.join("game");
    let save_dir = root.join("save").join("profile_0");
    let data_dir = root.join("data");
    let web_dir = root.join("web_dist_missing");

    fs::create_dir_all(game_dir.join("shared"))?;
    fs::write(
        game_dir.join("shared").join("rules.json"),
        r#"{"cutoffAlwaysHit": 0.95, "initiative_base": 8}"#,
    )?;
    fs::create_dir_all(&save_dir)?;
    write_save_files(&save_dir, 3, false, 10_000)?;
    Ok((game_dir, save_dir, data_dir, web_dir))
}

fn write_save_files(save_dir: &Path, week: u32, in_raid: bool, gold: i64) -> std::io::Result<()> {
    fs::write(
        save_dir.join("persist.game.json"),
        format!(
            r#"{{"version":2,"data":{{"estatename":"沙盘庄园","game_mode":"base","inraid":{in_raid}}}}}"#
        ),
    )?;
    fs::write(
        save_dir.join("persist.campaign_log.json"),
        format!(r#"{{"version":2,"data":{{"total_weeks":{week}}}}}"#),
    )?;
    fs::write(
        save_dir.join("persist.estate.json"),
        format!(r#"{{"version":34,"data":{{"wallet":{{"0":{{"type":"gold","amount":{gold}}}}}}}}}"#),
    )?;
    fs::write(
        save_dir.join("persist.roster.json"),
        r#"{"version":1,"data":{"heroes":{}}}"#,
    )?;
    Ok(())
}

async fn send_json(
    router: &axum::Router,
    method: Method,
    uri: &str,
    body: &str,
) -> Result<(StatusCode, Value)> {
    let req = Request::builder()
        .method(method)
        .uri(uri)
        .header("content-type", "application/json")
        .body(Body::from(body.to_owned()))?;
    let resp = router.clone().oneshot(req).await?;
    let status = resp.status();
    let bytes = resp.into_body().collect().await?.to_bytes();
    let val: Value = serde_json::from_slice(&bytes)?;
    Ok((status, val))
}

struct ScenarioMockCalculator {
    calls: AtomicUsize,
    delay: Duration,
    fail_infeasible: AtomicBool,
    diverge_styles: bool,
}

impl ScenarioMockCalculator {
    fn new(delay: Duration, diverge_styles: bool) -> Self {
        Self {
            calls: AtomicUsize::new(0),
            delay,
            fail_infeasible: AtomicBool::new(false),
            diverge_styles,
        }
    }

    fn calls(&self) -> usize {
        self.calls.load(Ordering::SeqCst)
    }
}

impl PlanCalculator for ScenarioMockCalculator {
    fn calculate(&self, req: &CalcRequest) -> Result<CalcResponse> {
        let n = self.calls.fetch_add(1, Ordering::SeqCst) + 1;
        if !self.delay.is_zero() {
            thread::sleep(self.delay);
        }
        if self.fail_infeasible.load(Ordering::SeqCst) {
            bail!("Python 计算引擎业务错误：强制动作与最低补给超出当前可用金币，无法同时满足");
        }

        let c = req.constraints.clone().unwrap_or_default();
        let skip_town = c.skip_town_spending;
        let banned_stress = c.ban_actions.iter().any(|a| a == "stress_relief:7");
        let route_idx = c.pin_quest_index.unwrap_or(1);
        let floor = c.gold_reserve_floor.unwrap_or(1200);

        let mut checklist = Vec::new();
        let mut sanitarium_stress = 0u32;
        let mut skills_gear = 0u32;

        let coach_upgraded = req.snapshot.buildings.iter().any(|b| {
            b.id == "stage_coach" && b.upgrades.get("rostersize").copied().unwrap_or(0) >= 1
        });
        if !skip_town && !coach_upgraded && req.snapshot.buildings.iter().any(|b| b.id == "stage_coach") {
            checklist.push(ChecklistItem {
                id: "act_upgrade_stage_coach_rostersize_1".into(),
                action_id: Some("building_upgrade:stage_coach.rostersize:a".into()),
                category: "building".into(),
                priority: 0,
                title: "升级驿站马车：英雄兵舍（Lv 0 -> 1）".into(),
                reason: "扩充名册上限".into(),
                cost_gold: 0,
                cost_heirlooms: BTreeMap::new(),
                matcher: ChecklistMatcher::BuildingUpgrade {
                    building: "stage_coach".into(),
                    tree: "rostersize".into(),
                    min_level: 1,
                },
                completed: false,
            });
        }

        if !skip_town && !banned_stress && floor <= 5000 {
            sanitarium_stress = 1250;
            checklist.push(ChecklistItem {
                id: "act_relief_7".into(),
                action_id: Some("stress_relief:7".into()),
                category: "stress_relief".into(),
                priority: 1,
                title: "安排 昆切尔布斯 进入教堂（推荐冥想）休整".into(),
                reason: "解除折磨".into(),
                cost_gold: 1250,
                cost_heirlooms: BTreeMap::new(),
                matcher: ChecklistMatcher::StressRelief {
                    guid: 7,
                    expected_activity: None,
                },
                completed: false,
            });
        }

        if self.diverge_styles && !skip_town && req.risk_mode == RiskMode::Bold {
            skills_gear = 1500;
            checklist.push(ChecklistItem {
                id: "act_weapon_2_1".into(),
                action_id: Some("upgrade_weapon:2:1".into()),
                category: "weapon".into(),
                priority: 2,
                title: "铁匠铺锻造：Dismas 武器升至 Lv2".into(),
                reason: "激进强化输出".into(),
                cost_gold: 1500,
                cost_heirlooms: BTreeMap::new(),
                matcher: ChecklistMatcher::UpgradeWeapon {
                    guid: 2,
                    min_rank: 1,
                },
                completed: false,
            });
        }

        if c.pin_actions.iter().any(|a| a == "nomad_trinket:sun_ring") {
            checklist.push(ChecklistItem {
                id: "act_nomad_sun_ring".into(),
                action_id: Some("nomad_trinket:sun_ring".into()),
                category: "trinket".into(),
                priority: 3,
                title: "游牧民货车购买饰品【烈日戒指】".into(),
                reason: "强力输出装".into(),
                cost_gold: 2000,
                cost_heirlooms: BTreeMap::new(),
                matcher: ChecklistMatcher::BuyNomadTrinket {
                    trinket_id: "sun_ring".into(),
                    min_owned_total: 1,
                },
                completed: false,
            });
        }

        let nomad_trinkets = if c.pin_actions.iter().any(|a| a == "nomad_trinket:sun_ring") {
            2000
        } else {
            0
        };
        let prov = if route_idx == 2 { 1100 } else { 1500 };
        checklist.push(ChecklistItem {
            id: format!("act_embark_q{route_idx}"),
            action_id: None,
            category: "quest".into(),
            priority: 10,
            title: format!("采购补给并出发：遗迹（副本 #{route_idx}）"),
            reason: "出征".into(),
            cost_gold: i64::from(prov),
            cost_heirlooms: BTreeMap::new(),
            matcher: ChecklistMatcher::EmbarkQuest {
                quest_id: format!("q{route_idx}"),
            },
            completed: false,
        });

        let planned_spend = i64::from(skills_gear + sanitarium_stress + nomad_trinkets + prov);
        let starting_gold = req.snapshot.wallet.gold;
        let mut party_guids = vec![1u32, 2, 3, 4];
        if route_idx == 2 {
            party_guids = vec![2, 3, 4, 13];
        }
        let party: Vec<PartyMemberPlan> = party_guids
            .iter()
            .enumerate()
            .map(|(i, &guid)| PartyMemberPlan {
                position: (i + 1) as u8,
                hero_guid: guid,
                name: format!("Hero{guid}"),
                hero_class: "crusader".into(),
                class_name_zh: "十字军".into(),
                is_recruit_from_coach: guid == 13,
                ..Default::default()
            })
            .collect();

        let deferred = if banned_stress || floor > 5000 {
            vec![DeferredAction {
                action_id: "stress_relief:7".into(),
                title_zh: "昆切尔布斯教堂减压".into(),
                decision: "skip_budget_focus".into(),
                plain_reason_zh: "为保住现金底线顺延至下周".into(),
            }]
        } else {
            Vec::new()
        };

        Ok(CalcResponse {
            schema_version: SCHEMA_VERSION,
            week: req.snapshot.week,
            plan_id: format!("w{}-r{route_idx}-f{floor}-c{n}", req.snapshot.week),
            generated_at: "2026-12-09T22:00:00+08:00".into(),
            budget_summary: BudgetSummary {
                starting_gold,
                planned_spend,
                remaining_gold: starting_gold - planned_spend,
                fiscal_stage: "ample".into(),
                fiscal_stage_zh: "宽裕".into(),
                cash_buffer_target: floor,
                projected_net_cashflow: if route_idx == 2 { 3800 } else { 3200 },
                breakdown: BudgetBreakdown {
                    skills_gear,
                    sanitarium_stress,
                    nomad_trinkets,
                    provisions: prov,
                },
                deferred_or_skipped: deferred,
            },
            checklist,
            quest_recommendations: vec![QuestRecommendation {
                rank: 1,
                strategy_role: "steady_progress".into(),
                strategy_label_zh: "稳健推进".into(),
                quest_index: route_idx,
                quest_id: format!("q{route_idx}"),
                dungeon: if route_idx == 2 { "warrens".into() } else { "crypts".into() },
                dungeon_name_zh: if route_idx == 2 { "兽窟".into() } else { "遗迹".into() },
                difficulty: 1,
                length: 1,
                quest_type: "cleanse".into(),
                risk_level: "low".into(),
                summary: "模拟路线".into(),
                recommended_provision_tier: if floor >= 5000 { "budget".into() } else { "steady".into() },
                physics_metrics: RoutePhysicsMetrics {
                    t1_suppression_pct: if route_idx == 2 { 78.0 } else { 86.0 },
                    affliction_risk_pct: if route_idx == 2 { 9.0 } else { 4.0 },
                    deaths_door_risk_pct: if route_idx == 2 { 1.0 } else { 0.0 },
                    expected_net_cashflow: if route_idx == 2 { 3800 } else { 3200 },
                    torch_strategy: "radiant".into(),
                    expected_gross_loot: 6000,
                    expected_provision_cost: prov as i32,
                    expected_repair_cost: 900,
                    expected_deaths: 0.0,
                },
                party,
                provisions: ProvisionPlanSet {
                    steady_plan: ProvisionPlan { total_cost: 1500, items: Vec::new() },
                    budget_plan: ProvisionPlan { total_cost: 1100, items: Vec::new() },
                    ..Default::default()
                },
                ..Default::default()
            }],
            hamlet_advice: HamletAdvice::default(),
            hero_quirk_highlights: BTreeMap::new(),
            warnings: Vec::new(),
        })
    }
}

fn realistic_snapshot_for_real_daemon() -> SaveSnapshot {
    let mut s_cru = BTreeMap::new();
    for k in ["smite", "zealous_accusation", "stunning_blow", "inspiring_cry"] {
        s_cru.insert(k.to_owned(), 0);
    }
    let mut s_hwm = BTreeMap::new();
    for k in ["wicked_slice", "pistol_shot", "duelist_advance", "point_blank_shot"] {
        s_hwm.insert(k.to_owned(), 0);
    }
    let mut s_ves = BTreeMap::new();
    for k in ["judgement", "dazzling_light", "divine_grace", "gods_comfort"] {
        s_ves.insert(k.to_owned(), 0);
    }
    let mut s_pd = BTreeMap::new();
    for k in ["noxious_blast", "plague_grenade", "blinding_gas", "battlefield_medicine"] {
        s_pd.insert(k.to_owned(), 0);
    }
    let mk_hero = |guid: u32,
                   name: &str,
                   cls: &str,
                   cls_zh: &str,
                   stress: f32,
                   aff: Option<&str>,
                   skills: BTreeMap<String, u32>,
                   quirks: Vec<HeroQuirk>| HeroSnapshot {
        guid,
        name: name.into(),
        hero_class: cls.into(),
        class_name_zh: cls_zh.into(),
        resolve_level: 1,
        resolve_xp: 4,
        hp: 30.0,
        base_max_hp: 30.0,
        max_hp: 30.0,
        stress,
        status: "available".into(),
        affliction_type_id: aff.map(str::to_owned),
        selected_combat_skills: skills.keys().cloned().collect(),
        unlocked_combat_skills: skills.keys().cloned().collect(),
        combat_skill_levels: skills,
        quirks,
        ..Default::default()
    };

    SaveSnapshot {
        estate_name: "实盘沙盘庄园".into(),
        game_mode: "base".into(),
        week: 3,
        in_raid: false,
        total_quests_finished: 2,
        wallet: Wallet {
            gold: 11_065,
            bust: 10,
            portrait: 10,
            deed: 10,
            crest: 24,
            ..Default::default()
        },
        roster: vec![
            mk_hero(
                1,
                "Reynauld",
                "crusader",
                "十字军",
                84.0,
                None,
                s_cru,
                vec![HeroQuirk {
                    id: "kleptomaniac".into(),
                    name_zh: "盗窃癖".into(),
                    is_positive: false,
                    is_disease: false,
                    is_locked: false,
                    is_new: false,
                }],
            ),
            mk_hero(2, "Dismas", "highwayman", "强盗", 22.0, None, s_hwm.clone(), vec![]),
            mk_hero(3, "Junia", "vestal", "修女", 18.0, None, s_ves.clone(), vec![]),
            mk_hero(4, "Paracelsus", "plague_doctor", "瘟疫医生", 25.0, None, s_pd, vec![]),
            mk_hero(7, "昆切尔布斯", "vestal", "修女", 95.0, Some("abusive"), s_ves, vec![]),
        ],
        stage_coach_recruits: vec![mk_hero(13, "帕米拉", "highwayman", "强盗", 0.0, None, s_hwm, vec![])],
        buildings: vec![
            BuildingSnapshot {
                id: "stage_coach".into(),
                name_zh: "驿站马车".into(),
                unlocked: true,
                upgrades: BTreeMap::from([("numrecruits".into(), 0), ("rostersize".into(), 0)]),
                ..Default::default()
            },
            BuildingSnapshot { id: "abbey".into(), name_zh: "教堂".into(), unlocked: true, ..Default::default() },
            BuildingSnapshot { id: "tavern".into(), name_zh: "酒馆".into(), unlocked: true, ..Default::default() },
            BuildingSnapshot { id: "sanitarium".into(), name_zh: "疗养院".into(), unlocked: true, ..Default::default() },
        ],
        quests: vec![
            QuestSnapshot {
                index: 1,
                id: "q_crypts_1".into(),
                quest_type: "cleanse".into(),
                dungeon: "crypts".into(),
                dungeon_name_zh: "遗迹".into(),
                difficulty: 1,
                length: 1,
                resolve_xp: 2,
                rewards: QuestRewards {
                    gold: 4500,
                    heirlooms: BTreeMap::from([("deed".into(), 4), ("crest".into(), 6)]),
                    trinkets: Vec::new(),
                },
                ..Default::default()
            },
            QuestSnapshot {
                index: 2,
                id: "q_warrens_1".into(),
                quest_type: "explore".into(),
                dungeon: "warrens".into(),
                dungeon_name_zh: "兽窟".into(),
                difficulty: 1,
                length: 1,
                resolve_xp: 2,
                rewards: QuestRewards {
                    gold: 4000,
                    heirlooms: BTreeMap::from([("portrait".into(), 3), ("crest".into(), 6)]),
                    trinkets: Vec::new(),
                },
                ..Default::default()
            },
        ],
        ..Default::default()
    }
}

/// 1) `POST /api/simulate` performs ZERO disk writes and returns complete `SimulationDelta`
/// including `town_actions_unchanged`, `crowded_out_actions`, `added_actions`, and `zero_reserve_warning_zh`.
#[tokio::test]
async fn simulate_zero_disk_write_and_full_delta_contract() -> TestResult {
    let tmp = unique_temp_dir("zero_write_delta")?;
    let (game_dir, save_dir, data_dir, web_dir) = setup_fake_env(&tmp)?;
    let cfg = ResolvedConfig::resolve(&RuntimeOverrides {
        game_dir: Some(game_dir),
        save_dir: Some(save_dir),
        data_dir: Some(data_dir),
        web_dir: Some(web_dir),
        risk_preference: Some(RiskMode::Balanced),
        ..Default::default()
    })?;
    let plan_path = cfg.plan_state_path();
    let calc = Arc::new(ScenarioMockCalculator::new(Duration::ZERO, true));
    let runtime = Arc::new(AdvisorRuntime::with_calculator(cfg, calc.clone()));
    let state = AppState::bootstrap(runtime).await?;
    let router = build_router(state.clone());

    let before_bytes = fs::read(&plan_path)?;
    let before_mtime = fs::metadata(&plan_path)?.modified()?;
    let base_plan_id = state.try_snapshot_bundle()?.plan_state.plan.plan_id.clone();

    // 1a) Route-only switch: town actions unchanged, party & physics metrics differ.
    let (st, body) = send_json(
        &router,
        Method::POST,
        "/api/simulate",
        r#"{"constraints":{"pin_quest_index":2}}"#,
    )
    .await?;
    assert_eq!(st, StatusCode::OK);
    assert_eq!(body["schema_version"], SCHEMA_VERSION);
    assert_eq!(body["base_plan_id"], base_plan_id);
    assert_eq!(body["risk_mode"], "balanced");
    assert!(body["elapsed_ms"].is_u64());
    assert!(body["checklist_status"].is_array());
    assert!(body["hero_meta"].is_object());
    assert_eq!(body["delta"]["town_actions_unchanged"], true);
    assert_eq!(body["delta"]["t1_suppression_base"], 86.0);
    assert_eq!(body["delta"]["t1_suppression_sim"], 78.0);
    assert_eq!(body["delta"]["t1_suppression_delta"], -8.0);
    assert_eq!(body["delta"]["affliction_risk_delta"], 5.0);
    assert_eq!(body["delta"]["deaths_door_risk_delta"], 1.0);
    assert_eq!(body["delta"]["expected_net_cashflow_delta"], 600);
    assert_eq!(body["delta"]["party_added_guids"], serde_json::json!([13]));
    assert_eq!(body["delta"]["party_removed_guids"], serde_json::json!([1]));
    assert!(body["delta"]["zero_reserve_warning_zh"].is_null());

    // 1b) Crowd out stress_relief + add nomad purchase + gold_reserve_floor == 0 warning.
    let (st, body) = send_json(
        &router,
        Method::POST,
        "/api/simulate",
        r#"{"constraints":{"gold_reserve_floor":0,"ban_actions":["stress_relief:7"],"pin_actions":["nomad_trinket:sun_ring"]}}"#,
    )
    .await?;
    assert_eq!(st, StatusCode::OK);
    assert_eq!(body["delta"]["town_actions_unchanged"], false);
    assert_eq!(body["delta"]["crowded_out_actions"][0]["action_id"], "stress_relief:7");
    assert_eq!(body["delta"]["crowded_out_actions"][0]["gold_cost"], 1250);
    assert_eq!(body["delta"]["added_actions"][0]["action_id"], "nomad_trinket:sun_ring");
    assert_eq!(
        body["delta"]["zero_reserve_warning_zh"],
        "出发前现金将花光，撤退无补给垫底"
    );

    // Zero disk writes verified byte-for-byte & mtime-wise!
    assert_eq!(fs::read(&plan_path)?, before_bytes);
    assert_eq!(fs::metadata(&plan_path)?.modified()?, before_mtime);
    assert_eq!(state.try_snapshot_bundle()?.plan_state.plan.plan_id, base_plan_id);

    // 1c) Uninitialized AppState returns 503.
    let pending_router = build_router(AppState::initializing(Arc::clone(state.runtime())));
    let (st, _) = send_json(&pending_router, Method::POST, "/api/simulate", "{}").await?;
    assert_eq!(st, StatusCode::SERVICE_UNAVAILABLE);

    fs::remove_dir_all(&tmp)?;
    Ok(())
}

/// 2) Real `data/gamedata_calc.json` + live `DaemonPythonCalcBridge`:
/// `skip_town_spending: true` yields 0 non-provision spend, and real Python `INFEASIBLE`/conflict
/// maps to HTTP `400 Bad Request` while keeping the healthy Daemon alive (same PID).
#[tokio::test]
async fn real_daemon_skip_town_spending_and_infeasible_conflict_400() -> TestResult {
    let gd_calc_path = real_gamedata_calc_path();
    if !gd_calc_path.is_file() {
        return Ok(());
    }
    let tmp = unique_temp_dir("real_daemon_sim")?;
    let data_dir = tmp.join("data");
    fs::create_dir_all(&data_dir)?;
    fs::copy(&gd_calc_path, data_dir.join("gamedata_calc.json"))?;

    let gamedata: GameData = dd1_model::read_json_file(&gd_calc_path)?;
    let cfg = ResolvedConfig::resolve(&RuntimeOverrides {
        data_dir: Some(data_dir),
        calc_dir: Some(calc_dir()),
        risk_preference: Some(RiskMode::Balanced),
        ..Default::default()
    })?;
    let daemon = Arc::new(DaemonPythonCalcBridge::with_config(DaemonConfig::new(calc_dir())));
    let runtime = Arc::new(AdvisorRuntime::with_calculator(cfg.clone(), daemon.clone()));
    let snap = realistic_snapshot_for_real_daemon();
    let base_req = CalcRequest {
        schema_version: SCHEMA_VERSION,
        seed: 20261209,
        risk_mode: RiskMode::Balanced,
        gamedata_path: cfg.gamedata_calc_path().to_string_lossy().into_owned(),
        snapshot: snap.clone(),
        history: Vec::new(),
        constraints: None,
    };
    let base_plan = daemon.calculate(&base_req)?;
    let pid_before = daemon.active_pid();
    assert!(pid_before.is_some(), "real daemon should be active");

    let bundle = AdvisorBundle {
        config: cfg,
        gamedata: Arc::new(gamedata),
        snapshot: snap,
        save_fingerprint: "real_daemon_fp_w3".into(),
        plan_state: PlanState {
            schema_version: SCHEMA_VERSION,
            week: 3,
            risk_mode: RiskMode::Balanced,
            locked_at: "2026-12-09T22:00:00+08:00".into(),
            last_synced_at: "2026-12-09T22:00:00+08:00".into(),
            save_fingerprint: "real_daemon_fp_w3".into(),
            profile_key: "p0".into(),
            game_fingerprint: "real_fp".into(),
            planned_in_raid: false,
            active_constraints: None,
            plan_stale_reason: None,
            plan: base_plan,
            manual_overrides: BTreeMap::new(),
        },
        plan_state_stamp: None,
        history: Vec::new(),
        last_sync_recalculated: true,
        last_sync_reason: "initial".into(),
    };
    let router = build_router(AppState::from_bundle(runtime, bundle));

    // 2a) skip_town_spending: true -> 200 OK & 0 non-provision spending.
    let (st, body) = send_json(
        &router,
        Method::POST,
        "/api/simulate",
        r#"{"constraints":{"skip_town_spending":true}}"#,
    )
    .await?;
    assert_eq!(st, StatusCode::OK, "skip_town_spending response: {body}");
    assert_eq!(body["constraints"]["skip_town_spending"], true);
    let bd = &body["simulated_plan"]["budget_summary"]["breakdown"];
    assert_eq!(bd["skills_gear"], 0);
    assert_eq!(bd["sanitarium_stress"], 0);
    assert_eq!(bd["nomad_trinkets"], 0);
    assert_eq!(
        body["simulated_plan"]["budget_summary"]["planned_spend"],
        bd["provisions"]
    );
    let summary = body["delta"]["summary_zh"].as_str().unwrap_or_default();
    assert!(!summary.contains("CVaR") && !summary.contains("/100"));

    // 2b) Snapshot-dependent impossible constraint -> 400 Bad Request, healthy daemon survives!
    let (st, err_body) = send_json(
        &router,
        Method::POST,
        "/api/simulate",
        r#"{"constraints":{"pin_quest_index":999}}"#,
    )
    .await?;
    assert_eq!(st, StatusCode::BAD_REQUEST, "expected 400, got: {err_body}");
    assert!(err_body["error"].as_str().is_some_and(|s| s.contains("999")));
    assert_eq!(daemon.active_pid(), pid_before, "400 business error must not kill daemon");
    assert_eq!(daemon.worker_mode(), "daemon");

    // 2c) Concurrent burst against real Daemon: zero worker restarts, zero circuit trips!
    let futs = [1u32, 2, 1, 2].into_iter().map(|qidx| {
        let r = router.clone();
        async move {
            send_json(
                &r,
                Method::POST,
                "/api/simulate",
                &format!(r#"{{"constraints":{{"pin_quest_index":{qidx}}}}}"#),
            )
            .await
        }
    });
    let results = futures_join_all(futs).await;
    let ok_cnt = results.iter().filter(|r| matches!(r, Ok((StatusCode::OK, _)))).count();
    let bad_cnt = results
        .iter()
        .filter(|r| !matches!(r, Ok((StatusCode::OK | StatusCode::CONFLICT, _))))
        .count();
    assert!(ok_cnt >= 1, "at least the latest simulate request must return 200 OK");
    assert_eq!(bad_cnt, 0, "all concurrent simulate requests must return 200 or 409");
    assert_eq!(daemon.active_pid(), pid_before, "concurrent simulate burst must NEVER kill daemon");
    assert_eq!(daemon.worker_mode(), "daemon");

    drop(router);
    fs::remove_dir_all(&tmp)?;
    Ok(())
}

/// 3) Static constraint conflicts return `400 Bad Request` immediately without invoking calculator.
#[tokio::test]
async fn static_constraint_conflicts_return_400_without_calling_calc() -> TestResult {
    let tmp = unique_temp_dir("static_400")?;
    let (game_dir, save_dir, data_dir, web_dir) = setup_fake_env(&tmp)?;
    let cfg = ResolvedConfig::resolve(&RuntimeOverrides {
        game_dir: Some(game_dir),
        save_dir: Some(save_dir),
        data_dir: Some(data_dir),
        web_dir: Some(web_dir),
        ..Default::default()
    })?;
    let calc = Arc::new(ScenarioMockCalculator::new(Duration::ZERO, false));
    let runtime = Arc::new(AdvisorRuntime::with_calculator(cfg, calc.clone()));
    let state = AppState::bootstrap(runtime).await?;
    let router = build_router(state);
    let calls_before = calc.calls();

    let bad_payloads = [
        r#"{"constraints":{"pin_heroes":[1,2],"ban_heroes":[2]}}"#,
        r#"{"constraints":{"pin_heroes":[1,2,3,4,5]}}"#,
        r#"{"constraints":{"pin_actions":["stress_relief:7"],"ban_actions":["stress_relief:7"]}}"#,
        r#"{"constraints":{"amortization_weeks":24.0}}"#,
        r#"{"constraints":{"hypothetical_exchanges":[{"from_type":"crest","to_type":"crest","count":1}]}}"#,
        r#"{not-valid-json"#,
    ];
    for payload in bad_payloads {
        let (st, body) = send_json(&router, Method::POST, "/api/simulate", payload).await?;
        assert_eq!(st, StatusCode::BAD_REQUEST, "payload {payload} -> {body}");
        assert!(body["error"].as_str().is_some_and(|s| !s.is_empty()));
    }
    assert_eq!(calc.calls(), calls_before, "static conflicts must never reach calculator");

    fs::remove_dir_all(&tmp)?;
    Ok(())
}

/// 4) Single-slot latest-wins concurrent stress test:
/// 6 simultaneous slow simulate requests -> only latest succeeds (`200`), all evicted queued
/// requests & superseded in-flight request get `409 Conflict`, and calculator runs at most twice!
#[tokio::test]
async fn single_slot_latest_wins_evicts_stale_and_runs_only_latest() -> TestResult {
    let tmp = unique_temp_dir("slot_stress")?;
    let (game_dir, save_dir, data_dir, web_dir) = setup_fake_env(&tmp)?;
    let cfg = ResolvedConfig::resolve(&RuntimeOverrides {
        game_dir: Some(game_dir),
        save_dir: Some(save_dir),
        data_dir: Some(data_dir),
        web_dir: Some(web_dir),
        ..Default::default()
    })?;
    let calc = Arc::new(ScenarioMockCalculator::new(Duration::from_millis(160), false));
    let runtime = Arc::new(AdvisorRuntime::with_calculator(cfg, calc.clone()));
    let state = AppState::bootstrap(runtime).await?;
    let router = build_router(state);
    let calls_before = calc.calls();

    let mut handles = Vec::new();
    for idx in 1..=6u32 {
        let r = router.clone();
        let floor = idx * 1000;
        handles.push(tokio::spawn(async move {
            send_json(
                &r,
                Method::POST,
                "/api/simulate",
                &format!(r#"{{"constraints":{{"gold_reserve_floor":{floor}}}}}"#),
            )
            .await
        }));
        // Stagger slightly so arrival order 1 -> 2 -> ... -> 6 is deterministic while #1 is in flight.
        tokio::time::sleep(Duration::from_millis(12)).await;
    }

    let mut outcomes = Vec::new();
    for h in handles {
        outcomes.push(h.await??);
    }

    let ok_indices: Vec<usize> = outcomes
        .iter()
        .enumerate()
        .filter(|(_, (st, _))| *st == StatusCode::OK)
        .map(|(i, _)| i)
        .collect();
    let conflict_cnt = outcomes.iter().filter(|(st, _)| *st == StatusCode::CONFLICT).count();
    assert_eq!(ok_indices, vec![5], "ONLY the latest request (#6) must win with 200 OK");
    assert_eq!(conflict_cnt, 5, "all 5 earlier requests must cleanly receive 409 Conflict");
    assert_eq!(outcomes[5].1["constraints"]["gold_reserve_floor"], 6000);
    let extra_calls = calc.calls() - calls_before;
    assert!(
        extra_calls <= 2,
        "slot queue=1 must execute at most 2 calcs (in-flight + latest), ran {extra_calls}"
    );

    fs::remove_dir_all(&tmp)?;
    Ok(())
}

/// 5) `POST /api/plan/commit` enforces `in_raid == true` & fingerprint mismatch -> `409`,
/// `INFEASIBLE` -> `400` (0 writes), authoritative commit -> persists `active_constraints` +
/// `risk_mode` into `plan_state.json` & `config.json`, and `replan`/`rescan` preserve `risk_mode`.
#[tokio::test]
async fn commit_plan_guards_409_400_persists_constraints_and_remembers_risk_mode() -> TestResult {
    let tmp = unique_temp_dir("commit_guard")?;
    let (game_dir, save_dir, data_dir, web_dir) = setup_fake_env(&tmp)?;
    save_app_config(
        &data_dir,
        &AppConfig {
            port: 19420,
            risk_preference: RiskMode::Balanced,
            ..Default::default()
        },
    )?;
    let cfg = ResolvedConfig::resolve(&RuntimeOverrides {
        game_dir: Some(game_dir),
        save_dir: Some(save_dir.clone()),
        data_dir: Some(data_dir.clone()),
        web_dir: Some(web_dir),
        ..Default::default()
    })?;
    let plan_path = cfg.plan_state_path();
    let calc = Arc::new(ScenarioMockCalculator::new(Duration::ZERO, true));
    let runtime = Arc::new(AdvisorRuntime::with_calculator(cfg, calc.clone()));
    let state = AppState::bootstrap(runtime).await?;
    let router = build_router(state.clone());

    // Root fallback endpoint lists all 3 new routes.
    let (st, root_info) = send_json(&router, Method::GET, "/", "").await?;
    assert_eq!(st, StatusCode::OK);
    let endpoints = root_info["endpoints"].to_string();
    for ep in ["POST /api/simulate", "POST /api/plan/commit", "GET /api/plan/style-diff"] {
        assert!(endpoints.contains(ep), "root endpoints missing {ep}: {endpoints}");
    }

    let fp = state.try_snapshot_bundle()?.save_fingerprint.clone();
    let before_plan_bytes = fs::read(&plan_path)?;

    // 5a) Stale fingerprint -> 409 Conflict.
    let (st, _) = send_json(
        &router,
        Method::POST,
        "/api/plan/commit",
        r#"{"expected_save_fingerprint":"stale_fp","constraints":{}}"#,
    )
    .await?;
    assert_eq!(st, StatusCode::CONFLICT);
    assert_eq!(fs::read(&plan_path)?, before_plan_bytes);

    // 5b) in_raid == true on disk -> 409 Conflict.
    write_save_files(&save_dir, 3, true, 10_000)?;
    let (st, _) = send_json(
        &router,
        Method::POST,
        "/api/plan/commit",
        &format!(r#"{{"expected_save_fingerprint":"{fp}","constraints":{{}}}}"#),
    )
    .await?;
    assert_eq!(st, StatusCode::CONFLICT);

    // Restore town save; verify solver INFEASIBLE -> 400 Bad Request with 0 writes.
    write_save_files(&save_dir, 3, false, 10_000)?;
    calc.fail_infeasible.store(true, Ordering::SeqCst);
    let (st, err_body) = send_json(
        &router,
        Method::POST,
        "/api/plan/commit",
        &format!(r#"{{"expected_save_fingerprint":"{fp}","constraints":{{"gold_reserve_floor":9999}}}}"#),
    )
    .await?;
    assert_eq!(st, StatusCode::BAD_REQUEST, "expected 400: {err_body}");
    assert_eq!(fs::read(&plan_path)?, before_plan_bytes);
    calc.fail_infeasible.store(false, Ordering::SeqCst);

    // 5c) Valid authoritative commit -> 200 OK, persists normalized constraints + risk_mode=bold.
    let (st, committed) = send_json(
        &router,
        Method::POST,
        "/api/plan/commit",
        &format!(
            r#"{{"expected_save_fingerprint":"{fp}","risk_mode":"bold","constraints":{{"pin_heroes":[2,1],"skip_town_spending":true,"gold_reserve_floor":5000}}}}"#
        ),
    )
    .await?;
    assert_eq!(st, StatusCode::OK, "commit response: {committed}");
    assert_eq!(committed["recalculated"], true);
    assert_eq!(committed["sync_reason"], "whatif_commit");
    assert_eq!(committed["risk_mode"], "bold");
    assert_eq!(committed["active_constraints"]["pin_heroes"], serde_json::json!([1, 2]));
    assert_eq!(committed["active_constraints"]["skip_town_spending"], true);

    let on_disk = load_plan_state(&plan_path).ok_or("committed plan_state must load")?;
    assert_eq!(on_disk.risk_mode, RiskMode::Bold);
    assert!(on_disk.active_constraints.as_ref().is_some_and(|c| c.skip_town_spending));
    assert_eq!(load_app_config(&data_dir)?.risk_preference, RiskMode::Bold);

    // 5d) Manual replan (no risk_mode) & rescan preserve persisted `bold` (never reset to steady).
    let (st, replanned) = send_json(&router, Method::POST, "/api/replan", "{}").await?;
    assert_eq!(st, StatusCode::OK);
    assert_eq!(replanned["risk_mode"], "bold");
    assert!(replanned["active_constraints"].is_null());

    let (st, rescanned) = send_json(&router, Method::POST, "/api/rescan", "").await?;
    assert_eq!(st, StatusCode::OK);
    assert_eq!(rescanned["status"]["risk_mode"], "bold");

    fs::remove_dir_all(&tmp)?;
    Ok(())
}

/// 6) `GET /api/plan/style-diff`: lazy compute (only 2 extra calcs), 0 writes, second call hits
/// cache (0 extra calcs), commit invalidates cache, and zero-divergence sets `summary_zh = null`.
#[tokio::test]
async fn style_diff_lazy_caches_and_invalidates_after_commit() -> TestResult {
    let tmp = unique_temp_dir("style_diff")?;
    let (game_dir, save_dir, data_dir, web_dir) = setup_fake_env(&tmp)?;
    let cfg = ResolvedConfig::resolve(&RuntimeOverrides {
        game_dir: Some(game_dir),
        save_dir: Some(save_dir),
        data_dir: Some(data_dir),
        web_dir: Some(web_dir),
        risk_preference: Some(RiskMode::Balanced),
        ..Default::default()
    })?;
    let plan_path = cfg.plan_state_path();
    let calc = Arc::new(ScenarioMockCalculator::new(Duration::ZERO, true));
    let runtime = Arc::new(AdvisorRuntime::with_calculator(cfg, calc.clone()));
    let state = AppState::bootstrap(runtime).await?;
    let router = build_router(state.clone());

    let before_bytes = fs::read(&plan_path)?;
    let calls_before = calc.calls();

    // First call: computes only the other 2 styles.
    let (st, diff1) = send_json(&router, Method::GET, "/api/plan/style-diff", "").await?;
    assert_eq!(st, StatusCode::OK);
    assert_eq!(calc.calls() - calls_before, 2, "must reuse locked style and simulate only 2 others");
    assert_eq!(diff1["schema_version"], SCHEMA_VERSION);
    assert_eq!(diff1["has_divergence"], true);
    assert!(diff1["summary_zh"].as_str().is_some_and(|s| s.contains("激进")));
    let labels: Vec<&str> = diff1["styles"]
        .as_array()
        .ok_or("styles must be array")?
        .iter()
        .filter_map(|s| s["label_zh"].as_str())
        .collect();
    assert_eq!(labels, vec!["保守", "标准", "激进"]);
    assert_eq!(fs::read(&plan_path)?, before_bytes, "style-diff must perform 0 disk writes");

    // Second call: cache hit -> 0 extra calculator calls!
    let calls_after_first = calc.calls();
    let (st, diff2) = send_json(&router, Method::GET, "/api/plan/style-diff", "").await?;
    assert_eq!(st, StatusCode::OK);
    assert_eq!(diff1, diff2);
    assert_eq!(calc.calls(), calls_after_first, "second style-diff must hit memory cache");

    // Commit invalidates cache -> next call recomputes with new base_plan_id.
    let fp = state.try_snapshot_bundle()?.save_fingerprint.clone();
    let (st, _) = send_json(
        &router,
        Method::POST,
        "/api/plan/commit",
        &format!(r#"{{"expected_save_fingerprint":"{fp}","risk_mode":"bold","constraints":{{}}}}"#),
    )
    .await?;
    assert_eq!(st, StatusCode::OK);
    let calls_after_commit = calc.calls();
    let (st, diff3) = send_json(&router, Method::GET, "/api/plan/style-diff", "").await?;
    assert_eq!(st, StatusCode::OK);
    assert_ne!(diff3["base_plan_id"], diff1["base_plan_id"]);
    assert_eq!(calc.calls() - calls_after_commit, 2);

    // Zero-divergence scenario: has_divergence == false, summary_zh == null.
    let tmp_same = unique_temp_dir("style_diff_same")?;
    let (g2, s2, d2, w2) = setup_fake_env(&tmp_same)?;
    let cfg2 = ResolvedConfig::resolve(&RuntimeOverrides {
        game_dir: Some(g2),
        save_dir: Some(s2),
        data_dir: Some(d2),
        web_dir: Some(w2),
        ..Default::default()
    })?;
    let rt2 = Arc::new(AdvisorRuntime::with_calculator(
        cfg2,
        Arc::new(ScenarioMockCalculator::new(Duration::ZERO, false)),
    ));
    let router2 = build_router(AppState::bootstrap(rt2).await?);
    let (st, same_diff) = send_json(&router2, Method::GET, "/api/plan/style-diff", "").await?;
    assert_eq!(st, StatusCode::OK);
    assert_eq!(same_diff["has_divergence"], false);
    assert!(same_diff["summary_zh"].is_null());

    fs::remove_dir_all(&tmp)?;
    fs::remove_dir_all(&tmp_same)?;
    Ok(())
}

/// 7) `detect_plan_stale_reason`, `risk_mode_zh`, `render_plan_summary`, and `compute_simulation_delta`.
#[test]
fn stale_plan_detection_and_plain_chinese_labels_work() -> TestResult {
    assert_eq!(risk_mode_zh(RiskMode::Steady), "保守");
    assert_eq!(risk_mode_zh(RiskMode::Balanced), "标准");
    assert_eq!(risk_mode_zh(RiskMode::Bold), "激进");

    let mut snap = realistic_snapshot_for_real_daemon();
    let base_plan = ScenarioMockCalculator::new(Duration::ZERO, false).calculate(&CalcRequest {
        schema_version: SCHEMA_VERSION,
        seed: 42,
        risk_mode: RiskMode::Balanced,
        gamedata_path: String::new(),
        snapshot: snap.clone(),
        history: Vec::new(),
        constraints: None,
    })?;

    // Healthy snapshot -> None.
    assert!(detect_plan_stale_reason(&base_plan, &snap).is_none());

    // Hero #1 enters facility -> gentle stale notice.
    let mut staffed_snap = snap.clone();
    staffed_snap.roster[0].status = "staffed".into();
    let msg = detect_plan_stale_reason(&base_plan, &staffed_snap).ok_or("expected stale")?;
    assert!(msg.contains("设施"), "got: {msg}");

    // Insufficient gold for remaining unfinished checklist -> gentle stale notice.
    let mut poor_snap = snap.clone();
    poor_snap.wallet.gold = 500;
    let msg = detect_plan_stale_reason(&base_plan, &poor_snap).ok_or("expected stale")?;
    assert!(msg.contains("500 金"), "got: {msg}");

    // Planned recruit disappears from both coach and roster -> gentle stale notice.
    let mut plan_with_recruit = base_plan.clone();
    plan_with_recruit.checklist.push(ChecklistItem {
        id: "act_recruit_13".into(),
        action_id: Some("recruit:13".into()),
        category: "recruit".into(),
        priority: 1,
        title: "招募帕米拉".into(),
        reason: "补强".into(),
        cost_gold: 0,
        cost_heirlooms: BTreeMap::new(),
        matcher: ChecklistMatcher::RecruitHero { guid: 13 },
        completed: false,
    });
    let mut gone_coach_snap = snap.clone();
    gone_coach_snap.stage_coach_recruits.clear();
    let msg = detect_plan_stale_reason(&plan_with_recruit, &gone_coach_snap)
        .ok_or("expected stale for missing coach recruit")?;
    assert!(msg.contains("马车"), "got: {msg}");

    // Embarked (`in_raid == true`) never triggers false-positive town stale notice.
    snap.in_raid = true;
    snap.wallet.gold = 0;
    assert!(detect_plan_stale_reason(&base_plan, &snap).is_none());

    // Pure `compute_simulation_delta` smoke check for identical plan.
    let delta = compute_simulation_delta(
        &base_plan,
        &base_plan,
        &ScenarioConstraints::default(),
        &base_plan.checklist,
        &base_plan.checklist,
    );
    assert!(delta.town_actions_unchanged);
    assert_eq!(delta.planned_spend_delta, 0);

    // `render_plan_summary` uses `带足` / `省钱` and `标准` (never `CVaR` or `/100`).
    let bundle = AdvisorBundle {
        config: ResolvedConfig::resolve(&RuntimeOverrides::default())?,
        gamedata: Arc::new(GameData::default()),
        snapshot: snap,
        save_fingerprint: "fp".into(),
        plan_state: PlanState {
            schema_version: SCHEMA_VERSION,
            week: 3,
            risk_mode: RiskMode::Balanced,
            locked_at: "2026-12-09T22:00:00+08:00".into(),
            last_synced_at: "2026-12-09T22:00:00+08:00".into(),
            save_fingerprint: "fp".into(),
            profile_key: "p0".into(),
            game_fingerprint: "gd".into(),
            planned_in_raid: false,
            active_constraints: None,
            plan_stale_reason: None,
            plan: base_plan,
            manual_overrides: BTreeMap::new(),
        },
        plan_state_stamp: None,
        history: Vec::new(),
        last_sync_recalculated: false,
        last_sync_reason: "cache_hit".into(),
    };
    let rendered = render_plan_summary(&bundle);
    assert!(rendered.contains("风险：标准"), "got:\n{rendered}");
    assert!(rendered.contains("带足 1500金 / 省钱 1100金"), "got:\n{rendered}");
    assert!(!rendered.contains("CVaR") && !rendered.contains("/100"));
    Ok(())
}

/// 8) R1-03 + R3-02: `GET /api/plan/style-diff` must NOT fabricate false divergence after
/// committing `active_constraints` (e.g. `skip_town_spending: true`) OR after checking off
/// completed checklist items in the live save.
#[tokio::test]
async fn style_diff_propagates_active_constraints_and_ignores_completed_items() -> TestResult {
    // 8a) R1-03: Commit `skip_town_spending: true` even when Bold would otherwise diverge -> no divergence!
    let tmp = unique_temp_dir("style_diff_constraints")?;
    let (game_dir, save_dir, data_dir, web_dir) = setup_fake_env(&tmp)?;
    let cfg = ResolvedConfig::resolve(&RuntimeOverrides {
        game_dir: Some(game_dir),
        save_dir: Some(save_dir),
        data_dir: Some(data_dir),
        web_dir: Some(web_dir),
        risk_preference: Some(RiskMode::Balanced),
        ..Default::default()
    })?;
    let calc = Arc::new(ScenarioMockCalculator::new(Duration::ZERO, true));
    let runtime = Arc::new(AdvisorRuntime::with_calculator(cfg, calc.clone()));
    let state = AppState::bootstrap(runtime).await?;
    let router = build_router(state.clone());

    let fp = state.try_snapshot_bundle()?.save_fingerprint.clone();
    let (st, committed) = send_json(
        &router,
        Method::POST,
        "/api/plan/commit",
        &format!(
            r#"{{"expected_save_fingerprint":"{fp}","risk_mode":"balanced","constraints":{{"skip_town_spending":true}}}}"#
        ),
    )
    .await?;
    assert_eq!(st, StatusCode::OK, "commit response: {committed}");
    let calls_before = calc.calls();
    let (st, diff) = send_json(&router, Method::GET, "/api/plan/style-diff", "").await?;
    assert_eq!(st, StatusCode::OK, "style-diff response: {diff}");
    assert_eq!(calc.calls() - calls_before, 2, "fresh committed plan reuses current style");
    assert_eq!(diff["has_divergence"], false, "skip_town_spending must not cause false divergence: {diff}");
    assert!(diff["summary_zh"].is_null());
    for entry in diff["styles"].as_array().ok_or("styles must be array")? {
        assert_eq!(entry["town_action_ids"], serde_json::json!([]));
        assert_eq!(entry["differs_from_current"], false);
    }

    // 8b) R3-02: Completing a checklist item (`stage_coach.rostersize` Lv0 -> Lv1) updates
    // save_fingerprint & marks the locked checklist item `completed: true` -> style-diff compares
    // all 3 styles on the same live snapshot & unfinished items -> zero false divergence!
    let tmp2 = unique_temp_dir("style_diff_completed")?;
    let (g2, s2, d2, w2) = setup_fake_env(&tmp2)?;
    let cfg2 = ResolvedConfig::resolve(&RuntimeOverrides {
        game_dir: Some(g2),
        save_dir: Some(s2),
        data_dir: Some(d2),
        web_dir: Some(w2),
        risk_preference: Some(RiskMode::Balanced),
        ..Default::default()
    })?;
    let calc2 = Arc::new(ScenarioMockCalculator::new(Duration::ZERO, false));
    let runtime2 = Arc::new(AdvisorRuntime::with_calculator(cfg2.clone(), calc2.clone()));

    let mut snap_before = realistic_snapshot_for_real_daemon();
    let base_plan = calc2.calculate(&CalcRequest {
        schema_version: SCHEMA_VERSION,
        seed: 42,
        risk_mode: RiskMode::Balanced,
        gamedata_path: String::new(),
        snapshot: snap_before.clone(),
        history: Vec::new(),
        constraints: None,
    })?;
    assert!(base_plan.checklist.iter().any(|c| c.action_id.as_deref() == Some("building_upgrade:stage_coach.rostersize:a")));

    // Player upgrades stage_coach.rostersize to Lv1 in game; locked plan stays same week with item checked off.
    if let Some(sc) = snap_before.buildings.iter_mut().find(|b| b.id == "stage_coach") {
        sc.upgrades.insert("rostersize".into(), 1);
    }
    let mut plan_state = PlanState {
        schema_version: SCHEMA_VERSION,
        week: 3,
        risk_mode: RiskMode::Balanced,
        locked_at: "2026-12-09T22:00:00+08:00".into(),
        last_synced_at: "2026-12-09T22:05:00+08:00".into(),
        save_fingerprint: "fp_after_upgrade".into(),
        profile_key: cfg2.profile_key.clone(),
        game_fingerprint: "gd".into(),
        planned_in_raid: false,
        active_constraints: None,
        plan_stale_reason: None,
        plan: base_plan,
        manual_overrides: BTreeMap::new(),
    };
    plan_state.refresh_checklist(&snap_before);
    assert!(
        plan_state
            .plan
            .checklist
            .iter()
            .any(|c| c.action_id.as_deref() == Some("building_upgrade:stage_coach.rostersize:a") && c.completed),
        "upgraded building item must be checked off"
    );

    let bundle_after = AdvisorBundle {
        config: cfg2,
        gamedata: Arc::new(GameData::default()),
        snapshot: snap_before,
        save_fingerprint: "fp_after_upgrade".into(),
        plan_state,
        plan_state_stamp: None,
        history: Vec::new(),
        last_sync_recalculated: false,
        last_sync_reason: "cache_hit".into(),
    };
    let router2 = build_router(AppState::from_bundle(runtime2, bundle_after));
    let (st, diff_after) = send_json(&router2, Method::GET, "/api/plan/style-diff", "").await?;
    assert_eq!(st, StatusCode::OK, "style-diff after checkoff: {diff_after}");
    assert_eq!(
        diff_after["has_divergence"], false,
        "checking off an item must not fabricate style divergence: {diff_after}"
    );
    assert!(diff_after["summary_zh"].is_null());

    fs::remove_dir_all(&tmp)?;
    fs::remove_dir_all(&tmp2)?;
    Ok(())
}

/// 9) R1-02: Daemon internal Python exceptions (`KeyError`/`ZeroDivisionError`) map stably to
/// HTTP `500 Internal Server Error` (never `400`), while `error_kind: "conflict"` maps to `400`,
/// and the healthy daemon process stays alive across both.
#[tokio::test]
async fn daemon_internal_python_exceptions_return_500_while_conflicts_return_400() -> TestResult {
    let py = {
        let win = calc_dir().join(".venv").join("Scripts").join("python.exe");
        if win.is_file() {
            win
        } else {
            let unix = calc_dir().join(".venv").join("bin").join("python");
            if unix.is_file() { unix } else { return Ok(()); }
        }
    };
    let tmp = unique_temp_dir("daemon_500_vs_400")?;
    let (game_dir, save_dir, data_dir, web_dir) = setup_fake_env(&tmp)?;
    let stub_resp = CalcResponse {
        schema_version: SCHEMA_VERSION,
        week: 3,
        plan_id: "w3-mock".into(),
        generated_at: "2026-12-09T22:00:00+08:00".into(),
        budget_summary: BudgetSummary {
            starting_gold: 10_000,
            planned_spend: 0,
            remaining_gold: 10_000,
            ..Default::default()
        },
        checklist: Vec::new(),
        quest_recommendations: Vec::new(),
        hamlet_advice: HamletAdvice::default(),
        hero_quirk_highlights: BTreeMap::new(),
        warnings: Vec::new(),
    };
    let stub_resp_json = serde_json::to_string(&stub_resp)?;
    let script_path = tmp.join("mock_err_kind_daemon.py");
    let script = format!(
        r#"import json, os, sys
STUB_RESP = json.loads({stub_resp_json:?})
sys.stdout.write(json.dumps({{"type": "ready", "schema_version": {SCHEMA_VERSION}, "pid": os.getpid(), "load_ms": 1}}) + "\n")
sys.stdout.flush()
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    frame = json.loads(line)
    req_id = frame.get("id", "")
    if frame.get("op") == "shutdown":
        sys.stdout.write(json.dumps({{"id": req_id, "ok": True}}) + "\n")
        sys.stdout.flush()
        break
    c = frame["request"].get("constraints") or {{}}
    q = c.get("pin_quest_index")
    if q == 501:
        sys.stdout.write(json.dumps({{"id": req_id, "ok": False, "error_kind": "internal", "error": "KeyError: 'missing_field'"}}) + "\n")
    elif q == 502:
        sys.stdout.write(json.dumps({{"id": req_id, "ok": False, "error_kind": "internal", "error": "ZeroDivisionError: division by zero"}}) + "\n")
    elif q == 503:
        sys.stdout.write(json.dumps({{"id": req_id, "ok": False, "error": "KeyError: 'legacy_no_kind'"}}) + "\n")
    elif q == 400:
        sys.stdout.write(json.dumps({{"id": req_id, "ok": False, "error_kind": "conflict", "error": "试算指定的任务序号 #400 不存在"}}) + "\n")
    else:
        sys.stdout.write(json.dumps({{"id": req_id, "ok": True, "elapsed_ms": 1, "response": STUB_RESP}}) + "\n")
    sys.stdout.flush()
"#
    );
    fs::write(&script_path, script)?;

    let mut dcfg = DaemonConfig::new(calc_dir());
    dcfg.request_timeout = Duration::from_secs(5);
    let py_c = py.clone();
    let sp_c = script_path.clone();
    dcfg.command_factory = Some(Arc::new(move |_| {
        let mut cmd = std::process::Command::new(&py_c);
        cmd.arg(&sp_c);
        cmd
    }));
    let daemon = Arc::new(DaemonPythonCalcBridge::with_config(dcfg));
    let cfg = ResolvedConfig::resolve(&RuntimeOverrides {
        game_dir: Some(game_dir),
        save_dir: Some(save_dir),
        data_dir: Some(data_dir),
        web_dir: Some(web_dir),
        ..Default::default()
    })?;
    let runtime = Arc::new(AdvisorRuntime::with_calculator(cfg, daemon.clone()));
    let state = AppState::bootstrap(runtime).await?;
    let router = build_router(state.clone());
    let pid_initial = daemon.active_pid().ok_or("daemon must be running")?;

    // KeyError -> 500
    let (st, body) = send_json(&router, Method::POST, "/api/simulate", r#"{"constraints":{"pin_quest_index":501}}"#).await?;
    assert_eq!(st, StatusCode::INTERNAL_SERVER_ERROR, "KeyError must return 500, got: {body}");
    assert_eq!(daemon.active_pid(), Some(pid_initial));

    // ZeroDivisionError -> 500
    let (st, body) = send_json(&router, Method::POST, "/api/simulate", r#"{"constraints":{"pin_quest_index":502}}"#).await?;
    assert_eq!(st, StatusCode::INTERNAL_SERVER_ERROR, "ZeroDivisionError must return 500, got: {body}");
    assert_eq!(daemon.active_pid(), Some(pid_initial));

    // Legacy frame without error_kind containing KeyError -> 500
    let (st, body) = send_json(&router, Method::POST, "/api/simulate", r#"{"constraints":{"pin_quest_index":503}}"#).await?;
    assert_eq!(st, StatusCode::INTERNAL_SERVER_ERROR, "legacy KeyError must return 500, got: {body}");
    assert_eq!(daemon.active_pid(), Some(pid_initial));

    // Explicit conflict -> 400 with clean Chinese message
    let (st, body) = send_json(&router, Method::POST, "/api/simulate", r#"{"constraints":{"pin_quest_index":400}}"#).await?;
    assert_eq!(st, StatusCode::BAD_REQUEST, "conflict must return 400, got: {body}");
    assert_eq!(body["error"], "试算指定的任务序号 #400 不存在");
    assert_eq!(daemon.active_pid(), Some(pid_initial));

    // Also verify POST /api/plan/commit maps KeyError -> 500!
    let fp = state.try_snapshot_bundle()?.save_fingerprint.clone();
    let (st, body) = send_json(
        &router,
        Method::POST,
        "/api/plan/commit",
        &format!(r#"{{"expected_save_fingerprint":"{fp}","constraints":{{"pin_quest_index":501}}}}"#),
    )
    .await?;
    assert_eq!(st, StatusCode::INTERNAL_SERVER_ERROR, "commit KeyError must return 500, got: {body}");
    assert_eq!(daemon.active_pid(), Some(pid_initial));

    drop(router);
    drop(state);
    drop(daemon);
    fs::remove_dir_all(&tmp)?;
    Ok(())
}

async fn futures_join_all<F, T>(futs: impl IntoIterator<Item = F>) -> Vec<T>
where
    F: std::future::Future<Output = T> + Send + 'static,
    T: Send + 'static,
{
    let handles: Vec<_> = futs.into_iter().map(tokio::spawn).collect();
    let mut out = Vec::with_capacity(handles.len());
    for h in handles {
        if let Ok(v) = h.await {
            out.push(v);
        }
    }
    out
}
