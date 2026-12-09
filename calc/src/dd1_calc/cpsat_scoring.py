"""Skill fit, hero position scoring, skill CP-SAT builders, and boss taboos."""

from __future__ import annotations

from dataclasses import dataclass

from ortools.sat.python import cp_model

from dd1_calc.boss_rules import BossProfile, _triggers_wilbur_retaliation
from dd1_calc.combat_threats import DungeonThreatProfile
from dd1_calc.gamedata import GameData
from dd1_calc.models import HeroSnapshot, QuestSnapshot, RiskMode
from dd1_calc.scoring import score_quirk
from dd1_calc.skill_profiles import (
    SkillCapability,
    get_hero_skill_capabilities,
    has_anti_ambush_camping,
    is_active_combat_skill as is_active_combat_skill,
    is_substantive_attack_skill,
    is_substantive_backline_skill as is_substantive_backline_skill,
)

# Unified CP-SAT integer scaling: 1.0 panel point (~= 1% combat gain) == 12 integer units.
SCORE_SCALE: int = 12


@dataclass(frozen=True)
class CandidateHero:
    hero: HeroSnapshot
    is_from_coach: bool
    skills: dict[str, SkillCapability]
    anti_ambush: bool
    quirk_bonus: float
    curio_region_bonus: float = 0.0


def build_candidate_hero(
    hero: HeroSnapshot, quest: QuestSnapshot, threat: DungeonThreatProfile, gamedata: GameData, *,
    is_from_coach: bool = False, torch_level: float = 85.0, curio_region_bonus: float = 0.0,
) -> CandidateHero:
    """Build a CandidateHero from a HeroSnapshot using torch- and tier-aware quirk scoring."""
    skills = get_hero_skill_capabilities(hero, gamedata)
    is_healer = any(sk.heal_max > 0 for sk in skills.values())
    q_bonus = sum(
        score_quirk(
            q, gamedata, threat.dungeon, threat.primary_enemy_type,
            hero_stress=hero.stress, is_healer=is_healer, hero_class=hero.hero_class,
            torch_level=torch_level, difficulty=quest.difficulty,
            weapon_rank=hero.weapon_rank, armour_rank=hero.armour_rank,
        )[0]
        for q in hero.quirks
    )
    return CandidateHero(
        hero=hero, is_from_coach=is_from_coach, skills=skills,
        anti_ambush=has_anti_ambush_camping(hero, gamedata),
        quirk_bonus=q_bonus, curio_region_bonus=curio_region_bonus,
    )


def prepare_candidates(
    heroes: list[CandidateHero | HeroSnapshot], quest: QuestSnapshot,
    threat: DungeonThreatProfile, gamedata: GameData,
    torch_level: float = 85.0, recompute_quirks: bool = False,
) -> list[CandidateHero]:
    """Normalize HeroSnapshot/CandidateHero inputs and attach curio-tag region routing scores."""
    from dd1_calc.cpsat_synergy import build_region_curio_profile, hero_curio_region_adjustment

    reg_prof = build_region_curio_profile(quest.dungeon, gamedata)
    out: list[CandidateHero] = []
    for item in heroes:
        if not isinstance(item, CandidateHero):
            adj = hero_curio_region_adjustment(item, quest.dungeon, gamedata, reg_prof)
            out.append(build_candidate_hero(item, quest, threat, gamedata, torch_level=torch_level, curio_region_bonus=adj))
            continue
        adj = item.curio_region_bonus if (item.curio_region_bonus != 0.0 and not recompute_quirks) else hero_curio_region_adjustment(item.hero, quest.dungeon, gamedata, reg_prof)
        if recompute_quirks:
            out.append(build_candidate_hero(item.hero, quest, threat, gamedata, is_from_coach=item.is_from_coach, torch_level=torch_level, curio_region_bonus=adj))
        elif adj != item.curio_region_bonus:
            out.append(CandidateHero(item.hero, item.is_from_coach, item.skills, item.anti_ambush, item.quirk_bonus, adj))
        else:
            out.append(item)
    return out


