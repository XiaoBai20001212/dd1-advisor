"""Stage 2.1-2C1 regression tests backed by real local data/gamedata_calc.json."""

from __future__ import annotations

import json
import random
import statistics
import time
from pathlib import Path

import pytest

from dd1_calc import combat_threats
from dd1_calc.combat_battle import (
    HeroState,
    MonsterState,
    _apply_stress,
    _cast_heal,
    _damage_hero,
    build_battle_rules,
    run_single_battle,
)
from dd1_calc.combat_encounters import (
    BOSS_COMPOSITIONS,
    CHAMPION_REPLACEMENTS,
    REGION_ENCOUNTERS,
    build_encounter_pool,
    get_compiled_monsters,
)
from dd1_calc.combat_expedition import (
    ExpeditionSimResult,
    ParetoCandidateInput,
    _apply_camp_crn,
    _prepare_exp_cfg,
    check_hallway_stress_flat,
    detect_unquantified_notes,
    select_pareto_candidates,
    simulate_expedition_crn,
)
from dd1_calc.combat_rng import build_expedition_channels
from dd1_calc.combat_threats import compile_hero, resolve_dungeon_threat
from dd1_calc.gamedata import GameData
from dd1_calc.models_snapshot import HeroQuirk, HeroSnapshot, QuestSnapshot
from dd1_calc.monster_ai import (
    AIContext,
    choose_monster_skill,
    choose_monster_targets,
    get_compiled_brains,
    record_skill_cooldown,
    step_toward_launch_rank,
    tick_cooldowns,
)

GAMEDATA_PATH = Path(__file__).resolve().parents[2] / "data" / "gamedata_calc.json"


@pytest.fixture(scope="module")
def gd() -> GameData:
    assert GAMEDATA_PATH.exists(), f"Missing real gamedata_calc.json at {GAMEDATA_PATH}"
    return GameData.model_validate(json.loads(GAMEDATA_PATH.read_text(encoding="utf-8")))


def _mk_hero(
    gd: GameData,
    guid: int,
    cls: str,
    lv: int = 1,
    skills: list[str] | None = None,
    camp: list[str] | None = None,
    stress: float = 0.0,
    quirks: list[str] | None = None,
) -> HeroSnapshot:
    hc = gd.heroes[cls]
    arm = hc.armours[min(lv, len(hc.armours) - 1)]
    hp = float(arm.hp)
    sel = skills or list(hc.combat_skills.keys())[:4]
    for sid in sel:
        assert sid in hc.combat_skills, f"Fabricated combat skill ID: {cls}.{sid}"
    for cid in (camp or []):
        assert cid in gd.camping_skills, f"Fabricated camping skill ID: {cls}.{cid}"
        assert cls in (gd.camping_skills[cid].hero_classes or ()), f"Camping skill {cid} not owned by {cls}"
    return HeroSnapshot(
        guid=guid,
        name=f"{cls}_{guid}",
        hero_class=cls,
        resolve_level=lv,
        weapon_rank=lv,
        armour_rank=lv,
        hp=hp,
        max_hp=hp,
        base_max_hp=hp,
        stress=stress,
        selected_combat_skills=sel,
        combat_skill_levels={s: lv for s in sel},
        selected_camping_skills=camp or [],
        unlocked_camping_skills=camp or [],
        quirks=[HeroQuirk(id=q, is_positive=True) for q in (quirks or [])],
    )


def _mk_quest(
    dungeon: str = "crypts",
    difficulty: int = 1,
    length: int = 1,
    is_boss: bool = False,
    qid: str = "q_test",
    quest_type: str = "explore",
    goal_ids: list[str] | None = None,
) -> QuestSnapshot:
    return QuestSnapshot(
        index=0,
        id=qid,
        dungeon=dungeon,
        quest_type=quest_type,
        length=length,
        difficulty=difficulty,
        is_boss=is_boss,
        is_plot=False,
        goal_ids=goal_ids or [],
    )


