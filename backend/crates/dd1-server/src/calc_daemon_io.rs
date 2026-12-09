//! Bounded I/O channels, daemon command builder, and Job-Object subprocess handle.
//!
//! Enforces all three §4.3 anti-deadlock invariants:
//! 1. Dedicated `stdin` writer thread with bounded write timeout (prevents >64 KB hang).
//! 2. Dedicated `stdout` line reader thread with `mpsc::recv_timeout`.
//! 3. Dedicated `stderr` 64 KB bounded ring drain thread (never stalls pipe or leaks RAM).

use crate::calc_job::{taskkill_pid_tree, terminate_process_tree, KillJobHandle};
use anyhow::{bail, Context, Result};
use std::collections::VecDeque;
use std::io::{self, BufRead, BufReader, Read, Write};
use std::process::{Child, ChildStdin, ChildStdout};
use std::sync::{mpsc, Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

/// Hard memory cap for the `stderr` ring buffer drained from the long-lived Python worker.
pub(crate) const STDERR_RING_CAP_BYTES: usize = 64 * 1024;
const THREAD_JOIN_GRACE: Duration = Duration::from_millis(250);
const PIPE_CLOSE_PROBE: Duration = Duration::from_millis(50);
const SHUTDOWN_WRITE_TIMEOUT: Duration = Duration::from_millis(100);

struct WriteJob {
    payload: Vec<u8>,
    done_tx: mpsc::SyncSender<io::Result<()>>,
}

struct StdinChannel {
    tx: Option<mpsc::SyncSender<WriteJob>>,
    done_rx: mpsc::Receiver<()>,
    handle: Option<thread::JoinHandle<()>>,
}

impl StdinChannel {
    fn spawn(stdin: ChildStdin) -> Self {
        let (tx, rx) = mpsc::sync_channel::<WriteJob>(1);
        let (done_tx, done_rx) = mpsc::sync_channel(1);
        let handle = thread::spawn(move || {
            let mut pipe = stdin;
            while let Ok(job) = rx.recv() {
                let res = pipe.write_all(&job.payload).and_then(|()| pipe.flush());
                let failed = res.is_err();
                let _ = job.done_tx.send(res);
                if failed {
                    break;
                }
            }
            drop(pipe);
            let _ = done_tx.send(());
        });
        Self {
            tx: Some(tx),
            done_rx,
            handle: Some(handle),
        }
    }

    fn write_bounded(&self, payload: Vec<u8>, timeout: Duration) -> Result<()> {
        let Some(tx) = self.tx.as_ref() else {
            bail!("常驻 Python 子进程 stdin 通道已关闭");
        };
        let (done_tx, done_rx) = mpsc::sync_channel(1);
        tx.try_send(WriteJob { payload, done_tx })
            .map_err(|_| anyhow::anyhow!("常驻 Python 子进程 stdin 写通道繁忙或已关闭"))?;
        match done_rx.recv_timeout(timeout) {
            Ok(Ok(())) => Ok(()),
            Ok(Err(err)) => bail!("写入常驻 Python 子进程 stdin 失败：{err}"),
            Err(mpsc::RecvTimeoutError::Timeout) => {
                bail!(
                    "写入常驻 Python 子进程 stdin 超时（>{}ms）",
                    timeout.as_millis()
                )
            }
            Err(mpsc::RecvTimeoutError::Disconnected) => {
                bail!("常驻 Python 子进程 stdin 写线程已提前退出")
            }
        }
    }

    fn close_sender(&mut self) {
        self.tx = None;
    }
}

struct StdoutLineChannel {
    rx: mpsc::Receiver<io::Result<Option<String>>>,
    done_rx: mpsc::Receiver<()>,
    handle: Option<thread::JoinHandle<()>>,
}

impl StdoutLineChannel {
    fn spawn(stdout: ChildStdout) -> Self {
        let (tx, rx) = mpsc::channel();
        let (done_tx, done_rx) = mpsc::sync_channel(1);
        let handle = thread::spawn(move || {
            let mut reader = BufReader::new(stdout);
            loop {
                let mut line = String::new();
                match reader.read_line(&mut line) {
                    Ok(0) => {
                        let _ = tx.send(Ok(None));
                        break;
                    }
                    Ok(_) => {
                        if tx.send(Ok(Some(line))).is_err() {
                            break;
                        }
                    }
                    Err(err) => {
                        let _ = tx.send(Err(err));
                        break;
                    }
                }
            }
            let _ = done_tx.send(());
        });
        Self {
            rx,
            done_rx,
            handle: Some(handle),
        }
    }

    fn recv_non_empty_line(&self, deadline: Instant) -> Result<String> {
        loop {
            let remaining = deadline.saturating_duration_since(Instant::now());
            if remaining.is_zero() {
                bail!("等待常驻 Python 子进程 stdout 响应超时");
            }
            match self.rx.recv_timeout(remaining) {
                Ok(Ok(Some(line))) if !line.trim().is_empty() => return Ok(line.trim().to_owned()),
                Ok(Ok(Some(_))) => continue,
                Ok(Ok(None)) => bail!("常驻 Python 子进程意外关闭 stdout（EOF）"),
                Ok(Err(err)) => bail!("读取常驻 Python 子进程 stdout 失败：{err}"),
                Err(mpsc::RecvTimeoutError::Timeout) => {
                    bail!("等待常驻 Python 子进程 stdout 响应超时")
                }
                Err(mpsc::RecvTimeoutError::Disconnected) => {
                    bail!("常驻 Python 子进程 stdout 读线程已断开")
                }
            }
        }
    }
}

struct StderrRingDrain {
    buf: Arc<Mutex<VecDeque<u8>>>,
    done_rx: mpsc::Receiver<()>,
    handle: Option<thread::JoinHandle<()>>,
}

impl StderrRingDrain {
    fn spawn<R: Read + Send + 'static>(pipe: Option<R>) -> Self {
        let buf = Arc::new(Mutex::new(VecDeque::with_capacity(4096)));
        let shared = Arc::clone(&buf);
        let (done_tx, done_rx) = mpsc::sync_channel(1);
        let handle = thread::spawn(move || {
            if let Some(mut reader) = pipe {
                let mut chunk = [0u8; 8192];
                while let Ok(n) = reader.read(&mut chunk) {
                    if n == 0 {
                        break;
                    }
                    push_ring_bytes(&shared, &chunk[..n]);
                }
            }
            let _ = done_tx.send(());
        });
        Self {
            buf,
            done_rx,
            handle: Some(handle),
        }
    }

    fn tail_excerpt(&self, max_chars: usize) -> String {
        let bytes: Vec<u8> = match self.buf.lock() {
            Ok(guard) => guard.iter().copied().collect(),
            Err(poisoned) => poisoned.into_inner().iter().copied().collect(),
        };
        let trimmed = String::from_utf8_lossy(&bytes).trim().to_owned();
        if trimmed.is_empty() {
            return "（无日志输出）".to_owned();
        }
        let total = trimmed.chars().count();
        if total <= max_chars {
            return trimmed;
        }
        let tail: String = trimmed.chars().skip(total - max_chars).collect();
        format!("...{tail}")
    }
}

