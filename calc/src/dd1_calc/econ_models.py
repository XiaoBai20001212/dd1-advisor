"""Data models, constants, What-if conflict attribution, and Wave-3 hooks for economy CP-SAT."""

from __future__ import annotations

from collections import Counter
import math
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from dd1_calc.gamedata import GameData
from dd1_calc.models import (
    DeferredAction,
    ExchangeDependentUpgrade,
    NomadTrinketAdvice,
    SaveSnapshot,
    ScenarioConstraints,
    WarningItem,
)

RISK_LAMBDA: dict[str, float] = {"steady": 1.35, "balanced": 1.00, "bold": 0.70}
DEFAULT_AMORTIZATION_WEEKS: float = 12.0
CP_SCALE: int = 100
HORIZON_WEEKS: tuple[int, int, int] = (0, 1, 2)
MAX_GOLD_RESERVE_FLOOR: int = 10**12
FISCAL_STAGE_ZH: dict[str, str] = {"tight": "紧绷", "balanced": "平衡", "ample": "宽裕"}
CREST_POTENTIAL_W: dict[str, float] = {"crest": 1.0, "bust": 2.0, "deed": 2.0, "portrait": 3.0}
CREST_REF_W: dict[str, float] = {"crest": 1.0, "bust": 2.0, "deed": 2.0, "portrait": 3.5}
_HEIRLOOM_ZH: dict[str, str] = {"bust": "雕像", "portrait": "画像", "deed": "地契", "crest": "纹章"}


class WhatIfConflictError(ValueError):
    """Raised when What-if constraints conflict or make the CP-SAT problem infeasible."""

    def __init__(self, message: str, conflicts: list[str] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.conflicts: list[str] = list(conflicts or [])


class _EconBase(BaseModel):
    model_config = ConfigDict(extra="ignore")


class RouteEconCandidate(_EconBase):
    """Route candidate passed from Step 2 Pareto screening into Step 3 economic CP-SAT."""

    route_id: str
    quest_index: int = 0
    quest_id: str = ""
    title_zh: str = ""
    strategy_role: str = "steady_progress"
    party_guids: tuple[int, ...] = ()
    coach_recruit_guids: tuple[int, ...] = ()
    required_unlock_action_ids: tuple[str, ...] = ()
    provision_gold: int = 0
    expected_raw_inflow: float = 0.0
    expected_repair_cost: float = 0.0
    expected_assets_value: float = 0.0
    level_cliff_cost: float = 0.0
    expected_tail_loss: float = 0.0
    expected_heirloom_inflow: dict[str, int] = Field(default_factory=dict)


class CandidateAction(_EconBase):
    """Unified 9+1 hamlet action model aligned with WAVE2_DESIGN.md §2.2."""

    action_id: str
    kind: str
    title_zh: str
    allowed_weeks: tuple[int, ...] = (0, 1, 2)
    cost_gold_by_t: dict[int, int] = Field(default_factory=lambda: {0: 0, 1: 0, 2: 0})
    cost_resources: dict[str, int] = Field(default_factory=dict)
    ev_once_by_t: dict[int, float] = Field(default_factory=lambda: {0: 0.0, 1: 0.0, 2: 0.0})
    ev_per_wk_by_t: dict[int, float] = Field(default_factory=lambda: {0: 0.0, 1: 0.0, 2: 0.0})
    tail_per_wk_by_t: dict[int, float] = Field(default_factory=lambda: {0: 0.0, 1: 0.0, 2: 0.0})
    eff_weeks: float = 1.0
    immediate_benefit: bool = True
    rare_option_val: float = 0.0
    hero_guid: int | None = None
    facility_slot: str | None = None
    discount_tree_id: str | None = None
    discount_step_gold_by_t: dict[int, int] = Field(default_factory=dict)
    free_tag: str | None = None
    prerequisites: tuple[str, ...] = ()
    is_notable: bool = False
    roster_cap_delta: int = 0
    facility_slot_deltas: dict[str, int] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)


class UnbuiltUpgradeSummary(_EconBase):
    upgrade_id: str
    cost_resources: dict[str, int] = Field(default_factory=dict)
    gross_value: float = 0.0


class EconExchangePlan(_EconBase):
    """Executed heirloom exchange carrying multi-building dependent_upgrades."""

    from_type: str
    to_type: str
    count: int
    from_amount: int
    to_amount: int
    target_to_amount: int = 0
    target_building: str | None = None
    target_tree: str | None = None
    min_level: int | None = None
    dependent_upgrades: list[ExchangeDependentUpgrade] = Field(default_factory=list)


