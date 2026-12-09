"""Multi-week unified economic CP-SAT solver (WAVE2_DESIGN.md §2.4-§2.5)."""

from __future__ import annotations

from collections import Counter
import math
import time
from typing import Any

from ortools.sat.python import cp_model

from dd1_calc import econ_models as em, econ_valuation as ev
from dd1_calc.econ_actions import (  # noqa: F401
    build_economic_actions_from_snapshot, build_economic_problem_from_snapshot,
)
from dd1_calc.econ_solver_post import (
    Edge, action_gross_val, binding_facility_slots, collect_disc_trees, drop_dominated_t2_buildings,
    extract_result, filter_skip_town_spending_problem, norm_edges, prune_and_break_symmetry,
    real_action_cost, resolve_whatif_bans,
)
from dd1_calc.models import ScenarioConstraints


def _add_discounts(
    model: cp_model.CpModel, prob: em.EconProblem, act_map: dict[str, em.CandidateAction],
    disc_trees: dict[str, tuple[str, ...]], x: dict[tuple[str, int], cp_model.IntVar],
    f_free: dict[str, cp_model.IntVar], fixed_zero: set[tuple[str, int]],
) -> tuple[dict[int, Any], Any]:
    """Exact aggregated McCormick linearization: 1 IntVar per (discount_upgrade, week)."""
    disc_vars: dict[int, list[cp_model.IntVar]] = {t: [] for t in em.HORIZON_WEEKS}
    disc_active: dict[tuple[str, int], list[cp_model.IntVar]] = {}
    for tree, u_ids in disc_trees.items():
        for u_id in u_ids:
            u_act = act_map.get(u_id)
            if u_act is None:
                continue
            for t in em.HORIZON_WEEKS:
                u_terms = [x[(u_id, tau)] for tau in u_act.allowed_weeks if tau <= t and (u_id, tau) not in fixed_zero]
                if not u_terms:
                    continue
                disc_active[(u_id, t)] = u_terms
                s_terms, m_ub = [], 0
                for a in prob.actions:
                    if a.discount_tree_id == tree and (a.action_id, t) in x and (a.action_id, t) not in fixed_zero:
                        step = a.discount_step_gold_by_t.get(t, 0)
                        if step > 0:
                            fv = f_free[a.action_id] if (t == 0 and a.action_id in f_free) else 0
                            s_terms.append(step * (x[(a.action_id, t)] - fv))
                            m_ub += step
                if m_ub <= 0:
                    continue
                d_ut, s_expr = sum(u_terms), cp_model.LinearExpr.Sum(s_terms)
                w_ut = model.NewIntVar(0, m_ub, f"W_{u_id}_{t}")
                model.Add(w_ut <= s_expr)
                model.Add(w_ut <= m_ub * d_ut)
                model.Add(w_ut >= s_expr - m_ub * (1 - d_ut))
                disc_vars[t].append(w_ut)
    spend_week: dict[int, Any] = {}
    for t in em.HORIZON_WEEKS:
        base = [
            bc * (x[(a.action_id, t)] - (f_free[a.action_id] if (t == 0 and a.action_id in f_free) else 0))
            for a in prob.actions
            if (a.action_id, t) in x and (a.action_id, t) not in fixed_zero
            and (bc := a.cost_gold_by_t.get(t, a.cost_gold_by_t.get(0, 0))) > 0
        ]
        spend_week[t] = cp_model.LinearExpr.Sum(base) - cp_model.LinearExpr.Sum(disc_vars[t])
    return spend_week, lambda a, t, s: real_action_cost(a, t, s, f_free, disc_trees, disc_active)


