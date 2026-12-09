"""Step 1+2 quest optimizer coordinator and Rank 1-3 Pareto recommendation binder."""

from __future__ import annotations

from dataclasses import dataclass

from dd1_calc.boss_rules import detect_boss_profile
from dd1_calc.combat_encounters import EncounterPool, build_encounter_pool
from dd1_calc.combat_expedition import (
    STRATEGY_LABELS_ZH, ExpeditionSimResult, ParetoCandidateInput,
    derive_risk_level_from_metrics, is_high_risk_candidate, select_pareto_candidates,
)
from dd1_calc.combat_threats import resolve_dungeon_threat
from dd1_calc.cpsat_trinkets import detect_expandable_roster_delta
from dd1_calc.econ_models import (
    DEFAULT_AMORTIZATION_WEEKS, EconSolveResult, RouteEconCandidate, WhatIfConflictError,
)
from dd1_calc.econ_pricing import TownEventModifiers, extract_town_event_modifiers
from dd1_calc.econ_valuation import compute_campaign_deadline_state, hero_keep_net_value
from dd1_calc.gamedata import GameData
from dd1_calc.models import (
    QuestRecommendation, QuestSnapshot, RiskMode, SaveSnapshot, ScenarioConstraints,
    TorchStrategy, WarningItem, torch_level_for,
)
from dd1_calc.optimizer_cpsat import _solve_topk_internal
from dd1_calc.optimizer_route import (
    ELIGIBLE_STATUSES, RouteCandidateBundle as RouteCandidateBundle, apply_skip_town_step1_bans,
    build_candidates, bundle_to_rec, count_available_dd_trinkets, estimate_quest_assets_value,
    evaluate_party_candidate, expand_econ_candidates, owned_trinket_counts, top_route_warnings,
)
from dd1_calc.optimizer_tiers import (
    apply_tier_delta_to_metrics, available_provision_gold, prune_large_candidates,
    resolve_alt_provision_tier,
)
from dd1_calc.scoring import score_quest_rewards

_TOWN_LOCK_PREFIXES = ("stress_relief:", "sanitarium_quirk:", "sanitarium_disease:", "lock_quirk:", "dismiss:")


@dataclass
class _OptCtx:
    snap: SaveSnapshot
    gd: GameData
    risk_mode: RiskMode
    seed: int
    step1_c: ScenarioConstraints | None
    torch_strat: TorchStrategy
    torch_lv: float
    events: TownEventModifiers
    kappa_death: float
    w_life: float
    keep_set: set[int]
    owned: dict[str, int]
    owned_classes: set[str]
    dd_avail: int
    guild_un: bool
    cap_delta: int
    rehab_need: dict[int, float]
    ban_g: set[int]
    c_sig: str
    topk_cache: dict[object, list[object]]
    sim_cache: dict[object, ExpeditionSimResult]
    pool_cache: dict[tuple[str, int, str], EncounterPool]
    l2_cache: dict[object, dict[str, tuple[int, float, bool]]]


def _prepare_step1_constraints(norm_c: ScenarioConstraints | None) -> ScenarioConstraints | None:
    """Exclude heroes locked into town facilities or dismissal by pin_actions from Step 1 embark pool."""
    if norm_c is None or not norm_c.pin_actions:
        return norm_c
    locked = {
        int(parts[1]) for aid in norm_c.pin_actions
        if aid.startswith(_TOWN_LOCK_PREFIXES) and len(parts := aid.split(":")) >= 2 and parts[1].isdigit()
    }
    if not locked:
        return norm_c
    if overlap := sorted(set(norm_c.pin_heroes) & locked):
        msg = f"约束冲突：英雄 #{overlap[0]} 同时被锁定出征与强制安排进城镇设施/解雇，无法同一周兼顾。"
        raise WhatIfConflictError(msg, [msg])
    return norm_c.model_copy(update={"ban_heroes": sorted(set(norm_c.ban_heroes) | locked)})