def is_locked_skill(cand: CandidateHero, sid: str) -> bool:
    unlocked = set(cand.hero.unlocked_combat_skills) | set(cand.hero.selected_combat_skills)
    return bool(unlocked) and (sid not in unlocked)


def allowed_skill_ids(
    cand: CandidateHero, can_unlock: bool, banned_unlocks: set[str] | None = None
) -> list[str]:
    avail = sorted(cand.skills.keys())
    unlocked = set(cand.hero.unlocked_combat_skills) | set(cand.hero.selected_combat_skills)
    if not unlocked:
        return avail
    if not can_unlock:
        return [sid for sid in avail if sid in unlocked] or avail
    if banned_unlocks:
        return [sid for sid in avail if (sid in unlocked) or (sid not in banned_unlocks)] or avail
    return avail


def is_boss_banned_skill(sk: SkillCapability, boss: BossProfile | None, gamedata: GameData) -> bool:
    """Whether equipping this skill violates a hard boss taboo (shared Wilbur check + Riposte)."""
    if boss is None:
        return False
    return (boss.forbid_backline_aoe and _triggers_wilbur_retaliation(sk, gamedata)) or (
        boss.forbid_riposte and sk.is_riposte
    )


def boss_ban_penalty(sk: SkillCapability, boss: BossProfile | None, gamedata: GameData) -> int:
    if boss is None:
        return 0
    pen = 1500 if (boss.forbid_riposte and sk.is_riposte) else 0
    if boss.forbid_backline_aoe and _triggers_wilbur_retaliation(sk, gamedata):
        pen += 1200
    return pen


def skill_fit_score(sk: SkillCapability, threat: DungeonThreatProfile, boss: BossProfile | None) -> int:
    val = 30
    if sk.can_hit_backline:
        val += 75 if is_substantive_backline_skill(sk) else 30
    val += (115 if sk.is_aoe else (140 if sk.heal_max >= 3 else 60)) if sk.heal_max > 0 else (30 if sk.self_heal > 0 else 0)
    val += (65 if sk.is_party_stress_heal else 55) if sk.stress_heal > 0 else (20 if sk.self_stress_heal > 0 else 0)
    if sk.stun_chance > 0:
        val += (95 if sk.is_aoe else 70) if sk.can_hit_backline else 45
    if sk.blight_dot > 0:
        val += 45 if threat.backline_blight_res <= 0.35 else -15
    if sk.bleed_dot > 0:
        val += 45 if threat.backline_bleed_res <= 0.35 else (-50 if threat.backline_bleed_res >= 1.5 else -10)
    val += (35 if (sk.clears_ally_bleed and threat.bleed_threat >= 0.6) else 0) + (35 if (sk.clears_ally_blight and threat.blight_threat >= 0.6) else 0)
    if not sk.is_friendly and not sk.is_self:
        val += int(round(max(0.0, 1.0 + sk.dmg_mod) * 35))
    if boss:
        val += (260 if (boss.key == "swine" and sk.clears_mark) else 0) + (320 if (boss.require_guard and sk.is_guard) else 0)
        if boss.require_dot_count > 0 and (sk.bleed_dot > 0 or sk.blight_dot > 0):
            val += 70 if sk.is_aoe else 40
    return val


