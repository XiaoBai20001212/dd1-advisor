use crate::brief_helpers::{
    fit_brief_preserving_danger, format_hero_line, format_large_roster_header, select_focus_heroes,
    BriefParts,
};
pub use crate::brief_quirks::{format_hero_quirks, format_key_quirks};
use crate::config::risk_mode_zh;
use crate::labels::{
    class_short_zh, difficulty_zh, format_cashflow_short, format_dungeon_levels, game_mode_zh,
    length_zh, non_empty, quest_type_short_zh, strategy_role_short_zh, town_event_label,
    truncate_chars,
};
use crate::runtime::{warning_severity_rank, AdvisorBundle};
use dd1_model::{ChecklistItem, ChecklistMatcher, QuestRecommendation, SaveSnapshot};

/// Hard upper bound for `dd1-cli brief` & `GET /api/brief` output length.
pub const BRIEF_MAX_CHARS: usize = 600;

const BRIEF_FOOTER: &str =
    "钻取：inspect hero|quest|route|roster|quests|trinkets|hamlet|curio|unknown | whatif\n";

#[derive(Debug, Clone, Copy)]
struct FlexTier(usize, usize, bool, usize, bool, usize, usize, usize, usize, bool, bool, usize);

impl FlexTier {
    const fn full_roster_max(self) -> usize { self.0 }
    const fn focus_heroes(self) -> usize { self.1 }
    const fn compact_hero(self) -> bool { self.2 }
    const fn hero_name_chars(self) -> usize { self.3 }
    const fn short_party(self) -> bool { self.4 }
    const fn extra_routes(self) -> usize { self.5 }
    const fn max_checklist(self) -> usize { self.6 }
    const fn checklist_chars(self) -> usize { self.7 }
    const fn coach_names(self) -> usize { self.8 }
    const fn show_coach(self) -> bool { self.9 }
    const fn show_buildings(self) -> bool { self.10 }
    const fn reminder_chars(self) -> usize { self.11 }
}

const FLEX_TIERS: [FlexTier; 5] = [
    FlexTier(6, 5, false, 10, false, 2, 6, 16, 3, true, true, 28),
    FlexTier(5, 4, true, 8, true, 2, 6, 14, 2, true, true, 18),
    FlexTier(4, 3, true, 8, true, 2, 6, 13, 0, true, true, 0),
    FlexTier(0, 2, true, 6, true, 2, 3, 12, 0, false, true, 0),
    FlexTier(0, 1, true, 6, true, 1, 2, 10, 0, false, true, 0),
];

/// Render an ultra-compact Chinese Markdown briefing shared 100% by `dd1-cli brief` & `GET /api/brief`.
///
/// Reserves the mandatory core first (title + line-2 `[高危]` alerts + assets + Rank #1 + footer),
/// then allocates remaining character budget across 5 adaptive tiers so `[高危]` is NEVER cut off.
#[must_use]
pub fn render_brief(bundle: &AdvisorBundle) -> String {
    let title = build_title_line(bundle);
    let danger_lines = collect_danger_lines(bundle);
    let assets = build_assets_line(bundle);

    let mut last_parts = None;
    for t in FLEX_TIERS {
        let parts = build_brief_parts(bundle, &title, &danger_lines, &assets, t);
        let remaining = BRIEF_MAX_CHARS.saturating_sub(parts.fixed_chars());
        if parts.flex_chars() <= remaining {
            return parts.assemble();
        }
        last_parts = Some(parts);
    }
    last_parts.map_or_else(String::new, fit_brief_preserving_danger)
}

fn build_brief_parts(
    bundle: &AdvisorBundle,
    title: &str,
    danger_lines: &[String],
    assets: &str,
    t: FlexTier,
) -> BriefParts {
    let snap = &bundle.snapshot;
    let routes = &bundle.plan_state.plan.quest_recommendations;
    let route_rank1 = routes
        .first()
        .map_or_else(|| "- 暂无推荐副本\n".to_owned(), |r| format_route_line(r, t.short_party()));
    let extra_routes = routes
        .iter()
        .skip(1)
        .take(t.extra_routes())
        .map(|r| format_route_line(r, t.short_party()))
        .collect();
    let (roster_header, roster_lines, roster_omitted) = build_roster_section(bundle, t);
    BriefParts {
        title: title.to_owned(),
        danger_lines: danger_lines.to_vec(),
        assets: assets.to_owned(),
        buildings: t.show_buildings().then(|| build_buildings_line(snap)),
        roster_header,
        roster_lines,
        roster_omitted,
        coach: build_coach_line(snap, t),
        checklist: Some(build_checklist_line(bundle, t)),
        routes_header: "路线Top3：\n".to_owned(),
        route_rank1,
        extra_routes,
        reminder: build_reminder_line(bundle, t.reminder_chars()),
        footer: BRIEF_FOOTER.to_owned(),
    }
}