def _compute_rehab_needs(
    snapshot: SaveSnapshot, gamedata: GameData, w_life: float, events: TownEventModifiers
) -> dict[int, float]:
    san_unlocked = any(b.id == "sanitarium" and b.unlocked for b in snapshot.buildings)
    rehab: dict[int, float] = {}
    for h in snapshot.roster:
        if h.status.lower() not in ELIGIBLE_STATUSES:
            continue
        nk = hero_keep_net_value(h, snapshot, gamedata, w_life=w_life, events=events)
        has_klepto = any(bool(gamedata.quirks.get(q.id) and gamedata.quirks[q.id].keep_loot) for q in h.quirks)
        if h.is_afflicted():
            rv = 1300.0 + min(800.0, max(0.0, nk) * 0.25)
        elif h.stress >= 75.0:
            rv = (750.0 + min(1200.0, max(0.0, nk) * 0.45) + (550.0 if has_klepto else 0.0)) if nk > 0.0 else 250.0
        else:
            rv = 0.0
        if san_unlocked:
            neg_q = [q for q in h.quirks if not q.is_positive and not q.is_disease]
            if any(q.is_disease for q in h.quirks) or any(q.is_locked for q in neg_q) or has_klepto or len(neg_q) >= 2:
                rv += 650.0
        if rv > 0.0:
            rehab[h.guid] = rv
    return rehab


def _bundle_is_high_risk(b: RouteCandidateBundle, tier: str = "steady") -> bool:
    pm, eff_risk = b.physics_metrics, b.risk_level
    if tier != "steady" and (delta := b.tier_deltas.get(tier)) is not None:
        pm = apply_tier_delta_to_metrics(pm, delta)
        eff_risk = "high" if (b.has_afflicted or (b.is_boss and not b.boss_checks_passed)) else derive_risk_level_from_metrics(pm)
    return is_high_risk_candidate(eff_risk, pm.affliction_risk_pct, pm.deaths_door_risk_pct, b.has_afflicted)


def _is_push_quest(b: RouteCandidateBundle) -> bool:
    return b.is_boss or b.quest.quest_type.lower() == "kill_boss" or b.quest.length >= 2


def _honest_role_for(
    b: RouteCandidateBundle, desired: str, used_roles: set[str], tier: str = "steady"
) -> str:
    """Enforce R5-03: never assign steady_progress or cash_or_recovery to high-risk routes."""
    if not _bundle_is_high_risk(b, tier) or desired not in ("steady_progress", "cash_or_recovery"):
        return desired
    prefs = (
        ("cautious_transition", "high_risk_recovery", "high_reward_push")
        if desired == "steady_progress"
        else ("high_risk_recovery", "high_reward_push", "cautious_transition")
    )
    return next((r for r in prefs if r not in used_roles), prefs[0])


def _resolve_rank1_role(
    rank1: RouteCandidateBundle, alt_source: list[RouteCandidateBundle], risk_mode: RiskMode, tier: str
) -> str:
    """Deterministically assign Rank #1 role from objective quest physics & risk level (R5-03)."""
    is_hr = _bundle_is_high_risk(rank1, tier)
    is_push = _is_push_quest(rank1)
    has_higher_push_alt = any(_is_push_quest(b) and b.quest.index != rank1.quest.index for b in alt_source)
    if is_hr:
        if is_push:
            return "high_reward_push"
        if has_higher_push_alt or risk_mode != "bold":
            return "cautious_transition"
        r1_val = rank1.assets_value + rank1.heirloom_value + rank1.physics_metrics.expected_net_cashflow
        max_val = max(
            (b.assets_value + b.heirloom_value + b.physics_metrics.expected_net_cashflow for b in alt_source),
            default=r1_val,
        )
        return "high_reward_push" if r1_val >= max_val - 1e-6 else "cautious_transition"
    if rank1.is_boss or rank1.quest.quest_type.lower() == "kill_boss" or (risk_mode == "bold" and (is_push or rank1.strategy_role == "high_reward_push")):
        return "high_reward_push"
    return "cash_or_recovery" if rank1.strategy_role == "cash_or_recovery" else "steady_progress"