def hero_position_base_score(
    cand: CandidateHero, pos: int, quest: QuestSnapshot,
    risk_mode: RiskMode, boss: BossProfile | None, can_unlock: bool,
    banned_unlocks: set[str] | None = None,
) -> int:
    h = cand.hero
    allowed_skills = [cand.skills[sid] for sid in allowed_skill_ids(cand, can_unlock, banned_unlocks)]
    usable = [sk for sk in allowed_skills if pos in sk.launch_ranks]
    if not usable:
        return -5000
    underlevel_pen = max(0, max(0, quest.difficulty - 1) - h.resolve_level) * 260
    gear_bonus = (h.weapon_rank + h.armour_rank) * 35
    quirk_pts = int(round((cand.quirk_bonus + cand.curio_region_bonus) * SCORE_SCALE))

    stress_mult = {"steady": 1.45, "balanced": 1.0, "bold": 0.65}[risk_mode]
    raw_stress = (520 + (h.stress - 80.0) * 18.0) if h.stress >= 80.0 else ((120 + (h.stress - 50.0) * 8.0) if h.stress >= 50.0 else ((h.stress - 25.0) * 3.0 if h.stress >= 25.0 else 0.0))
    stress_pen = int(round(raw_stress * stress_mult))
    affliction_pen = int(round(900 * stress_mult)) if h.is_afflicted() else 0

    eff_hp = h.base_max_hp if h.base_max_hp > 0 else h.max_hp
    pos_fit = len(usable) * 22 + (35 if (pos <= 2 and eff_hp >= 26) else 0) + (30 if (pos >= 3 and eff_hp <= 24) else 0)
    pos_fit += (-600 if len(usable) == 1 else 0) + (4 if (pos == 4 and sum(1 for sk in allowed_skills if 2 in sk.launch_ranks) < 2) else 0)
    primary_heals = [sk for sk in allowed_skills if sk.heal_max >= 3 and not sk.is_aoe]
    if primary_heals:
        pos_fit += 75 if any(pos in sk.launch_ranks for sk in primary_heals) else -115
        if any((not sk.is_friendly) and (not sk.is_self) for sk in allowed_skills) and not any(
            (not sk.is_friendly) and (not sk.is_self) for sk in usable
        ):
            pos_fit -= 90
    else:
        atk_by_rank = [sum(1 for sk in allowed_skills if r in sk.launch_ranks and is_substantive_attack_skill(sk)) for r in range(1, 5)]
        if max(atk_by_rank) >= 2 and atk_by_rank[pos - 1] <= 1:
            pos_fit -= 450 if atk_by_rank[pos - 1] == 0 else 200
    aoe_heals = [sk for sk in allowed_skills if sk.heal_max > 0 and sk.is_aoe]
    if aoe_heals and not any(pos in sk.launch_ranks for sk in aoe_heals):
        pos_fit -= 80
    if boss and boss.require_guard and any(sk.is_guard and pos in sk.launch_ranks for sk in allowed_skills):
        pos_fit += 380
    if quest.length >= 2 and cand.anti_ambush:
        pos_fit += 95
    return 200 + gear_bonus + quirk_pts + pos_fit - stress_pen - affliction_pen - underlevel_pen + (-55 if cand.is_from_coach else 0)


def _is_fixed_skill_hero(
    cand: CandidateHero, pool: list[str], unlocked: set[str], boss: BossProfile | None, gamedata: GameData
) -> bool:
    if not unlocked or len(pool) > 4 or any(sid not in unlocked for sid in pool):
        return False
    return not (boss and (boss.forbid_backline_aoe or boss.forbid_riposte) and any(is_boss_banned_skill(cand.skills[sid], boss, gamedata) for sid in pool))


def _skill_role_keys(sk: SkillCapability) -> tuple[str, ...]:
    return tuple(k for k, ok in (("bk", is_substantive_backline_skill(sk)), ("hl", sk.heal_max > 0), ("st", sk.stun_chance > 0), ("gd", sk.is_guard)) if ok)


