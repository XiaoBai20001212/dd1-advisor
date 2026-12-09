use crate::brief::BRIEF_MAX_CHARS;
use crate::brief_quirks::format_hero_quirks;
use crate::labels::{affliction_zh, class_short_zh, truncate_chars};
use crate::runtime::AdvisorBundle;
use dd1_gamedata::LocalizationRef;
use dd1_model::{GameData, HeroSnapshot};
use std::collections::BTreeSet;
use std::fmt::Write as _;

/// Structured brief sections with budget-reserved core (title + line-2 `[高危]` +
/// assets + Rank #1 + footer) and 5-tier adaptive flexible sections.
pub(crate) struct BriefParts {
    pub title: String,
    pub danger_lines: Vec<String>,
    pub assets: String,
    pub buildings: Option<String>,
    pub roster_header: String,
    pub roster_lines: Vec<String>,
    pub roster_omitted: Option<String>,
    pub coach: Option<String>,
    pub checklist: Option<String>,
    pub routes_header: String,
    pub route_rank1: String,
    pub extra_routes: Vec<String>,
    pub reminder: Option<String>,
    pub footer: String,
}

impl BriefParts {
    pub(crate) fn assemble(&self) -> String {
        let mut out = String::with_capacity(768);
        out.push_str(&self.title);
        self.danger_lines.iter().for_each(|l| out.push_str(l));
        out.push_str(&self.assets);
        if let Some(s) = &self.buildings {
            out.push_str(s);
        }
        out.push_str(&self.roster_header);
        self.roster_lines.iter().for_each(|l| out.push_str(l));
        for s in [&self.roster_omitted, &self.coach, &self.checklist].into_iter().flatten() {
            out.push_str(s);
        }
        if !self.route_rank1.is_empty() || !self.extra_routes.is_empty() {
            out.push_str(&self.routes_header);
            out.push_str(&self.route_rank1);
            self.extra_routes.iter().for_each(|l| out.push_str(l));
        }
        if let Some(s) = &self.reminder { out.push_str(s); }
        out.push_str(&self.footer);
        out
    }

    pub(crate) fn fixed_chars(&self) -> usize {
        let r1 = if self.route_rank1.is_empty() { 0 } else {
            self.routes_header.chars().count() + self.route_rank1.chars().count()
        };
        self.title.chars().count() + vec_chars(&self.danger_lines)
            + self.assets.chars().count() + r1 + self.footer.chars().count()
    }

    pub(crate) fn flex_chars(&self) -> usize {
        [&self.buildings, &self.roster_omitted, &self.coach, &self.checklist, &self.reminder]
            .into_iter().map(|o| o.as_deref().map_or(0, |s| s.chars().count())).sum::<usize>()
            + self.roster_header.chars().count()
            + vec_chars(&self.roster_lines) + vec_chars(&self.extra_routes)
    }
}

fn vec_chars(lines: &[String]) -> usize {
    lines.iter().map(|s| s.chars().count()).sum()
}

/// Shed flexible sections in priority order without ever tail-truncating line-2 `[高危]` alerts.
pub(crate) fn fit_brief_preserving_danger(mut parts: BriefParts) -> String {
    let fits = |p: &BriefParts| p.assemble().chars().count() <= BRIEF_MAX_CHARS;
    if fits(&parts) { return parts.assemble(); }
    for step in 0..7u8 {
        match step {
            0 => parts.reminder = None,
            1 => parts.coach = None,
            2 => while parts.extra_routes.pop().is_some() && !fits(&parts) {},
            3 => parts.checklist = None,
            4 => parts.buildings = None,
            5 => {
                while parts.roster_lines.pop().is_some() && !fits(&parts) {}
                if !fits(&parts) {
                    parts.roster_omitted = None;
                    parts.roster_header.clear();
                }
            }
            _ => parts.route_rank1.clear(),
        }
        if fits(&parts) { return parts.assemble(); }
    }
    let count = parts.danger_lines.len();
    if count > 0 {
        let fixed = parts.title.chars().count() + parts.assets.chars().count()
            + parts.footer.chars().count() + count;
        let per = (BRIEF_MAX_CHARS.saturating_sub(fixed) / count).max(8);
        for line in &mut parts.danger_lines {
            *line = format!("{}\n", truncate_chars(line.trim_end_matches('\n'), per));
        }
    }
    parts.assemble()
}

pub(crate) fn format_large_roster_header(living: &[&HeroSnapshot]) -> String {
    let total = living.len();
    let staffed = living.iter().filter(|h| h.status == "staffed").count();
    let aff = living.iter().filter(|h| h.status != "staffed" && h.has_affliction()).count();
    let avail = total.saturating_sub(staffed).saturating_sub(aff);
    let split = if aff > 0 { format!("战{avail}折{aff}/休{staffed}") } else { format!("战{avail}/休{staffed}") };
    let lv5 = living.iter().filter(|h| h.resolve_level >= 5).count();
    let high = living.iter().filter(|h| h.stress >= 70.0).count();
    let sick = living.iter().filter(|h| h.quirks.iter().any(|q| q.is_disease)).count();
    let avg = if total == 0 { 0.0 } else { living.iter().map(|h| f64::from(h.stress)).sum::<f64>() / total as f64 };
    format!("名册({total}人|{split}|均压{avg:.0}|Lv5+:{lv5} 高压:{high} 病:{sick})：\n")
}