def _role_sort_key(b: RouteCandidateBundle, desired: str) -> tuple[object, ...]:
    """Objective per-role ranking key for Rank #2/#3 candidates (free of cross-role utility drift)."""
    pm = b.physics_metrics
    tot = b.assets_value + b.heirloom_value + pm.expected_net_cashflow
    if desired == "high_reward_push":
        return (b.has_afflicted, not _is_push_quest(b), -tot, pm.deaths_door_risk_pct, b.base_route_id)
    if desired == "cautious_transition":
        return (b.has_afflicted, _is_push_quest(b), -(tot - b.tail_loss), pm.deaths_door_risk_pct, b.base_route_id)
    if desired == "cash_or_recovery":
        return (b.has_afflicted, -(pm.expected_net_cashflow - b.tail_loss), -tot, pm.deaths_door_risk_pct, b.base_route_id)
    if desired == "high_risk_recovery":
        return (b.has_afflicted, -(tot - b.tail_loss), pm.deaths_door_risk_pct, b.base_route_id)
    return (b.has_afflicted, -(tot - b.tail_loss), pm.affliction_risk_pct, pm.deaths_door_risk_pct, b.base_route_id)


def _ensure_quest_diversity(
    selected: list[RouteCandidateBundle], all_bundles: list[RouteCandidateBundle]
) -> list[RouteCandidateBundle]:
    """Ensure distinct eligible quests remain represented without pulling afflicted squads unnecessarily."""
    out, seen_ids = list(selected), {b.base_route_id for b in selected}
    passing = [b for b in all_bundles if (not b.is_boss) or b.boss_checks_passed]
    clean = [b for b in passing if not b.has_afflicted] or passing
    by_q: dict[int, list[RouteCandidateBundle]] = {}
    for b in clean:
        by_q.setdefault(b.quest.index, []).append(b)
    for q_idx in sorted(by_q):
        best = max(
            by_q[q_idx],
            key=lambda b: (b.physics_metrics.expected_net_cashflow + b.assets_value + b.heirloom_value - b.tail_loss, -b.physics_metrics.affliction_risk_pct),
        )
        if best.base_route_id in seen_ids:
            continue
        role = _honest_role_for(best, best.strategy_role, set())
        lbl = STRATEGY_LABELS_ZH.get(role, best.strategy_label_zh)
        out.append(RouteCandidateBundle(**{**best.__dict__, "strategy_role": role, "strategy_label_zh": lbl}))
        seen_ids.add(best.base_route_id)
    return out


