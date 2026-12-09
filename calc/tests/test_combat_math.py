"""Unit tests for exact discrete DD1 combat math and CVaR 5% risk discrimination."""

from __future__ import annotations

import math

import pytest

from dd1_calc.combat_math import (
    HeroCombatMetrics,
    attack_damage_distribution,
    convolve_pmfs,
    displayed_hit_chance,
    evaluate_encounter,
    exact_hit_probability,
    first_strike_probability,
    resolve_dungeon_threat,
)
from dd1_calc.gamedata import GameData, RulesData


def test_hit_chance_cutoff_always_hit_and_floor() -> None:
    # Displayed 95% -> 100% guaranteed hit per cutoffAlwaysHit = 0.95
    assert displayed_hit_chance(0.95, 0.0) == pytest.approx(0.95)
    assert exact_hit_probability(0.95, 0.0, cutoff_always_hit=0.95) == pytest.approx(1.0)
    assert exact_hit_probability(1.10, 0.15, cutoff_always_hit=0.95) == pytest.approx(1.0)
    # Below 95%: hidden +5% applies
    assert displayed_hit_chance(0.85, 0.10) == pytest.approx(0.75)
    assert exact_hit_probability(0.85, 0.10, cutoff_always_hit=0.95) == pytest.approx(0.80)
    # Extreme low ACC floors strictly at 5%
    assert exact_hit_probability(0.10, 0.70, cutoff_always_hit=0.95) == pytest.approx(0.05)


def test_first_strike_exact_64_grid_convolution() -> None:
    # Ties favor hero: 36/64 = 0.5625
    assert first_strike_probability(5, 5, initiative_base=8) == pytest.approx(36 / 64)
    # Hero +7 SPD guarantees first strike (min 1+7=8 >= max 8)
    assert first_strike_probability(12, 5, initiative_base=8) == pytest.approx(1.0)
    # Hero -7 SPD wins only on (8, 1) -> 1/64
    assert first_strike_probability(1, 8, initiative_base=8) == pytest.approx(1 / 64)
    # Hero -8 SPD can never win -> 0/64
    assert first_strike_probability(0, 8, initiative_base=8) == pytest.approx(0.0)
    # Hero +1 SPD: 36 + 7 = 43/64
    assert first_strike_probability(6, 5, initiative_base=8) == pytest.approx(43 / 64)


def test_damage_distribution_prot_rounding_and_crit() -> None:
    # Uniform integer [6..12], 100% hit, 0% crit, 0% PROT -> mean 9.0, var 4.0
    stats = attack_damage_distribution(6, 12, 0.0, 0.0, hit_prob=1.0, crit_prob=0.0)
    assert sum(stats.pmf.values()) == pytest.approx(1.0)
    assert stats.mean == pytest.approx(9.0)
    assert stats.variance == pytest.approx(4.0)
    assert stats.std == pytest.approx(2.0)

    # PROT 33% on fixed 10 dmg: 10 - floor(3.3) = 7
    prot_stats = attack_damage_distribution(10, 10, 0.0, 0.33, hit_prob=1.0, crit_prob=0.0)
    assert prot_stats.pmf == {7: pytest.approx(1.0)}
    # Crit 1.5x on 10 dmg = 15, after 33% PROT: 15 - floor(4.95) = 11
    crit_stats = attack_damage_distribution(10, 10, 0.0, 0.33, hit_prob=1.0, crit_prob=1.0, crit_mult=1.5)
    assert crit_stats.crit_dmg == 11
    assert crit_stats.mean == pytest.approx(11.0)

    # Exact convolution probability of killing 10 HP target with two 5..6 hits
    d1 = attack_damage_distribution(5, 6, 0.0, 0.0, hit_prob=1.0, crit_prob=0.0)
    total = convolve_pmfs([d1.pmf, d1.pmf])
    assert total[10] == pytest.approx(0.25)
    assert total[11] == pytest.approx(0.50)
    assert total[12] == pytest.approx(0.25)
    assert math.isclose(sum(total.values()), 1.0)


