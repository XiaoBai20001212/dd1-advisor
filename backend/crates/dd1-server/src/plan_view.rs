use crate::config::risk_mode_zh;
use crate::labels::{
    difficulty_zh, heirloom_zh, horizon_zh, length_zh, risk_level_zh, strategy_role_label_zh,
    warning_severity_zh,
};
use crate::runtime::AdvisorBundle;
use dd1_model::{CalcResponse, ChecklistItem, ChecklistMatcher, QuestRecommendation, SaveSnapshot};
use std::collections::BTreeSet;
use std::fmt::Write as _;

/// Render a readable full weekly plan view for `dd1-cli plan`.
#[must_use]
pub fn render_plan_summary(bundle: &AdvisorBundle) -> String {
    let plan = &bundle.plan_state.plan;
    let state = &bundle.plan_state;
    let snap = &bundle.snapshot;
    let mut out = String::with_capacity(2048);

    let cache_tag = if bundle.last_sync_recalculated {
        "已重新规划"
    } else {
        "缓存命中"
    };
    let estate = if snap.estate_name.trim().is_empty() {
        "未命名庄园"
    } else {
        snap.estate_name.as_str()
    };
    let _ = writeln!(out, "# {estate} · 第{}周锁定计划 [{cache_tag}]", state.week);
    let _ = writeln!(
        out,
        "计划ID：{} | 风险：{} | 锁定时间：{} | 同步时间：{}",
        plan.plan_id,
        risk_mode_zh(state.risk_mode),
        state.locked_at,
        state.last_synced_at
    );

    let b = &plan.budget_summary;
    let stage = if b.fiscal_stage_zh.trim().is_empty() {
        String::new()
    } else {
        format!(" [{}]", b.fiscal_stage_zh)
    };
    let _ = writeln!(
        out,
        "预算{stage}：现有 {} 金 | 计划支出 {} 金（技能装备 {} / 减压疗养 {} / 货车饰品 {} / 补给 {}）| 预计结余 {} 金",
        b.starting_gold,
        b.planned_spend,
        b.breakdown.skills_gear,
        b.breakdown.sanitarium_stress,
        b.breakdown.nomad_trinkets,
        b.breakdown.provisions,
        b.remaining_gold
    );
    if !b.deferred_or_skipped.is_empty() {
        out.push_str("暂缓/放弃：");
        let notes: Vec<String> = b
            .deferred_or_skipped
            .iter()
            .take(3)
            .map(|d| format!("{}（{}）", d.title_zh, d.plain_reason_zh))
            .collect();
        let _ = writeln!(out, "{}", notes.join("；"));
    }

    write_plan_checklist(&mut out, &plan.checklist);
    write_plan_routes(&mut out, &plan.quest_recommendations);
    write_plan_hamlet_notes(&mut out, bundle);
    out
}

fn write_plan_checklist(out: &mut String, checklist: &[ChecklistItem]) {
    let done = checklist.iter().filter(|c| c.completed).count();
    let _ = writeln!(out, "\n## 本周待办清单（{done}/{}）", checklist.len());
    for item in checklist {
        let mark = if item.completed { "✅" } else { "⬜" };
        let cost = format_item_cost(item);
        let _ = writeln!(out, "{}. {} {}{cost}", item.priority, mark, item.title);
    }
}

fn write_plan_routes(out: &mut String, routes: &[QuestRecommendation]) {
    let _ = writeln!(out, "\n## Top 3 推荐副本与编队");
    for rec in routes.iter().take(3) {
        let pm = &rec.physics_metrics;
        let _ = writeln!(
            out,
            "{}. [{}] #{} {}（{}/{}，风险:{} | 首轮压制 {:.0}% · 折磨风险 {:.0}% · 死门风险 {:.0}% · 预计净赚 {:+}金）",
            rec.rank,
            strategy_role_label_zh(&rec.strategy_role, &rec.strategy_label_zh),
            rec.quest_index,
            rec.dungeon_name_zh,
            length_zh(rec.length),
            difficulty_zh(rec.difficulty),
            risk_level_zh(&rec.risk_level),
            pm.t1_suppression_pct,
            pm.affliction_risk_pct,
            pm.deaths_door_risk_pct,
            pm.expected_net_cashflow,
        );
        let _ = writeln!(out, "   摘要：{}", rec.summary);
        let tier_tag = match rec.recommended_provision_tier.as_str() {
            "budget" => "（推荐省钱）",
            "fallback" => "（应急零补给）",
            _ => "",
        };
        let _ = writeln!(
            out,
            "   编队(4-1)：{} | 补给：带足 {}金 / 省钱 {}金{tier_tag}",
            format_party_compact(rec),
            rec.provisions.steady_plan.total_cost,
            rec.provisions.budget_plan.total_cost
        );
    }
}

