use crate::calc_bridge::{PlanCalculator, PythonCalcBridge};
use crate::calc_daemon::DaemonPythonCalcBridge;
use crate::config::{update_app_config, ResolvedConfig, RuntimeOverrides};
use crate::plan_state::{sync_plan_state, PlanFileStamp, PlanSyncOutcome, PlanSyncParams};
use crate::simulate::{
    run_commit_plan, run_simulate_once, CommitPlanError, SimulateError, SimulateResponse,
};
use crate::store::{
    ensure_gamedata_with_calc, ensure_week_history, load_history,
    load_snapshot_resilient_with_mode, maybe_migrate_legacy_history, GamedataLoadResult,
};
use anyhow::Result;
use dd1_model::{
    GameData, HeroSnapshot, HistoryPoint, PlanState, RiskMode, SaveSnapshot, ScenarioConstraints,
    WarningItem,
};
use std::sync::{Arc, RwLock};

/// Canonical ordering rank for structured warnings (`danger < warn < info`).
#[must_use]
pub fn warning_severity_rank(severity: &str) -> u8 {
    match severity.trim().to_ascii_lowercase().as_str() {
        "danger" | "error" | "critical" => 0,
        "warn" | "warning" => 1,
        _ => 2,
    }
}

/// Complete in-memory live state held by `dd1-server` and produced on demand by `dd1-cli`.
#[derive(Debug, Clone)]
pub struct AdvisorBundle {
    pub config: ResolvedConfig,
    pub gamedata: Arc<GameData>,
    pub snapshot: SaveSnapshot,
    pub save_fingerprint: String,
    pub plan_state: PlanState,
    pub plan_state_stamp: Option<PlanFileStamp>,
    pub history: Vec<HistoryPoint>,
    pub last_sync_recalculated: bool,
    pub last_sync_reason: String,
}

impl AdvisorBundle {
    /// Unified single-source-of-truth warning list shared across `StatusResponse.warnings_count`,
    /// `PlanApiResponse.warnings`, `plan_view.rs`, and `brief.rs`.
    ///
    /// Deduplicates and deterministically sorts by `(severity_rank, code, message)` with
    /// `danger < warn < info`, never double-counting mirrored `UNKNOWN_SAVE_FIELD` entries.
    #[must_use]
    pub fn unified_warnings(&self) -> Vec<WarningItem> {
        let mut out = self.plan_only_warnings();
        for unk in &self.snapshot.unknown_fields {
            out.push(WarningItem {
                severity: "info".to_owned(),
                code: "UNKNOWN_SAVE_FIELD".to_owned(),
                message: format!(
                    "存档未知字段 [{}] {}：{}",
                    unk.source_file, unk.path, unk.detail
                ),
            });
        }
        sort_and_dedup_warnings(&mut out);
        out
    }

    /// Strategic / system warnings from the locked plan excluding mirrored `unknown_fields` lines.
    #[must_use]
    pub fn plan_only_warnings(&self) -> Vec<WarningItem> {
        let mut out: Vec<WarningItem> = self
            .plan_state
            .plan
            .warnings
            .iter()
            .filter(|w| !is_mirrored_unknown_field(w))
            .cloned()
            .collect();
        sort_and_dedup_warnings(&mut out);
        out
    }

    /// All living, active heroes in the estate roster via unified `HeroSnapshot::is_living()`.
    #[must_use]
    pub fn living_heroes(&self) -> Vec<&HeroSnapshot> {
        self.snapshot
            .roster
            .iter()
            .filter(|h| h.is_living())
            .collect()
    }
}

fn is_mirrored_unknown_field(warning: &WarningItem) -> bool {
    warning.code.eq_ignore_ascii_case("UNKNOWN_SAVE_FIELD")
        || warning.message.starts_with("存档未知字段 [")
}

fn sort_and_dedup_warnings(items: &mut Vec<WarningItem>) {
    items.sort_by(|a, b| {
        warning_severity_rank(&a.severity)
            .cmp(&warning_severity_rank(&b.severity))
            .then_with(|| a.code.cmp(&b.code))
            .then_with(|| a.message.cmp(&b.message))
    });
    items.dedup_by(|a, b| {
        warning_severity_rank(&a.severity) == warning_severity_rank(&b.severity)
            && a.code == b.code
            && a.message == b.message
    });
}

/// Shared runtime service orchestrating gamedata cache, save snapshots, history, and Python calc.
pub struct AdvisorRuntime {
    config: ResolvedConfig,
    calculator: Arc<dyn PlanCalculator>,
    live_risk_preference: RwLock<RiskMode>,
}