def test_all_165_monster_brains_cover_all_254_monsters_deterministically(gd: GameData) -> None:
    brains = get_compiled_brains(gd)
    assert len(brains) >= 165
    catalog = get_compiled_monsters(gd, "base")
    assert len(catalog) >= 250
    for mid, mv in gd.monsters.items():
        assert mv.monster_brain_id in brains, f"Monster {mid} brain {mv.monster_brain_id} missing"
        assert catalog[mid].brain.brain_id == mv.monster_brain_id

    # Verify cooldown decrement & writeback + deterministic skill/target selection across all brains
    q = _mk_quest("crypts", 3, 1)
    party = [
        compile_hero(_mk_hero(gd, i + 1, cls, 3), 4 - i, list(gd.heroes[cls].combat_skills)[:4], [], q, gd)
        for i, cls in enumerate(["vestal", "plague_doctor", "highwayman", "crusader"])
    ]
    hs = [HeroState(c, c.position, c.vitals[0], c.vitals[0], 10.0 * i) for i, c in enumerate(party)]
    hs[2].marked = True
    hs[0].guarded_by = 3  # vestal guarded by crusader

    cd_checked = False
    for mid, cm in catalog.items():
        if not cm.skills:
            continue
        ms = [MonsterState(cm, 1)]
        ctx = AIContext(1, True, 0, hs, ms)
        sk1 = choose_monster_skill(cm.brain, list(cm.skills), ctx, random.Random(777))
        sk2 = choose_monster_skill(cm.brain, list(cm.skills), ctx, random.Random(777))
        assert sk1 is not None and sk2 is not None and sk1.id == sk2.id
        if cm.brain.cooldowns and not cd_checked:
            sid, cd_val = next(iter(cm.brain.cooldowns.items()))
            cds: dict[str, int] = {}
            record_skill_cooldown(cds, cm.brain, sid)
            assert cds[sid] == cd_val
            for _ in range(cd_val):
                tick_cooldowns(cds)
            assert sid not in cds
            cd_checked = True
        cands = [0] if (sk1.is_friendly or sk1.is_self) else [0, 1, 2, 3]
        tg1 = choose_monster_targets(cm.brain, sk1, cands, ctx, random.Random(888))
        tg2 = choose_monster_targets(cm.brain, sk1, cands, ctx, random.Random(888))
        assert tg1 == tg2 and len(tg1) >= 1
        if not sk1.is_friendly and not sk1.is_self and not sk1.ignore_guard:
            assert 0 not in tg1, f"Guarded hero 0 should redirect to guardian 3 for {mid}.{sk1.id}"
    assert cd_checked

    # Rank displacement fallback moves 1 step toward nearest valid launch rank
    front_skills = tuple(s for s in catalog["skeleton_common_A"].skills if 4 not in s.launch_ranks)
    assert front_skills and step_toward_launch_rank(4, front_skills) == 3


def test_encounter_pools_mode_overrides_stealth_and_unknown_region_neutral(gd: GameData) -> None:
    assert not hasattr(combat_threats, "_DEFAULT_PROFILES")
    # 4 regions x 3 difficulties (A/B/C with champion killer), DD, town, and all 14 Bosses
    for region in REGION_ENCOUNTERS:
        for diff, exp_suf in ((1, "_A"), (3, "_B"), (5, "_C")):
            pool = build_encounter_pool(gd, region, diff, "base")
            assert not pool.is_unknown_region and pool.suffix == exp_suf
            assert len(pool.groups) >= 4
            for grp in pool.groups:
                assert sum(m.size for m in grp) == 4
            if exp_suf == "_C":
                champ_base = CHAMPION_REPLACEMENTS[region][2]
                all_ids = {m.id for grp in pool.groups for m in grp}
                assert f"{champ_base}_C" in all_ids

    boss_tokens = {
        "necromancer": ("crypts", "plot_kill_necromancer_3"),
        "prophet": ("crypts", "plot_kill_prophet_3"),
        "hag": ("weald", "plot_kill_hag_3"),
        "pounder": ("weald", "plot_kill_brigand_pounder_3"),
        "swine": ("warrens", "plot_kill_swine_prince_3"),
        "flesh": ("warrens", "plot_kill_flesh_3"),
        "siren": ("cove", "plot_kill_siren_3"),
        "crew": ("cove", "plot_kill_drowned_crew_3"),
        "shrieker": ("weald", "kill_shrieker_3"),
        "dd1": ("darkestdungeon", "plot_darkest_dungeon_1"),
        "dd2": ("darkestdungeon", "plot_darkest_dungeon_2"),
        "dd3": ("darkestdungeon", "plot_darkest_dungeon_3"),
        "dd4": ("darkestdungeon", "plot_darkest_dungeon_4"),
        "vvulf": ("town_invasion", "town_invasion_vvulf"),
    }
    assert set(boss_tokens) == set(BOSS_COMPOSITIONS)
    for boss_key, (dungeon, qid) in boss_tokens.items():
        q = _mk_quest(dungeon=dungeon, difficulty=5, is_boss=True, qid=qid)
        pool = build_encounter_pool(gd, dungeon, 5, "base", q)
        assert pool.boss_group is not None, f"Boss {boss_key} failed to resolve from real gamedata"
        assert sum(m.size for m in pool.boss_group) == 4

    # Stygian / NGP mode_overrides: +20% HP, +3% Crit, 0.55 companion crit stress chance
    base_cat = get_compiled_monsters(gd, "base")
    styg_cat = get_compiled_monsters(gd, "stygian")
    ngp_cat = get_compiled_monsters(gd, "ngp")
    m_base = base_cat["skeleton_captain_C"]
    m_styg = styg_cat["skeleton_captain_C"]
    assert m_styg.hp > m_base.hp and abs(m_styg.hp / m_base.hp - 1.2) < 0.05
    assert m_styg.hp == ngp_cat["skeleton_captain_C"].hp
    assert m_styg.skills[0].crit > m_base.skills[0].crit + 0.025
    r_styg = build_battle_rules(gd, "stygian", 85.0)
    assert abs(r_styg.crit_cfg[2] - 0.55) < 1e-6

    # Verify spawn_effects stealth recovery on real stealth monsters
    stealth_monsters = [m for m in base_cat.values() if m.spawn_stealth_turns > 0]
    assert len(stealth_monsters) >= 1, "Expected real stealth spawn_effects monsters in gamedata"

    # Unknown region MUST NOT fall back to crypts, and must return valid size-4 neutral groups
    crypts_ids = {m.id for g in build_encounter_pool(gd, "crypts", 3).groups for m in g}
    unk_pool = build_encounter_pool(gd, "courtyard_unknown_dlc", 3, "base")
    assert unk_pool.is_unknown_region is True
    assert len(unk_pool.groups) == 4
    for grp in unk_pool.groups:
        assert sum(m.size for m in grp) == 4
    unk_ids = {m.id for g in unk_pool.groups for m in g}
    assert unk_ids != crypts_ids

    # Threat derivation strictly from real EncounterPool
    th = resolve_dungeon_threat(gd, "crypts", 3)
    assert th.backline_stress_dmg >= 14.0 and th.backline_hp == gd.monsters["skeleton_courtier_B"].hp


