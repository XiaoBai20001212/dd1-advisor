use crate::plan_state::{
    decide_recalculation, load_plan_state_with_stamp, read_plan_file_stamp, PlanFileStamp,
    PlanValidationContext,
};
use crate::runtime::{AdvisorBundle, AdvisorRuntime};
use crate::simulate::SimSlotQueue;
use crate::style_diff::StyleDiffCache;
use crate::watcher::SaveWatcherGuard;
use anyhow::Result;
use dd1_model::RiskMode;
use std::sync::{Arc, RwLock, RwLockWriteGuard, Weak};
use tokio::sync::Mutex;

/// Initialization and availability state of `AppState` (enables fast port binding before bootstrap).
#[derive(Debug, Clone)]
pub enum LiveState {
    Initializing,
    Ready(Arc<AdvisorBundle>),
    Failed(String),
}

#[derive(Debug, Clone)]
struct LiveSlot {
    state: LiveState,
    generation: u64,
    ignored_plan_stamp: Option<PlanFileStamp>,
}

/// Core shared state excluding `SaveWatcherGuard` so background watcher tasks hold only a `Weak`
/// reference and can never form an `Arc` cycle blocking graceful shutdown.
pub(crate) struct AppStateInner {
    runtime: Arc<AdvisorRuntime>,
    live: RwLock<LiveSlot>,
    pub(crate) sync_lock: Mutex<()>,
    pub(crate) sim_queue: SimSlotQueue,
    pub(crate) style_diff_cache: StyleDiffCache,
}

impl AppStateInner {
    pub(crate) fn cached_live_state(&self) -> LiveState {
        self.read_slot().state
    }

    pub(crate) async fn refresh_from_save_change(&self) -> Result<bool> {
        let _guard = self.sync_lock.lock().await;
        let LiveState::Ready(current) = self.cached_live_state() else {
            return Ok(false);
        };
        let prev_fp = current.save_fingerprint.clone();
        let prev_plan_id = current.plan_state.plan.plan_id.clone();
        let gamedata = Arc::clone(&current.gamedata);
        let require_established = !current.snapshot.in_raid || current.snapshot.week > 1;
        let rt = Arc::clone(&self.runtime);

        let updated = tokio::task::spawn_blocking(move || {
            rt.sync_with_gamedata_mode(gamedata, false, None, require_established)
        })
        .await??;

        let changed = updated.save_fingerprint != prev_fp
            || updated.last_sync_recalculated
            || updated.plan_state.plan.plan_id != prev_plan_id;
        self.set_live_state(LiveState::Ready(Arc::new(updated)));
        Ok(changed)
    }

    fn read_slot(&self) -> LiveSlot {
        match self.live.read() {
            Ok(guard) => guard.clone(),
            Err(poisoned) => poisoned.into_inner().clone(),
        }
    }

    fn write_slot(&self) -> RwLockWriteGuard<'_, LiveSlot> {
        match self.live.write() {
            Ok(g) => g,
            Err(poisoned) => poisoned.into_inner(),
        }
    }

    pub(crate) fn set_live_state(&self, state: LiveState) {
        let mut guard = self.write_slot();
        guard.state = state;
        guard.generation = guard.generation.wrapping_add(1);
        guard.ignored_plan_stamp = None;
        self.style_diff_cache.clear();
    }

    fn cas_live_state(&self, expected_gen: u64, state: LiveState) {
        let mut guard = self.write_slot();
        if guard.generation == expected_gen {
            guard.state = state;
            guard.generation = guard.generation.wrapping_add(1);
            guard.ignored_plan_stamp = None;
            self.style_diff_cache.clear();
        }
    }

    fn record_ignored_stamp_if_gen(&self, expected_gen: u64, stamp: Option<PlanFileStamp>) {
        let mut guard = self.write_slot();
        if guard.generation == expected_gen {
            guard.ignored_plan_stamp = stamp;
        }
    }
}

