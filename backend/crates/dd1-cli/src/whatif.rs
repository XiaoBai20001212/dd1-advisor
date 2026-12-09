use crate::{RiskArg, TorchArg};
use anyhow::{anyhow, bail, Result};
use clap::Args;
use dd1_model::{
    CalcResponse, HypotheticalExchange, PlanState, SaveSnapshot, ScenarioConstraints,
    TorchStrategy, SCHEMA_VERSION,
};
use dd1_server::{
    compute_simulation_delta, decide_recalculation, load_history, load_plan_state_with_stamp,
    load_snapshot_resilient_with_mode, risk_mode_zh, AdvisorBundle, AdvisorRuntime,
    PlanValidationContext, SimulationDelta,
};
use std::collections::BTreeMap;
use std::sync::Arc;

/// Hard upper bound for default `dd1-cli whatif` compact Chinese Delta output.
pub(crate) const WHATIF_MAX_CHARS: usize = 450;

#[derive(Debug, Args)]
pub(crate) struct WhatIfArgs {
    #[arg(long, help = "锁定指定副本编号")] pub quest: Option<u32>,
    #[arg(long = "pin", help = "锁定出征英雄 GUID（可重复）")] pub pin_heroes: Vec<u32>,
    #[arg(long = "ban", help = "排除出征英雄 GUID（可重复）")] pub ban_heroes: Vec<u32>,
    #[arg(long = "keep", help = "禁止解雇英雄 GUID（可重复）")] pub keep_heroes: Vec<u32>,
    #[arg(long, value_enum, help = "光照策略（radiant | dim | torchless）")] pub torch: Option<TorchArg>,
    #[arg(long, help = "出发前现金备用金下限（0 表示不留底）")] pub reserve: Option<u32>,
    #[arg(long = "pin-action", help = "强制执行的城镇动作 ID（可重复）")] pub pin_actions: Vec<String>,
    #[arg(long = "ban-action", help = "暂缓/禁止执行的城镇动作 ID（可重复）")] pub ban_actions: Vec<String>,
    #[arg(long = "exchange", help = "模拟传家宝兑换 <from:to:count>（可重复）")] pub exchanges: Vec<String>,
    #[arg(long = "embark-as-is", help = "跳过本周所有非强制城镇花销")] pub embark_as_is: bool,
    #[arg(long, value_enum, help = "风险风格（steady 保守 | balanced 标准 | bold 激进）")] pub risk: Option<RiskArg>,
    #[arg(long, help = "校验指纹与非地牢态后覆写本周锁定计划")] pub commit: bool,
    #[arg(long, help = "以 JSON 格式输出完整结果")] pub json: bool,
}

pub(crate) fn cmd_whatif(runtime: &AdvisorRuntime, args: &WhatIfArgs) -> Result<()> {
    let constraints = build_constraints(args)?;
    let risk = args.risk.map(Into::into);
    if args.commit {
        let base = load_readonly_bundle(runtime, false)?;
        let req_est = !base.snapshot.in_raid || base.snapshot.week > 1;
        let committed = runtime.commit_plan_with_constraints(
            Arc::clone(&base.gamedata), &base.save_fingerprint, risk, &constraints, req_est,
        )?;
        let base_plan = if base.plan_state.plan.plan_id.is_empty() { &committed.plan_state.plan } else { &base.plan_state.plan };
        let delta = compute_simulation_delta(
            base_plan, &committed.plan_state.plan, &constraints,
            &base_plan.checklist, &committed.plan_state.plan.checklist,
        );
        if args.json {
            println!("{}", serde_json::to_string_pretty(&serde_json::json!({
                "committed": true, "schema_version": SCHEMA_VERSION,
                "plan_state": committed.plan_state, "delta": delta,
            }))?);
        } else {
            let head = format!("# 已锁定第{}周计划[{}] ({})\n", committed.plan_state.week, risk_mode_zh(committed.plan_state.risk_mode), committed.plan_state.plan.plan_id);
            print!("{}", render_delta_report(&head, &committed.snapshot, &committed.plan_state.plan, &constraints, &delta, true));
        }
        return Ok(());
    }
    let base = load_readonly_bundle(runtime, true)?;
    let sim = runtime.simulate_once(&base, risk, &constraints)?;
    if args.json {
        println!("{}", serde_json::to_string_pretty(&sim)?);
    } else {
        let head = format!("# 试算预览(未写盘)·第{}周[{}] ({}ms)\n", sim.simulated_plan.week, risk_mode_zh(sim.risk_mode), sim.elapsed_ms);
        print!("{}", render_delta_report(&head, &base.snapshot, &sim.simulated_plan, &sim.constraints, &sim.delta, false));
    }
    Ok(())
}