fn push_ring_bytes(shared: &Mutex<VecDeque<u8>>, bytes: &[u8]) {
    let mut guard = match shared.lock() {
        Ok(g) => g,
        Err(poisoned) => poisoned.into_inner(),
    };
    if bytes.len() >= STDERR_RING_CAP_BYTES {
        guard.clear();
        guard.extend(&bytes[bytes.len() - STDERR_RING_CAP_BYTES..]);
        return;
    }
    let overflow = (guard.len() + bytes.len()).saturating_sub(STDERR_RING_CAP_BYTES);
    if overflow > 0 {
        guard.drain(..overflow);
    }
    guard.extend(bytes);
}

fn join_thread_bounded(
    done_rx: &mpsc::Receiver<()>,
    handle: &mut Option<thread::JoinHandle<()>>,
    deadline: Instant,
) -> bool {
    if handle.is_none() {
        return true;
    }
    let wait = deadline.saturating_duration_since(Instant::now());
    if done_rx.recv_timeout(wait).is_ok() {
        if let Some(h) = handle.take() {
            let _ = h.join();
        }
        return true;
    }
    false
}

/// Live OS handle + Job Object + bounded I/O threads for a single `dd1_calc --daemon` worker.
pub(crate) struct DaemonProcess {
    pid: u32,
    worker_pid: Option<u32>,
    worker_escaped_job: bool,
    child: Option<Child>,
    job: KillJobHandle,
    stdin: StdinChannel,
    stdout: StdoutLineChannel,
    stderr: StderrRingDrain,
}