/// Thread-safe live state shared across Axum handlers and the save-directory watcher.
#[derive(Clone)]
pub struct AppState {
    inner: Arc<AppStateInner>,
    watcher: Arc<std::sync::Mutex<Option<SaveWatcherGuard>>>,
}

impl AppState {
    /// Create an immediately-bindable state in `Initializing` mode; call `run_initial_bootstrap`
    /// in a background task after binding the TCP listener.
    #[must_use]
    pub fn initializing(runtime: Arc<AdvisorRuntime>) -> Self {
        Self::with_slot(runtime, LiveState::Initializing)
    }

    /// Bootstrap initial live state synchronously before returning (useful for tests).
    pub async fn bootstrap(runtime: Arc<AdvisorRuntime>) -> Result<Self> {
        let state = Self::initializing(runtime);
        let _ = state.run_initial_bootstrap().await?;
        Ok(state)
    }

    /// Construct directly from an already-loaded bundle (useful for tests).
    #[must_use]
    pub fn from_bundle(runtime: Arc<AdvisorRuntime>, bundle: AdvisorBundle) -> Self {
        Self::with_slot(runtime, LiveState::Ready(Arc::new(bundle)))
    }

    fn with_slot(runtime: Arc<AdvisorRuntime>, state: LiveState) -> Self {
        Self {
            inner: Arc::new(AppStateInner {
                runtime,
                live: RwLock::new(LiveSlot { state, generation: 0, ignored_plan_stamp: None }),
                sync_lock: Mutex::new(()),
                sim_queue: SimSlotQueue::new(),
                style_diff_cache: StyleDiffCache::new(),
            }),
            watcher: Arc::new(std::sync::Mutex::new(None)),
        }
    }

    pub(crate) fn downgrade_inner(&self) -> Weak<AppStateInner> {
        Arc::downgrade(&self.inner)
    }

    pub(crate) fn inner(&self) -> &AppStateInner {
        &self.inner
    }

    /// Execute initial bootstrap (gamedata cache -> resilient snapshot -> week history -> plan lock).
    pub async fn run_initial_bootstrap(&self) -> Result<Arc<AdvisorBundle>> {
        let _guard = self.inner.sync_lock.lock().await;
        let rt = Arc::clone(&self.inner.runtime);
        let load_res = tokio::task::spawn_blocking(move || rt.load_bundle(false, None, false)).await;
        match load_res {
            Ok(Ok(bundle)) => {
                let arc = Arc::new(bundle);
                self.inner.set_live_state(LiveState::Ready(Arc::clone(&arc)));
                Ok(arc)
            }
            Ok(Err(err)) => {
                self.inner.set_live_state(LiveState::Failed(format!("{err:#}")));
                Err(err)
            }
            Err(join_err) => {
                let err = anyhow::anyhow!("后台初始化任务异常中止：{join_err}");
                self.inner.set_live_state(LiveState::Failed(format!("{err:#}")));
                Err(err)
            }
        }
    }

    /// Retain a `SaveWatcherGuard` for the lifetime of `AppState`.
    pub fn install_watcher(&self, guard: SaveWatcherGuard) {
        self.replace_watcher(Some(guard));
    }

    /// Explicitly release any installed `SaveWatcherGuard` and abort its background debounce task.
    pub fn shutdown_watcher(&self) {
        self.replace_watcher(None);
    }

    fn replace_watcher(&self, next: Option<SaveWatcherGuard>) {
        match self.watcher.lock() {
            Ok(mut slot) => *slot = next,
            Err(poisoned) => *poisoned.into_inner() = next,
        }
    }

    #[must_use]
    pub fn runtime(&self) -> &Arc<AdvisorRuntime> {
        &self.inner.runtime
    }

    /// Pure in-memory snapshot without touching the filesystem (for watcher logging & static labels).
    #[must_use]
    pub fn cached_live_state(&self) -> LiveState {
        self.inner.cached_live_state()
    }

