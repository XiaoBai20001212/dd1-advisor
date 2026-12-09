//! Zero-side-effect What-if simulation execution, authoritative commit helpers, conflict
//! classification, and single-slot latest-wins concurrent scheduler (`Slot Queue = 1`).

pub use crate::api_types::{
    ChecklistStatus, CommitPlanError, CommitPlanRequest, SimulateError, SimulateRequest,
    SimulateResponse,
};
use crate::calc_bridge::CalcEngineError;
use crate::display_labels::{build_hero_view_meta, HeroViewMeta};
use crate::plan_state::{
    build_calc_request, load_plan_state, persist_new_plan_state, PlanSyncReason,
};
use crate::runtime::{AdvisorBundle, AdvisorRuntime};
use crate::simulate_delta::compute_simulation_delta;
use crate::state::{AppState, LiveState};
use crate::store::{ensure_week_history, load_history, load_snapshot_resilient_with_mode};
use dd1_model::{
    CalcResponse, GameData, PlanState, RiskMode, SaveSnapshot, ScenarioConstraints, SCHEMA_VERSION,
};
use std::collections::BTreeMap;
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::Instant;
use tokio::sync::oneshot;

/// Execute one zero-write simulation against an in-memory `AdvisorBundle`.
pub(crate) fn run_simulate_once(
    runtime: &AdvisorRuntime,
    bundle: &AdvisorBundle,
    risk_mode: Option<RiskMode>,
    constraints: &ScenarioConstraints,
) -> Result<SimulateResponse, SimulateError> {
    let norm = constraints.normalized();
    norm.validate().map_err(SimulateError::InvalidConstraints)?;
    let effective_risk = risk_mode.unwrap_or(bundle.plan_state.risk_mode);
    let calc_path = runtime.config().gamedata_calc_path();
    let gd_path = if calc_path.is_file() { calc_path } else { runtime.config().gamedata_path() };
    let req = build_calc_request(
        &gd_path, &bundle.snapshot, &bundle.save_fingerprint, &bundle.history,
        effective_risk, (!norm.is_empty()).then_some(norm.clone()),
    );
    let started = Instant::now();
    let mut simulated_plan = runtime.calculator().calculate(&req).map_err(|err| {
        classify_calc_conflict(&err)
            .map_or(SimulateError::Internal(err), SimulateError::InvalidConstraints)
    })?;
    let elapsed_ms = u64::try_from(started.elapsed().as_millis()).unwrap_or(u64::MAX);
    let checklist_status = evaluate_checklist_status(&mut simulated_plan, &bundle.snapshot);
    let hero_meta = build_simulated_hero_meta(bundle, &simulated_plan);
    let delta = compute_simulation_delta(
        &bundle.plan_state.plan, &simulated_plan, &norm,
        &bundle.plan_state.plan.checklist, &simulated_plan.checklist,
    );
    Ok(SimulateResponse {
        schema_version: SCHEMA_VERSION,
        base_plan_id: bundle.plan_state.plan.plan_id.clone(),
        elapsed_ms,
        risk_mode: effective_risk,
        constraints: norm,
        simulated_plan,
        checklist_status,
        hero_meta,
        delta,
    })
}

