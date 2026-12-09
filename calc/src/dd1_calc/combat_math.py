"""Exact discrete Darkest Dungeon 1 combat mathematics and encounter evaluation."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from dd1_calc.combat_sim import apply_dmg_and_prot, exact_hit_prob, simulate_cvar_5
from dd1_calc.combat_threats import (
    DungeonThreatProfile,
    EncounterMetrics,
    HeroCombatMetrics,
    compute_regional_robustness,
    resolve_dungeon_threat,
)
from dd1_calc.gamedata import RulesData

__all__ = [
    "DamageStats",
    "DungeonThreatProfile",
    "EncounterMetrics",
    "HeroCombatMetrics",
    "attack_damage_distribution",
    "compute_regional_robustness",
    "convolve_pmfs",
    "displayed_hit_chance",
    "evaluate_encounter",
    "exact_hit_probability",
    "first_strike_probability",
    "resolve_dungeon_threat",
]

exact_hit_probability = exact_hit_prob


@dataclass(frozen=True)
class DamageStats:
    """Exact discrete distribution of a single attack's damage."""

    pmf: dict[int, float]
    mean: float
    variance: float
    std: float
    min_hit_dmg: int
    max_dmg: int
    crit_dmg: int

    def prob_at_least(self, threshold: int) -> float:
        if threshold <= 0:
            return 1.0
        return float(sum(p for d, p in self.pmf.items() if d >= threshold))


def displayed_hit_chance(
    acc: float,
    dodge: float,
    cutoff_always_hit: float = 0.95,
) -> float:
    """In-game displayed hit chance capped at cutoffAlwaysHit (95%)."""
    return float(min(cutoff_always_hit, max(0.0, acc - dodge)))


def first_strike_probability(
    hero_spd: int,
    monster_spd: int,
    initiative_base: int = 8,
) -> float:
    """Exact 64-grid convolution of (hero_spd + 1d8) >= (monster_spd + 1d8) (hero wins ties)."""
    n = max(1, int(initiative_base))
    rolls = np.arange(1, n + 1, dtype=np.int32)
    wins = int(np.sum((hero_spd + rolls[:, None]) >= (monster_spd + rolls[None, :])))
    return wins / float(n * n)


def attack_damage_distribution(
    dmg_min: int,
    dmg_max: int,
    dmg_mod: float,
    prot: float,
    hit_prob: float,
    crit_prob: float,
    crit_mult: float = 1.5,
    is_crit_valid: bool = True,
    buff_dmg_mod: float = 0.0,
    dmg_received_mod: float = 0.0,
) -> DamageStats:
    """Compute exact discrete damage PMF, mean, and variance honoring is_crit_valid."""
    hi, lo = max(dmg_min, dmg_max), max(0, dmg_min)
    eff_crit_ok = (
        is_crit_valid
        and (1.0 + dmg_mod) > 1e-9
        and (1.0 + buff_dmg_mod) > 1e-9
        and (1.0 + dmg_received_mod) > 1e-9
    )
    p_hit = min(1.0, max(0.0, hit_prob))
    p_crit = (min(1.0, max(0.0, crit_prob)) if eff_crit_ok else 0.0) * p_hit
    p_normal, p_miss = max(0.0, p_hit - p_crit), max(0.0, 1.0 - p_hit)

    pmf: dict[int, float] = {0: p_miss} if p_miss > 0.0 else {}
    rolls = list(range(lo, hi + 1))
    each_prob = p_normal / len(rolls) if rolls else 0.0
    min_hit = 10**9
    for roll in rolls:
        dmg = apply_dmg_and_prot(float(roll), dmg_mod, prot, buff_dmg_mod, dmg_received_mod)
        min_hit = min(min_hit, dmg)
        if each_prob > 0.0:
            pmf[dmg] = pmf.get(dmg, 0.0) + each_prob

    crit_dmg = (
        apply_dmg_and_prot(float(hi) * crit_mult, dmg_mod, prot, buff_dmg_mod, dmg_received_mod)
        if eff_crit_ok
        else 0
    )
    if p_crit > 0.0:
        pmf[crit_dmg] = pmf.get(crit_dmg, 0.0) + p_crit

    mean = sum(d * p for d, p in pmf.items())
    var = max(0.0, sum(((d - mean) ** 2) * p for d, p in pmf.items()))
    return DamageStats(
        pmf=pmf, mean=float(mean), variance=float(var), std=float(math.sqrt(var)),
        min_hit_dmg=0 if min_hit == 10**9 else int(min_hit),
        max_dmg=int(max(pmf.keys())) if pmf else 0, crit_dmg=int(crit_dmg),
    )


