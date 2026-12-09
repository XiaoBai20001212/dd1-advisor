use crate::localization::LocalizationRef;
use dd1_dson::DsonValue;
use dd1_model::{GameData, QuestRewards, QuestSnapshot, StorageTrinket, UnknownFieldNote, Wallet};
use std::collections::BTreeMap;

const CORE_DUNGEONS: &[&str] = &["crypts", "weald", "warrens", "cove"];

pub(crate) fn extract_enabled_dlcs(game_root: &DsonValue) -> Vec<String> {
    let mut dlcs = Vec::new();
    let Some(entries) = game_root.get("dlc").and_then(DsonValue::entries) else {
        return dlcs;
    };
    for (_, entry) in entries {
        if let Some(name) = entry.get("name").and_then(DsonValue::as_str) {
            if !name.is_empty() && name != "arena_mp" && !dlcs.iter().any(|d| d == name) {
                dlcs.push(name.to_owned());
            }
        }
    }
    dlcs.sort();
    dlcs
}

pub(crate) fn extract_wallet(
    estate_root: Option<&DsonValue>,
    unknown: &mut Vec<UnknownFieldNote>,
) -> Wallet {
    let mut wallet = Wallet::default();
    let Some(entries) = estate_root
        .and_then(|v| v.get("wallet"))
        .and_then(DsonValue::entries)
    else {
        return wallet;
    };
    for (_, entry) in entries {
        let kind = entry.get("type").and_then(DsonValue::as_str).unwrap_or("");
        let amount = entry.get("amount").and_then(DsonValue::as_i32).unwrap_or(0);
        match kind {
            "gold" => wallet.gold = i64::from(amount),
            "bust" => wallet.bust = amount.max(0) as u32,
            "portrait" => wallet.portrait = amount.max(0) as u32,
            "deed" => wallet.deed = amount.max(0) as u32,
            "crest" => wallet.crest = amount.max(0) as u32,
            other if !other.is_empty() => unknown.push(UnknownFieldNote {
                source_file: "persist.estate.json".to_owned(),
                path: format!("wallet/{other}"),
                detail: format!("未建模的货币/资源类型：{other} = {amount}"),
            }),
            _ => {}
        }
    }
    wallet
}

pub(crate) fn extract_dungeon_levels(
    prog_root: Option<&DsonValue>,
    thresholds: &[u32],
) -> BTreeMap<String, u32> {
    let mut levels = BTreeMap::new();
    for &core in CORE_DUNGEONS {
        levels.insert(core.to_owned(), 0);
    }
    let Some(entries) = prog_root
        .and_then(|v| v.get("dungeon"))
        .and_then(DsonValue::entries)
    else {
        return levels;
    };
    for (area, node) in entries {
        let xp = node
            .get("xp")
            .and_then(DsonValue::as_i32)
            .unwrap_or(0)
            .max(0) as u32;
        levels.insert(area.clone(), xp_to_level(xp, thresholds));
    }
    levels
}

fn xp_to_level(xp: u32, thresholds: &[u32]) -> u32 {
    let mut lvl = 0u32;
    for (idx, &t) in thresholds.iter().enumerate() {
        if xp >= t {
            lvl = idx as u32;
        } else {
            break;
        }
    }
    lvl
}

pub(crate) fn extract_trinket_storage(
    estate_root: Option<&DsonValue>,
    gamedata: &GameData,
    loc: &LocalizationRef<'_>,
    unknown: &mut Vec<UnknownFieldNote>,
) -> Vec<StorageTrinket> {
    let mut counts: BTreeMap<String, u32> = BTreeMap::new();
    if let Some(items) = estate_root
        .and_then(|v| v.get_path(&["trinkets", "items"]))
        .and_then(DsonValue::entries)
    {
        for (_, item) in items {
            let Some(id) = item
                .get("id")
                .and_then(DsonValue::as_str)
                .filter(|s| !s.is_empty())
            else {
                continue;
            };
            let amount = item
                .get("amount")
                .and_then(DsonValue::as_i32)
                .unwrap_or(1)
                .max(1) as u32;
            *counts.entry(id.to_owned()).or_insert(0) += amount;
        }
    }

    counts
        .into_iter()
        .map(|(id, count)| {
            let rarity = match gamedata.trinkets.get(&id) {
                Some(def) => def.rarity.clone(),
                None => {
                    unknown.push(UnknownFieldNote {
                        source_file: "persist.estate.json".to_owned(),
                        path: format!("trinkets/items/{id}"),
                        detail: format!("未知饰品 ID：{id}"),
                    });
                    "unknown".to_owned()
                }
            };
            StorageTrinket {
                name_zh: loc.trinket_name(&id).unwrap_or(&id).to_owned(),
                id,
                rarity,
                count,
            }
        })
        .collect()
}

