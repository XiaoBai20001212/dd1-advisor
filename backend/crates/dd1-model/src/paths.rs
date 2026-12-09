use std::collections::BTreeSet;
use std::env;
use std::fs;
use std::path::{Path, PathBuf};

/// Environment variable overrides for dynamic path discovery.
pub const ENV_GAME_DIR: &str = "DD1_ADVISOR_GAME_DIR";
pub const ENV_SAVE_DIR: &str = "DD1_ADVISOR_SAVE_DIR";
pub const ENV_DATA_DIR: &str = "DD1_ADVISOR_DATA_DIR";
pub const ENV_PORT: &str = "DD1_ADVISOR_PORT";

const DD1_STEAM_APP_ID: &str = "262060";

/// Result of dynamically discovering local Darkest Dungeon 1 game & save directories.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct DiscoveredPaths {
    pub game_dir: Option<PathBuf>,
    pub save_root_dir: Option<PathBuf>,
    pub profiles: Vec<ProfileSlot>,
}

/// A discovered save profile slot (e.g., `profile_0`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ProfileSlot {
    pub slot_name: String,
    pub path: PathBuf,
}

/// Resolve the local runtime `data/` directory (env override first, else `<default_root>/data`).
#[must_use]
pub fn resolve_data_dir(default_root: &Path) -> PathBuf {
    env::var_os(ENV_DATA_DIR)
        .filter(|v| !v.is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| default_root.join("data"))
}

/// Discover DD1 installation and Steam save profiles from environment variables and system paths.
#[must_use]
pub fn discover_steam_paths() -> DiscoveredPaths {
    discover_steam_paths_with_overrides(None, None)
}

/// Discover DD1 paths with explicit config overrides taking highest priority over env and probing.
#[must_use]
pub fn discover_steam_paths_with_overrides(
    config_game_dir: Option<&Path>,
    config_save_dir: Option<&Path>,
) -> DiscoveredPaths {
    let explicit_game = config_game_dir
        .filter(|p| is_valid_game_dir(p))
        .map(Path::to_path_buf)
        .or_else(|| env_path(ENV_GAME_DIR).filter(|p| is_valid_game_dir(p)));
    let explicit_save = config_save_dir
        .and_then(inspect_save_override)
        .or_else(|| env_path(ENV_SAVE_DIR).and_then(|p| inspect_save_override(&p)));

    let steam_roots = if explicit_game.is_some() && explicit_save.is_some() {
        Vec::new()
    } else {
        collect_steam_roots()
    };

    let game_dir = explicit_game.or_else(|| probe_game_dir(&steam_roots));
    let (save_root_dir, profiles) = explicit_save.unwrap_or_else(|| probe_save_paths(&steam_roots));
    DiscoveredPaths {
        game_dir,
        save_root_dir,
        profiles,
    }
}

/// Validate that a directory looks like a Darkest Dungeon 1 installation root.
#[must_use]
pub fn is_valid_game_dir(path: &Path) -> bool {
    path.is_dir() && path.join("shared").join("rules.json").is_file()
}

/// Validate that a directory looks like a DD1 profile save folder.
#[must_use]
pub fn is_valid_profile_dir(path: &Path) -> bool {
    path.is_dir() && path.join("persist.game.json").is_file()
}

fn probe_game_dir(steam_roots: &[PathBuf]) -> Option<PathBuf> {
    let mut libraries = BTreeSet::new();
    for root in steam_roots {
        libraries.insert(root.clone());
        for lib in parse_libraryfolders_vdf(&root.join("steamapps").join("libraryfolders.vdf")) {
            libraries.insert(lib);
        }
    }
    for lib in libraries {
        let candidate = lib.join("steamapps").join("common").join("DarkestDungeon");
        if is_valid_game_dir(&candidate) {
            return Some(candidate);
        }
    }

    collect_gog_game_candidates()
        .into_iter()
        .find(|p| is_valid_game_dir(p))
}

fn probe_save_paths(steam_roots: &[PathBuf]) -> (Option<PathBuf>, Vec<ProfileSlot>) {
    for root in steam_roots {
        let userdata = root.join("userdata");
        let Ok(entries) = fs::read_dir(&userdata) else {
            continue;
        };
        let mut user_dirs: Vec<PathBuf> = entries
            .flatten()
            .map(|e| e.path())
            .filter(|p| p.is_dir())
            .collect();
        user_dirs.sort();
        for user_dir in user_dirs {
            let remote = user_dir.join(DD1_STEAM_APP_ID).join("remote");
            let profiles = scan_profiles_in(&remote);
            if !profiles.is_empty() {
                return (Some(remote), profiles);
            }
        }
    }

    for fallback_dir in collect_documents_save_candidates() {
        let profiles = scan_profiles_in(&fallback_dir);
        if !profiles.is_empty() {
            return (Some(fallback_dir), profiles);
        }
    }
    (None, Vec::new())
}