def _add_rank_legality(
    model: cp_model.CpModel, hero_idx: int, cand: CandidateHero, party_size: int,
    pool: list[str], unlocked: set[str], max_afford: int,
    x: dict[tuple[int, int], cp_model.IntVar], s: dict[tuple[int, str], cp_model.IntVar],
) -> None:
    stats = []
    for p in range(1, party_size + 1):
        at_sids = [sid for sid in pool if p in cand.skills[sid].launch_ranks]
        act_sids = [sid for sid in at_sids if is_active_combat_skill(cand.skills[sid])]
        un_p = sum(1 for sid in at_sids if (not unlocked) or (sid in unlocked))
        un_act = sum(1 for sid in act_sids if (not unlocked) or (sid in unlocked))
        mp = min(len(at_sids), un_p + max_afford) if unlocked else len(at_sids)
        ma = min(len(act_sids), un_act + max_afford) if unlocked else len(act_sids)
        stats.append((p, at_sids, act_sids, mp, ma))
    has_multi = any(mp >= 2 for _, _, _, mp, _ in stats)
    has_act_multi = any(mp >= 2 and ma >= 1 for _, _, _, mp, ma in stats)
    for p, at_sids, act_sids, mp, ma in stats:
        if not at_sids or (has_multi and mp < 2) or (has_act_multi and ma < 1):
            model.Add(x[(hero_idx, p)] == 0)
        else:
            model.Add(sum(s[(hero_idx, sid)] for sid in at_sids) >= (2 if has_multi else 1) * x[(hero_idx, p)])
            if has_act_multi:
                model.Add(sum(s[(hero_idx, sid)] for sid in act_sids) >= x[(hero_idx, p)])


def add_hero_skill_constraints(
    model: cp_model.CpModel, hero_idx: int, cand: CandidateHero, party_size: int,
    yi: cp_model.IntVar, x: dict[tuple[int, int], cp_model.IntVar],
    s: dict[tuple[int, str], cp_model.IntVar], boss: BossProfile | None,
    gamedata: GameData, can_unlock: bool, max_afford_extra: int,
    banned_unlocks: set[str] | None = None,
) -> None:
    """Add per-hero 4-skill selection, anti-paralyze rank legality, and hard boss taboos."""
    unlocked = set(cand.hero.unlocked_combat_skills) | set(cand.hero.selected_combat_skills)
    pool = allowed_skill_ids(cand, can_unlock, banned_unlocks)
    if _is_fixed_skill_hero(cand, pool, unlocked, boss, gamedata):
        for sid in pool:
            s[(hero_idx, sid)] = yi
        usable_p = {p: [cand.skills[sid] for sid in pool if p in cand.skills[sid].launch_ranks] for p in range(1, party_size + 1)}
        has_multi = any(len(sks) >= 2 for sks in usable_p.values())
        has_act_multi = any(len(sks) >= 2 and any(is_active_combat_skill(sk) for sk in sks) for sks in usable_p.values())
        for p, sks in usable_p.items():
            if not sks or (has_multi and len(sks) < 2) or (has_act_multi and not any(is_active_combat_skill(sk) for sk in sks)):
                model.Add(x[(hero_idx, p)] == 0)
        return
    s_vars: list[cp_model.IntVar] = []
    for sid in pool:
        sv = model.NewBoolVar(f"s_{hero_idx}_{sid}")
        s[(hero_idx, sid)] = sv
        model.Add(sv <= yi)
        s_vars.append(sv)
    unlocked_cnt = sum(1 for sid in pool if sid in unlocked) if unlocked else len(pool)
    min_eq = min(4, unlocked_cnt)
    max_eq = min(4, len(pool), unlocked_cnt + max_afford_extra) if unlocked else min(4, len(pool))
    if min_eq == max_eq:
        model.Add(sum(s_vars) == max_eq * yi)
    else:
        model.Add(sum(s_vars) >= min_eq * yi)
        model.Add(sum(s_vars) <= max_eq * yi)
    _add_rank_legality(model, hero_idx, cand, party_size, pool, unlocked, max_afford_extra, x, s)
    if boss and (boss.forbid_backline_aoe or boss.forbid_riposte):
        safe_u = [sid for sid in pool if (not unlocked or sid in unlocked) and not is_boss_banned_skill(cand.skills[sid], boss, gamedata)]
        has_safe_rank = any(sum(1 for sid in safe_u if p in cand.skills[sid].launch_ranks) >= min(2, len(safe_u)) for p in range(1, party_size + 1))
        if len(safe_u) >= min_eq and has_safe_rank:
            for sid in pool:
                if is_boss_banned_skill(cand.skills[sid], boss, gamedata):
                    model.Add(s[(hero_idx, sid)] == 0)