    /// Lock-free, zero-I/O bundle accessor for static endpoints such as `GET /api/labels`.
    pub fn try_cached_bundle(&self) -> Result<Arc<AdvisorBundle>, String> {
        state_to_result(self.cached_live_state())
    }

    /// Non-blocking async live-state accessor for Axum handlers.
    pub async fn live_state_async(&self) -> LiveState {
        let slot = self.inner.read_slot();
        let LiveState::Ready(current) = slot.state else {
            return slot.state;
        };
        let stamp_path = current.config.plan_state_path();
        let disk_stamp = tokio::task::spawn_blocking(move || read_plan_file_stamp(&stamp_path))
            .await
            .ok()
            .flatten();
        if stamp_is_up_to_date(disk_stamp, current.plan_state_stamp, slot.ignored_plan_stamp) {
            return LiveState::Ready(current);
        }

        let _guard = self.inner.sync_lock.lock().await;
        let Some((fresh_current, fresh_gen)) = self.check_reload_needed(slot.generation, disk_stamp)
        else {
            return self.inner.cached_live_state();
        };
        let reload_path = fresh_current.config.plan_state_path();
        let loaded = tokio::task::spawn_blocking(move || load_plan_state_with_stamp(&reload_path))
            .await
            .ok()
            .flatten();
        LiveState::Ready(self.apply_reloaded_plan(fresh_current, fresh_gen, disk_stamp, loaded))
    }

    /// Async version of `try_snapshot_bundle` for Axum handlers.
    pub async fn try_snapshot_bundle_async(&self) -> Result<Arc<AdvisorBundle>, String> {
        state_to_result(self.live_state_async().await)
    }

    /// Synchronous live-state accessor (for tests and non-async callers).
    #[must_use]
    pub fn live_state(&self) -> LiveState {
        let slot = self.inner.read_slot();
        let LiveState::Ready(current) = slot.state else {
            return slot.state;
        };
        let disk_stamp = read_plan_file_stamp(&current.config.plan_state_path());
        if stamp_is_up_to_date(disk_stamp, current.plan_state_stamp, slot.ignored_plan_stamp) {
            return LiveState::Ready(current);
        }

        let Ok(_guard) = self.inner.sync_lock.try_lock() else {
            return LiveState::Ready(current);
        };
        let Some((fresh_current, fresh_gen)) = self.check_reload_needed(slot.generation, disk_stamp)
        else {
            return self.inner.cached_live_state();
        };
        let loaded = load_plan_state_with_stamp(&fresh_current.config.plan_state_path());
        LiveState::Ready(self.apply_reloaded_plan(fresh_current, fresh_gen, disk_stamp, loaded))
    }

    fn check_reload_needed(
        &self,
        expected_gen: u64,
        disk_stamp: Option<PlanFileStamp>,
    ) -> Option<(Arc<AdvisorBundle>, u64)> {
        let fresh = self.inner.read_slot();
        if fresh.generation != expected_gen {
            return None;
        }
        let LiveState::Ready(current) = fresh.state else {
            return None;
        };
        if stamp_is_up_to_date(disk_stamp, current.plan_state_stamp, fresh.ignored_plan_stamp) {
            return None;
        }
        Some((current, fresh.generation))
    }

    /// Return the ready bundle or a clear Chinese status message while initializing / failed.
    pub fn try_snapshot_bundle(&self) -> Result<Arc<AdvisorBundle>, String> {
        state_to_result(self.live_state())
    }

    /// Convenience accessor returning `Some(Arc<AdvisorBundle>)` once bootstrapped.
    #[must_use]
    pub fn snapshot_bundle(&self) -> Option<Arc<AdvisorBundle>> {
        self.try_snapshot_bundle().ok()
    }

