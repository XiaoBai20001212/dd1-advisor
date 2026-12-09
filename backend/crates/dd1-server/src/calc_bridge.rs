use crate::calc_job::{
    apply_no_window, build_uv_command, find_venv_python, spawn_in_kill_job,
};
use crate::calc_process::{excerpt, excerpt_tail, run_child_io_with_job};
use anyhow::{bail, Context, Result};
use dd1_model::{CalcRequest, CalcResponse, SCHEMA_VERSION};
use std::env;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::Duration;

/// Optional environment override for the `uv` executable path.
pub const ENV_UV_BIN: &str = "DD1_ADVISOR_UV_BIN";

/// Default timeout for a single Python `dd1_calc` calculation run.
pub const DEFAULT_CALC_TIMEOUT: Duration = Duration::from_secs(60);

/// Structured classification carried inside `anyhow::Error` across `PlanCalculator`
/// so callers reliably distinguish user What-if conflicts (`400`) from internal bugs (`500`).
#[derive(Debug, thiserror::Error)]
pub enum CalcEngineError {
    #[error("Python 计算引擎约束冲突：{0}")]
    Conflict(String),
    #[error("Python 计算引擎内部异常：{0}")]
    Internal(String),
}

/// Abstraction over the deterministic decision calculation engine (enables hermetic testing
/// and `DaemonPythonCalcBridge` drop-in replacement).
pub trait PlanCalculator: Send + Sync {
    fn calculate(&self, request: &CalcRequest) -> Result<CalcResponse>;

    /// Current calculation worker mode (`"daemon"` or `"oneshot_fallback"`), if reported.
    fn worker_mode(&self) -> Option<&'static str> {
        None
    }
}

/// Subprocess bridge invoking Python `dd1_calc` (prefers local `.venv` Python, falls back to `uv`).
#[derive(Debug, Clone)]
pub struct PythonCalcBridge {
    calc_dir: PathBuf,
    timeout: Duration,
    uv_bin_override: Option<PathBuf>,
}

impl PythonCalcBridge {
    #[must_use]
    pub fn new(calc_dir: PathBuf) -> Self {
        Self::with_timeout(calc_dir, DEFAULT_CALC_TIMEOUT)
    }

    #[must_use]
    pub fn with_timeout(calc_dir: PathBuf, timeout: Duration) -> Self {
        let uv_bin_override = env::var_os(ENV_UV_BIN)
            .filter(|v| !v.is_empty())
            .map(PathBuf::from);
        Self {
            calc_dir,
            timeout,
            uv_bin_override,
        }
    }

    #[must_use]
    pub fn calc_dir(&self) -> &Path {
        &self.calc_dir
    }

    fn build_command(&self) -> (Command, String) {
        if let Some(uv_bin) = &self.uv_bin_override {
            return build_uv_command(uv_bin, &self.calc_dir);
        }
        if let Some(venv_py) = find_venv_python(&self.calc_dir) {
            let mut cmd = Command::new(&venv_py);
            cmd.current_dir(&self.calc_dir)
                .arg("-m")
                .arg("dd1_calc")
                .env("PYTHONUTF8", "1")
                .env("PYTHONIOENCODING", "utf-8")
                .stdin(Stdio::piped())
                .stdout(Stdio::piped())
                .stderr(Stdio::piped());
            apply_no_window(&mut cmd);
            let desc = format!("{} -m dd1_calc", venv_py.display());
            return (cmd, desc);
        }
        build_uv_command(Path::new("uv"), &self.calc_dir)
    }
}

impl PlanCalculator for PythonCalcBridge {
    fn calculate(&self, request: &CalcRequest) -> Result<CalcResponse> {
        if !self.calc_dir.join("pyproject.toml").is_file() {
            bail!(
                "找不到 Python 计算引擎目录（缺少 pyproject.toml）：{}",
                self.calc_dir.display()
            );
        }

        let normalized_req = if !request.gamedata_path.trim().is_empty()
            && !Path::new(&request.gamedata_path).is_absolute()
        {
            let mut cloned = request.clone();
            cloned.gamedata_path = std::path::absolute(Path::new(&request.gamedata_path))
                .unwrap_or_else(|_| PathBuf::from(&request.gamedata_path))
                .to_string_lossy()
                .into_owned();
            Some(cloned)
        } else {
            None
        };
        let effective_req = normalized_req.as_ref().unwrap_or(request);

        let payload = serde_json::to_vec(effective_req).context("序列化 CalcRequest JSON 失败")?;
        let (mut cmd, cmd_desc) = self.build_command();
        let (child, job) = spawn_in_kill_job(&mut cmd, &cmd_desc)
            .with_context(|| format!("启动 Python 计算引擎失败：{cmd_desc}"))?;
        let (status, stdout_bytes, stderr_bytes) =
            run_child_io_with_job(child, job, payload, self.timeout)?;
        let stderr_text = String::from_utf8_lossy(&stderr_bytes).trim().to_owned();

        if !status.success() {
            if let Some(conflict) = extract_oneshot_conflict(&stderr_text) {
                return Err(anyhow::Error::new(CalcEngineError::Conflict(conflict)));
            }
            return Err(anyhow::Error::new(CalcEngineError::Internal(format!(
                "退出异常（code={:?}）：{}",
                status.code(),
                excerpt_tail(&stderr_text, 600)
            ))));
        }

        let stdout_text =
            String::from_utf8(stdout_bytes).context("Python 计算引擎 stdout 不是合法 UTF-8")?;
        let trimmed = stdout_text.trim();
        if trimmed.is_empty() {
            bail!(
                "Python 计算引擎 stdout 为空。stderr：{}",
                excerpt(&stderr_text, 400)
            );
        }

        let response: CalcResponse = serde_json::from_str(trimmed).with_context(|| {
            format!(
                "解析 Python 计算引擎返回的 CalcResponse JSON 失败。stderr：{}",
                excerpt(&stderr_text, 400)
            )
        })?;

        if response.schema_version != SCHEMA_VERSION {
            bail!(
                "计算引擎契约版本不匹配：期望 schema_version={SCHEMA_VERSION}，实际={}",
                response.schema_version
            );
        }

        Ok(response)
    }

