"""Regression suite running against the real extracted data/gamedata.json (Wave 1B)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from dd1_calc.boss_rules import (
    detect_boss_profile,
    evaluate_boss_checks,
    is_bleed_cure_skill,
    is_riposte_skill,
    is_true_guard_skill,
)
from dd1_calc.combat_math import attack_damage_distribution, resolve_dungeon_threat
from dd1_calc.engine import run_calculation
from dd1_calc.gamedata import GameData, load_gamedata
from dd1_calc.models import (
    BuildingSnapshot,
    CalcRequest,
    HeroQuirk,
    HeroSnapshot,
    PartyMemberPlan,
    QuestRewards,
    QuestSnapshot,
    SaveSnapshot,
    SkillPlanItem,
    StorageTrinket,
    Wallet,
)
from dd1_calc.optimizer import optimize_quests
from dd1_calc.optimizer_cpsat import roster_capacity
from dd1_calc.provisions import build_provisions, count_backpack_slots
from dd1_calc.scoring import score_trinket
from dd1_calc.skill_profiles import build_hero_combat_metrics, get_hero_skill_capabilities

REAL_GAMEDATA_PATH = Path(__file__).resolve().parents[2] / "data" / "gamedata.json"


@pytest.fixture(scope="module")
def real_gd() -> tuple[GameData, str]:
    if not REAL_GAMEDATA_PATH.is_file():
        pytest.skip(f"Real gamedata.json not found at {REAL_GAMEDATA_PATH}")
    gd, warns = load_gamedata(str(REAL_GAMEDATA_PATH))
    assert not warns, f"Unexpected gamedata load warnings: {warns}"
    assert len(gd.heroes) >= 15 and len(gd.effects) >= 500 and len(gd.trinkets) >= 200
    return gd, str(REAL_GAMEDATA_PATH)


def _hero(
    guid: int,
    name: str,
    cls: str,
    lv: int = 1,
    stress: float = 0.0,
    skills: list[str] | None = None,
    quirks: list[HeroQuirk] | None = None,
    trinkets: list[str] | None = None,
    dd_done: int = 0,
    status: str = "available",
) -> HeroSnapshot:
    return HeroSnapshot(
        guid=guid, name=name, hero_class=cls, resolve_level=lv, status=status,
        hp=30.0, base_max_hp=30.0, max_hp=30.0, stress=stress,
        dd_quests_completed=dd_done,
        unlocked_combat_skills=skills or [],
        selected_combat_skills=skills or [],
        trinkets=trinkets or [],
        quirks=quirks or [],
    )


def test_1_swine_prince_bans_riposte_and_aoe_with_mccormick_bound(real_gd: tuple[GameData, str]) -> None:
    gd, _ = real_gd
    # Real data-driven identification via EffectDef.riposte (singular duelist_advance!)
    assert is_riposte_skill(gd, "highwayman", "duelist_advance") is True
    assert is_riposte_skill(gd, "man_at_arms", "retribution") is True
    assert is_riposte_skill(gd, "highwayman", "pistol_shot") is False
    # Bleed cure excludes redeem
    assert is_bleed_cure_skill(gd, "plague_doctor", "battlefield_medicine") is True
    assert is_bleed_cure_skill(gd, "flagellant", "redeem") is False

    # Swine Prince with guild unlocked: Highwayman & PD MUST NOT equip duelist_advance / rank-4 AoE
    swine_q = QuestSnapshot(index=1, id="plot_kill_swine_prince_1", dungeon="warrens", quest_type="kill_boss", difficulty=1, length=2)
    snap = SaveSnapshot(
        game_mode="base", week=10, wallet=Wallet(gold=20000),
        buildings=[BuildingSnapshot(id="stage_coach", unlocked=True), BuildingSnapshot(id="guild", unlocked=True)],
        roster=[
            _hero(1, "十字军", "crusader", 2, skills=["smite", "stunning_blow", "zealous_accusation", "inspiring_cry"]),
            _hero(2, "强盗", "highwayman", 2, skills=["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"]),
            _hero(3, "瘟疫", "plague_doctor", 2, skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"]),
            _hero(4, "修女", "vestal", 2, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
        ],
        quests=[swine_q],
    )
    recs, _ = optimize_quests(snap, gd, "balanced", seed=101)
    assert len(recs) == 1
    assert all(c.passed for c in recs[0].boss_checks)
    for m in recs[0].party:
        sids = {s.id for s in m.recommended_skills}
        assert "duelist_advance" not in sids
        assert "retribution" not in sids
        assert "blinding_gas" not in sids
        assert "plague_grenade" not in sids

    # McCormick lower-bound test: guild LOCKED, riposte Highwayman ONLY has 4 skills incl. duelist_advance.
    # Solver CANNOT escape -1200 penalty; must bench riposte HWM in favor of clean Houndmaster!
    snap_mc = SaveSnapshot(
        game_mode="base", week=10, wallet=Wallet(gold=20000),
        buildings=[BuildingSnapshot(id="stage_coach", unlocked=True), BuildingSnapshot(id="guild", unlocked=False)],
        roster=[
            _hero(1, "十字军", "crusader", 2, skills=["smite", "stunning_blow", "battle_heal", "inspiring_cry"]),
            _hero(2, "反击强盗", "highwayman", 2, skills=["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"]),
            _hero(3, "安全弩手", "arbalest", 2, skills=["sniper_shot", "sniper_mark", "battlefield_bandage", "flare"]),
            _hero(4, "修女", "vestal", 2, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
            _hero(5, "安全恶女", "hellion", 2, skills=["wicked_hack", "bleed_out", "if_it_bleeds", "adrenaline_rush"]),
        ],
        quests=[swine_q],
    )
    recs_mc, _ = optimize_quests(snap_mc, gd, "balanced", seed=202)
    assert 2 not in {m.hero_guid for m in recs_mc[0].party}, "McCormick bound failed: riposte hero escaped penalty!"


def test_2_dd2_trinkets_true_guard_and_never_again(real_gd: tuple[GameData, str]) -> None:
    gd, _ = real_gd
    # Real data-driven guard distinction: defender & guard_dog = True, antiquarian.protect_me = False!
    assert is_true_guard_skill(gd, "man_at_arms", "defender") is True
    assert is_true_guard_skill(gd, "houndmaster", "guard_dog") is True
    assert is_true_guard_skill(gd, "antiquarian", "protect_me") is False

    # dd_trinket scores strongly in DD2 and generically, not 0.00
    v_dd2, _ = score_trinket("dd_trinket", gd, dungeon="darkestdungeon", boss_key="dd2")
    v_gen, _ = score_trinket("dd_trinket", gd)
    v_ruins, _ = score_trinket("dd_trinket", gd, dungeon="crypts")
    assert v_dd2 > 50.0 and v_gen > 20.0 and v_ruins == 0.0

    dd2_q = QuestSnapshot(index=1, id="plot_darkest_dungeon_2", dungeon="darkestdungeon", quest_type="plot_quest", difficulty=6, length=3)
    roster = [
        _hero(1, "老兵", "man_at_arms", 6, skills=["crush", "rampart", "defender", "bolster"]),
        _hero(2, "古董商", "antiquarian", 6, skills=["protect_me", "festering_vapours", "fortifying_vapours", "invigorating_vapours"]),
        _hero(3, "修女", "vestal", 6, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
        _hero(4, "强盗", "highwayman", 6, skills=["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"]),
        _hero(5, "瘟疫", "plague_doctor", 6, skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"]),
        _hero(6, "通关十字军", "crusader", 6, dd_done=1, skills=["smite", "stunning_blow", "battle_heal", "inspiring_cry"]),
    ]
    snap_base = SaveSnapshot(
        game_mode="base", week=60, wallet=Wallet(gold=50000),
        buildings=[BuildingSnapshot(id="stage_coach", unlocked=True), BuildingSnapshot(id="guild", unlocked=True)],
        roster=roster,
        trinket_storage=[
            StorageTrinket(id="dd_trinket", name_zh="火焰护符", count=3),
            StorageTrinket(id="focus_ring", name_zh="专注指环", count=2),
        ],
        quests=[dd2_q],
    )
    recs, _ = optimize_quests(snap_base, gd, "balanced", seed=303)
    assert len(recs) == 1
    party = recs[0].party
    guids = {m.hero_guid for m in party}
    # Never Again blocks guid=6 in non-Radiant mode
    assert 6 not in guids
    # Exactly 3 distinct heroes equip dd_trinket
    dd_wearers = [m.hero_guid for m in party if any(t.id == "dd_trinket" for t in m.recommended_trinkets)]
    assert len(dd_wearers) == 3 and len(set(dd_wearers)) == 3
    # Man-at-Arms is chosen AND equips true guard skill defender
    maa = next(m for m in party if m.hero_guid == 1)
    assert any(s.id == "defender" for s in maa.recommended_skills)
    assert all(c.passed for c in recs[0].boss_checks)

    # Antiquarian protect_me alone MUST FAIL DD2 guard check
    fake_guard_party = [
        PartyMemberPlan(position=4, hero_guid=2, name="古董商", hero_class="antiquarian", class_name_zh="古董商",
                        recommended_skills=[SkillPlanItem(id="protect_me", name_zh="保护我！")]),
    ]
    checks_fake = evaluate_boss_checks(dd2_q, fake_guard_party, gd)
    assert any("守护" in c.name and not c.passed for c in checks_fake)

    # Radiant mode permits dd_quests_completed > 0
    snap_rad = snap_base.model_copy(deep=True)
    snap_rad.game_mode = "radiant"
    snap_rad.roster = [roster[0], roster[2], roster[4], roster[5]]
    recs_rad, _ = optimize_quests(snap_rad, gd, "balanced", seed=303)
    assert len(recs_rad) == 1 and 6 in {m.hero_guid for m in recs_rad[0].party}


def test_3_zero_gold_blocks_unaffordable_locked_skills(real_gd: tuple[GameData, str]) -> None:
    gd, gd_path = real_gd
    # Guild unlocked, 0 gold; Vestal & PD only have suboptimal skills unlocked (divine_grace & blinding_gas locked!)
    snap = SaveSnapshot(
        game_mode="base", week=8, wallet=Wallet(gold=0),
        buildings=[
            BuildingSnapshot(id="stage_coach", unlocked=True),
            BuildingSnapshot(id="guild", unlocked=True),
        ],
        roster=[
            _hero(1, "十字军", "crusader", 1, skills=["smite", "stunning_blow", "zealous_accusation", "bulwark_of_faith"]),
            _hero(2, "强盗", "highwayman", 1, skills=["wicked_slice", "pistol_shot", "grape_shot_blast", "opened_vein"]),
            _hero(3, "瘟疫", "plague_doctor", 1, skills=["incision", "noxious_blast", "emboldening_vapours", "disorienting_blast"]),
            _hero(4, "修女", "vestal", 1, skills=["mace_bash", "gods_hand", "gods_illumination", "judgement"]),
        ],
        quests=[QuestSnapshot(index=1, id="q1", dungeon="crypts", difficulty=1, length=1)],
    )
    resp = run_calculation(CalcRequest(seed=404, gamedata_path=gd_path, snapshot=snap))
    assert len(resp.quest_recommendations) == 1
    for m in resp.quest_recommendations[0].party:
        for sk in m.recommended_skills:
            assert sk.already_unlocked is True and sk.unlock_cost == 0, f"Picked unaffordable locked skill {sk.id} at 0 gold!"
    assert not any(c.matcher.kind == "unlock_skill" for c in resp.checklist)
    assert resp.budget_summary.planned_spend == 0


def test_4_full_9_of_9_roster_orders_dismiss_before_recruit(real_gd: tuple[GameData, str]) -> None:
    gd, gd_path = real_gd
    # Verify real roster cap tiers: Standard max 28, Radiant max 30
    snap_max_std = SaveSnapshot(game_mode="base", buildings=[BuildingSnapshot(id="stage_coach", unlocked=True, upgrades={"rostersize": 5})])
    snap_max_rad = SaveSnapshot(game_mode="radiant", buildings=[BuildingSnapshot(id="stage_coach", unlocked=True, upgrades={"rostersize": 5})])
    assert roster_capacity(snap_max_std) == 28
    assert roster_capacity(snap_max_rad) == 30

    # 9/9 full roster: 2 healthy Lv1, 2 stressed dismissible Lv1, 5 healthy Lv3; plus 2 healthy coach recruits
    roster = [
        _hero(1, "健康十字军", "crusader", 1, stress=5, skills=["smite", "stunning_blow", "zealous_accusation", "inspiring_cry"]),
        _hero(2, "健康瘟疫", "plague_doctor", 1, stress=5, skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"]),
        _hero(3, "高压换血修女1", "vestal", 1, stress=94, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"],
              quirks=[HeroQuirk(id="ruins_phobe", name_zh="遗迹恐惧", is_positive=False)]),
        _hero(4, "高压换血强盗2", "highwayman", 1, stress=92, skills=["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"],
              quirks=[HeroQuirk(id="ruins_phobe", name_zh="遗迹恐惧", is_positive=False)]),
        *[_hero(10 + i, f"满级老兵{i}", "man_at_arms", 3, stress=0, skills=["crush", "rampart", "defender", "bolster"]) for i in range(5)],
    ]
    coach = [
        _hero(101, "马车强盗", "highwayman", 0, stress=0, skills=["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"],
              quirks=[HeroQuirk(id="natural_swing", name_zh="天生摇摆", is_positive=True)]),
        _hero(102, "马车修女", "vestal", 0, stress=0, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
    ]
    snap = SaveSnapshot(
        game_mode="base", week=6, wallet=Wallet(gold=12000),
        buildings=[BuildingSnapshot(id="stage_coach", unlocked=True, upgrades={"rostersize": 0})],
        roster=roster, stage_coach_recruits=coach,
        quests=[QuestSnapshot(index=1, id="q1", dungeon="crypts", difficulty=1, length=1)],
    )
    resp = run_calculation(CalcRequest(seed=505, gamedata_path=gd_path, snapshot=snap))
    assert len(resp.quest_recommendations) == 1

    dismiss_items = [c for c in resp.checklist if c.matcher.kind == "dismiss_hero"]
    recruit_items = [c for c in resp.checklist if c.matcher.kind == "recruit_hero"]
    # free_slots = 0 -> recruit_count MUST <= dismiss_count, and ALL dismiss precede ALL recruit!
    assert len(recruit_items) <= len(dismiss_items)
    assert len(recruit_items) >= 1 and len(dismiss_items) >= 1
    assert max(c.priority for c in dismiss_items) < min(c.priority for c in recruit_items)
    # Dismissed heroes MUST NOT be deployed in the embarked party
    party_guids = {m.hero_guid for m in resp.quest_recommendations[0].party}
    dismissed_guids = {c.matcher.guid for c in dismiss_items}
    assert party_guids.isdisjoint(dismissed_guids)


def test_5_single_backliner_never_forced_to_rank1_or_4man_provisions(real_gd: tuple[GameData, str]) -> None:
    gd, gd_path = real_gd
    snap = SaveSnapshot(
        game_mode="base", week=5, wallet=Wallet(gold=10000),
        buildings=[BuildingSnapshot(id="stage_coach", unlocked=True)],
        roster=[
            _hero(7, "孤胆瘟疫", "plague_doctor", 1, stress=10,
                  skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"]),
        ],
        stage_coach_recruits=[],
        quests=[QuestSnapshot(index=1, id="q_ruins", dungeon="crypts", difficulty=1, length=2)],
    )
    resp = run_calculation(CalcRequest(seed=606, gamedata_path=gd_path, snapshot=snap))
    assert resp.quest_recommendations == []
    assert resp.budget_summary.breakdown.provisions == 0
    assert any("不足 4 人" in w.message and w.code == "NO_VALID_PARTY" for w in resp.warnings)


def test_6_dd3_provisions_within_16_slots_zero_shovels_and_food_rules(real_gd: tuple[GameData, str]) -> None:
    gd, _ = real_gd
    dd3_q = QuestSnapshot(index=1, id="plot_darkest_dungeon_3", dungeon="darkestdungeon", quest_type="plot_quest", difficulty=6, length=4)
    party_hungry = [
        _hero(1, "十字军", "crusader", 6, stress=65, quirks=[HeroQuirk(id="stress_eater", is_positive=False)]),
        _hero(2, "训犬", "houndmaster", 6, stress=20, quirks=[HeroQuirk(id="tapeworm", is_disease=True)]),
        _hero(3, "瘟疫", "plague_doctor", 6, stress=10),
        _hero(4, "修女", "vestal", 6, stress=10),
    ]
    caps = [list(get_hero_skill_capabilities(h, gd).values())[:4] for h in party_hungry]
    prov = build_provisions(dd3_q, party_hungry, caps, gd)

    free_totals: dict[str, int] = {}
    for f in prov.free_from_heroes:
        free_totals[f.item_id] = free_totals.get(f.item_id, 0) + f.qty

    for plan in (prov.steady_plan, prov.budget_plan):
        buy_map = {i.item_id: i.qty for i in plan.items}
        assert buy_map.get("shovel", 0) == 0, "Darkest Dungeon MUST have 0 shovels!"
        slots = count_backpack_slots(buy_map, free_totals, dd3_q, gd)
        assert slots <= 16, f"DD3 backpack overflow: {slots}/16 slots!"

    # Verify stress_eater (+100% at stress>=50) vs stress_faster (-100% at stress>=50) & fasting_seal & headcount scaling
    med_q = QuestSnapshot(index=2, id="q_med", dungeon="weald", difficulty=1, length=2)
    h_base = [_hero(i, f"兵{i}", "highwayman", 1, stress=60) for i in range(1, 5)]
    h_eater = [_hero(1, "压力暴食", "highwayman", 1, stress=60, quirks=[HeroQuirk(id="stress_eater")]), *h_base[1:]]
    h_faster = [_hero(1, "压力绝食", "highwayman", 1, stress=60, quirks=[HeroQuirk(id="stress_faster")]), *h_base[1:]]
    h_seal = [_hero(1, "绝食印记", "highwayman", 1, stress=0, trinkets=["fasting_seal"]), *h_base[1:]]
    f_base = next(i.qty for i in build_provisions(med_q, h_base, [[]]*4, gd).steady_plan.items if i.item_id == "provision")
    f_eater = next(i.qty for i in build_provisions(med_q, h_eater, [[]]*4, gd).steady_plan.items if i.item_id == "provision")
    f_faster = next(i.qty for i in build_provisions(med_q, h_faster, [[]]*4, gd).steady_plan.items if i.item_id == "provision")
    f_seal = next(i.qty for i in build_provisions(med_q, h_seal, [[]]*4, gd).steady_plan.items if i.item_id == "provision")
    f_two = next(i.qty for i in build_provisions(med_q, h_base[:2], [[]]*2, gd).steady_plan.items if i.item_id == "provision")
    assert f_eater > f_base > f_faster
    assert f_seal < f_base
    assert f_two < f_base


def test_7_combat_math_zero_dmg_blinding_gas_wyrd_hp_and_skill_levels(real_gd: tuple[GameData, str]) -> None:
    gd, _ = real_gd
    # 1. blinding_gas (-100% dmg, is_crit_valid=False) with +50% buff_dmg -> STRICTLY 0 dmg, 0 crit!
    pd = _hero(1, "瘟疫", "plague_doctor", 1, skills=["blinding_gas"])
    bg = get_hero_skill_capabilities(pd, gd)["blinding_gas"]
    assert bg.dmg_mod == pytest.approx(-1.0) and bg.is_crit_valid is False
    dist_bg = attack_damage_distribution(
        4, 7, bg.dmg_mod, prot=0.0, hit_prob=1.0, crit_prob=0.50,
        is_crit_valid=bg.is_crit_valid, buff_dmg_mod=0.50,
    )
    assert dist_bg.mean == 0.0 and dist_bg.max_dmg == 0 and dist_bg.crit_dmg == 0

    # 2. Multiplicative formula + PROT 80% hard cap + independent damage_received_percent
    mult_dist = attack_damage_distribution(10, 10, dmg_mod=-0.50, prot=0.0, hit_prob=1.0, crit_prob=0.0, buff_dmg_mod=0.40)
    assert mult_dist.mean == pytest.approx(7.0)  # 10 * 0.5 * 1.4 = 7 (not additive 10 * 0.9 = 9)
    prot95 = attack_damage_distribution(10, 10, dmg_mod=0.0, prot=0.95, hit_prob=1.0, crit_prob=0.0)
    prot80 = attack_damage_distribution(10, 10, dmg_mod=0.0, prot=0.80, hit_prob=1.0, crit_prob=0.0)
    assert prot95.mean == prot80.mean == pytest.approx(2.0)

    # 3. Occultist wyrd_reconstruction does NOT register offensive bleed_dot in Ruins
    occ = _hero(2, "神秘", "occultist", 1, skills=["wyrd_reconstruction"])
    wyrd = get_hero_skill_capabilities(occ, gd)["wyrd_reconstruction"]
    assert wyrd.is_friendly is True and wyrd.bleed_dot == 0 and wyrd.heal_max >= 10

    # 4. Self-heal & self-stress-heal vs party stress-heal accurately separated
    leper = _hero(3, "麻风", "leper", 1)
    sol = get_hero_skill_capabilities(leper, gd)["solemnity"]
    assert sol.self_heal > 0 and sol.self_stress_heal > 0 and sol.stress_heal == 0.0
    jester = _hero(4, "小丑", "jester", 1)
    tune = get_hero_skill_capabilities(jester, gd)["inspiring_tune"]
    assert tune.stress_heal >= 8.0 and tune.self_stress_heal == 0.0

    # 5. max_hp no double multiplication & real combat_skill_levels (not weapon_rank)
    cru = HeroSnapshot(
        guid=5, name="十字军", hero_class="crusader", resolve_level=4,
        hp=36.3, base_max_hp=33.0, max_hp=36.3, weapon_rank=4, armour_rank=0,
        unlocked_combat_skills=["smite"], combat_skill_levels={"smite": 0},
        quirks=[HeroQuirk(id="tough", name_zh="坚韧", is_positive=True)],
    )
    cru_skills = get_hero_skill_capabilities(cru, gd)
    assert cru_skills["smite"].atk == pytest.approx(0.85)  # Lv0 smite, NOT Lv4 (1.05)!
    threat = resolve_dungeon_threat(gd, "crypts", 1)
    metrics, _ = build_hero_combat_metrics(cru, 1, [cru_skills["smite"]], [], threat, gd)
    assert metrics.max_hp == pytest.approx(36.3, abs=0.05)  # NOT 39.93!

    # 6. Shrieker / Flesh / Drowned Crew detection
    assert detect_boss_profile(QuestSnapshot(index=1, id="plot_crow_trinket", dungeon="weald")).key == "shrieker"
    assert detect_boss_profile(QuestSnapshot(index=2, id="plot_kill_formless_flesh_1", dungeon="warrens")).key == "flesh"
    assert detect_boss_profile(QuestSnapshot(index=3, id="plot_kill_drowned_crew_1", dungeon="cove")).key == "crew"

    # 7. blight_charm negative in blight-free Ruins
    bc_ruins, _ = score_trinket("blight_charm", gd, hero_class="highwayman", dungeon="crypts")
    assert bc_ruins < 0.0


def test_8_week3_real_gamedata_e2e_budget_determinism_timestamp_and_modes(real_gd: tuple[GameData, str]) -> None:
    gd, gd_path = real_gd
    # Verify mode-specific activity cost multipliers from real mode_overrides
    assert gd.activity_cost_multiplier(3, "base") == pytest.approx(1.4)
    assert gd.activity_cost_multiplier(3, "radiant") == pytest.approx(1.375)
    assert gd.activity_cost_multiplier(3, "new_game_plus") == pytest.approx(1.5)
    assert gd.activity_cost_multiplier(5, "bloodmoon") == pytest.approx(2.0)

    snap = SaveSnapshot(
        estate_name="极暗实盘回归", game_mode="base", week=3, total_quests_finished=2,
        wallet=Wallet(gold=11065, bust=10, portrait=10, deed=10, crest=24),
        dungeon_levels={"crypts": 1, "weald": 0, "warrens": 0, "cove": 0},
        buildings=[
            BuildingSnapshot(id="stage_coach", name_zh="驿站马车", unlocked=True, upgrades={"numrecruits": 0, "rostersize": 0}),
            BuildingSnapshot(id="abbey", name_zh="教堂", unlocked=True),
            BuildingSnapshot(id="tavern", name_zh="酒馆", unlocked=True),
            BuildingSnapshot(id="guild", name_zh="公会", unlocked=False),
            BuildingSnapshot(id="blacksmith", name_zh="铁匠铺", unlocked=False),
            BuildingSnapshot(id="sanitarium", name_zh="疗养院", unlocked=False),
        ],
        roster=[
            _hero(1, "Reynauld", "crusader", 1, stress=88,
                  skills=["smite", "stunning_blow", "zealous_accusation", "bulwark_of_faith"],
                  quirks=[
                      HeroQuirk(id="warrior_of_light", name_zh="光明战士", is_positive=True),
                      HeroQuirk(id="kleptomaniac", name_zh="盗窃癖", is_positive=False),
                  ]),
            _hero(2, "Dismas", "highwayman", 1, stress=42,
                  skills=["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"]),
            _hero(7, "瘟疫医生", "plague_doctor", 1, stress=84,
                  skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"]),
            _hero(8, "莫尼特", "vestal", 1, stress=94,
                  skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"],
                  quirks=[HeroQuirk(id="ruins_phobe", name_zh="遗迹恐惧", is_positive=False)]),
        ],
        stage_coach_recruits=[
            _hero(13, "帕米拉", "highwayman", 0, stress=0,
                  skills=["wicked_slice", "pistol_shot", "point_blank_shot", "opened_vein"],
                  quirks=[HeroQuirk(id="natural_swing", name_zh="天生摇摆", is_positive=True)]),
            _hero(14, "圣洁修女", "vestal", 0, stress=0,
                  skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
        ],
        trinket_storage=[
            StorageTrinket(id="blight_charm", name_zh="枯萎护符", count=1),
            StorageTrinket(id="speed_stone", name_zh="速度石", count=1),
        ],
        quests=[
            QuestSnapshot(index=1, id="q_med", dungeon="crypts", difficulty=1, length=2,
                          rewards=QuestRewards(gold=4500, heirlooms={"bust": 2})),
            QuestSnapshot(index=2, id="q_short", dungeon="crypts", difficulty=1, length=1,
                          rewards=QuestRewards(gold=3000, heirlooms={"deed": 3}, trinkets=["speed_stone"])),
        ],
    )
    req = CalcRequest(seed=123456789, risk_mode="balanced", gamedata_path=gd_path, snapshot=snap)
    r1 = run_calculation(req)
    r2 = run_calculation(req)

    # Zero-jitter determinism across runs & real local ISO timestamp (NOT extracted_at)
    assert r1.model_dump(exclude={"generated_at"}) == r2.model_dump(exclude={"generated_at"})
    assert r1.generated_at != gd.extracted_at
    assert abs((datetime.now().astimezone() - datetime.fromisoformat(r1.generated_at)).total_seconds()) < 120.0

    # Budget never exceeds starting gold
    assert 0 <= r1.budget_summary.planned_spend <= snap.wallet.gold
    assert r1.budget_summary.remaining_gold == snap.wallet.gold - r1.budget_summary.planned_spend

    # God-quirk keeper Reynauld protected even when Sanitarium is locked; Monette gets dismiss_watch
    mgmt = {m.guid: m for m in r1.hamlet_advice.hero_management}
    assert mgmt[1].action != "rest_or_dismiss_watch"
    assert mgmt[8].action == "rest_or_dismiss_watch"

    # blight_charm NEVER equipped in blight-free Ruins!
    top_trinkets = [t.id for m in r1.quest_recommendations[0].party for t in m.recommended_trinkets]
    assert "blight_charm" not in top_trinkets

    # When Sanitarium IS unlocked, Lv3 keeper (ineligible for Lv1 quest) with kleptomaniac gets sanitarium_treatment
    snap_san = snap.model_copy(deep=True)
    snap_san.roster[0].stress = 20.0
    snap_san.roster[0].resolve_level = 3
    for b in snap_san.buildings:
        if b.id == "sanitarium":
            b.unlocked = True
    r_san = run_calculation(CalcRequest(seed=123456789, risk_mode="balanced", gamedata_path=gd_path, snapshot=snap_san))
    assert any(c.matcher.kind == "sanitarium_treatment" and c.matcher.guid == 1 for c in r_san.checklist)
    assert r_san.budget_summary.breakdown.sanitarium_stress > 0

    # Pre-ranking boss checks: unequipped DD2 (0 dd_trinkets, 0 guard) MUST be demoted below safe Ruins quest
    snap_rank = SaveSnapshot(
        game_mode="base", week=40, wallet=Wallet(gold=20000),
        buildings=[BuildingSnapshot(id="stage_coach", unlocked=True), BuildingSnapshot(id="guild", unlocked=True)],
        roster=[
            _hero(1, "十字军", "crusader", 2, skills=["smite", "stunning_blow", "zealous_accusation", "inspiring_cry"]),
            _hero(2, "强盗", "highwayman", 2, skills=["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"]),
            _hero(3, "瘟疫", "plague_doctor", 2, skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"]),
            _hero(4, "修女", "vestal", 2, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
        ],
        quests=[
            QuestSnapshot(index=1, id="plot_darkest_dungeon_2", dungeon="darkestdungeon", quest_type="plot_quest",
                          difficulty=6, length=3, rewards=QuestRewards(gold=15000, trinkets=["focus_ring"])),
            QuestSnapshot(index=2, id="q_safe_ruins", dungeon="crypts", quest_type="cleanse",
                          difficulty=1, length=1, rewards=QuestRewards(gold=3000, heirlooms={"deed": 3})),
        ],
    )
    r_rank, _ = optimize_quests(snap_rank, gd, "balanced", seed=808)
    assert len(r_rank) == 2
    assert r_rank[0].quest_id == "q_safe_ruins"
    assert r_rank[1].quest_id == "plot_darkest_dungeon_2" and r_rank[1].risk_level == "high"
    assert any(not c.passed for c in r_rank[1].boss_checks)


def test_9_backpack_cap_never_wipes_bought_supplies_for_zero_slot_gain(real_gd: tuple[GameData, str]) -> None:
    gd, _ = real_gd
    freebie_party = [
        _hero(1, "十字军", "crusader", 5, skills=["smite", "stunning_blow", "zealous_accusation", "inspiring_cry"]),
        _hero(2, "瘟疫", "plague_doctor", 5, skills=["blinding_gas", "plague_grenade", "noxious_blast", "incision"]),
        _hero(3, "盗墓", "grave_robber", 5, skills=["thrown_dagger", "pick", "lunge", "flashing_daggers"]),
        _hero(4, "驯犬", "houndmaster", 5, skills=["hounds_rush", "hounds_harry", "whistle", "guard_dog"]),
    ]
    caps = [[get_hero_skill_capabilities(h, gd)[sid] for sid in h.unlocked_combat_skills] for h in freebie_party]

    # Case 1: Siren long quest (Cove length=3) with freebie-heavy party
    siren_q = QuestSnapshot(index=1, id="kill_siren_3", dungeon="cove", quest_type="kill_boss", difficulty=5, length=3)
    prov_siren = build_provisions(siren_q, freebie_party, caps, gd)
    free_totals: dict[str, int] = {}
    for f in prov_siren.free_from_heroes:
        free_totals[f.item_id] = free_totals.get(f.item_id, 0) + f.qty
    steady_map = {i.item_id: i.qty for i in prov_siren.steady_plan.items}
    assert count_backpack_slots(steady_map, free_totals, siren_q, gd) <= 16
    total_hw = steady_map.get("holy_water", 0) + free_totals.get("holy_water", 0)
    assert total_hw >= 3, f"Siren holy_water wiped to {total_hw} (< 3) despite free Crusader slot!"
    assert steady_map.get("antivenom", 0) >= 1, "Antivenom bought qty wiped with 0 slot gain!"

    # Case 2: Weald long activate quest (3 fixed quest item slots + 2 firewood = 5 fixed slots)
    weald_act = QuestSnapshot(
        index=2, id="activate_weald_3", dungeon="weald", quest_type="activate",
        difficulty=5, length=3, goal_ids=["activate_three_curios"],
    )
    prov_weald = build_provisions(weald_act, freebie_party, caps, gd)
    weald_map = {i.item_id: i.qty for i in prov_weald.steady_plan.items}
    assert count_backpack_slots(weald_map, free_totals, weald_act, gd) <= 16
    assert weald_map.get("holy_water", 0) >= 1, "Weald holy_water wiped with 0 slot gain!"
    assert weald_map.get("bandage", 0) >= 1, "Weald bandage mistakenly trimmed!"


def test_10_swine_tight_gold_feasibility_and_rank1_ban_escape_blocked(real_gd: tuple[GameData, str]) -> None:
    gd, _ = real_gd
    swine_q = QuestSnapshot(index=1, id="plot_kill_swine_prince_1", dungeon="warrens", quest_type="kill_boss", difficulty=1, length=1)

    # Tight-gold monotonicity: gold=0, 2200, 3500, 10000 MUST ALL yield a legal 4-hero party!
    base_roster = [
        _hero(1, "十字军", "crusader", 2, skills=["smite", "stunning_blow", "zealous_accusation", "inspiring_cry"]),
        _hero(2, "强盗", "highwayman", 2, skills=["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"]),
        _hero(3, "瘟疫", "plague_doctor", 2, skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"]),
        _hero(4, "修女", "vestal", 2, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
    ]
    for gold in (0, 2200, 3500, 10000):
        snap = SaveSnapshot(
            game_mode="base", week=10, wallet=Wallet(gold=gold),
            buildings=[BuildingSnapshot(id="stage_coach", unlocked=True), BuildingSnapshot(id="guild", unlocked=True)],
            roster=base_roster, quests=[swine_q],
        )
        recs, _ = optimize_quests(snap, gd, "balanced", seed=101)
        assert len(recs) == 1, f"Swine Prince turned INFEASIBLE at gold={gold}!"
        if gold >= 10000:
            assert all(c.passed for c in recs[0].boss_checks)

    # Rank-1 escape loophole blocked: Guild LOCKED, riposte HWM (duelist_advance launch 2/3/4)
    # must NOT be placed in Rank 1 to dodge -1200 penalty when a stressed safe Leper is available!
    snap_escape = SaveSnapshot(
        game_mode="base", week=10, wallet=Wallet(gold=20000),
        buildings=[BuildingSnapshot(id="stage_coach", unlocked=True), BuildingSnapshot(id="guild", unlocked=False)],
        roster=[
            _hero(1, "十字军", "crusader", 2, skills=["smite", "stunning_blow", "battle_heal", "inspiring_cry"]),
            _hero(2, "反击强盗", "highwayman", 2, skills=["wicked_slice", "point_blank_shot", "duelist_advance", "opened_vein"]),
            _hero(3, "高压麻风", "leper", 2, stress=70.0, skills=["chop", "hew", "solemnity", "withstand"]),
            _hero(4, "修女", "vestal", 2, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
            _hero(5, "弩手", "arbalest", 2, skills=["sniper_shot", "sniper_mark", "battlefield_bandage", "flare"]),
        ],
        quests=[swine_q],
    )
    recs_esc, _ = optimize_quests(snap_escape, gd, "balanced", seed=202)
    assert len(recs_esc) == 1
    assert 2 not in {m.hero_guid for m in recs_esc[0].party}, "Riposte HWM escaped -1200 via Rank 1!"
    assert all(c.passed for c in recs_esc[0].boss_checks)


def test_11_skill_unlock_budget_aligned_with_hamlet_budget(real_gd: tuple[GameData, str]) -> None:
    gd, gd_path = real_gd
    weald_med = QuestSnapshot(index=1, id="q_weald_med", dungeon="weald", difficulty=1, length=2)
    roster = [
        _hero(1, "十字军", "crusader", 1, skills=["smite", "stunning_blow", "zealous_accusation", "bulwark_of_faith"]),
        _hero(2, "强盗", "highwayman", 1, skills=["wicked_slice", "pistol_shot", "grape_shot_blast", "opened_vein"]),
        _hero(3, "瘟疫", "plague_doctor", 1, skills=["incision", "noxious_blast", "emboldening_vapours", "disorienting_blast"]),
        _hero(4, "修女", "vestal", 1, skills=["mace_bash", "gods_hand", "gods_illumination", "judgement"]),
    ]
    for gold in (0, 3200, 4000, 4600, 7000):
        snap = SaveSnapshot(
            game_mode="base", week=8, wallet=Wallet(gold=gold),
            buildings=[BuildingSnapshot(id="stage_coach", unlocked=True), BuildingSnapshot(id="guild", unlocked=True)],
            roster=roster, quests=[weald_med],
        )
        resp = run_calculation(CalcRequest(seed=707, gamedata_path=gd_path, snapshot=snap), gamedata=gd)
        assert len(resp.quest_recommendations) == 1
        assert 0 <= resp.budget_summary.planned_spend <= gold
        locked_in_party = {
            (m.hero_guid, sk.id)
            for m in resp.quest_recommendations[0].party
            for sk in m.recommended_skills
            if not sk.already_unlocked
        }
        unlocked_in_checklist = {
            (c.matcher.guid, c.matcher.skill_id)
            for c in resp.checklist
            if c.matcher.kind == "unlock_skill"
        }
        assert locked_in_party == unlocked_in_checklist, (
            f"Skill unlock mismatch at gold={gold}: party={locked_in_party}, checklist={unlocked_in_checklist}"
        )
        assert not any("金币预算不足：无法为" in w.message for w in resp.warnings)


def test_12_trinket_pool_includes_living_veterans_and_affliction_handling(real_gd: tuple[GameData, str]) -> None:
    gd, gd_path = real_gd
    # 1) DD1 veterans (excluded from DD2 by Never Again) wearing all 3 dd_trinkets must still be pooled!
    dd2_q = QuestSnapshot(index=1, id="plot_darkest_dungeon_2", dungeon="darkestdungeon", quest_type="plot_quest", difficulty=6, length=3)
    snap_dd2 = SaveSnapshot(
        game_mode="base", week=60, wallet=Wallet(gold=50000),
        buildings=[BuildingSnapshot(id="stage_coach", unlocked=True), BuildingSnapshot(id="guild", unlocked=True)],
        roster=[
            _hero(1, "老兵", "man_at_arms", 6, skills=["crush", "rampart", "defender", "bolster"]),
            _hero(2, "修女", "vestal", 6, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
            _hero(3, "强盗", "highwayman", 6, skills=["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"]),
            _hero(4, "瘟疫", "plague_doctor", 6, skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"]),
            _hero(11, "DD1老将甲", "crusader", 6, dd_done=1, trinkets=["dd_trinket"]),
            _hero(12, "DD1老将乙", "hellion", 6, dd_done=1, trinkets=["dd_trinket"]),
            _hero(13, "DD1老将丙", "houndmaster", 6, dd_done=1, trinkets=["dd_trinket"]),
        ],
        trinket_storage=[],
        quests=[dd2_q],
    )
    resp_dd2 = run_calculation(CalcRequest(seed=909, gamedata_path=gd_path, snapshot=snap_dd2), gamedata=gd)
    assert len(resp_dd2.quest_recommendations) == 1
    assert all(c.passed for c in resp_dd2.quest_recommendations[0].boss_checks)
    dd_equip_items = [c for c in resp_dd2.checklist if c.matcher.kind == "equip_trinket" and c.matcher.trinket_id == "dd_trinket"]
    assert len(dd_equip_items) == 3
    assert all("一键卸下" in c.reason for c in dd_equip_items)

    # 2) Afflicted PD (stress=94, abusive) vs unafflicted Reynauld (stress=84): CP-SAT prefers Reynauld!
    ruins_q = QuestSnapshot(index=1, id="q_ruins_w3", dungeon="crypts", difficulty=1, length=1)
    pd_aff = _hero(7, "昆切尔布斯", "plague_doctor", 1, stress=94.0,
                   skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"])
    pd_aff.affliction_type_id = "abusive"
    snap_aff = SaveSnapshot(
        game_mode="base", week=3, wallet=Wallet(gold=11000),
        buildings=[
            BuildingSnapshot(id="stage_coach", unlocked=True),
            BuildingSnapshot(id="abbey", unlocked=True),
        ],
        roster=[
            _hero(1, "Reynauld", "crusader", 1, stress=84.0,
                  skills=["smite", "stunning_blow", "zealous_accusation", "bulwark_of_faith"]),
            _hero(2, "Dismas", "highwayman", 1, stress=42.0,
                  skills=["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"]),
            pd_aff,
            _hero(8, "修女", "vestal", 1, stress=20.0,
                  skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
            _hero(9, "强盗乙", "highwayman", 0, stress=0.0,
                  skills=["wicked_slice", "pistol_shot", "point_blank_shot", "opened_vein"]),
        ],
        quests=[ruins_q],
    )
    resp_aff = run_calculation(CalcRequest(seed=303, gamedata_path=gd_path, snapshot=snap_aff), gamedata=gd)
    top_guids = {m.hero_guid for m in resp_aff.quest_recommendations[0].party}
    assert 1 in top_guids and 7 not in top_guids, f"Afflicted PD #7 should lose to unafflicted Reynauld #1! got {top_guids}"
    mgmt_pd = next(m for m in resp_aff.hamlet_advice.hero_management if m.guid == 7)
    assert "暴虐" in mgmt_pd.reason and ("折磨" in mgmt_pd.reason)

    # 3) Forced afflicted deployment emits accurate '已折磨出征高危警示' (not '极易触发折磨')
    snap_forced = snap_aff.model_copy(deep=True)
    snap_forced.roster = [h for h in snap_forced.roster if h.guid != 9]
    resp_forced = run_calculation(CalcRequest(seed=303, gamedata_path=gd_path, snapshot=snap_forced), gamedata=gd)
    assert resp_forced.quest_recommendations[0].risk_level == "high"
    assert any(
        w.severity == "danger"
        and w.code == "HERO_AFFLICTED"
        and "已折磨出征高危警示" in w.message
        and "暴虐" in w.message
        and "教堂/酒馆休整 1 周" in w.message
        and "解除折磨" in w.message
        and "修道院" not in w.message
        and "清零压力" not in w.message
        for w in resp_forced.warnings
    )