def _eval_single_quest(
    quest: QuestSnapshot, ctx: _OptCtx
) -> tuple[list[RouteCandidateBundle], list[ParetoCandidateInput], list[WarningItem], list[str]]:
    threat = resolve_dungeon_threat(ctx.gd, quest.dungeon, quest.difficulty)
    cands = build_candidates(
        ctx.snap, quest, threat, ctx.gd, torch_level=ctx.torch_lv, ignore_level_cap=ctx.events.ignore_quest_level_cap
    )
    if not cands:
        msg = f"副本 #{quest.index}（{quest.id}）无符合等级上限或 Never Again 条件的可用英雄，已跳过。"
        return [], [], [WarningItem(severity="warn", code="NO_VALID_PARTY", message=msg)], [msg]
    large_roster = len(ctx.snap.roster) >= 16
    if large_roster:
        cands = prune_large_candidates(cands, quest, set(ctx.step1_c.pin_heroes) if ctx.step1_c else set(), ctx.ban_g)
    max_lv = max((c.hero.resolve_level for c in cands), default=0)
    avail_n = sum(1 for c in cands if c.hero.guid not in ctx.ban_g)
    non_aff_n = sum(1 for c in cands if c.hero.guid not in ctx.ban_g and not c.hero.is_afflicted())
    healthy_n = sum(1 for c in cands if c.hero.guid not in ctx.ban_g and not c.hero.is_afflicted() and c.hero.stress < 70.0)
    k_val = 1 if avail_n <= 4 else (2 if (large_roster or (non_aff_n <= 5 and healthy_n <= 3) or (quest.difficulty >= 5 and max_lv <= 2)) else 4)
    q_seed = ctx.seed + (sum(ord(ch) for ch in quest.dungeon) + quest.difficulty * 31) * 97
    bp = detect_boss_profile(quest)
    bp_key = bp.key if bp else ""
    is_act = "activate" in f"{quest.quest_type} {' '.join(quest.goal_ids)}".lower()
    tk_key = (
        quest.dungeon, quest.difficulty, quest.length, quest.quest_type, is_act, bp_key, k_val, ctx.cap_delta,
        ctx.c_sig, tuple((c.hero.guid, c.is_from_coach, round(c.quirk_bonus, 4)) for c in cands),
    )
    if tk_key in ctx.topk_cache:
        sels, sw = ctx.topk_cache[tk_key], []
    else:
        sels, sw = _solve_topk_internal(
            cands, quest, ctx.gd, ctx.snap, threat, ctx.risk_mode, q_seed, k_val, ctx.step1_c, ctx.torch_lv,
            roster_cap_delta=ctx.cap_delta,
        )
        if sels:
            ctx.topk_cache[tk_key] = sels
    if not sels:
        return [], [], [WarningItem(severity="warn", code="NO_VALID_PARTY", message=m) for m in sw], list(sw)
    pk = (quest.dungeon.lower().strip(), quest.difficulty, bp_key)
    if pk not in ctx.pool_cache:
        ctx.pool_cache[pk] = build_encounter_pool(ctx.gd, quest.dungeon, quest.difficulty, ctx.snap.game_mode, quest)
    _, r_detail = score_quest_rewards(quest, ctx.snap, ctx.gd, torch_level=ctx.torch_lv)
    a_val, h_val = estimate_quest_assets_value(quest, ctx.owned, ctx.gd, ctx.w_life, owned_classes=ctx.owned_classes)
    bundles, p_ins = [], []
    for c_idx, sel in enumerate(sels[:2] if large_roster else sels):
        b = evaluate_party_candidate(
            quest, c_idx, sel, ctx.snap, ctx.gd, ctx.risk_mode, ctx.torch_strat, ctx.seed,
            events=ctx.events, keep_set=ctx.keep_set, kappa_death=ctx.kappa_death, dd_avail=ctx.dd_avail,
            guild_unlocked=ctx.guild_un, reward_detail=r_detail, assets_val=a_val, heirloom_val=h_val,
            sim_cache=ctx.sim_cache, pool_override=ctx.pool_cache[pk], n_trials=48 if large_roster else None,
            l2_cache=ctx.l2_cache,
        )
        bundles.append(b)
        pg = tuple(m.hero_guid for m in b.party)
        sim_sync = ExpeditionSimResult(
            b.physics_metrics, b.sim.t1_suppression_pct, b.sim.affliction_risk_pct, b.sim.deaths_door_risk_pct,
            b.sim.expected_deaths, b.sim.retreat_prob, b.sim.expected_end_stress_by_guid,
            b.sim.expected_aff_prob_by_guid, b.sim.expected_death_prob_by_guid,
            b.sim.expected_disease_prob_by_guid, b.sim.unquantified_notes, b.risk_level,
        )
        p_ins.append(ParetoCandidateInput(
            route_id=b.base_route_id, quest_index=quest.index, quest_id=quest.id, dungeon=quest.dungeon,
            length=quest.length, difficulty=quest.difficulty, is_boss=b.is_boss, boss_checks_passed=b.boss_checks_passed,
            sim=sim_sync, reward_value=b.assets_value, heirloom_value=b.heirloom_value,
            recovery_value=sum(v for g, v in ctx.rehab_need.items() if g not in pg),
            hero_guids=pg, game_mode=ctx.snap.game_mode, week=ctx.snap.week, payload=b, has_afflicted=b.has_afflicted,
        ))
    return bundles, p_ins, [], []


