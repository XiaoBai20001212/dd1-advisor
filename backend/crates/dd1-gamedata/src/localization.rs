use crate::error::GamedataError;
use crate::loader::discover_content_roots;
use crate::localization_xml::parse_schinese_xml;
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};

pub use crate::localization_xml::clean_localization_text;
pub(crate) use crate::localization_xml::is_pc_campaign_string_table_xml;

/// Ignored PVP DLC directory that must never enter single-player campaign data.
pub const IGNORED_ARENA_DLC_DIR: &str = "1117860_arena_mp";

/// Zero-copy borrowed view over a localization map (`&BTreeMap<String, Vec<String>>`).
#[derive(Debug, Clone, Copy)]
pub struct LocalizationRef<'a> {
    entries: &'a BTreeMap<String, Vec<String>>,
}

impl<'a> LocalizationRef<'a> {
    /// Wrap an existing localization map without cloning.
    #[must_use]
    pub const fn new(entries: &'a BTreeMap<String, Vec<String>>) -> Self {
        Self { entries }
    }

    #[must_use]
    pub fn as_map(&self) -> &'a BTreeMap<String, Vec<String>> {
        self.entries
    }

    #[must_use]
    pub fn len(&self) -> usize {
        self.entries.len()
    }

    #[must_use]
    pub fn is_empty(&self) -> bool {
        self.entries.is_empty()
    }

    #[must_use]
    pub fn first(&self, key: &str) -> Option<&'a str> {
        self.entries
            .get(key)
            .and_then(|list| list.first())
            .map(String::as_str)
    }

    #[must_use]
    pub fn all(&self, key: &str) -> Option<&'a [String]> {
        self.entries.get(key).map(Vec::as_slice)
    }

    #[must_use]
    pub fn hero_name(&self, id: &str) -> Option<&'a str> {
        self.first(&format!("hero_class_name_{id}"))
    }

    #[must_use]
    pub fn combat_skill_name(&self, hero_id: &str, skill_id: &str) -> Option<&'a str> {
        self.first(&format!("combat_skill_name_{hero_id}_{skill_id}"))
    }

    #[must_use]
    pub fn camping_skill_name(&self, skill_id: &str) -> Option<&'a str> {
        self.first(&format!("camping_skill_name_{skill_id}"))
    }

    /// Note: official key has NO underscore between `trinket` and `<id>`.
    #[must_use]
    pub fn trinket_name(&self, id: &str) -> Option<&'a str> {
        self.first(&format!("str_inventory_title_trinket{id}"))
    }

    #[must_use]
    pub fn quirk_name(&self, id: &str) -> Option<&'a str> {
        self.first(&format!("str_quirk_name_{id}"))
    }

    #[must_use]
    pub fn quirk_desc(&self, id: &str) -> Option<&'a str> {
        self.first(&format!("str_quirk_description_{id}"))
    }

    #[must_use]
    pub fn affliction_name(&self, id: &str) -> Option<&'a str> {
        self.first(&format!("str_affliction_name_{id}"))
    }

    #[must_use]
    pub fn virtue_name(&self, id: &str) -> Option<&'a str> {
        self.first(&format!("str_virtue_name_{id}"))
    }

    #[must_use]
    pub fn monster_name(&self, variant_id: &str) -> Option<&'a str> {
        self.first(&format!("str_monstername_{variant_id}"))
    }

    #[must_use]
    pub fn dungeon_name(&self, id: &str) -> Option<&'a str> {
        self.first(&format!("dungeon_name_{id}"))
    }

    #[must_use]
    pub fn building_name(&self, id: &str) -> Option<&'a str> {
        self.first(&format!("town_name_{id}"))
    }

    #[must_use]
    pub fn curio_name(&self, id: &str) -> Option<&'a str> {
        self.first(&format!("str_curio_title_{id}"))
    }

    /// Look up town event title, with Chinese fallback for single-player bridge events whose
    /// source table (`arena_base.string_table.xml`) is excluded to prevent PVP string pollution.
    #[must_use]
    pub fn town_event_name(&self, id: &str) -> Option<&'a str> {
        self.first(&format!("town_event_title_{id}"))
            .or_else(|| town_event_fallback_zh(id))
    }

    #[must_use]
    pub fn supply_name(&self, id: &str) -> Option<&'a str> {
        if id.is_empty() || id == "provision" {
            self.first("str_inventory_title_provision")
        } else {
            self.first(&format!("str_inventory_title_supply{id}"))
        }
    }
}

/// Fallback Chinese titles for single-player bridge events whose source XML
/// (`arena_base.string_table.xml`) is excluded to prevent PVP string pollution.
#[must_use]
pub fn town_event_fallback_zh(id: &str) -> Option<&'static str> {
    match id {
        "arena_first" => Some("马戏团开张"),
        "arena_win" => Some("嗜血观众"),
        _ => None,
    }
}

