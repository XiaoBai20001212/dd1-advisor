use anyhow::{bail, Context, Result};
use chrono::Local;
use dd1_model::{
    atomic_write_json, discover_steam_paths_with_overrides, is_valid_profile_dir, read_json_file,
    resolve_data_dir, with_file_lock, AppConfig, ProfileSlot, RiskMode, DEFAULT_SERVER_PORT,
    ENV_DATA_DIR, ENV_GAME_DIR, ENV_PORT, ENV_SAVE_DIR,
};
use std::env;
use std::fs;
use std::path::{Path, PathBuf};

/// Optional environment overrides for locating the Python calc project, frontend dist, and slot.
pub const ENV_CALC_DIR: &str = "DD1_ADVISOR_CALC_DIR";
pub const ENV_WEB_DIR: &str = "DD1_ADVISOR_WEB_DIR";
pub const ENV_PROFILE_SLOT: &str = "DD1_ADVISOR_PROFILE_SLOT";

/// Explicit CLI/caller overrides applied above env vars and `data/config.json`.
#[derive(Debug, Clone, Default)]
pub struct RuntimeOverrides {
    pub game_dir: Option<PathBuf>,
    pub save_dir: Option<PathBuf>,
    pub data_dir: Option<PathBuf>,
    pub calc_dir: Option<PathBuf>,
    pub web_dir: Option<PathBuf>,
    pub profile_slot: Option<String>,
    pub port: Option<u16>,
    pub risk_preference: Option<RiskMode>,
}

/// Fully resolved local runtime configuration shared by `dd1-server` and `dd1-cli`.
#[derive(Debug, Clone)]
pub struct ResolvedConfig {
    pub project_root: PathBuf,
    pub data_dir: PathBuf,
    pub calc_dir: PathBuf,
    pub web_dist_dir: PathBuf,
    pub game_dir: Option<PathBuf>,
    pub save_dir: Option<PathBuf>,
    pub profile_slot: Option<String>,
    pub profile_key: String,
    pub available_profiles: Vec<ProfileSlot>,
    pub port: u16,
    pub risk_preference: RiskMode,
    pub file_config: AppConfig,
}

impl ResolvedConfig {
    /// Resolve runtime directories and preferences with strict priority:
    /// CLI overrides > environment variables > `data/config.json` > dynamic probing.
    pub fn resolve(overrides: &RuntimeOverrides) -> Result<Self> {
        let project_root = absolutize_path(resolve_project_root());
        let data_dir =
            absolutize_path(resolve_effective_data_dir(&project_root, overrides.data_dir.as_deref()));
        let file_config = load_app_config(&data_dir)?;

        let game_override = overrides
            .game_dir
            .clone()
            .or_else(|| env_path(ENV_GAME_DIR))
            .or_else(|| file_config.game_dir.clone());
        let save_override = overrides
            .save_dir
            .clone()
            .or_else(|| env_path(ENV_SAVE_DIR))
            .or_else(|| file_config.save_dir.clone());

        let discovered =
            discover_steam_paths_with_overrides(game_override.as_deref(), save_override.as_deref());

        let explicit_slot = overrides
            .profile_slot
            .as_deref()
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .map(str::to_owned)
            .or_else(|| env_string(ENV_PROFILE_SLOT));
        let direct_profile_override = overrides.save_dir.as_deref().is_some_and(is_valid_profile_dir);
        let preferred_slot = if explicit_slot.is_some() {
            explicit_slot.as_deref()
        } else if direct_profile_override {
            None
        } else {
            file_config.profile_slot.as_deref()
        };

        let active_profile = select_active_profile(&discovered.profiles, preferred_slot)?;
        let save_dir = active_profile.as_ref().map(|p| p.path.clone());
        let profile_slot = active_profile.map(|p| p.slot_name);
        let profile_key = compute_profile_key(profile_slot.as_deref(), save_dir.as_deref());

        let port = overrides.port.or_else(env_port).unwrap_or(if file_config.port == 0 {
            DEFAULT_SERVER_PORT
        } else {
            file_config.port
        });
        let risk_preference = overrides.risk_preference.unwrap_or(file_config.risk_preference);

        let calc_dir = absolutize_path(
            overrides
                .calc_dir
                .clone()
                .or_else(|| env_path(ENV_CALC_DIR))
                .unwrap_or_else(|| project_root.join("calc")),
        );
        let web_dist_dir = absolutize_path(
            overrides
                .web_dir
                .clone()
                .or_else(|| env_path(ENV_WEB_DIR))
                .unwrap_or_else(|| project_root.join("web").join("dist")),
        );

        Ok(Self {
            project_root,
            data_dir,
            calc_dir,
            web_dist_dir,
            game_dir: discovered.game_dir,
            save_dir,
            profile_slot,
            profile_key,
            available_profiles: discovered.profiles,
            port,
            risk_preference,
            file_config,
        })
    }

