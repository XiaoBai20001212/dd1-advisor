use crate::curio_advice::enrich_curio;
use crate::error::GamedataError;
use crate::localization::LocalizationTable;
use dd1_model::{
    CurioDef, CurioItemInteraction, CurioOutcome, CurioResultEntry, EffectDef, QuirkDef,
};
use std::collections::BTreeMap;
use std::fs;
use std::path::Path;

pub use crate::curio_advice::enrich_curio as enrich_curio_def;

/// Load and parse `curios/curio_type_library.csv`, then enrich with Chinese names and trap warnings.
pub fn load_curios_from_csv(
    csv_path: &Path,
    loc: &LocalizationTable,
    effects: &BTreeMap<String, EffectDef>,
    quirks: &BTreeMap<String, QuirkDef>,
) -> Result<BTreeMap<String, CurioDef>, GamedataError> {
    let raw = fs::read_to_string(csv_path).map_err(|source| GamedataError::Io {
        path: csv_path.to_path_buf(),
        source,
    })?;
    let mut curios = parse_curios_csv_str(&raw);
    for curio in curios.values_mut() {
        enrich_curio(curio, loc, effects, quirks);
    }
    Ok(curios)
}

/// Parse the 60 x 16-row vertical curio blocks from raw CSV text.
#[must_use]
pub fn parse_curios_csv_str(raw: &str) -> BTreeMap<String, CurioDef> {
    let content = raw.strip_prefix('\u{feff}').unwrap_or(raw);
    let rows: Vec<Vec<String>> = content.lines().map(parse_csv_line).collect();
    let starts = find_block_starts(&rows);
    let mut out = BTreeMap::new();

    for (idx, &start) in starts.iter().enumerate() {
        let end = starts.get(idx + 1).copied().unwrap_or(rows.len());
        if let Some(curio) = parse_curio_block(&rows[start..end]) {
            out.insert(curio.id.clone(), curio);
        }
    }
    out
}

fn find_block_starts(rows: &[Vec<String>]) -> Vec<usize> {
    rows.iter()
        .enumerate()
        .filter_map(|(i, cols)| {
            let num = cell(cols, 1);
            let name = cell(cols, 2);
            if !num.is_empty() && num.parse::<u32>().is_ok() && !name.is_empty() {
                Some(i)
            } else {
                None
            }
        })
        .collect()
}

fn parse_curio_block(block: &[Vec<String>]) -> Option<CurioDef> {
    if block.len() < 3 {
        return None;
    }
    let display_name = cell(&block[0], 2).to_owned();
    let id = cell(&block[2], 2).to_owned();
    if id.is_empty() {
        return None;
    }
    let region = block.get(4).map_or("", |r| cell(r, 2)).to_owned();
    let tags = extract_tags(block);
    let barehand_outcomes = extract_barehand_outcomes(block);
    let item_interactions = extract_item_interactions(block);

    Some(CurioDef {
        id,
        display_name,
        region,
        tags,
        barehand_outcomes,
        item_interactions,
        ..Default::default()
    })
}

fn extract_tags(block: &[Vec<String>]) -> Vec<String> {
    let mut tags = Vec::new();
    // Tags occupy rows 8..=10 (row 10 holds overflow tags such as `CCrave` on 3 curios).
    for row_idx in 8usize..=10usize {
        if let Some(row) = block.get(row_idx) {
            for col_idx in [2usize, 3usize] {
                let tag = cell(row, col_idx);
                if !tag.is_empty() && !tags.iter().any(|t| t == tag) {
                    tags.push(tag.to_owned());
                }
            }
        }
    }
    tags
}

fn extract_barehand_outcomes(block: &[Vec<String>]) -> Vec<CurioOutcome> {
    let mut raw_outcomes = Vec::new();
    let end = block.len().min(10);
    for row in &block[2..end] {
        let result_type = cell(row, 4);
        let weight_str = cell(row, 5);
        if result_type.is_empty() || weight_str.is_empty() {
            continue;
        }
        let Ok(weight) = weight_str.parse::<f64>() else {
            continue;
        };
        if weight <= 0.0 {
            continue;
        }
        let chance = parse_percent_cell(cell(row, 6)).unwrap_or(0.0);
        let results = parse_result_triplets(row, result_type);
        raw_outcomes.push(CurioOutcome {
            result_type: result_type.to_owned(),
            weight,
            chance,
            results,
        });
    }

    let total_weight: f64 = raw_outcomes.iter().map(|o| o.weight).sum();
    if total_weight > 0.0 {
        for o in &mut raw_outcomes {
            if o.chance <= 0.0 {
                o.chance = o.weight / total_weight;
            }
        }
    }
    raw_outcomes
}

fn extract_item_interactions(block: &[Vec<String>]) -> Vec<CurioItemInteraction> {
    let mut interactions = Vec::new();
    if block.len() <= 12 {
        return interactions;
    }
    for row in &block[12..] {
        let item_id = cell(row, 4);
        let result_type = cell(row, 5);
        if item_id.is_empty() || result_type.is_empty() {
            continue;
        }
        let results = parse_result_triplets(row, result_type);
        interactions.push(CurioItemInteraction {
            item_id: item_id.to_owned(),
            result_type: result_type.to_owned(),
            results,
            tracker_id: cell(row, 16).to_owned(),
            description: cell(row, 17).to_owned(),
            notes: cell(row, 18).to_owned(),
        });
    }
    interactions
}

fn parse_result_triplets(row: &[String], result_type: &str) -> Vec<CurioResultEntry> {
    if result_type.eq_ignore_ascii_case("Nothing") {
        return Vec::new();
    }
    let mut entries = Vec::new();
    for (val_col, weight_col) in [(7usize, 8usize), (10, 11), (13, 14)] {
        let value = cell(row, val_col);
        if value.is_empty() || value.eq_ignore_ascii_case("N/A") {
            continue;
        }
        let weight_or_draws = cell(row, weight_col).parse::<f64>().unwrap_or(1.0);
        entries.push(CurioResultEntry {
            value: value.to_owned(),
            weight_or_draws,
        });
    }
    entries
}

fn cell(row: &[String], idx: usize) -> &str {
    row.get(idx).map_or("", |s| s.trim())
}

fn parse_percent_cell(raw: &str) -> Option<f64> {
    let stripped = raw.trim().strip_suffix('%')?;
    stripped.parse::<f64>().ok().map(|v| v / 100.0)
}

/// RFC-4180 CSV line parser supporting quoted fields containing commas and escaped `""`.
pub(crate) fn parse_csv_line(line: &str) -> Vec<String> {
    let mut fields = Vec::new();
    let mut current = String::new();
    let mut chars = line.chars().peekable();
    let mut in_quotes = false;

    while let Some(ch) = chars.next() {
        match ch {
            '"' if in_quotes => {
                if chars.peek() == Some(&'"') {
                    chars.next();
                    current.push('"');
                } else {
                    in_quotes = false;
                }
            }
            '"' if !in_quotes && current.is_empty() => {
                in_quotes = true;
            }
            ',' if !in_quotes => {
                fields.push(std::mem::take(&mut current));
            }
            '\r' => {}
            other => current.push(other),
        }
    }
    fields.push(current);
    fields
}
