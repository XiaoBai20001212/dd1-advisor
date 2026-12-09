"""Stage 2.0 P0 regression tests against REAL data/gamedata.json for E1-E4, E5a & Provisions."""

from __future__ import annotations

from pathlib import Path

import pytest

from dd1_calc.engine import run_calculation
from dd1_calc.facility_rules import (
    FacilityAvailability,
    building_name_zh,
    heirloom_name_zh,
    legal_stress_relief_options,
    sanitarium_disease_cost,
    sanitarium_free_slots,
    sanitarium_quirk_cost,
    sanitarium_slot_capacities,
    town_affliction_cure_sessions,
)
from dd1_calc.gamedata import GameData, load_gamedata
from dd1_calc.hamlet import build_hamlet_and_budget
from dd1_calc.models import (
    BuildingSnapshot,
    CalcRequest,
    HeroQuirk,
    HeroSnapshot,
    HistoryPoint,
    QuestRewards,
    QuestSnapshot,
    SaveSnapshot,
    Wallet,
)
from dd1_calc.provisions import build_provisions, count_backpack_slots
from dd1_calc.roster_rules import assess_hero_investment
from dd1_calc.skill_profiles import get_hero_skill_capabilities

REAL_GAMEDATA_PATH = Path(__file__).resolve().parents[2] / "data" / "gamedata.json"


@pytest.fixture(scope="module")
def real_gd() -> tuple[GameData, str]:
    assert REAL_GAMEDATA_PATH.is_file(), f"Missing real gamedata.json at {REAL_GAMEDATA_PATH}"
    gd, warns = load_gamedata(str(REAL_GAMEDATA_PATH))
    assert not warns, f"Unexpected load warnings: {warns}"
    return gd, str(REAL_GAMEDATA_PATH)


def _hero(
    guid: int,
    name: str,
    cls: str,
    level: int = 0,
    stress: float = 0.0,
    status: str = "available",
    building_name: str = "",
    activity_id: str = "",
    affliction: str | None = None,
    quirks: list[HeroQuirk] | None = None,
    skills: list[str] | None = None,
) -> HeroSnapshot:
    return HeroSnapshot(
        guid=guid,
        name=name,
        hero_class=cls,
        resolve_level=level,
        stress=stress,
        status=status,
        building_name=building_name,
        activity_id=activity_id,
        affliction_type_id=affliction,
        quirks=quirks or [],
        unlocked_combat_skills=skills or [],
        selected_combat_skills=skills or [],
    )