/// Parsed Simplified Chinese (`schinese`) localization lookup table.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct LocalizationTable {
    entries: BTreeMap<String, Vec<String>>,
}

macro_rules! delegate_loc_methods {
    ($(fn $name:ident(&self $(, $arg:ident : $ty:ty)*) -> $ret:ty;)*) => {
        $(
            #[must_use]
            pub fn $name(&self $(, $arg: $ty)*) -> $ret {
                self.as_ref().$name($($arg),*)
            }
        )*
    };
}

impl LocalizationTable {
    /// Wrap an already-extracted `BTreeMap<String, Vec<String>>` (e.g., from `GameData`).
    #[must_use]
    pub fn from_map(entries: BTreeMap<String, Vec<String>>) -> Self {
        Self { entries }
    }

    #[must_use]
    pub fn as_ref(&self) -> LocalizationRef<'_> {
        LocalizationRef::new(&self.entries)
    }

    #[must_use]
    pub fn as_map(&self) -> &BTreeMap<String, Vec<String>> {
        &self.entries
    }

    #[must_use]
    pub fn into_map(self) -> BTreeMap<String, Vec<String>> {
        self.entries
    }

    /// Load all `schinese` XML string tables from base game and non-arena DLCs.
    pub fn load_from_game_dir(game_dir: &Path) -> Result<Self, GamedataError> {
        let (_, content_roots) = discover_content_roots(game_dir);
        Self::load_from_content_roots(&content_roots)
    }

    /// Load `schinese` XML string tables from pre-discovered layered content roots.
    pub(crate) fn load_from_content_roots(
        content_roots: &[PathBuf],
    ) -> Result<Self, GamedataError> {
        let mut xml_files = Vec::new();
        for root in content_roots {
            collect_xml_in_dir(&root.join("localization"), &mut xml_files);
        }

        let mut base_entries: BTreeMap<String, Vec<String>> = BTreeMap::new();
        let mut pc_overrides: BTreeMap<String, Vec<String>> = BTreeMap::new();
        for path in xml_files {
            let raw = fs::read_to_string(&path).map_err(|source| GamedataError::Io {
                path: path.clone(),
                source,
            })?;
            parse_schinese_xml(&raw, &mut base_entries, &mut pc_overrides);
        }
        for (base_key, values) in pc_overrides {
            base_entries.insert(base_key, values);
        }
        Ok(Self {
            entries: base_entries,
        })
    }

    /// Parse a single XML string directly (useful for unit tests).
    #[must_use]
    pub fn parse_xml_str(xml: &str) -> Self {
        let mut base_entries = BTreeMap::new();
        let mut pc_overrides = BTreeMap::new();
        parse_schinese_xml(xml, &mut base_entries, &mut pc_overrides);
        for (base_key, values) in pc_overrides {
            base_entries.insert(base_key, values);
        }
        Self {
            entries: base_entries,
        }
    }

    delegate_loc_methods! {
        fn len(&self) -> usize;
        fn is_empty(&self) -> bool;
        fn first(&self, key: &str) -> Option<&str>;
        fn all(&self, key: &str) -> Option<&[String]>;
        fn hero_name(&self, id: &str) -> Option<&str>;
        fn combat_skill_name(&self, hero_id: &str, skill_id: &str) -> Option<&str>;
        fn camping_skill_name(&self, skill_id: &str) -> Option<&str>;
        fn trinket_name(&self, id: &str) -> Option<&str>;
        fn quirk_name(&self, id: &str) -> Option<&str>;
        fn quirk_desc(&self, id: &str) -> Option<&str>;
        fn affliction_name(&self, id: &str) -> Option<&str>;
        fn virtue_name(&self, id: &str) -> Option<&str>;
        fn monster_name(&self, variant_id: &str) -> Option<&str>;
        fn dungeon_name(&self, id: &str) -> Option<&str>;
        fn building_name(&self, id: &str) -> Option<&str>;
        fn curio_name(&self, id: &str) -> Option<&str>;
        fn town_event_name(&self, id: &str) -> Option<&str>;
        fn supply_name(&self, id: &str) -> Option<&str>;
    }
}

fn collect_xml_in_dir(dir: &Path, out: &mut Vec<PathBuf>) {
    let Ok(entries) = fs::read_dir(dir) else {
        return;
    };
    let mut found: Vec<PathBuf> = entries
        .flatten()
        .map(|e| e.path())
        .filter(|p| {
            p.is_file()
                && p.file_name()
                    .and_then(|n| n.to_str())
                    .is_some_and(is_pc_campaign_string_table_xml)
        })
        .collect();
    found.sort();
    out.extend(found);
}
