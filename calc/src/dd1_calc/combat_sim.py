"""Thin compatibility facade forwarding to the Wave-2 real-AI battle & CRN expedition engine."""

from __future__ import annotations

import hashlib
import math
import random

from dd1_calc.combat_battle import (
    PROT_HARD_CAP as PROT_HARD_CAP,
    BattleRules,
    CompiledHero,
    CompiledHeroSkill,
    HeroState,
    apply_dmg_and_prot as apply_dmg_and_prot,
    exact_hit_prob as exact_hit_prob,
    run_single_battle,
)
from dd1_calc.combat_encounters import CompiledMonster, CompiledMonsterSkill
from dd1_calc.combat_hero import build_atk_by_rank
from dd1_calc.combat_expedition import (
    ExpeditionSimResult as ExpeditionSimResult,
    ParetoCandidateInput as ParetoCandidateInput,
    ParetoSelectedCandidate as ParetoSelectedCandidate,
    select_pareto_candidates as select_pareto_candidates,
    simulate_expedition_crn as simulate_expedition_crn,
)
from dd1_calc.combat_threats import DungeonThreatProfile, HeroCombatMetrics
from dd1_calc.gamedata import RulesData
from dd1_calc.monster_ai import CompiledBrain

_EMPTY_BRAIN = CompiledBrain("legacy_bridge", {}, (), (), {}, 1.0, (), (1, "", 0.0, 1.0))
_ZERO_TACT = (False, False, False, False, 0.0, 0.0, False)
_ZERO_PBUF = (0, 0.0, 0.0, 0.0)
_ZERO_MODE = (False, (), (), 0, 0.0)
_ZERO_MISC = (False, False, False, False, 0.0)


def _mk_legacy_skill(
    sid: str, tgt_m: int, flags: tuple[bool, bool, bool, bool],
    combat: tuple[float, float, float], heal: tuple[int, int, float, int, int] = (0, 0, 0.0, 0, 0),
    stress: tuple[float, bool, int, float] = (0.0, False, 0, 0.0),
    dots: tuple[float, int, int, float, int] = (0.0, 0, 0, 0.0, 3), stall_inv: bool = False,
) -> CompiledHeroSkill:
    return CompiledHeroSkill(
        sid, (1, 2, 3, 4), (15, tgt_m), flags, combat, heal, stress, dots,
        _ZERO_TACT, _ZERO_PBUF, _ZERO_MODE, stall_inv, _ZERO_MISC, (0, 0),
    )


def _hero_from_metrics(m: HeroCombatMetrics) -> CompiledHero:
    sks: list[CompiledHeroSkill] = []
    if m.single_heal_max > 0 or (m.heal_max > 0 and not m.is_aoe_heal):
        h0, h1 = (m.single_heal_min, m.single_heal_max) if m.single_heal_max > 0 else (m.heal_min, m.heal_max)
        sks.append(_mk_legacy_skill("hs", 15, (True, False, False, False), (1.0, -1.0, 0.0), heal=(h0, h1, 0.0, 0, 0)))
    if m.aoe_heal_max > 0 or (m.heal_max > 0 and m.is_aoe_heal):
        h0, h1 = (m.aoe_heal_min, m.aoe_heal_max) if m.aoe_heal_max > 0 else (m.heal_min, m.heal_max)
        sks.append(_mk_legacy_skill("ha", 15, (True, False, True, False), (1.0, -1.0, 0.0), heal=(h0, h1, 0.0, 0, 0)))
    if m.backline_ctrl_stun > 0.0:
        sks.append(_mk_legacy_skill(
            "cb", 12, (False, False, m.backline_ctrl_aoe, m.backline_ctrl_is_crit_valid),
            (m.backline_ctrl_acc, m.backline_ctrl_dmg_mod, m.backline_crit),
            dots=(m.backline_ctrl_stun, 0, 0, 0.0, 3), stall_inv=True,
        ))
    if m.can_hit_backline:
        sks.append(_mk_legacy_skill(
            "ab", 12, (False, False, m.backline_is_aoe, m.backline_is_crit_valid),
            (m.backline_acc, m.backline_dmg_mod, m.backline_crit),
            dots=(m.backline_stun_chance, m.backline_bleed_dot, m.backline_blight_dot, m.backline_dot_chance, 3),
            stall_inv=True,
        ))
    if m.can_hit_front and m.front_acc > 0.0:
        sks.append(_mk_legacy_skill(
            "af", 3, (False, False, False, m.front_is_crit_valid),
            (m.front_acc, m.front_dmg_mod, m.front_crit), stall_inv=True,
        ))
    if m.stress_heal > 0.0:
        sks.append(_mk_legacy_skill("sh", 15, (True, False, False, False), (1.0, -1.0, 0.0), stress=(m.stress_heal, False, 0, 0.0)))
    t_sks = tuple(sks)
    off_sks = tuple(s for s in t_sks if not s.flags[0] and not s.flags[1])
    buckets = (
        tuple(s for s in t_sks if not s.flags[2] and (s.heal_cfg[0] + s.heal_cfg[1]) >= 6),
        tuple(s for s in t_sks if s.flags[2] and (s.heal_cfg[0] + s.heal_cfg[1]) >= 3),
        tuple(s for s in t_sks if s.heal_cfg[1] > 0),
        tuple(s for s in t_sks if s.stress_cfg[0] > 0.0),
        (), (), (), (), None, off_sks, (),
    )
    d0 = m.backline_dmg_min or m.front_dmg_min
    d1 = m.backline_dmg_max or m.front_dmg_max
    tact_m = (1 if (buckets[0] or buckets[1] or buckets[2]) else 0) | (8 if buckets[3] else 0)
    return CompiledHero(
        m.guid, f"h{m.guid}", "legacy", m.position,
        (m.max_hp, m.hp, m.stress, m.is_afflicted or m.stress >= 100.0),
        (d0, d1, 0.0, 0.0, m.buff_dmg_mod, 0.0),
        (m.spd, m.dodge, m.prot, m.dmg_recv_mod, m.stress_recv_mod, m.heal_done_mod, 0.0),
        (0.0, 0.0, 0.0), (0, 0.0, 0.0, 0.0, 0.0, 0.0), (0, 0.0, 0.0, 0.0, 0.0, 0.0),
        (0.3, m.bleed_res, m.blight_res, 0.3, 0.3, 0.3, 0.67, 0.2),
        (0.0, 0.0, 0.0, 0.0, 0.0, 0.0), (0.0, 1.0, 0.0), False, t_sks, False, buckets, {},
        False, build_atk_by_rank(off_sks, (d0 + d1) * 0.5, m.buff_dmg_mod, 0.0, 0.0), tact_m,
    )