def _healthy_starter_squad() -> list[HeroSnapshot]:
    return [
        _hero(101, "首发十字军", "crusader", 1, 0.0, skills=["smite", "stunning_blow", "zealous_accusation", "inspiring_cry"]),
        _hero(102, "首发强盗", "highwayman", 1, 0.0, skills=["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"]),
        _hero(103, "首发瘟疫", "plague_doctor", 1, 0.0, skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"]),
        _hero(104, "首发修女", "vestal", 1, 0.0, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
    ]


def test_e1_no_ample_gold_inversion_and_55_stress_locked_klepto_fodder_caught(
    real_gd: tuple[GameData, str],
) -> None:
    gd, gd_path = real_gd

    # 1) Wallet = 3,500g: Lv0 white-slate (guid=1, stress=75) MUST NOT beat Lv2 keeper (guid=2, stress=85)!
    snap = SaveSnapshot(
        game_mode="base", week=6, wallet=Wallet(gold=3500),
        buildings=[
            BuildingSnapshot(id="stage_coach", unlocked=True),
            BuildingSnapshot(id="abbey", unlocked=True),
            BuildingSnapshot(id="tavern", unlocked=False),
        ],
        roster=[
            _hero(1, "白板零级新人", "highwayman", level=0, stress=75.0),
            _hero(2, "二级主力十字军", "crusader", level=2, stress=85.0),
            # 55-stress Lv0 fodder with locked kleptomaniac (previously invisible!)
            _hero(
                3, "锁盗窃废人", "crusader", level=0, stress=55.0,
                quirks=[HeroQuirk(id="kleptomaniac", is_positive=False, is_locked=True)],
            ),
            # Control: normal Lv0 fresh recruit with 0 stress and 1 unlocked negative quirk must NOT be dismissed.
            _hero(
                4, "正常零压新人", "vestal", level=0, stress=0.0,
                quirks=[HeroQuirk(id="ruins_phobe", is_positive=False, is_locked=False)],
            ),
            *_healthy_starter_squad(),
        ],
        quests=[QuestSnapshot(index=1, id="q_short", dungeon="crypts", difficulty=1, length=1)],
    )
    resp = run_calculation(CalcRequest(seed=201, gamedata_path=gd_path, snapshot=snap), gamedata=gd)
    mgmt = {m.guid: m for m in resp.hamlet_advice.hero_management}

    # Keeper gets stress_relief and checklist slot; Lv0 75-stress fodder does NOT steal relief budget.
    assert mgmt[2].action == "stress_relief"
    assert mgmt[2].estimated_cost == 1000
    assert mgmt[1].action != "stress_relief"
    relief_guids = {c.matcher.guid for c in resp.checklist if c.matcher.kind == "stress_relief"}
    assert 2 in relief_guids and 1 not in relief_guids

    # 55-stress Lv0 fodder with locked kleptomaniac is explicitly caught as rest_or_dismiss_watch.
    assert 3 in mgmt and mgmt[3].action == "rest_or_dismiss_watch"
    assert assess_hero_investment(snap.roster[2], snap, gd).is_dismissible is True
    # Normal Lv0 0-stress recruit with 1 unlocked quirk is NOT falsely flagged dismissible.
    assert assess_hero_investment(snap.roster[3], snap, gd).is_dismissible is False

    # 2) Even when a non-keeper Lv1 afflicted hero has smaller guid and Abbey has only 1 open slot,
    # keeper (higher guid) MUST take the single slot first!
    snap_slot = SaveSnapshot(
        game_mode="base", week=6, wallet=Wallet(gold=3500),
        buildings=[BuildingSnapshot(id="stage_coach", unlocked=True), BuildingSnapshot(id="abbey", unlocked=True)],
        roster=[
            _hero(5, "一级非主力折磨", "highwayman", level=1, stress=85.0, affliction="abusive"),
            _hero(20, "二级主力高压力", "crusader", level=2, stress=85.0),
            # Occupy 2 of 3 Abbey branches so only 1 slot remains
            _hero(31, "占槽甲", "vestal", level=1, status="staffed", building_name="abbey", activity_id="prayer"),
            _hero(32, "占槽乙", "vestal", level=1, status="staffed", building_name="abbey", activity_id="flagellation"),
        ],
    )
    _, _, checklist_slot, _ = build_hamlet_and_budget(snap_slot, [], [], gd)
    slot_relief = [c.matcher.guid for c in checklist_slot if c.matcher.kind == "stress_relief"]
    assert slot_relief == [20], f"Expected keeper guid=20 to claim last slot, got {slot_relief}"


def test_e2_single_week_single_quirk_ticket_allows_3_quirk_keeper_at_3500g(
    real_gd: tuple[GameData, str],
) -> None:
    gd, gd_path = real_gd

    # Case A: Keeper with 1 locked (5000g) + 2 unlocked (1500g each) = 8000g total rehab, wallet=3500g.
    keeper_mixed = _hero(
        10, "三癖主力甲", "crusader", level=2, stress=20.0,
        quirks=[
            HeroQuirk(id="warrior_of_light", is_positive=True),
            HeroQuirk(id="kleptomaniac", is_positive=False, is_locked=True),
            HeroQuirk(id="ruins_phobe", is_positive=False, is_locked=False),
            HeroQuirk(id="slowdraw", is_positive=False, is_locked=False),
        ],
    )
    snap_a = SaveSnapshot(
        game_mode="base", week=8, wallet=Wallet(gold=3500),
        buildings=[
            BuildingSnapshot(id="stage_coach", unlocked=True),
            BuildingSnapshot(id="sanitarium", unlocked=True, upgrades={"cost": 0, "slots": 0}),
        ],
        roster=[keeper_mixed, *_healthy_starter_squad()],
        quests=[QuestSnapshot(index=1, id="q_ruins", dungeon="crypts", difficulty=1, length=1)],
    )
    assess_a = assess_hero_investment(keeper_mixed, snap_a, gd)
    assert assess_a.quirk_fix_cost == 8000
    assert assess_a.weekly_quirk_cost == 5000  # Top-priority single quirk price (not 8000)

    resp_a = run_calculation(CalcRequest(seed=202, gamedata_path=gd_path, snapshot=snap_a), gamedata=gd)
    san_items_a = [c for c in resp_a.checklist if c.matcher.kind == "sanitarium_treatment" and c.matcher.guid == 10]
    assert len(san_items_a) == 1, "3-quirk keeper must enter Sanitarium for 1 affordable quirk at 3,500g!"
    assert san_items_a[0].cost_gold == 1500
    assert resp_a.budget_summary.planned_spend <= 3500

    # Case B: Lv3 keeper with 3 unlocked bad quirks (2100g each = 6300g total), wallet=3500g (no quest spend).
    keeper_lv3 = _hero(
        11, "三级三癖主力", "highwayman", level=3, stress=15.0,
        quirks=[
            HeroQuirk(id="ruins_phobe", is_positive=False),
            HeroQuirk(id="slowdraw", is_positive=False),
            HeroQuirk(id="kleptomaniac", is_positive=False),
        ],
    )
    snap_b = SaveSnapshot(
        game_mode="base", week=10, wallet=Wallet(gold=3500),
        buildings=[BuildingSnapshot(id="sanitarium", unlocked=True)],
        roster=[keeper_lv3],
    )
    assess_b = assess_hero_investment(keeper_lv3, snap_b, gd)
    assert assess_b.quirk_fix_cost == 6300
    assert assess_b.weekly_quirk_cost == 2100
    advice_b, budget_b, checklist_b, _ = build_hamlet_and_budget(snap_b, [], [], gd)
    hm_b = next(m for m in advice_b.hero_management if m.guid == 11)
    assert hm_b.action == "sanitarium_treatment" and hm_b.estimated_cost == 2100
    san_b = [c for c in checklist_b if c.matcher.kind == "sanitarium_treatment" and c.matcher.guid == 11]
    assert len(san_b) == 1 and san_b[0].cost_gold == 2100
    assert budget_b.breakdown.sanitarium_stress == 2100


def test_e3_town_affliction_cured_in_one_week_without_2x_cost_and_official_zh(
    real_gd: tuple[GameData, str],
) -> None:
    gd, _ = real_gd
    assert town_affliction_cure_sessions(gd) == 1

    aff_keeper = _hero(1, "折磨主力", "plague_doctor", level=2, stress=95.0, affliction="abusive")
    aff_god_fearing = _hero(
        2, "敬神折磨十字军", "crusader", level=2, stress=92.0, affliction="fearful",
        quirks=[HeroQuirk(id="god_fearing", is_positive=False)],
    )
    snap = SaveSnapshot(
        game_mode="base", week=5, wallet=Wallet(gold=10000),
        buildings=[
            BuildingSnapshot(id="abbey", unlocked=True),
            BuildingSnapshot(id="tavern", unlocked=True),
        ],
        roster=[aff_keeper, aff_god_fearing],
    )
    a1 = assess_hero_investment(aff_keeper, snap, gd)
    assert a1.relief_cost == 1000
    assert a1.total_fix_cost == 1000  # Strictly 1x, NEVER 2x (2000)!

    a2 = assess_hero_investment(aff_god_fearing, snap, gd)
    assert a2.relief_option is not None
    assert (a2.relief_option.building_id, a2.relief_option.activity_id) == ("abbey", "prayer")
    assert a2.relief_cost == 1250
    assert a2.total_fix_cost == 1250  # Strictly 1x, NEVER 2x (2500)!

    advice, budget, checklist, _ = build_hamlet_and_budget(snap, [], [], gd)
    for hm in advice.hero_management:
        assert "修道院" not in hm.reason and "清零压力" not in hm.reason
        assert "教堂" in hm.reason and "1 周" in hm.reason
    cost_by_guid = {c.matcher.guid: c.cost_gold for c in checklist if c.matcher.kind == "stress_relief"}
    assert cost_by_guid == {1: 1000, 2: 1250}
    assert budget.breakdown.sanitarium_stress == 2250


def test_e4_sanitarium_dual_wings_3_beds_and_staffed_deduction(
    real_gd: tuple[GameData, str],
) -> None:
    gd, _ = real_gd

    # 1) Exact mapping for sanitarium.slots = 0..4 -> (treatment, disease_treatment)
    expected = [(1, 1), (1, 2), (2, 2), (2, 3), (3, 3)]
    for lv, exp in enumerate(expected):
        snap = SaveSnapshot(
            buildings=[BuildingSnapshot(id="sanitarium", unlocked=True, upgrades={"slots": lv})]
        )
        assert sanitarium_slot_capacities(snap, gd) == exp, f"slots={lv} mismatch"

    # 2) Staffed deduction with explicit activity_id vs conservative fallback when activity_id == ""
    snap_t_full = SaveSnapshot(
        wallet=Wallet(gold=20000),
        buildings=[BuildingSnapshot(id="sanitarium", unlocked=True, upgrades={"slots": 0})],
        roster=[
            _hero(1, "占怪癖科", "crusader", 2, status="staffed", building_name="sanitarium", activity_id="treatment"),
            _hero(2, "待洗恶癖主力", "highwayman", 2, quirks=[HeroQuirk(id="kleptomaniac", is_positive=False)]),
            _hero(3, "待治病主力", "vestal", 2, quirks=[HeroQuirk(id="tapeworm", is_disease=True)]),
        ],
    )
    assert sanitarium_free_slots(snap_t_full, gd) == (0, 1)
    _, _, cl_t_full, _ = build_hamlet_and_budget(snap_t_full, [], [], gd)
    san_guids = [c.matcher.guid for c in cl_t_full if c.matcher.kind == "sanitarium_treatment"]
    # Quirk wing full -> guid=2 blocked; Disease wing open -> guid=3 scheduled!
    assert san_guids == [3]

    snap_d_full = snap_t_full.model_copy(deep=True)
    snap_d_full.roster[0].activity_id = "disease_treatment"
    assert sanitarium_free_slots(snap_d_full, gd) == (1, 0)
    _, _, cl_d_full, _ = build_hamlet_and_budget(snap_d_full, [], [], gd)
    assert [c.matcher.guid for c in cl_d_full if c.matcher.kind == "sanitarium_treatment"] == [2]

    snap_unknown_act = snap_t_full.model_copy(deep=True)
    snap_unknown_act.roster[0].activity_id = ""
    assert sanitarium_free_slots(snap_unknown_act, gd) == (0, 0)
    _, _, cl_unk, _ = build_hamlet_and_budget(snap_unknown_act, [], [], gd)
    assert [c for c in cl_unk if c.matcher.kind == "sanitarium_treatment"] == []

    # 3) Abbey staffed deduction: all 3 branches full -> 0 new stress_relief scheduled;
    # god_fearing blocked when abbey.prayer is staffed even if other branches are free.
    snap_abbey_full = SaveSnapshot(
        wallet=Wallet(gold=20000),
        buildings=[BuildingSnapshot(id="abbey", unlocked=True)],
        roster=[
            _hero(1, "占回廊", "crusader", 2, status="staffed", building_name="abbey", activity_id="meditation"),
            _hero(2, "占布道", "vestal", 2, status="staffed", building_name="abbey", activity_id="prayer"),
            _hero(3, "占鞭笞", "highwayman", 2, status="staffed", building_name="abbey", activity_id="flagellation"),
            _hero(4, "高压待救主力", "plague_doctor", 2, stress=90.0),
        ],
    )
    _, _, cl_abbey, _ = build_hamlet_and_budget(snap_abbey_full, [], [], gd)
    assert [c for c in cl_abbey if c.matcher.kind == "stress_relief"] == []

    snap_gf_blocked = SaveSnapshot(
        wallet=Wallet(gold=20000),
        buildings=[BuildingSnapshot(id="abbey", unlocked=True), BuildingSnapshot(id="tavern", unlocked=True)],
        roster=[
            _hero(1, "占布道", "vestal", 2, status="staffed", building_name="abbey", activity_id="prayer"),
            _hero(2, "敬神高压主力", "crusader", 2, stress=90.0, quirks=[HeroQuirk(id="god_fearing")]),
        ],
    )
    _, _, cl_gf, _ = build_hamlet_and_budget(snap_gf_blocked, [], [], gd)
    assert [c for c in cl_gf if c.matcher.kind == "stress_relief"] == []


def test_e5a_exact_building_discounts_lv5_18x_multiplier_and_official_zh(
    real_gd: tuple[GameData, str],
) -> None:
    gd, _ = real_gd

    # 1) Full Sanitarium & Abbey/Tavern discount exact zero-error pricing across resolve levels & modes
    snap_max = SaveSnapshot(
        game_mode="base", week=25, wallet=Wallet(gold=50000),
        buildings=[
            BuildingSnapshot(id="sanitarium", unlocked=True, upgrades={"cost": 5, "disease_quirk_cost": 5, "slots": 4}),
            BuildingSnapshot(id="abbey", unlocked=True, upgrades={"meditation": 5, "prayer": 5, "flagellation": 5}),
            BuildingSnapshot(id="tavern", unlocked=True, upgrades={"bar": 5, "gambling": 5, "brothel": 5}),
        ],
    )
    # Level 5 multiplier in base mode MUST be 1.8 (NOT 2.0)!
    assert gd.activity_cost_multiplier(5, "base") == pytest.approx(1.8)
    assert sanitarium_quirk_cost(0, False, snap_max, gd) == 750
    assert sanitarium_quirk_cost(2, True, snap_max, gd) == 2500
    assert sanitarium_quirk_cost(3, False, snap_max, gd) == int(round(750 * 1.4))  # 1050
    assert sanitarium_quirk_cost(5, False, snap_max, gd) == int(round(750 * 1.8))  # 1350
    assert sanitarium_quirk_cost(5, True, snap_max, gd) == int(round(2500 * 1.8))  # 4500
    assert sanitarium_disease_cost(0, snap_max, gd) == 450
    assert sanitarium_disease_cost(5, snap_max, gd) == int(round(450 * 1.8))       # 810

    # Verify step-by-step disease_quirk_cost upgrade ladder (a=650, c=550, e=450)
    expected_dis = [750, 650, 650, 550, 550, 450]
    for lv, exp_cost in enumerate(expected_dis):
        s_dis = SaveSnapshot(buildings=[BuildingSnapshot(id="sanitarium", unlocked=True, upgrades={"disease_quirk_cost": lv})])
        assert sanitarium_disease_cost(0, s_dis, gd) == exp_cost

    # Abbey meditation max discount (700) & Tavern brothel max discount (official 1110!)
    lv0 = _hero(1, "零级", "highwayman", level=0)
    lv5 = _hero(2, "五级", "highwayman", level=5)
    assert legal_stress_relief_options(lv0, snap_max, gd)[0].cost == 700
    assert legal_stress_relief_options(lv5, snap_max, gd)[0].cost == int(round(700 * 1.8))  # 1260
    brothel_opt = next(o for o in legal_stress_relief_options(lv0, snap_max, gd) if o.activity_id == "brothel")
    assert brothel_opt.cost == 1110

    # Mode overrides for Lv5: Radiant 1.75x, Bloodmoon 2.0x
    snap_rad = snap_max.model_copy(update={"game_mode": "radiant"})
    snap_bm = snap_max.model_copy(update={"game_mode": "bloodmoon"})
    assert legal_stress_relief_options(lv5, snap_rad, gd)[0].cost == int(round(700 * 1.75))  # 1225
    assert legal_stress_relief_options(lv5, snap_bm, gd)[0].cost == int(round(700 * 2.0))    # 1400

    # 2) Official Simplified Chinese terminology check (no legacy mistranslations)
    assert heirloom_name_zh("bust", gd) == "雕像"
    assert heirloom_name_zh("portrait", gd) == "画像"
    assert heirloom_name_zh("deed", gd) == "地契"
    assert heirloom_name_zh("crest", gd) == "纹章"
    assert building_name_zh("abbey", gd) == "教堂"
    assert building_name_zh("nomad_wagon", gd) == "游牧民货车"

    snap_zh = SaveSnapshot(
        week=3, total_quests_finished=2, wallet=Wallet(gold=5000, bust=5, portrait=5, deed=5, crest=10),
        buildings=[
            BuildingSnapshot(id="stage_coach", unlocked=True),
            BuildingSnapshot(id="guild", unlocked=False),
            BuildingSnapshot(id="blacksmith", unlocked=False),
            BuildingSnapshot(id="sanitarium", unlocked=False),
        ],
    )
    hist = [HistoryPoint(week=2, gold=3000, heirlooms={"bust": 2, "portrait": 2, "deed": 2, "crest": 4}, avg_stress=10.0)]
    advice_zh, _, cl_zh, _ = build_hamlet_and_budget(snap_zh, hist, [], gd)
    combined_text = advice_zh.past_trend_summary + " ".join(w.title + w.detail for w in advice_zh.horizon_warnings) + " ".join(c.title + c.reason for c in cl_zh)
    for forbidden in ("半身像", "肖像", "徽章", "修道院"):
        assert forbidden not in combined_text, f"Legacy wording {forbidden!r} leaked into Hamlet output!"
    assert "雕像" in advice_zh.past_trend_summary and "画像" in advice_zh.past_trend_summary and "纹章" in advice_zh.past_trend_summary


def test_provisions_p0_dd4_feast_food_floor_and_cove_l3_activate_protects_herbs_and_key(
    real_gd: tuple[GameData, str],
) -> None:
    gd, _ = real_gd

    # 1) Darkest Dungeon length=4 (4 real firewoods): steady food >= 36, budget >= 32, slots <= 16, 0 shovels!
    dd4_q = QuestSnapshot(
        index=1, id="plot_darkest_dungeon_3", dungeon="darkestdungeon",
        quest_type="plot_quest", difficulty=6, length=4,
    )
    plain_party = [
        _hero(1, "老兵", "man_at_arms", 6, skills=["crush", "rampart", "defender", "bolster"]),
        _hero(2, "强盗", "highwayman", 6, skills=["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"]),
        _hero(3, "瘟疫", "plague_doctor", 6, skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"]),
        _hero(4, "修女", "vestal", 6, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
    ]
    dog_party = [
        plain_party[0],
        _hero(5, "训犬", "houndmaster", 6, skills=["hounds_rush", "hounds_harry", "whistle", "guard_dog"]),
        plain_party[2],
        plain_party[3],
    ]
    for party in (plain_party, dog_party):
        caps = [[get_hero_skill_capabilities(h, gd)[sid] for sid in h.unlocked_combat_skills] for h in party]
        prov = build_provisions(dd4_q, party, caps, gd)
        free_t: dict[str, int] = {}
        for f in prov.free_from_heroes:
            free_t[f.item_id] = free_t.get(f.item_id, 0) + f.qty
        steady_map = {i.item_id: i.qty for i in prov.steady_plan.items}
        budget_map = {i.item_id: i.qty for i in prov.budget_plan.items}
        assert steady_map.get("provision", 0) >= 36, f"DD4 steady food starved: {steady_map.get('provision', 0)}"
        assert budget_map.get("provision", 0) >= 32, f"DD4 budget food starved: {budget_map.get('provision', 0)}"
        assert steady_map.get("shovel", 0) == 0 and budget_map.get("shovel", 0) == 0
        assert count_backpack_slots(steady_map, free_t, dd4_q, gd) <= 16
        assert count_backpack_slots(budget_map, free_t, dd4_q, gd) <= 16

    # 2) Cove length=3 inventory_activate (2 firewood + 3 quest items = 5 fixed slots):
    # Must stay <= 16 slots AND keep medicinal_herbs >= 1 (coral free purge) & skeleton_key >= 1 (secret room)!
    cove_act = QuestSnapshot(
        index=2, id="generated_cove_act", dungeon="cove",
        quest_type="inventory_activate", difficulty=5, length=3,
        goal_ids=["activate_three_curios"],
    )
    freebie_heavy_party = [
        _hero(1, "十字军", "crusader", 5, skills=["smite", "stunning_blow", "zealous_accusation", "inspiring_cry"]),
        _hero(2, "瘟疫", "plague_doctor", 5, skills=["blinding_gas", "plague_grenade", "noxious_blast", "incision"]),
        _hero(3, "盗墓", "grave_robber", 5, skills=["thrown_dagger", "pick", "lunge", "flashing_daggers"]),
        _hero(4, "训犬", "houndmaster", 5, skills=["hounds_rush", "hounds_harry", "whistle", "guard_dog"]),
    ]
    for party in (plain_party, freebie_heavy_party):
        caps = [[get_hero_skill_capabilities(h, gd)[sid] for sid in h.unlocked_combat_skills] for h in party]
        prov = build_provisions(cove_act, party, caps, gd)
        free_t = {}
        for f in prov.free_from_heroes:
            free_t[f.item_id] = free_t.get(f.item_id, 0) + f.qty
        for label, plan in (("steady", prov.steady_plan), ("budget", prov.budget_plan)):
            bmap = {i.item_id: i.qty for i in plan.items}
            slots = count_backpack_slots(bmap, free_t, cove_act, gd)
            herbs_total = bmap.get("medicinal_herbs", 0) + free_t.get("medicinal_herbs", 0)
            keys_total = bmap.get("skeleton_key", 0) + free_t.get("skeleton_key", 0)
            assert slots <= 16, f"Cove L3 activate ({label}) overflow: {slots}/16"
            assert herbs_total >= 1, f"Cove L3 activate ({label}) wiped coral medicinal_herbs to 0!"
            assert keys_total >= 1, f"Cove L3 activate ({label}) wiped secret-room skeleton_key to 0!"


def test_r1_02_quirk_blocked_stress_relief_never_falls_back_to_illegal_building(
    real_gd: tuple[GameData, str],
) -> None:
    gd, _ = real_gd

    # 1) god_fearing (abbey.prayer only) with ONLY tavern unlocked -> [] legal unlocked, idle_rest_watch, zero checklist
    god_fearing_hero = _hero(
        1, "Reynauld", "crusader", level=2, stress=88.0,
        quirks=[HeroQuirk(id="god_fearing", is_positive=False)],
    )
    snap_tavern_only = SaveSnapshot(
        game_mode="base", week=4, wallet=Wallet(gold=10000),
        buildings=[
            BuildingSnapshot(id="abbey", unlocked=False),
            BuildingSnapshot(id="tavern", unlocked=True),
        ],
        roster=[god_fearing_hero],
    )
    assert legal_stress_relief_options(god_fearing_hero, snap_tavern_only, gd, unlocked_only=True) == []
    theo_opts = legal_stress_relief_options(god_fearing_hero, snap_tavern_only, gd, unlocked_only=False)
    assert [(o.building_id, o.activity_id, o.cost) for o in theo_opts] == [("abbey", "prayer", 1250)]
    assert FacilityAvailability(snap_tavern_only, gd).best_available_relief(god_fearing_hero) is None

    advice_t, budget_t, cl_t, _ = build_hamlet_and_budget(snap_tavern_only, [], [], gd)
    hm_r = next(m for m in advice_t.hero_management if m.guid == 1)
    assert hm_r.action == "idle_rest_watch" and hm_r.estimated_cost == 0
    assert "怪癖" in hm_r.reason and "教堂" in hm_r.reason
    assert [c for c in cl_t if c.matcher.kind == "stress_relief"] == []
    assert budget_t.breakdown.sanitarium_stress == 0

    # 2) Reverse: alcoholism (tavern.bar only) keeper & non-keeper with ONLY abbey unlocked
    alc_keeper = _hero(2, "酒鬼主力", "highwayman", level=2, stress=85.0, quirks=[HeroQuirk(id="alcoholism")])
    alc_non_keeper = _hero(3, "酒鬼一级", "vestal", level=1, stress=78.0, quirks=[HeroQuirk(id="gambler")])
    snap_abbey_only = SaveSnapshot(
        game_mode="base", week=4, wallet=Wallet(gold=10000),
        buildings=[
            BuildingSnapshot(id="abbey", unlocked=True),
            BuildingSnapshot(id="tavern", unlocked=False),
        ],
        roster=[alc_keeper, alc_non_keeper],
    )
    for h in (alc_keeper, alc_non_keeper):
        assert legal_stress_relief_options(h, snap_abbey_only, gd, unlocked_only=True) == []
        assert FacilityAvailability(snap_abbey_only, gd).best_available_relief(h) is None
    advice_a, _, cl_a, _ = build_hamlet_and_budget(snap_abbey_only, [], [], gd)
    for guid in (2, 3):
        hm = next(m for m in advice_a.hero_management if m.guid == guid)
        assert hm.action == "idle_rest_watch" and hm.estimated_cost == 0 and "酒馆" in hm.reason
    assert [c for c in cl_a if c.matcher.kind == "stress_relief"] == []

    # 3) Mutually exclusive quirks lock ALL 6 branches even when both Abbey & Tavern are unlocked
    locked_all = _hero(
        4, "全锁主力", "crusader", level=2, stress=90.0,
        quirks=[HeroQuirk(id="god_fearing"), HeroQuirk(id="witness")],
    )
    snap_both = SaveSnapshot(
        game_mode="base", week=6, wallet=Wallet(gold=10000),
        buildings=[
            BuildingSnapshot(id="abbey", unlocked=True),
            BuildingSnapshot(id="tavern", unlocked=True),
        ],
        roster=[locked_all],
    )
    assert legal_stress_relief_options(locked_all, snap_both, gd, unlocked_only=True) == []
    assert len(legal_stress_relief_options(locked_all, snap_both, gd, unlocked_only=False)) == 6
    assert FacilityAvailability(snap_both, gd).best_available_relief(locked_all) is None
    advice_all, _, cl_all, _ = build_hamlet_and_budget(snap_both, [], [], gd)
    hm_all = next(m for m in advice_all.hero_management if m.guid == 4)
    assert hm_all.action == "idle_rest_watch" and hm_all.estimated_cost == 0 and "疗养院" in hm_all.reason
    assert [c for c in cl_all if c.matcher.kind == "stress_relief"] == []

    # 4) Positive control: when matching building IS unlocked, legal branch IS scheduled normally
    snap_ok = SaveSnapshot(
        game_mode="base", week=6, wallet=Wallet(gold=10000),
        buildings=[
            BuildingSnapshot(id="abbey", unlocked=True),
            BuildingSnapshot(id="tavern", unlocked=True),
        ],
        roster=[god_fearing_hero, alc_keeper],
    )
    advice_ok, _, cl_ok, _ = build_hamlet_and_budget(snap_ok, [], [], gd)
    assert {m.guid: m.action for m in advice_ok.hero_management} == {1: "stress_relief", 2: "stress_relief"}
    cl_by_guid = {c.matcher.guid: c for c in cl_ok if c.matcher.kind == "stress_relief"}
    assert "教堂" in cl_by_guid[1].title and cl_by_guid[1].cost_gold == 1250
    assert "酒馆" in cl_by_guid[2].title and cl_by_guid[2].cost_gold == 1000


def test_r1_03_sanitarium_checklist_title_cost_and_reason_stay_consistent(
    real_gd: tuple[GameData, str],
) -> None:
    gd, gd_path = real_gd

    # Case A: Quirk wing full (staffed in treatment) -> schedules disease wing (tapeworm 750g)
    both_bad = _hero(
        10, "BothBad", "crusader", level=2, stress=10.0,
        quirks=[
            HeroQuirk(id="kleptomaniac", is_positive=False, is_locked=True),
            HeroQuirk(id="tapeworm", is_positive=False, is_disease=True),
        ],
    )
    snap_wing_full = SaveSnapshot(
        game_mode="base", week=8, wallet=Wallet(gold=10000),
        buildings=[BuildingSnapshot(id="sanitarium", unlocked=True, upgrades={"slots": 0})],
        roster=[
            _hero(1, "占怪癖床位", "vestal", level=2, status="staffed", building_name="sanitarium", activity_id="treatment"),
            both_bad,
        ],
    )
    _, _, cl_full, _ = build_hamlet_and_budget(snap_wing_full, [], [], gd)
    san_full = [c for c in cl_full if c.matcher.kind == "sanitarium_treatment" and c.matcher.guid == 10]
    assert len(san_full) == 1
    item_a = san_full[0]
    tapeworm_zh = gd.tr("str_quirk_name_tapeworm", "tapeworm")
    klepto_zh = gd.tr("str_quirk_name_kleptomaniac", "kleptomaniac")
    assert item_a.cost_gold == 750
    assert "治病科" in item_a.title and tapeworm_zh in item_a.title
    assert "治病科" in item_a.reason and tapeworm_zh in item_a.reason and "750 金" in item_a.reason
    assert klepto_zh in item_a.reason and "床位已满" in item_a.reason and "顺延" in item_a.reason
    assert "单周门票 5000" not in item_a.reason and "单周费用 5000" not in item_a.reason

    # Case B: Wallet=6000g shrunk below 5000g after reserving quest provisions -> falls back to unlocked quirk (1500g)
    keeper_tight = _hero(
        20, "TightBudget", "crusader", level=2, stress=40.0,
        quirks=[
            HeroQuirk(id="kleptomaniac", is_positive=False, is_locked=True),
            HeroQuirk(id="ruins_phobe", is_positive=False, is_locked=False),
        ],
    )
    lv2_starters = [h.model_copy(update={"resolve_level": 2}) for h in _healthy_starter_squad()]
    snap_tight = SaveSnapshot(
        game_mode="base", week=8, wallet=Wallet(gold=6000),
        buildings=[
            BuildingSnapshot(id="stage_coach", unlocked=True),
            BuildingSnapshot(id="sanitarium", unlocked=True, upgrades={"slots": 0}),
        ],
        roster=[keeper_tight, *lv2_starters],
        quests=[QuestSnapshot(index=1, id="q_ruins_short", dungeon="crypts", difficulty=1, length=1)],
    )
    resp_tight = run_calculation(CalcRequest(seed=203, gamedata_path=gd_path, snapshot=snap_tight), gamedata=gd)
    assert 20 not in {m.hero_guid for m in resp_tight.quest_recommendations[0].party}
    san_tight = [c for c in resp_tight.checklist if c.matcher.kind == "sanitarium_treatment" and c.matcher.guid == 20]
    assert len(san_tight) == 1
    item_b = san_tight[0]
    ruins_zh = gd.tr("str_quirk_name_ruins_phobe", "ruins_phobe")
    assert item_b.cost_gold == 1500
    assert "怪癖科" in item_b.title and ruins_zh in item_b.title
    assert "怪癖科" in item_b.reason and ruins_zh in item_b.reason and "1500 金" in item_b.reason
    assert klepto_zh in item_b.reason and "顺延" in item_b.reason
    assert "单周门票 5000" not in item_b.reason and "单周费用 5000" not in item_b.reason

    # Case C: Positive control — open wing & ample budget schedules primary locked quirk cleanly without deferral
    snap_normal = SaveSnapshot(
        game_mode="base", week=8, wallet=Wallet(gold=10000),
        buildings=[BuildingSnapshot(id="sanitarium", unlocked=True, upgrades={"slots": 0})],
        roster=[both_bad],
    )
    _, _, cl_norm, _ = build_hamlet_and_budget(snap_normal, [], [], gd)
    item_c = next(c for c in cl_norm if c.matcher.kind == "sanitarium_treatment" and c.matcher.guid == 10)
    assert item_c.cost_gold == 5000
    assert "怪癖科" in item_c.title and klepto_zh in item_c.title
    assert "怪癖科" in item_c.reason and klepto_zh in item_c.reason and "5000 金" in item_c.reason
    assert "顺延" not in item_c.reason


def test_r1_04_afflicted_starter_warning_uses_official_church_and_1_week_cure(
    real_gd: tuple[GameData, str],
) -> None:
    gd, gd_path = real_gd

    # Verify Python-side HeroSnapshot.is_afflicted ignores blank/"nothing" case-insensitively
    for non_aff in (None, "", "   ", "nothing", "Nothing", "  NOTHING  "):
        assert _hero(99, "无折磨", "crusader", affliction=non_aff).is_afflicted() is False
    assert _hero(98, "已折磨", "crusader", affliction="  abusive ").is_afflicted() is True

    squad = _healthy_starter_squad()
    squad[0] = squad[0].model_copy(update={"stress": 45.0, "affliction_type_id": "abusive"})
    snap = SaveSnapshot(
        game_mode="base", week=5, wallet=Wallet(gold=8000),
        buildings=[
            BuildingSnapshot(id="stage_coach", unlocked=True),
            BuildingSnapshot(id="abbey", unlocked=True),
            BuildingSnapshot(id="tavern", unlocked=True),
        ],
        roster=squad,
        quests=[QuestSnapshot(index=1, id="q_forced_aff", dungeon="crypts", difficulty=1, length=1)],
    )
    resp = run_calculation(CalcRequest(seed=204, gamedata_path=gd_path, snapshot=snap), gamedata=gd)
    aff_warns = [w for w in resp.warnings if "已折磨出征高危警示" in w.message]
    assert len(aff_warns) == 1
    assert aff_warns[0].severity == "danger" and aff_warns[0].code == "HERO_AFFLICTED"
    assert "教堂/酒馆" in aff_warns[0].message and "1 周" in aff_warns[0].message and "解除折磨" in aff_warns[0].message
    for w in resp.warnings:
        assert "修道院" not in w.message and "清零压力" not in w.message
    for hm in resp.hamlet_advice.hero_management:
        assert "修道院" not in hm.reason and "清零压力" not in hm.reason