fn inspect_save_override(path: &Path) -> Option<(Option<PathBuf>, Vec<ProfileSlot>)> {
    if is_valid_profile_dir(path) {
        let slot_name = path
            .file_name()
            .and_then(|n| n.to_str())
            .unwrap_or("profile_0")
            .to_string();
        let root = path.parent().map(Path::to_path_buf);
        return Some((
            root,
            vec![ProfileSlot {
                slot_name,
                path: path.to_path_buf(),
            }],
        ));
    }
    let profiles = scan_profiles_in(path);
    if !profiles.is_empty() {
        return Some((Some(path.to_path_buf()), profiles));
    }
    None
}

fn scan_profiles_in(remote_dir: &Path) -> Vec<ProfileSlot> {
    let Ok(entries) = fs::read_dir(remote_dir) else {
        return Vec::new();
    };
    let mut profiles: Vec<ProfileSlot> = entries
        .flatten()
        .filter_map(|entry| {
            let path = entry.path();
            let name = entry.file_name().to_str()?.to_string();
            if name.starts_with("profile_") && is_valid_profile_dir(&path) {
                Some(ProfileSlot {
                    slot_name: name,
                    path,
                })
            } else {
                None
            }
        })
        .collect();
    profiles.sort_by(|a, b| a.slot_name.cmp(&b.slot_name));
    profiles
}

fn env_path(key: &str) -> Option<PathBuf> {
    env::var_os(key)
        .filter(|v| !v.is_empty())
        .map(PathBuf::from)
}

fn collect_steam_roots() -> Vec<PathBuf> {
    let mut roots = Vec::new();
    let mut seen = BTreeSet::new();

    #[cfg(windows)]
    {
        for reg_root in query_windows_steam_registry_roots() {
            push_unique_dir(&mut roots, &mut seen, reg_root);
        }
        let rel_paths = [
            "Program Files (x86)\\Steam",
            "Program Files\\Steam",
            "Steam",
            "SteamLibrary",
            "Games\\Steam",
            "Software\\Steam",
        ];
        for drive in 'C'..='Z' {
            let drive_root = PathBuf::from(format!("{drive}:\\"));
            if !drive_root.exists() {
                continue;
            }
            for rel in rel_paths {
                push_unique_dir(&mut roots, &mut seen, drive_root.join(rel));
            }
        }
    }
    #[cfg(not(windows))]
    {
        if let Some(home) = env_path("HOME") {
            for rel in [
                ".local/share/Steam",
                ".steam/steam",
                "Library/Application Support/Steam",
            ] {
                push_unique_dir(&mut roots, &mut seen, home.join(rel));
            }
        }
    }
    roots
}

fn push_unique_dir(out: &mut Vec<PathBuf>, seen: &mut BTreeSet<String>, candidate: PathBuf) {
    if !candidate.is_dir() {
        return;
    }
    let key = normalize_dedup_key(&candidate);
    if seen.insert(key) {
        out.push(candidate);
    }
}

fn normalize_dedup_key(path: &Path) -> String {
    let raw = path.to_string_lossy();
    #[cfg(windows)]
    {
        raw.replace('/', "\\")
            .trim_end_matches('\\')
            .to_ascii_lowercase()
    }
    #[cfg(not(windows))]
    {
        raw.trim_end_matches('/').to_owned()
    }
}