def test_firstroundonly_and_is_false_rule_and_overlevel_physics(gd: GameData) -> None:
    q = _mk_quest("crypts", 1, 1)
    h = _mk_hero(gd, 1, "highwayman", 2, ["pistol_shot", "wicked_slice", "duelist_advance", "opened_vein"], quirks=["calm"])
    ch = compile_hero(h, 2, h.selected_combat_skills, ["quick_draw_charm"], q, gd)
    # quick_draw_charm: R1 +8 SPD, +0.12 CRIT; R2+ (is_false_rule=True) -3 SPD
    # calm quirk: R1 -0.15 DMG; R2+ 0.0 DMG
    assert ch.r1_mod[0] == 8 and abs(ch.r1_mod[2] - 0.12) < 1e-6 and abs(ch.r1_mod[5] + 0.15) < 1e-6
    assert ch.r2_mod[0] == -3 and abs(ch.r2_mod[5]) < 1e-6

    # Over-level penalty: Lv0 into diff=3 Veteran triggers +40 starting stress & massive affliction spike
    q_vet = _mk_quest("crypts", 3, 1, qid="q_vet_ov")
    p_lv0 = [_mk_hero(gd, 10 + i, c, 0) for i, c in enumerate(["vestal", "plague_doctor", "highwayman", "crusader"])]
    p_lv3 = [_mk_hero(gd, 20 + i, c, 3) for i, c in enumerate(["vestal", "plague_doctor", "highwayman", "crusader"])]
    c_lv0 = compile_hero(p_lv0[0], 4, p_lv0[0].selected_combat_skills, [], q_vet, gd)
    c_lv3 = compile_hero(p_lv3[0], 4, p_lv3[0].selected_combat_skills, [], q_vet, gd)
    assert c_lv0.overlevel[0] >= 40.0 and c_lv0.overlevel[1] > 1.0 and c_lv0.overlevel[2] > 0.0
    assert c_lv3.overlevel[0] == 0.0
    r0 = simulate_expedition_crn(q_vet, p_lv0, [4, 3, 2, 1], [x.selected_combat_skills for x in p_lv0], {}, gd, seed=7, n_trials=80)
    r3 = simulate_expedition_crn(q_vet, p_lv3, [4, 3, 2, 1], [x.selected_combat_skills for x in p_lv3], {}, gd, seed=7, n_trials=80)
    assert r0.affliction_risk_pct > r3.affliction_risk_pct + 30.0

    # Stress 100->virtue(45)/affliction, 200->heart attack(0 HP, 170 stress), deathblow resist cap 0.87
    rules = build_battle_rules(gd, "base", 85.0)
    assert abs(rules.stress_cfg[5] - 0.87) < 1e-6
    hs = [HeroState(c_lv3, 4, 30.0, 30.0, 195.0)]
    dd = _apply_stress(0, 20.0, hs, rules, 1, lambda: 0.99)
    assert dd == 1 and hs[0].hp == 0.0 and abs(hs[0].stress - 170.0) < 1e-6
    # Deathblow roll >= 0.87 kills a 0-HP hero even if resist > 0.87
    _damage_hero(0, 5, hs, rules, 1, lambda: 0.90)
    assert not hs[0].alive


