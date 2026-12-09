"""Post-processing, What-if ban resolution, presolve pruning, and 2-hop exchange linkage for CP-SAT."""

from __future__ import annotations

from collections import Counter, deque
from typing import Any

from ortools.sat.python import cp_model

from dd1_calc import econ_models as em
from dd1_calc.models import DeferredAction, ExchangeDependentUpgrade, NomadTrinketAdvice, WarningItem

Edge = tuple[str, int, str, int]
_STEP1_HANDLED_BAN_PREFIXES = ("unlock_skill:", "dismiss:", "recruit:")


def _warn(code: str, msg: str, severity: str = "warn") -> WarningItem:
    return WarningItem(severity=severity, code=code, message=msg)


def norm_edges(exchanges: list[Any]) -> list[Edge]:
    return [
        (str(e.from_type), int(e.from_amount), str(e.to_type), int(e.to_amount)) if hasattr(e, "from_type")
        else (str(e["from_type"]), int(e["from_amount"]), str(e["to_type"]), int(e["to_amount"]))
        for e in exchanges
    ]


def collect_disc_trees(prob: em.EconProblem) -> dict[str, tuple[str, ...]]:
    out = {k: tuple(v) for k, v in prob.discount_tree_actions.items()}
    for a in prob.actions:
        if a.kind == "building_upgrade" and a.action_id.startswith("building_upgrade:"):
            tree = a.action_id.split(":")[1]
            if tree not in prob.discount_tree_actions and a.action_id not in out.get(tree, ()):
                out[tree] = out.get(tree, ()) + (a.action_id,)
    return out


def real_action_cost(
    a: em.CandidateAction, t: int, solver: cp_model.CpSolver, f_free: dict[str, cp_model.IntVar],
    disc_trees: dict[str, tuple[str, ...]], disc_active: dict[tuple[str, int], list[cp_model.IntVar]],
) -> int:
    if t == 0 and a.action_id in f_free and solver.Value(f_free[a.action_id]) == 1:
        return 0
    bc = a.cost_gold_by_t.get(t, a.cost_gold_by_t.get(0, 0))
    step = a.discount_step_gold_by_t.get(t, 0) if a.discount_tree_id else 0
    if step <= 0:
        return bc
    n_disc = sum(
        1 for u_id in disc_trees.get(a.discount_tree_id or "", ())
        if any(solver.Value(v) == 1 for v in disc_active.get((u_id, t), ()))
    )
    return bc - step * n_disc


def resolve_whatif_bans(
    p: em.EconProblem, act_map: dict[str, em.CandidateAction], edges: list[Edge]
) -> tuple[set[str], set[tuple[str, str]], set[str], list[WarningItem]]:
    """Expand stress_relief bans (prevent room-hopping), handle exchange/route bans, warn on unknown IDs."""
    banned_t0: set[str] = {f"dismiss:{g}" for g in p.keep_heroes}
    banned_ex_t0: set[tuple[str, str]] = set()
    banned_routes: set[str] = set()
    warns: list[WarningItem] = []
    edge_pairs, route_ids = {(ft, tt) for ft, _, tt, _ in edges}, {r.route_id for r in p.routes}
    pinned_relief: dict[int, set[str]] = {}
    for aid in p.pin_actions:
        if (ao := act_map.get(aid)) and ao.kind == "stress_relief" and ao.hero_guid is not None:
            pinned_relief.setdefault(ao.hero_guid, set()).add(aid)
    for aid in p.ban_actions:
        if aid.startswith("exchange_heirloom:"):
            parts = aid.split(":")
            if len(parts) == 3 and (parts[1], parts[2]) in edge_pairs:
                banned_ex_t0.add((parts[1], parts[2]))
            else:
                warns.append(_warn("UNSUPPORTED_BAN_ACTION", f"禁止动作 {aid} 不是有效的传家宝兑换路径，已忽略。"))
        elif aid.startswith("equip_trinket:"):
            warns.append(_warn("UNSUPPORTED_BAN_ACTION", f"动作 {aid} 为配装步骤，暂不支持在经济沙盘中单独禁止。"))
        elif aid.startswith("route:"):
            if aid in route_ids:
                banned_routes.add(aid)
            else:
                warns.append(_warn("UNKNOWN_BAN_ACTION", f"禁止的路线 {aid} 不在当前候选路线中，已忽略。"))
        elif aid.startswith("stress_relief:"):
            parts = aid.split(":")
            guid = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else None
            hero_reliefs = [a.action_id for a in p.actions if a.kind == "stress_relief" and a.hero_guid == guid]
            if guid is None or (aid not in act_map and not hero_reliefs):
                warns.append(_warn("UNKNOWN_BAN_ACTION", f"禁止减压动作 {aid} 未匹配当前候选减压项，已忽略。"))
            elif len(parts) == 2:
                if guid in pinned_relief:
                    raise em.diagnose_whatif_conflict(p, act_map, edges)
                banned_t0.update(hero_reliefs)
            else:
                banned_t0.add(aid)
                if guid not in pinned_relief:
                    banned_t0.update(hero_reliefs)
        elif aid in act_map or aid.startswith(_STEP1_HANDLED_BAN_PREFIXES):
            banned_t0.add(aid)
        else:
            warns.append(_warn("UNKNOWN_BAN_ACTION", f"禁止动作 {aid} 不存在于当前可执行动作池中，未产生约束效果。"))
    return banned_t0, banned_ex_t0, banned_routes, warns