def convolve_pmfs(pmfs: list[dict[int, float]]) -> dict[int, float]:
    """Exact discrete convolution of independent integer damage distributions."""
    if not pmfs:
        return {0: 1.0}
    acc = np.array([1.0], dtype=np.float64)
    for dist in pmfs:
        if not dist:
            continue
        vec = np.zeros(max(dist.keys()) + 1, dtype=np.float64)
        for k, p in dist.items():
            if k >= 0:
                vec[k] += p
        acc = np.convolve(acc, vec)
    return {int(i): float(p) for i, p in enumerate(acc) if p > 1e-12}


def evaluate_encounter(
    heroes: list[HeroCombatMetrics],
    threat: DungeonThreatProfile,
    rules: RulesData,
    seed: int,
) -> EncounterMetrics:
    """Compute exact T1-T2 backline neutralization, first-strike, and CVaR 5% risk."""
    reachers = [h for h in heroes if h.can_hit_backline or h.backline_ctrl_stun > 0.0]
    mean_l, cvar_l = simulate_cvar_5(heroes, threat, rules, seed)
    if not reachers:
        return EncounterMetrics(
            0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, mean_l, cvar_l,
            compute_regional_robustness(heroes, threat), threat.backline_name_zh,
        )

    t1_pmfs, t2_pmfs, disp_hits, eff_hits, first_strikes = [], [], [], [], []
    p_not_stunned = 1.0
    for h in reachers:
        eff_acc = max(h.backline_acc, h.backline_ctrl_acc)
        dh = displayed_hit_chance(eff_acc, threat.backline_dodge, rules.cutoff_always_hit)
        eh = exact_hit_probability(eff_acc, threat.backline_dodge, rules.cutoff_always_hit, rules.cutoff_always_miss)
        fs = first_strike_probability(h.spd, threat.backline_spd, rules.initiative_base)
        disp_hits.append(dh)
        eff_hits.append(eh)
        first_strikes.append(fs)

        if h.can_hit_backline:
            eh_dmg = exact_hit_probability(h.backline_acc, threat.backline_dodge, rules.cutoff_always_hit, rules.cutoff_always_miss)
            dist = attack_damage_distribution(
                h.backline_dmg_min, h.backline_dmg_max, h.backline_dmg_mod,
                threat.backline_prot, eh_dmg, h.backline_crit, rules.player_crit_multiplier,
                is_crit_valid=h.backline_is_crit_valid, buff_dmg_mod=h.buff_dmg_mod,
            )
            t1_pmfs.append(dist.pmf)
            t2_pmfs.append(dist.pmf)
            if h.backline_blight_dot > 0:
                p_dot = eh_dmg * max(0.0, min(1.0, h.backline_dot_chance - threat.backline_blight_res))
                t2_pmfs.append({0: 1.0 - p_dot, h.backline_blight_dot: p_dot})
            if h.backline_bleed_dot > 0:
                p_dot = eh_dmg * max(0.0, min(1.0, h.backline_dot_chance - threat.backline_bleed_res))
                t2_pmfs.append({0: 1.0 - p_dot, h.backline_bleed_dot: p_dot})

        ctrl_stun = max(h.backline_ctrl_stun, h.backline_stun_chance)
        if ctrl_stun > 0.0:
            eh_ctrl = exact_hit_probability(
                h.backline_ctrl_acc if h.backline_ctrl_stun > 0.0 else h.backline_acc,
                threat.backline_dodge, rules.cutoff_always_hit, rules.cutoff_always_miss,
            )
            p_st = eh_ctrl * max(0.0, min(1.0, ctrl_stun - threat.backline_stun_res))
            p_not_stunned *= 1.0 - fs * p_st

    t1_tot = convolve_pmfs(t1_pmfs)
    t2_tot = convolve_pmfs(t1_pmfs + t2_pmfs)
    t1_mean = sum(d * p for d, p in t1_tot.items())
    t1_var = max(0.0, sum(((d - t1_mean) ** 2) * p for d, p in t1_tot.items()))
    t1_kill = sum(p for d, p in t1_tot.items() if d >= threat.backline_hp)
    t2_kill = sum(p for d, p in t2_tot.items() if d >= threat.backline_hp)
    t1_neut = min(1.0, 1.0 - (1.0 - t1_kill) * p_not_stunned)

    return EncounterMetrics(
        backline_displayed_hit=float(max(disp_hits)), backline_effective_hit=float(max(eff_hits)),
        first_strike_prob=float(max(first_strikes)), t1_neutralize_prob=float(t1_neut),
        t2_kill_prob=float(t2_kill), expected_t1_dmg=float(t1_mean),
        t1_dmg_std=float(math.sqrt(t1_var)), mean_tail_loss=mean_l, cvar_5_loss=cvar_l,
        regional_robustness=compute_regional_robustness(heroes, threat),
        target_name_zh=threat.backline_name_zh,
    )