impl DaemonProcess {
    pub(crate) fn attach(mut child: Child, job: KillJobHandle) -> Result<Self> {
        let pid = child.id();
        let raw_stdin = child
            .stdin
            .take()
            .context("常驻 Python 子进程缺少 stdin 管道")?;
        let raw_stdout = child
            .stdout
            .take()
            .context("常驻 Python 子进程缺少 stdout 管道")?;
        let raw_stderr = child.stderr.take();
        Ok(Self {
            pid,
            worker_pid: None,
            worker_escaped_job: false,
            child: Some(child),
            job,
            stdin: StdinChannel::spawn(raw_stdin),
            stdout: StdoutLineChannel::spawn(raw_stdout),
            stderr: StderrRingDrain::spawn(raw_stderr),
        })
    }

    pub(crate) fn set_worker_pid(&mut self, pid: u32) {
        self.worker_pid = Some(pid);
        if !self.job.contains_pid(pid) {
            self.worker_escaped_job = true;
            tracing::warn!(
                launcher_pid = self.pid,
                worker_pid = pid,
                "检测到内层 Python 进程未在 Windows Job Object 名单中，终止时将启用精确 PID 兜底回收"
            );
        }
    }

    pub(crate) fn pid(&self) -> u32 {
        self.worker_pid.unwrap_or(self.pid)
    }

    pub(crate) fn tracked_pids(&self) -> Vec<u32> {
        match self.worker_pid {
            Some(wpid) if wpid != self.pid => vec![self.pid, wpid],
            _ => vec![self.pid],
        }
    }

    pub(crate) fn is_alive(&mut self) -> bool {
        self.child
            .as_mut()
            .is_some_and(|c| matches!(c.try_wait(), Ok(None)))
    }

    pub(crate) fn write_frame(&self, frame_line: Vec<u8>, timeout: Duration) -> Result<()> {
        self.stdin.write_bounded(frame_line, timeout)
    }

    pub(crate) fn read_frame(&self, deadline: Instant) -> Result<String> {
        self.stdout.recv_non_empty_line(deadline)
    }

    pub(crate) fn stderr_excerpt(&self, max_chars: usize) -> String {
        self.stderr.tail_excerpt(max_chars)
    }

    pub(crate) fn graceful_shutdown(&mut self, grace: Duration) {
        if self.child.is_none() {
            return;
        }
        let _ = self.stdin.write_bounded(
            b"{\"id\":\"shutdown\",\"op\":\"shutdown\"}\n".to_vec(),
            SHUTDOWN_WRITE_TIMEOUT,
        );
        self.stdin.close_sender();

        let deadline = Instant::now() + grace;
        while Instant::now() < deadline {
            if self
                .child
                .as_mut()
                .is_none_or(|c| matches!(c.try_wait(), Ok(Some(_))))
            {
                self.child = None;
                break;
            }
            thread::sleep(Duration::from_millis(10));
        }
        self.force_terminate();
    }

    pub(crate) fn force_terminate(&mut self) {
        self.stdin.close_sender();
        let killed_by_job = self.job.release();
        let had_child = if let Some(mut child) = self.child.take() {
            terminate_process_tree(&mut child, killed_by_job);
            true
        } else {
            false
        };
        let deadline = Instant::now() + THREAD_JOIN_GRACE;
        let probe = Instant::now() + PIPE_CLOSE_PROBE;
        let mut need_worker_kill = self.worker_escaped_job || !killed_by_job;
        if !need_worker_kill {
            let out_closed = join_thread_bounded(&self.stdout.done_rx, &mut self.stdout.handle, probe);
            let err_closed = join_thread_bounded(&self.stderr.done_rx, &mut self.stderr.handle, probe);
            if !out_closed || !err_closed {
                need_worker_kill = true;
            }
        }
        if need_worker_kill {
            if let Some(wpid) = self.worker_pid {
                if wpid != self.pid || !had_child || !killed_by_job {
                    taskkill_pid_tree(wpid);
                }
            }
        }
        let _ = join_thread_bounded(&self.stdin.done_rx, &mut self.stdin.handle, deadline);
        let _ = join_thread_bounded(&self.stdout.done_rx, &mut self.stdout.handle, deadline);
        let _ = join_thread_bounded(&self.stderr.done_rx, &mut self.stderr.handle, deadline);
    }
}

impl Drop for DaemonProcess {
    fn drop(&mut self) {
        self.force_terminate();
    }
}