def test_cvar_5_separates_steady_comp_from_gambler_comp(sample_gamedata: GameData) -> None:
    threat = resolve_dungeon_threat(sample_gamedata, "crypts", difficulty=1)
    rules = RulesData()

    steady_party = [
        HeroCombatMetrics(
            guid=1, position=4, hp=22, max_hp=22, stress=5, spd=9, dodge=0.10, prot=0.0,
            bleed_res=0.3, blight_res=0.6, backline_acc=1.10, backline_dmg_min=5, backline_dmg_max=8,
            backline_dmg_mod=0.0, backline_crit=0.05, backline_stun_chance=1.20, backline_bleed_dot=0,
            backline_blight_dot=4, backline_dot_chance=1.10, can_hit_backline=True,
            front_acc=1.0, front_dmg_min=5, front_dmg_max=8, front_dmg_mod=0.0, front_crit=0.05,
            heal_min=1, heal_max=2, is_aoe_heal=False, stress_heal=0.0, clears_bleed=True, clears_blight=True,
        ),
        HeroCombatMetrics(
            guid=2, position=3, hp=24, max_hp=24, stress=5, spd=7, dodge=0.10, prot=0.05,
            bleed_res=0.3, blight_res=0.3, backline_acc=1.05, backline_dmg_min=6, backline_dmg_max=10,
            backline_dmg_mod=0.1, backline_crit=0.08, backline_stun_chance=0.0, backline_bleed_dot=0,
            backline_blight_dot=0, backline_dot_chance=0.0, can_hit_backline=True,
            front_acc=1.0, front_dmg_min=6, front_dmg_max=10, front_dmg_mod=0.1, front_crit=0.08,
            heal_min=5, heal_max=7, is_aoe_heal=False, stress_heal=5.0, clears_bleed=False, clears_blight=False,
        ),
    ]

    gambler_party = [
        HeroCombatMetrics(
            guid=10, position=4, hp=20, max_hp=20, stress=5, spd=2, dodge=0.0, prot=0.0,
            bleed_res=0.2, blight_res=0.2, backline_acc=0.62, backline_dmg_min=3, backline_dmg_max=14,
            backline_dmg_mod=0.0, backline_crit=0.25, backline_stun_chance=0.0, backline_bleed_dot=0,
            backline_blight_dot=0, backline_dot_chance=0.0, can_hit_backline=True,
            front_acc=0.62, front_dmg_min=3, front_dmg_max=14, front_dmg_mod=0.0, front_crit=0.25,
            heal_min=0, heal_max=0, is_aoe_heal=False, stress_heal=0.0, clears_bleed=False, clears_blight=False,
        ),
        HeroCombatMetrics(
            guid=11, position=3, hp=20, max_hp=20, stress=5, spd=2, dodge=0.0, prot=0.0,
            bleed_res=0.2, blight_res=0.2, backline_acc=0.62, backline_dmg_min=3, backline_dmg_max=14,
            backline_dmg_mod=0.0, backline_crit=0.25, backline_stun_chance=0.0, backline_bleed_dot=0,
            backline_blight_dot=0, backline_dot_chance=0.0, can_hit_backline=True,
            front_acc=0.62, front_dmg_min=3, front_dmg_max=14, front_dmg_mod=0.0, front_crit=0.25,
            heal_min=0, heal_max=0, is_aoe_heal=False, stress_heal=0.0, clears_bleed=False, clears_blight=False,
        ),
    ]

    steady_m = evaluate_encounter(steady_party, threat, rules, seed=42)
    gambler_m = evaluate_encounter(gambler_party, threat, rules, seed=42)
    assert steady_m.cvar_5_loss < gambler_m.cvar_5_loss - 10.0
    assert steady_m.t1_neutralize_prob > gambler_m.t1_neutralize_prob
    assert steady_m.backline_effective_hit == pytest.approx(1.0)


def test_simulation_affliction_phase_transition_and_double_stun_value(sample_gamedata: GameData) -> None:
    threat = resolve_dungeon_threat(sample_gamedata, "crypts", difficulty=1)
    rules = RulesData()

    def _pd(stress: float, with_aoe_stun: bool) -> HeroCombatMetrics:
        return HeroCombatMetrics(
            guid=1, position=4, hp=22, max_hp=22, stress=stress, spd=9, dodge=0.05, prot=0.0,
            bleed_res=0.2, blight_res=0.6, backline_acc=0.95, backline_dmg_min=4, backline_dmg_max=7,
            backline_dmg_mod=-0.9, backline_crit=0.02, backline_stun_chance=0.0, backline_bleed_dot=0,
            backline_blight_dot=4, backline_dot_chance=1.0, can_hit_backline=True, backline_is_aoe=True,
            front_acc=0.95, front_dmg_min=4, front_dmg_max=7, front_dmg_mod=-0.8, front_crit=0.02,
            heal_min=1, heal_max=1, is_aoe_heal=False, stress_heal=0.0, clears_bleed=True, clears_blight=True,
            backline_ctrl_acc=0.95 if with_aoe_stun else 0.0,
            backline_ctrl_stun=1.10 if with_aoe_stun else 0.0,
            backline_ctrl_aoe=with_aoe_stun,
        )

    m_with_stun = evaluate_encounter([_pd(10.0, True)], threat, rules, seed=99)
    m_no_stun = evaluate_encounter([_pd(10.0, False)], threat, rules, seed=99)
    assert m_with_stun.t1_neutralize_prob > m_no_stun.t1_neutralize_prob + 0.30
    assert m_with_stun.cvar_5_loss < m_no_stun.cvar_5_loss

    # Hero near 100-stress affliction threshold suffers sharp phase-transition risk spike
    m_calm = evaluate_encounter([_pd(20.0, False)], threat, rules, seed=99)
    m_brink = evaluate_encounter([_pd(92.0, False)], threat, rules, seed=99)
    assert m_brink.cvar_5_loss > m_calm.cvar_5_loss + 25.0
