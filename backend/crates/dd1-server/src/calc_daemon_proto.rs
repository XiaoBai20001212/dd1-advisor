//! JSON-Lines protocol framing and reply parsing for `python -m dd1_calc --daemon`.

use crate::calc_daemon_io::DaemonProcess;
use anyhow::{bail, Context, Result};
use dd1_model::{CalcRequest, CalcResponse, SCHEMA_VERSION};
use serde::{Deserialize, Serialize};
use std::time::{Duration, Instant};

#[derive(Debug, Serialize)]
struct DaemonCalcFrame<'a> {
    id: &'a str,
    op: &'static str,
    request: &'a CalcRequest,
}

#[derive(Debug, Deserialize)]
struct DaemonReadyReply {
    #[serde(rename = "type")]
    msg_type: String,
    schema_version: u32,
    #[serde(default)]
    pid: Option<u32>,
    #[serde(default)]
    load_ms: Option<u64>,
}

#[derive(Debug, Deserialize)]
struct DaemonCalcReply {
    id: String,
    ok: bool,
    #[serde(default)]
    error_kind: Option<String>,
    #[serde(default)]
    error: Option<String>,
    #[serde(default)]
    response: Option<serde_json::Value>,
}

/// Result of one healthy daemon frame exchange (distinguishes conflict vs internal faults).
pub(crate) enum ExchangeOutcome {
    Ok(Box<CalcResponse>),
    BusinessConflict(String),
    InternalError(String),
}

pub(crate) fn encode_calc_frame(req_id: &str, request: &CalcRequest) -> Result<Vec<u8>> {
    let mut bytes = serde_json::to_vec(&DaemonCalcFrame {
        id: req_id,
        op: "calc",
        request,
    })
    .context("序列化 daemon calc 请求失败")?;
    bytes.push(b'\n');
    Ok(bytes)
}

pub(crate) fn wait_ready_handshake(
    proc: &DaemonProcess,
    startup_timeout: Duration,
) -> Result<Option<u32>> {
    let line = proc
        .read_frame(Instant::now() + startup_timeout)
        .with_context(|| format!("等待 ready 握手失败。stderr：{}", proc.stderr_excerpt(400)))?;
    let ready: DaemonReadyReply = serde_json::from_str(&line)
        .with_context(|| format!("解析 ready 帧失败。stderr：{}", proc.stderr_excerpt(400)))?;
    if ready.msg_type != "ready" || ready.schema_version != SCHEMA_VERSION {
        bail!(
            "常驻 Python 握手异常（type={}, schema_version={}，期望 {SCHEMA_VERSION}）",
            ready.msg_type,
            ready.schema_version
        );
    }
    tracing::info!(
        pid = ready.pid.unwrap_or_else(|| proc.pid()),
        load_ms = ready.load_ms.unwrap_or(0),
        "常驻 Python 计算引擎已懒启动就绪"
    );
    Ok(ready.pid)
}

pub(crate) fn exchange_calc_frame(
    proc: &DaemonProcess,
    expected_id: &str,
    frame_bytes: Vec<u8>,
    write_timeout: Duration,
    request_timeout: Duration,
) -> Result<ExchangeOutcome> {
    let deadline = Instant::now() + request_timeout;
    let write_budget = write_timeout.min(deadline.saturating_duration_since(Instant::now()));
    proc.write_frame(frame_bytes, write_budget)
        .with_context(|| {
            format!(
                "发送 {expected_id} 失败。stderr：{}",
                proc.stderr_excerpt(400)
            )
        })?;
    let raw_line = proc.read_frame(deadline).with_context(|| {
        format!(
            "等待 {expected_id} 响应失败（超时>{}ms）。stderr：{}",
            request_timeout.as_millis(),
            proc.stderr_excerpt(400)
        )
    })?;
    parse_calc_reply(expected_id, &raw_line, proc)
}

fn parse_calc_reply(
    expected_id: &str,
    raw_line: &str,
    proc: &DaemonProcess,
) -> Result<ExchangeOutcome> {
    let reply: DaemonCalcReply = serde_json::from_str(raw_line).with_context(|| {
        format!(
            "解析 {expected_id} 响应失败。stderr：{}",
            proc.stderr_excerpt(400)
        )
    })?;
    if reply.id != expected_id {
        bail!(
            "常驻 Python 协议 id 失步：期望 {expected_id}，实际 {}",
            reply.id
        );
    }
    if !reply.ok {
        let msg = reply
            .error
            .filter(|s| !s.trim().is_empty())
            .unwrap_or_else(|| "未知计算错误".to_owned());
        return Ok(classify_daemon_error(reply.error_kind.as_deref(), msg));
    }
    let raw_resp = reply.response.context("ok=true 但缺少 response 字段")?;
    let response: CalcResponse =
        serde_json::from_value(raw_resp).context("反序列化 CalcResponse 失败")?;
    if response.schema_version != SCHEMA_VERSION {
        bail!(
            "计算引擎契约版本不匹配：期望 schema_version={SCHEMA_VERSION}，实际={}",
            response.schema_version
        );
    }
    Ok(ExchangeOutcome::Ok(Box::new(response)))
}

fn classify_daemon_error(error_kind: Option<&str>, msg: String) -> ExchangeOutcome {
    match error_kind.map(str::trim).filter(|s| !s.is_empty()) {
        Some(kind) if kind.eq_ignore_ascii_case("conflict") => {
            ExchangeOutcome::BusinessConflict(msg)
        }
        Some(_) => ExchangeOutcome::InternalError(msg),
        None => {
            if looks_like_internal_exception(&msg) {
                ExchangeOutcome::InternalError(msg)
            } else {
                ExchangeOutcome::BusinessConflict(msg)
            }
        }
    }
}

fn looks_like_internal_exception(msg: &str) -> bool {
    const MARKERS: [&str; 13] = [
        "MODEL_INVALID",
        "求解未收敛",
        "Traceback",
        "KeyError",
        "ZeroDivisionError",
        "IndexError",
        "AttributeError",
        "TypeError",
        "NameError",
        "ImportError",
        "FileNotFoundError",
        "OSError",
        "RuntimeError",
    ];
    MARKERS.iter().any(|m| msg.contains(m))
}
