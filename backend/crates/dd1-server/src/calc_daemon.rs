//! Lazy-started long-lived `python -m dd1_calc --daemon` bridge with circuit breaker,
//! half-open probing, bounded I/O anti-deadlock protection, and Job-Object cleanup.

use crate::calc_bridge::{CalcEngineError, PlanCalculator, PythonCalcBridge, ENV_UV_BIN};
use crate::calc_daemon_io::DaemonProcess;
use crate::calc_daemon_proto::{
    encode_calc_frame, exchange_calc_frame, wait_ready_handshake, ExchangeOutcome,
};
use crate::calc_job::{apply_no_window, build_default_daemon_command, spawn_in_kill_job};
use anyhow::{anyhow, Context, Result};
use dd1_model::{CalcRequest, CalcResponse};
use std::collections::VecDeque;
use std::env;
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};

/// Default per-request timeout for full daemon calculation.
pub const DEFAULT_DAEMON_REQUEST_TIMEOUT: Duration = Duration::from_secs(30);
/// Default bounded write timeout for sending one JSON-Line frame to `stdin`.
pub const DEFAULT_DAEMON_WRITE_TIMEOUT: Duration = Duration::from_secs(5);
/// Default timeout waiting for the Python daemon `ready` handshake frame.
pub const DEFAULT_DAEMON_STARTUP_TIMEOUT: Duration = Duration::from_secs(15);
/// Default circuit-open cooldown before one half-open probe (production: 300s).
pub const DEFAULT_CIRCUIT_COOLDOWN: Duration = Duration::from_secs(300);

const CIRCUIT_FAILURE_WINDOW: Duration = Duration::from_secs(60);
const CIRCUIT_FAILURE_THRESHOLD: usize = 3;
const DROP_SHUTDOWN_GRACE: Duration = Duration::from_millis(300);

/// Custom factory building the daemon `Command` for a given `gamedata_path` (for tests).
pub type DaemonCommandFactory = Arc<dyn Fn(&str) -> Command + Send + Sync>;

/// Tunable configuration for `DaemonPythonCalcBridge`.
pub struct DaemonConfig {
    pub calc_dir: PathBuf,
    pub request_timeout: Duration,
    pub write_timeout: Duration,
    pub startup_timeout: Duration,
    pub circuit_cooldown: Duration,
    pub command_factory: Option<DaemonCommandFactory>,
    pub fallback: Option<Arc<dyn PlanCalculator>>,
}

impl DaemonConfig {
    #[must_use]
    pub fn new(calc_dir: PathBuf) -> Self {
        Self {
            calc_dir,
            request_timeout: DEFAULT_DAEMON_REQUEST_TIMEOUT,
            write_timeout: DEFAULT_DAEMON_WRITE_TIMEOUT,
            startup_timeout: DEFAULT_DAEMON_STARTUP_TIMEOUT,
            circuit_cooldown: DEFAULT_CIRCUIT_COOLDOWN,
            command_factory: None,
            fallback: None,
        }
    }
}

enum DaemonState {
    Idle,
    Running(Box<DaemonProcess>),
    Restarting,
    CircuitOpen { opened_at: Instant },
}

struct DaemonSlot {
    state: DaemonState,
    failure_times: VecDeque<Instant>,
}

enum SlotDecision {
    Completed(Result<Box<CalcResponse>>),
    Fallback,
}

/// Lazy-started long-lived Python calculation worker implementing `PlanCalculator`.
pub struct DaemonPythonCalcBridge {
    config: DaemonConfig,
    uv_bin_override: Option<PathBuf>,
    fallback: Arc<dyn PlanCalculator>,
    slot: Mutex<DaemonSlot>,
    next_req_id: AtomicU64,
    mode_is_fallback: AtomicBool,
}

impl DaemonPythonCalcBridge {
    #[must_use]
    pub fn new(calc_dir: PathBuf) -> Self {
        Self::with_config(DaemonConfig::new(calc_dir))
    }

    #[must_use]
    pub fn with_circuit_cooldown(calc_dir: PathBuf, circuit_cooldown: Duration) -> Self {
        let mut cfg = DaemonConfig::new(calc_dir);
        cfg.circuit_cooldown = circuit_cooldown;
        Self::with_config(cfg)
    }