class EconProblem(_EconBase):
    name: str = ""
    gold_start: int = 0
    heirlooms_start: dict[str, int] = Field(
        default_factory=lambda: {"bust": 0, "portrait": 0, "deed": 0, "crest": 0}
    )
    extra_currencies: dict[str, int] = Field(default_factory=dict)
    routes: list[RouteEconCandidate] = Field(default_factory=list)
    actions: list[CandidateAction] = Field(default_factory=list)
    unbuilt_hamlet_upgrades: list[UnbuiltUpgradeSummary] = Field(default_factory=list)
    l_floor: int = 1200
    in_raid: bool = False
    bank_rate_bps: int = 0
    bank_flat_gold: int = 0
    w_remain: float = 999.0
    future_prov_est: dict[int, int] = Field(default_factory=lambda: {1: 1200, 2: 1200})
    future_raw_inflow: dict[int, float] = Field(default_factory=lambda: {1: 4200.0, 2: 4200.0})
    future_heirlooms: dict[int, dict[str, int]] = Field(default_factory=lambda: {1: {}, 2: {}})
    facility_caps: dict[str, int] = Field(default_factory=dict)
    facility_staffed_t0: dict[str, int] = Field(default_factory=dict)
    n_alive: int = 4
    roster_cap: int = 9
    free_tags_t0: dict[str, int] = Field(default_factory=dict)
    pin_actions: tuple[str, ...] = ()
    ban_actions: tuple[str, ...] = ()
    keep_heroes: tuple[int, ...] = ()
    hypothetical_exchanges: tuple[tuple[str, str, int], ...] = ()
    discount_tree_actions: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    preset_warnings: list[WarningItem] = Field(default_factory=list)


class EconSolveResult(_EconBase):
    status_name: str = "OPTIMAL"
    selected_route_id: str = ""
    selected_actions_by_t: dict[int, list[str]] = Field(default_factory=lambda: {0: [], 1: [], 2: []})
    exchanges_by_t: dict[int, list[EconExchangePlan]] = Field(default_factory=lambda: {0: [], 1: [], 2: []})
    fiscal_stage: str = "balanced"
    fiscal_stage_zh: str = "平衡"
    cash_buffer_target: int = 0
    projected_net_cashflow: int = 0
    g_pre: dict[int, int] = Field(default_factory=lambda: {0: 0, 1: 0, 2: 0})
    g_end: dict[int, int] = Field(default_factory=lambda: {0: 0, 1: 0, 2: 0})
    s_liq: dict[int, int] = Field(default_factory=lambda: {0: 0, 1: 0, 2: 0})
    s_prov: dict[int, int] = Field(default_factory=lambda: {1: 0, 2: 0})
    h_end_t2: dict[str, int] = Field(default_factory=dict)
    terminal_v: dict[str, float] = Field(default_factory=dict)
    t0_spend: int = 0
    t0_action_real_costs: dict[str, int] = Field(default_factory=dict)
    t0_free_actions: list[str] = Field(default_factory=list)
    objective_gold: float = 0.0
    deferred_or_skipped: list[DeferredAction] = Field(default_factory=list)
    nomad_trinket_advice: list[NomadTrinketAdvice] = Field(default_factory=list)
    warnings: list[WarningItem] = Field(default_factory=list)
    solve_ms: float = 0.0
    party_facility_conflicts: list[int] = Field(default_factory=list)
    dup_relief_heroes: list[int] = Field(default_factory=list)
    negative_cost_actions: list[str] = Field(default_factory=list)


def risk_lambda_for(risk_mode: str) -> float:
    return RISK_LAMBDA.get(risk_mode.strip().lower(), 1.00)


def effective_weeks_at(action: CandidateAction, t: int, w_life: float, w_remain: float) -> float:
    delay = float(t) if action.immediate_benefit else float(max(0, t - 1))
    return max(0.0, min(action.eff_weeks, w_life, w_remain) - delay)


def phi_defer(action: CandidateAction, t: int) -> int:
    if t <= 0:
        return 0
    base = int(math.floor(0.05 * action.cost_gold_by_t.get(0, 0)))
    return t * max(250, base) if action.discount_tree_id else t * base


def classify_fiscal_stage(
    g_pre_0: int, s_liq_0: int, l_floor: int, c_prov_1: int, planned_t1_spend: int
) -> tuple[str, str]:
    if s_liq_0 > 0 or g_pre_0 < l_floor:
        stage = "tight"
    elif g_pre_0 < l_floor + c_prov_1 + planned_t1_spend:
        stage = "balanced"
    else:
        stage = "ample"
    return stage, FISCAL_STAGE_ZH[stage]