    #[must_use]
    pub fn config_path(&self) -> PathBuf {
        self.data_dir.join("config.json")
    }

    #[must_use]
    pub fn gamedata_path(&self) -> PathBuf {
        self.data_dir.join("gamedata.json")
    }

    /// Lossless slim game database consumed by `dd1_calc` (`data/gamedata_calc.json`).
    #[must_use]
    pub fn gamedata_calc_path(&self) -> PathBuf {
        self.data_dir.join("gamedata_calc.json")
    }

    /// Profile-isolated persistence directory: `data/profiles/<profile_key>`.
    #[must_use]
    pub fn profile_data_dir(&self) -> PathBuf {
        self.data_dir.join("profiles").join(&self.profile_key)
    }

    /// Profile-isolated locked weekly plan state: `data/profiles/<profile_key>/plan_state.json`.
    #[must_use]
    pub fn plan_state_path(&self) -> PathBuf {
        self.profile_data_dir().join("plan_state.json")
    }

    /// Profile-isolated weekly history directory: `data/profiles/<profile_key>/history`.
    #[must_use]
    pub fn history_dir(&self) -> PathBuf {
        self.profile_data_dir().join("history")
    }

    /// Legacy single-slot history directory (`data/history`) used only for safe migration checks.
    #[must_use]
    pub fn legacy_history_dir(&self) -> PathBuf {
        self.data_dir.join("history")
    }

    /// Require a valid discovered/configured game installation directory.
    pub fn require_game_dir(&self) -> Result<&Path> {
        self.game_dir.as_deref().ok_or_else(|| {
            anyhow::anyhow!(
                "未能定位《暗黑地牢 1》游戏安装目录。请通过 --game-dir、环境变量 {ENV_GAME_DIR} 或 data/config.json 指定。"
            )
        })
    }

    /// Require a valid discovered/configured profile save directory.
    pub fn require_save_dir(&self) -> Result<&Path> {
        self.save_dir.as_deref().ok_or_else(|| {
            anyhow::anyhow!(
                "未能定位《暗黑地牢 1》存档目录（如 profile_0）。请通过 --save-dir、环境变量 {ENV_SAVE_DIR} 或 data/config.json 指定。"
            )
        })
    }
}

/// Derive a collision-resistant, filesystem-safe profile isolation key from slot name + canonical save path.
#[must_use]
pub fn compute_profile_key(slot_name: Option<&str>, save_dir: Option<&Path>) -> String {
    let raw_slot = slot_name.unwrap_or("default").trim();
    let sanitized: String = raw_slot
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || c == '_' || c == '-' {
                c
            } else {
                '_'
            }
        })
        .collect();
    let slot_part = if sanitized.is_empty() {
        "default"
    } else {
        sanitized.as_str()
    };

    let Some(path) = save_dir else {
        return slot_part.to_owned();
    };
    let normalized = normalize_path_for_key(path);
    let hash = fnv1a_folded_32(normalized.as_bytes());
    format!("{slot_part}_{hash:08x}")
}

/// Load `data/config.json` if it exists, otherwise return defaults.
pub fn load_app_config(data_dir: &Path) -> Result<AppConfig> {
    let path = data_dir.join("config.json");
    if !path.is_file() {
        return Ok(AppConfig::default());
    }
    read_json_file(&path).with_context(|| format!("读取配置文件失败：{}", path.display()))
}

/// Atomically persist `data/config.json` under a cross-process file lock.
pub fn save_app_config(data_dir: &Path, config: &AppConfig) -> Result<()> {
    let lock_path = data_dir.join(".config.lock");
    let path = data_dir.join("config.json");
    with_file_lock(&lock_path, || -> Result<()> {
        atomic_write_json(&path, config)
            .with_context(|| format!("保存配置文件失败：{}", path.display()))
    })
}

/// Atomically read-modify-write `data/config.json` under a single cross-process lock.
pub fn update_app_config(
    data_dir: &Path,
    mutate: impl FnOnce(&mut AppConfig) -> bool,
) -> Result<()> {
    let lock_path = data_dir.join(".config.lock");
    let path = data_dir.join("config.json");
    with_file_lock(&lock_path, || -> Result<()> {
        let mut cfg = if path.is_file() {
            read_json_file::<AppConfig>(&path).unwrap_or_default()
        } else {
            AppConfig::default()
        };
        if mutate(&mut cfg) {
            atomic_write_json(&path, &cfg)
                .with_context(|| format!("更新配置文件失败：{}", path.display()))?;
        }
        Ok(())
    })
}

