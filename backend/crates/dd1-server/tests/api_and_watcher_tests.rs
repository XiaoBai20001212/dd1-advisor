use anyhow::Result;
use axum::body::Body;
use axum::http::{Method, Request, StatusCode};
use dd1_model::{
    AppConfig, BudgetBreakdown, BudgetSummary, CalcRequest, CalcResponse, ChecklistItem,
    ChecklistMatcher, HamletAdvice, RiskMode, SCHEMA_VERSION,
};
use dd1_server::watcher::is_relevant_save_event;
use dd1_server::{
    build_router, load_app_config, save_app_config, start_save_watcher, AdvisorRuntime, AppState,
    PlanCalculator, ResolvedConfig, RuntimeOverrides,
};
use http_body_util::BodyExt;
use notify::event::{AccessKind, ModifyKind};
use notify::{Event, EventKind};
use serde_json::Value;
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::Duration;
use tower::ServiceExt;

type TestResult = Result<(), Box<dyn std::error::Error>>;

struct CountingCalculator {
    calls: AtomicUsize,
}

impl CountingCalculator {
    fn new() -> Self {
        Self {
            calls: AtomicUsize::new(0),
        }
    }

    fn calls(&self) -> usize {
        self.calls.load(Ordering::SeqCst)
    }
}

impl PlanCalculator for CountingCalculator {
    fn calculate(&self, req: &CalcRequest) -> Result<CalcResponse> {
        let n = self.calls.fetch_add(1, Ordering::SeqCst) + 1;
        Ok(CalcResponse {
            schema_version: SCHEMA_VERSION,
            week: req.snapshot.week,
            plan_id: format!("w{}-calc{n}", req.snapshot.week),
            generated_at: "2026-12-07T17:30:00+08:00".into(),
            budget_summary: BudgetSummary {
                starting_gold: req.snapshot.wallet.gold,
                planned_spend: 500,
                remaining_gold: req.snapshot.wallet.gold - 500,
                fiscal_stage: "ample".into(),
                fiscal_stage_zh: "宽裕".into(),
                breakdown: BudgetBreakdown {
                    provisions: 500,
                    ..Default::default()
                },
                ..Default::default()
            },
            checklist: vec![ChecklistItem {
                id: "act_embark".into(),
                action_id: None,
                category: "quest".into(),
                priority: 1,
                title: "出征遗迹".into(),
                reason: "测试自动打勾".into(),
                cost_gold: 500,
                cost_heirlooms: BTreeMap::new(),
                matcher: ChecklistMatcher::EmbarkQuest {
                    quest_id: "q1".into(),
                },
                completed: false,
            }],
            quest_recommendations: Vec::new(),
            hamlet_advice: HamletAdvice::default(),
            hero_quirk_highlights: BTreeMap::new(),
            warnings: Vec::new(),
        })
    }
}

fn unique_temp_dir(tag: &str) -> PathBuf {
    let mut dir = std::env::temp_dir();
    dir.push(format!("dd1_server_api_{tag}_{}", std::process::id()));
    let _ = fs::remove_dir_all(&dir);
    dir
}

fn setup_fake_env(
    root: &Path,
    with_web_dist: bool,
) -> std::io::Result<(PathBuf, PathBuf, PathBuf, PathBuf)> {
    let game_dir = root.join("game");
    let save_dir = root.join("save").join("profile_0");
    let data_dir = root.join("data");
    let web_dir = root.join("web_dist");

    fs::create_dir_all(game_dir.join("shared"))?;
    fs::write(
        game_dir.join("shared").join("rules.json"),
        r#"{"cutoffAlwaysHit": 0.95, "initiative_base": 8}"#,
    )?;

    fs::create_dir_all(&save_dir)?;
    write_save_files(&save_dir, 3, false)?;

    if with_web_dist {
        fs::create_dir_all(&web_dir)?;
        fs::write(
            web_dir.join("index.html"),
            "<!doctype html><div id='app'>dd1</div>",
        )?;
    }
    Ok((game_dir, save_dir, data_dir, web_dir))
}