impl AdvisorRuntime {
    /// Construct a runtime using the lazy-started long-lived Python daemon bridge
    /// (default assembly for `dd1-server`; spawns no subprocess until first `calculate()`).
    pub fn from_overrides(overrides: &RuntimeOverrides) -> Result<Self> {
        let config = ResolvedConfig::resolve(overrides)?;
        let calculator: Arc<dyn PlanCalculator> =
            Arc::new(DaemonPythonCalcBridge::new(config.calc_dir.clone()));
        Ok(Self::with_calculator(config, calculator))
    }

    /// Construct a runtime using one-shot local `PythonCalcBridge` (preferred for `dd1-cli`
    /// short-lived local runs without cross-process HTTP proxying).
    pub fn from_overrides_oneshot(overrides: &RuntimeOverrides) -> Result<Self> {
        let config = ResolvedConfig::resolve(overrides)?;
        let calculator: Arc<dyn PlanCalculator> =
            Arc::new(PythonCalcBridge::new(config.calc_dir.clone()));
        Ok(Self::with_calculator(config, calculator))
    }

    /// Construct a runtime with an injected `PlanCalculator` (for hermetic tests).
    #[must_use]
    pub fn with_calculator(config: ResolvedConfig, calculator: Arc<dyn PlanCalculator>) -> Self {
        let live_risk_preference = RwLock::new(config.risk_preference);
        Self {
            config,
            calculator,
            live_risk_preference,
        }
    }

    #[must_use]
    pub fn config(&self) -> &ResolvedConfig {
        &self.config
    }

    /// Live persisted risk preference (tracks runtime updates across `replan` and `commit`).
    #[must_use]
    pub fn current_risk_preference(&self) -> RiskMode {
        match self.live_risk_preference.read() {
            Ok(guard) => *guard,
            Err(poisoned) => *poisoned.into_inner(),
        }
    }

