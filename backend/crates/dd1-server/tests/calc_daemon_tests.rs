use anyhow::Result;
use axum::body::Body;
use axum::http::{Method, Request, StatusCode};
use dd1_model::{
    BudgetSummary, BuildingSnapshot, CalcRequest, CalcResponse, ChecklistItem, ChecklistMatcher,
    GameData, HamletAdvice, HeroQuirk, HeroSnapshot, NomadTrinket, PlanState, QuestRewards,
    QuestSnapshot, RiskMode, SaveSnapshot, StorageTrinket, Wallet, SCHEMA_VERSION,
};
use dd1_server::{
    build_router, AdvisorBundle, AdvisorRuntime, AppState, DaemonConfig, DaemonPythonCalcBridge,
    PlanCalculator, ResolvedConfig, RuntimeOverrides,
};
use http_body_util::BodyExt;
use serde_json::Value;
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;
use std::thread;
use std::time::{Duration, Instant};
use tower::ServiceExt;

type TestResult = Result<(), Box<dyn std::error::Error>>;

fn project_root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .join("..")
}

fn calc_dir() -> PathBuf {
    project_root().join("calc")
}

fn real_gamedata_calc_path() -> PathBuf {
    project_root().join("data").join("gamedata_calc.json")
}

fn venv_python() -> Result<PathBuf> {
    #[cfg(windows)]
    let path = calc_dir().join(".venv").join("Scripts").join("python.exe");
    #[cfg(not(windows))]
    let path = calc_dir().join(".venv").join("bin").join("python");
    if !path.is_file() {
        anyhow::bail!("测试需要本地 Python 虚拟环境：{}", path.display());
    }
    Ok(path)
}

fn unique_temp_dir(tag: &str) -> Result<PathBuf> {
    static SEQ: AtomicUsize = AtomicUsize::new(0);
    let n = SEQ.fetch_add(1, Ordering::Relaxed);
    let dir =
        std::env::temp_dir().join(format!("dd1_daemon_test_{tag}_{}_{n}", std::process::id()));
    let _ = fs::remove_dir_all(&dir);
    fs::create_dir_all(&dir)?;
    Ok(dir)
}