def filter_skip_town_spending_problem(
    p: em.EconProblem, raw_map: dict[str, em.CandidateAction]
) -> tuple[em.EconProblem, bool]:
    """Skip non-pinned town spending actions; keep 0-gold recruits/dismiss strictly for party needs."""
    pinned_closure: set[str] = set()
    queue: deque[str] = deque(p.pin_actions)
    while queue:
        aid = queue.popleft()
        if aid in pinned_closure:
            continue
        pinned_closure.add(aid)
        if (ao := raw_map.get(aid)) is not None:
            for pre in ao.prerequisites:
                if pre not in pinned_closure:
                    queue.append(pre)
    kept: list[em.CandidateAction] = []
    for a in p.actions:
        if a.action_id in pinned_closure:
            kept.append(a)
        elif a.kind == "recruit":
            kept.append(a.model_copy(update={"ev_once_by_t": {0: -1.0}}))
        elif a.kind == "dismiss":
            kept.append(a.model_copy(update={"ev_once_by_t": {0: -2.0}}))
    needs_heirlooms = any(a.cost_resources and 0 in a.allowed_weeks for a in kept)
    block_all_ex = (not p.hypothetical_exchanges) and (not needs_heirlooms)
    return p.model_copy(update={"actions": kept}), block_all_ex


def binding_facility_slots(p: em.EconProblem) -> set[str]:
    return {
        slot for slot, bcap in p.facility_caps.items()
        if any(
            sum(1 for a in p.actions if a.facility_slot == slot and t in a.allowed_weeks)
            > max(0, bcap - (p.facility_staffed_t0.get(slot, 0) if t == 0 else 0))
            for t in em.HORIZON_WEEKS
        )
    }


def action_gross_val(a: em.CandidateAction, t: int, lam: float, w_life: float, w_rem: float) -> float:
    we = em.effective_weeks_at(a, t, w_life, w_rem)
    ev0 = a.ev_once_by_t.get(t, a.ev_once_by_t.get(0, 0.0))
    evw = a.ev_per_wk_by_t.get(t, a.ev_per_wk_by_t.get(0, 0.0))
    tw = a.tail_per_wk_by_t.get(t, a.tail_per_wk_by_t.get(0, 0.0))
    return ev0 + (evw + lam * tw) * we + a.rare_option_val


def drop_dominated_t2_buildings(
    p: em.EconProblem, act_map: dict[str, em.CandidateAction], lam: float, w_life: float
) -> em.EconProblem:
    if any(v > 0 for v in p.future_heirlooms.get(1, {}).values()):
        return p
    memo: dict[str, bool] = {}

    def _ok(aid: str) -> bool:
        if aid in memo:
            return memo[aid]
        a = act_map.get(aid)
        c0 = a.cost_gold_by_t.get(0, 0) if a else 0
        if not a or a.kind != "building_upgrade" or 1 not in a.allowed_weeks or 2 not in a.allowed_weeks or a.cost_gold_by_t.get(1, c0) > 0 or a.cost_gold_by_t.get(2, c0) > 0:
            memo[aid] = False
            return False
        for pre in a.prerequisites:
            pa = act_map.get(pre)
            if pa is None or min(pa.allowed_weeks) > 1 or (2 in pa.allowed_weeks and not _ok(pre)):
                memo[aid] = False
                return False
        g1 = action_gross_val(a, 1, lam, w_life, p.w_remain) - em.phi_defer(a, 1)
        g2 = action_gross_val(a, 2, lam, w_life, p.w_remain) - em.phi_defer(a, 2)
        memo[aid] = (g1 - g2) > float(sum(a.cost_resources.values())) + 1e-6
        return memo[aid]

    new_acts = [a.model_copy(update={"allowed_weeks": tuple(t for t in a.allowed_weeks if t != 2)}) if _ok(a.action_id) else a for a in p.actions]
    return p.model_copy(update={"actions": new_acts})