def _finalize_hero_role_extras(
    model: cp_model.CpModel, hero_idx: int, cand: CandidateHero, yi: cp_model.IntVar,
    t: dict[tuple[int, str], cp_model.IntVar], trinket_ids: list[str],
    boss: BossProfile | None, has_guard: bool,
    role_vars: dict[str, list[cp_model.LinearExpr]], obj: list[cp_model.LinearExpr],
) -> None:
    if cand.anti_ambush:
        role_vars["amb"].append(yi)
    if boss and boss.require_dd_trinkets and "dd_trinket" in trinket_ids and has_guard and (hero_idx, "dd_trinket") in t:
        gd_dd = model.NewBoolVar(f"gd_dd_{hero_idx}")
        model.Add(gd_dd <= role_vars["gd"][-1])
        model.Add(gd_dd <= t[(hero_idx, "dd_trinket")])
        obj.append(150 * gd_dd)


def _add_fixed_skill_objective(
    model: cp_model.CpModel, hero_idx: int, cand: CandidateHero, party_size: int,
    yi: cp_model.IntVar, x: dict[tuple[int, int], cp_model.IntVar],
    s: dict[tuple[int, str], cp_model.IntVar], u_map: dict[tuple[int, str], cp_model.IntVar],
    t: dict[tuple[int, str], cp_model.IntVar], trinket_ids: list[str],
    threat: DungeonThreatProfile, boss: BossProfile | None, gamedata: GameData,
    obj: list[cp_model.LinearExpr], role_vars: dict[str, list[cp_model.LinearExpr]],
) -> None:
    role_pos: dict[str, set[int]] = {"bk": set(), "hl": set(), "st": set(), "gd": set()}
    for sid, sk in sorted(cand.skills.items()):
        if (hero_idx, sid) not in s:
            continue
        fit, ban_pen = skill_fit_score(sk, threat, boss), boss_ban_penalty(sk, boss, gamedata)
        vp_ranks = [p for p in range(1, party_size + 1) if p in sk.launch_ranks]
        valid_p = [x[(hero_idx, p)] for p in vp_ranks]
        if not valid_p:
            obj.append((-120 - ban_pen) * yi)
            continue
        u_expr: cp_model.LinearExpr = yi if len(valid_p) == party_size else sum(valid_p)
        obj.append(fit * u_expr - 45 * (yi - u_expr) - ban_pen * yi)
        if sk.marks_target or sk.bonus_vs_marked or sk.is_guarded_by_ally or sk.is_riposte or sk.is_guard:
            if len(valid_p) == party_size:
                u_map[(hero_idx, sid)] = yi
            elif len(valid_p) == 1:
                u_map[(hero_idx, sid)] = valid_p[0]
            else:
                uv = model.NewBoolVar(f"u_{hero_idx}_{sid}")
                model.Add(uv == u_expr)
                u_map[(hero_idx, sid)] = uv
        for rk in _skill_role_keys(sk):
            role_pos[rk].update(vp_ranks)
    for key, rset in role_pos.items():
        if rset:
            role_vars[key].append(yi if len(rset) == party_size else sum(x[(hero_idx, p)] for p in sorted(rset)))
    _finalize_hero_role_extras(model, hero_idx, cand, yi, t, trinket_ids, boss, bool(role_pos["gd"]), role_vars, obj)


