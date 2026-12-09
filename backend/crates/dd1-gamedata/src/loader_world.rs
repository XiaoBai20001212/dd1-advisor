use crate::darkest_parser::parse_darkest_str;
use crate::error::GamedataError;
use crate::loader_combat::{json_str, read_json_value, read_text, sorted_files_matching};
use dd1_model::{
    DarknessBonusDef, ItemAmount, LootEntryDef, LootTableDef, ProvisionRulesData, QuirkDef,
    SupplyItemDef, TrinketDef, TrinketRarityDef,
};
use std::collections::BTreeMap;
use std::path::PathBuf;

pub(crate) type TrinketsAndRarities = (
    BTreeMap<String, TrinketDef>,
    BTreeMap<String, TrinketRarityDef>,
);
pub(crate) type LootAndDarkness = (Vec<LootTableDef>, BTreeMap<String, Vec<DarknessBonusDef>>);

/// Load trinkets and trinket rarities from base and non-arena DLCs.
pub(crate) fn load_trinkets(roots: &[PathBuf]) -> Result<TrinketsAndRarities, GamedataError> {
    let mut trinkets = BTreeMap::new();
    let mut rarities = BTreeMap::new();

    for root in roots {
        let dir = root.join("trinkets");
        for file in sorted_files_matching(&dir, |n| n.ends_with(".trinkets.json")) {
            let val = read_json_value(&file)?;
            if let Some(arr) = val.get("rarities").and_then(serde_json::Value::as_array) {
                for item in arr {
                    if let Some(id) = item.get("id").and_then(serde_json::Value::as_str) {
                        rarities.insert(
                            id.to_owned(),
                            TrinketRarityDef {
                                id: id.to_owned(),
                                award_category: json_str(item, "award_category"),
                            },
                        );
                    }
                }
            }
            if let Some(arr) = val.get("entries").and_then(serde_json::Value::as_array) {
                for item in arr {
                    if let Some(t) = parse_trinket(item) {
                        trinkets.insert(t.id.clone(), t);
                    }
                }
            }
        }
    }
    Ok((trinkets, rarities))
}

fn parse_trinket(item: &serde_json::Value) -> Option<TrinketDef> {
    let id = item.get("id")?.as_str()?.to_owned();
    Some(TrinketDef {
        id,
        rarity: json_str(item, "rarity"),
        price: item
            .get("price")
            .and_then(serde_json::Value::as_u64)
            .unwrap_or(0) as u32,
        limit: item
            .get("limit")
            .and_then(serde_json::Value::as_u64)
            .unwrap_or(0) as u32,
        origin_dungeon: json_str(item, "origin_dungeon"),
        hero_class_requirements: json_str_array(item, "hero_class_requirements"),
        buffs: json_str_array(item, "buffs"),
        set_id: None,
    })
}

/// Load all quirks and diseases from `<root>/shared/quirk/*quirk_library*.json`.
pub(crate) fn load_quirks(roots: &[PathBuf]) -> Result<BTreeMap<String, QuirkDef>, GamedataError> {
    let mut quirks = BTreeMap::new();
    for root in roots {
        let dir = root.join("shared").join("quirk");
        for file in sorted_files_matching(&dir, |n| n.ends_with(".json")) {
            let val = read_json_value(&file)?;
            let Some(arr) = val.get("quirks").and_then(serde_json::Value::as_array) else {
                continue;
            };
            for item in arr {
                if let Some(q) = parse_quirk(item) {
                    quirks.insert(q.id.clone(), q);
                }
            }
        }
    }
    Ok(quirks)
}

fn parse_quirk(item: &serde_json::Value) -> Option<QuirkDef> {
    let id = item.get("id")?.as_str()?.to_owned();
    Some(QuirkDef {
        id,
        is_positive: item
            .get("is_positive")
            .and_then(serde_json::Value::as_bool)
            .unwrap_or(false),
        is_disease: item
            .get("is_disease")
            .and_then(serde_json::Value::as_bool)
            .unwrap_or(false),
        classification: json_str(item, "classification"),
        curio_tag: json_str(item, "curio_tag"),
        curio_tag_chance: item
            .get("curio_tag_chance")
            .and_then(serde_json::Value::as_f64)
            .unwrap_or(0.0),
        keep_loot: item
            .get("keep_loot")
            .and_then(serde_json::Value::as_bool)
            .unwrap_or(false),
        buffs: json_str_array(item, "buffs"),
        incompatible_quirks: json_str_array(item, "incompatible_quirks"),
    })
}