def prune_and_break_symmetry(
    model: cp_model.CpModel, p: em.EconProblem, act_map: dict[str, em.CandidateAction],
    disc_trees: dict[str, tuple[str, ...]], x: dict[tuple[str, int], cp_model.IntVar],
    f_free: dict[str, cp_model.IntVar], active_slots: set[str], term_v: dict[str, float],
    no_arb: bool, lam: float, w_life: float, banned_t0: set[str],
) -> set[tuple[str, int]]:
    protected = (
        set(p.pin_actions) | {pre for a in p.actions for pre in a.prerequisites}
        | {u for us in disc_trees.values() for u in us}
        | {aid for r in p.routes for aid in (*[f"recruit:{g}" for g in r.coach_recruit_guids], *r.required_unlock_action_ids)}
    )
    coupled_g = (
        {g for r in p.routes for g in r.party_guids}
        | {a.hero_guid for a in p.actions if a.hero_guid is not None and (a.kind in ("dismiss", "recruit") or a.facility_slot)}
    )
    fixed_zero: set[tuple[str, int]] = set()
    groups: dict[tuple[Any, ...], list[em.CandidateAction]] = {}
    for a in p.actions:
        eff_slots = tuple(sorted((k, v) for k, v in a.facility_slot_deltas.items() if k in active_slots))
        can_prune = (
            a.action_id not in protected and a.action_id not in f_free and a.roster_cap_delta == 0
            and not eff_slots and a.kind != "dismiss" and (not a.cost_resources or no_arb)
        )
        if can_prune:
            r_fl = sum(amt * term_v.get(rk, 0.0) for rk, amt in a.cost_resources.items() if amt > 0)
            for t in a.allowed_weeks:
                vg = action_gross_val(a, t, lam, w_life, p.w_remain)
                m_disc = sum(a.discount_step_gold_by_t.get(t, 0) for u in disc_trees.get(a.discount_tree_id or "", ()) if u in act_map and min(act_map[u].allowed_weeks) <= t)
                base_g = a.cost_gold_by_t.get(t, a.cost_gold_by_t.get(0, 0))
                if vg - em.phi_defer(a, t) - max(0, base_g - m_disc) - r_fl < -1e-6:
                    model.Add(x[(a.action_id, t)] == 0)
                    fixed_zero.add((a.action_id, t))
        if a.action_id not in protected and a.action_id not in banned_t0 and a.action_id not in f_free:
            eff_g = a.hero_guid if (a.hero_guid in coupled_g) else None
            sig = (
                a.kind, eff_g, a.facility_slot, a.allowed_weeks,
                tuple(sorted(a.cost_gold_by_t.items())), tuple(sorted(a.cost_resources.items())),
                tuple(sorted(a.ev_once_by_t.items())), tuple(sorted(a.ev_per_wk_by_t.items())),
                tuple(sorted(a.tail_per_wk_by_t.items())), a.eff_weeks, a.immediate_benefit,
                a.rare_option_val, a.discount_tree_id, tuple(sorted(a.discount_step_gold_by_t.items())),
                a.prerequisites, a.roster_cap_delta, eff_slots, a.is_notable,
            )
            groups.setdefault(sig, []).append(a)
    for grp in groups.values():
        for a1, a2 in zip(grp, grp[1:]):
            model.Add(sum((3 - t) * x[(a1.action_id, t)] for t in a1.allowed_weeks) >= sum((3 - t) * x[(a2.action_id, t)] for t in a2.allowed_weeks))
    return fixed_zero