def _group_from_threat(t: DungeonThreatProfile) -> tuple[CompiledMonster, ...]:
    z_dots = (0, 0.0, 0, 0.0, 3)
    z_ctrl = (0.0, 0, 0.0, 0.0, 0.0)
    z_flg = (False, False, False, False, False)
    f_sk = CompiledMonsterSkill(
        "fa", (1, 2, 3, 4), 15, 3, False, False, False,
        t.frontline_atk, t.frontline_dmg_min, t.frontline_dmg_max, 0.07,
        (0.0, 0.0, 0, 0, 0.0), z_dots, z_ctrl, z_flg, (),
    )
    b_sk = CompiledMonsterSkill(
        "bs", (1, 2, 3, 4), 15, 15, False, False, False,
        0.88 + 0.08 * ((t.difficulty - 1) // 2), 2 + t.difficulty, 4 + t.difficulty, 0.08,
        (max(8.0, t.backline_stress_dmg), 1.0, 0, 0, 0.0), z_dots, z_ctrl, z_flg, (),
    )
    fm = CompiledMonster(
        "f", "front", 1, t.frontline_hp, t.frontline_dodge, t.frontline_prot, t.frontline_spd, 1,
        (0.3, 0.3, 0.3, 0.3, 0.3), (), _EMPTY_BRAIN, (f_sk,), 0, False,
        0.0, (t.frontline_dmg_min + t.frontline_dmg_max) * 0.5, False,
    )
    bm = CompiledMonster(
        "b", "back", 1, t.backline_hp, t.backline_dodge, t.backline_prot, t.backline_spd, 1,
        (t.backline_stun_res, t.backline_bleed_res, t.backline_blight_res, 0.3, 0.3),
        (), _EMPTY_BRAIN, (b_sk,), 0, False, max(8.0, t.backline_stress_dmg), 3.0 + t.difficulty, False,
    )
    return (fm, fm, bm, bm)


def simulate_cvar_5(
    heroes: list[HeroCombatMetrics], threat: DungeonThreatProfile, rules: RulesData, seed: int, n_trials: int = 160
) -> tuple[float, float]:
    """Legacy compatibility bridge forwarding combat_math.evaluate_encounter to combat_battle."""
    if not heroes:
        return 100.0, 100.0
    ec = rules.engine_constants
    br = BattleRules(
        (rules.cutoff_always_hit, rules.cutoff_always_miss, max(1, rules.initiative_base), rules.player_crit_multiplier, rules.monster_crit_multiplier, 0.04),
        (10.0, 5.0, 0.50, 3.0, 3.0, 0.25, 3.0, -0.20),
        (ec.single_heal_crit_chance, ec.aoe_heal_crit_chance, ec.heal_crit_multiplier, 0.0, 2.0),
        (0.20, 0.75, 45.0, ec.heart_attack_stress_threshold, ec.heart_attack_post_stress, ec.death_blow_resist_cap),
        (8.0, 4.0, 0.25, 12.0, 0.50), (3, 2, 2, 1, 3, 4, 5.0, 2), (0.0, 0.0, 0.0, 0.0, 0.0, 1.0),
    )
    comp, grp = [_hero_from_metrics(h) for h in heroes], _group_from_threat(threat)
    tot_hp = max(1.0, sum(h.max_hp for h in heroes))
    init_hp, init_s = sum(h.hp for h in heroes), sum(h.stress for h in heroes)
    base = int.from_bytes(hashlib.sha256(f"{seed}:{threat.dungeon}:{threat.difficulty}".encode()).digest()[:8], "little") & 0x7FFFFFFF
    rng, losses = random.Random(), []
    for tr in range(max(1, n_trials)):
        rng.seed(base + tr * 1000003)
        hs = [HeroState(c, c.position, c.vitals[1], c.vitals[0], c.vitals[2], afflicted=c.vitals[3]) for c in comp]
        out = run_single_battle(hs, grp, br, rng, max_rounds=2)
        hp_l = max(0.0, init_hp - sum(x.hp for x in hs))
        s_g = max(0.0, sum(x.stress for x in hs) - init_s)
        n_aff = sum(1 for x, c in zip(hs, comp) if x.afflicted and not c.vitals[3])
        losses.append((hp_l / tot_hp) * 75.0 + s_g * 0.9 + n_aff * 35.0 + sum(1 for x in hs if x.afflicted) * 18.0 + out.dd_events * 45.0)
    losses.sort()
    tail = max(1, int(math.ceil(len(losses) * 0.05)))
    return float(sum(losses) / len(losses)), float(sum(losses[-tail:]) / tail)
