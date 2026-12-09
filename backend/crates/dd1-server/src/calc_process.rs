//! Shared subprocess lifecycle, bounded pipe draining, and Windows Job Object primitives.
//!
//! Designed to be shared by one-shot `PythonCalcBridge` and future Wave-2 `DaemonPythonCalcBridge`.

use crate::calc_job::{terminate_process_tree, KillJobHandle};
use anyhow::{bail, Context, Result};
use std::io::{Read, Write};
use std::process::Child;
use std::sync::{mpsc, Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

/// Grace period to finish draining stdout/stderr after the child process exits.
const PIPE_DRAIN_GRACE: Duration = Duration::from_millis(1_500);

/// Grace period to wait for pipe/stdin threads after forceful termination.
const TERMINATE_DRAIN_GRACE: Duration = Duration::from_millis(400);

pub(crate) struct PipeReader {
    buf: Arc<Mutex<Vec<u8>>>,
    done_rx: mpsc::Receiver<()>,
    handle: Option<thread::JoinHandle<()>>,
    finished: bool,
}

impl PipeReader {
    pub(crate) fn spawn<R: Read + Send + 'static>(pipe: Option<R>) -> Self {
        let buf = Arc::new(Mutex::new(Vec::new()));
        let (done_tx, done_rx) = mpsc::sync_channel(1);
        let shared = Arc::clone(&buf);
        let handle = thread::spawn(move || {
            if let Some(mut reader) = pipe {
                let mut chunk = [0u8; 8192];
                while let Ok(n) = reader.read(&mut chunk) {
                    if n == 0 {
                        break;
                    }
                    match shared.lock() {
                        Ok(mut guard) => guard.extend_from_slice(&chunk[..n]),
                        Err(poisoned) => poisoned.into_inner().extend_from_slice(&chunk[..n]),
                    }
                }
            }
            let _ = done_tx.send(());
        });
        Self {
            buf,
            done_rx,
            handle: Some(handle),
            finished: false,
        }
    }

    pub(crate) fn wait_until(&mut self, deadline: Instant) -> bool {
        if self.finished {
            return true;
        }
        let wait = deadline.saturating_duration_since(Instant::now());
        if self.done_rx.recv_timeout(wait).is_ok() {
            self.finished = true;
            if let Some(handle) = self.handle.take() {
                let _ = handle.join();
            }
            return true;
        }
        false
    }

    pub(crate) fn take_collected(&self) -> Vec<u8> {
        match self.buf.lock() {
            Ok(guard) => guard.clone(),
            Err(poisoned) => poisoned.into_inner().clone(),
        }
    }
}

pub(crate) struct StdinWriter {
    done_rx: mpsc::Receiver<std::io::Result<()>>,
    handle: Option<thread::JoinHandle<()>>,
    result: Option<std::io::Result<()>>,
}

impl StdinWriter {
    pub(crate) fn spawn(stdin: Option<std::process::ChildStdin>, payload: Vec<u8>) -> Self {
        let (done_tx, done_rx) = mpsc::sync_channel(1);
        let handle = thread::spawn(move || {
            let res = if let Some(mut pipe) = stdin {
                let w = pipe.write_all(&payload);
                drop(pipe);
                w
            } else {
                Ok(())
            };
            let _ = done_tx.send(res);
        });
        Self {
            done_rx,
            handle: Some(handle),
            result: None,
        }
    }

    pub(crate) fn poll(&mut self) {
        if self.result.is_none() {
            if let Ok(res) = self.done_rx.try_recv() {
                self.result = Some(res);
                if let Some(handle) = self.handle.take() {
                    let _ = handle.join();
                }
            }
        }
    }

    pub(crate) fn wait_until(&mut self, deadline: Instant) {
        if self.result.is_some() {
            return;
        }
        let wait = deadline.saturating_duration_since(Instant::now());
        if let Ok(res) = self.done_rx.recv_timeout(wait) {
            self.result = Some(res);
            if let Some(handle) = self.handle.take() {
                let _ = handle.join();
            }
        }
    }

    pub(crate) fn take_error(&mut self) -> Option<std::io::Error> {
        self.result.take().and_then(Result::err)
    }
}

/// RAII guard binding the child to a Windows Kill-on-Close Job Object and guaranteeing bounded
/// pipe/stdin cleanup on every return, error, panic, or timeout path.
pub(crate) struct ChildGuard {
    child: Option<Child>,
    job: KillJobHandle,
    stdin_writer: Option<StdinWriter>,
    stdout_reader: Option<PipeReader>,
    stderr_reader: Option<PipeReader>,
}

impl ChildGuard {
    pub(crate) fn new(mut child: Child, job: KillJobHandle, payload: Vec<u8>) -> Self {
        let stdin_writer = Some(StdinWriter::spawn(child.stdin.take(), payload));
        let stdout_reader = Some(PipeReader::spawn(child.stdout.take()));
        let stderr_reader = Some(PipeReader::spawn(child.stderr.take()));
        Self {
            child: Some(child),
            job,
            stdin_writer,
            stdout_reader,
            stderr_reader,
        }
    }

