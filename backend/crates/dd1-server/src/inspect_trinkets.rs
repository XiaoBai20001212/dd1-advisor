use crate::inspect::InspectResult;
use crate::runtime::AdvisorBundle;
use dd1_gamedata::LocalizationRef;
use dd1_model::SCHEMA_VERSION;
use std::fmt::Write as _;

/// `inspect trinkets` — estate storage trinkets, equipped hero trinkets, and Nomad Wagon stock.
pub(crate) fn inspect_trinkets(bundle: &AdvisorBundle) -> InspectResult {
    let loc = LocalizationRef::new(&bundle.gamedata.localization_zh);
    let mut storage: Vec<_> = bundle.snapshot.trinket_storage.iter().collect();
    storage.sort_by(|a, b| {
        trinket_rarity_rank(&b.rarity)
            .cmp(&trinket_rarity_rank(&a.rarity))
            .then_with(|| a.name_zh.cmp(&b.name_zh))
    });

    let (equipped_entries, equipped_lines, equipped_total) =
        collect_equipped_trinkets(bundle, &loc);
    let nomad = &bundle.snapshot.nomad_wagon_trinkets;
    let out = format_trinkets_markdown(&storage, &equipped_lines, equipped_total, nomad);

    InspectResult {
        schema_version: SCHEMA_VERSION,
        kind: "trinkets".to_owned(),
        id: "all".to_owned(),
        markdown: out,
        data: serde_json::json!({
            "storage": storage,
            "equipped": equipped_entries,
            "nomad_wagon": nomad,
        }),
    }
}

fn collect_equipped_trinkets(
    bundle: &AdvisorBundle,
    loc: &LocalizationRef<'_>,
) -> (Vec<serde_json::Value>, Vec<String>, usize) {
    let mut entries = Vec::new();
    let mut lines = Vec::new();
    let mut total = 0usize;
    for hero in bundle.living_heroes() {
        if hero.trinkets.is_empty() {
            continue;
        }
        total += hero.trinkets.len();
        let names: Vec<String> = hero
            .trinkets
            .iter()
            .map(|tid| loc.trinket_name(tid).unwrap_or(tid).to_owned())
            .collect();
        lines.push(format!(
            "- #{} {}（{}）：{}",
            hero.guid,
            hero.name,
            hero.class_name_zh,
            names.join("、")
        ));
        entries.push(serde_json::json!({
            "hero_guid": hero.guid,
            "hero_name": hero.name,
            "class_name_zh": hero.class_name_zh,
            "trinkets": hero.trinkets,
            "trinket_names_zh": names,
        }));
    }
    (entries, lines, total)
}

fn format_trinkets_markdown(
    storage: &[&dd1_model::StorageTrinket],
    equipped_lines: &[String],
    equipped_total: usize,
    nomad: &[dd1_model::NomadTrinket],
) -> String {
    let mut out = String::with_capacity(1024);
    let _ = writeln!(
        out,
        "# 饰品资产总览（仓库 {} 种 / 已穿戴 {} 件 / 游牧民货车在售 {} 件）",
        storage.len(),
        equipped_total,
        nomad.len()
    );
    out.push_str("\n## 仓库饰品\n");
    if storage.is_empty() {
        out.push_str("- 仓库为空\n");
    } else {
        for item in storage {
            let _ = writeln!(
                out,
                "- [{}] {} ×{}（{}）",
                trinket_rarity_zh(&item.rarity),
                item.name_zh,
                item.count,
                item.id
            );
        }
    }
    out.push_str("\n## 英雄已穿戴\n");
    if equipped_lines.is_empty() {
        out.push_str("- 暂无英雄穿戴饰品\n");
    } else {
        for line in equipped_lines {
            let _ = writeln!(out, "{line}");
        }
    }
    if !nomad.is_empty() {
        out.push_str("\n## 游牧民货车在售\n");
        for item in nomad {
            let _ = writeln!(
                out,
                "- [{}] {} — {} 金（{}）",
                trinket_rarity_zh(&item.rarity),
                item.name_zh,
                item.price,
                item.id
            );
        }
    }
    out
}

fn trinket_rarity_info(rarity: &str) -> (u8, &str) {
    match rarity.to_ascii_lowercase().as_str() {
        "darkest_dungeon" => (12, "极暗地牢"),
        "ancestral" | "ancestral_shambler" => (11, "先祖"),
        "trophy" => (10, "猎获"),
        "crow" => (9, "尖叫魔"),
        "crimson_court" => (8, "猩红庭院"),
        "crystalline" => (8, "晶化"),
        "collector" => (7, "非常稀有·收集者"),
        "madman" => (7, "非常稀有·疯子"),
        "courtier" => (7, "非常稀有·侍从"),
        "very_rare" => (6, "非常稀有"),
        "rare" => (5, "稀有"),
        "uncommon" => (4, "优良"),
        "common" => (3, "普通"),
        "very_common" => (2, "普通"),
        "kickstarter" => (1, "Kickstarter赞助者"),
        _ => (0, rarity),
    }
}

fn trinket_rarity_rank(rarity: &str) -> u8 {
    trinket_rarity_info(rarity).0
}

fn trinket_rarity_zh(rarity: &str) -> &str {
    trinket_rarity_info(rarity).1
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::Path;

    #[test]
    fn trinket_rarities_cover_six_missing_official_entries_and_sort_boss_drops_above_common() {
        let cases = [
            ("crow", "尖叫魔"),
            ("collector", "非常稀有·收集者"),
            ("madman", "非常稀有·疯子"),
            ("courtier", "非常稀有·侍从"),
            ("very_common", "普通"),
            ("kickstarter", "Kickstarter赞助者"),
        ];
        for (id, expected_zh) in cases {
            assert_eq!(trinket_rarity_zh(id), expected_zh);
            assert!(trinket_rarity_rank(id) > 0, "rank must be > 0 for {id}");
        }
        let mut rarities = [
            "common",
            "very_common",
            "kickstarter",
            "courtier",
            "madman",
            "collector",
            "crow",
        ];
        rarities.sort_by_key(|r| std::cmp::Reverse(trinket_rarity_rank(r)));
        assert_eq!(rarities[0], "crow");
        assert!(trinket_rarity_rank("collector") > trinket_rarity_rank("common"));
        assert!(trinket_rarity_rank("madman") > trinket_rarity_rank("rare"));
        assert!(trinket_rarity_rank("courtier") > trinket_rarity_rank("rare"));
        assert!(trinket_rarity_rank("common") > trinket_rarity_rank("very_common"));
    }

    #[test]
    fn all_real_gamedata_trinket_rarities_have_zh_and_nonzero_rank(
    ) -> Result<(), Box<dyn std::error::Error>> {
        let gd_path = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../data/gamedata.json");
        if !gd_path.is_file() {
            return Ok(());
        }
        let gd = dd1_gamedata::load_gamedata(&gd_path)?;
        assert_eq!(gd.trinket_rarities.len(), 14);
        for rarity_id in gd.trinket_rarities.keys() {
            assert!(
                trinket_rarity_rank(rarity_id) > 0,
                "missing rank: {rarity_id}"
            );
            assert_ne!(
                trinket_rarity_zh(rarity_id),
                rarity_id,
                "leaked English: {rarity_id}"
            );
        }
        Ok(())
    }
}