fn realistic_calc_request(gamedata_path: &Path, seed: i64) -> CalcRequest {
    let mut skills_crusader = BTreeMap::new();
    skills_crusader.insert("smite".into(), 0);
    skills_crusader.insert("zealous_accusation".into(), 0);
    skills_crusader.insert("stunning_blow".into(), 0);
    skills_crusader.insert("inspiring_cry".into(), 0);

    let mut skills_vestal = BTreeMap::new();
    skills_vestal.insert("judgement".into(), 0);
    skills_vestal.insert("dazzling_light".into(), 0);
    skills_vestal.insert("divine_grace".into(), 0);
    skills_vestal.insert("gods_comfort".into(), 0);

    let mut skills_hwm = BTreeMap::new();
    skills_hwm.insert("wicked_slice".into(), 0);
    skills_hwm.insert("pistol_shot".into(), 0);
    skills_hwm.insert("duelist_advance".into(), 0);
    skills_hwm.insert("point_blank_shot".into(), 0);

    let mut skills_pd = BTreeMap::new();
    skills_pd.insert("noxious_blast".into(), 0);
    skills_pd.insert("plague_grenade".into(), 0);
    skills_pd.insert("blinding_gas".into(), 0);
    skills_pd.insert("battlefield_medicine".into(), 0);

    let mk_hero = |guid: u32,
                   name: &str,
                   cls: &str,
                   cls_zh: &str,
                   stress: f32,
                   skills: BTreeMap<String, u32>,
                   quirks: Vec<HeroQuirk>| HeroSnapshot {
        guid,
        name: name.into(),
        hero_class: cls.into(),
        class_name_zh: cls_zh.into(),
        resolve_level: 1,
        resolve_xp: 4,
        weapon_rank: 0,
        armour_rank: 0,
        hp: 30.0,
        base_max_hp: 30.0,
        max_hp: 30.0,
        stress,
        status: "available".into(),
        selected_combat_skills: skills.keys().cloned().collect(),
        unlocked_combat_skills: skills.keys().cloned().collect(),
        combat_skill_levels: skills,
        quirks,
        ..Default::default()
    };

    let roster = vec![
        mk_hero(
            1,
            "Reynauld",
            "crusader",
            "十字军",
            28.0,
            skills_crusader.clone(),
            vec![HeroQuirk {
                id: "kleptomaniac".into(),
                name_zh: "盗窃癖".into(),
                is_positive: false,
                is_disease: false,
                is_locked: false,
                is_new: false,
            }],
        ),
        mk_hero(
            2,
            "Dismas",
            "highwayman",
            "强盗",
            22.0,
            skills_hwm.clone(),
            vec![],
        ),
        mk_hero(3, "Junia", "vestal", "修女", 18.0, skills_vestal, vec![]),
        mk_hero(
            4,
            "Paracelsus",
            "plague_doctor",
            "瘟疫医生",
            25.0,
            skills_pd,
            vec![],
        ),
    ];

    let mut coach_upgrades = BTreeMap::new();
    coach_upgrades.insert("numrecruits".into(), 0);
    coach_upgrades.insert("rostersize".into(), 0);

    let snapshot = SaveSnapshot {
        estate_name: "Daemon集成庄园".into(),
        game_mode: "base".into(),
        week: 3,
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
        roster,
        stage_coach_recruits: vec![mk_hero(
            13,
            "帕米拉",
            "highwayman",
            "强盗",
            0.0,
            skills_hwm,
            vec![],
        )],
        buildings: vec![
            BuildingSnapshot {
                id: "stage_coach".into(),
                name_zh: "驿站马车".into(),
                unlocked: true,
                upgrades: coach_upgrades,
                ..Default::default()
            },
            BuildingSnapshot {
                id: "abbey".into(),
                name_zh: "教堂".into(),
                unlocked: true,
                ..Default::default()
            },
            BuildingSnapshot {
                id: "tavern".into(),
                name_zh: "酒馆".into(),
                unlocked: true,
                ..Default::default()
            },
            BuildingSnapshot {
                id: "sanitarium".into(),
                name_zh: "疗养院".into(),
                unlocked: true,
                ..Default::default()
            },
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
    };

    CalcRequest {
        schema_version: SCHEMA_VERSION,
        gamedata_path: gamedata_path.to_string_lossy().into_owned(),
        snapshot,
        history: Vec::new(),
        risk_mode: RiskMode::Balanced,
        seed,
        constraints: None,
    }
}

#[cfg(windows)]
fn is_pid_running(pid: u32) -> Result<bool> {
    let output = Command::new("tasklist")
        .args(["/FI", &format!("PID eq {pid}"), "/FO", "CSV", "/NH"])
        .output()?;
    let stdout = String::from_utf8_lossy(&output.stdout);
    let pid_text = pid.to_string();
    for line in stdout.lines() {
        let mut cols = line.split("\",\"");
        let _image = cols.next();
        if let Some(col_pid) = cols.next() {
            if col_pid.trim_matches('"').trim() == pid_text {
                return Ok(true);
            }
        }
    }
    Ok(false)
}

#[cfg(not(windows))]
fn is_pid_running(pid: u32) -> Result<bool> {
    let status = Command::new("kill")
        .args(["-0", &pid.to_string()])
        .status()?;
    Ok(status.success())
}

fn wait_for_pid_exit(pid: u32, max_wait: Duration) -> Result<bool> {
    let deadline = Instant::now() + max_wait;
    while Instant::now() < deadline {
        if !is_pid_running(pid)? {
            return Ok(true);
        }
        thread::sleep(Duration::from_millis(25));
    }
    Ok(!is_pid_running(pid)?)
}

fn stub_v2_response_json_py(plan_id_expr: &str) -> String {
    format!(
        r#"{{
            "schema_version": {SCHEMA_VERSION},
            "week": 3,
            "plan_id": {plan_id_expr},
            "generated_at": "2026-12-08T12:00:00+08:00",
            "budget_summary": {{
                "starting_gold": 11065,
                "planned_spend": 1000,
                "remaining_gold": 10065,
                "fiscal_stage": "ample",
                "fiscal_stage_zh": "宽裕",
                "cash_buffer_target": 1200,
                "projected_net_cashflow": 3000,
                "breakdown": {{
                    "skills_gear": 0,
                    "sanitarium_stress": 0,
                    "nomad_trinkets": 0,
                    "provisions": 1000
                }},
                "deferred_or_skipped": []
            }},
            "checklist": [],
            "quest_recommendations": [],
            "hamlet_advice": {{
                "recruits": [],
                "hero_management": [],
                "building_priorities": [],
                "nomad_trinket_advice": [],
                "horizon_warnings": [],
                "endgame_roster_tracker": {{
                    "target_lv6_count": 16,
                    "current_lv5_plus": 0,
                    "role_gaps": [],
                    "never_again_enforced": True,
                    "recommended_core_count": 16
                }},
                "past_trend_summary": ""
            }},
            "hero_quirk_highlights": {{}},
            "warnings": []
        }}"#
    )
}

/// Fault-injection test 1: two consecutive real daemon calculations with fixed
/// `DD1_CALC_TIMESTAMP` produce 100% byte-identical JSON and reuse the same worker PID.
#[test]
fn daemon_two_consecutive_runs_are_byte_identical_with_fixed_timestamp() -> TestResult {
    let py = venv_python()?;
    let gd_calc = real_gamedata_calc_path();
    assert!(
        gd_calc.is_file(),
        "real data/gamedata_calc.json must exist at {}",
        gd_calc.display()
    );

    let cdir = calc_dir();
    let py_clone = py.clone();
    let mut cfg = DaemonConfig::new(cdir.clone());
    cfg.command_factory = Some(Arc::new(move |gd_path: &str| {
        let mut cmd = Command::new(&py_clone);
        cmd.current_dir(&cdir)
            .args(["-m", "dd1_calc", "--daemon", "--gamedata", gd_path])
            .env("PYTHONUTF8", "1")
            .env("PYTHONIOENCODING", "utf-8")
            .env("DD1_CALC_TIMESTAMP", "2026-12-08T12:00:00+08:00");
        cmd
    }));

    let bridge = DaemonPythonCalcBridge::with_config(cfg);
    // Strict lazy start: no subprocess exists prior to first calculate().
    assert!(bridge.active_pid().is_none());
    assert_eq!(bridge.worker_mode(), "daemon");

    let req = realistic_calc_request(&gd_calc, 20261208);
    assert_request_ids_exist_in_gamedata(&req, &gd_calc)?;
    let resp1 = bridge.calculate(&req)?;
    let pid1 = bridge
        .active_pid()
        .ok_or("daemon must be running after first calculate")?;
    let resp2 = bridge.calculate(&req)?;
    let pid2 = bridge
        .active_pid()
        .ok_or("daemon must still be running after second calculate")?;

    assert_eq!(
        pid1, pid2,
        "daemon must reuse the same persistent worker PID"
    );
    assert_eq!(resp1.schema_version, SCHEMA_VERSION);
    assert_eq!(resp1.generated_at, "2026-12-08T12:00:00+08:00");

    let json1 = serde_json::to_string(&resp1)?;
    let json2 = serde_json::to_string(&resp2)?;
    assert_eq!(
        json1, json2,
        "consecutive daemon runs must be 100% byte-identical"
    );
    assert_eq!(bridge.worker_mode(), "daemon");
    Ok(())
}

