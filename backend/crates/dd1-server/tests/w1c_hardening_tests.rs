use anyhow::Result;
use axum::body::Body;
use axum::http::{Method, Request, StatusCode};
use dd1_model::{
    BudgetBreakdown, BudgetSummary, BuildingSnapshot, CalcRequest, CalcResponse, ChecklistItem,
    ChecklistMatcher, CurioDef, CurioRecommendation, GameData, HamletAdvice, HeroQuirk,
    HeroSnapshot, HorizonWarning, NomadTrinket, PartyMemberPlan, PlanState, ProvisionPlan,
    ProvisionPlanSet, QuestRecommendation, QuestRewards, QuestSnapshot, QuirkDef, RiskMode,
    RoutePhysicsMetrics, SaveSnapshot, StorageTrinket, TownEventRef, UnknownFieldNote, Wallet,
    WarningItem, SCHEMA_VERSION,
};
use dd1_server::{
    build_router, compute_profile_key, decide_recalculation, format_key_quirks,
    load_snapshot_with_retry, render_brief, render_inspect, save_plan_state, sync_plan_state,
    AdvisorBundle, AdvisorRuntime, AppState, PlanCalculator, PlanSyncParams, PlanSyncReason,
    PlanValidationContext, ResolvedConfig, RuntimeOverrides, BRIEF_MAX_CHARS,
};
use http_body_util::BodyExt;
use serde_json::Value;
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;
use std::thread;
use std::time::Duration;
use tower::ServiceExt;

type TestResult = Result<(), Box<dyn std::error::Error>>;

struct StubCalculator {
    calls: AtomicUsize,
}

impl StubCalculator {
    fn new() -> Self {
        Self {
            calls: AtomicUsize::new(0),
        }
    }

    fn calls(&self) -> usize {
        self.calls.load(Ordering::SeqCst)
    }
}

impl PlanCalculator for StubCalculator {
    fn calculate(&self, req: &CalcRequest) -> Result<CalcResponse> {
        let n = self.calls.fetch_add(1, Ordering::SeqCst) + 1;
        Ok(CalcResponse {
            schema_version: SCHEMA_VERSION,
            week: req.snapshot.week,
            plan_id: format!("w{}-stub{n}", req.snapshot.week),
            generated_at: "2026-12-07T20:00:00+08:00".into(),
            budget_summary: BudgetSummary {
                starting_gold: req.snapshot.wallet.gold,
                planned_spend: 1200,
                remaining_gold: req.snapshot.wallet.gold - 1200,
                breakdown: BudgetBreakdown {
                    provisions: 1200,
                    ..Default::default()
                },
                ..Default::default()
            },
            checklist: Vec::new(),
            quest_recommendations: Vec::new(),
            hamlet_advice: HamletAdvice::default(),
            hero_quirk_highlights: BTreeMap::new(),
            warnings: vec![
                WarningItem {
                    severity: "danger".into(),
                    code: "HIGH_STRESS".into(),
                    message: "94压高压出征风险警告".into(),
                },
                WarningItem {
                    severity: "info".into(),
                    code: "UNKNOWN_SAVE_FIELD".into(),
                    message: "存档未知字段 [persist.game.json] extra_flag：存档顶层存在未纳入建模的新字段".into(),
                },
            ],
        })
    }
}

fn temp_dir(tag: &str) -> PathBuf {
    let mut dir = std::env::temp_dir();
    dir.push(format!("dd1_w1c_{tag}_{}", std::process::id()));
    let _ = fs::remove_dir_all(&dir);
    dir
}