def test_four_tactical_primitives_unquantified_notes_and_stall_machine(gd: GameData) -> None:
    q = _mk_quest("crypts", 3, 1, qid="q_tact")
    rules = build_battle_rules(gd, "base", 85.0)
    pool = build_encounter_pool(gd, "crypts", 3, "base")

    # Primitive 1 (R1 @ party buff), Primitive 2 (reverse guard -> riposte), Primitive 3 (stealth charge)
    p_tact = [
        _mk_hero(gd, 1, "jester", 3, ["battle_ballad", "inspiring_tune", "slice_off", "harvest"]),
        _mk_hero(gd, 2, "antiquarian", 3, ["protect_me", "festering_vapours", "fortifying_vapours", "kris_stab"]),
        _mk_hero(gd, 3, "grave_robber", 3, ["shadow_fade", "lunge", "pick", "thrown_dagger"]),
        _mk_hero(gd, 4, "highwayman", 3, ["duelist_advance", "pistol_shot", "wicked_slice", "opened_vein"]),
    ]
    comp = [compile_hero(h, p, h.selected_combat_skills, [], q, gd) for h, p in zip(p_tact, [4, 3, 2, 1])]
    hs = [HeroState(c, c.position, c.vitals[0], c.vitals[0], 0.0) for c in comp]
    run_single_battle(hs, pool.groups[0], rules, random.Random(11), max_rounds=1)
    assert hs[0].pbuf[0] > 0.0 and hs[0].pbuf[1] > 0.0, "battle_ballad should buff party SPD & ACC in R1"
    assert hs[1].guarded_by == 3 and hs[3].guarding == 1, "protect_me should bind riposte highwayman"
    assert hs[2].st_dmg > 0.0, "shadow_fade should arm stealth damage charge in R1"

    # Primitive 4a: Occultist discrete [0, max] heal + real bleed resist exposes 0-heal + bleed right tail
    occ_h = _mk_hero(gd, 5, "occultist", 0, ["wyrd_reconstruction", "abyssal_artillery", "bloodlet", "weakening_curse"])
    tgt_h = _mk_hero(gd, 6, "plague_doctor", 0, ["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"])
    c_occ = compile_hero(occ_h, 4, occ_h.selected_combat_skills, [], q, gd)
    c_tgt = compile_hero(tgt_h, 3, tgt_h.selected_combat_skills, [], q, gd)
    wyrd = c_occ.buckets[0][0]
    assert wyrd.id == "wyrd_reconstruction" and wyrd.heal_cfg[0] == 0 and wyrd.heal_cfg[2] > 0.0
    rng_w = random.Random(42)
    h_occ = HeroState(c_occ, 4, c_occ.vitals[0], c_occ.vitals[0], 0.0)
    h_tgt = HeroState(c_tgt, 3, 5.0, c_tgt.vitals[0], 0.0)
    for _ in range(400):
        h_tgt.hp, h_tgt.dots[0], h_tgt.dots[1] = 5.0, 0, 0
        _cast_heal(h_occ, wyrd, [h_occ, h_tgt], rules, rng_w.random, 1)
    assert h_occ.zero_bleed_heals >= 5, f"Expected observable 0-heal+bleed tail, got {h_occ.zero_bleed_heals}"

    # Primitive 4b: Abomination transform only triggers on high enemy HP & low party stress (<55)
    ab_h = _mk_hero(gd, 7, "abomination", 3, ["transform", "manacles", "vomit", "rake"])
    c_ab = compile_hero(ab_h, 2, ab_h.selected_combat_skills, [], q, gd)
    hs_lo = [HeroState(c_ab, 2, c_ab.vitals[0], c_ab.vitals[0], 10.0)]
    run_single_battle(hs_lo, pool.groups[2], rules, random.Random(5), max_rounds=1)
    assert hs_lo[0].mode == "beast", "Abomination should transform when enemy HP high and party stress < 55"
    hs_hi = [HeroState(c_ab, 2, c_ab.vitals[0], c_ab.vitals[0], 70.0)]
    run_single_battle(hs_hi, pool.groups[2], rules, random.Random(5), max_rounds=1)
    assert hs_hi[0].mode == "human", "Abomination must refrain from transforming when stress >= 55"

    # Unquantified notes: finale + transform + dancer + boss
    j_fin = compile_hero(_mk_hero(gd, 8, "jester", 2, ["heroic_end", "solo", "battle_ballad", "inspiring_tune"]), 3, ["heroic_end", "solo", "battle_ballad", "inspiring_tune"], [], q, gd)
    notes = detect_unquantified_notes([j_fin, c_ab], _mk_quest("warrens", 3, 2, is_boss=True, qid="plot_kill_swine_prince_2"))
    assert any("终曲" in n and "变形" in n for n in notes) and any("猪王" in n for n in notes)

    # Phase B T3-T4 stall machine: uses is_stall_invalidating and always converges <= 6 rounds
    sustain_party = [
        compile_hero(_mk_hero(gd, 30 + i, c, 3, sks), 4 - i, sks, [], q, gd)
        for i, (c, sks) in enumerate([
            ("vestal", ["judgement", "dazzling_light", "divine_grace", "gods_comfort"]),
            ("jester", ["inspiring_tune", "battle_ballad", "slice_off", "harvest"]),
            ("highwayman", ["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"]),
            ("crusader", ["smite", "stunning_blow", "zealous_accusation", "inspiring_cry"]),
        ])
    ]
    cat = get_compiled_monsters(gd, "base")
    stall_grp = (cat["skeleton_defender_B"], cat["skeleton_common_B"])
    hs_st = [HeroState(c, c.position, c.vitals[0] * 0.65, c.vitals[0], 45.0) for c in sustain_party]
    out_st = run_single_battle(hs_st, stall_grp, rules, random.Random(99))
    assert out_st.rounds_taken <= 6 and out_st.stall_recovery_used is True


