use crate::state::{AppState, AppStateInner};
use anyhow::{Context, Result};
use notify::{Event, EventKind, RecommendedWatcher, RecursiveMode, Watcher};
use std::path::{Path, PathBuf};
use std::sync::Weak;
use std::time::Duration;
use tokio::sync::mpsc;
use tokio::task::JoinHandle;
use tokio::time::Instant;

/// Default 300ms debounce window for save-directory filesystem events (`docs/AGENTS.md`).
pub const DEFAULT_WATCH_DEBOUNCE: Duration = Duration::from_millis(300);

/// Guard owning the OS filesystem watcher and its background debounce task.
pub struct SaveWatcherGuard {
    _watcher: RecommendedWatcher,
    task: JoinHandle<()>,
}

impl Drop for SaveWatcherGuard {
    fn drop(&mut self) {
        self.task.abort();
    }
}

/// Start monitoring `save_dir` (read-only) with a debounce window.
///
/// Only reacts to write/create/rename/remove events targeting `persist.*.json` files so our own
/// read-only inspections never create feedback loops.
pub fn start_save_watcher(
    save_dir: PathBuf,
    state: AppState,
    debounce: Duration,
) -> Result<SaveWatcherGuard> {
    let (tx, rx) = mpsc::unbounded_channel::<()>();

    let mut watcher = notify::recommended_watcher(move |res: notify::Result<Event>| match res {
        Ok(event) if is_relevant_save_event(&event) => {
            let _ = tx.send(());
        }
        Ok(_) => {}
        Err(err) => {
            tracing::warn!("存档监听事件异常：{err}");
        }
    })
    .context("初始化文件系统监听器失败")?;

    watcher
        .watch(&save_dir, RecursiveMode::NonRecursive)
        .with_context(|| format!("监控存档目录失败：{}", save_dir.display()))?;

    let weak_inner = state.downgrade_inner();
    drop(state);
    let task = tokio::spawn(run_debounce_loop(rx, weak_inner, debounce));
    tracing::info!(
        "已启动存档目录监听（{}ms 防抖）：{}",
        debounce.as_millis(),
        save_dir.display()
    );

    Ok(SaveWatcherGuard {
        _watcher: watcher,
        task,
    })
}

/// Determine whether a `notify::Event` indicates a real modification to a `persist.*.json` file.
#[must_use]
pub fn is_relevant_save_event(event: &Event) -> bool {
    if matches!(event.kind, EventKind::Access(_)) {
        return false;
    }
    if event.paths.is_empty() {
        return true;
    }
    event.paths.iter().any(|p| is_persist_save_file(p))
}

#[must_use]
fn is_persist_save_file(path: &Path) -> bool {
    path.file_name()
        .and_then(|n| n.to_str())
        .map(str::to_ascii_lowercase)
        .is_some_and(|name| name.starts_with("persist.") && name.ends_with(".json"))
}

async fn run_debounce_loop(
    mut rx: mpsc::UnboundedReceiver<()>,
    state: Weak<AppStateInner>,
    debounce: Duration,
) {
    while rx.recv().await.is_some() {
        let sleep = tokio::time::sleep(debounce);
        tokio::pin!(sleep);

        loop {
            tokio::select! {
                maybe_ev = rx.recv() => {
                    if maybe_ev.is_none() {
                        return;
                    }
                    sleep.as_mut().reset(Instant::now() + debounce);
                }
                () = &mut sleep => {
                    break;
                }
            }
        }

        let Some(inner) = state.upgrade() else {
            return;
        };
        match inner.refresh_from_save_change().await {
            Ok(true) => {
                if let crate::state::LiveState::Ready(snap) = inner.cached_live_state() {
                    tracing::info!(
                        week = snap.snapshot.week,
                        recalculated = snap.last_sync_recalculated,
                        reason = %snap.last_sync_reason,
                        "存档变更已同步"
                    );
                }
            }
            Ok(false) => {
                tracing::debug!("存档事件防抖后内容无变化，跳过刷新");
            }
            Err(err) => {
                tracing::warn!("存档变更自动刷新失败（保留上次稳定快照）：{err:#}");
            }
        }
    }
}