/// Authoritatively verify live save state, recalculate under constraints, and persist to disk.
pub(crate) fn run_commit_plan(
    runtime: &AdvisorRuntime,
    gamedata: Arc<GameData>,
    expected_save_fingerprint: &str,
    requested_risk: Option<RiskMode>,
    constraints: &ScenarioConstraints,
    require_established: bool,
) -> Result<AdvisorBundle, CommitPlanError> {
    let cfg = runtime.config();
    let calc_path = cfg.gamedata_calc_path();
    if !calc_path.is_file() {
        dd1_gamedata::write_calc_gamedata(&gamedata, &calc_path)
            .map_err(|e| CommitPlanError::Internal(e.into()))?;
    }
    let (snapshot, save_fp, history) = load_verified_commit_snapshot(
        runtime, &gamedata, expected_save_fingerprint, require_established,
    )?;
    let norm = constraints.normalized();
    norm.validate().map_err(CommitPlanError::InvalidConstraints)?;
    let prior_state = load_plan_state(&cfg.plan_state_path())
        .filter(|s| s.profile_key == cfg.profile_key);
    let prior_risk = prior_state.as_ref().map(|s| s.risk_mode);
    let effective_risk =
        requested_risk.or(prior_risk).unwrap_or_else(|| runtime.current_risk_preference());
    let active_c = (!norm.is_empty()).then_some(norm);
    let req = build_calc_request(&calc_path, &snapshot, &save_fp, &history, effective_risk, active_c.clone());
    let mut plan = runtime.calculator().calculate(&req).map_err(|err| {
        classify_calc_conflict(&err)
            .map_or(CommitPlanError::Internal(err), CommitPlanError::InvalidConstraints)
    })?;
    attach_backup_routes(
        runtime, &calc_path, &snapshot, &save_fp, &history,
        effective_risk, active_c.as_ref(), prior_state.as_ref(), &mut plan,
    );
    let (plan_state, plan_state_stamp) = persist_new_plan_state(
        &cfg.plan_state_path(), &cfg.profile_key, &gamedata.game_fingerprint,
        &snapshot, &save_fp, effective_risk, active_c, plan,
    )
    .map_err(CommitPlanError::Internal)?;
    runtime.persist_risk_preference(effective_risk);
    Ok(AdvisorBundle {
        config: runtime.resolved_config_snapshot(),
        gamedata, snapshot, save_fingerprint: save_fp, plan_state, plan_state_stamp, history,
        last_sync_recalculated: true,
        last_sync_reason: PlanSyncReason::WhatIfCommit.as_str().to_owned(),
    })
}

#[allow(clippy::too_many_arguments)]
fn attach_backup_routes(
    runtime: &AdvisorRuntime,
    calc_path: &std::path::Path,
    snapshot: &SaveSnapshot,
    save_fp: &str,
    history: &[dd1_model::HistoryPoint],
    effective_risk: RiskMode,
    active_c: Option<&ScenarioConstraints>,
    prior_state: Option<&dd1_model::PlanState>,
    plan: &mut dd1_model::CalcResponse,
) {
    let Some(pinned_idx) = active_c.and_then(|c| c.pin_quest_index) else {
        return;
    };
    if plan.quest_recommendations.len() >= 3 {
        return;
    }
    let mut alt_c = active_c.cloned().unwrap_or_default();
    alt_c.pin_quest_index = None;
    let alt_opt = (!alt_c.is_empty()).then_some(alt_c.clone());
    let same_other = |p: &dd1_model::PlanState| {
        let mut pc = p.active_constraints.clone().unwrap_or_default().normalized();
        pc.pin_quest_index = None;
        p.save_fingerprint == save_fp
            && p.risk_mode == effective_risk
            && pc == alt_c
            && p.plan.quest_recommendations.len() >= 2
    };
    let backup_pool = if let Some(prior) = prior_state.filter(|p| same_other(p)) {
        prior.plan.quest_recommendations.clone()
    } else {
        let alt_req = build_calc_request(calc_path, snapshot, save_fp, history, effective_risk, alt_opt);
        runtime.calculator().calculate(&alt_req).map_or_else(|_| Vec::new(), |r| r.quest_recommendations)
    };
    for mut rec in backup_pool {
        if plan.quest_recommendations.len() >= 3 {
            break;
        }
        if rec.quest_index == pinned_idx || plan.quest_recommendations.iter().any(|r| r.quest_index == rec.quest_index) {
            continue;
        }
        rec.rank = (plan.quest_recommendations.len() + 1) as u32;
        plan.quest_recommendations.push(rec);
    }
}

fn load_verified_commit_snapshot(
    runtime: &AdvisorRuntime,
    gamedata: &GameData,
    expected_fp: &str,
    require_established: bool,
) -> Result<(SaveSnapshot, String, Vec<dd1_model::HistoryPoint>), CommitPlanError> {
    let cfg = runtime.config();
    let save_dir = cfg.require_save_dir().map_err(CommitPlanError::Internal)?;
    let history_dir = cfg.history_dir();
    let existing = load_history(&history_dir).map_err(CommitPlanError::Internal)?;
    let enforce_est = require_established || existing.iter().any(|h| h.week > 1);
    let (snapshot, save_fp) = load_snapshot_resilient_with_mode(save_dir, gamedata, enforce_est)
        .map_err(CommitPlanError::Internal)?;
    if snapshot.in_raid {
        return Err(CommitPlanError::Conflict(
            "当前正在地牢探险中，不能覆写锁定本周城镇计划，请回城后再确认".to_owned(),
        ));
    }
    if save_fp != expected_fp.trim() {
        return Err(CommitPlanError::Conflict(
            "存档已发生变化，当前试算结果已过期，请刷新后重新试算并确认".to_owned(),
        ));
    }
    let _ = ensure_week_history(&history_dir, &snapshot).map_err(CommitPlanError::Internal)?;
    let history = load_history(&history_dir).map_err(CommitPlanError::Internal)?;
    Ok((snapshot, save_fp, history))
}

