"""Explicit CP-SAT party synergies (dance, mark, guard/riposte) and curio-tag region routing."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from ortools.sat.python import cp_model

from dd1_calc.boss_rules import BossProfile
from dd1_calc.cpsat_scoring import SCORE_SCALE, CandidateHero, is_active_combat_skill
from dd1_calc.gamedata import GameData
from dd1_calc.models import HeroSnapshot
from dd1_calc.quest_geometry import curio_region_for_dungeon


@dataclass(frozen=True)
class RegionCurioProfile:
    region_name: str
    region_tag_counts: Mapping[str, int]
    all_tag_counts: Mapping[str, int]
    region_total: int
    all_total: int
    has_exclusive_purge: bool

@dataclass(frozen=True)
class SynergyHandles:
    dance_vars: tuple[cp_model.IntVar, ...]
    mark_vars: tuple[cp_model.IntVar, ...]
    guard_riposte_vars: tuple[cp_model.IntVar, ...]

def _norm_region(name: str) -> str:
    return "".join(name.lower().split())

def _any_ind(model: cp_model.CpModel, name: str, terms: list[cp_model.IntVar]) -> cp_model.IntVar:
    v = model.NewBoolVar(name)
    model.Add(v <= sum(terms))
    return v


def build_region_curio_profile(dungeon: str, gamedata: GameData) -> RegionCurioProfile:
    """Aggregate curio tags and region-exclusive free quirk-purge curios via quest_geometry."""
    ck = ("region_curio_profile", len(gamedata.curios), dungeon.lower().strip())

    def _build() -> RegionCurioProfile:
        region_name = curio_region_for_dungeon(dungeon)
        target_norm = _norm_region(region_name)
        reg_tags: dict[str, int] = {}
        all_tags: dict[str, int] = {}
        reg_total = all_total = 0
        has_purge = False
        for cid, cdef in gamedata.curios.items():
            if cid.startswith("tutorial_"):
                continue
            cnorm = _norm_region(cdef.region)
            if cnorm == target_norm:
                reg_total += 1
                for tag in cdef.tags:
                    reg_tags[tag] = reg_tags.get(tag, 0) + 1
                has_purge = has_purge or any(
                    it.result_type == "Purge" and any(r.value == "negative" for r in it.results)
                    for it in cdef.item_interactions
                )
            elif cnorm == "all" and "Goal" not in cdef.tags and cid not in ("secret_stash", "incursion_knapsack"):
                all_total += 1
                for tag in cdef.tags:
                    all_tags[tag] = all_tags.get(tag, 0) + 1
        return RegionCurioProfile(
            region_name, MappingProxyType(reg_tags), MappingProxyType(all_tags),
            reg_total, all_total, has_purge,
        )

    return gamedata.cached(ck, _build)


def hero_curio_region_adjustment(
    hero: HeroSnapshot, dungeon: str, gamedata: GameData, profile: RegionCurioProfile | None = None
) -> float:
    """Score 21 compulsive curio_tag quirks by region overlap + free-purge region bonus (panel scale)."""
    prof = profile or build_region_curio_profile(dungeon, gamedata)
    eff_total = max(1.0, prof.region_total + 0.35 * prof.all_total)
    delta_pts = purge_bonus = 0.0
    for quirk in hero.quirks:
        qdef = gamedata.quirks.get(quirk.id)
        if qdef is None:
            continue
        tag = (qdef.curio_tag or "").strip()
        if tag:
            hit_ratio = (
                (1.0 if (prof.region_total + prof.all_total) > 0 else 0.0) if tag.lower() == "all"
                else (prof.region_tag_counts.get(tag, 0) + 0.35 * prof.all_tag_counts.get(tag, 0)) / eff_total
            )
            if hit_ratio > 0.0:
                delta_pts -= (18.0 if qdef.keep_loot else 10.0) * hit_ratio * (0.60 + float(qdef.curio_tag_chance))
        if prof.has_exclusive_purge and (not quirk.is_positive) and (not quirk.is_disease) and (not quirk.is_locked):
            purge_bonus += 3.0 if (qdef.keep_loot or tag) else (1.5 if qdef.buffs else 0.0)
    return delta_pts + min(4.5, purge_bonus)


def _hero_rank_safety(
    model: cp_model.CpModel, i: int, cand: CandidateHero, pos: int,
    yi: cp_model.IntVar, s: dict[tuple[int, str], cp_model.IntVar],
    cache: dict[tuple[int, int], bool | cp_model.IntVar],
) -> bool | cp_model.IntVar:
    """True/False or BoolVar indicating hero i is combat-safe at rank pos under equipped skills s."""
    if (hit := cache.get((i, pos))) is not None:
        return hit
    s_pool = [sid for sid in sorted(cand.skills) if (i, sid) in s]
    at_p = [sid for sid in s_pool if pos in cand.skills[sid].launch_ranks]
    act_p = [sid for sid in at_p if is_active_combat_skill(cand.skills[sid])]
    if len(at_p) < 2 or not act_p:
        cache[(i, pos)] = False
        return False
    is_fixed = all(s[(i, sid)] is yi for sid in s_pool)
    main_h = [sid for sid in s_pool if cand.skills[sid].heal_max >= 3 and not cand.skills[sid].is_aoe]
    aoe_h = [sid for sid in s_pool if cand.skills[sid].heal_max > 0 and cand.skills[sid].is_aoe]
    broken_h = [
        *(sid for sid in main_h if pos not in cand.skills[sid].launch_ranks and not any(pos in cand.skills[m].launch_ranks for m in main_h)),
        *(sid for sid in aoe_h if pos not in cand.skills[sid].launch_ranks and not any(pos in cand.skills[a].launch_ranks for a in aoe_h)),
    ]
    if is_fixed:
        res: bool | cp_model.IntVar = not broken_h
        cache[(i, pos)] = res
        return res
    drop_max = max(0, len(s_pool) - 4)
    if (len(at_p) - drop_max >= 2) and (len(act_p) - drop_max >= 1) and not broken_h:
        cache[(i, pos)] = True
        return True
    sf = model.NewBoolVar(f"sf_{i}_{pos}")
    model.Add(sum(s[(i, sid)] for sid in at_p) >= 2 * sf)
    model.Add(sum(s[(i, sid)] for sid in act_p) >= sf)
    for h_sid in broken_h:
        model.Add(sf + s[(i, h_sid)] <= 1)
    cache[(i, pos)] = sf
    return sf


def _add_rank_actor(
    model: cp_model.CpModel, name: str, x_pos: cp_model.IntVar, skill_vars: list[cp_model.IntVar],
    sf_a: bool | cp_model.IntVar, sf_b: bool | cp_model.IntVar,
) -> cp_model.IntVar:
    v = model.NewBoolVar(name)
    model.Add(v <= x_pos)
    model.Add(v <= sum(skill_vars))
    if sf_a is not True:
        model.Add(v <= sf_a)
    if sf_b is not True:
        model.Add(v <= sf_b)
    return v


def _add_dance_and_conflicts(
    model: cp_model.CpModel, candidates: list[CandidateHero], party_size: int,
    x: dict[tuple[int, int], cp_model.IntVar], y: list[cp_model.IntVar],
    s: dict[tuple[int, str], cp_model.IntVar], obj: list[cp_model.LinearExpr],
) -> tuple[cp_model.IntVar, ...]:
    n = len(candidates)
    sf_cache: dict[tuple[int, int], bool | cp_model.IntVar] = {}
    unsafe_cache: dict[tuple[int, int], cp_model.IntVar | None] = {}
    safe_grp_cache: dict[tuple[int, int], list[cp_model.IntVar]] = {}

    def safety(idx: int, pos: int) -> bool | cp_model.IntVar:
        return _hero_rank_safety(model, idx, candidates[idx], pos, y[idx], s, sf_cache)

    def unsafe_at(pt: int, dst: int) -> cp_model.IntVar | None:
        if (pt, dst) in unsafe_cache:
            return unsafe_cache[(pt, dst)]
        always_bad = [x[(h, pt)] for h in range(n) if safety(h, dst) is False]
        dyn_bad = [(x[(h, pt)], sf) for h in range(n) if isinstance((sf := safety(h, dst)), cp_model.IntVar)]
        if not always_bad and not dyn_bad:
            unsafe_cache[(pt, dst)] = None
            return None
        ub = model.NewBoolVar(f"ub_{pt}_{dst}")
        if always_bad:
            model.Add(ub >= sum(always_bad))
        for xh, sf in dyn_bad:
            model.Add(ub >= xh - sf)
        unsafe_cache[(pt, dst)] = ub
        return ub

    def safe_group(pt: int, dst: int) -> list[cp_model.IntVar]:
        if (pt, dst) in safe_grp_cache:
            return safe_grp_cache[(pt, dst)]
        terms: list[cp_model.IntVar] = []
        for h in range(n):
            sf_a, sf_b = safety(h, pt), safety(h, dst)
            if sf_a is False or sf_b is False:
                continue
            if sf_a is True and sf_b is True:
                terms.append(x[(h, pt)])
            else:
                ok = model.NewBoolVar(f"ok_{pt}_{dst}_{h}")
                model.Add(ok <= x[(h, pt)])
                if sf_a is not True:
                    model.Add(ok <= sf_a)
                if sf_b is not True:
                    model.Add(ok <= sf_b)
                terms.append(ok)
        safe_grp_cache[(pt, dst)] = terms
        return terms

    dance_all, dance_strong = [], []
    if party_size >= 2:
        r1_ok, r2_ok = [], []
        for j, cj in enumerate(candidates):
            r2_sids = [sid for sid in sorted(cj.skills) if (j, sid) in s and cj.skills[sid].move_forward >= 1 and 2 in cj.skills[sid].launch_ranks]
            sf_j1, sf_j2 = safety(j, 1), safety(j, 2)
            if r2_sids and sf_j1 is not False and sf_j2 is not False:
                r2_ok.append(_add_rank_actor(model, f"r2f_{j}", x[(j, 2)], [s[(j, sid)] for sid in r2_sids], sf_j1, sf_j2))
        for p_i in range(1, party_size):
            for step in (1, 2, 3):
                actors = [
                    (i, [s[(i, sid)] for sid in sorted(ci.skills) if (i, sid) in s and ci.skills[sid].move_back == step and p_i in ci.skills[sid].launch_ranks])
                    for i, ci in enumerate(candidates)
                ]
                actors = [(i, svs) for i, svs in actors if svs]
                if not actors:
                    continue
                if p_i == 1 and step == 1:
                    for i, svs in actors:
                        sf_i1, sf_i2 = safety(i, 1), safety(i, 2)
                        if sf_i1 is not False and sf_i2 is not False:
                            r1_ok.append(_add_rank_actor(model, f"r1b_{i}", x[(i, 1)], svs, sf_i1, sf_i2))
                dest = min(party_size, p_i + step)
                pushed = list(range(p_i + 1, dest + 1))
                ubs = [(pt, ub) for pt in pushed if (ub := unsafe_at(pt, pt - 1)) is not None]
                if ubs:
                    act = model.NewBoolVar(f"bk_act_p{p_i}_k{step}")
                    for i, svs in actors:
                        for sv in svs:
                            model.Add(act >= x[(i, p_i)] + sv - 1)
                    for pt, ub in ubs:
                        conf = model.NewBoolVar(f"bk_c_p{p_i}_k{step}_t{pt}")
                        model.Add(conf >= act + ub - 1)
                        obj.append(-15 * SCORE_SCALE * conf)
        if r1_ok and r2_ok:
            dv = model.NewBoolVar("d12_loop")
            model.Add(dv <= sum(r1_ok))
            model.Add(dv <= sum(r2_ok))
            dance_all.append(dv)
            dance_strong.append(dv)

    for p_i in (p for p in (3, 4) if p <= party_size):
        for step in (1, 2, 3):
            dest = max(1, p_i - step)
            if dest >= p_i:
                continue
            actors = [
                (i, [s[(i, sid)] for sid in sorted(ci.skills) if (i, sid) in s and ci.skills[sid].move_forward == step and p_i in ci.skills[sid].launch_ranks])
                for i, ci in enumerate(candidates)
            ]
            actors = [(i, svs) for i, svs in actors if svs]
            if not actors:
                continue
            pushed = [p_i - d for d in range(1, p_i - dest + 1)]
            af_ok = [
                _add_rank_actor(model, f"af_{i}_p{p_i}_k{step}", x[(i, p_i)], svs, sf_src, sf_dst)
                for i, svs in actors
                if (sf_src := safety(i, p_i)) is not False and (sf_dst := safety(i, dest)) is not False
            ]
            if af_ok:
                groups = [safe_group(pt, pt + 1) for pt in pushed]
                if all(groups):
                    dv = model.NewBoolVar(f"dfwd_p{p_i}_k{step}")
                    model.Add(dv <= sum(af_ok))
                    for g in groups:
                        model.Add(dv <= sum(g))
                    dance_all.append(dv)
                    if step >= 2:
                        dance_strong.append(dv)
            ubs = [(pt, ub) for pt in pushed if (ub := unsafe_at(pt, pt + 1)) is not None]
            if ubs:
                act = model.NewBoolVar(f"fwd_act_p{p_i}_k{step}")
                for i, svs in actors:
                    for sv in svs:
                        model.Add(act >= x[(i, p_i)] + sv - 1)
                for pt, ub in ubs:
                    conf = model.NewBoolVar(f"fwd_c_p{p_i}_k{step}_t{pt}")
                    model.Add(conf >= act + ub - 1)
                    obj.append(-10 * SCORE_SCALE * conf)

    if dance_all:
        obj.append(int(round(7.0 * SCORE_SCALE)) * _any_ind(model, "syn_dance_any", dance_all))
    if dance_strong:
        obj.append(int(round(2.5 * SCORE_SCALE)) * _any_ind(model, "syn_dance_strong", dance_strong))
    return tuple(dance_all)


def _add_mark_synergy(
    model: cp_model.CpModel, candidates: list[CandidateHero],
    u: dict[tuple[int, str], cp_model.IntVar], obj: list[cp_model.LinearExpr],
) -> tuple[cp_model.IntVar, ...]:
    markers, payoffs, actors = [], [], []
    for i, cand in enumerate(candidates):
        m_u = [u[(i, sid)] for sid, sk in cand.skills.items() if sk.marks_target and (i, sid) in u]
        p_u = [u[(i, sid)] for sid, sk in cand.skills.items() if sk.bonus_vs_marked and (i, sid) in u]
        parts = ([_any_ind(model, f"mk_{i}", m_u)] if m_u else []) + ([_any_ind(model, f"mp_{i}", p_u)] if p_u else [])
        if not parts:
            continue
        if m_u:
            markers.append(parts[0])
        if p_u:
            payoffs.append(parts[-1])
        actors.append(_any_ind(model, f"ma_{i}", parts))
    if not markers or not payoffs or len(actors) < 2:
        return ()
    ms1 = model.NewBoolVar("mark_syn_1")
    for lhs, rhs in ((ms1, sum(markers)), (ms1, sum(payoffs)), (2 * ms1, sum(actors))):
        model.Add(lhs <= rhs)
    obj.append(int(round(6.0 * SCORE_SCALE)) * ms1)
    out = [ms1]
    if len(payoffs) >= 2 and len(actors) >= 3:
        ms2 = model.NewBoolVar("mark_syn_2")
        for lhs, rhs in ((ms2, sum(markers)), (2 * ms2, sum(payoffs)), (3 * ms2, sum(actors))):
            model.Add(lhs <= rhs)
        obj.append(int(round(3.0 * SCORE_SCALE)) * ms2)
        out.append(ms2)
    return tuple(out)


def _add_guard_riposte_synergy(
    model: cp_model.CpModel, candidates: list[CandidateHero], y: list[cp_model.IntVar],
    u: dict[tuple[int, str], cp_model.IntVar], boss: BossProfile | None, gamedata: GameData,
    obj: list[cp_model.LinearExpr],
) -> tuple[cp_model.IntVar, ...]:
    pm_vars, rip_vars, grd_by_idx, squishy = [], [], {}, set()
    for i, cand in enumerate(candidates):
        pm_u = [u[(i, sid)] for sid, sk in cand.skills.items() if sk.is_guarded_by_ally and (i, sid) in u]
        rp_u = [u[(i, sid)] for sid, sk in cand.skills.items() if sk.is_riposte and (i, sid) in u]
        gd_u = [u[(i, sid)] for sid, sk in cand.skills.items() if sk.is_guard and (i, sid) in u]
        if pm_u:
            pm_vars.append(_any_ind(model, f"pm_{i}", pm_u))
        if rp_u:
            rip_vars.append(_any_ind(model, f"rp_{i}", rp_u))
        if gd_u:
            grd_by_idx[i] = _any_ind(model, f"gd_syn_{i}", gd_u)
        hdef = gamedata.heroes.get(cand.hero.hero_class)
        lv0_hp = hdef.armours[0].hp if (hdef and hdef.armours) else int(cand.hero.base_max_hp or cand.hero.max_hp or 24)
        if lv0_hp <= 23:
            squishy.add(i)
    out: list[cp_model.IntVar] = []
    if pm_vars and rip_vars and not (boss and boss.forbid_riposte):
        pr = model.NewBoolVar("syn_protect_riposte")
        for rhs in (sum(pm_vars), sum(rip_vars)):
            model.Add(pr <= rhs)
        obj.append(int(round(8.0 * SCORE_SCALE)) * pr)
        out.append(pr)
    if grd_by_idx and squishy:
        distinct = [y[idx] if idx in squishy else grd_by_idx[idx] for idx in sorted(set(grd_by_idx) | squishy)]
        if len(distinct) >= 2:
            gs = model.NewBoolVar("syn_guard_squishy")
            for lhs, rhs in ((gs, sum(grd_by_idx.values())), (gs, sum(y[j] for j in sorted(squishy))), (2 * gs, sum(distinct))):
                model.Add(lhs <= rhs)
            obj.append(int(round(6.0 * SCORE_SCALE)) * gs)
            out.append(gs)
    return tuple(out)


def add_party_synergies(
    model: cp_model.CpModel, candidates: list[CandidateHero], party_size: int,
    x: dict[tuple[int, int], cp_model.IntVar], y: list[cp_model.IntVar],
    s: dict[tuple[int, str], cp_model.IntVar], u: dict[tuple[int, str], cp_model.IntVar],
    boss: BossProfile | None, gamedata: GameData, can_unlock: bool, obj: list[cp_model.LinearExpr],
) -> SynergyHandles:
    """Attach dance, mark, and guard/riposte synergies (panel-aligned) plus true shuffle conflicts."""
    _ = can_unlock
    return SynergyHandles(
        dance_vars=_add_dance_and_conflicts(model, candidates, party_size, x, y, s, obj),
        mark_vars=_add_mark_synergy(model, candidates, u, obj),
        guard_riposte_vars=_add_guard_riposte_synergy(model, candidates, y, u, boss, gamedata, obj),
    )