    /// Live worker mode reported by the underlying calculator (`"daemon"` or `"oneshot_fallback"`).
    #[must_use]
    pub fn calc_worker_mode(&self) -> Option<&'static str> {
        self.calculator.worker_mode()
    }

    /// Rebuild or validate `data/gamedata.json` and `data/gamedata_calc.json`.
    pub fn scan_gamedata(&self, force_rescan: bool) -> Result<GamedataLoadResult> {
        let game_dir = self.config.require_game_dir()?;
        ensure_gamedata_with_calc(
            game_dir,
            &self.config.gamedata_path(),
            &self.config.gamedata_calc_path(),
            force_rescan,
        )
    }

    /// Full synchronization flow: ensure dual gamedata -> resilient snapshot -> week history -> plan lock.
    pub fn load_bundle(
        &self,
        force_replan: bool,
        requested_risk: Option<RiskMode>,
        force_rescan: bool,
    ) -> Result<AdvisorBundle> {
        let gd_res = self.scan_gamedata(force_rescan)?;
        let bundle = self.sync_with_gamedata_mode(
            Arc::new(gd_res.gamedata),
            force_replan,
            requested_risk,
            false,
        )?;

        if let Some(risk) = requested_risk {
            self.persist_risk_preference(risk);
        }
        Ok(bundle)
    }

    /// Replan using an already-loaded in-memory `Arc<GameData>` without re-parsing the 6 MB
    /// `gamedata.json` from disk, self-healing `gamedata_calc.json` if missing.
    pub fn replan_with_gamedata(
        &self,
        gamedata: Arc<GameData>,
        requested_risk: Option<RiskMode>,
        require_established: bool,
    ) -> Result<AdvisorBundle> {
        let calc_path = self.config.gamedata_calc_path();
        if !calc_path.is_file() {
            dd1_gamedata::write_calc_gamedata(&gamedata, &calc_path)?;
        }
        let bundle =
            self.sync_with_gamedata_mode(gamedata, true, requested_risk, require_established)?;
        if let Some(risk) = requested_risk {
            self.persist_risk_preference(risk);
        }
        Ok(bundle)
    }

    /// Refresh snapshot, weekly history, and locked plan using an already-loaded `GameData`.
    pub fn sync_with_gamedata(
        &self,
        gamedata: Arc<GameData>,
        force_replan: bool,
        requested_risk: Option<RiskMode>,
    ) -> Result<AdvisorBundle> {
        self.sync_with_gamedata_mode(gamedata, force_replan, requested_risk, false)
    }

    /// Refresh snapshot with explicit established-save enforcement (prevents transient unlink
    /// during live refreshes from downgrading an established save to a Week 1 empty snapshot).
    pub fn sync_with_gamedata_mode(
        &self,
        gamedata: Arc<GameData>,
        force_replan: bool,
        requested_risk: Option<RiskMode>,
        require_established: bool,
    ) -> Result<AdvisorBundle> {
        let save_dir = self.config.require_save_dir()?;
        let history_dir = self.config.history_dir();
        let _ = maybe_migrate_legacy_history(
            &self.config.data_dir,
            &self.config.legacy_history_dir(),
            &history_dir,
            self.config.available_profiles.len(),
            self.config.profile_slot.as_deref(),
        )?;

        let existing_history = load_history(&history_dir)?;
        let enforce_established =
            require_established || existing_history.iter().any(|h| h.week > 1);
        let (snapshot, save_fingerprint) =
            load_snapshot_resilient_with_mode(save_dir, &gamedata, enforce_established)?;

        let _ = ensure_week_history(&history_dir, &snapshot)?;
        let history = load_history(&history_dir)?;

        let outcome = self.run_plan_sync(
            &gamedata.game_fingerprint,
            &snapshot,
            &save_fingerprint,
            &history,
            force_replan,
            requested_risk,
        )?;

        Ok(AdvisorBundle {
            config: self.resolved_config_snapshot(),
            gamedata,
            snapshot,
            save_fingerprint,
            plan_state: outcome.state,
            plan_state_stamp: outcome.file_stamp,
            history,
            last_sync_recalculated: outcome.recalculated,
            last_sync_reason: outcome.reason.as_str().to_owned(),
        })
    }

    /// Run a zero-side-effect What-if simulation against an in-memory `AdvisorBundle`.
    ///
    /// Performs zero disk writes and never mutates `plan_state.json` or `config.json`.
    /// Shared identically by `POST /api/simulate`, `GET /api/plan/style-diff`, and `dd1-cli whatif`.
    pub fn simulate_once(
        &self,
        bundle: &AdvisorBundle,
        risk_mode: Option<RiskMode>,
        constraints: &ScenarioConstraints,
    ) -> Result<SimulateResponse, SimulateError> {
        run_simulate_once(self, bundle, risk_mode, constraints)
    }

    /// Authoritatively re-verify live save state, recalculate under `constraints`, and atomically
    /// overwrite `plan_state.json` + persist `risk_mode` into `config.json`.
    ///
    /// Shared identically by `POST /api/plan/commit` and `dd1-cli whatif --commit`.
    pub fn commit_plan_with_constraints(
        &self,
        gamedata: Arc<GameData>,
        expected_save_fingerprint: &str,
        requested_risk: Option<RiskMode>,
        constraints: &ScenarioConstraints,
        require_established: bool,
    ) -> Result<AdvisorBundle, CommitPlanError> {
        run_commit_plan(
            self,
            gamedata,
            expected_save_fingerprint,
            requested_risk,
            constraints,
            require_established,
        )
    }

    pub(crate) fn calculator(&self) -> &dyn PlanCalculator {
        self.calculator.as_ref()
    }

    pub(crate) fn resolved_config_snapshot(&self) -> ResolvedConfig {
        let mut cfg = self.config.clone();
        cfg.risk_preference = self.current_risk_preference();
        cfg
    }

    fn run_plan_sync(
        &self,
        game_fingerprint: &str,
        snapshot: &SaveSnapshot,
        save_fingerprint: &str,
        history: &[HistoryPoint],
        force_replan: bool,
        requested_risk: Option<RiskMode>,
    ) -> Result<PlanSyncOutcome> {
        let params = PlanSyncParams {
            plan_state_path: &self.config.plan_state_path(),
            gamedata_path: &self.config.gamedata_calc_path(),
            profile_key: &self.config.profile_key,
            game_fingerprint,
            snapshot,
            save_fingerprint,
            history,
            default_risk_mode: self.current_risk_preference(),
            requested_risk_mode: requested_risk,
            force_replan,
        };
        sync_plan_state(&params, self.calculator.as_ref())
    }

    pub(crate) fn persist_risk_preference(&self, risk: RiskMode) {
        match self.live_risk_preference.write() {
            Ok(mut guard) => *guard = risk,
            Err(poisoned) => *poisoned.into_inner() = risk,
        }
        if let Err(err) = update_app_config(&self.config.data_dir, |cfg| {
            if cfg.risk_preference != risk {
                cfg.risk_preference = risk;
                true
            } else {
                false
            }
        }) {
            tracing::warn!("持久化风险偏好到 config.json 失败：{err}");
        }
    }
}