pub(crate) fn extract_quests(
    quest_root: Option<&DsonValue>,
    loc: &LocalizationRef<'_>,
    unknown: &mut Vec<UnknownFieldNote>,
) -> Vec<QuestSnapshot> {
    let Some(entries) = quest_root
        .and_then(|v| v.get("quests"))
        .and_then(DsonValue::entries)
    else {
        return Vec::new();
    };

    let mut quests = Vec::with_capacity(entries.len());
    for (idx_str, q) in entries {
        let index = idx_str.parse::<u32>().unwrap_or(0);
        let dungeon = q
            .get("dungeon")
            .and_then(DsonValue::as_str)
            .unwrap_or("")
            .to_owned();
        let rewards = extract_quest_rewards(index, q, unknown);
        quests.push(QuestSnapshot {
            index,
            id: q
                .get("id")
                .and_then(DsonValue::as_str)
                .unwrap_or("")
                .to_owned(),
            is_plot_quest: q
                .get("is_plot_quest")
                .and_then(DsonValue::as_bool)
                .unwrap_or(false),
            dungeon_name_zh: loc.dungeon_name(&dungeon).unwrap_or(&dungeon).to_owned(),
            dungeon,
            quest_type: q
                .get("type")
                .and_then(DsonValue::as_str)
                .unwrap_or("")
                .to_owned(),
            difficulty: q
                .get("difficulty")
                .and_then(DsonValue::as_i32)
                .unwrap_or(0)
                .max(0) as u32,
            length: q
                .get("length")
                .and_then(DsonValue::as_i32)
                .unwrap_or(1)
                .max(0) as u32,
            goal_ids: q
                .get("goal_ids")
                .and_then(DsonValue::as_str_vec)
                .map(<[String]>::to_vec)
                .unwrap_or_default(),
            resolve_xp: q
                .get_path(&["completion_reward", "resolve_xp"])
                .and_then(DsonValue::as_i32)
                .unwrap_or(0)
                .max(0) as u32,
            rewards,
        });
    }
    quests.sort_by_key(|q| q.index);
    quests
}

fn extract_quest_rewards(
    quest_index: u32,
    quest: &DsonValue,
    unknown: &mut Vec<UnknownFieldNote>,
) -> QuestRewards {
    let mut rewards = QuestRewards::default();
    let Some(items) = quest
        .get_path(&["completion_reward", "items_definition", "items"])
        .and_then(DsonValue::entries)
    else {
        return rewards;
    };

    for (_, item) in items {
        let kind = item.get("type").and_then(DsonValue::as_str).unwrap_or("");
        let id = item.get("id").and_then(DsonValue::as_str).unwrap_or("");
        let amount = item
            .get("amount")
            .and_then(DsonValue::as_i32)
            .unwrap_or(0)
            .max(0) as u32;

        match kind {
            "gold" => rewards.gold = rewards.gold.saturating_add(amount),
            "heirloom" if !id.is_empty() => {
                *rewards.heirlooms.entry(id.to_owned()).or_insert(0) += amount;
            }
            "trinket" if !id.is_empty() => rewards.trinkets.push(id.to_owned()),
            "trinket_unlock" if !id.is_empty() => {
                for _ in 0..amount.max(1) {
                    rewards.trinkets.push(id.to_owned());
                }
            }
            other if !other.is_empty() => unknown.push(UnknownFieldNote {
                source_file: "persist.quest.json".to_owned(),
                path: format!("quests/{quest_index}/rewards/{other}"),
                detail: format!("未建模的任务奖励类型：{other} ({id} x{amount})"),
            }),
            _ => {}
        }
    }
    rewards
}