def test_expedition_crn_sustain_vs_nosustain_camp_reqs_pareto_and_speed(gd: GameData) -> None:
    q_med = _mk_quest("crypts", 3, 2, qid="q_vet_med")
    p_sustain = [
        _mk_hero(gd, 1, "vestal", 3, ["judgement", "dazzling_light", "divine_grace", "gods_comfort"], ["sanctuary", "bless"]),
        _mk_hero(gd, 2, "jester", 3, ["inspiring_tune", "battle_ballad", "slice_off", "harvest"], ["every_rose", "turn_back_time"]),
        _mk_hero(gd, 3, "highwayman", 3, ["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"], ["bandits_sense"]),
        _mk_hero(gd, 4, "crusader", 3, ["smite", "stunning_blow", "zealous_accusation", "inspiring_cry"], ["zealous_vigil"]),
    ]
    p_nosustain = [
        _mk_hero(gd, 11, "arbalest", 3, ["sniper_shot", "suppressing_fire", "blindfire", "bola"]),
        _mk_hero(gd, 12, "highwayman", 3, ["wicked_slice", "pistol_shot", "duelist_advance", "grape_shot_blast"]),
        _mk_hero(gd, 13, "bounty_hunter", 3, ["collect_bounty", "finish_him", "come_hither", "uppercut"]),
        _mk_hero(gd, 14, "leper", 3, ["chop", "hew", "focus", "intimidate"]),
    ]

    # Verify sanctuary camping requirements: no dd_recovery => no 50% party heal; with dd_recovery => triggers heal
    comp_sus = [compile_hero(h, p, h.selected_combat_skills, [], q_med, gd) for h, p in zip(p_sustain, [4, 3, 2, 1])]
    cfg_sanc = _prepare_exp_cfg(q_med, [p_sustain[0], p_sustain[1]], comp_sus[:2], gd, "base", 85.0, 0, 1)
    # Keep only sanctuary in camp_sks to isolate requirement check
    sanc_only = tuple(x for x in cfg_sanc.camp_sks if x[1].id == "sanctuary")
    assert len(sanc_only) == 1
    cfg_sanc_iso = type(cfg_sanc)(
        cfg_sanc.q_seed, cfg_sanc.geom_cfg, cfg_sanc.hw_cfg, cfg_sanc.explore_cfg,
        cfg_sanc.camp_after, sanc_only, cfg_sanc.max_hp, cfg_sanc.meals, cfg_sanc.rules, cfg_sanc.amb_rules,
    )
    hp_no_dd, st_no_dd = [10.0, 10.0], [50.0, 50.0]
    _, anti1 = _apply_camp_crn(hp_no_dd, cfg_sanc_iso.max_hp, st_no_dd, [True, True], [False, False], [False, False], comp_sus[:2], cfg_sanc_iso)
    hp_with_dd, st_with_dd = [10.0, 10.0], [50.0, 50.0]
    _, anti2 = _apply_camp_crn(hp_with_dd, cfg_sanc_iso.max_hp, st_with_dd, [True, True], [False, False], [False, True], comp_sus[:2], cfg_sanc_iso)
    assert anti1 is True and anti2 is True
    assert hp_with_dd[1] > hp_no_dd[1] + 8.0 and st_with_dd[1] < st_no_dd[1] - 15.0

    # Verify sustain vs nosustain + exact CRN determinism + 4-party timing budget
    r_sus1 = simulate_expedition_crn(q_med, p_sustain, [4, 3, 2, 1], [h.selected_combat_skills for h in p_sustain], {}, gd, seed=42, n_trials=160, provision_cost=1200)
    r_sus2 = simulate_expedition_crn(q_med, p_sustain, [4, 3, 2, 1], [h.selected_combat_skills for h in p_sustain], {}, gd, seed=42, n_trials=160, provision_cost=1200)
    r_no = simulate_expedition_crn(q_med, p_nosustain, [4, 3, 2, 1], [h.selected_combat_skills for h in p_nosustain], {}, gd, seed=42, n_trials=160, provision_cost=1200)
    assert r_sus1 == r_sus2
    assert r_sus1.affliction_risk_pct < r_no.affliction_risk_pct
    assert r_sus1.deaths_door_risk_pct < r_no.deaths_door_risk_pct

    # Benchmark 4 parties x default 80-trial stratified true-independent CRN on Short L1
    q_short = _mk_quest("crypts", 3, 1, qid="q_bench")
    t0 = time.perf_counter()
    for party in (p_sustain, p_nosustain, p_sustain, p_nosustain):
        simulate_expedition_crn(q_short, party, [4, 3, 2, 1], [h.selected_combat_skills for h in party], {}, gd, seed=42, provision_cost=1000)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 350.0, f"4-party default 80-trial stratified CRN took {elapsed_ms:.1f} ms"

    # Pareto screening: eliminates strictly dominated, isolates failed Boss, enforces R5-03 risk-role gate
    r_safe = ExpeditionSimResult(
        r_sus1.physics_metrics.model_copy(update={"affliction_risk_pct": 12.0, "deaths_door_risk_pct": 2.0}),
        r_sus1.t1_suppression_pct, 12.0, 2.0, 0.0, 0.0,
        r_sus1.expected_end_stress_by_guid, r_sus1.expected_aff_prob_by_guid,
        r_sus1.expected_death_prob_by_guid, r_sus1.expected_disease_prob_by_guid, [], "low",
    )
    cands = [
        ParetoCandidateInput("r_dom_loser", 0, "q1", "crypts", 1, 3, False, True, r_no, reward_value=500.0, recovery_value=0.0),
        ParetoCandidateInput("r_steady", 1, "q2", "crypts", 2, 3, False, True, r_safe, reward_value=1200.0, heirloom_value=800.0, recovery_value=400.0),
        ParetoCandidateInput("r_cash", 2, "q3", "crypts", 2, 3, False, True, r_safe, reward_value=600.0, heirloom_value=300.0, recovery_value=2200.0),
        ParetoCandidateInput("r_push", 3, "q4", "warrens", 2, 3, True, True, r_no, reward_value=3500.0, heirloom_value=1200.0, recovery_value=0.0),
        ParetoCandidateInput("r_boss_fail", 4, "q5", "weald", 2, 3, True, False, r_safe, reward_value=9000.0, heirloom_value=3000.0),
    ]
    picked = select_pareto_candidates(cands, risk_mode="balanced", max_keep=6)
    picked_ids = {p.candidate.route_id for p in picked}
    assert "r_boss_fail" not in picked_ids
    assert "r_dom_loser" not in picked_ids
    assert {"r_steady", "r_cash", "r_push"}.issubset(picked_ids)
    assert {p.strategy_role for p in picked} == {"steady_progress", "cash_or_recovery", "high_reward_push"}

    # High-risk candidates MUST NEVER be mislabeled steady_progress or cash_or_recovery (R5-03)
    hr_only = select_pareto_candidates(
        [ParetoCandidateInput("r_hr1", 1, "q2", "crypts", 2, 3, False, True, r_no, reward_value=1200.0, recovery_value=400.0)],
        risk_mode="balanced", max_keep=3,
    )
    assert hr_only and hr_only[0].strategy_role not in {"steady_progress", "cash_or_recovery"}

    # Fallback when ALL candidates fail Boss checks
    only_fail = select_pareto_candidates([cands[-1]], risk_mode="balanced", max_keep=3)
    assert len(only_fail) == 1 and only_fail[0].is_high_risk_boss_fail is True