def _upgrade_dep(ao: em.CandidateAction, need: int) -> ExchangeDependentUpgrade:
    parts = ao.action_id.split(":")
    bldg, _, tree = parts[1].partition(".") if len(parts) >= 3 else ("", "", "")
    code = parts[2].lower() if len(parts) >= 3 else "a"
    mlv = int(ao.metadata.get("min_level") or (ord(code) - ord("a") + 1 if len(code) == 1 else 1))
    return ExchangeDependentUpgrade(
        building=str(ao.metadata.get("building") or bldg), tree=str(ao.metadata.get("tree") or tree),
        min_level=mlv, cost_to_type=need,
    )


def _downstream_relay_deps(
    tt: str, week_exec: list[tuple[str, int, str, int, int]],
    direct_deps: dict[str, list[ExchangeDependentUpgrade]],
) -> list[ExchangeDependentUpgrade]:
    """Propagate downstream paid building upgrades onto 2-hop relay edges so green ticks never regress."""
    out_edges: dict[str, list[tuple[str, int]]] = {}
    for ft, fa, dst, _, cnt in week_exec:
        out_edges.setdefault(ft, []).append((dst, fa * cnt))
    seen, queue = {tt}, deque([tt])
    raw_deps: dict[tuple[str, str, int], ExchangeDependentUpgrade] = {}
    while queue:
        cur = queue.popleft()
        for nxt, _ in out_edges.get(cur, ()):
            if nxt in seen:
                continue
            seen.add(nxt)
            for dep in direct_deps.get(nxt, ()):
                raw_deps.setdefault((dep.building, dep.tree, dep.min_level), dep)
            queue.append(nxt)
    if not raw_deps:
        return []
    relay_out = sum(amt for _, amt in out_edges.get(tt, ()))
    ordered = list(raw_deps.values())
    total_w = sum(d.cost_to_type for d in ordered) or len(ordered)
    assigned, scaled = 0, []
    for idx, dep in enumerate(ordered):
        if relay_out <= 0:
            share = dep.cost_to_type
        elif idx == len(ordered) - 1:
            share = max(1, relay_out - assigned)
        else:
            share = max(1, int(round(relay_out * dep.cost_to_type / total_w)))
            assigned += share
        scaled.append(ExchangeDependentUpgrade(building=dep.building, tree=dep.tree, min_level=dep.min_level, cost_to_type=share))
    return scaled


def _build_exchanges(
    prob: em.EconProblem, edges: list[Edge], acts_t: dict[int, list[str]],
    act_map: dict[str, em.CandidateAction], solver: cp_model.CpSolver,
    z: dict[tuple[int, int], cp_model.IntVar], t0_free_set: set[str],
) -> dict[int, list[em.EconExchangePlan]]:
    ex_t: dict[int, list[em.EconExchangePlan]] = {t: [] for t in em.HORIZON_WEEKS}
    for t in em.HORIZON_WEEKS:
        week_exec = [
            (ft, fa, tt, ta, int(solver.Value(z[(ei, t)])))
            for ei, (ft, fa, tt, ta) in enumerate(edges) if (ei, t) in z and int(solver.Value(z[(ei, t)])) > 0
        ]
        if not week_exec:
            continue
        direct_deps: dict[str, list[ExchangeDependentUpgrade]] = {}
        for aid in acts_t[t]:
            ao = act_map[aid]
            if ao.kind != "building_upgrade" or (t == 0 and aid in t0_free_set and ao.free_tag == "building"):
                continue
            for rk, need in ao.cost_resources.items():
                if int(need) > 0:
                    direct_deps.setdefault(rk, []).append(_upgrade_dep(ao, int(need)))
        hypo_t0 = em.merge_hypothetical_exchanges(prob.hypothetical_exchanges) if t == 0 else {}
        for ft, fa, tt, ta, cnt in week_exec:
            deps = list(direct_deps.get(tt, ())) or _downstream_relay_deps(tt, week_exec, direct_deps)
            first = deps[0] if deps else None
            dep_sum = sum(d.cost_to_type for d in deps)
            ex_amt = prob.heirlooms_start.get(tt, 0) + cnt * ta
            target_amt = max(dep_sum, ex_amt) if (t == 0 and (ft, tt) in hypo_t0) else (dep_sum or ex_amt)
            ex_t[t].append(em.EconExchangePlan(
                from_type=ft, to_type=tt, count=cnt, from_amount=fa, to_amount=ta, target_to_amount=target_amt,
                target_building=first.building if first else None, target_tree=first.tree if first else None,
                min_level=first.min_level if first else None, dependent_upgrades=deps,
            ))
    return ex_t