fn write_game_dir(game_dir: &Path, marker: &str) -> std::io::Result<()> {
    fs::create_dir_all(game_dir.join("shared"))?;
    fs::write(
        game_dir.join("shared").join("rules.json"),
        format!(r#"{{"cutoffAlwaysHit": 0.95, "initiative_base": 8, "tag": "{marker}"}}"#),
    )
}

fn write_established_save(
    save_dir: &Path,
    estate: &str,
    week: u32,
    gold: i64,
    in_raid: bool,
) -> std::io::Result<()> {
    fs::create_dir_all(save_dir)?;
    fs::write(
        save_dir.join("persist.game.json"),
        format!(
            r#"{{"version":2,"data":{{"estatename":"{estate}","game_mode":"base","inraid":{in_raid}}}}}"#
        ),
    )?;
    fs::write(
        save_dir.join("persist.campaign_log.json"),
        format!(r#"{{"version":2,"data":{{"total_weeks":{week}}}}}"#),
    )?;
    fs::write(
        save_dir.join("persist.estate.json"),
        format!(
            r#"{{"version":34,"data":{{"wallet":{{"0":{{"type":"gold","amount":{gold}}}}}}}}}"#
        ),
    )?;
    fs::write(
        save_dir.join("persist.roster.json"),
        r#"{"version":1,"data":{"heroes":{}}}"#,
    )?;
    fs::write(
        save_dir.join("persist.town.json"),
        r#"{"version":1,"data":{"buildings":{}}}"#,
    )?;
    Ok(())
}

#[test]
fn multi_profile_isolation_and_explicit_slot_rejection() -> TestResult {
    let tmp = temp_dir("multi_slot");
    let game_dir = tmp.join("game");
    let save_root = tmp.join("remote");
    let data_dir = tmp.join("data");
    write_game_dir(&game_dir, "v1")?;
    write_established_save(&save_root.join("profile_0"), "零号庄园", 3, 5000, false)?;
    write_established_save(&save_root.join("profile_1"), "一号庄园", 3, 18000, false)?;

    // Different parent directories with identical slot name must get distinct profile keys.
    let key_a = compute_profile_key(
        Some("profile_0"),
        Some(&tmp.join("acct_a").join("profile_0")),
    );
    let key_b = compute_profile_key(
        Some("profile_0"),
        Some(&tmp.join("acct_b").join("profile_0")),
    );
    assert_ne!(key_a, key_b);

    // Explicit missing profile slot MUST error cleanly and never fall back to profile_0.
    let missing_err = ResolvedConfig::resolve(&RuntimeOverrides {
        game_dir: Some(game_dir.clone()),
        save_dir: Some(save_root.clone()),
        data_dir: Some(data_dir.clone()),
        profile_slot: Some("profile_9".into()),
        ..Default::default()
    });
    assert!(missing_err.is_err());
    let msg = format!("{:#}", missing_err.err().ok_or("expected error")?);
    assert!(
        msg.contains("profile_9") && msg.contains("不存在"),
        "got: {msg}"
    );

    // Syncing profile_0 and profile_1 must write isolated plan_state & history files with zero cross-contamination.
    let cfg0 = ResolvedConfig::resolve(&RuntimeOverrides {
        game_dir: Some(game_dir.clone()),
        save_dir: Some(save_root.clone()),
        data_dir: Some(data_dir.clone()),
        profile_slot: Some("profile_0".into()),
        ..Default::default()
    })?;
    let cfg1 = ResolvedConfig::resolve(&RuntimeOverrides {
        game_dir: Some(game_dir),
        save_dir: Some(save_root),
        data_dir: Some(data_dir),
        profile_slot: Some("profile_1".into()),
        ..Default::default()
    })?;
    assert_ne!(cfg0.profile_key, cfg1.profile_key);
    assert_ne!(cfg0.plan_state_path(), cfg1.plan_state_path());
    assert_ne!(cfg0.history_dir(), cfg1.history_dir());

    let calc = Arc::new(StubCalculator::new());
    let rt0 = AdvisorRuntime::with_calculator(cfg0.clone(), Arc::clone(&calc) as _);
    let rt1 = AdvisorRuntime::with_calculator(cfg1.clone(), Arc::clone(&calc) as _);

    let b0 = rt0.load_bundle(false, None, false)?;
    let b1 = rt1.load_bundle(false, None, false)?;
    assert_eq!(calc.calls(), 2, "each profile slot must plan independently");
    assert_eq!(b0.snapshot.estate_name, "零号庄园");
    assert_eq!(b1.snapshot.estate_name, "一号庄园");
    assert_eq!(b0.history[0].gold, 5000);
    assert_eq!(b1.history[0].gold, 18000);
    assert!(cfg0.plan_state_path().is_file());
    assert!(cfg1.plan_state_path().is_file());
    assert!(cfg0.history_dir().join("week_003.json").is_file());
    assert!(cfg1.history_dir().join("week_003.json").is_file());

    fs::remove_dir_all(&tmp)?;
    Ok(())
}

#[test]
fn plan_state_invalidates_on_profile_gamedata_and_raid_return() -> TestResult {
    let tmp = temp_dir("plan_invalidation");
    let plan_path = tmp.join("profiles").join("p0").join("plan_state.json");
    let gd_path = tmp.join("gamedata.json");
    let calc = Arc::new(StubCalculator::new());

    // 1. Old Road tutorial: Week 1, in_raid = true -> locks initial plan with planned_in_raid = true.
    let mut snap = SaveSnapshot {
        estate_name: "大路庄园".into(),
        game_mode: "base".into(),
        week: 1,
        in_raid: true,
        ..Default::default()
    };
    let out1 = sync_plan_state(
        &PlanSyncParams {
            plan_state_path: &plan_path,
            gamedata_path: &gd_path,
            profile_key: "profile_0_aaa",
            game_fingerprint: "gd_fp_1",
            snapshot: &snap,
            save_fingerprint: "save_fp_1",
            history: &[],
            default_risk_mode: RiskMode::Balanced,
            requested_risk_mode: None,
            force_replan: false,
        },
        calc.as_ref(),
    )?;
    assert_eq!(out1.reason, PlanSyncReason::Initial);
    assert!(out1.state.planned_in_raid);
    assert_eq!(calc.calls(), 1);

    // 2. Returning to Hamlet from Old Road (still Week 1, now in_raid = false) MUST recalculate!
    snap.in_raid = false;
    let out2 = sync_plan_state(
        &PlanSyncParams {
            plan_state_path: &plan_path,
            gamedata_path: &gd_path,
            profile_key: "profile_0_aaa",
            game_fingerprint: "gd_fp_1",
            snapshot: &snap,
            save_fingerprint: "save_fp_2",
            history: &[],
            default_risk_mode: RiskMode::Balanced,
            requested_risk_mode: None,
            force_replan: false,
        },
        calc.as_ref(),
    )?;
    assert!(out2.recalculated);
    assert_eq!(out2.reason, PlanSyncReason::RaidStateChanged);
    assert!(!out2.state.planned_in_raid);
    assert_eq!(calc.calls(), 2);

    // 3. Embarking from Hamlet (in_raid: false -> true) MUST hit cache without overwriting town plan.
    snap.in_raid = true;
    let out3 = sync_plan_state(
        &PlanSyncParams {
            plan_state_path: &plan_path,
            gamedata_path: &gd_path,
            profile_key: "profile_0_aaa",
            game_fingerprint: "gd_fp_1",
            snapshot: &snap,
            save_fingerprint: "save_fp_3",
            history: &[],
            default_risk_mode: RiskMode::Balanced,
            requested_risk_mode: None,
            force_replan: false,
        },
        calc.as_ref(),
    )?;
    assert!(!out3.recalculated);
    assert_eq!(out3.reason, PlanSyncReason::CacheHit);
    assert_eq!(calc.calls(), 2);

    // 4. Changing game_fingerprint (e.g. after POST /api/rescan) MUST invalidate & recalculate.
    snap.in_raid = false;
    let out4 = sync_plan_state(
        &PlanSyncParams {
            plan_state_path: &plan_path,
            gamedata_path: &gd_path,
            profile_key: "profile_0_aaa",
            game_fingerprint: "gd_fp_2_dlc",
            snapshot: &snap,
            save_fingerprint: "save_fp_3",
            history: &[],
            default_risk_mode: RiskMode::Balanced,
            requested_risk_mode: None,
            force_replan: false,
        },
        calc.as_ref(),
    )?;
    assert!(out4.recalculated);
    assert_eq!(out4.reason, PlanSyncReason::GameDataChanged);
    assert_eq!(calc.calls(), 3);

    // 5. Pure predicate check for profile_key mismatch.
    let reason = decide_recalculation(
        Some(&out4.state),
        &PlanValidationContext {
            week: 1,
            profile_key: "profile_1_bbb",
            game_fingerprint: "gd_fp_2_dlc",
            in_raid: false,
            requested_risk: None,
            force_replan: false,
        },
    );
    assert_eq!(reason, Some(PlanSyncReason::ProfileChanged));

    fs::remove_dir_all(&tmp)?;
    Ok(())
}

#[test]
fn established_save_retries_transient_missing_campaign_log_and_never_downgrades() -> TestResult {
    let tmp = temp_dir("transient_unlink");
    let save_dir = tmp.join("profile_0");
    write_established_save(&save_dir, "反脆弱庄园", 5, 9999, false)?;

    let log_path = save_dir.join("persist.campaign_log.json");
    let backup = fs::read(&log_path)?;
    fs::remove_file(&log_path)?;

    // Restore persist.campaign_log.json after 40ms to simulate atomic save replacement unlink window.
    let restore_path = log_path.clone();
    let handle = thread::spawn(move || {
        thread::sleep(Duration::from_millis(40));
        let _ = fs::write(restore_path, backup);
    });

    let gd = GameData::default();
    let (snap, _) = load_snapshot_with_retry(&save_dir, &gd, 3, Duration::from_millis(60))?;
    let _ = handle.join();
    assert_eq!(
        snap.week, 5,
        "must recover Week 5 after retry instead of downgrading to Week 1"
    );

    // Permanently missing persist.campaign_log.json on an established save must fail, never downgrade.
    fs::remove_file(&log_path)?;
    let res = load_snapshot_with_retry(&save_dir, &gd, 1, Duration::from_millis(15));
    assert!(
        res.is_err(),
        "missing campaign_log on established save must error"
    );

    fs::remove_dir_all(&tmp)?;
    Ok(())
}

#[tokio::test]
async fn initializing_http_unified_warnings_and_external_plan_sync() -> TestResult {
    let tmp = temp_dir("async_init_and_sync");
    let game_dir = tmp.join("game");
    let save_dir = tmp.join("save").join("profile_0");
    let data_dir = tmp.join("data");
    write_game_dir(&game_dir, "v1")?;
    write_established_save(&save_dir, "同步测试", 4, 7000, false)?;
    // Add an unknown top-level field so we can verify unified warning deduplication across APIs.
    fs::write(
        save_dir.join("persist.game.json"),
        r#"{"version":2,"data":{"estatename":"同步测试","game_mode":"base","inraid":false,"extra_flag":1}}"#,
    )?;

    let cfg = ResolvedConfig::resolve(&RuntimeOverrides {
        game_dir: Some(game_dir),
        save_dir: Some(save_dir),
        data_dir: Some(data_dir),
        ..Default::default()
    })?;
    let runtime = Arc::new(AdvisorRuntime::with_calculator(
        cfg.clone(),
        Arc::new(StubCalculator::new()),
    ));

    // Before bootstrap completes: /api/status returns 200 with ready=false; /api/plan returns 503.
    let state = AppState::initializing(runtime);
    let router = build_router(state.clone());

    let (st_status, body_status) = send_json(&router, Method::GET, "/api/status").await?;
    assert_eq!(st_status, StatusCode::OK);
    assert_eq!(body_status["ready"], false);

    let (st_plan, _) = send_json(&router, Method::GET, "/api/plan").await?;
    assert_eq!(st_plan, StatusCode::SERVICE_UNAVAILABLE);

    // Complete bootstrap in background/async and verify unified warning count (no double counting).
    let _ = state.run_initial_bootstrap().await?;
    let (st_status, body_status) = send_json(&router, Method::GET, "/api/status").await?;
    let (st_plan, body_plan) = send_json(&router, Method::GET, "/api/plan").await?;
    assert_eq!(st_status, StatusCode::OK);
    assert_eq!(st_plan, StatusCode::OK);
    assert_eq!(body_status["ready"], true);
    let plan_warn_len = body_plan["warnings"].as_array().map(Vec::len).unwrap_or(0);
    assert_eq!(
        body_status["warnings_count"].as_u64(),
        Some(plan_warn_len as u64),
        "StatusResponse.warnings_count must match PlanApiResponse.warnings.len()"
    );
    assert_eq!(
        plan_warn_len, 2,
        "mirrored unknown_fields warning must NOT be double-counted: {:?}",
        body_plan["warnings"]
    );

    // Simulate an external CLI replan modifying plan_state.json on disk.
    let mut updated_state = state.try_snapshot_bundle()?.plan_state.clone();
    updated_state.plan.plan_id = "w4-cli-external".into();
    updated_state.risk_mode = RiskMode::Steady;
    thread::sleep(Duration::from_millis(25));
    save_plan_state(&cfg.plan_state_path(), &updated_state)?;

    let synced = state.try_snapshot_bundle()?;
    assert_eq!(synced.plan_state.plan.plan_id, "w4-cli-external");
    assert_eq!(synced.plan_state.risk_mode, RiskMode::Steady);

    fs::remove_dir_all(&tmp)?;
    Ok(())
}

#[test]
fn brief_28_heroes_stays_within_600_chars_and_preserves_top_alerts_and_dual_quirks() -> TestResult {
    let mut roster = Vec::new();
    for idx in 1..=28u32 {
        let quirks = if idx == 1 {
            vec![
                quirk("warrior_of_light", "光明战士", true, false, false),
                quirk("kleptomaniac", "盗窃癖", false, false, false),
                quirk("slowdraw", "慢速出鞘", false, false, false),
                quirk("god_fearing", "敬神", false, false, false),
            ]
        } else if idx == 2 {
            vec![
                quirk("natural_swing", "天生摇摆", true, false, false),
                quirk("the_fits", "癫痫", false, true, false),
            ]
        } else {
            vec![quirk("steady", "沉稳", true, false, false)]
        };
        roster.push(HeroSnapshot {
            guid: idx,
            name: format!("LongHeroName{idx:02}"),
            hero_class: "crusader".into(),
            class_name_zh: "十字军".into(),
            resolve_level: if idx <= 6 { 5 } else { 2 },
            status: if idx == 10 {
                "staffed".into()
            } else {
                "available".into()
            },
            hp: 36.0,
            max_hp: 36.0,
            stress: if idx == 3 { 94.0 } else { 18.0 },
            quirks,
            ..Default::default()
        });
    }
    // Inactive hero must be excluded by unified HeroSnapshot::is_living().
    roster.push(HeroSnapshot {
        guid: 99,
        name: "GhostHero".into(),
        hero_class: "leper".into(),
        class_name_zh: "麻风剑客".into(),
        status: "inactive".into(),
        ..Default::default()
    });

    // Verify dual-track quirk selection directly for Reynauld and disease case using ground-truth QuirkDef.
    let mut gd = GameData::default();
    gd.quirks.insert(
        "kleptomaniac".into(),
        QuirkDef {
            id: "kleptomaniac".into(),
            is_positive: false,
            keep_loot: true,
            ..Default::default()
        },
    );
    let reynauld_quirks = format_key_quirks(&roster[0].quirks, &gd);
    assert!(
        reynauld_quirks.contains("+光明战士") && reynauld_quirks.contains("-盗窃癖"),
        "Reynauld quirks must keep both +光明战士 and -盗窃癖, got: {reynauld_quirks}"
    );
    let disease_quirks = format_key_quirks(&roster[1].quirks, &gd);
    assert!(
        disease_quirks.contains("+天生摇摆") && disease_quirks.contains("!癫痫"),
        "disease track must be paired with top positive quirk, got: {disease_quirks}"
    );

    let bundle = build_rich_bundle(roster, gd)?;
    let brief = render_brief(&bundle);
    let char_count = brief.chars().count();
    assert!(
        char_count <= BRIEF_MAX_CHARS,
        "28-hero brief MUST be <= {BRIEF_MAX_CHARS} chars, got {char_count}:\n{brief}"
    );
    assert!(
        brief.contains("名册(28人|"),
        "missing 28-hero summary:\n{brief}"
    );
    assert!(
        brief.contains("inspect roster"),
        "missing roster drill-down hint:\n{brief}"
    );
    assert!(brief.contains("免费治疗周"), "missing town_event:\n{brief}");
    assert!(
        brief.contains("遗4/荒3/兽2/湾1"),
        "missing dungeon_levels:\n{brief}"
    );
    assert!(
        brief.contains("老兵·中·讨伐") || brief.contains("老兵·中·首领"),
        "missing route diff/type:\n{brief}"
    );
    assert!(
        brief.contains("94压出征高危"),
        "sys_warns MUST outrank horizon_warnings and never be crowded out:\n{brief}"
    );
    assert!(
        !brief.contains("GhostHero"),
        "inactive hero must be excluded:\n{brief}"
    );
    Ok(())
}

#[test]
fn inspect_new_kinds_and_curio_region_vs_all_filtering() -> TestResult {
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
                effect_summary: "稳定战利品".into(),
            }],
            ..Default::default()
        },
    );
    gd.curios.insert(
        "crate".into(),
        CurioDef {
            id: "crate".into(),
            display_name: "Crate".into(),
            name_zh: "木箱".into(),
            region: "ALL".into(),
            barehand_summary: "安全战利品".into(),
            ..Default::default()
        },
    );

    let roster = vec![HeroSnapshot {
        guid: 1,
        name: "Reynauld".into(),
        hero_class: "crusader".into(),
        class_name_zh: "十字军".into(),
        resolve_level: 3,
        status: "available".into(),
        hp: 40.0,
        max_hp: 40.0,
        stress: 22.0,
        trinkets: vec!["sun_ring".into()],
        quirks: vec![quirk("warrior_of_light", "光明战士", true, false, false)],
        ..Default::default()
    }];
    let bundle = build_rich_bundle(roster, gd)?;

    let roster_res = render_inspect(&bundle, "roster", None)?;
    assert_eq!(roster_res.kind, "roster");
    assert!(roster_res.markdown.contains("Reynauld"));

    let quests_res = render_inspect(&bundle, "quests", None)?;
    assert_eq!(quests_res.kind, "quests");
    assert!(quests_res.markdown.contains("讨伐首领"));

    let trinkets_res = render_inspect(&bundle, "trinkets", None)?;
    assert_eq!(trinkets_res.kind, "trinkets");
    assert!(trinkets_res.markdown.contains("太阳戒指"));
    assert!(trinkets_res.markdown.contains("先祖蜡烛"));

    let hamlet_res = render_inspect(&bundle, "hamlet", None)?;
    assert_eq!(hamlet_res.kind, "hamlet");
    assert!(hamlet_res.markdown.contains("免费治疗周"));
    assert!(hamlet_res.markdown.contains("驿站马车"));

    // Specific region curio query must output ONLY regional curios (exclude ALL general curios).
    let crypts_curio = render_inspect(&bundle, "curio", Some("crypts"))?;
    assert!(crypts_curio.markdown.contains("炼金台"));
    assert!(
        !crypts_curio.markdown.contains("木箱"),
        "region-specific curio query must exclude ALL general curios:\n{}",
        crypts_curio.markdown
    );

    // `inspect curio all` must output BOTH general and regional curios.
    let all_curio = render_inspect(&bundle, "curio", Some("all"))?;
    assert!(all_curio.markdown.contains("木箱"));
    assert!(all_curio.markdown.contains("炼金台"));
    Ok(())
}