pub(crate) fn format_hero_line(hero: &HeroSnapshot, bundle: &AdvisorBundle, name_limit: usize, compact: bool) -> String {
    let loc = LocalizationRef::new(&bundle.gamedata.localization_zh);
    let aff = hero.affliction_type_id.as_deref().and_then(|id| affliction_zh(id, &loc))
        .map(|zh| format!("[折:{zh}]")).unwrap_or_default();
    let status = if hero.status == "staffed" { "[休]" } else { "" };
    let hl = bundle.plan_state.plan.hero_quirk_highlights.get(&hero.guid).map(Vec::as_slice);
    let raw_q = format_hero_quirks(hero, hl, bundle.snapshot.in_raid, &bundle.gamedata);
    let name = truncate_chars(&hero.name, name_limit);
    let mut out = String::with_capacity(64);
    if compact {
        let cls = class_short_zh(&hero.hero_class, &hero.class_name_zh);
        let q = raw_q.strip_prefix(" 癖:").map(|r| format!(" {r}")).unwrap_or(raw_q);
        let _ = writeln!(out, "#{}{} {cls}Lv{} 压{:.0}{aff}{status}{q}", hero.guid, name, hero.resolve_level, hero.stress);
    } else {
        let _ = writeln!(out, "#{} {} {} Lv{} {:.0}/{:.0} 压{:.0}{aff}{status}{raw_q}",
            hero.guid, name, hero.class_name_zh, hero.resolve_level, hero.hp, hero.max_hp, hero.stress);
    }
    out
}

pub(crate) fn select_focus_heroes<'a>(bundle: &AdvisorBundle, living: &[&'a HeroSnapshot], limit: usize) -> Vec<&'a HeroSnapshot> {
    let mut picked = Vec::with_capacity(limit);
    let mut seen = BTreeSet::new();
    let mut afflicted: Vec<&'a HeroSnapshot> =
        living.iter().copied().filter(|h| h.status != "staffed" && h.has_affliction()).collect();
    afflicted.sort_by(|a, b| b.stress.total_cmp(&a.stress).then_with(|| a.guid.cmp(&b.guid)));
    push_unique(&mut picked, &mut seen, afflicted, limit);
    if let Some(top) = bundle.plan_state.plan.quest_recommendations.first() {
        let mut party = top.party.clone();
        party.sort_by(|a, b| b.position.cmp(&a.position));
        let in_party = party.iter().filter_map(|m| living.iter().copied().find(|h| h.guid == m.hero_guid)).collect();
        push_unique(&mut picked, &mut seen, in_party, limit);
    }
    let mut rest = living.to_vec();
    rest.sort_by(|a, b| {
        (b.stress >= 70.0).cmp(&(a.stress >= 70.0))
            .then_with(|| hero_focus_urgency(b, &bundle.gamedata).cmp(&hero_focus_urgency(a, &bundle.gamedata)))
            .then_with(|| b.resolve_level.cmp(&a.resolve_level))
            .then_with(|| a.guid.cmp(&b.guid))
    });
    push_unique(&mut picked, &mut seen, rest, limit);
    picked
}

fn hero_focus_urgency(hero: &HeroSnapshot, gd: &GameData) -> u8 {
    let thief = hero.quirks.iter().any(|q| gd.quirks.get(&q.id).is_some_and(|d| d.keep_loot));
    let sick = hero.quirks.iter().any(|q| q.is_disease);
    u8::from(hero.has_affliction()) * 4 + u8::from(thief) * 2 + u8::from(sick)
}

fn push_unique<'a>(out: &mut Vec<&'a HeroSnapshot>, seen: &mut BTreeSet<u32>, list: Vec<&'a HeroSnapshot>, limit: usize) {
    for h in list {
        if out.len() >= limit { break; }
        if seen.insert(h.guid) { out.push(h); }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::runtime::warning_severity_rank;

    #[test]
    fn structured_warning_severity_rank_orders_danger_warn_info() {
        assert_eq!(warning_severity_rank("danger"), 0);
        assert_eq!(warning_severity_rank("DANGER"), 0);
        assert_eq!(warning_severity_rank("warn"), 1);
        assert_eq!(warning_severity_rank("warning"), 1);
        assert_eq!(warning_severity_rank("info"), 2);
        assert_eq!(warning_severity_rank("other"), 2);
        assert!(warning_severity_rank("danger") < warning_severity_rank("warn"));
        assert!(warning_severity_rank("warn") < warning_severity_rank("info"));
    }

    #[test]
    fn hero_focus_urgency_uses_shared_has_affliction_and_keep_loot_semantics() {
        let mut gd = GameData::default();
        gd.quirks.insert("custom_thief".into(), dd1_model::QuirkDef { id: "custom_thief".into(), keep_loot: true, ..Default::default() });
        for b in [None, Some(""), Some("  "), Some("nothing"), Some(" Nothing ")] {
            assert_eq!(hero_focus_urgency(&HeroSnapshot { affliction_type_id: b.map(str::to_owned), ..Default::default() }, &gd), 0);
        }
        for a in [Some("abusive"), Some(" abusive ")] {
            assert_eq!(hero_focus_urgency(&HeroSnapshot { affliction_type_id: a.map(str::to_owned), ..Default::default() }, &gd), 4);
        }
        let thief = HeroSnapshot { quirks: vec![dd1_model::HeroQuirk { id: "custom_thief".into(), ..Default::default() }], ..Default::default() };
        assert_eq!(hero_focus_urgency(&thief, &gd), 2);
        let other = HeroSnapshot { quirks: vec![dd1_model::HeroQuirk { id: "other_quirk".into(), ..Default::default() }], ..Default::default() };
        assert_eq!(hero_focus_urgency(&other, &gd), 0);
    }
}