/// Load supply, provision, currency, gem, and quest items (`inventory/*.inventory.items.darkest`).
pub(crate) fn load_supplies(
    roots: &[PathBuf],
) -> Result<BTreeMap<String, SupplyItemDef>, GamedataError> {
    let mut supplies = BTreeMap::new();
    for root in roots {
        let dir = root.join("inventory");
        for file in sorted_files_matching(&dir, |n| n.ends_with(".inventory.items.darkest")) {
            let text = read_text(&file)?;
            for line in parse_darkest_str(&text) {
                if line.section != "inventory_item" {
                    continue;
                }
                let item_type = line.first_str("type").unwrap_or_default();
                let raw_id = line.first_str("id").unwrap_or_default();
                let key = if raw_id.is_empty() {
                    item_type.clone()
                } else {
                    raw_id
                };
                if key.is_empty() {
                    continue;
                }
                supplies.insert(
                    key.clone(),
                    SupplyItemDef {
                        id: key,
                        item_type,
                        base_stack_limit: line.first_u32("base_stack_limit").unwrap_or(1),
                        purchase_gold_value: line.first_u32("purchase_gold_value").unwrap_or(0),
                        sell_gold_value: line.first_u32("sell_gold_value").unwrap_or(0),
                    },
                );
            }
        }
    }
    Ok(supplies)
}

/// Load provisioning rules (starting firewood by length, free hero starting items, store caps).
pub(crate) fn load_provisions(roots: &[PathBuf]) -> Result<ProvisionRulesData, GamedataError> {
    let mut data = ProvisionRulesData::default();
    for root in roots {
        let dir = root.join("campaign").join("provision");
        for file in sorted_files_matching(&dir, |n| n.ends_with("provision.json")) {
            let val = read_json_value(&file)?;
            merge_provision_json(&val, &mut data);
        }
    }
    Ok(data)
}

fn merge_provision_json(val: &serde_json::Value, out: &mut ProvisionRulesData) {
    if let Some(arr) = val
        .get("raid_starting_length_inventory_item_lists")
        .and_then(serde_json::Value::as_array)
    {
        out.starting_by_length = arr
            .iter()
            .map(|list| {
                parse_item_amount_list(list)
                    .into_iter()
                    .filter(|i| i.amount > 0)
                    .collect()
            })
            .collect();
    }
    if let Some(arr) = val
        .get("raid_starting_hero_class_item_lists")
        .and_then(serde_json::Value::as_array)
    {
        for entry in arr {
            if let Some(hero_class) = entry.get("hero_class").and_then(serde_json::Value::as_str) {
                let items = entry
                    .get("item_lists")
                    .map(parse_item_amount_list)
                    .unwrap_or_default();
                out.hero_class_starting_items
                    .insert(hero_class.to_owned(), items);
            }
        }
    }
    if let Some(arr) = val
        .get("default_store_inventory_item_lists")
        .and_then(serde_json::Value::as_array)
    {
        out.store_limits_by_length = arr.iter().map(parse_item_amount_list).collect();
    }
    if let Some(arr) = val
        .get("confirm_datas")
        .and_then(serde_json::Value::as_array)
    {
        out.minimum_food_by_length = arr
            .iter()
            .map(|c| {
                c.get("minimum_food")
                    .and_then(serde_json::Value::as_u64)
                    .unwrap_or(0) as u32
            })
            .collect();
    }
}

fn parse_item_amount_list(val: &serde_json::Value) -> Vec<ItemAmount> {
    let Some(arr) = val.as_array() else {
        return Vec::new();
    };
    arr.iter()
        .map(|item| {
            let item_type = json_str(item, "type");
            let raw_id = json_str(item, "id");
            let id = if raw_id.is_empty() {
                item_type.clone()
            } else {
                raw_id
            };
            ItemAmount {
                item_type,
                id,
                amount: item
                    .get("amount")
                    .and_then(serde_json::Value::as_u64)
                    .unwrap_or(0) as u32,
            }
        })
        .collect()
}