fn build_constraints(args: &WhatIfArgs) -> Result<ScenarioConstraints> {
    let mut exchanges = Vec::with_capacity(args.exchanges.len());
    for raw in &args.exchanges {
        let parts: Vec<&str> = raw.trim().split(':').collect();
        if parts.len() != 3 {
            bail!("--exchange 参数格式须为 <from:to:count>（如 crest:deed:2），收到：`{raw}`");
        }
        let count = parts[2].trim().parse::<u32>()
            .map_err(|_| anyhow!("--exchange 兑换次数须为正整数，收到：`{raw}`"))?;
        exchanges.push(HypotheticalExchange {
            from_type: parts[0].trim().to_ascii_lowercase(),
            to_type: parts[1].trim().to_ascii_lowercase(),
            count,
        });
    }
    let c = ScenarioConstraints {
        pin_quest_index: args.quest, pin_heroes: args.pin_heroes.clone(),
        ban_heroes: args.ban_heroes.clone(), keep_heroes: args.keep_heroes.clone(),
        torch_strategy: args.torch.map(Into::into), gold_reserve_floor: args.reserve,
        pin_actions: args.pin_actions.clone(), ban_actions: args.ban_actions.clone(),
        hypothetical_exchanges: exchanges, amortization_weeks: None,
        skip_town_spending: args.embark_as_is,
    }
    .normalized();
    c.validate().map_err(|msg| anyhow!("{msg}"))?;
    Ok(c)
}

fn load_readonly_bundle(runtime: &AdvisorRuntime, compute_missing_base: bool) -> Result<AdvisorBundle> {
    let cfg = runtime.config();
    let gamedata = Arc::new(runtime.scan_gamedata(false)?.gamedata);
    let save_dir = cfg.require_save_dir()?;
    let history = load_history(&cfg.history_dir())?;
    let (snapshot, save_fp) =
        load_snapshot_resilient_with_mode(save_dir, &gamedata, history.iter().any(|h| h.week > 1))?;
    let ctx = PlanValidationContext {
        week: snapshot.week, profile_key: &cfg.profile_key,
        game_fingerprint: &gamedata.game_fingerprint, in_raid: snapshot.in_raid,
        requested_risk: None, force_replan: false,
    };
    let (plan_state, stamp, hit) = match load_plan_state_with_stamp(&cfg.plan_state_path()) {
        Some((mut state, st)) if decide_recalculation(Some(&state), &ctx).is_none() => {
            state.refresh_checklist(&snapshot);
            (state, st, true)
        }
        _ => (PlanState {
            schema_version: SCHEMA_VERSION, week: snapshot.week, risk_mode: cfg.risk_preference,
            locked_at: String::new(), last_synced_at: String::new(), save_fingerprint: save_fp.clone(),
            profile_key: cfg.profile_key.clone(), game_fingerprint: gamedata.game_fingerprint.clone(),
            planned_in_raid: snapshot.in_raid, active_constraints: None, plan_stale_reason: None,
            manual_overrides: BTreeMap::new(),
            plan: CalcResponse {
                schema_version: SCHEMA_VERSION, week: snapshot.week, plan_id: String::new(),
                generated_at: String::new(), budget_summary: Default::default(), checklist: Vec::new(),
                quest_recommendations: Vec::new(), hamlet_advice: Default::default(),
                hero_quirk_highlights: BTreeMap::new(), warnings: Vec::new(),
            },
        }, None, false),
    };
    let mut bundle = AdvisorBundle {
        config: cfg.clone(), gamedata, snapshot, save_fingerprint: save_fp,
        plan_state, plan_state_stamp: stamp, history,
        last_sync_recalculated: false, last_sync_reason: "whatif_readonly".to_owned(),
    };
    if !hit && compute_missing_base {
        let base_sim = runtime.simulate_once(&bundle, Some(cfg.risk_preference), &ScenarioConstraints::default())?;
        bundle.plan_state.plan = base_sim.simulated_plan;
        bundle.plan_state.risk_mode = base_sim.risk_mode;
    }
    Ok(bundle)
}