def optimize_route_candidates(
    snapshot: SaveSnapshot, gamedata: GameData, risk_mode: RiskMode, seed: int,
    constraints: ScenarioConstraints | None = None,
) -> tuple[list[RouteCandidateBundle], list[RouteCandidateBundle], list[RouteEconCandidate], list[WarningItem]]:
    """Run Step 1 (Top-K with pin_quest_index short-circuit) and Step 2 (CRN + Pareto filter)."""
    norm_c = constraints.normalized() if constraints is not None else None
    step1_c = apply_skip_town_step1_bans(snapshot, gamedata, _prepare_step1_constraints(norm_c))
    if norm_c is not None and norm_c.pin_quest_index is not None:
        target_quests = [q for q in snapshot.quests if q.index == norm_c.pin_quest_index]
        if not target_quests:
            msg = f"试算指定的任务序号 #{norm_c.pin_quest_index} 不存在于当前任务列表中"
            raise WhatIfConflictError(msg, [msg])
    else:
        target_quests = sorted(snapshot.quests, key=lambda q: q.index)
    if not target_quests:
        return [], [], [], []

    t_strat: TorchStrategy = norm_c.torch_strategy if (norm_c and norm_c.torch_strategy) else "radiant"
    events = extract_town_event_modifiers(snapshot, gamedata)
    _, _, kappa_death, _ = compute_campaign_deadline_state(snapshot, gamedata)
    w_life = float(norm_c.amortization_weeks) if (norm_c and norm_c.amortization_weeks is not None) else DEFAULT_AMORTIZATION_WEEKS
    ctx = _OptCtx(
        snap=snapshot, gd=gamedata, risk_mode=risk_mode, seed=seed, step1_c=step1_c, torch_strat=t_strat,
        torch_lv=torch_level_for(t_strat), events=events, kappa_death=kappa_death, w_life=w_life,
        keep_set=set(norm_c.keep_heroes) if norm_c else set(), owned=owned_trinket_counts(snapshot),
        owned_classes={h.hero_class for h in (*snapshot.roster, *snapshot.stage_coach_recruits) if h.is_living()},
        dd_avail=count_available_dd_trinkets(snapshot),
        guild_un=any(b.id == "guild" and b.unlocked for b in snapshot.buildings),
        cap_delta=0 if (step1_c and step1_c.skip_town_spending and not any(a.startswith("building_upgrade:stage_coach.rostersize:") for a in step1_c.pin_actions)) else detect_expandable_roster_delta(snapshot, gamedata, set(step1_c.ban_actions) if step1_c else set()),
        rehab_need=_compute_rehab_needs(snapshot, gamedata, w_life, events),
        ban_g=set(step1_c.ban_heroes) if step1_c else set(),
        c_sig=step1_c.canonical_json() if step1_c is not None else "",
        topk_cache={}, sim_cache={}, pool_cache={}, l2_cache={},
    )
    all_b, p_inputs, warnings, conflicts = [], [], [], []
    for quest in target_quests:
        qb, qp, qw, qc = _eval_single_quest(quest, ctx)
        all_b.extend(qb)
        p_inputs.extend(qp)
        warnings.extend(qw)
        conflicts.extend(qc)

    has_party_c = bool(step1_c and (step1_c.pin_quest_index is not None or step1_c.pin_heroes or step1_c.ban_heroes))
    if not all_b:
        if has_party_c:
            err = "；".join(dict.fromkeys(conflicts)) or "当前试算约束下无法组建合法 4 人出征队伍"
            raise WhatIfConflictError(err, conflicts or [err])
        return [], [], [], [WarningItem(severity="danger" if w.code == "NO_VALID_PARTY" else w.severity, code=w.code, message=w.message) for w in warnings]

    pareto_sel = select_pareto_candidates(p_inputs, risk_mode=risk_mode, max_keep=12)
    sel_b = [
        RouteCandidateBundle(**{
            **ps.candidate.payload.__dict__, "strategy_role": ps.strategy_role,
            "strategy_label_zh": ps.strategy_label_zh, "utility_score": ps.utility_score,
        })
        for ps in pareto_sel
    ]
    sel_b = _ensure_quest_diversity(sel_b, all_b)
    failed_boss = sorted(
        (b for b in all_b if b.is_boss and not b.boss_checks_passed),
        key=lambda b: (-b.assets_value - b.heirloom_value, b.base_route_id),
    )
    bundles, econ_routes = expand_econ_candidates(sel_b, all_b, snapshot)
    return bundles, failed_boss, econ_routes, warnings