    pub(crate) fn wait_until(
        &mut self,
        deadline: Instant,
        timeout: Duration,
    ) -> Result<std::process::ExitStatus> {
        loop {
            if let Some(writer) = self.stdin_writer.as_mut() {
                writer.poll();
            }
            let status = match self.child.as_mut() {
                Some(child) => child.try_wait().context("轮询 dd1_calc 子进程状态失败")?,
                None => bail!("dd1_calc 子进程句柄已释放"),
            };
            if let Some(exit_status) = status {
                self.child = None;
                return Ok(exit_status);
            }
            if Instant::now() >= deadline {
                self.terminate_and_reap();
                bail!(
                    "Python 计算引擎执行超时（>{}ms），已中止子进程树",
                    timeout.as_millis()
                );
            }
            thread::sleep(Duration::from_millis(15));
        }
    }

    pub(crate) fn drain_pipes_bounded(&mut self, grace: Duration) -> (Vec<u8>, Vec<u8>) {
        let deadline = Instant::now() + grace;
        let out_done = self
            .stdout_reader
            .as_mut()
            .is_none_or(|r| r.wait_until(deadline));
        let err_done = self
            .stderr_reader
            .as_mut()
            .is_none_or(|r| r.wait_until(deadline));

        if !out_done || !err_done {
            self.release_job_object();
            let final_deadline = Instant::now() + TERMINATE_DRAIN_GRACE;
            let out_reaped = self
                .stdout_reader
                .as_mut()
                .is_none_or(|r| r.wait_until(final_deadline));
            let err_reaped = self
                .stderr_reader
                .as_mut()
                .is_none_or(|r| r.wait_until(final_deadline));
            if !out_reaped || !err_reaped {
                tracing::warn!("子进程管道读取超过截止时间（疑似外部句柄继承），已放弃等待以防阻塞");
            }
        }

        let stdout = self
            .stdout_reader
            .take()
            .map(|r| r.take_collected())
            .unwrap_or_default();
        let stderr = self
            .stderr_reader
            .take()
            .map(|r| r.take_collected())
            .unwrap_or_default();
        (stdout, stderr)
    }

    pub(crate) fn release_job_object(&mut self) -> bool {
        self.job.release()
    }

    pub(crate) fn terminate_and_reap(&mut self) {
        let killed_by_job = self.release_job_object();
        if let Some(mut child) = self.child.take() {
            terminate_process_tree(&mut child, killed_by_job);
        }
        let deadline = Instant::now() + TERMINATE_DRAIN_GRACE;
        if let Some(writer) = self.stdin_writer.as_mut() {
            writer.wait_until(deadline);
        }
        let _ = self.drain_pipes_bounded(TERMINATE_DRAIN_GRACE);
    }
}

impl Drop for ChildGuard {
    fn drop(&mut self) {
        self.terminate_and_reap();
    }
}

#[cfg_attr(not(test), allow(dead_code))]
pub(crate) fn run_child_io(
    child: Child,
    payload: Vec<u8>,
    timeout: Duration,
) -> Result<(std::process::ExitStatus, Vec<u8>, Vec<u8>)> {
    let mut job = KillJobHandle::prepare();
    job.assign_child(&child);
    run_child_io_with_job(child, job, payload, timeout)
}

pub(crate) fn run_child_io_with_job(
    child: Child,
    job: KillJobHandle,
    payload: Vec<u8>,
    timeout: Duration,
) -> Result<(std::process::ExitStatus, Vec<u8>, Vec<u8>)> {
    let deadline = Instant::now() + timeout;
    let mut guard = ChildGuard::new(child, job, payload);
    let status = guard.wait_until(deadline, timeout)?;

    let stdin_deadline = Instant::now() + TERMINATE_DRAIN_GRACE;
    let stdin_err = guard.stdin_writer.as_mut().and_then(|w| {
        w.wait_until(stdin_deadline);
        w.take_error()
    });

    let (stdout_bytes, stderr_bytes) = guard.drain_pipes_bounded(PIPE_DRAIN_GRACE);
    guard.release_job_object();

    if let Some(err) = stdin_err {
        if status.success() || stderr_bytes.is_empty() {
            let stderr_text = String::from_utf8_lossy(&stderr_bytes).trim().to_owned();
            bail!(
                "向 dd1_calc 子进程写入 CalcRequest stdin 失败：{err}。stderr：{}",
                excerpt(&stderr_text, 400)
            );
        }
    }

    Ok((status, stdout_bytes, stderr_bytes))
}

pub(crate) fn excerpt(text: &str, max_chars: usize) -> String {
    if text.is_empty() {
        return "（无日志输出）".to_owned();
    }
    let collected: String = text.chars().take(max_chars).collect();
    if text.chars().count() > max_chars {
        format!("{collected}...")
    } else {
        collected
    }
}

pub(crate) fn excerpt_tail(text: &str, max_chars: usize) -> String {
    if text.is_empty() {
        return "（无日志输出）".to_owned();
    }
    let total = text.chars().count();
    if total <= max_chars {
        return text.to_owned();
    }
    let tail: String = text.chars().skip(total - max_chars).collect();
    format!("...{tail}")
}