def test_cross_seed_low_variance_and_scouting_uncorrelated_groups(gd: GameData) -> None:
    q_short = _mk_quest("crypts", 3, 1, qid="q_var_sc")
    std_party = [
        _mk_hero(gd, 41, "vestal", 3, ["judgement", "dazzling_light", "divine_grace", "gods_comfort"]),
        _mk_hero(gd, 42, "plague_doctor", 3, ["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"]),
        _mk_hero(gd, 43, "highwayman", 3, ["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"]),
        _mk_hero(gd, 44, "crusader", 3, ["smite", "stunning_blow", "zealous_accusation", "inspiring_cry"]),
    ]
    sks = [h.selected_combat_skills for h in std_party]

    # 1. Cross-10-seed stability: affliction & deaths_door stdev strictly < 4.5%
    affs, dds = [], []
    for s in range(1, 11):
        res = simulate_expedition_crn(q_short, std_party, [4, 3, 2, 1], sks, {}, gd, seed=s, provision_cost=1000)
        affs.append(res.affliction_risk_pct)
        dds.append(res.deaths_door_risk_pct)
    assert statistics.stdev(affs) < 4.5, f"Affliction stdev too high: {affs}"
    assert statistics.stdev(dds) < 4.5, f"Deaths-door stdev too high: {dds}"

    # 2. Stratified encounter schedule balanced & uncorrelated with +40% scouting (R4-01)
    scout_ch, grp_pairs, *_ = build_expedition_channels(12345, 4, 7, 4, 40, False)
    for bi in range(4):
        counts = [grp_pairs[bi].count(g) for g in range(4)]
        assert counts == [5, 5, 5, 5], f"Battle {bi} encounter quota imbalanced: {counts}"
    scout_hit_groups = [0, 0, 0, 0]
    for bi in range(4):
        for tr in range(40):
            if scout_ch[bi][tr] < 0.80:  # radiant base 0.40 + 0.40 scouting trinkets
                scout_hit_groups[grp_pairs[bi][tr >> 1]] += 1
    assert min(scout_hit_groups) >= 24, f"Scouting locked onto subset of groups: {scout_hit_groups}"

    # Real +40% scouting trinkets (ancestors_map +0.25, seer_stone +0.15) must NOT spike affliction
    r_base = simulate_expedition_crn(q_short, std_party, [4, 3, 2, 1], sks, {}, gd, seed=42, provision_cost=1000)
    r_sc40 = simulate_expedition_crn(
        q_short, std_party, [4, 3, 2, 1], sks, {41: ["ancestors_map"], 42: ["seer_stone"]},
        gd, seed=42, provision_cost=1000,
    )
    assert r_sc40.affliction_risk_pct <= r_base.affliction_risk_pct + 3.0
    assert r_sc40.deaths_door_risk_pct <= r_base.deaths_door_risk_pct + 3.0


