//! Single-source quirk highlight formatter (`WAVE2_DESIGN.md` §4.1).
//!
//! Prefers `plan.hero_quirk_highlights`; when `in_raid` or absent, falls back deterministically
//! using only `QuirkDef` ground truth (`keep_loot > curio_tag > is_disease > is_locked > buffs`
//! for negatives; `is_locked > buffs` for positives) with zero hardcoded quirk IDs.

use dd1_model::{GameData, HeroQuirk, HeroSnapshot, QuirkHighlight};

/// Format up to 2 key quirks for a hero (preferring Python's single-source highlights).
#[must_use]
pub fn format_hero_quirks(
    hero: &HeroSnapshot,
    highlights: Option<&[QuirkHighlight]>,
    in_raid: bool,
    gamedata: &GameData,
) -> String {
    if !in_raid {
        if let Some(items) = highlights.filter(|list| !list.is_empty()) {
            return format_highlights(items);
        }
    }
    format_key_quirks(&hero.quirks, gamedata)
}

/// Format up to 2 key quirks purely from ground-truth `GameData` fields (1 positive + 1 negative/disease).
#[must_use]
pub fn format_key_quirks(quirks: &[HeroQuirk], gamedata: &GameData) -> String {
    let chosen = pick_fallback_quirks(quirks, gamedata);
    if chosen.is_empty() {
        return String::new();
    }
    let tags: Vec<String> = chosen
        .into_iter()
        .map(|q| format_tag(q.is_disease, q.is_positive, q.is_locked, &q.name_zh))
        .collect();
    format!(" 癖:{}", tags.join(","))
}

/// Select up to 2 highest-signal quirks via zero-magic-number dual-track fallback ordering.
#[must_use]
pub fn pick_fallback_quirks<'a>(quirks: &'a [HeroQuirk], gd: &GameData) -> Vec<&'a HeroQuirk> {
    let (mut pos, mut neg): (Vec<&HeroQuirk>, Vec<&HeroQuirk>) =
        quirks.iter().partition(|q| !q.is_disease && q.is_positive);
    pos.sort_by(|a, b| {
        (b.is_locked, active_buffs(b, gd))
            .cmp(&(a.is_locked, active_buffs(a, gd)))
            .then_with(|| a.id.cmp(&b.id))
    });
    neg.sort_by(|a, b| {
        neg_key(b, gd)
            .cmp(&neg_key(a, gd))
            .then_with(|| a.id.cmp(&b.id))
    });
    match (pos.first(), neg.first()) {
        (Some(&p), Some(&n)) => vec![p, n],
        (Some(_), None) => pos.into_iter().take(2).collect(),
        (None, Some(_)) => neg.into_iter().take(2).collect(),
        (None, None) => Vec::new(),
    }
}

fn format_highlights(items: &[QuirkHighlight]) -> String {
    let is_pos = |q: &&QuirkHighlight| !q.is_disease && q.track.eq_ignore_ascii_case("positive");
    let picked: Vec<&QuirkHighlight> =
        match (items.iter().find(is_pos), items.iter().find(|q| !is_pos(q))) {
            (Some(p), Some(n)) => vec![p, n],
            _ => items.iter().take(2).collect(),
        };
    let tags: Vec<String> = picked
        .into_iter()
        .map(|q| format_tag(q.is_disease, is_pos(&q), q.is_locked, &q.name_zh))
        .collect();
    format!(" 癖:{}", tags.join(","))
}

fn format_tag(is_disease: bool, is_positive: bool, is_locked: bool, name_zh: &str) -> String {
    let prefix = match (is_disease, is_positive) {
        (true, _) => "!",
        (false, true) => "+",
        (false, false) => "-",
    };
    let lock = if is_locked { "*" } else { "" };
    format!("{prefix}{name_zh}{lock}")
}

fn neg_key(q: &HeroQuirk, gd: &GameData) -> (bool, bool, bool, bool, usize) {
    let def = gd.quirks.get(&q.id);
    let keep = def.is_some_and(|d| d.keep_loot);
    let curio = def.is_some_and(|d| !d.curio_tag.is_empty());
    (keep, curio, q.is_disease, q.is_locked, active_buffs(q, gd))
}

fn active_buffs(q: &HeroQuirk, gd: &GameData) -> usize {
    gd.quirks.get(&q.id).map_or(0, |d| {
        d.buffs
            .iter()
            .filter(|id| gd.buffs.get(id.as_str()).is_none_or(|b| !b.is_false_rule))
            .count()
    })
}