fn write_plan_hamlet_notes(out: &mut String, bundle: &AdvisorBundle) {
    let plan = &bundle.plan_state.plan;
    let advice = &plan.hamlet_advice;
    if !advice.past_trend_summary.is_empty() {
        let _ = writeln!(out, "\n## 趋势与庄园建议");
        let _ = writeln!(out, "- 趋势：{}", advice.past_trend_summary);
    }
    for rec in advice.recruits.iter().take(3) {
        let _ = writeln!(
            out,
            "- 招募 #{} {}（{}，{:.0}分）：{} — {}",
            rec.guid,
            rec.name,
            rec.class_name_zh,
            rec.score,
            rec.verdict,
            rec.reasons.join("；")
        );
    }
    for w in advice.horizon_warnings.iter().take(3) {
        let _ = writeln!(
            out,
            "- 预警 [{}]: {} — {}",
            horizon_zh(&w.horizon),
            w.title,
            w.detail
        );
    }
    let warnings = bundle.unified_warnings();
    if !warnings.is_empty() {
        let _ = writeln!(out, "\n## 系统提醒（{}）", warnings.len());
        for w in &warnings {
            let _ = writeln!(
                out,
                "- [{}] {}",
                warning_severity_zh(&w.severity),
                w.message
            );
        }
    }
}

fn format_party_compact(rec: &QuestRecommendation) -> String {
    let mut members = rec.party.clone();
    members.sort_by(|a, b| b.position.cmp(&a.position));
    members
        .iter()
        .map(|m| {
            let recruit = if m.is_recruit_from_coach { "(新)" } else { "" };
            format!("{}号{}{}[{}]", m.position, m.name, recruit, m.class_name_zh)
        })
        .collect::<Vec<_>>()
        .join(" / ")
}

fn format_item_cost(item: &ChecklistItem) -> String {
    let mut parts = Vec::new();
    if item.cost_gold > 0 {
        parts.push(format!("{}金", item.cost_gold));
    }
    for (k, v) in &item.cost_heirlooms {
        if *v > 0 {
            parts.push(format!("{v}{}", heirloom_zh(k)));
        }
    }
    if parts.is_empty() {
        String::new()
    } else {
        format!(" [{}]", parts.join("+"))
    }
}

/// Pure read-only staleness check detecting physical drift between a locked weekly town plan
/// and the live `SaveSnapshot` (never auto-replans; only surfaces a gentle notice).
#[must_use]
pub fn detect_plan_stale_reason(plan: &CalcResponse, snapshot: &SaveSnapshot) -> Option<String> {
    if snapshot.in_raid {
        return None;
    }
    let mut causes: Vec<String> = Vec::new();
    let mut missing_recruits: BTreeSet<u32> = BTreeSet::new();

    if let Some(top1) = plan.quest_recommendations.first() {
        let mut bad_heroes: Vec<String> = Vec::new();
        for member in &top1.party {
            if let Some(hero) = snapshot.roster.iter().find(|h| h.guid == member.hero_guid) {
                if !hero.is_living() {
                    bad_heroes.push(format!("{}已阵亡/离队", member.name));
                } else if hero.status == "staffed" {
                    bad_heroes.push(format!("{}已进入设施休整", member.name));
                }
            } else if member.is_recruit_from_coach {
                let in_coach = snapshot
                    .stage_coach_recruits
                    .iter()
                    .any(|r| r.guid == member.hero_guid);
                if !in_coach {
                    missing_recruits.insert(member.hero_guid);
                }
            } else {
                bad_heroes.push(format!("{}已不在名册", member.name));
            }
        }
        if !bad_heroes.is_empty() {
            causes.push(format!("原定首发{}", bad_heroes.join("、")));
        }
    }

    for item in &plan.checklist {
        if let ChecklistMatcher::RecruitHero { guid } = item.matcher {
            let in_roster = snapshot.roster.iter().any(|h| h.guid == guid);
            let in_coach = snapshot.stage_coach_recruits.iter().any(|h| h.guid == guid);
            if !in_roster && !in_coach {
                missing_recruits.insert(guid);
            }
        }
    }
    if !missing_recruits.is_empty() {
        causes.push(format!(
            "原定待招马车新人（{}人）已不在马车",
            missing_recruits.len()
        ));
    }

    let remaining_gold_cost: i64 = plan
        .checklist
        .iter()
        .filter(|item| !item.matcher.matches(snapshot))
        .map(|item| item.cost_gold.max(0))
        .sum();
    if remaining_gold_cost > snapshot.wallet.gold {
        causes.push(format!(
            "剩余未完成待办需 {} 金，但当前仅有 {} 金",
            remaining_gold_cost, snapshot.wallet.gold
        ));
    }

    if causes.is_empty() {
        None
    } else {
        Some(format!(
            "检测到你已自行调整人手或资金（{}），原建议已不适用，可点此按当前现状手动刷新",
            causes.join("；")
        ))
    }
}
