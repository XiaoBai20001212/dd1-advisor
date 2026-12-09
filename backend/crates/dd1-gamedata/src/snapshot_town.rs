use crate::localization::LocalizationRef;
use crate::snapshot_upgrades::DecodedUpgrades;
use dd1_dson::DsonValue;
use dd1_model::{BuildingSnapshot, GameData, NomadTrinket, TownEventRef, UnknownFieldNote};
use std::collections::BTreeMap;

pub(crate) fn build_building_snapshots(
    gamedata: &GameData,
    loc: &LocalizationRef<'_>,
    upgrades: &DecodedUpgrades,
    total_quests_finished: u32,
    highest_dungeon_level: u32,
) -> Vec<BuildingSnapshot> {
    let mut buildings = Vec::with_capacity(gamedata.buildings.len());
    for (id, def) in &gamedata.buildings {
        let unlocked = total_quests_finished >= def.required_quests_finished
            && highest_dungeon_level >= def.required_highest_dungeon_level;
        let unlock_hint = if unlocked {
            String::new()
        } else {
            build_unlock_hint(
                def.required_quests_finished,
                total_quests_finished,
                def.required_highest_dungeon_level,
                highest_dungeon_level,
            )
        };

        let prefix = format!("{id}.");
        let mut branch_levels = BTreeMap::new();
        for tree_id in gamedata.building_upgrades.keys() {
            if let Some(branch) = tree_id.strip_prefix(&prefix) {
                let lvl = upgrades
                    .building_tree_levels
                    .get(tree_id)
                    .copied()
                    .unwrap_or(0);
                branch_levels.insert(branch.to_owned(), lvl);
            }
        }

        buildings.push(BuildingSnapshot {
            id: id.clone(),
            name_zh: loc.building_name(id).unwrap_or(id).to_owned(),
            unlocked,
            unlock_hint,
            upgrades: branch_levels,
        });
    }
    buildings
}

fn build_unlock_hint(req_quests: u32, done_quests: u32, req_level: u32, cur_level: u32) -> String {
    let mut parts = Vec::new();
    if done_quests < req_quests {
        parts.push(format!(
            "需完成 {req_quests} 次任务（当前 {done_quests}/{req_quests}，还差 {} 次）",
            req_quests - done_quests
        ));
    }
    if cur_level < req_level {
        parts.push(format!(
            "需任意区域达到 {req_level} 级（当前最高 {cur_level} 级）"
        ));
    }
    parts.join("；")
}

pub(crate) fn extract_nomad_trinkets(
    town_root: Option<&DsonValue>,
    gamedata: &GameData,
    loc: &LocalizationRef<'_>,
    nomad_cost_level: u32,
    event_discount: f32,
    unknown: &mut Vec<UnknownFieldNote>,
) -> Vec<NomadTrinket> {
    let Some(items) = town_root
        .and_then(|v| {
            v.get_path(&[
                "buildings",
                "nomad_wagon",
                "store",
                "trinket_supply",
                "inventory",
                "items",
            ])
        })
        .and_then(DsonValue::entries)
    else {
        return Vec::new();
    };

    let upgrade_discount = (f64::from(nomad_cost_level) * 0.10).min(0.50);
    let total_discount = (upgrade_discount + f64::from(event_discount)).clamp(0.0, 0.95);
    let mut out = Vec::new();

    for (_, item) in items {
        let Some(id) = item
            .get("id")
            .and_then(DsonValue::as_str)
            .filter(|s| !s.is_empty())
        else {
            continue;
        };
        let (rarity, base_price) = match gamedata.trinkets.get(id) {
            Some(def) => (def.rarity.clone(), def.price),
            None => {
                unknown.push(UnknownFieldNote {
                    source_file: "persist.town.json".to_owned(),
                    path: format!("nomad_wagon/trinkets/{id}"),
                    detail: format!("游牧民货车出现未知饰品 ID：{id}"),
                });
                ("unknown".to_owned(), 0)
            }
        };
        let price = (f64::from(base_price) * (1.0 - total_discount)).round() as u32;
        out.push(NomadTrinket {
            id: id.to_owned(),
            name_zh: loc.trinket_name(id).unwrap_or(id).to_owned(),
            rarity,
            price,
        });
    }
    out
}