/// Fault-injection test 2: first request stalls and hits short timeout -> kills process tree
/// and rebuilds worker -> next request matches `id` cleanly with zero cross-talk.
#[test]
fn daemon_timeout_kills_tree_restarts_and_prevents_id_mismatch() -> TestResult {
    let py = venv_python()?;
    let tmp = unique_temp_dir("timeout_restart")?;
    let state_file = tmp.join("boot_count.txt");
    let pid_file = tmp.join("hung_pid.txt");
    let script_path = tmp.join("mock_timeout_daemon.py");

    let resp_py = stub_v2_response_json_py(r#"f"recovered-{req_id}""#);
    let script = format!(
        r#"import json, os, sys, time
state_path = sys.argv[1]
pid_path = sys.argv[2]
count = int(open(state_path).read().strip()) if os.path.exists(state_path) else 0
count += 1
open(state_path, "w").write(str(count))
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
    if count == 1:
        open(pid_path, "w").write(str(os.getpid()))
        time.sleep(15)
    resp = {resp_py}
    sys.stdout.write(json.dumps({{"id": req_id, "ok": True, "elapsed_ms": 1, "response": resp}}) + "\n")
    sys.stdout.flush()
"#
    );
    fs::write(&script_path, script)?;

    let mut cfg = DaemonConfig::new(calc_dir());
    cfg.request_timeout = Duration::from_millis(300);
    cfg.write_timeout = Duration::from_millis(200);
    let py_clone = py.clone();
    let script_clone = script_path.clone();
    let state_clone = state_file.clone();
    let pid_clone = pid_file.clone();
    cfg.command_factory = Some(Arc::new(move |_| {
        let mut cmd = Command::new(&py_clone);
        cmd.arg(&script_clone).arg(&state_clone).arg(&pid_clone);
        cmd
    }));

    let bridge = DaemonPythonCalcBridge::with_config(cfg);
    let req = realistic_calc_request(&tmp.join("unused.json"), 1);

    let started = Instant::now();
    let err = match bridge.calculate(&req) {
        Ok(_) => return Err("first hung request must time out".into()),
        Err(e) => e,
    };
    let elapsed = started.elapsed();
    assert!(
        format!("{err:#}").contains("超时"),
        "expected timeout error, got: {err:#}"
    );
    assert!(
        elapsed < Duration::from_secs(3),
        "timeout took too long: {elapsed:?}"
    );
    assert!(bridge.active_pid().is_none());
    assert_eq!(bridge.worker_mode(), "daemon");

    let hung_pid: u32 = fs::read_to_string(&pid_file)?.trim().parse()?;
    assert!(
        wait_for_pid_exit(hung_pid, Duration::from_secs(1))?,
        "timed-out daemon PID {hung_pid} must be terminated"
    );

    let resp = bridge.calculate(&req)?;
    let new_pid = bridge
        .active_pid()
        .ok_or("restarted daemon must have an active PID")?;
    assert_ne!(new_pid, hung_pid);
    assert_eq!(
        resp.plan_id, "recovered-r-2",
        "request id must strictly match next monotonic sequence without cross-talk"
    );
    assert_eq!(bridge.worker_mode(), "daemon");

    drop(bridge);
    let _ = fs::remove_dir_all(&tmp);
    Ok(())
}

/// Anti-deadlock companion test: >64 KB request sent to a hung child that never reads stdin
/// hits bounded `write_timeout` and releases the mutex without blocking indefinitely.
#[test]
fn daemon_large_stdin_write_to_hung_child_hits_bounded_write_timeout() -> TestResult {
    let py = venv_python()?;
    let tmp = unique_temp_dir("stdin_bounded")?;
    let script_path = tmp.join("mock_silent_stdin.py");
    let script = format!(
        r#"import json, os, sys, time
sys.stdout.write(json.dumps({{"type": "ready", "schema_version": {SCHEMA_VERSION}, "pid": os.getpid(), "load_ms": 1}}) + "\n")
sys.stdout.flush()
time.sleep(20)
"#
    );
    fs::write(&script_path, script)?;

    let mut cfg = DaemonConfig::new(calc_dir());
    cfg.write_timeout = Duration::from_millis(200);
    cfg.request_timeout = Duration::from_millis(500);
    let py_clone = py.clone();
    let script_clone = script_path.clone();
    cfg.command_factory = Some(Arc::new(move |_| {
        let mut cmd = Command::new(&py_clone);
        cmd.arg(&script_clone);
        cmd
    }));

    let bridge = DaemonPythonCalcBridge::with_config(cfg);
    let mut huge_req = realistic_calc_request(&tmp.join("unused.json"), 7);
    // Inflate payload well beyond 64 KB Windows pipe buffer (to ~200 KB).
    huge_req.snapshot.estate_name = "A".repeat(200 * 1024);

    let started = Instant::now();
    let res = bridge.calculate(&huge_req);
    let elapsed = started.elapsed();
    assert!(
        res.is_err(),
        "hung stdin write must fail with bounded timeout"
    );
    assert!(
        elapsed < Duration::from_secs(3),
        "large stdin write must not deadlock mutex: {elapsed:?}"
    );

    drop(bridge);
    let _ = fs::remove_dir_all(&tmp);
    Ok(())
}

/// Fault-injection test 3: >= 256 KB stderr burst never deadlocks pipe AND `ok: false` business
/// errors neither kill the healthy worker nor trip the circuit breaker (same PID serves next ok).
#[test]
fn daemon_drains_large_stderr_without_deadlock_and_ok_false_never_trips_circuit() -> TestResult {
    let py = venv_python()?;
    let tmp = unique_temp_dir("stderr_business_err")?;
    let script_path = tmp.join("mock_stderr_daemon.py");

    let resp_py = stub_v2_response_json_py(r#"f"healthy-pid-{os.getpid()}""#);
    let script = format!(
        r#"import json, os, sys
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
    seed = frame["request"]["seed"]
    if seed == 999:
        # Burst >= 256 KB to stderr (300 KB) before replying ok=false.
        chunk = ("E" * 1023 + "\n") * 300
        sys.stderr.write(chunk)
        sys.stderr.flush()
        sys.stdout.write(json.dumps({{"id": req_id, "ok": False, "error": "模拟业务约束冲突"}}) + "\n")
        sys.stdout.flush()
    else:
        resp = {resp_py}
        sys.stdout.write(json.dumps({{"id": req_id, "ok": True, "elapsed_ms": 1, "response": resp}}) + "\n")
        sys.stdout.flush()
"#
    );
    fs::write(&script_path, script)?;

    let mut cfg = DaemonConfig::new(calc_dir());
    cfg.request_timeout = Duration::from_secs(5);
    let py_clone = py.clone();
    let script_clone = script_path.clone();
    cfg.command_factory = Some(Arc::new(move |_| {
        let mut cmd = Command::new(&py_clone);
        cmd.arg(&script_clone);
        cmd
    }));

    let bridge = DaemonPythonCalcBridge::with_config(cfg);
    let bad_req = realistic_calc_request(&tmp.join("unused.json"), 999);

    // Send 4 business errors (> 3 circuit threshold) each preceded by 300 KB stderr.
    let mut stable_pid = None;
    for _ in 0..4 {
        let err = match bridge.calculate(&bad_req) {
            Ok(_) => return Err("expected business error".into()),
            Err(e) => e,
        };
        assert!(format!("{err:#}").contains("模拟业务约束冲突"));
        let pid = bridge
            .active_pid()
            .ok_or("healthy worker must stay alive after ok=false")?;
        if let Some(prev) = stable_pid {
            assert_eq!(pid, prev, "ok=false must not restart worker");
        } else {
            stable_pid = Some(pid);
        }
        assert_eq!(
            bridge.worker_mode(),
            "daemon",
            "ok=false must never trip circuit breaker"
        );
    }

    let ok_req = realistic_calc_request(&tmp.join("unused.json"), 42);
    let resp = bridge.calculate(&ok_req)?;
    let pid_after = bridge
        .active_pid()
        .ok_or("worker must still be alive after ok=true")?;
    let expected_pid = stable_pid.ok_or("missing stable pid")?;
    assert_eq!(
        pid_after, expected_pid,
        "normal request must reuse exact same PID"
    );
    assert_eq!(resp.plan_id, format!("healthy-pid-{expected_pid}"));
    assert_eq!(bridge.worker_mode(), "daemon");

    drop(bridge);
    let _ = fs::remove_dir_all(&tmp);
    Ok(())
}

struct CountingFallback {
    calls: AtomicUsize,
}

impl CountingFallback {
    fn new() -> Self {
        Self {
            calls: AtomicUsize::new(0),
        }
    }

    fn count(&self) -> usize {
        self.calls.load(Ordering::SeqCst)
    }
}

impl PlanCalculator for CountingFallback {
    fn calculate(&self, req: &CalcRequest) -> Result<CalcResponse> {
        let n = self.calls.fetch_add(1, Ordering::SeqCst) + 1;
        Ok(CalcResponse {
            schema_version: SCHEMA_VERSION,
            week: req.snapshot.week,
            plan_id: format!("fallback-plan-{n}"),
            generated_at: "2026-12-08T12:00:00+08:00".into(),
            budget_summary: BudgetSummary::default(),
            checklist: Vec::new(),
            quest_recommendations: Vec::new(),
            hamlet_advice: HamletAdvice::default(),
            hero_quirk_highlights: BTreeMap::new(),
            warnings: Vec::new(),
        })
    }
}

/// Fault-injection test 4: 3 crashes within 60s trip `CircuitOpen` (`oneshot_fallback`),
/// cooldown=50ms suppresses respawns, and after 60ms a healthy half-open probe restores `"daemon"`.
/// Also verifies live `GET /api/status` reports `calc_worker_mode` transitions in real time.
#[tokio::test]
async fn daemon_circuit_opens_after_3_crashes_and_half_open_recovers_after_cooldown() -> TestResult
{
    let py = venv_python()?;
    let tmp = unique_temp_dir("circuit_half_open")?;
    let mode_file = tmp.join("mode.txt");
    let spawns_file = tmp.join("spawns.txt");
    let script_path = tmp.join("mock_crash_daemon.py");

    fs::write(&mode_file, "crash")?;
    let resp_py = stub_v2_response_json_py(r#""daemon-recovered""#);
    let script = format!(
        r#"import json, os, sys
mode_path = sys.argv[1]
spawns_path = sys.argv[2]
with open(spawns_path, "a") as f:
    f.write("1\n")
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
    mode = open(mode_path).read().strip()
    if mode == "crash":
        sys.exit(2)
    resp = {resp_py}
    sys.stdout.write(json.dumps({{"id": req_id, "ok": True, "elapsed_ms": 1, "response": resp}}) + "\n")
    sys.stdout.flush()
"#
    );
    fs::write(&script_path, script)?;

    let fallback = Arc::new(CountingFallback::new());
    let mut cfg = DaemonConfig::new(calc_dir());
    cfg.circuit_cooldown = Duration::from_millis(50);
    cfg.fallback = Some(Arc::clone(&fallback) as Arc<dyn PlanCalculator>);
    let py_clone = py.clone();
    let script_clone = script_path.clone();
    let mode_clone = mode_file.clone();
    let spawns_clone = spawns_file.clone();
    cfg.command_factory = Some(Arc::new(move |_| {
        let mut cmd = Command::new(&py_clone);
        cmd.arg(&script_clone).arg(&mode_clone).arg(&spawns_clone);
        cmd
    }));

    let bridge = Arc::new(DaemonPythonCalcBridge::with_config(cfg));
    let resolved = ResolvedConfig::resolve(&RuntimeOverrides::default())?;
    let runtime = Arc::new(AdvisorRuntime::with_calculator(
        resolved.clone(),
        Arc::clone(&bridge) as Arc<dyn PlanCalculator>,
    ));
    let bundle = AdvisorBundle {
        config: resolved.clone(),
        gamedata: Arc::new(GameData::default()),
        snapshot: SaveSnapshot {
            estate_name: "熔断测试".into(),
            game_mode: "base".into(),
            week: 3,
            ..Default::default()
        },
        save_fingerprint: "fp_cb".into(),
        plan_state: PlanState {
            schema_version: SCHEMA_VERSION,
            week: 3,
            risk_mode: RiskMode::Balanced,
            locked_at: "2026-12-08T12:00:00+08:00".into(),
            last_synced_at: "2026-12-08T12:00:00+08:00".into(),
            save_fingerprint: "fp_cb".into(),
            profile_key: resolved.profile_key,
            game_fingerprint: "gd_cb".into(),
            planned_in_raid: false,
            active_constraints: None,
            plan_stale_reason: None,
            plan: CalcResponse {
                schema_version: SCHEMA_VERSION,
                week: 3,
                plan_id: "w3-init".into(),
                generated_at: "2026-12-08T12:00:00+08:00".into(),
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
    let router = build_router(AppState::from_bundle(runtime, bundle));
    let req = realistic_calc_request(&tmp.join("unused.json"), 1);

    // Crash 1 & Crash 2: still in daemon mode, no fallback yet.
    assert!(bridge.calculate(&req).is_err());
    assert_eq!(bridge.worker_mode(), "daemon");
    assert_eq!(fallback.count(), 0);

    assert!(bridge.calculate(&req).is_err());
    assert_eq!(bridge.worker_mode(), "daemon");
    assert_eq!(fallback.count(), 0);

    // Crash 3: trips CircuitOpen immediately and falls back to oneshot_fallback.
    let resp3 = bridge.calculate(&req)?;
    assert_eq!(resp3.plan_id, "fallback-plan-1");
    assert_eq!(bridge.worker_mode(), "oneshot_fallback");
    assert_eq!(fallback.count(), 1);
    assert_eq!(
        query_status_worker_mode(&router).await?,
        Some("oneshot_fallback".into())
    );

    let spawns_before_cooldown = fs::read_to_string(&spawns_file)?.lines().count();
    assert_eq!(spawns_before_cooldown, 3);

    // Request 4 within 50ms cooldown goes straight to fallback without spawning a new daemon.
    let resp4 = bridge.calculate(&req)?;
    assert_eq!(resp4.plan_id, "fallback-plan-2");
    assert_eq!(fallback.count(), 2);
    assert_eq!(
        fs::read_to_string(&spawns_file)?.lines().count(),
        spawns_before_cooldown
    );

    // Restore healthy script & wait past 50ms cooldown -> half-open probe recovers daemon mode.
    fs::write(&mode_file, "ok")?;
    thread::sleep(Duration::from_millis(65));

    let resp5 = bridge.calculate(&req)?;
    assert_eq!(resp5.plan_id, "daemon-recovered");
    assert_eq!(
        fallback.count(),
        2,
        "half-open recovery must NOT hit fallback"
    );
    assert_eq!(bridge.worker_mode(), "daemon");
    assert_eq!(
        query_status_worker_mode(&router).await?,
        Some("daemon".into())
    );

    drop(router);
    drop(bridge);
    let _ = fs::remove_dir_all(&tmp);
    Ok(())
}

async fn query_status_worker_mode(router: &axum::Router) -> Result<Option<String>> {
    let resp = router
        .clone()
        .oneshot(
            Request::builder()
                .method(Method::GET)
                .uri("/api/status")
                .body(Body::empty())?,
        )
        .await?;
    assert_eq!(resp.status(), StatusCode::OK);
    let bytes = resp.into_body().collect().await?.to_bytes();
    let json: Value = serde_json::from_slice(&bytes)?;
    Ok(json["calc_worker_mode"].as_str().map(str::to_owned))
}

/// Fault-injection test 5: dropping `DaemonPythonCalcBridge` terminates its exact child PID
/// within 1 second, leaving zero orphan `python.exe` processes.
#[test]
fn daemon_drop_leaves_zero_orphan_python_processes() -> TestResult {
    let gd_calc = real_gamedata_calc_path();
    assert!(gd_calc.is_file(), "missing {}", gd_calc.display());

    let bridge = DaemonPythonCalcBridge::new(calc_dir());
    let req = realistic_calc_request(&gd_calc, 55);
    let _ = bridge.calculate(&req)?;
    let tracked_pids = bridge.active_tracked_pids();
    assert!(
        !tracked_pids.is_empty(),
        "real daemon must expose active launcher/worker PIDs"
    );
    for &pid in &tracked_pids {
        assert!(
            is_pid_running(pid)?,
            "daemon PID {pid} should be alive before drop"
        );
    }

    drop(bridge);
    for pid in tracked_pids {
        assert!(
            wait_for_pid_exit(pid, Duration::from_secs(1))?,
            "orphan python process PID {pid} must exit within 1s after Drop"
        );
    }
    Ok(())
}

/// Integration test 6: real Rust `CalcRequest` -> Python `--daemon` (using `data/gamedata_calc.json`)
/// -> Rust `CalcResponse` -> full 14-variant `ChecklistMatcher` round-trip verification.
#[test]
fn real_rust_to_daemon_to_rust_and_all_14_checklist_matchers_roundtrip() -> TestResult {
    let gd_calc = real_gamedata_calc_path();
    assert!(gd_calc.is_file(), "missing {}", gd_calc.display());

    let bridge = DaemonPythonCalcBridge::new(calc_dir());
    let req = realistic_calc_request(&gd_calc, 2026);
    let resp = bridge.calculate(&req)?;

    assert_eq!(resp.schema_version, SCHEMA_VERSION);
    assert!(!resp.plan_id.is_empty());
    assert!(
        !resp.quest_recommendations.is_empty(),
        "real daemon must produce quest recommendations"
    );
    let top_route = &resp.quest_recommendations[0];
    assert!(matches!(
        top_route.strategy_role.as_str(),
        "steady_progress" | "cash_or_recovery" | "high_reward_push"
    ));
    assert!((0.0..=100.0).contains(&top_route.physics_metrics.t1_suppression_pct));
    assert!((0.0..=100.0).contains(&top_route.physics_metrics.affliction_risk_pct));
    assert!((0.0..=100.0).contains(&top_route.physics_metrics.deaths_door_risk_pct));
    assert!(matches!(
        resp.budget_summary.fiscal_stage.as_str(),
        "tight" | "balanced" | "ample"
    ));
    for item in &resp.checklist {
        let _ = item.matcher.matches(&req.snapshot);
    }

    // Verify all 14 ChecklistMatcher variants through full JSON round-trip & boundary semantics.
    verify_all_14_checklist_matchers()?;
    Ok(())
}

fn verify_all_14_checklist_matchers() -> TestResult {
    let all_14: Vec<ChecklistMatcher> = vec![
        ChecklistMatcher::RecruitHero { guid: 13 },
        ChecklistMatcher::BuildingUpgrade {
            building: "stage_coach".into(),
            tree: "numrecruits".into(),
            min_level: 1,
        },
        ChecklistMatcher::StressRelief {
            guid: 1,
            expected_activity: Some("prayer".into()),
        },
        ChecklistMatcher::SanitariumTreatment {
            guid: 2,
            expected_activity: Some("disease_treatment".into()),
        },
        ChecklistMatcher::DismissHero { guid: 8 },
        ChecklistMatcher::EquipTrinket {
            guid: 1,
            trinket_id: "sun_ring".into(),
        },
        ChecklistMatcher::UnlockSkill {
            guid: 1,
            skill_id: "holy_lance".into(),
        },
        ChecklistMatcher::EmbarkQuest {
            quest_id: "q_crypts_1".into(),
        },
        ChecklistMatcher::UpgradeWeapon {
            guid: 1,
            min_rank: 2,
        },
        ChecklistMatcher::UpgradeArmour {
            guid: 1,
            min_rank: 2,
        },
        ChecklistMatcher::UpgradeSkill {
            guid: 1,
            skill_id: "smite".into(),
            min_level: 2,
        },
        ChecklistMatcher::BuyNomadTrinket {
            trinket_id: "sun_ring".into(),
            min_owned_total: 1,
        },
        ChecklistMatcher::ExchangeHeirloom {
            from_type: "bust".into(),
            to_type: "portrait".into(),
            target_to_amount: 5,
            target_building: Some("guild".into()),
            target_tree: Some("cost".into()),
            min_level: Some(1),
            dependent_upgrades: Vec::new(),
        },
        ChecklistMatcher::LockQuirk {
            guid: 1,
            quirk_id: "warrior_of_light".into(),
            expected_activity: Some("treatment".into()),
        },
    ];
    assert_eq!(all_14.len(), 14);

    // Round-trip every matcher through ChecklistItem JSON (same wire shape as Python daemon).
    let mut roundtripped = Vec::with_capacity(14);
    for (idx, matcher) in all_14.iter().enumerate() {
        let item = ChecklistItem {
            id: format!("m-{idx}"),
            action_id: Some(format!("act:{idx}")),
            category: "test".into(),
            priority: idx as u32 + 1,
            title: format!("动作 {idx}"),
            reason: "契约校验".into(),
            cost_gold: 0,
            cost_heirlooms: BTreeMap::new(),
            matcher: matcher.clone(),
            completed: false,
        };
        let wire = serde_json::to_string(&item)?;
        let decoded: ChecklistItem = serde_json::from_str(&wire)?;
        assert_eq!(decoded.matcher, *matcher);
        roundtripped.push(decoded.matcher);
    }

    // 1. Baseline snapshot where NONE of the 14 matchers are satisfied yet.
    let base = SaveSnapshot {
        in_raid: false,
        wallet: Wallet {
            gold: 5000,
            bust: 9,
            portrait: 2,
            deed: 4,
            crest: 10,
            ..Default::default()
        },
        roster: vec![
            HeroSnapshot {
                guid: 1,
                status: "available".into(),
                stress: 20.0,
                // Low stress BUT afflicted -> StressRelief must remain false!
                affliction_type_id: Some("abusive".into()),
                weapon_rank: 1,
                armour_rank: 1,
                combat_skill_levels: BTreeMap::from([("smite".into(), 1)]),
                quirks: vec![HeroQuirk {
                    id: "warrior_of_light".into(),
                    name_zh: "光明战士".into(),
                    is_positive: true,
                    is_disease: false,
                    is_locked: false,
                    is_new: false,
                }],
                ..Default::default()
            },
            HeroSnapshot {
                guid: 2,
                // Wrong sanitarium wing ("treatment" instead of "disease_treatment") -> false!
                status: "staffed".into(),
                building_name: "sanitarium".into(),
                activity_id: "treatment".into(),
                ..Default::default()
            },
            HeroSnapshot {
                guid: 8,
                status: "available".into(),
                ..Default::default()
            },
        ],
        stage_coach_recruits: vec![HeroSnapshot {
            guid: 13,
            status: "available".into(),
            ..Default::default()
        }],
        buildings: vec![
            BuildingSnapshot {
                id: "stage_coach".into(),
                unlocked: true,
                upgrades: BTreeMap::from([("numrecruits".into(), 0)]),
                ..Default::default()
            },
            BuildingSnapshot {
                id: "guild".into(),
                unlocked: true,
                upgrades: BTreeMap::from([("cost".into(), 0)]),
                ..Default::default()
            },
        ],
        nomad_wagon_trinkets: vec![NomadTrinket {
            id: "sun_ring".into(),
            price: 12000,
            ..Default::default()
        }],
        ..Default::default()
    };
    for (idx, m) in roundtripped.iter().enumerate() {
        assert!(
            !m.matches(&base),
            "matcher #{idx} ({m:?}) must be false initially"
        );
    }

    // 2. Three-state guard: post-recruit hero matcher for unrecruited Stage Coach hero #13 -> false!
    let coach_weapon = ChecklistMatcher::UpgradeWeapon {
        guid: 13,
        min_rank: 1,
    };
    assert!(
        !coach_weapon.matches(&base),
        "unrecruited Stage Coach hero must NOT auto-complete post-recruit matcher"
    );
    // Once hero #99 is neither in roster nor in Stage Coach (dismissed/dead) -> true (no stuck item).
    let vanished_weapon = ChecklistMatcher::UpgradeWeapon {
        guid: 99,
        min_rank: 1,
    };
    assert!(vanished_weapon.matches(&base));

    // 3. Completed snapshot where ALL 14 matchers turn true (including exchange anti-regression via building).
    let done = SaveSnapshot {
        in_raid: true,
        wallet: Wallet {
            gold: 2000,
            bust: 0,
            // Portrait was already spent on guild.cost upgrade -> ExchangeHeirloom stays true!
            portrait: 0,
            deed: 4,
            crest: 4,
            ..Default::default()
        },
        roster: vec![
            HeroSnapshot {
                guid: 1,
                status: "staffed".into(),
                building_name: "abbey".into(),
                activity_id: "prayer".into(),
                stress: 10.0,
                affliction_type_id: None,
                trinkets: vec!["sun_ring".into()],
                unlocked_combat_skills: vec!["holy_lance".into()],
                weapon_rank: 2,
                armour_rank: 2,
                combat_skill_levels: BTreeMap::from([("smite".into(), 2)]),
                quirks: vec![HeroQuirk {
                    id: "warrior_of_light".into(),
                    name_zh: "光明战士".into(),
                    is_positive: true,
                    is_disease: false,
                    is_locked: true,
                    is_new: false,
                }],
                ..Default::default()
            },
            HeroSnapshot {
                guid: 2,
                status: "staffed".into(),
                building_name: "sanitarium".into(),
                activity_id: "disease_treatment".into(),
                ..Default::default()
            },
            HeroSnapshot {
                guid: 13,
                status: "available".into(),
                ..Default::default()
            },
        ],
        buildings: vec![
            BuildingSnapshot {
                id: "stage_coach".into(),
                unlocked: true,
                upgrades: BTreeMap::from([("numrecruits".into(), 1)]),
                ..Default::default()
            },
            BuildingSnapshot {
                id: "guild".into(),
                unlocked: true,
                upgrades: BTreeMap::from([("cost".into(), 1)]),
                ..Default::default()
            },
        ],
        trinket_storage: vec![StorageTrinket {
            id: "sun_ring".into(),
            count: 1,
            ..Default::default()
        }],
        nomad_wagon_trinkets: Vec::new(),
        ..Default::default()
    };
    for (idx, m) in roundtripped.iter().enumerate() {
        assert!(
            m.matches(&done),
            "matcher #{idx} ({m:?}) must be true when satisfied"
        );
    }

    // 4. LockQuirk also matches when hero is staffed in sanitarium `treatment` wing (not `disease_treatment`).
    let lock_matcher = ChecklistMatcher::LockQuirk {
        guid: 2,
        quirk_id: "tough".into(),
        expected_activity: Some("treatment".into()),
    };
    assert!(
        !lock_matcher.matches(&done),
        "staffed in disease_treatment must NOT satisfy LockQuirk"
    );
    let mut lock_in_treatment = done.clone();
    lock_in_treatment.roster[1].activity_id = "treatment".into();
    assert!(lock_matcher.matches(&lock_in_treatment));
    Ok(())
}

fn assert_request_ids_exist_in_gamedata(req: &CalcRequest, gd_path: &Path) -> TestResult {
    let gd = dd1_gamedata::load_gamedata(gd_path)?;
    for hero in req
        .snapshot
        .roster
        .iter()
        .chain(req.snapshot.stage_coach_recruits.iter())
    {
        let cls = gd
            .heroes
            .get(&hero.hero_class)
            .ok_or_else(|| format!("unknown hero_class `{}`", hero.hero_class))?;
        for skill_id in hero
            .unlocked_combat_skills
            .iter()
            .chain(hero.selected_combat_skills.iter())
            .chain(hero.combat_skill_levels.keys())
        {
            assert!(
                cls.combat_skills.contains_key(skill_id),
                "fictional combat skill `{}.{skill_id}` not found in real gamedata",
                hero.hero_class
            );
        }
        for trinket_id in &hero.trinkets {
            assert!(
                gd.trinkets.contains_key(trinket_id),
                "fictional trinket `{trinket_id}` not found in real gamedata"
            );
        }
        for quirk in &hero.quirks {
            assert!(
                gd.quirks.contains_key(&quirk.id),
                "fictional quirk `{}` not found in real gamedata",
                quirk.id
            );
        }
    }
    Ok(())
}

/// Regression test for R4-03: passing a relative `gamedata_calc.json` path must be normalized to
/// an absolute path before spawning the Python daemon with `current_dir(calc_dir)`.
#[test]
fn daemon_handles_relative_gamedata_path_without_empty_fallback() -> TestResult {
    let gd_calc = real_gamedata_calc_path();
    assert!(gd_calc.is_file(), "missing {}", gd_calc.display());

    // Compute a genuine relative path from current working directory (e.g. `../data/gamedata_calc.json`
    // when cargo runs in `backend/crates/dd1-server` -> `../../../data/gamedata_calc.json`).
    let cwd = std::env::current_dir()?;
    let abs_gd = std::path::absolute(&gd_calc)?;
    let rel_gd = make_relative_path(&cwd, &abs_gd);
    assert!(
        !rel_gd.is_absolute(),
        "test must feed a relative path, got {}",
        rel_gd.display()
    );

    let bridge = DaemonPythonCalcBridge::new(calc_dir());
    let req = realistic_calc_request(&rel_gd, 20261209);
    let resp = bridge.calculate(&req)?;
    assert_eq!(resp.schema_version, SCHEMA_VERSION);
    assert!(
        !resp.quest_recommendations.is_empty(),
        "relative gamedata_calc path must load real GameData without falling back to empty shell"
    );
    assert!(
        resp.quest_recommendations[0]
            .provisions
            .steady_plan
            .total_cost
            > 0,
        "real GameData provisions must be populated"
    );
    Ok(())
}

fn make_relative_path(from: &Path, to: &Path) -> PathBuf {
    let from_comps: Vec<_> = from.components().collect();
    let to_comps: Vec<_> = to.components().collect();
    let common = from_comps
        .iter()
        .zip(to_comps.iter())
        .take_while(|(a, b)| a == b)
        .count();
    let mut rel = PathBuf::new();
    for _ in common..from_comps.len() {
        rel.push("..");
    }
    for comp in &to_comps[common..] {
        rel.push(comp.as_os_str());
    }
    rel
}

/// Regression test for R1-06 / R4-01: when an outer launcher exits early while an inner worker PID
/// still holds pipes or outlives the launcher, `force_terminate()` must reap `worker_pid` by PID.
#[test]
fn daemon_reaps_lingering_worker_pid_when_outer_launcher_exits_early() -> TestResult {
    let py = venv_python()?;
    let tmp = unique_temp_dir("escaped_worker_pid")?;
    let worker_pid_file = tmp.join("worker_pid.txt");
    let script_path = tmp.join("mock_launcher_exit.py");

    let script = format!(
        r#"import json, os, subprocess, sys
pid_path = sys.argv[1]
inner = subprocess.Popen(
    [sys.executable, "-c", "import time; time.sleep(25)"],
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    close_fds=False,
)
with open(pid_path, "w") as f:
    f.write(str(inner.pid))
sys.stdout.write(json.dumps({{"type": "ready", "schema_version": {SCHEMA_VERSION}, "pid": inner.pid, "load_ms": 1}}) + "\n")
sys.stdout.flush()
# Outer launcher exits immediately after reporting inner worker PID, simulating a broken shim.
os._exit(0)
"#
    );
    fs::write(&script_path, script)?;

    let mut cfg = DaemonConfig::new(calc_dir());
    cfg.request_timeout = Duration::from_millis(500);
    let py_clone = py.clone();
    let script_clone = script_path.clone();
    let pid_clone = worker_pid_file.clone();
    cfg.command_factory = Some(Arc::new(move |_| {
        let mut cmd = Command::new(&py_clone);
        cmd.arg(&script_clone).arg(&pid_clone);
        cmd
    }));

    let bridge = DaemonPythonCalcBridge::with_config(cfg);
    let req = realistic_calc_request(&tmp.join("unused.json"), 12);
    // The outer launcher exited right after `ready`, so the calc exchange fails and triggers force_terminate.
    assert!(bridge.calculate(&req).is_err());

    let inner_pid: u32 = fs::read_to_string(&worker_pid_file)?.trim().parse()?;
    assert!(
        wait_for_pid_exit(inner_pid, Duration::from_secs(2))?,
        "inner worker PID {inner_pid} must be reaped even when outer launcher exited first"
    );

    drop(bridge);
    let _ = fs::remove_dir_all(&tmp);
    Ok(())
}