fn quirk(
    id: &str,
    name_zh: &str,
    is_positive: bool,
    is_disease: bool,
    is_locked: bool,
) -> HeroQuirk {
    HeroQuirk {
        id: id.to_owned(),
        name_zh: name_zh.to_owned(),
        is_positive,
        is_disease,
        is_locked,
        is_new: false,
    }
}

fn build_rich_bundle(roster: Vec<HeroSnapshot>, gd: GameData) -> Result<AdvisorBundle> {
    let snap = SaveSnapshot {
        estate_name: "终局庄园".into(),
        game_mode: "base".into(),
        week: 42,
        in_raid: false,
        total_quests_finished: 40,
        wallet: Wallet {
            gold: 25400,
            bust: 12,
            portrait: 18,
            deed: 20,
            crest: 85,
            ..Default::default()
        },
        dungeon_levels: BTreeMap::from([
            ("crypts".into(), 4),
            ("weald".into(), 3),
            ("warrens".into(), 2),
            ("cove".into(), 1),
        ]),
        buildings: vec![
            BuildingSnapshot {
                id: "stage_coach".into(),
                name_zh: "驿站马车".into(),
                unlocked: true,
                upgrades: BTreeMap::from([("rostersize".into(), 5)]),
                ..Default::default()
            },
            BuildingSnapshot {
                id: "sanitarium".into(),
                name_zh: "疗养院".into(),
                unlocked: true,
                ..Default::default()
            },
        ],
        roster,
        stage_coach_recruits: (50..54)
            .map(|g| HeroSnapshot {
                guid: g,
                name: format!("Recruit{g}"),
                hero_class: "vestal".into(),
                class_name_zh: "修女".into(),
                status: "available".into(),
                ..Default::default()
            })
            .collect(),
        trinket_storage: vec![StorageTrinket {
            id: "ancestors_candle".into(),
            name_zh: "先祖蜡烛".into(),
            rarity: "ancestral".into(),
            count: 1,
        }],
        nomad_wagon_trinkets: vec![NomadTrinket {
            id: "sun_ring".into(),
            name_zh: "太阳戒指".into(),
            rarity: "very_rare".into(),
            price: 15000,
        }],
        quests: vec![QuestSnapshot {
            index: 1,
            id: "plot_boss_1".into(),
            is_plot_quest: true,
            dungeon: "crypts".into(),
            dungeon_name_zh: "遗迹".into(),
            quest_type: "kill_boss".into(),
            difficulty: 3,
            length: 2,
            resolve_xp: 6,
            rewards: QuestRewards {
                gold: 9000,
                heirlooms: BTreeMap::from([("deed".into(), 6)]),
                trinkets: vec!["ancestors_candle".into()],
            },
            ..Default::default()
        }],
        town_event: Some(TownEventRef {
            id: "free_sanitarium".into(),
            name_zh: "免费治疗周".into(),
        }),
        unknown_fields: vec![UnknownFieldNote {
            source_file: "persist.game.json".into(),
            path: "demo".into(),
            detail: "测试未知字段".into(),
        }],
        ..Default::default()
    };

    let plan = CalcResponse {
        schema_version: SCHEMA_VERSION,
        week: 42,
        plan_id: "w42-rich".into(),
        generated_at: "2026-12-07T20:00:00+08:00".into(),
        budget_summary: BudgetSummary {
            starting_gold: 25400,
            planned_spend: 4200,
            remaining_gold: 21200,
            fiscal_stage: "ample".into(),
            fiscal_stage_zh: "宽裕".into(),
            breakdown: BudgetBreakdown::default(),
            ..Default::default()
        },
        checklist: (1..=5)
            .map(|i| ChecklistItem {
                id: format!("act_{i}"),
                action_id: None,
                category: "prep".into(),
                priority: i,
                title: format!("执行第{i}项非常详细的城镇战前准备动作"),
                reason: "原因".into(),
                cost_gold: 500,
                cost_heirlooms: BTreeMap::new(),
                matcher: ChecklistMatcher::EmbarkQuest {
                    quest_id: "plot_boss_1".into(),
                },
                completed: false,
            })
            .collect(),
        quest_recommendations: (1..=3)
            .map(|rank| QuestRecommendation {
                rank,
                strategy_role: match rank {
                    1 => "steady_progress",
                    2 => "cash_or_recovery",
                    _ => "high_reward_push",
                }
                .into(),
                strategy_label_zh: match rank {
                    1 => "稳健推进",
                    2 => "印钞休整",
                    _ => "高回报搏杀",
                }
                .into(),
                quest_index: rank,
                quest_id: format!("q_{rank}"),
                dungeon: "crypts".into(),
                dungeon_name_zh: "遗迹".into(),
                difficulty: 3,
                length: 2,
                quest_type: "kill_boss".into(),
                risk_level: "low".into(),
                summary: "奖励先祖蜡烛与大量地契且队伍克制首领".into(),
                physics_metrics: RoutePhysicsMetrics {
                    t1_suppression_pct: 86.0 - f64::from(rank),
                    affliction_risk_pct: 4.0 + f64::from(rank),
                    deaths_door_risk_pct: 0.0,
                    expected_net_cashflow: 3300,
                    torch_strategy: "radiant".into(),
                    expected_gross_loot: 6200,
                    expected_provision_cost: 2200,
                    expected_repair_cost: 700,
                    expected_deaths: 0.0,
                },
                party: vec![PartyMemberPlan {
                    position: 1,
                    hero_guid: 1,
                    name: "LongHeroName01".into(),
                    hero_class: "crusader".into(),
                    class_name_zh: "十字军".into(),
                    ..Default::default()
                }],
                provisions: ProvisionPlanSet {
                    steady_plan: ProvisionPlan {
                        total_cost: 2200,
                        items: Vec::new(),
                    },
                    budget_plan: ProvisionPlan {
                        total_cost: 1600,
                        items: Vec::new(),
                    },
                    ..Default::default()
                },
                ..Default::default()
            })
            .collect(),
        hamlet_advice: HamletAdvice {
            horizon_warnings: vec![
                HorizonWarning {
                    horizon: "short_term".into(),
                    severity: "warn".into(),
                    title: "低优建筑升级倒计时A".into(),
                    detail: "详情".into(),
                },
                HorizonWarning {
                    horizon: "mid_term".into(),
                    severity: "warn".into(),
                    title: "低优建筑升级倒计时B".into(),
                    detail: "详情".into(),
                },
                HorizonWarning {
                    horizon: "long_term".into(),
                    severity: "info".into(),
                    title: "低优建筑升级倒计时C".into(),
                    detail: "详情".into(),
                },
            ],
            ..Default::default()
        },
        hero_quirk_highlights: BTreeMap::new(),
        warnings: vec![WarningItem {
            severity: "danger".into(),
            code: "HIGH_STRESS".into(),
            message: "94压出征高危：请勿带高压英雄硬闯首领本".into(),
        }],
    };

    let cfg = ResolvedConfig::resolve(&RuntimeOverrides::default())?;
    Ok(AdvisorBundle {
        config: cfg,
        gamedata: Arc::new(gd),
        snapshot: snap,
        save_fingerprint: "fp_rich".into(),
        plan_state: PlanState {
            schema_version: SCHEMA_VERSION,
            week: 42,
            risk_mode: RiskMode::Balanced,
            locked_at: "2026-12-07T20:00:00+08:00".into(),
            last_synced_at: "2026-12-07T20:00:00+08:00".into(),
            save_fingerprint: "fp_rich".into(),
            profile_key: "profile_0_rich".into(),
            game_fingerprint: "gd_rich".into(),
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
    })
}

async fn send_json(
    router: &axum::Router,
    method: Method,
    uri: &str,
) -> Result<(StatusCode, Value)> {
    let req = Request::builder()
        .method(method)
        .uri(uri)
        .body(Body::empty())?;
    let resp = router.clone().oneshot(req).await?;
    let status = resp.status();
    let bytes = resp.into_body().collect().await?.to_bytes();
    let val: Value = serde_json::from_slice(&bytes)?;
    Ok((status, val))
}

#[test]
fn brief_6_7_8_hero_rosters_never_truncate_alerts_and_show_affliction() -> TestResult {
    for count in [6usize, 7, 8, 28] {
        let mut roster = Vec::new();
        for idx in 1..=count as u32 {
            roster.push(HeroSnapshot {
                guid: idx,
                name: format!("LongHeroName{idx:02}"),
                hero_class: "crusader".into(),
                class_name_zh: "十字军".into(),
                resolve_level: 2,
                status: "available".into(),
                hp: 33.0,
                max_hp: 33.0,
                stress: if idx == 3 { 94.0 } else { 15.0 },
                affliction_type_id: if idx == 3 {
                    Some("abusive".into())
                } else {
                    None
                },
                quirks: vec![
                    quirk("warrior_of_light", "光明战士", true, false, false),
                    quirk("kleptomaniac", "盗窃癖", false, false, false),
                ],
                ..Default::default()
            });
        }
        let bundle = build_rich_bundle(roster, GameData::default())?;
        let md = render_brief(&bundle);
        let chars = md.chars().count();
        assert!(
            chars <= BRIEF_MAX_CHARS,
            "roster size {count} exceeded 600 chars ({chars}):\n{md}"
        );
        assert!(
            md.contains("94压出征高危"),
            "roster size {count} truncated high-priority alert:\n{md}"
        );
        assert!(
            md.contains("钻取：inspect"),
            "roster size {count} truncated drill-down footer:\n{md}"
        );
        assert!(
            md.contains("[折:暴虐]"),
            "roster size {count} must display affliction mark:\n{md}"
        );
    }
    Ok(())
}

#[test]
fn quirk_rank_boosts_real_speed_rating_and_heal_percent_and_skips_false_rule() -> TestResult {
    let real_gd_path = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .join("..")
        .join("data")
        .join("gamedata.json");
    let mut gd = if real_gd_path.is_file() {
        dd1_gamedata::load_gamedata(&real_gd_path)?
    } else {
        GameData::default()
    };

    // Inject non-whitelisted quirks using exact DD1 Buff enum names (`speed_rating`, `hp_heal_percent`)
    // plus an `is_false_rule = true` trap buff to verify data-driven scoring works without whitelists.
    gd.buffs.insert(
        "TEST_SPD_REAL".into(),
        dd1_model::BuffDef {
            id: "TEST_SPD_REAL".into(),
            stat_type: "combat_stat_add".into(),
            stat_sub_type: "speed_rating".into(),
            amount: 2.0,
            is_false_rule: false,
            ..Default::default()
        },
    );
    gd.buffs.insert(
        "TEST_HEAL_REAL".into(),
        dd1_model::BuffDef {
            id: "TEST_HEAL_REAL".into(),
            stat_type: "hp_heal_percent".into(),
            stat_sub_type: String::new(),
            amount: 0.20,
            is_false_rule: false,
            ..Default::default()
        },
    );
    gd.buffs.insert(
        "TEST_FALSE_RULE_TRAP".into(),
        dd1_model::BuffDef {
            id: "TEST_FALSE_RULE_TRAP".into(),
            stat_type: "combat_stat_add".into(),
            stat_sub_type: "speed_rating".into(),
            amount: 10.0,
            is_false_rule: true,
            ..Default::default()
        },
    );
    gd.quirks.insert(
        "dlc_custom_speed".into(),
        dd1_model::QuirkDef {
            id: "dlc_custom_speed".into(),
            is_positive: true,
            buffs: vec!["TEST_SPD_REAL".into()],
            ..Default::default()
        },
    );
    gd.quirks.insert(
        "dlc_custom_heal".into(),
        dd1_model::QuirkDef {
            id: "dlc_custom_heal".into(),
            is_positive: true,
            buffs: vec!["TEST_HEAL_REAL".into()],
            ..Default::default()
        },
    );
    gd.quirks.insert(
        "dlc_false_rule_dummy".into(),
        dd1_model::QuirkDef {
            id: "dlc_false_rule_dummy".into(),
            is_positive: true,
            buffs: vec!["TEST_FALSE_RULE_TRAP".into()],
            ..Default::default()
        },
    );

    let quirks = vec![
        quirk("dlc_false_rule_dummy", "假规则占位", true, false, false),
        quirk("dlc_custom_speed", "神速测试", true, false, false),
        quirk("dlc_custom_heal", "圣疗测试", true, false, false),
    ];
    let formatted = dd1_server::format_key_quirks(&quirks, &gd);
    assert!(formatted.contains("+神速测试"), "got: {formatted}");
    assert!(formatted.contains("+圣疗测试"), "got: {formatted}");
    assert!(
        !formatted.contains("假规则占位"),
        "is_false_rule buff must be skipped: {formatted}"
    );
    Ok(())
}

#[test]
fn inspect_contracts_curio_all_hero_structured_hamlet_chinese_and_arena_event() -> TestResult {
    let mut bundle = build_rich_bundle(
        vec![HeroSnapshot {
            guid: 7,
            name: "昆切尔布斯".into(),
            hero_class: "plague_doctor".into(),
            class_name_zh: "瘟疫医生".into(),
            resolve_level: 1,
            status: "available".into(),
            hp: 22.0,
            max_hp: 22.0,
            stress: 94.0,
            weapon_rank: 0,
            armour_rank: 1,
            affliction_type_id: Some("abusive".into()),
            unlocked_combat_skills: vec!["blinding_gas".into(), "battlefield_medicine".into()],
            selected_combat_skills: vec!["blinding_gas".into()],
            combat_skill_levels: BTreeMap::from([
                ("blinding_gas".into(), 1),
                ("battlefield_medicine".into(), 0),
            ]),
            unlocked_camping_skills: vec!["encourage".into()],
            trinkets: vec!["speed_stone".into()],
            quirks: vec![quirk("warrior_of_light", "光明战士", true, false, false)],
            ..Default::default()
        }],
        GameData::default(),
    )?;

    // Inject localized strings & DLC curio + building upgrades + town event
    let gd = Arc::make_mut(&mut bundle.gamedata);
    gd.localization_zh.insert(
        "combat_skill_name_plague_doctor_blinding_gas".into(),
        vec!["致盲毒气".into()],
    );
    gd.localization_zh.insert(
        "str_inventory_title_trinketspeed_stone".into(),
        vec!["速度石".into()],
    );
    gd.localization_zh.insert(
        "str_quirk_description_warrior_of_light".into(),
        vec!["高光伤害+10%".into()],
    );
    gd.curios.insert(
        "shamblers_altar".into(),
        CurioDef {
            id: "shamblers_altar".into(),
            display_name: "Shambler's Altar".into(),
            name_zh: "跛行者祭坛".into(),
            region: "ALL".into(),
            barehand_risk: "none".into(),
            barehand_summary: "徒手无效果".into(),
            ..Default::default()
        },
    );
    gd.curios.insert(
        "alchemy_table".into(),
        CurioDef {
            id: "alchemy_table".into(),
            display_name: "Alchemy Table".into(),
            name_zh: "炼金台".into(),
            region: "Ruins".into(),
            barehand_risk: "high".into(),
            barehand_summary: "徒手高危".into(),
            ..Default::default()
        },
    );
    gd.curios.insert(
        "wine_crate".into(),
        CurioDef {
            id: "wine_crate".into(),
            display_name: "Wine Crate".into(),
            name_zh: "红酒箱".into(),
            region: "Courtyard".into(),
            barehand_risk: "safe".into(),
            barehand_summary: "徒手安全".into(),
            ..Default::default()
        },
    );

    // 1) LocalizationRef source fallback for arena_first
    let loc = dd1_gamedata::LocalizationRef::new(&bundle.gamedata.localization_zh);
    assert_eq!(loc.town_event_name("arena_first"), Some("马戏团开张"));

    // 2) inspect curio all: general_curios == ALL, regional_curios == non-ALL; DLC region works
    let curio_all = render_inspect(&bundle, "curio", Some("all"))?;
    let gen_arr = curio_all.data["general_curios"]
        .as_array()
        .ok_or("missing general_curios")?;
    let reg_arr = curio_all.data["regional_curios"]
        .as_array()
        .ok_or("missing regional_curios")?;
    assert_eq!(gen_arr.len(), 1);
    assert_eq!(gen_arr[0]["id"], "shamblers_altar");
    assert_eq!(reg_arr.len(), 2);
    assert!(reg_arr.iter().all(|c| c["region"] != "ALL"));

    let curio_dlc = render_inspect(&bundle, "curio", Some("courtyard"))?;
    let dlc_reg = curio_dlc.data["regional_curios"]
        .as_array()
        .ok_or("missing dlc curios")?;
    assert_eq!(dlc_reg.len(), 1);
    assert_eq!(dlc_reg[0]["id"], "wine_crate");

    // 3) inspect hero: structured data + 1-based weapon/armour + skill levels + affliction
    let hero_res = render_inspect(&bundle, "hero", Some("7"))?;
    assert!(
        hero_res.markdown.contains("武器 Lv1 / 护甲 Lv2"),
        "md:\n{}",
        hero_res.markdown
    );
    assert!(
        hero_res.markdown.contains("致盲毒气(Lv2)"),
        "md:\n{}",
        hero_res.markdown
    );
    assert!(
        hero_res.markdown.contains("折磨：暴虐"),
        "md:\n{}",
        hero_res.markdown
    );
    assert_eq!(hero_res.data["affliction_name_zh"], "暴虐");
    assert_eq!(hero_res.data["combat_skills"][0]["name_zh"], "致盲毒气");
    assert_eq!(hero_res.data["combat_skills"][0]["level"], 2);
    assert_eq!(hero_res.data["trinkets"][0]["name_zh"], "速度石");
    assert_eq!(
        hero_res.data["quirk_descriptions"]["warrior_of_light"],
        "高光伤害+10%"
    );

    // 4) inspect hamlet & brief: zero English upgrade tree keys, horizon keys, or raw arena_first ID
    bundle.snapshot.town_event = Some(TownEventRef {
        id: "arena_first".into(),
        name_zh: loc
            .town_event_name("arena_first")
            .unwrap_or("arena_first")
            .into(),
    });
    bundle.snapshot.buildings = vec![
        BuildingSnapshot {
            id: "abbey".into(),
            name_zh: "修道院".into(),
            unlocked: true,
            unlock_hint: String::new(),
            upgrades: BTreeMap::from([
                ("flagellation".into(), 1),
                ("meditation".into(), 0),
                ("prayer".into(), 0),
            ]),
        },
        BuildingSnapshot {
            id: "stage_coach".into(),
            name_zh: "驿站马车".into(),
            unlocked: true,
            unlock_hint: String::new(),
            upgrades: BTreeMap::from([("numrecruits".into(), 1), ("rostersize".into(), 0)]),
        },
    ];
    let brief_md = render_brief(&bundle);
    assert!(
        brief_md.contains("马戏团开张"),
        "brief missing Chinese event:\n{brief_md}"
    );
    assert!(
        !brief_md.contains("arena_first"),
        "brief leaked arena_first:\n{brief_md}"
    );

    let hamlet_res = render_inspect(&bundle, "hamlet", None)?;
    assert!(hamlet_res.markdown.contains("本周城镇事件：马戏团开张"));
    assert!(hamlet_res.markdown.contains("忏悔室(苦修) Lv1"));
    assert!(hamlet_res.markdown.contains("马车网络 Lv1"));
    assert!(hamlet_res.markdown.contains("[近期]"));
    for leaked in [
        "flagellation",
        "meditation",
        "prayer",
        "numrecruits",
        "short_term",
        "arena_first",
    ] {
        assert!(
            !hamlet_res.markdown.contains(leaked),
            "inspect hamlet leaked English key `{leaked}`:\n{}",
            hamlet_res.markdown
        );
    }
    Ok(())
}

#[tokio::test]
async fn live_state_async_caches_mismatched_external_plan_without_clobbering() -> TestResult {
    let tmp = temp_dir("state_async_cas");
    let game_dir = tmp.join("game");
    let save_dir = tmp.join("saves").join("profile_0");
    let data_dir = tmp.join("data");
    write_game_dir(&game_dir, "v1")?;
    write_established_save(&save_dir, "并发状态测试", 3, 7000, false)?;

    let cfg = ResolvedConfig::resolve(&RuntimeOverrides {
        game_dir: Some(game_dir),
        save_dir: Some(save_dir),
        data_dir: Some(data_dir),
        ..Default::default()
    })?;
    let runtime = Arc::new(AdvisorRuntime::with_calculator(
        cfg.clone(),
        Arc::new(StubCalculator::new()),
    ));
    let state = AppState::bootstrap(runtime).await?;
    let initial = state.try_snapshot_bundle_async().await?;
    let initial_plan_id = initial.plan_state.plan.plan_id.clone();

    // Write a mismatched external plan_state.json (different week = 99) on disk.
    let mut bad_state = initial.plan_state.clone();
    bad_state.week = 99;
    bad_state.plan.plan_id = "w99-mismatched".into();
    thread::sleep(Duration::from_millis(25));
    save_plan_state(&cfg.plan_state_path(), &bad_state)?;

    // First async read ignores mismatched external plan and caches ignored_plan_stamp;
    // second async read returns exact same Arc pointer in O(1) without clobbering.
    let b1 = state.try_snapshot_bundle_async().await?;
    let b2 = state.try_snapshot_bundle_async().await?;
    assert_eq!(b1.plan_state.plan.plan_id, initial_plan_id);
    assert!(Arc::ptr_eq(&initial, &b1));
    assert!(Arc::ptr_eq(&b1, &b2));

    fs::remove_dir_all(&tmp)?;
    Ok(())
}