/// Format current local wall-clock timestamp in RFC 3339 (e.g. `2026-12-07T17:30:00+08:00`).
#[must_use]
pub fn now_rfc3339() -> String {
    Local::now().to_rfc3339_opts(chrono::SecondsFormat::Secs, false)
}

/// Parse risk mode string (`steady` | `balanced` | `bold`).
pub fn parse_risk_mode(raw: &str) -> Result<RiskMode> {
    match raw.trim().to_ascii_lowercase().as_str() {
        "steady" => Ok(RiskMode::Steady),
        "balanced" => Ok(RiskMode::Balanced),
        "bold" => Ok(RiskMode::Bold),
        other => bail!("不支持的风险偏好 `{other}`，可选值：steady | balanced | bold"),
    }
}

/// Return Chinese display label for a `RiskMode`.
#[must_use]
pub const fn risk_mode_zh(mode: RiskMode) -> &'static str {
    match mode {
        RiskMode::Steady => "保守",
        RiskMode::Balanced => "标准",
        RiskMode::Bold => "激进",
    }
}

fn absolutize_path(path: PathBuf) -> PathBuf {
    if path.is_absolute() {
        return path;
    }
    std::path::absolute(&path).unwrap_or(path)
}

fn resolve_effective_data_dir(project_root: &Path, cli_override: Option<&Path>) -> PathBuf {
    cli_override
        .map(Path::to_path_buf)
        .or_else(|| env_path(ENV_DATA_DIR))
        .unwrap_or_else(|| resolve_data_dir(project_root))
}

fn select_active_profile(
    profiles: &[ProfileSlot],
    preferred_slot: Option<&str>,
) -> Result<Option<ProfileSlot>> {
    if let Some(slot) = preferred_slot.map(str::trim).filter(|s| !s.is_empty()) {
        if let Some(found) = profiles.iter().find(|p| p.slot_name == slot) {
            return Ok(Some(found.clone()));
        }
        let available = if profiles.is_empty() {
            "无（未发现任何有效存档槽位）".to_owned()
        } else {
            profiles
                .iter()
                .map(|p| p.slot_name.as_str())
                .collect::<Vec<_>>()
                .join("、")
        };
        bail!(
            "指定的存档槽位 `{slot}` 不存在（当前可用槽位：{available}）。为防止串档已中止，请检查 --profile-slot、环境变量 {ENV_PROFILE_SLOT} 或 data/config.json 配置。"
        );
    }
    Ok(profiles.first().cloned())
}

fn normalize_path_for_key(path: &Path) -> String {
    let canonical = fs::canonicalize(path).unwrap_or_else(|_| path.to_path_buf());
    let raw = canonical.to_string_lossy();
    let stripped = raw.strip_prefix(r"\\?\").unwrap_or(&raw);
    let unified = stripped.replace('\\', "/");
    let trimmed = unified.trim_end_matches('/');
    #[cfg(windows)]
    {
        trimmed.to_ascii_lowercase()
    }
    #[cfg(not(windows))]
    {
        trimmed.to_owned()
    }
}

fn fnv1a_folded_32(bytes: &[u8]) -> u32 {
    let mut hash: u64 = 0xcbf2_9ce4_8422_2325;
    for &b in bytes {
        hash ^= u64::from(b);
        hash = hash.wrapping_mul(0x0000_0100_0000_01b3);
    }
    ((hash >> 32) as u32) ^ (hash as u32)
}

fn resolve_project_root() -> PathBuf {
    if let Ok(cwd) = env::current_dir() {
        if let Some(root) = walk_up_for_project_root(&cwd) {
            return root;
        }
    }
    if let Ok(exe) = env::current_exe() {
        if let Some(parent) = exe.parent() {
            if let Some(root) = walk_up_for_project_root(parent) {
                return root;
            }
        }
    }
    env::current_dir().unwrap_or_else(|_| PathBuf::from("."))
}

fn walk_up_for_project_root(start: &Path) -> Option<PathBuf> {
    for dir in start.ancestors() {
        if dir.join("calc").join("pyproject.toml").is_file()
            || (dir.join("backend").join("Cargo.toml").is_file()
                && dir.join("docs").join("CONTRACT.md").is_file())
        {
            return Some(dir.to_path_buf());
        }
    }
    None
}

fn env_path(key: &str) -> Option<PathBuf> {
    env::var_os(key)
        .filter(|v| !v.is_empty())
        .map(PathBuf::from)
}

fn env_string(key: &str) -> Option<String> {
    env::var(key)
        .ok()
        .map(|v| v.trim().to_owned())
        .filter(|v| !v.is_empty())
}

fn env_port() -> Option<u16> {
    env::var(ENV_PORT)
        .ok()
        .and_then(|v| v.trim().parse::<u16>().ok())
        .filter(|&p| p > 0)
}