def finalize_recommendations(
    selected_route_id: str, bundles: list[RouteCandidateBundle], failed_boss_bundles: list[RouteCandidateBundle],
    econ_result: EconSolveResult, gamedata: GameData, risk_mode: RiskMode,
) -> tuple[list[QuestRecommendation], list[WarningItem]]:
    """Lock Step-3 r* as Rank #1 and fill Rank #2/#3 with distinct quests in honest, non-afflicted roles."""
    if not bundles or selected_route_id == "IDLE":
        return [], []
    by_base, avail_g = {b.base_route_id: b for b in bundles}, available_provision_gold(econ_result)
    base_id, _, tier = selected_route_id.rpartition(":")
    if base_id not in by_base:
        base_id, tier = bundles[0].base_route_id, "steady"
    rank1 = by_base[base_id]
    clean_pool = [b for b in bundles if not b.has_afflicted]
    alt_source = clean_pool or bundles
    r1_role = _resolve_rank1_role(rank1, alt_source, risk_mode, tier)
    warnings = top_route_warnings(rank1, tier, gamedata)
    chosen: list[tuple[RouteCandidateBundle, str, str]] = [(rank1, r1_role, tier)]
    used_roles, used_quests = {r1_role}, {rank1.quest.index}
    def _alt_t(b: RouteCandidateBundle) -> str:
        return resolve_alt_provision_tier(int(b.provisions.steady_plan.total_cost), int(b.provisions.budget_plan.total_cost), "budget" in b.tier_deltas, avail_g)

    for desired in ("steady_progress", "cash_or_recovery", "high_reward_push", "cautious_transition", "high_risk_recovery"):
        if len(chosen) >= 3 or desired in used_roles:
            continue
        pool = [
            b for b in alt_source
            if b.quest.index not in used_quests and (desired not in ("steady_progress", "cash_or_recovery") or not _bundle_is_high_risk(b, _alt_t(b)))
        ]
        if not pool:
            continue
        pool.sort(key=lambda b: _role_sort_key(b, desired))
        pick, p_tier = pool[0], _alt_t(pool[0])
        eff_role = _honest_role_for(pick, desired, used_roles, p_tier)
        if eff_role in used_roles:
            continue
        chosen.append((pick, eff_role, p_tier))
        used_roles.add(eff_role)
        used_quests.add(pick.quest.index)

    for fb in failed_boss_bundles:
        if len(chosen) >= 3:
            break
        if fb.quest.index not in used_quests and ((not clean_pool) or not fb.has_afflicted):
            fb_role = next((r for r in ("high_reward_push", "high_risk_recovery", "cautious_transition") if r not in used_roles), "high_reward_push")
            chosen.append((fb, fb_role, _alt_t(fb)))
            used_roles.add(fb_role)
            used_quests.add(fb.quest.index)
    return [bundle_to_rec(i, b, role, gamedata, tier=t) for i, (b, role, t) in enumerate(chosen[:3], start=1)], warnings


def optimize_quests(
    snapshot: SaveSnapshot, gamedata: GameData, risk_mode: RiskMode, seed: int,
    torch_strategy: TorchStrategy | None = None, constraints: ScenarioConstraints | None = None,
) -> tuple[list[QuestRecommendation], list[WarningItem]]:
    """Backward-compatible facade running Step 1+2+3 for direct optimizer callers."""
    from dd1_calc.econ_solver import build_economic_problem_from_snapshot, solve_economy

    eff_c = constraints or (ScenarioConstraints(torch_strategy=torch_strategy) if torch_strategy is not None else None)
    bundles, failed_boss, econ_routes, warns = optimize_route_candidates(snapshot, gamedata, risk_mode, seed, constraints=eff_c)
    if not bundles:
        return [], warns
    prob = build_economic_problem_from_snapshot(snapshot, gamedata, econ_routes, constraints=eff_c)
    res = solve_economy(prob, gamedata.heirloom_exchanges, risk_mode=risk_mode, constraints=eff_c)
    recs, r_warns = finalize_recommendations(res.selected_route_id, bundles, failed_boss, res, gamedata, risk_mode)
    return recs, [*warns, *r_warns]
