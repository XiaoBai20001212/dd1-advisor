"""Single-source hero valuation (N_keep/V_restock_wait) and tier-scaled gear/skill physics EV."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from dd1_calc import econ_models as em, econ_pricing as ep
from dd1_calc.econ_valuation_helpers import (  # noqa: F401
    antiquarian_bonus_per_interaction, build_building_and_nomad_actions, collect_unbuilt_upgrades,
    compute_campaign_deadline_state, compute_endogenous_terminal_heirloom_values, darkness_bonus_draws,
    derive_role_class_sets, estimate_level_cliff, estimate_loot_table_gold, estimate_route_raw_inflow,
    evaluate_building_upgrade_ev, evaluate_trinket_marginal_wk, nomad_option_value, trinket_sell_salvage,
)
from dd1_calc.facility_rules import sanitarium_disease_cost, sanitarium_quirk_cost
from dd1_calc.gamedata import GameData, parse_target_spec
from dd1_calc.models import HeroQuirk, HeroSnapshot, SaveSnapshot
from dd1_calc.quest_geometry import geometry_for_length
from dd1_calc.scoring import score_quirk
from dd1_calc.scoring_buffs import derive_hero_context

ACTIONABLE_NEG_QUIRK_GOLD_WK: float = -90.0
COACH_HEALTHY_STRESS_CAP: float = 45.0


@dataclass(frozen=True)
class HeroKeepBreakdown:
    """Single-source breakdown of V_hero, V_restock_wait, rehab cost, and N_keep."""

    v_reset: float
    pos_gold_wk: float
    v_restock_wait: float
    keep_ceiling: float
    relief_cost: int
    quirk_fix_cost: int
    total_rehab_cost: int
    n_keep: float
    tier_drop_wk: float


def quirk_weekly_gold_value(
    quirk_id: str, hero_class: str, gamedata: GameData, role_sets: dict[str, set[str]] | None = None
) -> float:
    qdef = gamedata.quirks.get(quirk_id)
    if qdef is None:
        return 0.0
    if qdef.keep_loot:
        return -720.0
    if not qdef.buffs and not qdef.curio_tag and not qdef.is_disease:
        return 0.0
    roles = role_sets if role_sets is not None else derive_role_class_sets(gamedata)
    hq = HeroQuirk(id=quirk_id, is_positive=qdef.is_positive, is_disease=qdef.is_disease)
    pts, _, _ = score_quirk(hq, gamedata, is_healer=(hero_class in roles["main_healer"]), hero_class=hero_class)
    val = pts * 45.0
    if qdef.curio_tag and not qdef.is_positive:
        val = min(val, -140.0 * max(0.5, qdef.curio_tag_chance or 0.5))
    return min(val, -260.0) if qdef.is_disease else round(val, 1)


def is_actionable_negative_quirk(
    quirk: HeroQuirk, hero_class: str, gamedata: GameData, role_sets: dict[str, set[str]] | None = None
) -> bool:
    """Single-source threshold deciding whether a negative quirk warrants sanitarium removal."""
    if quirk.is_positive or quirk.is_disease:
        return False
    qdef = gamedata.quirks.get(quirk.id)
    if qdef is not None and (qdef.keep_loot or qdef.curio_tag):
        return True
    if qdef is not None and not qdef.buffs:
        return False
    return quirk_weekly_gold_value(quirk.id, hero_class, gamedata, role_sets) <= ACTIONABLE_NEG_QUIRK_GOLD_WK


def hero_reset_value(hero: HeroSnapshot, snapshot: SaveSnapshot, gamedata: GameData) -> float:
    gear = sum(
        ep.hero_gear_upgrade_cost(hero.hero_class, s, r, snapshot, gamedata)
        for s, mx in (("weapon", hero.weapon_rank), ("armour", hero.armour_rank))
        for r in range(1, min(mx, 4) + 1)
    )
    hdef, skill = gamedata.heroes.get(hero.hero_class), 0
    if hdef:
        sample = next(iter(hdef.combat_skills), "")
        if sample and len(hero.unlocked_combat_skills) > 4:
            skill += (len(hero.unlocked_combat_skills) - 4) * ep.hero_skill_upgrade_cost(
                hero.hero_class, sample, 0, snapshot, gamedata
            )
        for sid, lv in hero.combat_skill_levels.items():
            if sid in hdef.combat_skills:
                skill += sum(
                    ep.hero_skill_upgrade_cost(hero.hero_class, sid, step, snapshot, gamedata)
                    for step in range(1, min(lv, 4) + 1)
                )
    locked = sum(1 for q in hero.quirks if q.is_positive and q.is_locked) * ep.sanitarium_lock_positive_cost(
        hero.resolve_level, snapshot, gamedata
    )
    thresholds = gamedata.progression.resolve_level_thresholds or [0, 2, 8, 14, 24, 36, 48]
    lv_idx = max(0, min(int(hero.resolve_level), len(thresholds) - 1))
    return float(gear + skill + locked) + (max(float(hero.resolve_xp), float(thresholds[lv_idx])) / 3.0) * 600.0


def compute_tier_drop_weekly(
    snapshot: SaveSnapshot, gamedata: GameData, routes: list[em.RouteEconCandidate] | None = None
) -> float:
    """Dynamic weekly tier-drop delta (clamped to [400, 1200] gold) from available routes/quests."""
    if routes:
        paid = [r for r in routes if r.provision_gold > 0] or list(routes)
        nets = [r.expected_raw_inflow - r.provision_gold - r.expected_repair_cost for r in paid]
        if len(nets) >= 2:
            return round(max(400.0, min(1200.0, max(nets) - min(nets))), 1)
    lv5_plus = sum(1 for h in snapshot.roster if h.is_living() and h.resolve_level >= 5)
    quests = [q for q in snapshot.quests if q.dungeon.lower() != "darkestdungeon" or lv5_plus >= 4] or list(snapshot.quests)
    if not quests:
        return 800.0
    if len(quests) >= 2:
        revs = [
            float(q.rewards.gold) + geometry_for_length(q.length).battles * (220.0 + 70.0 * q.difficulty)
            for q in quests
        ]
        if (span := (max(revs) - min(revs)) * 0.45) > 1e-6:
            return round(max(400.0, min(1200.0, span)), 1)
    max_d = max((q.difficulty for q in quests), default=1)
    return 600.0 if max_d <= 1 else (850.0 if max_d <= 3 else 1100.0)


def restock_wait_value(
    hero_class: str, roster_classes: list[str], coach_slots: int, gamedata: GameData,
    tier_drop_wk: float = 800.0, role_sets: dict[str, set[str]] | None = None, *,
    living_count: int | None = None, exclude_self: bool = True,
) -> float:
    """Closed-form V_restock_wait(h) anchored to living roster count and clamped tier_drop_wk."""
    roles = role_sets if role_sets is not None else derive_role_class_sets(gamedata)
    n_cls = max(1, len(gamedata.heroes))
    n_min = 1 if (len(roster_classes) if living_count is None else int(living_count)) < 12 else 2
    drop = max(400.0, min(1200.0, float(tier_drop_wk)))
    best = 0.0
    for role in ("main_healer", "pure_guard", "back_stun"):
        if hero_class in roles[role]:
            rem = sum(1 for c in roster_classes if c in roles[role]) - (1 if exclude_self else 0)
            if rem < n_min:
                best = max(best, min(8.0, n_cls / max(1, coach_slots * len(roles[role]))) * drop)
    return round(best, 1)


def compute_restock_wait_value(
    hero: HeroSnapshot, snapshot: SaveSnapshot, gamedata: GameData, *,
    tier_drop_wk: float | None = None, role_sets: dict[str, set[str]] | None = None,
    routes: list[em.RouteEconCandidate] | None = None,
) -> float:
    """Single-source snapshot V_restock_wait(h): living n_min + zero-wait healthy coach supply."""
    living = [h for h in snapshot.roster if h.is_living()]
    living_cls = [h.hero_class for h in living]
    coach_cls = [
        r.hero_class for r in snapshot.stage_coach_recruits
        if (not r.is_afflicted()) and r.stress < COACH_HEALTHY_STRESS_CAP and r.guid != hero.guid
    ]
    drop = compute_tier_drop_weekly(snapshot, gamedata, routes) if tier_drop_wk is None else tier_drop_wk
    return restock_wait_value(
        hero.hero_class, [*living_cls, *coach_cls], ep.stage_coach_recruit_slots(snapshot, gamedata),
        gamedata, tier_drop_wk=drop, role_sets=role_sets,
        living_count=len(living_cls), exclude_self=any(h.guid == hero.guid for h in living),
    )


def compute_hero_keep_value(
    hero: HeroSnapshot, snapshot: SaveSnapshot, gamedata: GameData, *, w_life: float = 12.0,
    tier_drop_wk: float | None = None, events: ep.TownEventModifiers | None = None,
    role_sets: dict[str, set[str]] | None = None, routes: list[em.RouteEconCandidate] | None = None,
) -> HeroKeepBreakdown:
    """Single-source N_keep(h) honoring TownEventModifiers, dynamic tier_drop, and unified quirk rules."""
    ev_m = events if events is not None else ep.extract_town_event_modifiers(snapshot, gamedata)
    roles = role_sets if role_sets is not None else derive_role_class_sets(gamedata)
    drop = compute_tier_drop_weekly(snapshot, gamedata, routes) if tier_drop_wk is None else tier_drop_wk
    pos_wk = sum(
        max(0.0, quirk_weekly_gold_value(q.id, hero.hero_class, gamedata, roles))
        for q in hero.quirks if q.is_positive
    )
    v_reset = hero_reset_value(hero, snapshot, gamedata)
    v_wait = compute_restock_wait_value(hero, snapshot, gamedata, tier_drop_wk=drop, role_sets=roles, routes=routes)
    keep_ceil = round(v_reset + pos_wk * w_life + v_wait, 1)
    relief_cost = 0
    if hero.is_afflicted() or hero.stress >= 65.0:
        opts = ep.event_legal_relief_options(hero, snapshot, gamedata, ev_m, t=0) or ep.event_legal_relief_options(
            hero, snapshot, gamedata, ev_m, t=1
        )
        relief_cost = opts[0][2] if opts else int(round(1000 * gamedata.activity_cost_multiplier(hero.resolve_level, snapshot.game_mode)))
    quirk_cost = 0
    for q in hero.quirks:
        if q.is_positive:
            continue
        if q.is_disease:
            quirk_cost += ep.effective_activity_cost(sanitarium_disease_cost(hero.resolve_level, snapshot, gamedata), "disease_treatment", 0, ev_m)
        elif is_actionable_negative_quirk(q, hero.hero_class, gamedata, roles):
            quirk_cost += ep.effective_activity_cost(sanitarium_quirk_cost(hero.resolve_level, q.is_locked, snapshot, gamedata), "treatment", 0, ev_m)
    tot_rehab = relief_cost + quirk_cost
    return HeroKeepBreakdown(
        round(v_reset, 1), round(pos_wk, 1), v_wait, keep_ceil, relief_cost, quirk_cost,
        tot_rehab, round(keep_ceil - float(tot_rehab), 1), drop,
    )


def hero_rehab_cost(hero: HeroSnapshot, snapshot: SaveSnapshot, gamedata: GameData, events: ep.TownEventModifiers | None = None) -> int:
    return compute_hero_keep_value(hero, snapshot, gamedata, events=events).total_rehab_cost


def hero_keep_net_value(
    hero: HeroSnapshot, snapshot: SaveSnapshot, gamedata: GameData,
    w_life: float = 12.0, tier_drop_wk: float | None = None, events: ep.TownEventModifiers | None = None,
) -> float:
    return compute_hero_keep_value(hero, snapshot, gamedata, w_life=w_life, tier_drop_wk=tier_drop_wk, events=events).n_keep


def estimate_route_repair_cost(
    party: list[HeroSnapshot], end_stresses: dict[int, float], aff_probs: dict[int, float],
    disease_probs: dict[int, float], keep_heroes: set[int], snapshot: SaveSnapshot, gamedata: GameData,
    events: ep.TownEventModifiers | None = None, death_probs: dict[int, float] | None = None,
) -> float:
    ev_m, rr, total = events or ep.extract_town_event_modifiers(snapshot, gamedata), gamedata.rules.raw_rules, 0.0
    q_delta = (float(rr.get("negStress100Success", 0.5)) - float(rr.get("negStress0Success", 0.3))) * 0.5
    for h in party:
        if h.guid not in keep_heroes and h.resolve_level == 0 and hero_keep_net_value(h, snapshot, gamedata, events=ev_m) < 0.0:
            continue
        surv = max(0.0, 1.0 - float((death_probs or {}).get(h.guid, 0.0)))
        if surv <= 0.0:
            continue
        opts = ep.event_legal_relief_options(h, snapshot, gamedata, ev_m, t=0)
        rel_c = opts[0][2] if opts else int(round(1000 * gamedata.activity_cost_multiplier(h.resolve_level, snapshot.game_mode)))
        end_s = max(0.0, min(200.0, end_stresses.get(h.guid, h.stress)))
        p_rel = min(1.0, max(aff_probs.get(h.guid, 0.0), max(0.0, (end_s - 45.0) / 55.0)))
        dis_c = ep.effective_activity_cost(sanitarium_disease_cost(h.resolve_level, snapshot, gamedata), "disease_treatment", 0, ev_m)
        qrk_c = ep.effective_activity_cost(sanitarium_quirk_cost(h.resolve_level, False, snapshot, gamedata), "treatment", 0, ev_m)
        total += surv * (p_rel * rel_c + min(1.0, disease_probs.get(h.guid, 0.0)) * dis_c + (min(100.0, end_s) / 100.0) * q_delta * qrk_c)
    return round(total, 1)


def estimate_route_tail_loss(
    party: list[HeroSnapshot], death_probs: dict[int, float], aff_probs: dict[int, float],
    snapshot: SaveSnapshot, gamedata: GameData, kappa_death: float = 1.0,
    deaths_door_risk_pct: float = 0.0, t1_suppression_pct: float = 100.0, affliction_risk_pct: float = 0.0,
) -> float:
    roles, base = derive_role_class_sets(gamedata), 0.0
    healthy_by_cls: dict[str, list[tuple[int, int]]] = {}
    for o in (*snapshot.roster, *snapshot.stage_coach_recruits):
        if o.is_living() and o.status.lower() in ("available", "idle", "") and (not o.is_afflicted()) and o.stress < 50.0:
            healthy_by_cls.setdefault(o.hero_class, []).append((o.guid, o.resolve_level))
    for h in party:
        v_rst = hero_reset_value(h, snapshot, gamedata)
        pos_v = sum(max(0.0, quirk_weekly_gold_value(q.id, h.hero_class, gamedata, roles)) for q in h.quirks if q.is_positive) * 12.0
        has_backup = any(
            og != h.guid and (olv >= h.resolve_level or h.resolve_level <= 1)
            for og, olv in healthy_by_cls.get(h.hero_class, ())
        )
        if h.stress >= 92.0 and hero_keep_net_value(h, snapshot, gamedata) < 0.0:
            aff_unit = 5400.0
        elif has_backup and not h.is_afflicted():
            aff_unit = 950.0 + min(350.0, max(0.0, pos_v - 3000.0) * 0.15)
        else:
            aff_unit = 2500.0 + min(1800.0, max(0.0, pos_v - 1500.0) * 0.38)
        death_unit = max(1200.0, v_rst + pos_v * 0.45)
        base += death_probs.get(h.guid, 0.0) * death_unit * kappa_death + aff_probs.get(h.guid, 0.0) * aff_unit
    tot_deaths = sum(death_probs.get(h.guid, 0.0) for h in party)
    wipe_pen = max(0.0, tot_deaths - 1.5) * 2800.0 * kappa_death
    extra = (
        wipe_pen
        + max(0.0, float(deaths_door_risk_pct)) * 50.0 * kappa_death
        + max(0.0, 40.0 - float(t1_suppression_pct)) * 18.0
        + max(0.0, float(affliction_risk_pct) - 25.0) * 8.0
    )
    return round(base + extra, 1)


def gear_tier_relevance_weight(to_rank: int, max_quest_diff: int) -> float:
    """5B guard: discount premature Lv3-4 gear investment while estate only faces apprentice quests."""
    if to_rank <= 2 or max_quest_diff >= 5:
        return 1.0
    return (0.45 if to_rank == 3 else 0.30) if max_quest_diff <= 1 else (1.0 if to_rank == 3 else 0.75)


def _tier_difficulty_scale(to_rank: int, max_quest_diff: int, hero_reset_val: float | None = None) -> float:
    rel = gear_tier_relevance_weight(to_rank, max_quest_diff)
    if max_quest_diff <= 1:
        diff_m = 1.0
    elif max_quest_diff <= 3:
        diff_m = 1.35 if to_rank <= 2 else 1.65
    elif max_quest_diff <= 5:
        diff_m = 1.60 if to_rank <= 2 else (2.10 if to_rank == 3 else 2.55)
    else:
        diff_m = 1.70 if to_rank <= 2 else (2.30 if to_rank == 3 else 2.90)
    reset_m = 1.0 if hero_reset_val is None else 1.0 + min(0.30, max(0.0, (hero_reset_val - 4000.0) / 40000.0))
    return diff_m * rel * reset_m


def _class_direct_attack_share(hero_class: str, gamedata: GameData, difficulty: int = 5) -> float:
    def _compute() -> float:
        ctx = derive_hero_context(hero_class, gamedata, difficulty=difficulty)
        hdef = gamedata.heroes.get(hero_class)
        if not hdef or not hdef.combat_skills:
            return ctx.attack_share
        mults: list[float] = []
        for levels in hdef.combat_skills.values():
            if not levels:
                continue
            sk, spec = levels[-1], parse_target_spec(levels[-1].target_spec)
            if (not spec.is_friendly) and (not spec.is_self) and sk.atk > 0:
                mults.append(min(1.35, max(0.0, 1.0 + float(sk.dmg_mod)) * (1.35 if spec.is_aoe else 1.0)))
            else:
                mults.append(0.0)
        return min(1.0, ctx.attack_share * (0.25 + 0.95 * (sum(mults) / max(1, len(mults)))))

    return gamedata.cached(("econ_direct_atk_share", hero_class, difficulty), _compute)


def weapon_upgrade_weekly_ev(
    hero_class: str, from_rank: int, to_rank: int, gamedata: GameData,
    max_quest_diff: int = 5, hero_reset_val: float | None = None,
) -> tuple[float, float]:
    hdef = gamedata.heroes.get(hero_class)
    if not hdef or to_rank >= len(hdef.weapons) or from_rank < 0:
        return (0.0, 0.0)
    w0, w1 = hdef.weapons[from_rank], hdef.weapons[to_rank]
    ctx = derive_hero_context(hero_class, gamedata, difficulty=max(1, max_quest_diff))
    eff_sh = _class_direct_attack_share(hero_class, gamedata, max(1, max_quest_diff))
    dw = ((w1.dmg_min + w1.dmg_max) - (w0.dmg_min + w0.dmg_max)) * 0.5
    pts = (dw / 10.5) * 100.0 * eff_sh + (w1.spd - w0.spd) * (ctx.spd_sensitivity * 0.14) + (w1.crit - w0.crit) * 170.0 * max(0.35, eff_sh)
    sc = _tier_difficulty_scale(to_rank, max_quest_diff, hero_reset_val)
    return (round(pts * 11.5 * sc, 1), round(pts * 4.5 * sc, 1))


def armour_upgrade_weekly_ev(
    hero_class: str, from_rank: int, to_rank: int, gamedata: GameData,
    max_quest_diff: int = 5, hero_reset_val: float | None = None,
) -> tuple[float, float]:
    hdef = gamedata.heroes.get(hero_class)
    if not hdef or to_rank >= len(hdef.armours) or from_rank < 0:
        return (0.0, 0.0)
    a0, a1 = hdef.armours[from_rank], hdef.armours[to_rank]
    ehp0, ehp1 = a0.hp / max(0.15, 0.88 - a0.def_), a1.hp / max(0.15, 0.88 - a1.def_)
    pts = 60.0 * (ehp1 - ehp0) / max(1.0, ehp0)
    sc = _tier_difficulty_scale(to_rank, max_quest_diff, hero_reset_val)
    return (round(pts * 10.5 * sc, 1), round(pts * 7.5 * sc, 1))


def _is_proc_effect(e: Any) -> bool:
    return bool(e.stun or e.dot_bleed or e.dot_poison or e.push or e.pull or e.shuffle_target)


def skill_upgrade_weekly_ev(
    hero_class: str, skill_id: str, from_lv: int, to_lv: int, gamedata: GameData,
    max_quest_diff: int = 5, hero_reset_val: float | None = None,
) -> tuple[float, float]:
    """Physics-scaled weekly EV for combat skill upgrades (ACC/CRIT/heal/proc/DOT/stress-heal)."""
    hdef = gamedata.heroes.get(hero_class)
    levels = hdef.combat_skills.get(skill_id) if hdef else None
    if not levels or from_lv < 0 or to_lv >= len(levels):
        return (0.0, 0.0)
    sk0, sk1, spec = levels[from_lv], levels[to_lv], parse_target_spec(levels[to_lv].target_spec)
    pts = (
        max(0.0, float(sk1.atk) - float(sk0.atk)) * 140.0
        + max(0.0, float(sk1.crit_mod) - float(sk0.crit_mod)) * 180.0
        + max(0.0, float(sk1.dmg_mod) - float(sk0.dmg_mod)) * 45.0
    )
    h0, h1 = ((sk0.heal_min or 0) + (sk0.heal_max or 0)) * 0.5, ((sk1.heal_min or 0) + (sk1.heal_max or 0)) * 0.5
    if h1 > h0:
        pts += (h1 - h0) * (18.0 if spec.is_aoe else 8.5)
    eff0 = [gamedata.effects[e] for e in sk0.effects if e in gamedata.effects]
    eff1 = [gamedata.effects[e] for e in sk1.effects if e in gamedata.effects]
    proc_d = sum(e.chance for e in eff1 if _is_proc_effect(e)) - sum(e.chance for e in eff0 if _is_proc_effect(e))
    dot_d = sum((e.dot_bleed or 0) + (e.dot_poison or 0) for e in eff1) - sum((e.dot_bleed or 0) + (e.dot_poison or 0) for e in eff0)
    sh_d = sum(e.stress_heal or 0 for e in eff1) - sum(e.stress_heal or 0 for e in eff0)
    pts += min(8.0, max(0.0, proc_d) * 40.0) + max(0.0, float(dot_d)) * 5.5 + max(0.0, float(sh_d)) * 6.0
    pts = max(6.0, min(28.0, 8.0 if (pts < 6.0 and sk1.effects != sk0.effects) else pts))
    sc = _tier_difficulty_scale(to_lv, max_quest_diff, hero_reset_val)
    return (round(pts * 7.5 * sc, 1), round(pts * 3.0 * sc, 1))


def quirk_lock_cliff_weekly(resolve_level: int, snapshot: SaveSnapshot, gamedata: GameData) -> float:
    diff = sanitarium_quirk_cost(resolve_level, True, snapshot, gamedata) - sanitarium_quirk_cost(resolve_level, False, snapshot, gamedata)
    return float(gamedata.rules.quirk_chance_to_lock_negative) * diff