    #[must_use]
    pub fn with_config(config: DaemonConfig) -> Self {
        let uv_bin_override = env::var_os(ENV_UV_BIN)
            .filter(|v| !v.is_empty())
            .map(PathBuf::from);
        let fallback = config
            .fallback
            .clone()
            .unwrap_or_else(|| Arc::new(PythonCalcBridge::new(config.calc_dir.clone())));
        Self {
            config,
            uv_bin_override,
            fallback,
            slot: Mutex::new(DaemonSlot {
                state: DaemonState::Idle,
                failure_times: VecDeque::new(),
            }),
            next_req_id: AtomicU64::new(0),
            mode_is_fallback: AtomicBool::new(false),
        }
    }

    /// Lock-free current worker mode for `StatusResponse.calc_worker_mode`.
    #[must_use]
    pub fn worker_mode(&self) -> &'static str {
        if self.mode_is_fallback.load(Ordering::Acquire) {
            "oneshot_fallback"
        } else {
            "daemon"
        }
    }

    /// PID of the currently running Python daemon worker, if any (for diagnostics and tests).
    #[must_use]
    pub fn active_pid(&self) -> Option<u32> {
        let guard = self.lock_slot();
        match &guard.state {
            DaemonState::Running(proc) => Some(proc.pid()),
            DaemonState::Idle | DaemonState::Restarting | DaemonState::CircuitOpen { .. } => None,
        }
    }

    /// All tracked PIDs (launcher shim + inner Python worker on Windows venv) for process-tree checks.
    #[must_use]
    pub fn active_tracked_pids(&self) -> Vec<u32> {
        let guard = self.lock_slot();
        match &guard.state {
            DaemonState::Running(proc) => proc.tracked_pids(),
            DaemonState::Idle | DaemonState::Restarting | DaemonState::CircuitOpen { .. } => {
                Vec::new()
            }
        }
    }

    fn lock_slot(&self) -> MutexGuard<'_, DaemonSlot> {
        match self.slot.lock() {
            Ok(g) => g,
            Err(poisoned) => poisoned.into_inner(),
        }
    }

    fn execute_locked(
        &self,
        req: &CalcRequest,
        req_id: &str,
        frame_bytes: Vec<u8>,
    ) -> SlotDecision {
        let mut slot = self.lock_slot();
        let Some(half_open) = self.prepare_slot(&mut slot) else {
            return SlotDecision::Fallback;
        };
        if !matches!(slot.state, DaemonState::Running(_)) {
            match self.spawn_worker(&req.gamedata_path) {
                Ok(proc) => slot.state = DaemonState::Running(Box::new(proc)),
                Err(err) => return self.handle_infra_failure(&mut slot, half_open, err),
            }
        }
        let exchange = match &slot.state {
            DaemonState::Running(proc) => exchange_calc_frame(
                proc,
                req_id,
                frame_bytes,
                self.config.write_timeout,
                self.config.request_timeout,
            ),
            _ => Err(anyhow!("常驻 Python 子进程状态异常")),
        };
        match exchange {
            Ok(ExchangeOutcome::Ok(resp)) => {
                self.finish_healthy(&mut slot, half_open);
                SlotDecision::Completed(Ok(resp))
            }
            Ok(ExchangeOutcome::BusinessConflict(msg)) => {
                self.finish_healthy(&mut slot, half_open);
                SlotDecision::Completed(Err(anyhow::Error::new(CalcEngineError::Conflict(msg))))
            }
            Ok(ExchangeOutcome::InternalError(msg)) => {
                self.finish_healthy(&mut slot, half_open);
                SlotDecision::Completed(Err(anyhow::Error::new(CalcEngineError::Internal(msg))))
            }
            Err(err) => {
                if let DaemonState::Running(mut proc) =
                    std::mem::replace(&mut slot.state, DaemonState::Restarting)
                {
                    proc.force_terminate();
                }
                self.handle_infra_failure(&mut slot, half_open, err)
            }
        }
    }

    fn finish_healthy(&self, slot: &mut DaemonSlot, half_open: bool) {
        if half_open {
            slot.failure_times.clear();
            self.mode_is_fallback.store(false, Ordering::Release);
            tracing::info!("常驻 Python 计算引擎半开探活成功，已切回 daemon 模式");
        }
    }

    fn prepare_slot(&self, slot: &mut DaemonSlot) -> Option<bool> {
        match &mut slot.state {
            DaemonState::CircuitOpen { opened_at } => {
                if opened_at.elapsed() < self.config.circuit_cooldown {
                    return None;
                }
                tracing::info!("常驻 Python 计算引擎熔断冷却到期，发起一次半开探活");
                slot.state = DaemonState::Restarting;
                Some(true)
            }
            DaemonState::Running(proc) => {
                if proc.is_alive() {
                    return Some(false);
                }
                let dead_pid = proc.pid();
                tracing::warn!(
                    pid = dead_pid,
                    "检测到常驻 Python 子进程已提前退出，准备重建"
                );
                if let DaemonState::Running(mut dead) =
                    std::mem::replace(&mut slot.state, DaemonState::Restarting)
                {
                    dead.force_terminate();
                }
                if record_failure_and_check_trip(&mut slot.failure_times, Instant::now()) {
                    self.open_circuit(slot, "常驻 Python 子进程提前退出触发熔断");
                    return None;
                }
                Some(false)
            }
            DaemonState::Idle | DaemonState::Restarting => Some(false),
        }
    }

    fn handle_infra_failure(
        &self,
        slot: &mut DaemonSlot,
        half_open: bool,
        err: anyhow::Error,
    ) -> SlotDecision {
        if half_open {
            self.open_circuit(slot, &format!("半开探活失败，维持熔断：{err:#}"));
            return SlotDecision::Fallback;
        }
        if record_failure_and_check_trip(&mut slot.failure_times, Instant::now()) {
            self.open_circuit(
                slot,
                &format!("60 秒内累计故障达 3 次，降级单次模式：{err:#}"),
            );
            return SlotDecision::Fallback;
        }
        slot.state = DaemonState::Restarting;
        self.mode_is_fallback.store(false, Ordering::Release);
        SlotDecision::Completed(Err(err))
    }

    fn open_circuit(&self, slot: &mut DaemonSlot, reason: &str) {
        slot.state = DaemonState::CircuitOpen {
            opened_at: Instant::now(),
        };
        self.mode_is_fallback.store(true, Ordering::Release);
        tracing::warn!("{reason}");
    }

    fn spawn_worker(&self, gamedata_path: &str) -> Result<DaemonProcess> {
        let (mut cmd, desc) = if let Some(factory) = &self.config.command_factory {
            let mut c = factory(gamedata_path);
            c.stdin(Stdio::piped())
                .stdout(Stdio::piped())
                .stderr(Stdio::piped());
            apply_no_window(&mut c);
            (c, "custom-daemon-command".to_owned())
        } else {
            build_default_daemon_command(
                &self.config.calc_dir,
                self.uv_bin_override.as_deref(),
                gamedata_path,
            )?
        };
        let (child, job) = spawn_in_kill_job(&mut cmd, &desc)
            .with_context(|| format!("启动常驻 Python 计算引擎失败：{desc}"))?;
        let mut proc = DaemonProcess::attach(child, job)?;
        if let Some(worker_pid) = wait_ready_handshake(&proc, self.config.startup_timeout)? {
            proc.set_worker_pid(worker_pid);
        }
        Ok(proc)
    }
}