fn render_delta_report(
    head: &str, snap: &SaveSnapshot, sim_plan: &CalcResponse,
    c: &ScenarioConstraints, d: &SimulationDelta, committed: bool,
) -> String {
    let cond = format_conditions(c);
    let route = sim_plan.quest_recommendations.first().map_or_else(
        || "路线：无推荐副本\n".to_owned(),
        |r| format!("路线：#{}{} | 补给:{}\n", r.quest_index, r.dungeon_name_zh, tier_zh(&r.recommended_provision_tier)),
    );
    let metrics = format!(
        "指标：首轮压制 {} | 折磨风险 {} | 死门风险 {} | 预计净赚 {}\n",
        fmt_pct(d.t1_suppression_base, d.t1_suppression_sim, d.t1_suppression_delta),
        fmt_pct(d.affliction_risk_base, d.affliction_risk_sim, d.affliction_risk_delta),
        fmt_pct(d.deaths_door_risk_base, d.deaths_door_risk_sim, d.deaths_door_risk_delta),
        fmt_gold(d.expected_net_cashflow_base, d.expected_net_cashflow_sim, d.expected_net_cashflow_delta),
    );
    let budget = format!(
        "预算：支出 {}→{}({:+}金) | 结余 {}→{}({:+}金)\n",
        d.planned_spend_base, d.planned_spend_sim, d.planned_spend_delta,
        d.remaining_gold_base, d.remaining_gold_sim, d.remaining_gold_delta
    );
    let party = format_party_delta(snap, &d.party_added_guids, &d.party_removed_guids);
    let warn = d.zero_reserve_warning_zh.as_ref().map(|w| format!("警示：{w}\n")).unwrap_or_default();
    let hint = if committed { "" } else { "提示：确认覆写本周计划请追加 --commit\n" };
    for (lim, show_sum) in [(22usize, true), (12, false), (6, false), (0, false)] {
        let town = format_town_delta(d, lim);
        let sum = if show_sum && !d.summary_zh.trim().is_empty() { format!("摘要：{}\n", cut(&d.summary_zh, 46)) } else { String::new() };
        let c_line = if cond.is_empty() { String::new() } else { format!("条件：{}\n", cut(&cond, if show_sum { 44 } else { 24 })) };
        let out = format!("{head}{c_line}{route}{metrics}{budget}{party}{town}{warn}{sum}{hint}");
        if out.chars().count() <= WHATIF_MAX_CHARS { return out; }
    }
    cut(&format!("{head}{route}{metrics}{budget}{party}{}{warn}{hint}", format_town_delta(d, 0)), WHATIF_MAX_CHARS)
}