def test_multiturn_boss_cooldown_never_double_fires_same_round(gd: GameData, monkeypatch: pytest.MonkeyPatch) -> None:
    import dd1_calc.combat_monster_ops as mops

    q = _mk_quest("weald", 5, 1, is_boss=True, qid="kill_shrieker_3")
    cat = get_compiled_monsters(gd, "base")
    crow = cat["crow_C"]
    nest = cat["nest_C"]
    assert crow.turns_per_round == 3 and crow.brain.cooldowns.get("peck", 0) >= 1

    party = [
        compile_hero(_mk_hero(gd, 50 + i, c, 5), 4 - i, list(gd.heroes[c].combat_skills)[:4], [], q, gd)
        for i, c in enumerate(["vestal", "jester", "highwayman", "man_at_arms"])
    ]
    rules = build_battle_rules(gd, "base", 85.0)
    orig_record = mops.record_skill_cooldown
    peck_count = 0

    def _spy_record(cds: dict[str, int], brain: object, sid: str) -> None:
        nonlocal peck_count
        if sid == "peck":
            peck_count += 1
        orig_record(cds, brain, sid)  # type: ignore[arg-type]

    monkeypatch.setattr(mops, "record_skill_cooldown", _spy_record)
    total_pecks = 0
    for s in range(60):
        peck_count = 0
        hs = [HeroState(c, c.position, c.vitals[0], c.vitals[0], 0.0) for c in party]
        run_single_battle(hs, (crow, nest), rules, random.Random(1000 + s), max_rounds=1)
        assert peck_count <= 1, f"Shrieker double-fired cooldown skill peck ({peck_count}x) in R1 on seed={s}"
        total_pecks += peck_count
    assert total_pecks >= 20, f"Expected Shrieker to fire peck across 60 trials, saw {total_pecks}"