def weekly_passive_income_params(snapshot: SaveSnapshot, gamedata: GameData) -> tuple[int, int]:
    """Wave-3 zero-cost hook for weekly passive income (rate_bps, flat_gold); (0, 0) in Wave 2."""
    _ = (snapshot, gamedata)
    return (0, 0)


def merge_hypothetical_exchanges(
    exchanges: tuple[tuple[str, str, int], ...] | list[tuple[str, str, int]],
) -> dict[tuple[str, str], int]:
    """Aggregate duplicate (from_type, to_type) entries by summing their counts."""
    merged: Counter[tuple[str, str]] = Counter()
    for ft, tt, cnt in exchanges:
        if int(cnt) > 0:
            merged[(str(ft).strip().lower(), str(tt).strip().lower())] += int(cnt)
    return dict(merged)


def apply_constraints_to_problem(
    prob: EconProblem, constraints: ScenarioConstraints | None, amort: float | None
) -> tuple[EconProblem, float]:
    w_life = DEFAULT_AMORTIZATION_WEEKS if amort is None else float(amort)
    if constraints is None:
        return prob, w_life
    try:
        constraints.validate_static()
    except ValueError as exc:
        raise WhatIfConflictError(str(exc), [str(exc)]) from exc
    norm = constraints.normalized()
    if norm.gold_reserve_floor is not None and int(norm.gold_reserve_floor) > MAX_GOLD_RESERVE_FLOOR:
        msg = f"备用金下限 gold_reserve_floor 超出安全上限（最大 {MAX_GOLD_RESERVE_FLOOR:,} 金）"
        raise WhatIfConflictError(msg, [msg])
    if norm.amortization_weeks is not None and amort is None:
        w_life = float(norm.amortization_weeks)
    upd: dict[str, Any] = {}
    if norm.pin_quest_index is not None and prob.routes:
        matched = [r for r in prob.routes if r.quest_index == norm.pin_quest_index]
        if not matched:
            msg = f"试算指定的任务序号 #{norm.pin_quest_index} 当前无可执行路线"
            raise WhatIfConflictError(msg, [msg])
        upd["routes"] = matched
    if norm.gold_reserve_floor is not None:
        upd["l_floor"] = int(norm.gold_reserve_floor)
    if norm.pin_actions:
        upd["pin_actions"] = tuple(sorted(set(prob.pin_actions) | set(norm.pin_actions)))
    if norm.ban_actions:
        upd["ban_actions"] = tuple(sorted(set(prob.ban_actions) | set(norm.ban_actions)))
    if norm.keep_heroes:
        upd["keep_heroes"] = tuple(sorted(set(prob.keep_heroes) | set(norm.keep_heroes)))
    if norm.hypothetical_exchanges:
        added = tuple((e.from_type, e.to_type, int(e.count)) for e in norm.hypothetical_exchanges)
        upd["hypothetical_exchanges"] = tuple(prob.hypothetical_exchanges) + added
    return (prob.model_copy(update=upd) if upd else prob), w_life


def _diagnose_exchange_conflicts(
    prob: EconProblem,
    pinned: set[str],
    banned: set[str],
    act_map: dict[str, CandidateAction],
    edges: list[tuple[str, int, str, int]] | None,
) -> list[str]:
    reasons: list[str] = []
    hypo = merge_hypothetical_exchanges(prob.hypothetical_exchanges)
    edge_map = {(ft, tt): (fa, ta) for ft, fa, tt, ta in (edges or [])}
    stock_all = {**prob.extra_currencies, **prob.heirlooms_start}
    start_pot = sum(v * CREST_POTENTIAL_W.get(rk, 1.0) for rk, v in stock_all.items())
    hypo_loss_pot = 0.0
    hypo_need_from: Counter[str] = Counter()
    for (ft, tt), cnt in sorted(hypo.items()):
        if f"exchange_heirloom:{ft}:{tt}" in banned:
            reasons.append(f"传家宝兑换 {ft}->{tt} 同时被模拟要求与禁止执行")
        if edge_map and (ft, tt) not in edge_map:
            reasons.append(f"模拟传家宝兑换路径 {_HEIRLOOM_ZH.get(ft, ft)}->{_HEIRLOOM_ZH.get(tt, tt)} 不存在于原厂汇率表")
            continue
        if (ft, tt) in edge_map:
            fa, ta = edge_map[(ft, tt)]
            hypo_need_from[ft] += fa * cnt
            hypo_loss_pot += cnt * max(0.0, fa * CREST_POTENTIAL_W.get(ft, 1.0) - ta * CREST_POTENTIAL_W.get(tt, 1.0))
    if hypo_need_from:
        req_pot = sum(amt * CREST_POTENTIAL_W.get(rk, 1.0) for rk, amt in hypo_need_from.items())
        if req_pot > start_pot + 1e-6:
            desc = "、".join(f"{amt}{_HEIRLOOM_ZH.get(rk, rk)}" for rk, amt in sorted(hypo_need_from.items()))
            reasons.append(f"模拟传家宝兑换需求（需消耗 {desc}）超过当前可用传家宝库存与可兑换上限")
    pin_pot = sum(
        amt * CREST_POTENTIAL_W.get(rk, 1.0)
        for a in pinned if a in act_map
        for rk, amt in act_map[a].cost_resources.items() if amt > 0
    )
    if pin_pot + hypo_loss_pot > start_pot + 1e-6:
        reasons.append("强制动作与模拟兑换所需传家宝总量超出当前可用库存（含兑换上限）")
    return reasons