/// Load loot tables (`loot.json` + `*overrides.loot.json`) and darkness bonus tables.
pub(crate) fn load_loot(roots: &[PathBuf]) -> Result<LootAndDarkness, GamedataError> {
    let mut table_map: BTreeMap<(String, i32, String), LootTableDef> = BTreeMap::new();
    let mut darkness_bonuses: BTreeMap<String, Vec<DarknessBonusDef>> = BTreeMap::new();

    for root in roots {
        let dir = root.join("loot");
        let mut files = sorted_files_matching(&dir, |n| n.ends_with(".json"));
        files.sort_by_key(|p| {
            let is_base = p.file_name().and_then(|n| n.to_str()) == Some("loot.json");
            (!is_base, p.clone())
        });
        for file in files {
            let val = read_json_value(&file)?;
            merge_loot_tables(&val, &mut table_map);
            merge_darkness_bonuses(&val, &mut darkness_bonuses);
        }
    }
    Ok((table_map.into_values().collect(), darkness_bonuses))
}

fn merge_loot_tables(
    val: &serde_json::Value,
    out: &mut BTreeMap<(String, i32, String), LootTableDef>,
) {
    let Some(arr) = val.get("loot_tables").and_then(serde_json::Value::as_array) else {
        return;
    };
    for item in arr {
        let id = json_str(item, "id");
        if id.is_empty() {
            continue;
        }
        let difficulty = item
            .get("difficulty")
            .and_then(serde_json::Value::as_i64)
            .unwrap_or(0) as i32;
        let dungeon = json_str(item, "dungeon");
        let entries = item
            .get("entries")
            .and_then(serde_json::Value::as_array)
            .map(|list| list.iter().map(parse_loot_entry).collect())
            .unwrap_or_default();
        out.insert(
            (id.clone(), difficulty, dungeon.clone()),
            LootTableDef {
                id,
                difficulty,
                dungeon,
                entries,
            },
        );
    }
}

fn parse_loot_entry(item: &serde_json::Value) -> LootEntryDef {
    let data = item
        .get("data")
        .and_then(serde_json::Value::as_object)
        .map(|obj| obj.iter().map(|(k, v)| (k.clone(), v.clone())).collect())
        .unwrap_or_default();
    LootEntryDef {
        entry_type: json_str(item, "type"),
        chances: item
            .get("chances")
            .and_then(serde_json::Value::as_f64)
            .unwrap_or(0.0),
        data,
    }
}

fn merge_darkness_bonuses(
    val: &serde_json::Value,
    out: &mut BTreeMap<String, Vec<DarknessBonusDef>>,
) {
    let Some(arr) = val
        .get("darkness_bonuses")
        .and_then(serde_json::Value::as_array)
    else {
        return;
    };
    for group in arr {
        let key = json_str(group, "key");
        if key.is_empty() {
            continue;
        }
        let entries = group
            .get("data")
            .and_then(serde_json::Value::as_array)
            .map(|list| {
                list.iter()
                    .map(|row| DarknessBonusDef {
                        darkness: row
                            .get("darkness")
                            .and_then(serde_json::Value::as_u64)
                            .unwrap_or(0) as u32,
                        chance: row
                            .get("chance")
                            .and_then(serde_json::Value::as_f64)
                            .unwrap_or(0.0),
                        codes: json_str_array(row, "codes"),
                    })
                    .collect()
            })
            .unwrap_or_default();
        out.insert(key, entries);
    }
}

pub(crate) fn json_str_array(v: &serde_json::Value, key: &str) -> Vec<String> {
    v.get(key)
        .and_then(serde_json::Value::as_array)
        .map(|arr| {
            arr.iter()
                .filter_map(|x| x.as_str().map(str::to_owned))
                .collect()
        })
        .unwrap_or_default()
}

pub(crate) fn json_u32_array(v: &serde_json::Value, key: &str) -> Vec<u32> {
    v.get(key)
        .and_then(serde_json::Value::as_array)
        .map(|arr| {
            arr.iter()
                .filter_map(|x| x.as_u64().map(|n| n as u32))
                .collect()
        })
        .unwrap_or_default()
}

pub(crate) fn json_f64_array(v: &serde_json::Value, key: &str) -> Vec<f64> {
    v.get(key)
        .and_then(serde_json::Value::as_array)
        .map(|arr| arr.iter().filter_map(serde_json::Value::as_f64).collect())
        .unwrap_or_default()
}