    fn worker_mode(&self) -> Option<&'static str> {
        Some("oneshot_fallback")
    }
}

fn extract_oneshot_conflict(stderr_text: &str) -> Option<String> {
    if stderr_text.contains("Traceback (most recent call last)") {
        return None;
    }
    for line in stderr_text.lines().rev() {
        if let Some(rest) = line.trim().strip_prefix("WhatIfConflictError:") {
            let msg = rest.trim();
            if !msg.is_empty() {
                return Some(msg.to_owned());
            }
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::calc_process::run_child_io;
    use std::thread;
    use std::time::Instant;

    fn find_any_python() -> Option<PathBuf> {
        let project_calc = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("..")
            .join("..")
            .join("..")
            .join("calc");
        find_venv_python(&project_calc)
    }

    #[test]
    fn broken_pipe_reaps_child_and_joins_pipes_without_leak() -> Result<()> {
        let Some(py) = find_any_python() else {
            return Ok(());
        };
        let child = Command::new(&py)
            .args([
                "-c",
                "import sys; sys.stderr.write('early_exit_err\\n'); sys.stderr.flush(); sys.exit(2)",
            ])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()?;

        let large_payload = vec![b'x'; 512 * 1024];
        let res = run_child_io(child, large_payload, Duration::from_secs(5));
        match res {
            Err(err) => {
                let msg = format!("{err:#}");
                assert!(msg.contains("stdin 失败"), "unexpected error: {msg}");
            }
            Ok((status, _, stderr)) => {
                assert!(!status.success());
                assert!(String::from_utf8_lossy(&stderr).contains("early_exit_err"));
            }
        }
        Ok(())
    }

    #[test]
    fn timeout_terminates_process_tree_and_joins_pipe_threads() -> Result<()> {
        let Some(py) = find_any_python() else {
            return Ok(());
        };
        let child = Command::new(&py)
            .args(["-c", "import time; time.sleep(15)"])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()?;

        let started = Instant::now();
        let Err(err) = run_child_io(child, b"{}".to_vec(), Duration::from_millis(200)) else {
            bail!("sleeping subprocess must hit timeout");
        };
        let elapsed = started.elapsed();
        assert!(format!("{err:#}").contains("超时"), "got: {err:#}");
        assert!(
            elapsed < Duration::from_secs(3),
            "took too long: {elapsed:?}"
        );
        Ok(())
    }

    #[test]
    fn large_stdin_write_is_bounded_by_total_timeout() -> Result<()> {
        let Some(py) = find_any_python() else {
            return Ok(());
        };
        let child = Command::new(&py)
            .args(["-c", "import time; time.sleep(20)"])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()?;

        let started = Instant::now();
        let huge_payload = vec![b'a'; 2 * 1024 * 1024];
        let Err(err) = run_child_io(child, huge_payload, Duration::from_millis(250)) else {
            bail!("unconsumed stdin write must hit total timeout");
        };
        let elapsed = started.elapsed();
        assert!(format!("{err:#}").contains("超时"), "got: {err:#}");
        assert!(
            elapsed < Duration::from_secs(3),
            "stdin write blocked: {elapsed:?}"
        );
        Ok(())
    }

    #[test]
    fn grandchild_inheriting_pipes_does_not_hang_drain_and_is_cleaned() -> Result<()> {
        let Some(py) = find_any_python() else {
            return Ok(());
        };
        let script = "import subprocess, sys; p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'], close_fds=False); print(p.pid, flush=True)";
        let child = Command::new(&py)
            .args(["-c", script])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()?;

        let started = Instant::now();
        let (status, stdout, _) = run_child_io(child, b"{}".to_vec(), Duration::from_secs(5))?;
        let elapsed = started.elapsed();
        assert!(status.success());
        assert!(
            elapsed < Duration::from_secs(4),
            "drain_pipes must not hang on grandchild: {elapsed:?}"
        );
        let pid_str = String::from_utf8_lossy(&stdout).trim().to_owned();
        let grandchild_pid: u32 = pid_str
            .parse()
            .map_err(|e| anyhow::anyhow!("expected grandchild pid, got `{pid_str}`: {e}"))?;
        #[cfg(windows)]
        {
            thread::sleep(Duration::from_millis(80));
            let check = Command::new("tasklist")
                .args(["/FI", &format!("PID eq {grandchild_pid}"), "/NH"])
                .output()?;
            let listing = String::from_utf8_lossy(&check.stdout);
            assert!(
                !listing.contains(&grandchild_pid.to_string()),
                "orphan grandchild PID {grandchild_pid} must be reaped by Job Object, got:\n{listing}"
            );
        }
        Ok(())
    }
}