def diagnose_whatif_conflict(
    prob: EconProblem,
    act_map: dict[str, CandidateAction],
    edges: list[tuple[str, int, str, int]] | None = None,
) -> WhatIfConflictError:
    """Produce plain-Chinese root-cause attribution when What-if constraints are infeasible."""
    pinned, banned = set(prob.pin_actions), set(prob.ban_actions)
    reasons = [f"动作 {aid} 同时被强制执行和禁止执行" for aid in sorted(pinned & banned)]
    for aid in sorted(pinned):
        ao = act_map.get(aid)
        if ao is None or 0 not in ao.allowed_weeks:
            reasons.append(f"强制动作 {aid} 本周不可执行或尚未解锁")
            continue
        for pre in ao.prerequisites:
            if pre in banned or pre not in act_map or 0 not in act_map[pre].allowed_weeks:
                reasons.append(f"强制动作「{ao.title_zh}」的前置项 {pre} 本周不可满足")
        if ao.kind == "stress_relief" and ao.hero_guid is not None and f"stress_relief:{ao.hero_guid}" in banned:
            reasons.append(f"英雄 #{ao.hero_guid} 同时被强制减压与禁止本周减压")
    min_prov = min((r.provision_gold for r in prob.routes), default=0) if (prob.routes and not prob.in_raid) else 0
    pin_g = sum(act_map[a].cost_gold_by_t.get(0, 0) for a in pinned if a in act_map and not act_map[a].free_tag)
    if pin_g + min_prov > prob.gold_start:
        reasons.append(f"强制动作与最低补给至少需 {pin_g + min_prov:,} 金，超出当前可用 {prob.gold_start:,} 金")
    reasons.extend(_diagnose_exchange_conflicts(prob, pinned, banned, act_map, edges))
    if prob.routes and not prob.in_raid and prob.n_alive >= prob.roster_cap:
        min_rec = min(len(r.coach_recruit_guids) for r in prob.routes)
        has_expand = any(a.roster_cap_delta > 0 and 0 in a.allowed_weeks for a in prob.actions)
        keep_s = set(prob.keep_heroes)
        avail_dis = sum(
            1 for a in prob.actions
            if a.kind == "dismiss" and 0 in a.allowed_weeks
            and a.action_id not in banned and a.hero_guid not in keep_s
        )
        if min_rec > 0 and (not has_expand) and avail_dis < min_rec:
            reasons.append("名册已满编且无可用解雇/扩编名额，无法招募路线所需的驿站马车首发英雄")
    if not reasons:
        reasons.append("当前试算约束之间存在资源、床位、名册或英雄排班冲突，无法同时满足")
    dedup = list(dict.fromkeys(reasons))
    return WhatIfConflictError("；".join(dedup), dedup)


def relay_need_for_target(
    tt: str, direct_need: dict[str, int], edges: list[tuple[str, int, str, int]], h_ub: dict[str, int]
) -> int:
    """Lossless upper bound on intermediate units of tt needed to feed 2-hop discrete rounding."""
    out_by_dst: dict[str, list[tuple[int, int]]] = {}
    for ft2, fa2, tt2, ta2 in edges:
        if ft2 == tt and tt2 != tt and fa2 > 0 and ta2 > 0:
            out_by_dst.setdefault(tt2, []).append((fa2, ta2))
    relay = 0
    for dst, d_amt in direct_need.items():
        if dst == tt or d_amt <= 0:
            continue
        if direct_out := out_by_dst.get(dst):
            relay += max(fa2 * int(math.ceil(d_amt / ta2)) for fa2, ta2 in direct_out)
        else:
            return h_ub.get(tt, 0)
    return min(relay, h_ub.get(tt, 0))