impl PlanCalculator for DaemonPythonCalcBridge {
    fn calculate(&self, request: &CalcRequest) -> Result<CalcResponse> {
        let seq = self.next_req_id.fetch_add(1, Ordering::Relaxed) + 1;
        let req_id = format!("r-{seq}");
        let frame_bytes = encode_calc_frame(&req_id, request)?;
        match self.execute_locked(request, &req_id, frame_bytes) {
            SlotDecision::Completed(res) => res.map(|boxed| *boxed),
            SlotDecision::Fallback => self.fallback.calculate(request),
        }
    }

    fn worker_mode(&self) -> Option<&'static str> {
        Some(self.worker_mode())
    }
}

impl Drop for DaemonPythonCalcBridge {
    fn drop(&mut self) {
        let mut slot = self.lock_slot();
        if let DaemonState::Running(mut proc) =
            std::mem::replace(&mut slot.state, DaemonState::Idle)
        {
            proc.graceful_shutdown(DROP_SHUTDOWN_GRACE);
        }
    }
}

fn record_failure_and_check_trip(times: &mut VecDeque<Instant>, now: Instant) -> bool {
    while let Some(&front) = times.front() {
        if now.saturating_duration_since(front) > CIRCUIT_FAILURE_WINDOW {
            times.pop_front();
        } else {
            break;
        }
    }
    times.push_back(now);
    times.len() >= CIRCUIT_FAILURE_THRESHOLD
}