impl AppState {
    /// Zero-side-effect What-if simulation via single-slot latest-wins queue (never takes `sync_lock`).
    pub async fn simulate(&self, req: SimulateRequest) -> Result<SimulateResponse, SimulateError> {
        let bundle = self.try_snapshot_bundle_async().await.map_err(SimulateError::NotReady)?;
        let norm = req.constraints.normalized();
        norm.validate().map_err(SimulateError::InvalidConstraints)?;
        let risk = req.risk_mode.unwrap_or(bundle.plan_state.risk_mode);
        self.inner().sim_queue.submit(Arc::clone(self.runtime()), bundle, risk, norm).await
    }

    /// Authoritatively re-verify save state under `sync_lock`, recalculate, persist & bump generation.
    pub async fn commit_plan(
        &self,
        req: CommitPlanRequest,
    ) -> Result<Arc<AdvisorBundle>, CommitPlanError> {
        let _guard = self.inner().sync_lock.lock().await;
        let current = self.try_cached_bundle().map_err(CommitPlanError::NotReady)?;
        let rt = Arc::clone(self.runtime());
        let gd = Arc::clone(&current.gamedata);
        let req_est = !current.snapshot.in_raid || current.snapshot.week > 1;
        let updated = tokio::task::spawn_blocking(move || {
            rt.commit_plan_with_constraints(
                gd, &req.expected_save_fingerprint, req.risk_mode, &req.constraints, req_est,
            )
        })
        .await
        .map_err(|e| CommitPlanError::Internal(anyhow::anyhow!("锁定计划任务异常中止：{e}")))??;
        let arc = Arc::new(updated);
        self.inner().set_live_state(LiveState::Ready(Arc::clone(&arc)));
        Ok(arc)
    }
}

fn evaluate_checklist_status(plan: &mut CalcResponse, snapshot: &SaveSnapshot) -> Vec<ChecklistStatus> {
    plan.checklist
        .iter_mut()
        .map(|item| {
            let done = item.matcher.matches(snapshot);
            item.completed = done;
            ChecklistStatus { id: item.id.clone(), action_id: item.action_id.clone(), completed: done }
        })
        .collect()
}

fn build_simulated_hero_meta(bundle: &AdvisorBundle, sim_plan: &CalcResponse) -> BTreeMap<u32, HeroViewMeta> {
    let temp = AdvisorBundle {
        config: bundle.config.clone(),
        gamedata: Arc::clone(&bundle.gamedata),
        snapshot: bundle.snapshot.clone(),
        save_fingerprint: bundle.save_fingerprint.clone(),
        plan_state: PlanState { plan: sim_plan.clone(), ..bundle.plan_state.clone() },
        plan_state_stamp: None,
        history: Vec::new(),
        last_sync_recalculated: false,
        last_sync_reason: String::new(),
    };
    build_hero_view_meta(&temp)
}

pub(crate) fn classify_calc_conflict(err: &anyhow::Error) -> Option<String> {
    if let Some(engine_err) = err.downcast_ref::<CalcEngineError>() {
        return match engine_err {
            CalcEngineError::Conflict(msg) => {
                let trimmed = msg.trim();
                (!trimmed.is_empty()).then(|| trimmed.to_owned())
            }
            CalcEngineError::Internal(_) => None,
        };
    }
    let raw = format!("{err:#}");
    if raw.contains("Traceback (most recent call last)") {
        return None;
    }
    if let Some((_, tail)) = raw.split_once("Python 计算引擎业务错误：") {
        let msg = tail.trim();
        return (!msg.is_empty() && !looks_like_internal_bug(msg)).then(|| msg.to_owned());
    }
    extract_exc_line(&raw, "WhatIfConflictError:")
}

