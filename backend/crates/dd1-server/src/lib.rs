//! Shared runtime core, eyes-vs-brain plan state machine, low-token brief/inspect renderer,
//! debounced save watcher, single-source official labels, and local Axum HTTP API for `dd1-advisor`.

pub mod api;
mod api_types;
pub mod brief;
mod brief_helpers;
pub mod brief_quirks;
pub mod calc_bridge;
pub mod calc_daemon;
mod calc_daemon_io;
mod calc_daemon_proto;
mod calc_job;
mod calc_process;
pub mod config;
mod display_label_defaults;
pub mod display_labels;
mod hero_meta;
pub mod inspect;
mod inspect_detail;
mod inspect_hamlet;
mod inspect_hero;
mod inspect_overview;
mod inspect_trinkets;
mod labels;
pub mod plan_state;
pub mod plan_view;
pub mod runtime;
pub mod simulate;
pub mod simulate_delta;
pub mod state;
pub mod store;
pub mod store_history;
pub mod store_integrity;
pub mod style_diff;
pub mod watcher;

pub use api::build_router;
pub use brief::{render_brief, BRIEF_MAX_CHARS};
pub use brief_quirks::{format_hero_quirks, format_key_quirks, pick_fallback_quirks};
pub use calc_bridge::{PlanCalculator, PythonCalcBridge};
pub use calc_daemon::{
    DaemonCommandFactory, DaemonConfig, DaemonPythonCalcBridge, DEFAULT_CIRCUIT_COOLDOWN,
    DEFAULT_DAEMON_REQUEST_TIMEOUT, DEFAULT_DAEMON_STARTUP_TIMEOUT, DEFAULT_DAEMON_WRITE_TIMEOUT,
};
pub use config::{
    compute_profile_key, load_app_config, now_rfc3339, parse_risk_mode, risk_mode_zh,
    save_app_config, update_app_config, ResolvedConfig, RuntimeOverrides, ENV_PROFILE_SLOT,
};
pub use display_labels::{
    build_display_labels, build_hero_view_meta, hero_action_meta, DisplayLabels, HeroViewMeta,
};
pub use inspect::{render_inspect, InspectError, InspectResult};
pub use plan_state::{
    decide_recalculation, load_plan_state, load_plan_state_with_stamp, read_plan_file_stamp,
    save_plan_state, sync_plan_state, write_committed_plan_state, PlanFileStamp, PlanSyncOutcome,
    PlanSyncParams, PlanSyncReason, PlanValidationContext,
};
pub use plan_view::{detect_plan_stale_reason, render_plan_summary};
pub use runtime::{warning_severity_rank, AdvisorBundle, AdvisorRuntime};
pub use simulate::{
    ChecklistStatus, CommitPlanError, CommitPlanRequest, SimulateError, SimulateRequest,
    SimulateResponse,
};
pub use simulate_delta::{
    compute_simulation_delta, AddedAction, CrowdedOutAction, SimulationDelta,
};
pub use state::{AppState, LiveState};
pub use style_diff::{compute_style_diff, StyleDiffResponse, StyleSummary};
pub use store::{
    ensure_gamedata, ensure_gamedata_with_calc, ensure_week_history, gamedata_calc_sibling,
    load_history, load_snapshot_resilient, load_snapshot_resilient_with_mode,
    load_snapshot_with_retry, load_snapshot_with_retry_mode, maybe_migrate_legacy_history,
    snapshot_to_history_point, validate_core_save_files, validate_core_save_files_with_mode,
    GamedataLoadResult,
};
pub use watcher::{start_save_watcher, SaveWatcherGuard, DEFAULT_WATCH_DEBOUNCE};