    /// Handle a debounced save-directory change event.
    pub async fn refresh_from_save_change(&self) -> Result<bool> {
        self.inner.refresh_from_save_change().await
    }

    /// Manually force recalculation via Python (optionally switching `risk_mode`).
    /// Reuses in-memory `Arc<GameData>` when `Ready` to avoid re-parsing `gamedata.json`.
    pub async fn replan(&self, requested_risk: Option<RiskMode>) -> Result<Arc<AdvisorBundle>> {
        let _guard = self.inner.sync_lock.lock().await;
        let rt = Arc::clone(&self.inner.runtime);
        let updated = match self.cached_live_state() {
            LiveState::Ready(cur) => {
                let gd = Arc::clone(&cur.gamedata);
                let req_est = !cur.snapshot.in_raid || cur.snapshot.week > 1;
                tokio::task::spawn_blocking(move || {
                    rt.replan_with_gamedata(gd, requested_risk, req_est)
                })
                .await??
            }
            LiveState::Initializing | LiveState::Failed(_) => {
                tokio::task::spawn_blocking(move || rt.load_bundle(true, requested_risk, false))
                    .await??
            }
        };
        let arc = Arc::new(updated);
        self.inner.set_live_state(LiveState::Ready(Arc::clone(&arc)));
        Ok(arc)
    }

    /// Force-rebuild `data/gamedata.json` from the game installation directory and refresh snapshot.
    pub async fn rescan(&self) -> Result<Arc<AdvisorBundle>> {
        let _guard = self.inner.sync_lock.lock().await;
        let rt = Arc::clone(&self.inner.runtime);
        let arc = Arc::new(
            tokio::task::spawn_blocking(move || rt.load_bundle(false, None, true)).await??,
        );
        self.inner.set_live_state(LiveState::Ready(Arc::clone(&arc)));
        Ok(arc)
    }

    fn apply_reloaded_plan(
        &self,
        current: Arc<AdvisorBundle>,
        expected_gen: u64,
        disk_stamp: Option<PlanFileStamp>,
        loaded: Option<(dd1_model::PlanState, Option<PlanFileStamp>)>,
    ) -> Arc<AdvisorBundle> {
        let Some((mut disk_state, fresh_stamp)) = loaded else {
            self.inner.record_ignored_stamp_if_gen(expected_gen, disk_stamp);
            return current;
        };
        let ctx = PlanValidationContext {
            week: current.snapshot.week,
            profile_key: &current.config.profile_key,
            game_fingerprint: &current.gamedata.game_fingerprint,
            in_raid: current.snapshot.in_raid,
            requested_risk: None,
            force_replan: false,
        };
        if decide_recalculation(Some(&disk_state), &ctx).is_some() {
            self.inner
                .record_ignored_stamp_if_gen(expected_gen, fresh_stamp.or(disk_stamp));
            return current;
        }
        disk_state.refresh_checklist(&current.snapshot);
        let mut next = (*current).clone();
        next.plan_state = disk_state;
        next.plan_state_stamp = fresh_stamp;
        let arc = Arc::new(next);
        self.inner
            .cas_live_state(expected_gen, LiveState::Ready(Arc::clone(&arc)));
        arc
    }
}

fn stamp_is_up_to_date(
    disk_stamp: Option<PlanFileStamp>,
    current_stamp: Option<PlanFileStamp>,
    ignored_stamp: Option<PlanFileStamp>,
) -> bool {
    disk_stamp.is_none() || disk_stamp == current_stamp || disk_stamp == ignored_stamp
}

fn state_to_result(state: LiveState) -> Result<Arc<AdvisorBundle>, String> {
    match state {
        LiveState::Ready(bundle) => Ok(bundle),
        LiveState::Initializing => {
            Err("服务正在后台初始化游戏真值库与本周计划，请稍候片刻后重试...".to_owned())
        }
        LiveState::Failed(err) => Err(format!("服务初始化失败：{err}")),
    }
}