fn build_title_line(bundle: &AdvisorBundle) -> String {
    let snap = &bundle.snapshot;
    let mode = game_mode_zh(&snap.game_mode);
    let raid = if snap.in_raid { "地牢中" } else { "城镇" };
    let risk = risk_mode_zh(bundle.plan_state.risk_mode);
    let ev = snap
        .town_event
        .as_ref()
        .map(|e| format!(" 事件:{}", truncate_chars(town_event_label(&e.id, &e.name_zh), 10)))
        .unwrap_or_default();
    format!("# {}·第{}周({mode}|{raid}|{risk}){ev}\n", non_empty(&snap.estate_name, "庄园"), snap.week)
}

fn collect_danger_lines(bundle: &AdvisorBundle) -> Vec<String> {
    bundle
        .unified_warnings()
        .into_iter()
        .filter(|w| warning_severity_rank(&w.severity) == 0)
        .map(|w| format!("[高危]{}\n", w.message.trim()))
        .collect()
}

fn build_assets_line(bundle: &AdvisorBundle) -> String {
    let w = &bundle.snapshot.wallet;
    let b = &bundle.plan_state.plan.budget_summary;
    let stage = non_empty(&b.fiscal_stage_zh, "预算");
    format!(
        "资产：{}金 {}雕{}画{}契{}纹|{stage} 花{}剩{}\n",
        w.gold, w.bust, w.portrait, w.deed, w.crest, b.planned_spend, b.remaining_gold
    )
}

fn build_buildings_line(snap: &SaveSnapshot) -> String {
    let (mut open, mut closed) = (0usize, 0usize);
    for b in &snap.buildings {
        if !matches!(b.id.as_str(), "arena" | "circus" | "graveyard" | "statue") {
            if b.unlocked { open += 1; } else { closed += 1; }
        }
    }
    let levels = format_dungeon_levels(&snap.dungeon_levels);
    if levels.is_empty() {
        format!("建筑：开{open}未{closed}\n")
    } else {
        format!("建筑：开{open}未{closed}|区级:{levels}\n")
    }
}

fn build_roster_section(bundle: &AdvisorBundle, t: FlexTier) -> (String, Vec<String>, Option<String>) {
    let living = bundle.living_heroes();
    if living.len() <= t.full_roster_max() {
        let lines = living.iter().map(|h| format_hero_line(h, bundle, t.hero_name_chars(), t.compact_hero())).collect();
        (format!("名册({})：\n", living.len()), lines, None)
    } else {
        let header = format_large_roster_header(&living);
        let focus = select_focus_heroes(bundle, &living, t.focus_heroes());
        let lines = focus.iter().map(|h| format_hero_line(h, bundle, t.hero_name_chars(), t.compact_hero())).collect();
        let omit_n = living.len().saturating_sub(focus.len());
        let omitted = (omit_n > 0).then(|| format!("…余{omit_n}人见 inspect roster\n"));
        (header, lines, omitted)
    }
}

fn build_coach_line(snap: &SaveSnapshot, t: FlexTier) -> Option<String> {
    if !t.show_coach() || snap.stage_coach_recruits.is_empty() {
        return None;
    }
    let n = snap.stage_coach_recruits.len();
    if t.coach_names() == 0 {
        return Some(format!("马车：待招{n}人\n"));
    }
    let items: Vec<String> = snap.stage_coach_recruits.iter().take(t.coach_names())
        .map(|r| format!("#{}{}[{}]", r.guid, truncate_chars(&r.name, 5), class_short_zh(&r.hero_class, &r.class_name_zh)))
        .collect();
    Some(format!("马车({n})：{}\n", items.join(" ")))
}

fn build_checklist_line(bundle: &AdvisorBundle, t: FlexTier) -> String {
    let list = &bundle.plan_state.plan.checklist;
    let done = list.iter().filter(|i| i.completed).count();
    let pending: Vec<&ChecklistItem> = list.iter().filter(|i| !i.completed).collect();
    if pending.is_empty() {
        return format!("待办({done}/{})：本周待办已全部完成 ✅\n", list.len());
    }
    let town: Vec<&ChecklistItem> = pending.iter().copied()
        .filter(|i| !matches!(i.matcher, ChecklistMatcher::EmbarkQuest { .. })).collect();
    let src = if town.is_empty() { &pending } else { &town };
    let tokens = compact_checklist_tokens(src, &bundle.snapshot, t);
    format!("待办({done}/{})：{}\n", list.len(), tokens.join(" "))
}

fn compact_checklist_tokens(items: &[&ChecklistItem], snap: &SaveSnapshot, t: FlexTier) -> Vec<String> {
    let mut tokens = Vec::new();
    let mut bldgs = Vec::new();
    for &item in items {
        if let ChecklistMatcher::BuildingUpgrade { .. } = item.matcher {
            let tail = item.title.split_once('：').map_or(item.title.as_str(), |(_, r)| r);
            let name = tail.split('（').next().unwrap_or(tail).trim()
                .replace("驿站马车网络", "马车网络").replace("英雄兵舍", "兵舍");
            bldgs.push(name);
            continue;
        }
        if !bldgs.is_empty() {
            tokens.push(format!("升:{}", bldgs.join("/")));
            bldgs.clear();
        }
        if tokens.len() >= t.max_checklist() {
            break;
        }
        tokens.push(format_checklist_token(item, snap, t.checklist_chars()));
    }
    if !bldgs.is_empty() && tokens.len() < t.max_checklist() {
        tokens.push(format!("升:{}", bldgs.join("/")));
    }
    tokens.truncate(t.max_checklist());
    tokens
}