def add_hero_skill_objective(
    model: cp_model.CpModel, hero_idx: int, cand: CandidateHero, party_size: int,
    yi: cp_model.IntVar, x: dict[tuple[int, int], cp_model.IntVar],
    s: dict[tuple[int, str], cp_model.IntVar], u_map: dict[tuple[int, str], cp_model.IntVar],
    t: dict[tuple[int, str], cp_model.IntVar], trinket_ids: list[str],
    threat: DungeonThreatProfile, boss: BossProfile | None, gamedata: GameData,
    unlock_pen: int, obj: list[cp_model.LinearExpr], role_vars: dict[str, list[cp_model.LinearExpr]],
) -> None:
    """Score equipped skills by rank usability, record u[(i, sid)] indicators, and collect role vars."""
    if all((hero_idx, sid) not in s or s[(hero_idx, sid)] is yi for sid in cand.skills):
        _add_fixed_skill_objective(model, hero_idx, cand, party_size, yi, x, s, u_map, t, trinket_ids, threat, boss, gamedata, obj, role_vars)
        return
    trigs: dict[str, list[cp_model.IntVar]] = {"bk": [], "hl": [], "st": [], "gd": []}
    for sid, sk in sorted(cand.skills.items()):
        if (hero_idx, sid) not in s:
            continue
        fit, ban_pen = skill_fit_score(sk, threat, boss), boss_ban_penalty(sk, boss, gamedata)
        c_pen = unlock_pen if is_locked_skill(cand, sid) else 0
        valid_p = [x[(hero_idx, p)] for p in range(1, party_size + 1) if p in sk.launch_ranks]
        if not valid_p:
            obj.append((-120 - c_pen - ban_pen) * s[(hero_idx, sid)])
            continue
        if len(valid_p) == party_size:
            u = s[(hero_idx, sid)]
        else:
            u = model.NewBoolVar(f"u_{hero_idx}_{sid}")
            model.Add(u <= s[(hero_idx, sid)])
            model.Add(u <= sum(valid_p))
            if fit + 45 < 0:
                model.Add(u >= s[(hero_idx, sid)] + sum(valid_p) - 1)
        u_map[(hero_idx, sid)] = u
        obj.append(fit * u - 45 * (s[(hero_idx, sid)] - u) - (c_pen + ban_pen) * s[(hero_idx, sid)])
        for rk in _skill_role_keys(sk):
            trigs[rk].append(u)
    for key, trig in trigs.items():
        if trig:
            ind = model.NewBoolVar(f"{key}_{hero_idx}")
            model.Add(ind <= sum(trig))
            role_vars[key].append(ind)
    _finalize_hero_role_extras(model, hero_idx, cand, yi, t, trinket_ids, boss, bool(trigs["gd"]), role_vars, obj)


def add_role_coverage_objectives(
    model: cp_model.CpModel, quest: QuestSnapshot, boss: BossProfile | None,
    risk_mode: RiskMode, role_vars: dict[str, list[cp_model.LinearExpr]], obj: list[cp_model.LinearExpr],
) -> None:
    """Add party-level heal, stun, backline-reach, anti-ambush, and boss-guard coverage bonuses."""
    for vname, arr, w in (
        ("has_heal", role_vars["hl"], {"steady": 360, "balanced": 260, "bold": 140}[risk_mode]),
        ("has_stun", role_vars["st"], 180),
        ("has_amb", role_vars["amb"] if quest.length >= 2 else [], {"steady": 340, "balanced": 260, "bold": 150}[risk_mode]),
        ("has_grd", role_vars["gd"] if (boss and boss.require_guard) else [], 2200),
    ):
        if arr:
            ind = model.NewBoolVar(vname)
            model.Add(ind <= sum(arr))
            obj.append(w * ind)
    if role_vars["bk"]:
        back_cap = model.NewIntVar(0, min(3, len(role_vars["bk"])), "back_cap")
        model.Add(back_cap <= sum(role_vars["bk"]))
        obj.append(170 * back_cap)