fn looks_like_internal_bug(msg: &str) -> bool {
    const MARKERS: [&str; 12] = [
        "MODEL_INVALID", "求解未收敛", "KeyError", "ZeroDivisionError", "IndexError",
        "AttributeError", "TypeError", "NameError", "ImportError", "FileNotFoundError",
        "OSError", "RuntimeError",
    ];
    MARKERS.iter().any(|m| msg.contains(m))
}

fn extract_exc_line(raw: &str, marker: &str) -> Option<String> {
    let (_, tail) = raw.rsplit_once(marker)?;
    let line = tail.lines().next().map(str::trim).unwrap_or_default();
    (!line.is_empty()).then(|| line.to_owned())
}

struct PendingSimJob {
    runtime: Arc<AdvisorRuntime>,
    bundle: Arc<AdvisorBundle>,
    risk_mode: RiskMode,
    constraints: ScenarioConstraints,
    reply_tx: oneshot::Sender<Result<SimulateResponse, SimulateError>>,
}

struct SlotState {
    running: bool,
    pending: Option<PendingSimJob>,
}

/// Single-slot latest-wins concurrent scheduler (`Slot Queue = 1`, zero daemon kills).
#[derive(Clone)]
pub(crate) struct SimSlotQueue {
    slot: Arc<Mutex<SlotState>>,
}

impl SimSlotQueue {
    pub(crate) fn new() -> Self {
        Self { slot: Arc::new(Mutex::new(SlotState { running: false, pending: None })) }
    }

    pub(crate) async fn submit(
        &self,
        runtime: Arc<AdvisorRuntime>,
        bundle: Arc<AdvisorBundle>,
        risk_mode: RiskMode,
        constraints: ScenarioConstraints,
    ) -> Result<SimulateResponse, SimulateError> {
        let (reply_tx, reply_rx) = oneshot::channel();
        let job = PendingSimJob { runtime, bundle, risk_mode, constraints, reply_tx };
        let (start_worker, evicted) = {
            let mut guard = lock_slot(&self.slot);
            if !guard.running {
                guard.running = true;
                (Some(job), None)
            } else {
                (None, guard.pending.replace(job))
            }
        };
        if let Some(old) = evicted {
            let _ = old.reply_tx.send(Err(SimulateError::Superseded));
        }
        if let Some(first) = start_worker {
            tokio::spawn(run_slot_worker(Arc::clone(&self.slot), first));
        }
        reply_rx.await.unwrap_or(Err(SimulateError::Superseded))
    }
}

struct RunningResetGuard {
    slot: Arc<Mutex<SlotState>>,
    armed: bool,
}

impl Drop for RunningResetGuard {
    fn drop(&mut self) {
        if self.armed {
            let mut guard = lock_slot(&self.slot);
            guard.running = false;
            guard.pending = None;
        }
    }
}

async fn run_slot_worker(slot: Arc<Mutex<SlotState>>, mut current: PendingSimJob) {
    let mut reset = RunningResetGuard { slot: Arc::clone(&slot), armed: true };
    loop {
        let PendingSimJob { runtime, bundle, risk_mode, constraints, reply_tx } = current;
        let outcome = match tokio::task::spawn_blocking(move || {
            runtime.simulate_once(&bundle, Some(risk_mode), &constraints)
        })
        .await
        {
            Ok(res) => res,
            Err(e) => Err(SimulateError::Internal(anyhow::anyhow!("试算工作线程异常中止：{e}"))),
        };
        let next_job = {
            let mut guard = lock_slot(&slot);
            let next = guard.pending.take().filter(|p| !p.reply_tx.is_closed());
            if next.is_none() {
                guard.running = false;
                reset.armed = false;
            }
            next
        };
        if let Some(next) = next_job {
            let _ = reply_tx.send(Err(SimulateError::Superseded));
            current = next;
        } else {
            let _ = reply_tx.send(outcome);
            break;
        }
    }
}

fn lock_slot(slot: &Mutex<SlotState>) -> MutexGuard<'_, SlotState> {
    match slot.lock() {
        Ok(g) => g,
        Err(poisoned) => poisoned.into_inner(),
    }
}