fn write_save_files(save_dir: &Path, week: u32, in_raid: bool) -> std::io::Result<()> {
    fs::write(
        save_dir.join("persist.game.json"),
        format!(
            r#"{{"version":2,"data":{{"estatename":"测试庄园","game_mode":"base","inraid":{in_raid}}}}}"#
        ),
    )?;
    fs::write(
        save_dir.join("persist.campaign_log.json"),
        format!(r#"{{"version":2,"data":{{"total_weeks":{week}}}}}"#),
    )?;
    fs::write(
        save_dir.join("persist.estate.json"),
        r#"{"version":34,"data":{"wallet":{"0":{"type":"gold","amount":8000}}}}"#,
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

#[tokio::test]
async fn all_rest_endpoints_and_spa_fallback_work() -> TestResult {
    let tmp = unique_temp_dir("rest");
    let (game_dir, save_dir, data_dir, web_dir) = setup_fake_env(&tmp, true)?;

    let cfg = ResolvedConfig::resolve(&RuntimeOverrides {
        game_dir: Some(game_dir),
        save_dir: Some(save_dir),
        data_dir: Some(data_dir),
        web_dir: Some(web_dir),
        ..Default::default()
    })?;
    let calc = Arc::new(CountingCalculator::new());
    let runtime = Arc::new(AdvisorRuntime::with_calculator(cfg, calc.clone()));
    let state = AppState::bootstrap(runtime).await?;
    let router = build_router(state);

    // 1. GET /api/status
    let (st, body) = send_json(&router, Method::GET, "/api/status", "").await?;
    assert_eq!(st, StatusCode::OK);
    assert_eq!(body["schema_version"], SCHEMA_VERSION);
    assert_eq!(body["ready"], true);
    assert!(body["init_error"].is_null());
    assert!(body["profile_key"].as_str().is_some_and(|s| !s.is_empty()));
    assert_eq!(body["week"], 3);
    assert_eq!(body["estate_name"], "测试庄园");

    // 1b. GET /api/labels
    let (st, labels) = send_json(&router, Method::GET, "/api/labels", "").await?;
    assert_eq!(st, StatusCode::OK);
    assert_eq!(labels["buildings"]["abbey"], "教堂");
    assert_eq!(labels["dungeons"]["warrens"], "兽窟");
    assert_eq!(labels["heirloom_short"]["crest"], "纹");

    // 2. GET /api/plan
    let (st, body) = send_json(&router, Method::GET, "/api/plan", "").await?;
    assert_eq!(st, StatusCode::OK);
    assert_eq!(body["schema_version"], SCHEMA_VERSION);
    assert_eq!(body["week"], 3);
    assert_eq!(body["plan"]["plan_id"], "w3-calc1");
    assert_eq!(body["snapshot_summary"]["wallet"]["gold"], 8000);
    assert!(body["hero_meta"].is_object());
    assert!(body["active_constraints"].is_null());
    assert!(body["plan_stale_reason"].is_null());

    // 3. GET /api/brief
    let (st, body) = send_json(&router, Method::GET, "/api/brief", "").await?;
    assert_eq!(st, StatusCode::OK);
    assert!(body["markdown"]
        .as_str()
        .is_some_and(|s| s.contains("测试庄园")));

    // 4. GET /api/history
    let (st, body) = send_json(&router, Method::GET, "/api/history", "").await?;
    assert_eq!(st, StatusCode::OK);
    assert_eq!(body.as_array().map(Vec::len), Some(1));

    // 5. GET /api/inspect/{unknown,roster,quests,trinkets,hamlet} & 404 on missing hero
    let (st, body) = send_json(&router, Method::GET, "/api/inspect/unknown", "").await?;
    assert_eq!(st, StatusCode::OK);
    assert_eq!(body["kind"], "unknown");
    for kind in ["roster", "quests", "trinkets", "hamlet"] {
        let (st, body) =
            send_json(&router, Method::GET, &format!("/api/inspect/{kind}"), "").await?;
        assert_eq!(st, StatusCode::OK);
        assert_eq!(body["kind"], kind);
    }
    let (st, curio_body) = send_json(&router, Method::GET, "/api/inspect/curio/all", "").await?;
    assert_eq!(st, StatusCode::OK);
    assert_eq!(curio_body["kind"], "curio");
    assert_eq!(curio_body["id"], "all");
    assert!(curio_body["data"]["general_curios"].is_array());
    assert!(curio_body["data"]["regional_curios"].is_array());
    let (st, _) = send_json(&router, Method::GET, "/api/inspect/hero/999", "").await?;
    assert_eq!(st, StatusCode::NOT_FOUND);

    // 6. POST /api/replan with risk_mode
    let (st, body) = send_json(
        &router,
        Method::POST,
        "/api/replan",
        r#"{"risk_mode":"steady"}"#,
    )
    .await?;
    assert_eq!(st, StatusCode::OK);
    assert_eq!(body["recalculated"], true);
    assert_eq!(body["risk_mode"], "steady");
    assert_eq!(calc.calls(), 2);

    // 7. POST /api/rescan
    let (st, body) = send_json(&router, Method::POST, "/api/rescan", "").await?;
    assert_eq!(st, StatusCode::OK);
    assert_eq!(body["schema_version"], SCHEMA_VERSION);

    // 8. Unknown /api/* returns 404 JSON (never HTML), while SPA routes serve index.html
    let (st, _) = send_json(&router, Method::GET, "/api/does_not_exist", "").await?;
    assert_eq!(st, StatusCode::NOT_FOUND);

    let spa_req = Request::builder()
        .method(Method::GET)
        .uri("/heroes/1")
        .body(Body::empty())?;
    let spa_resp = router.clone().oneshot(spa_req).await?;
    assert_eq!(spa_resp.status(), StatusCode::OK);
    let html = String::from_utf8(spa_resp.into_body().collect().await?.to_bytes().to_vec())?;
    assert!(html.contains("<div id='app'>dd1</div>"));

    fs::remove_dir_all(&tmp)?;
    Ok(())
}

#[tokio::test]
async fn debounced_watcher_checks_same_week_without_recalc_and_replans_new_week() -> TestResult {
    // Event filter unit checks: ignore read Access & non-persist files.
    let access_ev =
        Event::new(EventKind::Access(AccessKind::Any)).add_path(PathBuf::from("persist.game.json"));
    assert!(!is_relevant_save_event(&access_ev));
    let other_ev = Event::new(EventKind::Modify(ModifyKind::Any))
        .add_path(PathBuf::from("steam_autocloud.vdf"));
    assert!(!is_relevant_save_event(&other_ev));
    let save_ev = Event::new(EventKind::Modify(ModifyKind::Any))
        .add_path(PathBuf::from("persist.estate.json"));
    assert!(is_relevant_save_event(&save_ev));

    let tmp = unique_temp_dir("watcher");
    let (game_dir, save_dir, data_dir, web_dir) = setup_fake_env(&tmp, false)?;
    let cfg = ResolvedConfig::resolve(&RuntimeOverrides {
        game_dir: Some(game_dir),
        save_dir: Some(save_dir.clone()),
        data_dir: Some(data_dir.clone()),
        web_dir: Some(web_dir),
        risk_preference: Some(RiskMode::Balanced),
        ..Default::default()
    })?;

    let history_dir = cfg.history_dir();
    let calc = Arc::new(CountingCalculator::new());
    let runtime = Arc::new(AdvisorRuntime::with_calculator(cfg, calc.clone()));
    let state = AppState::bootstrap(runtime).await?;
    assert_eq!(calc.calls(), 1);
    assert!(!state.try_snapshot_bundle()?.plan_state.plan.checklist[0].completed);

    let _guard = start_save_watcher(save_dir.clone(), state.clone(), Duration::from_millis(80))?;

    // Same-week mutation (in_raid = true): checklist auto-checks with ZERO extra calculator calls!
    write_save_files(&save_dir, 3, true)?;
    tokio::time::sleep(Duration::from_millis(450)).await;
    assert_eq!(
        calc.calls(),
        1,
        "same-week watcher refresh must NOT invoke Python"
    );
    assert!(state.try_snapshot_bundle()?.plan_state.plan.checklist[0].completed);

    // New-week mutation (week = 4): triggers new isolated history file + recalculation!
    write_save_files(&save_dir, 4, false)?;
    tokio::time::sleep(Duration::from_millis(450)).await;
    assert_eq!(
        calc.calls(),
        2,
        "new week must trigger automatic replanning"
    );
    assert_eq!(state.try_snapshot_bundle()?.snapshot.week, 4);
    assert!(history_dir.join("week_004.json").is_file());

    drop(_guard);
    fs::remove_dir_all(&tmp)?;
    Ok(())
}

/// Regression test for R4-05 & R6-05:
/// 1) Installing the save watcher unconditionally while `Initializing` / `Failed` allows live
///    save synchronization immediately after recovering via `rescan()`;
/// 2) `AppState` + `SaveWatcherGuard` + debounce loop have ZERO `Arc` cycle, so dropping `AppState`
///    immediately releases `AdvisorRuntime` (and any owned `DaemonPythonCalcBridge`).
#[tokio::test]
async fn watcher_has_no_arc_cycle_and_recovers_after_failed_bootstrap() -> TestResult {
    let tmp = unique_temp_dir("watcher_cycle_recovery");
    let (game_dir, save_dir, data_dir, web_dir) = setup_fake_env(&tmp, false)?;
    // Corrupt `persist.game.json` first so initial cold bootstrap fails cleanly.
    fs::write(save_dir.join("persist.game.json"), [0xdeu8, 0xad, 0xbe, 0xef])?;

    let cfg = ResolvedConfig::resolve(&RuntimeOverrides {
        game_dir: Some(game_dir),
        save_dir: Some(save_dir.clone()),
        data_dir: Some(data_dir),
        web_dir: Some(web_dir),
        ..Default::default()
    })?;
    let calc = Arc::new(CountingCalculator::new());
    let runtime = Arc::new(AdvisorRuntime::with_calculator(cfg, calc.clone()));
    let weak_runtime = Arc::downgrade(&runtime);

    let state = AppState::initializing(Arc::clone(&runtime));
    drop(runtime);
    // Install watcher unconditionally before bootstrap (matching `main.rs`).
    let guard = start_save_watcher(save_dir.clone(), state.clone(), Duration::from_millis(60))?;
    state.install_watcher(guard);

    // Cold bootstrap fails cleanly -> state becomes Failed, watcher stays harmlessly installed.
    assert!(state.run_initial_bootstrap().await.is_err());

    // Repair save and recover via `rescan()` (same path as InitErrorState button).
    write_save_files(&save_dir, 3, false)?;
    let recovered = state.rescan().await?;
    assert_eq!(recovered.snapshot.week, 3);
    assert!(!recovered.plan_state.plan.checklist[0].completed);
    drop(recovered);

    // Mutate save after recovery -> already-installed watcher MUST auto-sync without restarting!
    write_save_files(&save_dir, 3, true)?;
    tokio::time::sleep(Duration::from_millis(350)).await;
    assert!(
        state.try_snapshot_bundle()?.plan_state.plan.checklist[0].completed,
        "watcher installed before cold-start failure must auto-sync after /api/rescan recovery"
    );

    // Drop `state` WITHOUT manually calling `shutdown_watcher`: zero Arc cycle means `AdvisorRuntime`
    // must be dropped immediately.
    drop(state);
    tokio::time::sleep(Duration::from_millis(50)).await;
    assert!(
        weak_runtime.upgrade().is_none(),
        "AppState <-> SaveWatcherGuard leaked an Arc cycle preventing runtime drop"
    );

    fs::remove_dir_all(&tmp)?;
    Ok(())
}

/// Regression test for R5-05: `AppState::replan` reuses the in-memory `Arc<GameData>` pointer
/// without re-reading `gamedata.json` from disk, and still persists `risk_mode` in `config.json`.
#[tokio::test]
async fn replan_reuses_in_memory_gamedata_arc_and_persists_risk_mode() -> TestResult {
    let tmp = unique_temp_dir("replan_arc_reuse");
    let (game_dir, save_dir, data_dir, web_dir) = setup_fake_env(&tmp, false)?;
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
        save_dir: Some(save_dir),
        data_dir: Some(data_dir.clone()),
        web_dir: Some(web_dir),
        ..Default::default()
    })?;
    let calc = Arc::new(CountingCalculator::new());
    let runtime = Arc::new(AdvisorRuntime::with_calculator(cfg, calc.clone()));
    let state = AppState::bootstrap(runtime).await?;
    let before = state.try_snapshot_bundle()?;

    let after = state.replan(Some(RiskMode::Steady)).await?;
    assert!(
        Arc::ptr_eq(&before.gamedata, &after.gamedata),
        "replan must reuse in-memory Arc<GameData> instead of re-deserializing 6 MB gamedata.json"
    );
    assert_eq!(after.plan_state.risk_mode, RiskMode::Steady);
    assert_eq!(calc.calls(), 2);

    let saved_cfg = load_app_config(&data_dir)?;
    assert_eq!(saved_cfg.risk_preference, RiskMode::Steady);
    assert_eq!(saved_cfg.port, 19420);

    fs::remove_dir_all(&tmp)?;
    Ok(())
}

/// Regression test for R4-03: `ResolvedConfig::resolve` absolutizes relative `data_dir` / `calc_dir`.
#[test]
fn resolved_config_absolutizes_relative_data_and_calc_dirs() -> TestResult {
    let cfg = ResolvedConfig::resolve(&RuntimeOverrides {
        data_dir: Some(PathBuf::from("rel_data_dir_check")),
        calc_dir: Some(PathBuf::from("rel_calc_dir_check")),
        web_dir: Some(PathBuf::from("rel_web_dir_check")),
        ..Default::default()
    })?;
    assert!(cfg.data_dir.is_absolute());
    assert!(cfg.gamedata_calc_path().is_absolute());
    assert!(cfg.calc_dir.is_absolute());
    assert!(cfg.web_dist_dir.is_absolute());
    Ok(())
}