def _add_cashflow(
    model: cp_model.CpModel, prob: em.EconProblem, y: dict[str, cp_model.IntVar],
    spend_week: dict[int, Any], alpha_pct: int,
) -> tuple[dict[int, Any], dict[int, Any], dict[int, Any], dict[int, Any], dict[int, Any]]:
    raw_cap = (
        prob.gold_start + max((r.expected_raw_inflow for r in prob.routes), default=0.0)
        + sum(prob.future_raw_inflow.values()) + 3 * prob.bank_flat_gold
    )
    max_g = max(10_000, int(math.ceil(raw_cap * ((1.0 + prob.bank_rate_bps / 10_000.0) ** 3))) + 10_000)
    g_pre = {t: model.NewIntVar(0, max_g, f"g_pre_{t}") for t in em.HORIZON_WEEKS}
    g_end = {t: model.NewIntVar(0, max_g, f"g_end_{t}") for t in em.HORIZON_WEEKS}
    s_liq = {t: model.NewIntVar(0, max(0, prob.l_floor), f"s_liq_{t}") for t in em.HORIZON_WEEKS}
    s_prov = {t: model.NewIntVar(0, prob.future_prov_est.get(t, 0), f"s_prov_{t}") for t in (1, 2)}
    interest, c_min0 = {}, (min((r.provision_gold for r in prob.routes), default=0) if not prob.in_raid else 0)
    model.Add(g_pre[0] == prob.gold_start - cp_model.LinearExpr.Sum([r.provision_gold * y[r.route_id] for r in prob.routes]) - spend_week[0])
    g_div = math.gcd(prob.bank_rate_bps, 10_000) if prob.bank_rate_bps > 0 else 1
    r_num, d_den = prob.bank_rate_bps // g_div, 10_000 // g_div
    for t in em.HORIZON_WEEKS:
        if t > 0:
            model.Add(g_pre[t] == g_end[t - 1] - (prob.future_prov_est.get(t, 0) - s_prov[t]) - spend_week[t])
        if prob.bank_rate_bps > 0:
            rp, rem = model.NewIntVar(0, (max_g * r_num) // d_den, f"rint_{t}"), model.NewIntVar(0, d_den - 1, f"rem_{t}")
            model.Add(r_num * g_pre[t] == d_den * rp + rem)
            interest[t] = rp + prob.bank_flat_gold if prob.bank_flat_gold > 0 else rp
        else:
            interest[t] = prob.bank_flat_gold
        inflow_t: Any = (
            sum((int(round(r.expected_raw_inflow)) * alpha_pct // 100) * y[r.route_id] for r in prob.routes)
            if t == 0 else (int(round(prob.future_raw_inflow.get(t, 0.0))) * alpha_pct // 100)
        )
        model.Add(g_end[t] == g_pre[t] + interest[t] + inflow_t)
        model.Add(g_pre[t] + s_liq[t] >= (min(max(0, prob.gold_start - c_min0), prob.l_floor) if t == 0 else prob.l_floor))
    return g_pre, g_end, s_liq, s_prov, interest


def _add_exchange_vars(
    model: cp_model.CpModel, prob: em.EconProblem, edges: list[Edge], r_keys: list[str],
    h_ub: dict[str, int], need_tot: dict[str, int], need_wk: dict[tuple[str, int], int],
    no_arb: bool, banned_ex_t0: set[tuple[str, str]],
) -> dict[tuple[int, int], cp_model.IntVar]:
    hypo = em.merge_hypothetical_exchanges(prob.hypothetical_exchanges)
    edge_map = {(ft, tt): (fa, ta) for ft, fa, tt, ta in edges}
    hypo_from: Counter[str] = Counter()
    for (ft, tt), cnt in hypo.items():
        if (ft, tt) in edge_map:
            hypo_from[ft] += edge_map[(ft, tt)][0] * cnt
    z: dict[tuple[int, int], cp_model.IntVar] = {}
    for t in em.HORIZON_WEEKS:
        direct_t = {
            rk: (need_wk[(rk, t)] if no_arb else need_tot[rk]) + (hypo_from.get(rk, 0) if t == 0 else 0)
            for rk in r_keys
        }
        for ei, (ft, fa, tt, ta) in enumerate(edges):
            ft_ub, req_h = int(h_ub.get(ft, 0) // max(1, fa)), (hypo.get((ft, tt), 0) if t == 0 else 0)
            if t == 0 and (ft, tt) in banned_ex_t0:
                if req_h > 0:
                    z[(ei, 0)] = model.NewIntVar(0, 0, f"z_{ei}_0")
                    model.Add(z[(ei, 0)] >= req_h)
                continue
            eff_need = direct_t.get(tt, 0) + em.relay_need_for_target(tt, direct_t, edges, h_ub)
            zub = min(ft_ub, max(int(math.ceil(eff_need / max(1, ta))) if eff_need > 0 else 0, req_h))
            if zub > 0 or req_h > 0:
                z[(ei, t)] = model.NewIntVar(0, max(zub, req_h), f"z_{ei}_{t}")
            if t == 0 and req_h > 0 and (ei, 0) in z:
                model.Add(z[(ei, 0)] >= req_h)
    return z


def _add_resources(
    model: cp_model.CpModel, prob: em.EconProblem, x: dict[tuple[str, int], cp_model.IntVar],
    y: dict[str, cp_model.IntVar], f_free: dict[str, cp_model.IntVar], r_keys: list[str],
    edges: list[Edge], no_arb: bool, fixed_zero: set[tuple[str, int]], banned_ex_t0: set[tuple[str, str]],
) -> tuple[dict[tuple[int, int], cp_model.IntVar], dict[tuple[str, int], cp_model.IntVar]]:
    stock = {
        rk: prob.heirlooms_start.get(rk, prob.extra_currencies.get(rk, 0))
        + max((r.expected_heirloom_inflow.get(rk, 0) for r in prob.routes), default=0)
        + sum(prob.future_heirlooms.get(t, {}).get(rk, 0) for t in (1, 2))
        for rk in r_keys
    }
    p_max = sum(stock[rk] * em.CREST_POTENTIAL_W.get(rk, 1.0) for rk in r_keys)
    h_ub = {rk: max(stock[rk], int(math.floor(p_max / em.CREST_POTENTIAL_W.get(rk, 1.0)))) for rk in r_keys}
    need_tot = {rk: sum(a.cost_resources.get(rk, 0) for a in prob.actions) for rk in r_keys}
    need_wk = {
        (rk, t): sum(a.cost_resources.get(rk, 0) for a in prob.actions if (a.action_id, t) in x and (a.action_id, t) not in fixed_zero)
        for rk in r_keys for t in em.HORIZON_WEEKS
    }
    z, h_end = _add_exchange_vars(model, prob, edges, r_keys, h_ub, need_tot, need_wk, no_arb, banned_ex_t0), {}
    for rk in r_keys:
        for t in em.HORIZON_WEEKS:
            hp, he = model.NewIntVar(0, h_ub[rk], f"hp_{rk}_{t}"), model.NewIntVar(0, h_ub[rk], f"he_{rk}_{t}")
            h_end[(rk, t)] = he
            prev: Any = prob.heirlooms_start.get(rk, prob.extra_currencies.get(rk, 0)) if t == 0 else h_end[(rk, t - 1)]
            spend = cp_model.LinearExpr.Sum([
                a.cost_resources[rk] * (x[(a.action_id, 0)] - f_free[a.action_id] if (t == 0 and a.action_id in f_free and a.free_tag == "building") else x[(a.action_id, t)])
                for a in prob.actions if (a.action_id, t) in x and (a.action_id, t) not in fixed_zero and a.cost_resources.get(rk, 0) > 0
            ])
            ex_in = cp_model.LinearExpr.Sum([ta * z[(ei, t)] for ei, (_, _, tt, ta) in enumerate(edges) if tt == rk and (ei, t) in z])
            ex_out = cp_model.LinearExpr.Sum([fa * z[(ei, t)] for ei, (ft, fa, _, _) in enumerate(edges) if ft == rk and (ei, t) in z])
            model.Add(hp == prev - spend + ex_in - ex_out)
            inflow_h: Any = cp_model.LinearExpr.Sum([r.expected_heirloom_inflow.get(rk, 0) * y[r.route_id] for r in prob.routes]) if t == 0 else prob.future_heirlooms.get(t, {}).get(rk, 0)
            model.Add(he == hp + inflow_h)
    return z, h_end


def _add_hero_facility_mutex(
    model: cp_model.CpModel, prob: em.EconProblem, act_map: dict[str, em.CandidateAction],
    x: dict[tuple[str, int], cp_model.IntVar], y: dict[str, cp_model.IntVar], active_slots: set[str],
) -> None:
    for a in prob.actions:
        for pre in a.prerequisites:
            for t in a.allowed_weeks:
                pre_sum = 0 if pre not in act_map else sum(x[(pre, tau)] for tau in act_map[pre].allowed_weeks if tau <= t)
                model.Add(x[(a.action_id, t)] <= pre_sum)
    for r in prob.routes:
        for req_id in (*[f"recruit:{g}" for g in r.coach_recruit_guids], *r.required_unlock_action_ids):
            model.Add(y[r.route_id] <= x[(req_id, 0)] if (req_id, 0) in x else y[r.route_id] == 0)
    pinned_set = set(prob.pin_actions)
    for a in prob.actions:
        if a.kind == "unlock_skill" and a.action_id not in pinned_set and (a.action_id, 0) in x:
            if req_routes := [y[r.route_id] for r in prob.routes if a.action_id in r.required_unlock_action_ids]:
                model.Add(x[(a.action_id, 0)] <= sum(req_routes))
    for slot in sorted(active_slots):
        bcap = prob.facility_caps[slot]
        for t in em.HORIZON_WEEKS:
            sv = [x[(a.action_id, t)] for a in prob.actions if a.facility_slot == slot and (a.action_id, t) in x]
            avail = max(0, bcap - (prob.facility_staffed_t0.get(slot, 0) if t == 0 else 0))
            if len(sv) > avail:
                dyn = sum(
                    a.facility_slot_deltas[slot] * x[(a.action_id, tau)]
                    for a in prob.actions if slot in a.facility_slot_deltas for tau in a.allowed_weeks if tau <= t
                )
                model.Add(sum(sv) <= avail + dyn)
    guids = sorted({a.hero_guid for a in prob.actions if a.hero_guid is not None} | {g for r in prob.routes for g in r.party_guids})
    for g in guids:
        for t in em.HORIZON_WEEKS:
            fv = [x[(a.action_id, t)] for a in prob.actions if a.hero_guid == g and a.facility_slot and (a.action_id, t) in x]
            if len(fv) > 1:
                model.Add(sum(fv) <= 1)
        pr = [y[r.route_id] for r in prob.routes if g in r.party_guids]
        f0 = [x[(a.action_id, 0)] for a in prob.actions if a.hero_guid == g and a.facility_slot and (a.action_id, 0) in x]
        if pr and f0:
            model.Add(sum(f0) + sum(pr) <= 1)
        rv = [x[(a.action_id, t)] for a in prob.actions if a.hero_guid == g and a.kind == "stress_relief" for t in a.allowed_weeks]
        if len(rv) > 1:
            model.Add(sum(rv) <= 1)
        if (f"dismiss:{g}", 0) in x:
            if pr:
                model.Add(x[(f"dismiss:{g}", 0)] + sum(pr) <= 1)
            for a in prob.actions:
                for t in (a.allowed_weeks if (a.hero_guid == g and a.kind != "dismiss") else ()):
                    model.Add(x[(f"dismiss:{g}", 0)] + x[(a.action_id, t)] <= 1)


def _add_roster_cap(
    model: cp_model.CpModel, prob: em.EconProblem, x: dict[tuple[str, int], cp_model.IntVar]
) -> tuple[cp_model.IntVar, cp_model.IntVar, int]:
    rec_v = [x[(a.action_id, 0)] for a in prob.actions if a.kind == "recruit" and (a.action_id, 0) in x]
    dis_v = [x[(a.action_id, 0)] for a in prob.actions if a.kind == "dismiss" and (a.action_id, 0) in x]
    cap_add = sum(a.roster_cap_delta * x[(a.action_id, 0)] for a in prob.actions if a.roster_cap_delta > 0 and (a.action_id, 0) in x)
    ov = max(0, prob.n_alive - prob.roster_cap)
    f_0, s_ov = model.NewIntVar(0, prob.roster_cap + 30 + ov, "F_0"), model.NewIntVar(0, ov, "s_ov")
    b_ov, b_slot = model.NewBoolVar("b_ov"), model.NewBoolVar("b_slot")
    model.Add(prob.n_alive + sum(rec_v) - sum(dis_v) + f_0 == prob.roster_cap + cap_add + s_ov)
    model.Add(s_ov <= ov * b_ov)
    if rec_v:
        model.Add(sum(rec_v) <= len(rec_v) * (1 - b_ov))
    model.Add(b_slot <= f_0)
    model.Add(b_slot <= 1 - b_ov)
    return f_0, b_slot, ov


def _init_decision_vars(
    model: cp_model.CpModel, p: em.EconProblem, banned_t0: set[str], banned_routes: set[str]
) -> tuple[dict[str, cp_model.IntVar], cp_model.IntVar, dict[tuple[str, int], cp_model.IntVar], dict[str, cp_model.IntVar]]:
    y, y_idle = {r.route_id: model.NewBoolVar(f"y_{r.route_id}") for r in p.routes}, model.NewBoolVar("y_idle")
    model.Add(sum(y.values()) + y_idle == 1)
    if p.routes and not p.in_raid:
        model.Add(y_idle == 0)
    for rid in banned_routes:
        model.Add(y[rid] == 0)
    x = {(a.action_id, t): model.NewBoolVar(f"x_{a.action_id}_{t}") for a in p.actions for t in a.allowed_weeks}
    for a in p.actions:
        model.Add(sum(x[(a.action_id, t)] for t in a.allowed_weeks) <= 1)
    for aid in p.pin_actions:
        model.Add(x[(aid, 0)] == 1)
    for aid in banned_t0:
        if (aid, 0) in x:
            model.Add(x[(aid, 0)] == 0)
    f_free: dict[str, cp_model.IntVar] = {}
    for tag, n_free in p.free_tags_t0.items():
        cands = [a for a in p.actions if n_free > 0 and a.free_tag == tag and (a.action_id, 0) in x]
        for a in cands:
            f_free[a.action_id] = model.NewBoolVar(f"f_{a.action_id}")
            model.Add(f_free[a.action_id] <= x[(a.action_id, 0)])
        if cands:
            model.Add(sum(f_free[a.action_id] for a in cands) <= n_free)
    return y, y_idle, x, f_free


def _set_objective(
    model: cp_model.CpModel, p: em.EconProblem, ctx: dict[str, Any], term_v: dict[str, float], lam: float, w_life: float
) -> None:
    obj: list[Any] = [
        int(round((
            r.expected_raw_inflow - r.provision_gold - r.expected_repair_cost
            + r.expected_assets_value - r.level_cliff_cost - lam * r.expected_tail_loss
        ) * em.CP_SCALE)) * ctx["y"][r.route_id]
        for r in p.routes
    ]
    for a in p.actions:
        for t in a.allowed_weeks:
            vg = action_gross_val(a, t, lam, w_life, p.w_remain)
            obj.append(int(round((vg - em.phi_defer(a, t)) * em.CP_SCALE)) * ctx["x"][(a.action_id, t)])
    obj.extend(-em.CP_SCALE * ctx["spend_week"][t] for t in em.HORIZON_WEEKS)
    obj.append(int(round(300.0 * em.CP_SCALE)) * ctx["b_slot"])
    obj.extend(em.CP_SCALE * ctx["interest"][t] for t in em.HORIZON_WEEKS if not isinstance(ctx["interest"][t], int))
    obj.extend(int(round(hv * em.CP_SCALE)) * ctx["h_end"][(rk, 2)] for rk, hv in term_v.items() if hv > 1e-9)
    obj.extend(-int(round(0.45 * lam * em.CP_SCALE)) * ctx["s_liq"][t] for t in em.HORIZON_WEEKS)
    obj.extend(-int(round(2.0 * lam * em.CP_SCALE)) * ctx["s_prov"][t] for t in (1, 2))
    obj.extend(-(len(em.HORIZON_WEEKS) - t) * em.CP_SCALE * var for (_, t), var in ctx["z"].items())
    model.Maximize(cp_model.LinearExpr.Sum(obj))


def _run_cpsat(
    model: cp_model.CpModel, p: em.EconProblem, act_map: dict[str, em.CandidateAction], edges: list[Edge], seed: int
) -> tuple[cp_model.CpSolver, int, float]:
    solver = cp_model.CpSolver()
    solver.parameters.num_search_workers = 1
    solver.parameters.random_seed = int(seed) & 0x7FFFFFFF
    solver.parameters.max_deterministic_time = 0.25
    solver.parameters.max_time_in_seconds = 0.80
    solver.parameters.linearization_level, solver.parameters.cut_level, solver.parameters.relative_gap_limit = 2, 0, 0.0
    solver.parameters.max_presolve_iterations = 1
    ts = time.perf_counter()
    status = solver.Solve(model)
    if status == cp_model.UNKNOWN:
        solver.parameters.max_deterministic_time, solver.parameters.max_time_in_seconds = 1.0, 2.0
        status = solver.Solve(model)
    if status == cp_model.MODEL_INVALID:
        raise RuntimeError(f"经济 CP-SAT 模型校验失败（MODEL_INVALID）：{model.Validate()}")
    if status == cp_model.INFEASIBLE:
        raise em.diagnose_whatif_conflict(p, act_map, edges)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        raise RuntimeError(f"经济 CP-SAT 求解未收敛（{solver.StatusName(status)}）")
    return solver, status, round((time.perf_counter() - ts) * 1000.0, 2)


def solve_economy(
    prob: em.EconProblem, heirloom_exchanges: list[Any], *, risk_mode: str = "balanced",
    lambda_risk: float | None = None, amortization_weeks: float | None = None,
    constraints: ScenarioConstraints | None = None, seed: int = 0,
) -> em.EconSolveResult:
    """Solve the H=3 unified multi-week economic CP-SAT model (WAVE2_DESIGN.md §2.4)."""
    p, w_life = em.apply_constraints_to_problem(prob, constraints, amortization_weeks)
    lam = em.risk_lambda_for(risk_mode) if lambda_risk is None else float(lambda_risk)
    alpha_pct = int(round(max(0.65, min(1.00, 1.15 - 0.30 * lam)) * 100))
    edges, raw_map = norm_edges(heirloom_exchanges), {a.action_id: a for a in p.actions}
    edge_pairs, hypo = {(ft, tt) for ft, _, tt, _ in edges}, em.merge_hypothetical_exchanges(p.hypothetical_exchanges)
    skip_town = bool(constraints and constraints.skip_town_spending)
    if any(aid not in raw_map or 0 not in raw_map[aid].allowed_weeks for aid in p.pin_actions) or any(pair not in edge_pairs for pair in hypo):
        raise em.diagnose_whatif_conflict(p, raw_map, edges)
    banned_t0, banned_ex_t0, banned_routes, ban_warnings = resolve_whatif_bans(p, raw_map, edges)
    if skip_town:
        p, block_all_ex = filter_skip_town_spending_problem(p, raw_map)
        if block_all_ex:
            banned_ex_t0 |= edge_pairs
    else:
        p = drop_dominated_t2_buildings(p, raw_map, lam, w_life)
    act_map, disc_trees, active_slots = {a.action_id: a for a in p.actions}, collect_disc_trees(p), binding_facility_slots(p)
    if any(pair in banned_ex_t0 for pair in hypo):
        raise em.diagnose_whatif_conflict(p, act_map, edges)
    r_keys = sorted({"bust", "portrait", "deed", "crest"} | set(p.heirlooms_start) | set(p.extra_currencies) | {k for a in p.actions for k in a.cost_resources})
    unbuilt = list(p.unbuilt_hamlet_upgrades) or [
        em.UnbuiltUpgradeSummary(
            upgrade_id=a.action_id, cost_resources=dict(a.cost_resources),
            gross_value=action_gross_val(a, min(a.allowed_weeks), lam, w_life, p.w_remain),
        )
        for a in p.actions if a.kind == "building_upgrade" and any(v > 0 for v in a.cost_resources.values())
    ]
    term_v = ev.compute_endogenous_terminal_heirloom_values(unbuilt, edges, r_keys)
    no_arb = all(term_v.get(tt, 0.0) * ta <= term_v.get(ft, 0.0) * fa + 1e-6 for ft, fa, tt, ta in edges)
    model = cp_model.CpModel()
    y, y_idle, x, f_free = _init_decision_vars(model, p, banned_t0, banned_routes)
    fixed_zero = prune_and_break_symmetry(model, p, act_map, disc_trees, x, f_free, active_slots, term_v, no_arb, lam, w_life, banned_t0)
    spend_week, real_cost_val = _add_discounts(model, p, act_map, disc_trees, x, f_free, fixed_zero)
    g_pre, g_end, s_liq, s_prov, interest = _add_cashflow(model, p, y, spend_week, alpha_pct)
    z, h_end = _add_resources(model, p, x, y, f_free, r_keys, edges, no_arb, fixed_zero, banned_ex_t0)
    _add_hero_facility_mutex(model, p, act_map, x, y, active_slots)
    f_0, b_slot, ov = _add_roster_cap(model, p, x)
    ctx = {
        "y": y, "y_idle": y_idle, "x": x, "f_free": f_free, "spend_week": spend_week, "real_cost_val": real_cost_val,
        "g_pre": g_pre, "g_end": g_end, "s_liq": s_liq, "s_prov": s_prov, "interest": interest,
        "z": z, "h_end": h_end, "f_0": f_0, "b_slot": b_slot, "ov": ov, "edges": edges,
        "act_map": act_map, "disc_trees": disc_trees, "r_keys": r_keys, "term_v": term_v,
        "w_life": w_life, "banned_t0": banned_t0, "ban_warnings": ban_warnings, "skip_town_spending": skip_town,
    }
    _set_objective(model, p, ctx, term_v, lam, w_life)
    solver, status, ms = _run_cpsat(model, p, act_map, edges, seed)
    return extract_result(p, ctx, solver, status, ms)
