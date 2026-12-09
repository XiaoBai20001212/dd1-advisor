use anyhow::{Context, Result};
use clap::Parser;
use dd1_server::{
    build_router, start_save_watcher, AdvisorRuntime, AppState, RuntimeOverrides,
    DEFAULT_WATCH_DEBOUNCE,
};
use std::net::{IpAddr, Ipv4Addr, SocketAddr};
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;
use tokio::net::TcpListener;
use tracing_subscriber::EnvFilter;

#[derive(Debug, Parser)]
#[command(
    name = "dd1-server",
    about = "《暗黑地牢 1》本地只读军师 HTTP 服务与存档防抖监听守护进程"
)]
struct ServerArgs {
    /// Listening host address (loopback by default for local-only safety).
    #[arg(long, default_value = "127.0.0.1")]
    host: IpAddr,

    /// Listening port (overrides DD1_ADVISOR_PORT and data/config.json; default 18420).
    #[arg(long)]
    port: Option<u16>,

    /// Explicit Darkest Dungeon 1 game installation directory (read-only).
    #[arg(long)]
    game_dir: Option<PathBuf>,

    /// Explicit Darkest Dungeon 1 save root or profile_N directory (read-only).
    #[arg(long)]
    save_dir: Option<PathBuf>,

    /// Explicit save profile slot name (e.g. `profile_0`). Fails cleanly if missing.
    #[arg(long)]
    profile_slot: Option<String>,

    /// Runtime data directory (default: <project_root>/data).
    #[arg(long)]
    data_dir: Option<PathBuf>,

    /// Python dd1_calc project directory (default: <project_root>/calc).
    #[arg(long)]
    calc_dir: Option<PathBuf>,

    /// Built frontend static directory (default: <project_root>/web/dist).
    #[arg(long)]
    web_dir: Option<PathBuf>,
}

#[tokio::main]
async fn main() -> Result<()> {
    init_tracing();
    let args = ServerArgs::parse();

    let overrides = RuntimeOverrides {
        game_dir: args.game_dir,
        save_dir: args.save_dir,
        data_dir: args.data_dir,
        calc_dir: args.calc_dir,
        web_dir: args.web_dir,
        profile_slot: args.profile_slot,
        port: args.port,
        ..Default::default()
    };

    // Default server assembly injects lazy-started `DaemonPythonCalcBridge` (spawns Python only
    // on the first `calculate()` inside `run_initial_bootstrap`, avoiding gamedata_calc race).
    let runtime = Arc::new(AdvisorRuntime::from_overrides(&overrides)?);
    let port = runtime.config().port;
    let _ = runtime.config().require_game_dir()?;
    let save_dir = runtime.config().require_save_dir()?.to_path_buf();

    // Bind TCP listener BEFORE running slow bootstrap (gamedata scan + Python calc) so callers
    // like `start-advisor.ps1` get instant `/api/status` feedback instead of cold-start timeouts.
    let bind_ip = if args.host.is_unspecified() {
        IpAddr::V4(Ipv4Addr::LOCALHOST)
    } else {
        args.host
    };
    let addr = SocketAddr::new(bind_ip, port);
    let listener = TcpListener::bind(addr)
        .await
        .with_context(|| format!("监听地址 {addr} 失败（端口可能被占用）"))?;

    let app_state = AppState::initializing(Arc::clone(&runtime));
    // Install save watcher unconditionally so recovery via `/api/rescan` or `/api/replan` after a
    // transient cold-start failure still has live save synchronization (`refresh_from_save_change`
    // is a safe no-op while Initializing/Failed).
    match start_save_watcher(save_dir, app_state.clone(), DEFAULT_WATCH_DEBOUNCE) {
        Ok(guard) => app_state.install_watcher(guard),
        Err(err) => tracing::error!("启动存档目录监听失败：{err:#}"),
    }

    let bg_state = app_state.clone();
    let bootstrap_task = tokio::spawn(async move {
        tracing::info!(
            profile = %bg_state.runtime().config().profile_key,
            "正在后台初始化游戏静态真值库与本周计划..."
        );
        match bg_state.run_initial_bootstrap().await {
            Ok(bundle) => {
                tracing::info!(
                    estate = %bundle.snapshot.estate_name,
                    week = bundle.snapshot.week,
                    reason = %bundle.last_sync_reason,
                    "后台初始化完成，服务已全面就绪"
                );
            }
            Err(err) => {
                tracing::error!(
                    "后台初始化失败（可通过 POST /api/rescan 或 /api/replan 重试）：{err:#}"
                );
            }
        }
    });

    let shutdown_state = app_state.clone();
    let router = build_router(app_state);
    tracing::info!("dd1-server 已开始监听：http://{addr}");
    axum::serve(listener, router)
        .with_graceful_shutdown(shutdown_signal())
        .await
        .context("HTTP 服务异常退出")?;

    bootstrap_task.abort();
    let _ = tokio::time::timeout(Duration::from_millis(150), bootstrap_task).await;
    shutdown_state.shutdown_watcher();
    drop(shutdown_state);
    Ok(())
}

fn init_tracing() {
    let filter = EnvFilter::try_from_default_env().unwrap_or_else(|_| EnvFilter::new("info"));
    let _ = tracing_subscriber::fmt()
        .with_env_filter(filter)
        .with_target(false)
        .try_init();
}

async fn shutdown_signal() {
    let _ = tokio::signal::ctrl_c().await;
    tracing::info!("收到退出信号，正在优雅关闭 dd1-server...");
}
