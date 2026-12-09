"""Physical delta valuation across :steady / :budget / :fallback provision tiers & free quest loot."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

from dd1_calc.econ_models import EconSolveResult
from dd1_calc.econ_valuation import evaluate_trinket_marginal_wk, trinket_sell_salvage
from dd1_calc.gamedata import GameData
from dd1_calc.models import (
    BossCheckItem,
    HeroSnapshot,
    ProvisionPlanSet,
    QuestSnapshot,
    RoutePhysicsMetrics,
    SaveSnapshot,
    WarningItem,
)
from dd1_calc.provisions import _compute_curio_roi_layer2, _sanitarium_purge_gold
from dd1_calc.provisions_trim import (
    collect_free_hero_items,
    resolve_provision_event_modifiers,
    stack_limit,
)
from dd1_calc.roster_rules import affliction_name_zh
from dd1_calc.scoring import score_trinket

_HEIRLOOM_REF_GOLD: dict[str, float] = {
    "bust": 240.0,
    "deed": 240.0,
    "portrait": 400.0,
    "crest": 120.0,
}


@dataclass(frozen=True, slots=True)
class ProvisionTierDelta:
    """Exact physical delta relative to :steady provisions (shared by Step 3 econ & Rank #1 UI)."""

    provision_gold: int
    gross_loot_loss: int
    extra_repair: int
    extra_tail: float
    extra_aff_pct: float
    extra_dd_pct: float


def estimate_quest_assets_value(
    quest: QuestSnapshot,
    owned: dict[str, int],
    gd: GameData,
    w_life: float,
    owned_classes: set[str] | None = None,
) -> tuple[float, float]:
    """Value quest XP, heirloom rewards, and FREE usable trinkets (honoring empty early party slots)."""
    assets = float(quest.resolve_xp) * 180.0
    tot_owned = sum(int(v) for v in owned.values())
    for tid in quest.rewards.trinkets:
        ew, tw, is_dup = evaluate_trinket_marginal_wk(tid, owned, gd)
        salvage = trinket_sell_salvage(tid, gd)
        tdef = gd.trinkets.get(tid)
        unusable = bool(
            tdef
            and tdef.hero_class_requirements
            and owned_classes is not None
            and not (set(tdef.hero_class_requirements) & owned_classes)
        )
        if is_dup or unusable:
            assets += salvage
            continue
        marginal_val = (ew + tw) * w_life * 0.55 + salvage
        if tot_owned < 8 and tdef is not None:
            # Free quest reward filling an empty early-game party slot beats 0-value empty slot.
            req_cls = tdef.hero_class_requirements[0] if len(tdef.hero_class_requirements) == 1 else ""
            pts, _ = score_trinket(tid, gd, hero_class=req_cls, torch_level=85.0, difficulty=max(1, quest.difficulty))
            if pts > 0.0:
                reuse = 0.65 if req_cls else 1.0
                copy_decay = 0.65 if owned.get(tid, 0) == 1 else 1.0
                slot_val = pts * 240.0 * reuse * copy_decay * min(w_life, 8.0) * 0.45 + salvage * 0.5
                marginal_val = max(marginal_val, slot_val)
        assets += max(salvage, marginal_val)
    h_val = sum(
        float(qty) * _HEIRLOOM_REF_GOLD.get(k, 120.0)
        for k, qty in quest.rewards.heirlooms.items()
        if qty > 0
    )
    return round(assets, 1), round(h_val, 1)


def _l2_unit_gross_loss(
    iid: str,
    price: int,
    l2_entry: tuple[int, float, bool],
    has_neg: bool,
    purge_g: float,
    gd: GameData,
) -> float:
    """Gross expected curio gold+purge loss per dropped Layer 2 unit (strictly > price)."""
    l2_qty, ev_per_slot, is_purge = l2_entry
    slots = max(1, math.ceil(l2_qty / stack_limit(iid, gd)))
    raw_ev = ev_per_slot * slots
    if is_purge and has_neg:
        eff_net = max(0.0, raw_ev - purge_g) + 0.40 * purge_g
    else:
        eff_net = raw_ev
    net_per_unit = eff_net / max(1, l2_qty)
    mult = max(1.30, min(2.15, 1.0 + net_per_unit / max(1.0, float(price))))
    return float(price) * mult


def compute_provision_tier_delta(
    quest: QuestSnapshot,
    heroes: list[HeroSnapshot],
    provs: ProvisionPlanSet,
    gd: GameData,
    *,
    tier: str,
    torch_strat: str,
    snapshot: SaveSnapshot,
    gross_steady: int,
    l2_map: dict[str, tuple[int, float, str]] | None = None,
    purge_info: tuple[bool, float] | None = None,
) -> ProvisionTierDelta:
    """Compute exact physical delta for :steady / :budget / :fallback from real curio & survival data."""
    sp = int(provs.steady_plan.total_cost)
    bp = int(provs.budget_plan.total_cost)
    if tier == "steady":
        return ProvisionTierDelta(sp, 0, 0, 0.0, 0.0, 0.0)

    dng = quest.dungeon.lower().strip()
    is_dd = dng in ("darkestdungeon", "darkest_dungeon")
    diff_mult = gd.activity_cost_multiplier(max(1, quest.difficulty), snapshot.game_mode)
    dd_scale = 1.45 if is_dd else 1.0
    if l2_map is None:
        _, free_t = collect_free_hero_items(heroes, gd)
        ev_id = snapshot.town_event.id if snapshot.town_event else None
        ev_mod = resolve_provision_event_modifiers(ev_id, gd)
        l2_map = _compute_curio_roi_layer2(
            quest, heroes, free_t, gd, ev_mod, snapshot.game_mode, snapshot, torch_strat
        )
    has_neg, purge_g = purge_info if purge_info is not None else _sanitarium_purge_gold(heroes, gd, snapshot.game_mode, snapshot)
    steady_items = {it.item_id: (int(it.qty), int(it.unit_price)) for it in provs.steady_plan.items}

    if tier == "fallback":
        l2_all_loss = 0.0
        for iid, (sq, price) in steady_items.items():
            if iid in l2_map and sq > 0 and price > 0:
                l2_qty = min(sq, l2_map[iid][0])
                l2_all_loss += l2_qty * _l2_unit_gross_loss(iid, price, l2_map[iid], has_neg, purge_g, gd)
        if quest.length >= 2 and not is_dd and "skeleton_key" in steady_items:
            l2_all_loss += 1200.0
        gross_loss = min(
            max(0, int(gross_steady)),
            max(int(round(gross_steady * 0.42)), int(round(gross_steady * 0.35 + l2_all_loss))),
        )
        extra_rep = int(round((1200.0 + sp * 0.32) * diff_mult * dd_scale))
        extra_tail = round((1500.0 + sp * 0.45) * diff_mult * dd_scale, 1)
        return ProvisionTierDelta(
            provision_gold=0,
            gross_loot_loss=gross_loss,
            extra_repair=extra_rep,
            extra_tail=extra_tail,
            extra_aff_pct=25.0 + 6.0 * quest.length,
            extra_dd_pct=12.0 + 4.0 * quest.length,
        )

    # tier == "budget"
    budget_qty = {it.item_id: int(it.qty) for it in provs.budget_plan.items}
    gross_loss_f = extra_rep_f = extra_tail_f = extra_aff = extra_dd = 0.0
    for iid, (sq, price) in steady_items.items():
        dq = sq - budget_qty.get(iid, 0)
        if dq <= 0 or price <= 0:
            continue
        dropped_l2 = 0
        if iid in l2_map:
            dropped_l2 = min(dq, l2_map[iid][0])
            gross_loss_f += dropped_l2 * _l2_unit_gross_loss(
                iid, price, l2_map[iid], has_neg, purge_g, gd
            )
        dq_l1 = dq - dropped_l2
        if dq_l1 <= 0:
            continue
        saved = float(dq_l1 * price)
        if iid == "provision":
            extra_rep_f += saved * 0.72 * diff_mult
            extra_tail_f += saved * 0.78 * diff_mult * dd_scale
            extra_aff += min(8.0, dq_l1 * 0.45 * dd_scale)
            extra_dd += min(4.0, dq_l1 * 0.18 * dd_scale)
        elif iid == "torch":
            extra_rep_f += saved * 0.75 * diff_mult
            extra_tail_f += saved * 0.85 * diff_mult * dd_scale
            extra_aff += min(6.0, dq_l1 * 0.60 * dd_scale)
            extra_dd += min(3.5, dq_l1 * 0.25 * dd_scale)
        elif iid == "shovel":
            extra_rep_f += saved * 0.82 * diff_mult
            extra_tail_f += saved * 0.82 * diff_mult
            extra_aff += min(6.0, dq_l1 * 2.2)
            extra_dd += min(3.0, dq_l1 * 0.8)
        else:
            extra_rep_f += saved * 0.78 * diff_mult * dd_scale
            extra_tail_f += saved * 0.95 * diff_mult * dd_scale
            extra_aff += min(5.0, dq_l1 * 0.8 * dd_scale)
            extra_dd += min(6.0, dq_l1 * 0.9 * dd_scale)

    if gross_loss_f <= 0.0 and extra_rep_f <= 0.0 and sp > bp:
        saved = float(sp - bp)
        extra_rep_f = saved * 0.75 * diff_mult
        extra_tail_f = saved * 0.80 * diff_mult * dd_scale
        extra_aff, extra_dd = 3.0, 1.5

    return ProvisionTierDelta(
        provision_gold=bp,
        gross_loot_loss=min(max(0, int(gross_steady)), int(round(gross_loss_f))),
        extra_repair=int(round(extra_rep_f)),
        extra_tail=round(extra_tail_f, 1),
        extra_aff_pct=round(extra_aff, 1),
        extra_dd_pct=round(extra_dd, 1),
    )


def apply_tier_delta_to_metrics(
    pm: RoutePhysicsMetrics, delta: ProvisionTierDelta
) -> RoutePhysicsMetrics:
    """Apply ProvisionTierDelta to RoutePhysicsMetrics preserving exact integer cashflow identity."""
    gross = max(0, int(pm.expected_gross_loot) - int(delta.gross_loot_loss))
    prov = int(delta.provision_gold)
    repair = int(pm.expected_repair_cost) + int(delta.extra_repair)
    aff = round(min(100.0, float(pm.affliction_risk_pct) + delta.extra_aff_pct), 1)
    dd = round(min(100.0, float(pm.deaths_door_risk_pct) + delta.extra_dd_pct), 1)
    return pm.model_copy(
        update={
            "expected_gross_loot": gross,
            "expected_provision_cost": prov,
            "expected_repair_cost": repair,
            "expected_net_cashflow": gross - prov - repair,
            "affliction_risk_pct": aff,
            "deaths_door_risk_pct": dd,
        }
    )


def build_route_tier_deltas(
    quest: QuestSnapshot,
    heroes: list[HeroSnapshot],
    provs: ProvisionPlanSet,
    gd: GameData,
    *,
    torch_strat: str,
    snapshot: SaveSnapshot,
    gross_steady: int,
    l2_cache: dict[object, dict[str, tuple[int, float, bool]]] | None = None,
) -> dict[str, ProvisionTierDelta]:
    """Compute steady/budget/fallback tier deltas sharing one Layer-2 curio evaluation per party."""
    steady_p = int(provs.steady_plan.total_cost)
    _, free_t = collect_free_hero_items(heroes, gd)
    purge_info = _sanitarium_purge_gold(heroes, gd, snapshot.game_mode, snapshot)
    ev_id = snapshot.town_event.id if snapshot.town_event else None
    ck = (quest.index, quest.dungeon, quest.difficulty, quest.length, torch_strat, ev_id, purge_info[0], round(purge_info[1], 1), tuple(sorted(free_t.items())))
    l2_map = l2_cache.get(ck) if l2_cache is not None else None
    if l2_map is None:
        ev_mod = resolve_provision_event_modifiers(ev_id, gd)
        l2_map = _compute_curio_roi_layer2(quest, heroes, free_t, gd, ev_mod, snapshot.game_mode, snapshot, torch_strat)
        if l2_cache is not None:
            l2_cache[ck] = l2_map
    deltas: dict[str, ProvisionTierDelta] = {
        "steady": ProvisionTierDelta(steady_p, 0, 0, 0.0, 0.0, 0.0),
        "fallback": compute_provision_tier_delta(
            quest, heroes, provs, gd, tier="fallback", torch_strat=torch_strat, snapshot=snapshot,
            gross_steady=gross_steady, l2_map=l2_map, purge_info=purge_info,
        ),
    }
    if int(provs.budget_plan.total_cost) < steady_p:
        deltas["budget"] = compute_provision_tier_delta(
            quest, heroes, provs, gd, tier="budget", torch_strat=torch_strat, snapshot=snapshot,
            gross_steady=gross_steady, l2_map=l2_map, purge_info=purge_info,
        )
    return deltas


def build_top_route_warnings(
    selected_heroes: list[HeroSnapshot],
    boss_checks: list[BossCheckItem],
    level_cliff_warning: WarningItem | None,
    tier: str,
    gd: GameData,
) -> list[WarningItem]:
    """Assemble structured top-route warnings for afflicted/high-stress/boss/deficit states."""
    out: list[WarningItem] = []
    if aff := [h for h in selected_heroes if h.is_afflicted()]:
        desc = "、".join(
            f"{h.name}(已折磨·{affliction_name_zh(h.affliction_type_id, gd)}，压{h.stress:.0f})" for h in aff
        )
        out.append(
            WarningItem(
                severity="danger", code="HERO_AFFLICTED",
                message=(
                    f"已折磨出征高危警示：本周首选阵容含已折磨英雄 {desc}，"
                    "折磨不会在降至 100 压以下后自动解除，进本会向队友传染加压、拒奶乱动并面临 200 压心脏病风险！"
                    "返程后请尽快送入教堂/酒馆休整 1 周即可 100% 解除折磨。"
                ),
            )
        )
    if hs := [h for h in selected_heroes if (not h.is_afflicted()) and h.stress >= 80.0]:
        names = "、".join(f"{h.name}(压{h.stress:.0f})" for h in hs)
        out.append(WarningItem(severity="warn", code="HIGH_STRESS", message=f"高压出征警示：本周首选阵容含高压英雄 {names}，副本中极易触发折磨，建议优先短本并做好随时撤退准备。"))
    if failed := [c.name for c in boss_checks if not c.passed]:
        out.append(WarningItem(severity="danger", code="BOSS_CHECK_FAIL", message=f"Boss 机制高危警示：首选路线存在未通过项（{'、'.join(failed)}），建议先补齐对应人员/饰品后再出征。"))
    if level_cliff_warning is not None:
        out.append(level_cliff_warning)
    if tier == "fallback":
        out.append(WarningItem(severity="danger", code="GOLD_DEFICIT", message="当前金币极低，不足以购齐基础补给，已切换为零成本探荒兜底方案。"))
    return out


def available_provision_gold(econ_result: EconSolveResult) -> int:
    """Compute liquid gold available for expedition provisions after Week-0 town actions."""
    gold_start = int(econ_result.g_pre.get(0, 0)) + int(econ_result.t0_spend)
    town_spend = sum(int(v) for v in econ_result.t0_action_real_costs.values())
    return max(0, gold_start - town_spend)


def resolve_alt_provision_tier(
    steady_cost: int, budget_cost: int, has_budget_delta: bool, avail_gold: int
) -> str:
    """Select affordable provision tier for Rank #2/#3 routes from post-town liquidity."""
    if avail_gold >= steady_cost:
        return "steady"
    if avail_gold >= budget_cost and has_budget_delta:
        return "budget"
    return "fallback"


def prune_large_candidates(
    cands: list[Any], quest: QuestSnapshot, pinned: set[int], banned: set[int], max_cands: int = 8
) -> list[Any]:
    """Role-preserving pre-filter for large rosters (>=16) keeping top level-appropriate heroes."""
    active = [c for c in cands if c.hero.guid not in banned]
    if len(active) <= max_cands:
        return active
    exp_lv = 0 if quest.difficulty <= 1 else (3 if quest.difficulty <= 3 else 5)
    ranked = sorted(
        active,
        key=lambda c: (
            25.0 * max(0, exp_lv - int(c.hero.resolve_level))
            - 6.0 * (int(c.hero.weapon_rank) + int(c.hero.armour_rank))
            + (80.0 if c.hero.is_afflicted() else 0.0) + 0.5 * float(c.hero.stress)
            - float(c.quirk_bonus) - (0.0 if c.is_from_coach else 2.0),
            int(c.hero.guid),
        ),
    )
    kept: list[Any] = [c for c in ranked if c.hero.guid in pinned]
    seen = {c.hero.guid for c in kept}
    role_slots: list[tuple[Any, int]] = [
        (lambda c: any(sk.heal_max > 0 for sk in c.skills.values()), 1),
        (lambda c: any(sk.stun_chance > 0 or sk.can_hit_backline for sk in c.skills.values()), 2),
        (lambda c: any(sk.is_guard for sk in c.skills.values()), 1),
        (lambda c: any(sk.move_forward or sk.move_back for sk in c.skills.values()), 1),
        (lambda c: any(sk.stress_heal > 0 for sk in c.skills.values()), 1),
    ]
    if quest.quest_type.lower() != "kill_boss":
        role_slots.append((lambda c: c.hero.hero_class == "antiquarian", 1))
    if quest.length >= 2:
        role_slots.append((lambda c: bool(c.anti_ambush), 1))
    for pred, quota in role_slots:
        got = 0
        for c in ranked:
            if got >= quota:
                break
            if c.hero.guid not in seen and pred(c):
                kept.append(c)
                seen.add(c.hero.guid)
                got += 1
    cls_cnt: dict[str, int] = {}
    for c in kept:
        cls_cnt[c.hero.hero_class] = cls_cnt.get(c.hero.hero_class, 0) + 1
    for cap_cls in (2, 99):
        for c in ranked:
            if len(kept) >= max_cands:
                break
            if c.hero.guid not in seen and cls_cnt.get(c.hero.hero_class, 0) < cap_cls:
                kept.append(c)
                seen.add(c.hero.guid)
                cls_cnt[c.hero.hero_class] = cls_cnt.get(c.hero.hero_class, 0) + 1
    return sorted(kept, key=lambda c: (c.is_from_coach, c.hero.guid))