pub(crate) fn extract_town_event(
    event_root: Option<&DsonValue>,
    gamedata: &GameData,
    loc: &LocalizationRef<'_>,
    unknown: &mut Vec<UnknownFieldNote>,
) -> Option<TownEventRef> {
    let hash = event_root
        .and_then(|v| v.get("current_result_event_id"))
        .and_then(DsonValue::as_i32)?;
    if hash == 0 {
        return None;
    }

    match gamedata.hash_dict.get(&hash) {
        Some(id) => Some(TownEventRef {
            name_zh: loc.town_event_name(id).unwrap_or(id).to_owned(),
            id: id.clone(),
        }),
        None => {
            unknown.push(UnknownFieldNote {
                source_file: "persist.town_event.json".to_owned(),
                path: "current_result_event_id".to_owned(),
                detail: format!("未能反查的城镇事件哈希：{hash}"),
            });
            Some(TownEventRef {
                id: format!("hash:{hash}"),
                name_zh: format!("未知事件({hash})"),
            })
        }
    }
}

/// Extract active unused free-upgrade voucher tags from `persist.town_event.json` (`free_upgrade_tags`).
///
/// Supports binary DSON object/map shapes (`{"weapon": 1}`, `{"0": "weapon"}`,
/// `{"0": {"tag": "weapon", "amount": 1}}`) as well as plaintext JSON string arrays.
pub(crate) fn extract_free_upgrade_tags(event_root: Option<&DsonValue>) -> Vec<String> {
    let Some(node) = event_root.and_then(|v| v.get("free_upgrade_tags")) else {
        return Vec::new();
    };
    let mut tags = Vec::new();
    collect_free_upgrade_node(node, None, &mut tags);
    tags.sort();
    tags
}

fn collect_free_upgrade_node(node: &DsonValue, key_hint: Option<&str>, out: &mut Vec<String>) {
    match node {
        DsonValue::String(s) => push_tag_repeat(out, s, 1),
        DsonValue::StringVector(list) => {
            for s in list {
                push_tag_repeat(out, s, 1);
            }
        }
        DsonValue::Array(items) => {
            for item in items {
                collect_free_upgrade_node(item, None, out);
            }
        }
        DsonValue::Bool(true) => {
            if let Some(tag) = non_numeric_key(key_hint) {
                push_tag_repeat(out, tag, 1);
            }
        }
        DsonValue::Int(count) if *count > 0 => {
            if let Some(tag) = non_numeric_key(key_hint) {
                push_tag_repeat(out, tag, (*count as usize).min(16));
            }
        }
        DsonValue::Object(entries) => {
            if let Some((tag, count)) = extract_tag_record(node, key_hint) {
                push_tag_repeat(out, &tag, count);
                return;
            }
            for (k, v) in entries {
                collect_free_upgrade_node(v, Some(k.as_str()), out);
            }
        }
        _ => {}
    }
}

fn extract_tag_record(node: &DsonValue, key_hint: Option<&str>) -> Option<(String, usize)> {
    let explicit_tag = ["tag", "upgrade_tag", "string_data", "id", "name"]
        .iter()
        .find_map(|k| node.get(k).and_then(DsonValue::as_str))
        .filter(|s| !s.is_empty());
    let explicit_count = ["amount", "count", "remaining", "number", "number_data"]
        .iter()
        .find_map(|k| node.get(k).and_then(DsonValue::as_i32));

    let tag = match explicit_tag {
        Some(t) => t,
        None if explicit_count.is_some() => non_numeric_key(key_hint)?,
        None => return None,
    };
    let count = explicit_count.unwrap_or(1).clamp(0, 16) as usize;
    Some((tag.to_owned(), count))
}

fn non_numeric_key(key_hint: Option<&str>) -> Option<&str> {
    key_hint.filter(|k| !k.is_empty() && !k.bytes().all(|b| b.is_ascii_digit()))
}

fn push_tag_repeat(out: &mut Vec<String>, tag: &str, count: usize) {
    let trimmed = tag.trim();
    if trimmed.is_empty() || count == 0 {
        return;
    }
    for _ in 0..count {
        out.push(trimmed.to_owned());
    }
}
