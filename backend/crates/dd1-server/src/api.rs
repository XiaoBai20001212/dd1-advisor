use crate::api_types::{build_pending_status_response, build_plan_response, build_status_response};
pub use crate::api_types::{
    BriefApiResponse, PlanApiResponse, ReplanRequest, RescanApiResponse, SnapshotSummary,
    StatusResponse,
};
use crate::brief::render_brief;
use crate::display_labels::build_display_labels;
use crate::inspect::{render_inspect, InspectError, InspectResult};
use crate::simulate::{CommitPlanError, CommitPlanRequest, SimulateError, SimulateRequest};
use crate::state::{AppState, LiveState};
use axum::body::Bytes;
use axum::extract::{Path as AxumPath, State};
use axum::http::{header, HeaderMap, HeaderValue, Method, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use dd1_model::SCHEMA_VERSION;
use serde::Serialize;
use tower_http::cors::{Any, CorsLayer};
use tower_http::services::{ServeDir, ServeFile};

#[derive(Debug, Serialize)]
struct ApiErrorBody {
    error: String,
}

/// Build the full Axum router with REST API, dev CORS, and optional `web/dist` SPA static hosting.
pub fn build_router(state: AppState) -> Router {
    let web_dist = state.runtime().config().web_dist_dir.clone();
    let cors = CorsLayer::new()
        .allow_origin(Any)
        .allow_methods([Method::GET, Method::POST, Method::OPTIONS])
        .allow_headers(Any);

    let api_router = Router::new()
        .route("/status", get(get_status))
        .route("/labels", get(get_labels))
        .route("/plan", get(get_plan))
        .route("/plan/commit", post(post_plan_commit))
        .route("/plan/style-diff", get(get_plan_style_diff))
        .route("/simulate", post(post_simulate))
        .route("/replan", post(post_replan))
        .route("/rescan", post(post_rescan))
        .route("/history", get(get_history))
        .route("/brief", get(get_brief))
        .route("/inspect/{kind}", get(get_inspect_without_id))
        .route("/inspect/{kind}/{id}", get(get_inspect_with_id))
        .fallback(api_not_found);

    let base = Router::new().nest("/api", api_router);
    let router = if web_dist.join("index.html").is_file() {
        let spa = ServeDir::new(&web_dist).fallback(ServeFile::new(web_dist.join("index.html")));
        base.fallback_service(spa)
    } else {
        base.route("/", get(root_without_frontend))
    };

    router.layer(cors).with_state(state)
}

async fn get_status(State(state): State<AppState>) -> Json<StatusResponse> {
    let worker_mode = state.runtime().calc_worker_mode();
    match state.live_state_async().await {
        LiveState::Ready(bundle) => Json(build_status_response(&bundle, worker_mode)),
        LiveState::Initializing => Json(build_pending_status_response(&state, None)),
        LiveState::Failed(err) => Json(build_pending_status_response(&state, Some(err))),
    }
}

async fn get_labels(State(state): State<AppState>, headers: HeaderMap) -> Response {
    let bundle = match state.try_cached_bundle() {
        Ok(b) => b,
        Err(msg) => return json_error(StatusCode::SERVICE_UNAVAILABLE, msg),
    };
    let fp = bundle.gamedata.game_fingerprint.trim();
    let etag = (!fp.is_empty()).then(|| format!("\"v{SCHEMA_VERSION}-{fp}\""));
    if let (Some(tag), Some(inm)) = (
        etag.as_deref(),
        headers
            .get(header::IF_NONE_MATCH)
            .and_then(|v| v.to_str().ok()),
    ) {
        if if_none_match_matches(inm, tag) {
            let mut resp = StatusCode::NOT_MODIFIED.into_response();
            apply_label_cache_headers(resp.headers_mut(), etag.as_deref());
            return resp;
        }
    }
    let labels = build_display_labels(&bundle.gamedata);
    let mut resp = Json(labels).into_response();
    apply_label_cache_headers(resp.headers_mut(), etag.as_deref());
    resp
}

fn if_none_match_matches(header_value: &str, current_etag: &str) -> bool {
    let current_opaque = strip_weak_etag_prefix(current_etag.trim());
    header_value.split(',').any(|raw| {
        let token = raw.trim();
        !token.is_empty() && (token == "*" || strip_weak_etag_prefix(token) == current_opaque)
    })
}

fn strip_weak_etag_prefix(tag: &str) -> &str {
    tag.strip_prefix("W/").unwrap_or(tag)
}

fn apply_label_cache_headers(headers: &mut HeaderMap, etag: Option<&str>) {
    headers.insert(
        header::CACHE_CONTROL,
        HeaderValue::from_static("public, no-cache"),
    );
    if let Some(tag) = etag {
        if let Ok(val) = HeaderValue::from_str(tag) {
            headers.insert(header::ETAG, val);
        }
    }
}

async fn get_plan(State(state): State<AppState>) -> Response {
    match state.try_snapshot_bundle_async().await {
        Ok(bundle) => Json(build_plan_response(&bundle)).into_response(),
        Err(msg) => json_error(StatusCode::SERVICE_UNAVAILABLE, msg),
    }
}

async fn post_simulate(State(state): State<AppState>, body: Bytes) -> Response {
    let req = if body.iter().all(u8::is_ascii_whitespace) {
        SimulateRequest::default()
    } else {
        match serde_json::from_slice::<SimulateRequest>(&body) {
            Ok(parsed) => parsed,
            Err(err) => {
                return json_error(
                    StatusCode::BAD_REQUEST,
                    format!("试算请求体 JSON 格式错误：{err}"),
                );
            }
        }
    };
    match state.simulate(req).await {
        Ok(resp) => Json(resp).into_response(),
        Err(err) => simulate_error_response(err),
    }
}

async fn post_plan_commit(State(state): State<AppState>, body: Bytes) -> Response {
    let req = match serde_json::from_slice::<CommitPlanRequest>(&body) {
        Ok(parsed) => parsed,
        Err(err) => {
            return json_error(
                StatusCode::BAD_REQUEST,
                format!("锁定方案请求体 JSON 格式错误：{err}"),
            );
        }
    };
    match state.commit_plan(req).await {
        Ok(bundle) => Json(build_plan_response(&bundle)).into_response(),
        Err(CommitPlanError::Conflict(msg)) => json_error(StatusCode::CONFLICT, msg),
        Err(CommitPlanError::InvalidConstraints(msg)) => json_error(StatusCode::BAD_REQUEST, msg),
        Err(CommitPlanError::NotReady(msg)) => json_error(StatusCode::SERVICE_UNAVAILABLE, msg),
        Err(CommitPlanError::Internal(err)) => json_error(
            StatusCode::INTERNAL_SERVER_ERROR,
            format!("锁定试算方案失败：{err:#}"),
        ),
    }
}

async fn get_plan_style_diff(State(state): State<AppState>) -> Response {
    match state.style_diff().await {
        Ok(resp) => Json(resp).into_response(),
        Err(err) => simulate_error_response(err),
    }
}

fn simulate_error_response(err: SimulateError) -> Response {
    match err {
        SimulateError::InvalidConstraints(msg) => json_error(StatusCode::BAD_REQUEST, msg),
        SimulateError::Superseded => json_error(StatusCode::CONFLICT, err.to_string()),
        SimulateError::NotReady(msg) => json_error(StatusCode::SERVICE_UNAVAILABLE, msg),
        SimulateError::Internal(e) => json_error(
            StatusCode::INTERNAL_SERVER_ERROR,
            format!("试算执行失败：{e:#}"),
        ),
    }
}

async fn post_replan(State(state): State<AppState>, body: Bytes) -> Response {
    let req = if body.iter().all(u8::is_ascii_whitespace) {
        ReplanRequest::default()
    } else {
        match serde_json::from_slice::<ReplanRequest>(&body) {
            Ok(parsed) => parsed,
            Err(err) => {
                return json_error(
                    StatusCode::BAD_REQUEST,
                    format!("请求体 JSON 格式错误：{err}"),
                );
            }
        }
    };

    match state.replan(req.risk_mode).await {
        Ok(bundle) => Json(build_plan_response(&bundle)).into_response(),
        Err(err) => json_error(
            StatusCode::INTERNAL_SERVER_ERROR,
            format!("重新规划失败：{err:#}"),
        ),
    }
}

async fn post_rescan(State(state): State<AppState>) -> Response {
    match state.rescan().await {
        Ok(bundle) => {
            let status = build_status_response(&bundle, state.runtime().calc_worker_mode());
            let resp = RescanApiResponse {
                schema_version: SCHEMA_VERSION,
                game_fingerprint: bundle.gamedata.game_fingerprint.clone(),
                extracted_at: bundle.gamedata.extracted_at.clone(),
                installed_dlcs: bundle
                    .gamedata
                    .installed_dlcs
                    .iter()
                    .map(|d| d.id.clone())
                    .collect(),
                heroes_count: bundle.gamedata.heroes.len(),
                monsters_count: bundle.gamedata.monsters.len(),
                trinkets_count: bundle.gamedata.trinkets.len(),
                curios_count: bundle.gamedata.curios.len(),
                status,
            };
            Json(resp).into_response()
        }
        Err(err) => json_error(
            StatusCode::INTERNAL_SERVER_ERROR,
            format!("重新扫描游戏真值库失败：{err:#}"),
        ),
    }
}

async fn get_history(State(state): State<AppState>) -> Response {
    match state.try_snapshot_bundle_async().await {
        Ok(bundle) => Json(bundle.history.clone()).into_response(),
        Err(msg) => json_error(StatusCode::SERVICE_UNAVAILABLE, msg),
    }
}

async fn get_brief(State(state): State<AppState>) -> Response {
    match state.try_snapshot_bundle_async().await {
        Ok(bundle) => {
            let markdown = render_brief(&bundle);
            let char_count = markdown.chars().count();
            Json(BriefApiResponse {
                schema_version: SCHEMA_VERSION,
                week: bundle.snapshot.week,
                plan_id: bundle.plan_state.plan.plan_id.clone(),
                char_count,
                markdown,
            })
            .into_response()
        }
        Err(msg) => json_error(StatusCode::SERVICE_UNAVAILABLE, msg),
    }
}

async fn get_inspect_without_id(
    State(state): State<AppState>,
    AxumPath(kind): AxumPath<String>,
) -> Response {
    handle_inspect(&state, &kind, None).await
}

async fn get_inspect_with_id(
    State(state): State<AppState>,
    AxumPath((kind, id)): AxumPath<(String, String)>,
) -> Response {
    handle_inspect(&state, &kind, Some(&id)).await
}

async fn handle_inspect(state: &AppState, kind: &str, id: Option<&str>) -> Response {
    let bundle = match state.try_snapshot_bundle_async().await {
        Ok(b) => b,
        Err(msg) => return json_error(StatusCode::SERVICE_UNAVAILABLE, msg),
    };
    match render_inspect(&bundle, kind, id) {
        Ok(res) => Json::<InspectResult>(res).into_response(),
        Err(InspectError::UnsupportedKind(msg) | InspectError::MissingId(msg)) => {
            json_error(StatusCode::BAD_REQUEST, msg)
        }
        Err(InspectError::NotFound(msg)) => json_error(StatusCode::NOT_FOUND, msg),
    }
}

async fn api_not_found() -> Response {
    json_error(StatusCode::NOT_FOUND, "API 路由不存在".to_owned())
}

async fn root_without_frontend() -> Json<serde_json::Value> {
    Json(serde_json::json!({
        "service": "dd1-server",
        "schema_version": SCHEMA_VERSION,
        "message": "dd1-advisor 本地 API 正在运行；前端静态构建目录 web/dist 尚未生成。",
        "endpoints": [
            "GET /api/status",
            "GET /api/labels",
            "GET /api/plan",
            "POST /api/plan/commit",
            "GET /api/plan/style-diff",
            "POST /api/simulate",
            "POST /api/replan",
            "POST /api/rescan",
            "GET /api/history",
            "GET /api/brief",
            "GET /api/inspect/:kind",
            "GET /api/inspect/:kind/:id"
        ]
    }))
}

fn json_error(status: StatusCode, error: String) -> Response {
    (status, Json(ApiErrorBody { error })).into_response()
}