def _build_advice(
    prob: em.EconProblem, acts_t: dict[int, list[str]],
    disc_trees: dict[str, tuple[str, ...]], w_life: float, banned_t0: set[str],
) -> tuple[list[DeferredAction], list[NomadTrinketAdvice]]:
    t0s, action_week = set(acts_t[0]), {aid: t for t in (1, 2) for aid in acts_t[t]}
    nomad_adv: list[NomadTrinketAdvice] = []
    deferred_cands: list[tuple[int, int, str, DeferredAction]] = []
    for a in prob.actions:
        if a.kind == "nomad_trinket":
            tid = str(a.metadata.get("trinket_id") or a.action_id.partition(":")[2])
            cost, is_dup = a.cost_gold_by_t.get(0, 0), bool(a.metadata.get("is_duplicate"))
            if a.action_id in t0s:
                nomad_adv.append(NomadTrinketAdvice(trinket_id=tid, action_id=a.action_id, decision="buy", plain_reason_zh="本周货车这件饰品提升显著且较难再刷出，值得直接入手"))
            elif is_dup:
                nomad_adv.append(NomadTrinketAdvice(trinket_id=tid, action_id=a.action_id, decision="skip_low_roi", plain_reason_zh=f"游牧民货车这件饰品标价 {cost:,} 金且仓库已有同类，买了不划算"))
            elif a.is_notable:
                gross = (a.ev_per_wk_by_t.get(0, 0.0) + a.tail_per_wk_by_t.get(0, 0.0)) * w_life + a.rare_option_val
                dec = "skip_budget_focus" if gross > cost else "skip_low_roi"
                msg = "本周现金先保出征与核心整备，这件货车饰品先放弃" if dec == "skip_budget_focus" else f"标价 {cost:,} 金偏高，留钱整备队伍更划算"
                nomad_adv.append(NomadTrinketAdvice(trinket_id=tid, action_id=a.action_id, decision=dec, plain_reason_zh=msg))
        if (not a.is_notable) or (0 not in a.allowed_weeks) or (a.action_id in t0s) or (a.action_id in banned_t0) or bool(a.metadata.get("is_duplicate")):
            continue
        t_exec, cost0 = action_week.get(a.action_id), a.cost_gold_by_t.get(0, 0)
        if t_exec is not None:
            disc_ids = set(disc_trees.get(a.discount_tree_id or "", ()))
            min_disc_t = min((tau for tau in (0, 1, 2) if disc_ids & set(acts_t[tau])), default=99)
            save = a.discount_step_gold_by_t.get(t_exec, a.discount_step_gold_by_t.get(0, 0))
            if min_disc_t <= t_exec and save > 0:
                when = "下周" if t_exec == 1 else "后续"
                deferred_cands.append((0, -save, a.action_id, DeferredAction(action_id=a.action_id, title_zh=a.title_zh, decision="defer_next_week", plain_reason_zh=f"{when}升折扣后再办，可立省 {save:,} 金")))
            else:
                deferred_cands.append((1, -cost0, a.action_id, DeferredAction(action_id=a.action_id, title_zh=a.title_zh, decision="skip_budget_focus", plain_reason_zh="本周钱先集中办优先级更高的事，这项留到下周再办")))
        else:
            deferred_cands.append((2, -cost0, a.action_id, DeferredAction(action_id=a.action_id, title_zh=a.title_zh, decision="skip_low_roi", plain_reason_zh="当前花费偏高或已有替代，暂时不办更划算")))
    deferred_cands.sort(key=lambda row: (row[0], row[1], row[2]))
    return [row[3] for row in deferred_cands[:3]], nomad_adv