fn format_checklist_token(item: &ChecklistItem, snap: &SaveSnapshot, max_c: usize) -> String {
    let cost = if item.cost_gold > 0 { item.cost_gold.to_string() } else { String::new() };
    match &item.matcher {
        ChecklistMatcher::RecruitHero { .. } => {
            let raw = item.title.trim();
            let rest = raw.strip_prefix("从驿站马车招募：").or_else(|| raw.strip_prefix("从驿站马车招募 ")).unwrap_or(raw);
            format!("招:{}", truncate_chars(rest.split('（').next().unwrap_or(rest).trim(), 5))
        }
        ChecklistMatcher::StressRelief { guid, .. } => {
            let aff = snap.roster.iter().find(|h| h.guid == *guid).is_some_and(dd1_model::HeroSnapshot::has_affliction);
            let tag = if aff { "解折" } else { "减压" };
            let place = extract_recommended_place(&item.title);
            if place.is_empty() { truncate_chars(&format!("#{guid}{tag}{cost}"), max_c) } else { format!("#{guid}{place}{tag}{cost}") }
        }
        ChecklistMatcher::SanitariumTreatment { guid, expected_activity } => {
            let tag = if expected_activity.as_deref() == Some("disease_treatment") || item.title.contains('病') { "治病" } else { "洗癖" };
            format!("#{guid}{tag}{cost}")
        }
        ChecklistMatcher::LockQuirk { guid, .. } => format!("#{guid}锁癖{cost}"),
        _ => compact_generic_title(&item.title, max_c),
    }
}

fn extract_recommended_place(title: &str) -> &str {
    if let Some((_, after)) = title.split_once("推荐") {
        if let Some((room, _)) = after.split_once('）') {
            return room.trim();
        }
    }
    if title.contains("教堂") { "教堂" } else if title.contains("酒馆") { "酒馆" } else { "" }
}

fn compact_generic_title(title: &str, max_chars: usize) -> String {
    let t = title.trim();
    let short = t.strip_prefix("购买游牧民货车饰品：").or_else(|| t.strip_prefix("在游牧民货车购买 "))
        .map(|r| format!("买饰:{r}"))
        .or_else(|| t.strip_prefix("升级 ").map(|r| format!("升:{r}")))
        .or_else(|| t.strip_prefix("解雇 ").map(|r| format!("辞:{r}")))
        .or_else(|| t.strip_prefix("前往 ").map(|r| format!("出征:{r}")))
        .or_else(|| t.strip_prefix("为 ").map(str::to_owned))
        .unwrap_or_else(|| t.to_owned());
    truncate_chars(&short, max_chars)
}

fn format_route_line(rec: &QuestRecommendation, short_party: bool) -> String {
    let mut members = rec.party.clone();
    members.sort_by(|a, b| b.position.cmp(&a.position));
    let party: Vec<String> = members.iter()
        .map(|m| if short_party { class_short_zh(&m.hero_class, &m.class_name_zh) } else { m.class_name_zh.clone() })
        .collect();
    let meta = format!("{}·{}·{}", difficulty_zh(rec.difficulty), length_zh(rec.length), quest_type_short_zh(&rec.quest_type));
    let role = strategy_role_short_zh(&rec.strategy_role, &rec.strategy_label_zh);
    let pm = &rec.physics_metrics;
    format!(
        "{}.[{role}]#{}{}({meta}) 先{:.0}% 折{:.0}% 门{:.0}% 赚{} {}\n",
        rec.rank, rec.quest_index, rec.dungeon_name_zh,
        pm.t1_suppression_pct, pm.affliction_risk_pct, pm.deaths_door_risk_pct,
        format_cashflow_short(pm.expected_net_cashflow), party.join("/")
    )
}

fn build_reminder_line(bundle: &AdvisorBundle, max_chars: usize) -> Option<String> {
    if max_chars == 0 {
        return None;
    }
    let mut notes = Vec::new();
    for w in bundle.plan_only_warnings() {
        if warning_severity_rank(&w.severity) != 0 && notes.is_empty() {
            notes.push(truncate_chars(w.message.trim(), max_chars));
        }
    }
    if notes.is_empty() {
        let mut horizon: Vec<_> = bundle.plan_state.plan.hamlet_advice.horizon_warnings.iter().collect();
        horizon.sort_by_key(|w| warning_severity_rank(&w.severity));
        if let Some(first) = horizon.first() {
            notes.push(truncate_chars(first.title.trim(), max_chars));
        }
    }
    if !bundle.snapshot.unknown_fields.is_empty() {
        notes.push(format!("未知字段{}", bundle.snapshot.unknown_fields.len()));
    }
    (!notes.is_empty()).then(|| format!("提醒：{}\n", notes.join("；")))
}