fn format_conditions(c: &ScenarioConstraints) -> String {
    let mut p = Vec::new();
    let guids = |v: &[u32]| v.iter().map(|g| format!("#{g}")).collect::<Vec<_>>().join("/");
    if let Some(q) = c.pin_quest_index { p.push(format!("副本#{q}")); }
    if !c.pin_heroes.is_empty() { p.push(format!("带{}", guids(&c.pin_heroes))); }
    if !c.ban_heroes.is_empty() { p.push(format!("排{}", guids(&c.ban_heroes))); }
    if !c.keep_heroes.is_empty() { p.push(format!("留{}", guids(&c.keep_heroes))); }
    if let Some(t) = c.torch_strategy {
        p.push(format!("火把:{}", match t { TorchStrategy::Radiant => "满亮", TorchStrategy::Dim => "暗火", TorchStrategy::Torchless => "无光" }));
    }
    if let Some(r) = c.gold_reserve_floor { p.push(format!("备用金{r}")); }
    if c.skip_town_spending { p.push("跳过城镇花销".to_owned()); }
    if !c.pin_actions.is_empty() { p.push(format!("必做{}项", c.pin_actions.len())); }
    if !c.ban_actions.is_empty() { p.push(format!("不做{}项", c.ban_actions.len())); }
    if !c.hypothetical_exchanges.is_empty() { p.push(format!("换传家宝{}次", c.hypothetical_exchanges.len())); }
    p.join(" ")
}

fn format_party_delta(snap: &SaveSnapshot, added: &[u32], removed: &[u32]) -> String {
    if added.is_empty() && removed.is_empty() { return "换人：无变动\n".to_owned(); }
    let label = |g: u32| snap.roster.iter().chain(snap.stage_coach_recruits.iter())
        .find(|h| h.guid == g).map_or_else(|| format!("#{g}"), |h| format!("#{g}{}", cut(&h.name, 5)));
    let mut segs = Vec::new();
    if !added.is_empty() { segs.push(format!("+{}", added.iter().map(|&g| label(g)).collect::<Vec<_>>().join("/"))); }
    if !removed.is_empty() { segs.push(format!("-{}", removed.iter().map(|&g| label(g)).collect::<Vec<_>>().join("/"))); }
    format!("换人：{}\n", segs.join(" "))
}

fn format_town_delta(d: &SimulationDelta, lim: usize) -> String {
    if d.town_actions_unchanged { return "城镇：与主推一致\n".to_owned(); }
    let grp = |tag: &str, titles: Vec<&str>| if lim > 0 {
        format!("{tag}{}项({})", titles.len(), titles.iter().take(2).map(|t| cut(t, lim)).collect::<Vec<_>>().join("、"))
    } else { format!("{tag}{}项", titles.len()) };
    let mut parts = Vec::new();
    if !d.added_actions.is_empty() { parts.push(grp("新增", d.added_actions.iter().map(|a| a.title_zh.as_str()).collect())); }
    if !d.crowded_out_actions.is_empty() { parts.push(grp("暂缓", d.crowded_out_actions.iter().map(|a| a.title_zh.as_str()).collect())); }
    format!("城镇：{}\n", parts.join("；"))
}

fn fmt_pct(b: Option<f64>, s: Option<f64>, d: Option<f64>) -> String {
    match (b, s, d) { (Some(bv), Some(sv), Some(dv)) => format!("{bv:.0}%→{sv:.0}%({dv:+.0}%)"), (None, Some(sv), _) => format!("{sv:.0}%"), _ => "无".to_owned() }
}

fn fmt_gold(b: Option<i32>, s: Option<i32>, d: Option<i32>) -> String {
    match (b, s, d) { (Some(bv), Some(sv), Some(dv)) => format!("{bv:+}→{sv:+}({dv:+}金)"), (None, Some(sv), _) => format!("{sv:+}金"), _ => "无".to_owned() }
}

fn tier_zh(tier: &str) -> &'static str {
    match tier.trim().to_ascii_lowercase().as_str() { "budget" => "省钱", "fallback" => "应急零补给", _ => "带足" }
}

fn cut(s: &str, max_c: usize) -> String {
    let t = s.trim();
    if t.chars().count() <= max_c { return t.to_owned(); }
    format!("{}…", t.chars().take(max_c.saturating_sub(1)).collect::<String>())
}