def extract_result(
    p: em.EconProblem, ctx: dict[str, Any], solver: cp_model.CpSolver, status: int, ms: float
) -> em.EconSolveResult:
    chosen_id = "IDLE" if solver.Value(ctx["y_idle"]) == 1 else next(r.route_id for r in p.routes if solver.Value(ctx["y"][r.route_id]) == 1)
    chosen_r, act_map = next((r for r in p.routes if r.route_id == chosen_id), None), ctx["act_map"]
    acts_t = {t: [a.action_id for a in p.actions if (a.action_id, t) in ctx["x"] and solver.Value(ctx["x"][(a.action_id, t)]) == 1] for t in em.HORIZON_WEEKS}
    gp = {t: int(solver.Value(ctx["g_pre"][t])) for t in em.HORIZON_WEEKS}
    ge = {t: int(solver.Value(ctx["g_end"][t])) for t in em.HORIZON_WEEKS}
    sl = {t: int(solver.Value(ctx["s_liq"][t])) for t in em.HORIZON_WEEKS}
    sp = {t: int(solver.Value(ctx["s_prov"][t])) for t in (1, 2)}
    t0_free = sorted(aid for aid, fvar in ctx["f_free"].items() if solver.Value(fvar) == 1)
    chosen_costs = [(a.action_id, t, int(ctx["real_cost_val"](a, t, solver))) for a in p.actions for t in a.allowed_weeks if solver.Value(ctx["x"][(a.action_id, t)]) == 1]
    t0_c = {aid: cv for aid, t, cv in chosen_costs if t == 0}
    neg = [f"{aid}@t{t}={cv}" for aid, t, cv in chosen_costs if cv < 0]
    t1_sp = sum(cv for _, t, cv in chosen_costs if t == 1)
    f_st, f_zh = em.classify_fiscal_stage(gp[0], sl[0], p.l_floor, p.future_prov_est.get(1, 0), t1_sp)
    ex_t = _build_exchanges(p, ctx["edges"], acts_t, act_map, solver, ctx["z"], set(t0_free))
    deferred, nomad_adv = _build_advice(p, acts_t, ctx["disc_trees"], ctx["w_life"], ctx["banned_t0"])
    if ctx.get("skip_town_spending"):
        skip_note = DeferredAction(
            action_id="skip_town_spending",
            title_zh="按现状直接出发（已跳过本周城镇花销）",
            decision="skip_town_spending",
            plain_reason_zh="已跳过本周非强制城镇花销，仅按当前可用金币核算补给与出征方案",
        )
        deferred = [skip_note, *deferred[:2]]
    warns = [*p.preset_warnings, *ctx["ban_warnings"]]
    if chosen_id == "IDLE" and not p.in_raid:
        warns.append(_warn("NO_VALID_PARTY", "当前无可执行出征路线，已切换为纯镇上休整规划。", "danger"))
    if sl[0] > 0 or gp[0] == 0:
        sev = "danger" if (p.gold_start < p.l_floor or gp[0] == 0) else "warn"
        warns.append(_warn("GOLD_DEFICIT", f"金币缓冲不足：出发前结余 {gp[0]:,} 金，低于下周基础补给安全垫 {p.l_floor:,} 金。", sev))
    if ctx["ov"] > 0 or (int(solver.Value(ctx["f_0"])) == 0 and any(a.kind == "recruit" for a in p.actions)):
        warns.append(_warn("ROSTER_CAP_LOCK", "名册已满编或处于超编状态，请先升级英雄兵舍或解雇冗余人手。"))
    fac0 = {act_map[aid].hero_guid for aid in acts_t[0] if act_map[aid].hero_guid is not None and act_map[aid].facility_slot}
    rc = Counter(act_map[aid].hero_guid for t in em.HORIZON_WEEKS for aid in acts_t[t] if act_map[aid].kind == "stress_relief" and act_map[aid].hero_guid is not None)
    proj_net = int(round(chosen_r.expected_raw_inflow - chosen_r.provision_gold - chosen_r.expected_repair_cost)) if chosen_r else 0
    return em.EconSolveResult(
        status_name=solver.StatusName(status), selected_route_id=chosen_id, selected_actions_by_t=acts_t,
        exchanges_by_t=ex_t, fiscal_stage=f_st, fiscal_stage_zh=f_zh, cash_buffer_target=p.l_floor,
        projected_net_cashflow=proj_net, g_pre=gp, g_end=ge, s_liq=sl, s_prov=sp,
        h_end_t2={rk: int(solver.Value(ctx["h_end"][(rk, 2)])) for rk in ctx["r_keys"]},
        terminal_v=ctx["term_v"], t0_spend=p.gold_start - gp[0], t0_action_real_costs=t0_c,
        t0_free_actions=t0_free, objective_gold=solver.ObjectiveValue() / em.CP_SCALE,
        deferred_or_skipped=deferred, nomad_trinket_advice=nomad_adv, warnings=warns, solve_ms=ms,
        party_facility_conflicts=sorted(set(chosen_r.party_guids) & fac0) if chosen_r else [],
        dup_relief_heroes=sorted(g for g, c in rc.items() if c > 1), negative_cost_actions=neg,
    )