def test_dd2_revelation_templars_talisman_and_pure_guard(gd: GameData) -> None:
    q_dd2 = _mk_quest("darkestdungeon", 5, 2, is_boss=True, qid="plot_darkest_dungeon_2")
    pool = build_encounter_pool(gd, "darkestdungeon", 5, "base", q_dd2)
    assert pool.boss_group is not None
    assert tuple(m.id for m in pool.boss_group) == ("templar_melee_mb_D", "templar_ranged_mb_D")
    assert all(m.turns_per_round == 2 and m.has_darkest_eye for m in pool.boss_group)

    p_dd2 = [
        _mk_hero(gd, 61, "vestal", 5, ["judgement", "dazzling_light", "divine_grace", "gods_comfort"]),
        _mk_hero(gd, 62, "houndmaster", 5, ["hounds_rush", "hounds_harry", "guard_dog", "howl"]),
        _mk_hero(gd, 63, "bounty_hunter", 5, ["collect_bounty", "target_tag", "finish_him", "uppercut"]),
        _mk_hero(gd, 64, "man_at_arms", 5, ["crush", "defender", "retribution", "bolster"]),
    ]
    trks_3 = {61: ["dd_trinket"], 62: ["dd_trinket"], 64: ["dd_trinket"]}
    comp_3 = [compile_hero(h, p, h.selected_combat_skills, trks_3.get(h.guid, []), q_dd2, gd) for h, p in zip(p_dd2, [4, 3, 2, 1])]
    assert comp_3[0].skill_mit.get("darkest_eye") == (-1.0, -1.0)
    assert "darkest_eye" not in comp_3[2].skill_mit
    assert len(comp_3[3].buckets) > 10 and any(s.id == "defender" for s in comp_3[3].buckets[10])

    # Single battle vs DD2 templars: pure guard binds unshielded Bounty Hunter (index 2)
    rules = build_battle_rules(gd, "base", 85.0)
    hs_g = [HeroState(c, c.position, c.vitals[0], c.vitals[0], 0.0) for c in comp_3]
    run_single_battle(hs_g, pool.boss_group, rules, random.Random(17), max_rounds=1)
    assert hs_g[2].guarded_by in (1, 3), "MAA/HM pure guard must protect unshielded ally against darkest_eye"

    # Full DD2 expedition: 3x Talisman + pure guard slashes stress and affliction vs 0x naked
    sks = [h.selected_combat_skills for h in p_dd2]
    r_naked = simulate_expedition_crn(q_dd2, p_dd2, [4, 3, 2, 1], sks, {}, gd, seed=42, provision_cost=2000)
    r_prot = simulate_expedition_crn(q_dd2, p_dd2, [4, 3, 2, 1], sks, trks_3, gd, seed=42, provision_cost=2000)
    avg_s_naked = sum(r_naked.expected_end_stress_by_guid.values()) / 4.0
    avg_s_prot = sum(r_prot.expected_end_stress_by_guid.values()) / 4.0
    assert avg_s_prot < avg_s_naked - 25.0
    assert r_prot.affliction_risk_pct < r_naked.affliction_risk_pct - 20.0


def test_riposte_decay_hallway_100_stress_and_short_7_corridors(gd: GameData) -> None:
    q_short = _mk_quest("crypts", 3, 1, qid="q_phys_checks")
    rules = build_battle_rules(gd, "base", 85.0)

    # 1. Riposte rip_rem strictly decays each hero turn (R1-08 / R6-08)
    hwm_h = _mk_hero(gd, 71, "highwayman", 3, ["wicked_slice", "opened_vein", "pistol_shot", "grape_shot_blast"])
    c_hwm = compile_hero(hwm_h, 2, hwm_h.selected_combat_skills, [], q_short, gd)
    hs_r = [HeroState(c_hwm, 2, c_hwm.vitals[0], c_hwm.vitals[0], 0.0)]
    hs_r[0].rip_rem = 3
    from dd1_calc.combat_battle_ops import tick_hero_preturn
    for expected in (2, 1, 0, 0):
        tick_hero_preturn(0, hs_r, rules, 1, lambda: 0.1)
        assert hs_r[0].rip_rem == expected

    # 2. Hallway crossing 100 stress resolves affliction (+4 party spread) AND virtue (45 stress) (R1-09)
    h_hp, h_st, h_al = [30.0, 30.0], [102.0, 20.0], [1, 1]
    h_af, h_vt, h_ddr = [0, 0], [0, 0], [0, 0]
    check_hallway_stress_flat(0, h_hp, h_st, h_al, h_af, h_vt, h_ddr, (0.75, 0.75), (0.67, 0.67), rules, 0.90, 0.10)
    assert h_af[0] == 1 and h_vt[0] == 0 and h_st[1] == 24.0

    h_hp2, h_st2, h_al2 = [30.0, 30.0], [102.0, 20.0], [1, 1]
    h_af2, h_vt2, h_ddr2 = [0, 0], [0, 0], [0, 0]
    check_hallway_stress_flat(0, h_hp2, h_st2, h_al2, h_af2, h_vt2, h_ddr2, (0.75, 0.75), (0.67, 0.67), rules, 0.10, 0.10)
    assert h_vt2[0] == 1 and h_af2[0] == 0 and abs(h_st2[0] - 45.0) < 1e-6

    # 3. Short quest (length=1, battles=4, corridors=7) runs all 7 corridors without truncation (R1-09)
    cfg_short = _prepare_exp_cfg(q_short, [hwm_h], [c_hwm], gd, "base", 85.0, 1000, 7)
    battles, cor_base, cor_rem, _ = cfg_short.geom_cfg
    assert battles == 4
    total_corridors = sum(cor_base + (1 if bi < cor_rem else 0) for bi in range(battles))
    assert total_corridors == 7, f"Expected 7 corridors for short quest, got {total_corridors}"
