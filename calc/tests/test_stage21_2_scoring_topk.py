"""Stage 2.1-2C2 verification suite against real data/gamedata_calc.json.

Covers WAVE2_DESIGN.md §3.4 assertions #1, #2, #3, #5 plus 3-tier torch scoring,
21 curio-tag region routing, 3 guaranteed Top-K slots, ScenarioConstraints, and Wave 3 hooks.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from dd1_calc import boss_rules, scoring, skill_profiles
from dd1_calc.boss_rules import _triggers_wilbur_retaliation, detect_boss_profile, evaluate_boss_checks
from dd1_calc.cpsat_synergy import build_region_curio_profile, hero_curio_region_adjustment
from dd1_calc.cpsat_trinkets import find_position_sensitive_trinkets, trinket_pair_bonus
from dd1_calc.gamedata import GameData, load_gamedata, parse_target_spec
from dd1_calc.models import (
    BuildingSnapshot,
    HeroQuirk,
    HeroSnapshot,
    PartyMemberPlan,
    QuestSnapshot,
    SaveSnapshot,
    ScenarioConstraints,
    SkillPlanItem,
    StorageTrinket,
    Wallet,
)
from dd1_calc.optimizer_cpsat import (
    class_party_cap,
    solve_party_for_quest,
    solve_topk_parties_for_quest,
)
from dd1_calc.scoring import (
    StatDelta,
    delta_to_combat_value,
    derive_hero_context,
    evaluate_buff_ids,
    score_quirk,
    score_trinket,
)
from dd1_calc.skill_profiles import resolve_skill_capability

CALC_GAMEDATA_PATH = Path(__file__).resolve().parents[2] / "data" / "gamedata_calc.json"


@pytest.fixture(scope="module")
def calc_gd() -> GameData:
    if not CALC_GAMEDATA_PATH.is_file():
        pytest.skip(f"Real gamedata_calc.json not found at {CALC_GAMEDATA_PATH}")
    gd, warns = load_gamedata(str(CALC_GAMEDATA_PATH))
    assert not warns, f"Unexpected gamedata_calc load warnings: {warns}"
    assert len(gd.heroes) == 16 and len(gd.trinkets) >= 200 and len(gd.curios) >= 50
    return gd


def _hero(
    guid: int, name: str, cls: str, lv: int = 2, stress: float = 0.0,
    skills: list[str] | None = None, quirks: list[HeroQuirk] | None = None,
    affliction: str | None = None, weapon_rank: int = 2, armour_rank: int = 2,
) -> HeroSnapshot:
    return HeroSnapshot(
        guid=guid, name=name, hero_class=cls, resolve_level=lv, status="available",
        hp=32.0, base_max_hp=32.0, max_hp=32.0, stress=stress,
        weapon_rank=weapon_rank, armour_rank=armour_rank,
        affliction_type_id=affliction,
        unlocked_combat_skills=skills or [], selected_combat_skills=skills or [],
        quirks=quirks or [],
    )


def _snap(
    heroes: list[HeroSnapshot], quest: QuestSnapshot, *,
    gold: int = 20000, guild_unlocked: bool = True, trinkets: list[StorageTrinket] | None = None,
) -> SaveSnapshot:
    return SaveSnapshot(
        game_mode="base", week=12, wallet=Wallet(gold=gold),
        buildings=[
            BuildingSnapshot(id="stage_coach", unlocked=True, upgrades={"rostersize": 5}),
            BuildingSnapshot(id="guild", unlocked=guild_unlocked),
        ],
        roster=heroes, trinket_storage=trinkets or [], quests=[quest],
    )


def test_assert1_in_rank_trinket_binding_and_no_double_counting(calc_gd: GameData) -> None:
    """§3.4 #1: 4-rank snipers_ring > +5.0, 1-rank boss_prophet <= 0.0, 2-rank profane_scroll active."""
    all_in_rank = find_position_sensitive_trinkets(sorted(calc_gd.trinkets.keys()), calc_gd)
    assert {"snipers_ring", "boss_prophet", "profane_scroll", "guardians_shield"} <= all_in_rank

    sniper_r4, _ = score_trinket("snipers_ring", calc_gd, "arbalest", "crypts", position=4, difficulty=3)
    sniper_r1, _ = score_trinket("snipers_ring", calc_gd, "arbalest", "crypts", position=1, difficulty=3)
    prophet_r1, _ = score_trinket("boss_prophet", calc_gd, "crusader", "crypts", position=1, difficulty=3)
    prophet_r4, _ = score_trinket("boss_prophet", calc_gd, "arbalest", "crypts", position=4, difficulty=3)
    profane_r2, _ = score_trinket("profane_scroll", calc_gd, "vestal", "crypts", position=2, difficulty=3)
    profane_r4, _ = score_trinket("profane_scroll", calc_gd, "vestal", "crypts", position=4, difficulty=3)

    assert sniper_r4 > 5.0 and sniper_r1 < 0.0
    assert prophet_r1 <= 0.0 and prophet_r4 > 20.0
    assert profane_r2 > 10.0 and profane_r2 > profane_r4 + 10.0

    quest = QuestSnapshot(index=1, id="q_ruins_vet", dungeon="crypts", difficulty=3, length=1)
    heroes = [
        _hero(1, "十字军", "crusader", 3, skills=["smite", "stunning_blow", "zealous_accusation", "bulwark_of_faith"]),
        _hero(2, "老兵", "man_at_arms", 3, skills=["crush", "rampart", "defender", "bolster"]),
        _hero(3, "修女", "vestal", 3, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
        _hero(4, "弩手", "arbalest", 3, skills=["sniper_shot", "sniper_mark", "battlefield_bandage", "bola"]),
    ]
    snap = _snap(
        heroes, quest,
        trinkets=[
            StorageTrinket(id="snipers_ring", count=1),
            StorageTrinket(id="boss_prophet", count=2),
        ],
    )
    sel = solve_party_for_quest(heroes, quest, calc_gd, snapshot=snap, seed=42)
    assert sel is not None
    by_cls = {cand.hero.hero_class: (pos, trks) for pos, cand, _, trks in sel.assignments}
    assert by_cls["arbalest"][0] == 4
    assert "snipers_ring" in by_cls["arbalest"][1]
    for pos, cand, _, trks in sel.assignments:
        if pos in (1, 2, 3):
            assert "boss_prophet" not in trks, f"Rank {pos} {cand.hero.hero_class} wrongly equipped boss_prophet"


def test_assert2_wilbur_retaliation_and_official_shrieker_zh(calc_gd: GameData) -> None:
    """§3.4 #2: Wilbur blocks exact 10 skills, passes flare/skeet_shot/solo + 25 single skills; Shrieker uses 尖叫魔."""
    blocked, pass_aoe_or_r4, pass_single = set(), set(), set()
    for cls, hdef in sorted(calc_gd.heroes.items()):
        for sid, lvs in sorted(hdef.combat_skills.items()):
            if not lvs:
                continue
            sk = lvs[0]
            spec = parse_target_spec(sk.target_spec)
            if spec.is_friendly or spec.is_self or (4 not in spec.ranks):
                continue
            cap = resolve_skill_capability(calc_gd, cls, sid, 0)
            hit_raw = _triggers_wilbur_retaliation(sk, calc_gd)
            hit_cap = _triggers_wilbur_retaliation(cap, calc_gd)
            assert hit_raw == hit_cap
            if hit_raw:
                blocked.add((cls, sid))
            elif spec.is_aoe or spec.is_random or tuple(spec.ranks) == (4,):
                pass_aoe_or_r4.add((cls, sid))
            else:
                pass_single.add((cls, sid))

    assert len(blocked) == 10
    assert {
        ("plague_doctor", "blinding_gas"),
        ("man_at_arms", "bellow"),
        ("houndmaster", "hounds_harry"),
        ("arbalest", "blindfire"),
        ("hellion", "iron_swan"),
    } <= blocked
    assert pass_aoe_or_r4 == {("arbalest", "flare"), ("musketeer", "skeet_shot"), ("jester", "solo")}
    assert len(pass_single) == 25

    # Official Simplified Chinese name 尖叫魔 (zero legacy 尖啸者).
    shrieker_q = QuestSnapshot(index=1, id="plot_crow_trinket", dungeon="weald", difficulty=5, length=1)
    prof = detect_boss_profile(shrieker_q)
    assert prof is not None and "尖叫魔" in prof.name_zh and "尖啸者" not in prof.name_zh
    checks = evaluate_boss_checks(
        shrieker_q,
        [PartyMemberPlan(position=4, hero_guid=1, name="修女", hero_class="vestal", class_name_zh="修女",
                         recommended_skills=[SkillPlanItem(id="divine_grace", name_zh="圣恩")])],
        calc_gd,
    )
    assert any("尖叫魔" in c.name and "尖啸者" not in c.name and "尖啸者" not in c.detail for c in checks)
    assert "尖啸者" not in Path(boss_rules.__file__).read_text(encoding="utf-8")


def test_assert5_veteran_calibration_torch_tiers_and_dead_fallbacks_removed(calc_gd: GameData) -> None:
    """§3.4 #5: Veteran 4-class calibration, 3-tier torch, firstroundonly 0.55/0.45, camp isolation, no dead fallbacks."""
    assert not hasattr(scoring, "HEIRLOOM_ZH")
    assert not hasattr(skill_profiles, "_FALLBACK_CLASS_PROFILES")
    assert not hasattr(skill_profiles, "_synthesize_fallback_skill")

    # 1. Veteran calibration table (diff=3, Lv2): Leper/Hellion/Arbalest/Vestal
    results: dict[str, tuple[float, float, float, float, float, float]] = {}
    for cls in ("leper", "hellion", "arbalest", "vestal"):
        ctx = derive_hero_context(cls, calc_gd, difficulty=3)
        results[cls] = (
            delta_to_combat_value(StatDelta(acc=0.10), hero_context=ctx),
            delta_to_combat_value(StatDelta(dmg_mult=0.10), hero_context=ctx),
            delta_to_combat_value(StatDelta(spd=1.0), hero_context=ctx),
            delta_to_combat_value(StatDelta(crit=0.05), hero_context=ctx),
            delta_to_combat_value(StatDelta(prot=0.10), hero_context=ctx),
            delta_to_combat_value(StatDelta(dodge=0.10), hero_context=ctx),
        )
    lep_acc, lep_dmg, lep_spd, lep_crit, lep_prot, lep_dodge = results["leper"]
    hel_acc, hel_dmg, hel_spd, hel_crit, hel_prot, hel_dodge = results["hellion"]
    arb_acc, arb_dmg, arb_spd, arb_crit, arb_prot, arb_dodge = results["arbalest"]
    ves_acc, ves_dmg, ves_spd, ves_crit, ves_prot, ves_dodge = results["vestal"]

    # Strict physical ordering & magnitude matching §3.3 table
    assert lep_dmg > lep_acc > lep_spd and lep_spd < 3.0 and lep_dmg == pytest.approx(14.0, abs=0.8)
    assert hel_acc > hel_spd and hel_dmg > hel_spd and 3.8 <= hel_spd <= 5.0
    assert arb_acc < hel_acc and arb_dmg == pytest.approx(7.7, abs=0.8) and arb_crit > arb_acc
    assert ves_prot > ves_acc and ves_dodge > ves_dmg and ves_spd < 2.5
    assert hel_dodge > lep_dodge and lep_prot == pytest.approx(6.67, abs=0.2)

    # 2. Camp isolation + stress_heal_done vs stress_heal_recv
    s_gift, d_gift, _ = score_quirk(HeroQuirk(id="gift_of_the_healer", is_positive=True), calc_gd, hero_class="vestal")
    assert s_gift > 0.0 and d_gift.heal_done == 0.0 and d_gift.camp_heal_done == pytest.approx(0.20)
    s_res, d_res, _ = score_quirk(HeroQuirk(id="resilient", is_positive=True), calc_gd, hero_class="highwayman")
    s_rum, d_rum, _ = score_quirk(HeroQuirk(id="ruminator", is_positive=False), calc_gd, hero_class="highwayman")
    assert s_res > 0.0 > s_rum
    assert d_res.stress_heal_done == 0.0 and d_res.stress_heal_recv == pytest.approx(0.10)
    assert d_rum.stress_heal_done == 0.0 and d_rum.stress_heal_recv == pytest.approx(-0.10)

    # 3. Three-tier torch propagation: 85 (radiant) / 35 (dim) / 0 (torchless)
    sun_85, _ = score_trinket("sun_ring", calc_gd, "highwayman", "crypts", torch_level=85.0)
    sun_35, _ = score_trinket("sun_ring", calc_gd, "highwayman", "crypts", torch_level=35.0)
    sun_0, _ = score_trinket("sun_ring", calc_gd, "highwayman", "crypts", torch_level=0.0)
    assert sun_85 > 5.0 and sun_35 < 0.0 and sun_0 < 0.0

    moon_85, _ = score_trinket("moon_ring", calc_gd, "highwayman", "crypts", torch_level=85.0)
    moon_35, _ = score_trinket("moon_ring", calc_gd, "highwayman", "crypts", torch_level=35.0)
    moon_0, _ = score_trinket("moon_ring", calc_gd, "highwayman", "crypts", torch_level=0.0)
    assert moon_0 > 10.0 and moon_0 > moon_35 and moon_85 < 0.0

    wol_85, _, _ = score_quirk(HeroQuirk(id="warrior_of_light", is_positive=True), calc_gd, hero_class="crusader", torch_level=85.0)
    wol_35, _, _ = score_quirk(HeroQuirk(id="warrior_of_light", is_positive=True), calc_gd, hero_class="crusader", torch_level=35.0)
    assert wol_85 > 8.0 and wol_35 == pytest.approx(0.0)

    # 4. firstroundonly & is_false_rule static 0.55 / 0.45 weighting (real BuffDef IDs from calc_gd)
    d_t1 = evaluate_buff_ids(["TRINKET_firstroundonly_SPD_B1"], calc_gd, "T1")
    d_t2 = evaluate_buff_ids(["TRINKET_NOTfirstroundonly_SPD_B2"], calc_gd, "T2+")
    assert d_t1.spd == pytest.approx(4.0 * 0.55)
    assert d_t2.spd == pytest.approx(2.0 * 0.45)


def test_assert3_dance_lunge_mark_guard_synergies_and_topk_speed(calc_gd: GameData) -> None:
    """§3.4 #3: 1-2 dance & 2-rank lunge get positive synergy; mark/guard/riposte active; Top-K 4-5 distinct < 200ms."""
    quest = QuestSnapshot(index=1, id="q_ruins_med", dungeon="crypts", difficulty=3, length=2)

    # 1) Rank 1-2 HWM Point Blank Shot + HWM/MAA forward advance gets positive dance synergy
    dance12_heroes = [
        _hero(1, "近射强盗", "highwayman", 3, skills=["point_blank_shot", "wicked_slice", "opened_vein", "pistol_shot"]),
        _hero(2, "突进强盗", "highwayman", 3, skills=["duelist_advance", "wicked_slice", "opened_vein", "pistol_shot"]),
        _hero(3, "瘟疫", "plague_doctor", 3, skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"]),
        _hero(4, "修女", "vestal", 3, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
    ]
    sel_d12 = solve_party_for_quest(dance12_heroes, quest, calc_gd, snapshot=_snap(dance12_heroes, quest, guild_unlocked=False), seed=11)
    assert sel_d12 is not None and sel_d12.has_dance_synergy is True
    # Control without move_back/move_forward loop scores strictly lower
    nodance_heroes = [
        _hero(1, "稳扎强盗", "highwayman", 3, skills=["wicked_slice", "opened_vein", "pistol_shot", "grape_shot_blast"]),
        _hero(2, "稳扎老兵", "man_at_arms", 3, skills=["crush", "defender", "bolster", "bellow"]),
        dance12_heroes[2], dance12_heroes[3],
    ]
    sel_nod12 = solve_party_for_quest(nodance_heroes, quest, calc_gd, snapshot=_snap(nodance_heroes, quest, guild_unlocked=False), seed=11)
    assert sel_nod12 is not None and sel_nod12.has_dance_synergy is False

    # 2) Grave Robber 2-rank lunge (R4 -> R2) pushes R3->R4 and R2->R3 safely -> positive dance synergy
    lunge_heroes = [
        _hero(1, "十字军", "crusader", 3, skills=["smite", "stunning_blow", "holy_lance", "inspiring_cry"]),
        _hero(2, "强盗", "highwayman", 3, skills=["wicked_slice", "pistol_shot", "opened_vein", "grape_shot_blast"]),
        _hero(3, "修女", "vestal", 3, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
        _hero(4, "盗墓贼", "grave_robber", 3, skills=["lunge", "pick", "thrown_dagger", "shadow_fade"]),
    ]
    sel_lunge = solve_party_for_quest(lunge_heroes, quest, calc_gd, snapshot=_snap(lunge_heroes, quest, guild_unlocked=False), seed=22)
    assert sel_lunge is not None and sel_lunge.has_dance_synergy is True
    pos_map = {cand.hero.hero_class: pos for pos, cand, _, _ in sel_lunge.assignments}
    assert pos_map["grave_robber"] in (3, 4)

    # Anti-case: Grave Robber lunge with two R1/R2-only Lepers who paralyze at R3 must NOT claim dance synergy
    paralyze_heroes = [
        _hero(1, "麻风甲", "leper", 3, skills=["chop", "hew", "solemnity", "withstand"]),
        _hero(2, "麻风乙", "leper", 3, skills=["chop", "hew", "solemnity", "withstand"]),
        _hero(3, "修女", "vestal", 3, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
        _hero(4, "盗墓贼", "grave_robber", 3, skills=["lunge", "pick", "thrown_dagger", "shadow_fade"]),
    ]
    sel_bad_lunge = solve_party_for_quest(paralyze_heroes, quest, calc_gd, snapshot=_snap(paralyze_heroes, quest, guild_unlocked=False), seed=22)
    assert sel_bad_lunge is not None and sel_bad_lunge.has_dance_synergy is False

    # 3) Mark synergy & Guard+Riposte synergy
    mark_heroes = [
        _hero(1, "赏金", "bounty_hunter", 3, skills=["collect_bounty", "target_tag", "uppercut", "finish_him"]),
        _hero(2, "训犬", "houndmaster", 3, skills=["hounds_rush", "whistle", "guard_dog", "howl"]),
        _hero(3, "神秘", "occultist", 3, skills=["wyrd_reconstruction", "disruptive_curse", "bloodlet", "abyssal_artillery"]),
        _hero(4, "弩手", "arbalest", 3, skills=["sniper_shot", "sniper_mark", "battlefield_bandage", "flare"]),
    ]
    sel_mark = solve_party_for_quest(mark_heroes, quest, calc_gd, snapshot=_snap(mark_heroes, quest, guild_unlocked=False), seed=33)
    assert sel_mark is not None and sel_mark.has_mark_synergy is True

    prot_rip_heroes = [
        _hero(1, "老兵", "man_at_arms", 3, skills=["crush", "defender", "bolster", "retribution"]),
        _hero(2, "强盗", "highwayman", 3, skills=["duelist_advance", "wicked_slice", "pistol_shot", "opened_vein"]),
        _hero(3, "古董商", "antiquarian", 3, skills=["protect_me", "festering_vapours", "fortifying_vapours", "invigorating_vapours"]),
        _hero(4, "修女", "vestal", 3, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
    ]
    sel_pr = solve_party_for_quest(prot_rip_heroes, quest, calc_gd, snapshot=_snap(prot_rip_heroes, quest, guild_unlocked=False), seed=44)
    assert sel_pr is not None and sel_pr.has_guard_riposte_synergy is True

    # 4) No-Good Cut Top-K produces 4-5 distinct squads within < 200 ms
    big_roster = [
        _hero(1, "十字军", "crusader", 3, skills=["smite", "stunning_blow", "holy_lance", "inspiring_cry"]),
        _hero(2, "老兵", "man_at_arms", 3, skills=["crush", "rampart", "defender", "bolster"]),
        _hero(3, "近射强盗", "highwayman", 3, skills=["point_blank_shot", "wicked_slice", "pistol_shot", "opened_vein"]),
        _hero(4, "突进强盗", "highwayman", 3, skills=["duelist_advance", "wicked_slice", "pistol_shot", "opened_vein"]),
        _hero(5, "盗墓贼", "grave_robber", 3, skills=["lunge", "pick", "thrown_dagger", "shadow_fade"]),
        _hero(6, "瘟疫", "plague_doctor", 3, skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"]),
        _hero(7, "修女", "vestal", 3, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
        _hero(8, "神秘", "occultist", 3, skills=["wyrd_reconstruction", "disruptive_curse", "bloodlet", "abyssal_artillery"]),
        _hero(9, "古董商", "antiquarian", 3, skills=["protect_me", "festering_vapours", "fortifying_vapours", "invigorating_vapours"]),
    ]
    snap_big = _snap(big_roster, quest, guild_unlocked=True)
    t0 = time.perf_counter()
    topk = solve_topk_parties_for_quest(big_roster, quest, calc_gd, snapshot=snap_big, seed=100, k=5)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert 4 <= len(topk) <= 5
    member_sets = {frozenset(c.hero.guid for _, c, _, _ in s.assignments) for s in topk}
    assert len(member_sets) >= 4
    assert elapsed_ms < 200.0, f"Top-K took {elapsed_ms:.1f} ms (>= 200 ms)"
    assert any(s.has_dance_synergy for s in topk)
    assert any(s.has_antiquarian for s in topk)
    assert any(s.unlock_cost_total == 0 for s in topk)


def test_guaranteed_slots_zero_unlock_safe_dance_and_antiquarian_plus_small_pool(calc_gd: GameData) -> None:
    """Verify all 3 guaranteed slots trigger explicitly, Antiquarian is skipped on bosses, and <5 pool uses rank cut."""
    quest = QuestSnapshot(index=1, id="q_ruins_short", dungeon="crypts", difficulty=1, length=1)
    # High-level roster with suboptimal unlocked skills + afflicted veteran + Antiquarian + healthy backups
    roster = [
        _hero(1, "折磨老将", "crusader", 2, stress=92.0, affliction="abusive", skills=["smite", "stunning_blow", "zealous_accusation", "bulwark_of_faith"]),
        _hero(2, "缺技瘟疫", "plague_doctor", 2, stress=0.0, skills=["incision", "noxious_blast", "emboldening_vapours", "disorienting_blast"]),
        _hero(3, "缺技修女", "vestal", 2, stress=0.0, skills=["mace_bash", "gods_hand", "gods_illumination", "judgement"]),
        _hero(4, "强盗甲", "highwayman", 2, stress=0.0, skills=["point_blank_shot", "wicked_slice", "pistol_shot", "opened_vein"]),
        _hero(5, "强盗乙", "highwayman", 2, stress=0.0, skills=["duelist_advance", "wicked_slice", "pistol_shot", "opened_vein"]),
        _hero(6, "老兵", "man_at_arms", 2, stress=0.0, skills=["crush", "rampart", "defender", "bolster"]),
        _hero(7, "古董商", "antiquarian", 1, stress=0.0, skills=["protect_me", "festering_vapours", "fortifying_vapours", "invigorating_vapours"]),
    ]
    snap = _snap(roster, quest, gold=30000, guild_unlocked=True)
    topk = solve_topk_parties_for_quest(roster, quest, calc_gd, snapshot=snap, seed=7, k=5)
    assert len(topk) >= 4
    assert any(s.unlock_cost_total == 0 and s.afflicted_count == 0 and s.max_stress < 80.0 for s in topk)
    assert any(s.has_dance_synergy for s in topk)
    assert any(s.has_antiquarian for s in topk)

    # On a Boss quest (Swine Prince), Antiquarian guaranteed slot MUST NOT be forced
    boss_q = QuestSnapshot(index=2, id="plot_kill_swine_prince_1", dungeon="warrens", quest_type="kill_boss", difficulty=1, length=2)
    boss_roster = [
        _hero(1, "十字军", "crusader", 2, skills=["smite", "stunning_blow", "battle_heal", "inspiring_cry"]),
        _hero(2, "恶女", "hellion", 2, skills=["wicked_hack", "bleed_out", "if_it_bleeds", "adrenaline_rush"]),
        _hero(3, "弩手", "arbalest", 2, skills=["sniper_shot", "sniper_mark", "battlefield_bandage", "flare"]),
        _hero(4, "修女", "vestal", 2, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
        _hero(5, "老兵", "man_at_arms", 2, skills=["crush", "rampart", "defender", "bolster"]),
        _hero(6, "古董商", "antiquarian", 0, stress=60.0, skills=["protect_me", "festering_vapours", "fortifying_vapours", "invigorating_vapours"]),
    ]
    boss_topk = solve_topk_parties_for_quest(boss_roster, boss_q, calc_gd, snapshot=_snap(boss_roster, boss_q, guild_unlocked=False), seed=7, k=4)
    assert not any(s.slot_tag == "antiquarian" for s in boss_topk)

    # Small pool (<5 heroes) degenerates cleanly to formation cut yielding distinct rank layouts
    small4 = [
        _hero(1, "强盗甲", "highwayman", 2, skills=["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"]),
        _hero(2, "老兵", "man_at_arms", 2, skills=["crush", "rampart", "defender", "bolster"]),
        _hero(3, "修女", "vestal", 2, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
        _hero(4, "神秘", "occultist", 2, skills=["wyrd_reconstruction", "disruptive_curse", "bloodlet", "abyssal_artillery"]),
    ]
    small_topk = solve_topk_parties_for_quest(small4, quest, calc_gd, snapshot=_snap(small4, quest, guild_unlocked=False), seed=9, k=4)
    layouts = {tuple((p, c.hero.guid) for p, c, _, _ in s.assignments) for s in small_topk}
    assert len(layouts) >= 2


def test_21_curio_tag_routing_scenario_constraints_and_wave3_hooks(calc_gd: GameData) -> None:
    """Verify all 21 curio_tag quirks route correctly Ruins vs Cove, pin/ban/torch hard-enforce, and Wave 3 hooks."""
    curio_tag_quirks = [qid for qid, q in calc_gd.quirks.items() if q.curio_tag]
    assert len(curio_tag_quirks) == 21

    ruins_prof = build_region_curio_profile("crypts", calc_gd)
    cove_prof = build_region_curio_profile("cove", calc_gd)
    warrens_prof = build_region_curio_profile("warrens", calc_gd)
    assert ruins_prof.region_name == "Ruins" and cove_prof.region_name == "Cove"
    assert cove_prof.region_tag_counts.get("Body", 0) == 0 and ruins_prof.region_tag_counts.get("Body", 0) >= 1
    assert cove_prof.has_exclusive_purge is True and warrens_prof.has_exclusive_purge is True and ruins_prof.has_exclusive_purge is False

    def _adj(qid: str, dungeon: str, *, is_locked: bool = True) -> float:
        h = _hero(99, "测试", "crusader", quirks=[HeroQuirk(id=qid, is_positive=False, is_locked=is_locked)])
        return hero_curio_region_adjustment(h, dungeon, calc_gd)

    # Body / Haunted / Reflective / Torture prefer Cove over Ruins; Drink / Food prefer Ruins over Cove
    for qid in ("necromania", "corvids_appetite", "paranormania", "egomania", "bloodthirsty", "dacnomania"):
        assert _adj(qid, "cove") > _adj(qid, "crypts"), f"{qid} should prefer Cove over Ruins"
    for qid in ("dipsomania", "sitiomania", "tapeworm"):
        assert _adj(qid, "crypts") > _adj(qid, "cove"), f"{qid} should prefer Ruins over Cove"
    # Unlocked negative quirk (e.g. unlocked kleptomaniac) receives Cove free-purge bonus vs Ruins
    assert _adj("kleptomaniac", "cove", is_locked=False) > _adj("kleptomaniac", "crypts", is_locked=False)

    # ScenarioConstraints: pin_heroes, ban_heroes, torch_strategy hard enforcement
    quest = QuestSnapshot(index=1, id="q_cove", dungeon="cove", difficulty=1, length=1)
    roster = [
        _hero(1, "强盗甲", "highwayman", 1, skills=["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"]),
        _hero(2, "老兵", "man_at_arms", 1, skills=["crush", "rampart", "defender", "bolster"]),
        _hero(3, "修女", "vestal", 1, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
        _hero(4, "瘟疫", "plague_doctor", 1, skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"]),
        _hero(5, "古董商", "antiquarian", 0, stress=20.0, skills=["protect_me", "festering_vapours", "fortifying_vapours", "invigorating_vapours"]),
        _hero(6, "十字军", "crusader", 1, skills=["smite", "stunning_blow", "zealous_accusation", "inspiring_cry"]),
    ]
    snap = _snap(
        roster, quest, guild_unlocked=False,
        trinkets=[StorageTrinket(id="sun_ring", count=1), StorageTrinket(id="moon_ring", count=1)],
    )
    cons_pin_ban = ScenarioConstraints(pin_heroes=[5], ban_heroes=[1], torch_strategy="torchless")
    topk_c = solve_topk_parties_for_quest(roster, quest, calc_gd, snapshot=snap, constraints=cons_pin_ban, seed=55, k=4)
    assert len(topk_c) >= 1
    for sel in topk_c:
        guids = {c.hero.guid for _, c, _, _ in sel.assignments}
        assert 5 in guids and 1 not in guids
    # Under torchless (torch=0), moon_ring is equipped and sun_ring is avoided!
    top_trinkets = {tid for _, _, _, trks in topk_c[0].assignments for tid in trks}
    assert "moon_ring" in top_trinkets and "sun_ring" not in top_trinkets

    # Under radiant (torch=85), sun_ring is equipped and moon_ring is avoided!
    cons_rad = ScenarioConstraints(torch_strategy="radiant")
    sel_rad = solve_party_for_quest(roster, quest, calc_gd, snapshot=snap, constraints=cons_rad, seed=55)
    assert sel_rad is not None
    rad_trinkets = {tid for _, _, _, trks in sel_rad.assignments for tid in trks}
    assert "sun_ring" in rad_trinkets and "moon_ring" not in rad_trinkets

    # Invalid pin ∩ ban conflict raises ValueError
    with pytest.raises(ValueError):
        solve_topk_parties_for_quest(roster, quest, calc_gd, snapshot=snap, constraints=ScenarioConstraints(pin_heroes=[1], ban_heroes=[1]))

    # Wave 3 zero-cost hooks
    assert trinket_pair_bonus("sun_ring", "moon_ring", calc_gd) == 0.0
    assert class_party_cap("flagellant", ("crimson_court",)) is None


def test_r504_r608_no_single_skill_paralyzed_rank_or_fake_backline_filler(calc_gd: GameData) -> None:
    """R5-04 + R6-08: 3-melee Highwayman #13 must never be exiled to Rank 4 with only Pistol Shot."""
    from dd1_calc.cpsat_scoring import is_substantive_backline_skill

    illum = resolve_skill_capability(calc_gd, "vestal", "gods_illumination", 0)
    assert illum.can_hit_backline is True and is_substantive_backline_skill(illum) is False
    judg = resolve_skill_capability(calc_gd, "vestal", "judgement", 0)
    assert is_substantive_backline_skill(judg) is True

    quest = QuestSnapshot(index=4, id="q_ruins_w3", dungeon="crypts", difficulty=1, length=1)
    party4 = [
        _hero(7, "瘟疫", "plague_doctor", 1, skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"]),
        _hero(2, "Dismas", "highwayman", 1, skills=["opened_vein", "pistol_shot", "take_aim", "wicked_slice"]),
        _hero(13, "帕米拉", "highwayman", 0, skills=["opened_vein", "pistol_shot", "point_blank_shot", "wicked_slice"]),
        _hero(14, "帕申莱", "vestal", 0, skills=["divine_grace", "gods_comfort", "gods_hand", "gods_illumination"]),
    ]
    for gld in (False, True):
        snap = _snap(party4, quest, gold=11000, guild_unlocked=gld)
        topk = solve_topk_parties_for_quest(party4, quest, calc_gd, snapshot=snap, seed=7, k=4)
        assert len(topk) >= 1
        for sel in topk:
            by_g = {c.hero.guid: (p, sks) for p, c, sks, _ in sel.assignments}
            p13, sks13 = by_g[13]
            usable13 = [sk for sk in sks13 if p13 in sk.launch_ranks]
            assert len(usable13) >= 2, f"guild={gld}: #13 placed at rank {p13} with only {len(usable13)} usable skill"
            if not gld:
                assert p13 != 4, "#13 with 3 melee skills must never be exiled to rank 4"
        top_pos = {c.hero.guid: p for p, c, _, _ in topk[0].assignments}
        assert top_pos[13] in (1, 2, 3) and top_pos[14] in (3, 4)


def test_r107_synergy_leper_rank3_guild_unlocked_and_shadow_fade_healer_conflict(calc_gd: GameData) -> None:
    """R1-07: Guild-unlocked Leper is NOT rank-3 safe; shadow_fade penalizes pushing R3 main healer to R2."""
    quest = QuestSnapshot(index=1, id="q_ruins_med", dungeon="crypts", difficulty=3, length=2)

    # 1) Guild unlocked: 4 Grave Robber + 3 Vestal + 2 Leper + 1 Crusader (Leper only unlocked R1-2 skills)
    leper_party = [
        _hero(1, "十字军", "crusader", 3, skills=["smite", "stunning_blow", "zealous_accusation", "bulwark_of_faith"]),
        _hero(2, "麻风", "leper", 3, skills=["chop", "hew", "solemnity", "withstand"]),
        _hero(3, "修女", "vestal", 3, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
        _hero(4, "盗墓贼", "grave_robber", 3, skills=["lunge", "pick", "thrown_dagger", "shadow_fade"]),
    ]
    sel_lep = solve_party_for_quest(leper_party, quest, calc_gd, snapshot=_snap(leper_party, quest, guild_unlocked=True), seed=22)
    assert sel_lep is not None
    # Leper must stay in rank 1/2 (never paralyzed at rank 3), and pushing Leper to R3 must NOT grant dance synergy
    pos_by_cls = {c.hero.hero_class: p for p, c, _, _ in sel_lep.assignments}
    assert pos_by_cls["leper"] in (1, 2)
    if pos_by_cls["grave_robber"] == 4 and pos_by_cls["leper"] == 2:
        assert sel_lep.has_dance_synergy is False

    # 2) Direct check: 2-Leper + Vestal + Grave Robber with guild_unlocked=True MUST NOT claim dance synergy
    two_lepers = [
        _hero(1, "麻风甲", "leper", 3, skills=["chop", "hew", "solemnity", "withstand"]),
        _hero(2, "麻风乙", "leper", 3, skills=["chop", "hew", "solemnity", "withstand"]),
        _hero(3, "修女", "vestal", 3, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
        _hero(4, "盗墓贼", "grave_robber", 3, skills=["lunge", "pick", "thrown_dagger", "shadow_fade"]),
    ]
    sel_2lep = solve_party_for_quest(two_lepers, quest, calc_gd, snapshot=_snap(two_lepers, quest, guild_unlocked=True), seed=22)
    assert sel_2lep is not None and sel_2lep.has_dance_synergy is False

    # 3) shadow_fade (move_back=2) from R1 pushes R3 main-healer Vestal to R2 (unsafe), while R3 HWM is R2-safe
    sf_heroes = [
        _hero(1, "盗墓贼", "grave_robber", 3, skills=["shadow_fade", "pick", "thrown_dagger", "toxin_trickery"]),
        _hero(2, "十字军", "crusader", 3, skills=["smite", "stunning_blow", "zealous_accusation", "bulwark_of_faith"]),
        _hero(3, "修女", "vestal", 3, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
        _hero(4, "强盗", "highwayman", 3, skills=["pistol_shot", "wicked_slice", "opened_vein", "grape_shot_blast"]),
    ]
    sel_sf = solve_party_for_quest(sf_heroes, quest, calc_gd, snapshot=_snap(sf_heroes, quest, guild_unlocked=False), seed=31)
    assert sel_sf is not None
    sf_pos = {c.hero.hero_class: p for p, c, _, _ in sel_sf.assignments}
    # When Grave Robber is at R1 with shadow_fade, Vestal moves to R4 so R3 HWM safely buffers the R3->R2 shift
    if sf_pos["grave_robber"] == 1:
        assert sf_pos["vestal"] == 4
    # Direct conflict penalty check: forcing R1 Grave Robber (shadow_fade) + R3 Vestal (via R4 PD) strictly lowers score
    sf_pd_with = [
        _hero(1, "盗墓贼", "grave_robber", 3, skills=["shadow_fade", "pick", "thrown_dagger", "toxin_trickery"]),
        _hero(2, "十字军", "crusader", 3, skills=["smite", "stunning_blow", "zealous_accusation", "bulwark_of_faith"]),
        _hero(3, "修女", "vestal", 3, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
        _hero(4, "瘟疫", "plague_doctor", 3, skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"]),
    ]
    sf_pd_without = [
        _hero(1, "盗墓贼", "grave_robber", 3, skills=["flashing_daggers", "pick", "thrown_dagger", "toxin_trickery"]),
        *sf_pd_with[1:],
    ]
    sel_with = solve_party_for_quest(sf_pd_with, quest, calc_gd, snapshot=_snap(sf_pd_with, quest, guild_unlocked=False), seed=31)
    sel_without = solve_party_for_quest(sf_pd_without, quest, calc_gd, snapshot=_snap(sf_pd_without, quest, guild_unlocked=False), seed=31)
    assert sel_with is not None and sel_without is not None
    assert sel_with.objective_score < sel_without.objective_score - 10.0

    # 4) R1-07 #2: Even when actor at R3 is NOT rank-3 safe (single skill holy_lance), pushing R2 Leper into R3
    #    MUST STILL incur the -10 * SCORE_SCALE conflict penalty (never skipped by actor-safety guard).
    from ortools.sat.python import cp_model
    from dd1_calc.cpsat_scoring import CandidateHero, SCORE_SCALE
    from dd1_calc.cpsat_synergy import add_party_synergies
    from dd1_calc.skill_profiles import get_hero_skill_capabilities

    crus_h = _hero(1, "单技圣枪十字军", "crusader", 3, skills=["holy_lance", "smite", "stunning_blow", "zealous_accusation"])
    lep_h = _hero(2, "麻风", "leper", 3, skills=["chop", "hew", "solemnity", "withstand"])
    cands_r107 = [
        CandidateHero(crus_h, False, get_hero_skill_capabilities(crus_h, calc_gd), False, 0.0),
        CandidateHero(lep_h, False, get_hero_skill_capabilities(lep_h, calc_gd), False, 0.0),
    ]
    m_syn = cp_model.CpModel()
    y_syn = [m_syn.NewConstant(1), m_syn.NewConstant(1)]
    x_syn = {(i, p): m_syn.NewConstant(1 if (i == 0 and p == 3) or (i == 1 and p == 2) else 0) for i in (0, 1) for p in range(1, 5)}
    s_syn = {
        **{(0, sid): m_syn.NewConstant(1) for sid in crus_h.unlocked_combat_skills},
        **{(1, sid): m_syn.NewConstant(1) for sid in lep_h.unlocked_combat_skills},
    }
    obj_syn: list[cp_model.LinearExpr] = []
    syn_h = add_party_synergies(m_syn, cands_r107, 4, x_syn, y_syn, s_syn, {}, None, calc_gd, False, obj_syn)
    m_syn.Maximize(cp_model.LinearExpr.Sum(obj_syn))
    slv_syn = cp_model.CpSolver()
    assert slv_syn.Solve(m_syn) == cp_model.OPTIMAL
    assert not syn_h.dance_vars or all(slv_syn.Value(v) == 0 for v in syn_h.dance_vars)
    assert slv_syn.ObjectiveValue() == -10 * SCORE_SCALE


def test_r104_r202_r303_r111_keep_heroes_ban_actions_expansion_and_pin4(calc_gd: GameData) -> None:
    """Verify keep_heroes, full 9/9 expansion + roster_only guarantee, ban_actions, and pin-4 rank cuts."""
    from dd1_calc.cpsat_scoring import CandidateHero
    from dd1_calc.skill_profiles import get_hero_skill_capabilities

    quest = QuestSnapshot(index=1, id="q_ruins_app", dungeon="crypts", difficulty=1, length=1)

    # 1) Full 9/9 roster with only 3 available + 6 staffed, 10 deeds + 20 crests -> expansion allows coach recruit!
    roster_3avail = [
        _hero(1, "十字军", "crusader", 1, skills=["smite", "stunning_blow", "zealous_accusation", "inspiring_cry"]),
        _hero(2, "强盗", "highwayman", 1, skills=["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"]),
        _hero(3, "修女", "vestal", 1, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
        *[
            HeroSnapshot(guid=10 + i, name=f"休整{i}", hero_class="man_at_arms", resolve_level=1, status="staffed", hp=31, max_hp=31)
            for i in range(6)
        ],
    ]
    coach_2 = [
        _hero(201, "马车瘟疫", "plague_doctor", 0, skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"]),
        _hero(202, "马车老兵", "man_at_arms", 0, skills=["crush", "rampart", "defender", "bolster"]),
    ]
    snap_expand = SaveSnapshot(
        game_mode="base", week=8, wallet=Wallet(gold=15000, deed=10, crest=20),
        buildings=[BuildingSnapshot(id="stage_coach", unlocked=True, upgrades={"rostersize": 0}), BuildingSnapshot(id="guild", unlocked=False)],
        roster=roster_3avail, stage_coach_recruits=coach_2, quests=[quest],
    )
    cands_exp = [
        *[CandidateHero(h, False, get_hero_skill_capabilities(h, calc_gd), False, 0.0) for h in roster_3avail[:3]],
        *[CandidateHero(h, True, get_hero_skill_capabilities(h, calc_gd), False, 0.0) for h in coach_2],
    ]
    sel_exp = solve_party_for_quest(cands_exp, quest, calc_gd, snapshot=snap_expand, seed=11)
    assert sel_exp is not None and any(c.is_from_coach for _, c, _, _ in sel_exp.assignments)

    # Same 9/9 with 0 heirlooms (except portraits exchangeable to 3 deed + 4 crest: 10 portraits -> enough!)
    snap_exch = snap_expand.model_copy(update={"wallet": Wallet(gold=15000, portrait=10)})
    assert solve_party_for_quest(cands_exp, quest, calc_gd, snapshot=snap_exch, seed=11) is not None

    # 2) Full 9/9 with 4 available (incl 1 dismissible #90) + keep_heroes=[90] + 0 heirlooms: MUST NOT recruit coach!
    dismissible_h = _hero(
        90, "可解雇老兵", "man_at_arms", 0, stress=95.0, affliction="abusive",
        skills=["crush", "rampart", "defender", "bolster"],
        quirks=[HeroQuirk(id="kleptomaniac", is_positive=False, is_locked=True)],
    )
    roster_keep = [
        *roster_3avail[:3],
        dismissible_h,
        *[HeroSnapshot(guid=20 + i, name=f"休整{i}", hero_class="crusader", resolve_level=2, status="staffed", hp=35, max_hp=35) for i in range(5)],
    ]
    snap_keep = SaveSnapshot(
        game_mode="base", week=8, wallet=Wallet(gold=15000),
        buildings=[BuildingSnapshot(id="stage_coach", unlocked=True, upgrades={"rostersize": 0}), BuildingSnapshot(id="guild", unlocked=False)],
        roster=roster_keep, stage_coach_recruits=coach_2, quests=[quest],
    )
    cands_keep = [
        *[CandidateHero(h, False, get_hero_skill_capabilities(h, calc_gd), False, 0.0) for h in roster_keep[:4]],
        *[CandidateHero(h, True, get_hero_skill_capabilities(h, calc_gd), False, 0.0) for h in coach_2],
    ]
    topk_keep = solve_topk_parties_for_quest(
        cands_keep, quest, calc_gd, snapshot=snap_keep,
        constraints=ScenarioConstraints(keep_heroes=[90]), seed=17, k=4,
    )
    assert len(topk_keep) >= 1
    assert all(all(not c.is_from_coach for _, c, _, _ in s.assignments) for s in topk_keep)

    # With 10 deeds + 20 crests & 4 available roster heroes + coach: guaranteed slot preserves a roster-only team!
    snap_both = snap_keep.model_copy(update={"wallet": Wallet(gold=15000, deed=10, crest=20)})
    topk_both = solve_topk_parties_for_quest(cands_keep, quest, calc_gd, snapshot=snap_both, seed=17, k=4)
    assert any(all(not c.is_from_coach for _, c, _, _ in s.assignments) for s in topk_both)

    # 3) ban_actions: recruit:201 and unlock_skill:2:duelist_advance are hard-enforced
    h2_no_da = _hero(2, "强盗", "highwayman", 1, skills=["wicked_slice", "pistol_shot", "opened_vein", "grape_shot_blast"])
    snap_ban = SaveSnapshot(
        game_mode="base", week=8, wallet=Wallet(gold=25000),
        buildings=[BuildingSnapshot(id="stage_coach", unlocked=True, upgrades={"rostersize": 5}), BuildingSnapshot(id="guild", unlocked=True)],
        roster=[roster_3avail[0], h2_no_da, roster_3avail[2], _hero(4, "瘟疫", "plague_doctor", 1, skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"])],
        stage_coach_recruits=coach_2, quests=[quest],
    )
    cands_ban = [
        *[CandidateHero(h, False, get_hero_skill_capabilities(h, calc_gd), False, 0.0) for h in snap_ban.roster],
        *[CandidateHero(h, True, get_hero_skill_capabilities(h, calc_gd), False, 0.0) for h in coach_2],
    ]
    topk_ban = solve_topk_parties_for_quest(
        cands_ban, quest, calc_gd, snapshot=snap_ban,
        constraints=ScenarioConstraints(ban_actions=["recruit:201", "unlock_skill:2:duelist_advance"]),
        seed=19, k=4,
    )
    assert len(topk_ban) >= 1
    for sel in topk_ban:
        assert all(c.hero.guid != 201 for _, c, _, _ in sel.assignments)
        for _, c, sks, _ in sel.assignments:
            if c.hero.guid == 2:
                assert all(sk.skill_id != "duelist_advance" for sk in sks)

    # 4) R1-11: Pinning all 4 heroes in a >4 pool skips member cut and returns multiple valid rank formations
    pool6 = [
        _hero(1, "强盗甲", "highwayman", 2, skills=["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"]),
        _hero(2, "老兵", "man_at_arms", 2, skills=["crush", "rampart", "defender", "bolster"]),
        _hero(3, "修女", "vestal", 2, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
        _hero(4, "神秘", "occultist", 2, skills=["wyrd_reconstruction", "disruptive_curse", "bloodlet", "abyssal_artillery"]),
        _hero(5, "十字军", "crusader", 2, skills=["smite", "stunning_blow", "holy_lance", "inspiring_cry"]),
        _hero(6, "瘟疫", "plague_doctor", 2, skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"]),
    ]
    pin4_topk = solve_topk_parties_for_quest(
        pool6, quest, calc_gd, snapshot=_snap(pool6, quest, guild_unlocked=False),
        constraints=ScenarioConstraints(pin_heroes=[1, 2, 3, 4]), seed=29, k=4,
    )
    assert len(pin4_topk) >= 2
    assert all({c.hero.guid for _, c, _, _ in s.assignments} == {1, 2, 3, 4} for s in pin4_topk)
    assert len({tuple((p, c.hero.guid) for p, c, _, _ in s.assignments) for s in pin4_topk}) >= 2


def test_r406_r407_28_heroes_45_trinkets_lossless_pruning_and_determinism(calc_gd: GameData) -> None:
    """R4-06 + R4-07: Lossless Top-8 pruning cuts 28x45 trinket vars, matches exact Top-1, and stays deterministic."""
    from dd1_calc import cpsat_trinkets as ct
    from dd1_calc.combat_threats import resolve_dungeon_threat
    from dd1_calc.cpsat_scoring import prepare_candidates
    from dd1_calc.optimizer_cpsat import _compile_model

    classes = sorted(calc_gd.heroes.keys())
    roster = [
        _hero(
            i + 1, f"英雄{i + 1}", classes[i % len(classes)], lv=5, stress=float((i * 7) % 45),
            skills=sorted(calc_gd.heroes[classes[i % len(classes)]].combat_skills.keys())[:4],
            weapon_rank=4, armour_rank=4,
        )
        for i in range(28)
    ]
    in_rank = sorted(find_position_sensitive_trinkets(sorted(calc_gd.trinkets.keys()), calc_gd))[:8]
    others = [
        tid for tid in sorted(calc_gd.trinkets.keys())
        if tid not in in_rank and not calc_gd.trinkets[tid].hero_class_requirements and calc_gd.trinkets[tid].rarity != "kickstarter"
    ][:37]
    trks = [StorageTrinket(id=tid, count=1) for tid in in_rank + others]
    quest = QuestSnapshot(index=1, id="q_champ_med", dungeon="crypts", difficulty=5, length=2)
    snap = _snap(roster, quest, gold=40000, guild_unlocked=False, trinkets=trks)

    # Verify pruned trinket variable count << 28 * 45 = 1260
    threat = resolve_dungeon_threat(calc_gd, quest.dungeon, quest.difficulty)
    cands = prepare_candidates(roster, quest, threat, calc_gd)
    ctx, _ = _compile_model(cands, quest, threat, snap, calc_gd, "balanced", 85.0, set(), set(), set(), {}, 0)
    assert ctx is not None and len(ctx.t) < 400 and len(ctx.t_pos) < 120

    # Exact optimality parity vs unpruned 45 trinkets + fast runtime + strict determinism
    t0 = time.perf_counter()
    res_pruned = solve_topk_parties_for_quest(roster, quest, calc_gd, snapshot=snap, seed=42, k=4)
    ms_pruned = (time.perf_counter() - t0) * 1000.0
    res_repeat = solve_topk_parties_for_quest(roster, quest, calc_gd, snapshot=snap, seed=42, k=4)
    assert res_pruned == res_repeat
    assert len(res_pruned) >= 4 and ms_pruned < 800.0

    orig_k = ct._LOSSLESS_GENERIC_TOP_K
    try:
        ct._LOSSLESS_GENERIC_TOP_K = 999
        res_full = solve_party_for_quest(roster, quest, calc_gd, snapshot=snap, seed=42)
    finally:
        ct._LOSSLESS_GENERIC_TOP_K = orig_k
    assert res_full is not None
    assert res_pruned[0].objective_score == pytest.approx(res_full.objective_score, abs=1e-6)