#[cfg(windows)]
fn query_windows_steam_registry_roots() -> Vec<PathBuf> {
    use std::os::windows::process::CommandExt;
    use std::process::Command;

    const CREATE_NO_WINDOW: u32 = 0x0800_0000;
    const QUERIES: [(&str, &str); 3] = [
        (r"HKCU\Software\Valve\Steam", "SteamPath"),
        (r"HKLM\SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
        (r"HKLM\SOFTWARE\Valve\Steam", "InstallPath"),
    ];

    let mut found = Vec::new();
    for (key, value_name) in QUERIES {
        let Ok(output) = Command::new("reg")
            .args(["query", key, "/v", value_name])
            .creation_flags(CREATE_NO_WINDOW)
            .output()
        else {
            continue;
        };
        if !output.status.success() {
            continue;
        }
        let stdout = String::from_utf8_lossy(&output.stdout);
        if let Some(path) = parse_reg_query_output(&stdout, value_name) {
            found.push(path);
        }
    }
    found
}

/// Extract the string value from `reg query <key> /v <value_name>` stdout.
pub(crate) fn parse_reg_query_output(stdout: &str, value_name: &str) -> Option<PathBuf> {
    for line in stdout.lines() {
        let trimmed = line.trim();
        let Some(after_name) = strip_ascii_prefix_ci(trimmed, value_name) else {
            continue;
        };
        if !after_name.starts_with(char::is_whitespace) {
            continue;
        }
        let rest = after_name.trim_start();
        let after_type = strip_ascii_prefix_ci(rest, "REG_EXPAND_SZ")
            .or_else(|| strip_ascii_prefix_ci(rest, "REG_SZ"))?;
        let raw_val = after_type.trim();
        if !raw_val.is_empty() {
            return Some(PathBuf::from(raw_val.replace('/', "\\")));
        }
    }
    None
}

fn strip_ascii_prefix_ci<'a>(input: &'a str, prefix: &str) -> Option<&'a str> {
    let head = input.get(..prefix.len())?;
    head.eq_ignore_ascii_case(prefix)
        .then_some(&input[prefix.len()..])
}

fn collect_documents_save_candidates() -> Vec<PathBuf> {
    let mut candidates = Vec::new();
    #[cfg(windows)]
    {
        if let Some(profile) = env_path("USERPROFILE") {
            candidates.push(profile.join("Documents").join("Darkest"));
        }
    }
    #[cfg(not(windows))]
    {
        if let Some(home) = env_path("HOME") {
            candidates.push(home.join("Documents").join("Darkest"));
            candidates.push(
                home.join(".local")
                    .join("share")
                    .join("Red Hook Studios")
                    .join("Darkest"),
            );
        }
    }
    candidates
}

fn collect_gog_game_candidates() -> Vec<PathBuf> {
    let mut candidates = Vec::new();
    #[cfg(windows)]
    {
        let rel_paths = [
            "GOG Games\\Darkest Dungeon",
            "Games\\GOG\\Darkest Dungeon",
            "Program Files (x86)\\GOG Galaxy\\Games\\Darkest Dungeon",
        ];
        for drive in 'C'..='Z' {
            let drive_root = PathBuf::from(format!("{drive}:\\"));
            if !drive_root.exists() {
                continue;
            }
            for rel in rel_paths {
                candidates.push(drive_root.join(rel));
            }
        }
    }
    candidates
}

/// Extract library `"path"` entries from Steam's Valve KeyValues `libraryfolders.vdf`.
pub(crate) fn parse_libraryfolders_vdf(vdf_path: &Path) -> Vec<PathBuf> {
    let Ok(content) = fs::read_to_string(vdf_path) else {
        return Vec::new();
    };
    let mut paths = Vec::new();
    for line in content.lines() {
        let mut parts = line.split('"').filter(|s| !s.trim().is_empty());
        if let (Some(key), Some(val)) = (parts.next(), parts.next()) {
            if key.eq_ignore_ascii_case("path") {
                let unescaped = val.replace("\\\\", "\\");
                paths.push(PathBuf::from(unescaped));
            }
        }
    }
    paths
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_windows_reg_query_output_variants() {
        let hkcu = "\r\nHKEY_CURRENT_USER\\Software\\Valve\\Steam\r\n    SteamPath    REG_SZ    d:/software/steam\r\n";
        assert_eq!(
            parse_reg_query_output(hkcu, "SteamPath"),
            Some(PathBuf::from(r"d:\software\steam"))
        );

        let hklm = "\r\nHKEY_LOCAL_MACHINE\\SOFTWARE\\WOW6432Node\\Valve\\Steam\r\n    InstallPath    REG_SZ    C:\\Program Files (x86)\\Steam\r\n";
        assert_eq!(
            parse_reg_query_output(hklm, "InstallPath"),
            Some(PathBuf::from(r"C:\Program Files (x86)\Steam"))
        );

        let missing = "ERROR: The system was unable to find the specified registry key or value.";
        assert_eq!(parse_reg_query_output(missing, "SteamPath"), None);
    }
}
