//! OS subprocess command builders, Windows Kill-on-Close Job Object handle, and PID-tree cleanup.

use anyhow::{bail, Context, Result};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

/// Cross-platform handle wrapping a Windows Kill-on-Close Job Object.
pub(crate) struct KillJobHandle {
    #[cfg(windows)]
    job: Option<win32job::Job>,
}

impl KillJobHandle {
    /// Create the Kill-on-Close Job Object BEFORE `Command::spawn` to minimize the attach race.
    #[must_use]
    pub(crate) fn prepare() -> Self {
        #[cfg(windows)]
        {
            let mut info = win32job::ExtendedLimitInfo::new();
            info.limit_kill_on_job_close();
            let job = match win32job::Job::create_with_limit_info(&info) {
                Ok(job) => Some(job),
                Err(err) => {
                    tracing::warn!("创建 Windows Job Object 失败，将使用 taskkill 兜底：{err}");
                    None
                }
            };
            Self { job }
        }
        #[cfg(not(windows))]
        {
            Self {}
        }
    }

    pub(crate) fn assign_child(&mut self, child: &Child) {
        #[cfg(windows)]
        {
            use std::os::windows::io::AsRawHandle;
            if let Some(job) = self.job.as_ref() {
                let handle = child.as_raw_handle() as isize;
                if let Err(err) = job.assign_process(handle) {
                    tracing::debug!("绑定子进程到 Windows Job Object 失败（可能已退出）：{err}");
                    self.job = None;
                }
            }
        }
        #[cfg(not(windows))]
        let _ = child;
    }

    #[must_use]
    pub(crate) fn contains_pid(&self, pid: u32) -> bool {
        #[cfg(windows)]
        {
            self.job.as_ref().is_some_and(|job| {
                job.query_process_id_list()
                    .is_ok_and(|pids| pids.contains(&(pid as usize)))
            })
        }
        #[cfg(not(windows))]
        {
            let _ = pid;
            true
        }
    }

    pub(crate) fn release(&mut self) -> bool {
        #[cfg(windows)]
        {
            self.job.take().is_some()
        }
        #[cfg(not(windows))]
        {
            false
        }
    }
}

/// Pre-create a Windows Kill-on-Close Job Object, spawn `cmd`, and immediately assign the child.
pub(crate) fn spawn_in_kill_job(cmd: &mut Command, desc: &str) -> Result<(Child, KillJobHandle)> {
    let mut job = KillJobHandle::prepare();
    let child = cmd
        .spawn()
        .with_context(|| format!("启动子进程失败：{desc}"))?;
    job.assign_child(&child);
    Ok((child, job))
}

pub(crate) fn apply_no_window(cmd: &mut Command) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    #[cfg(not(windows))]
    let _ = cmd;
}

pub(crate) fn find_venv_python(calc_dir: &Path) -> Option<PathBuf> {
    #[cfg(windows)]
    let candidate = calc_dir.join(".venv").join("Scripts").join("python.exe");
    #[cfg(not(windows))]
    let candidate = calc_dir.join(".venv").join("bin").join("python");
    candidate.is_file().then_some(candidate)
}

pub(crate) fn build_uv_command(uv_bin: &Path, calc_dir: &Path) -> (Command, String) {
    let mut cmd = Command::new(uv_bin);
    cmd.current_dir(calc_dir)
        .args(["run", "--project"])
        .arg(calc_dir)
        .args(["python", "-m", "dd1_calc"])
        .env("PYTHONUTF8", "1")
        .env("PYTHONIOENCODING", "utf-8")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    apply_no_window(&mut cmd);
    let desc = format!("{} run --project {}", uv_bin.display(), calc_dir.display());
    (cmd, desc)
}

/// Build default `python -m dd1_calc --daemon [--gamedata <abs_path>]` command (`.venv` preferred).
pub(crate) fn build_default_daemon_command(
    calc_dir: &Path,
    uv_bin_override: Option<&Path>,
    gamedata_path: &str,
) -> Result<(Command, String)> {
    if !calc_dir.join("pyproject.toml").is_file() {
        bail!(
            "找不到 Python 计算引擎目录（缺少 pyproject.toml）：{}",
            calc_dir.display()
        );
    }
    let (mut cmd, desc) = if let Some(uv_bin) = uv_bin_override {
        build_uv_daemon_cmd(uv_bin, calc_dir)
    } else if let Some(venv_py) = find_venv_python(calc_dir) {
        let mut c = Command::new(&venv_py);
        c.current_dir(calc_dir).args(["-m", "dd1_calc", "--daemon"]);
        (c, format!("{} -m dd1_calc --daemon", venv_py.display()))
    } else {
        build_uv_daemon_cmd(Path::new("uv"), calc_dir)
    };
    if !gamedata_path.trim().is_empty() {
        let abs_gd = std::path::absolute(Path::new(gamedata_path))
            .unwrap_or_else(|_| PathBuf::from(gamedata_path));
        cmd.arg("--gamedata").arg(abs_gd);
    }
    cmd.env("PYTHONUTF8", "1")
        .env("PYTHONIOENCODING", "utf-8")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    apply_no_window(&mut cmd);
    Ok((cmd, desc))
}

fn build_uv_daemon_cmd(uv_bin: &Path, calc_dir: &Path) -> (Command, String) {
    let mut cmd = Command::new(uv_bin);
    cmd.current_dir(calc_dir)
        .args(["run", "--project"])
        .arg(calc_dir)
        .args(["python", "-m", "dd1_calc", "--daemon"]);
    let desc = format!(
        "{} run --project {} python -m dd1_calc --daemon",
        uv_bin.display(),
        calc_dir.display()
    );
    (cmd, desc)
}

/// Precisely terminate a single PID tree via `/PID <pid> /T /F` (never kills by image name).
pub(crate) fn taskkill_pid_tree(pid: u32) {
    #[cfg(windows)]
    {
        let pid_text = pid.to_string();
        let mut kill_cmd = Command::new("taskkill");
        kill_cmd
            .args(["/PID", &pid_text, "/T", "/F"])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null());
        apply_no_window(&mut kill_cmd);
        let _ = kill_cmd.status();
    }
    #[cfg(not(windows))]
    let _ = pid;
}

pub(crate) fn terminate_process_tree(child: &mut Child, killed_by_job: bool) {
    if matches!(child.try_wait(), Ok(Some(_))) {
        return;
    }
    if !killed_by_job {
        taskkill_pid_tree(child.id());
    }
    let _ = child.kill();
    let _ = child.wait();
}
