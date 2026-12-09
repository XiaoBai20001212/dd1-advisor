"""Stage 2.1-2E1 regression tests for multi-week unified economic CP-SAT against REAL gamedata_calc.json."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

import pytest

from dd1_calc.econ_models import (
    CandidateAction,
    EconProblem,
    EconSolveResult,
    RouteEconCandidate,
    UnbuiltUpgradeSummary,
    WhatIfConflictError,
    weekly_passive_income_params,
)
from dd1_calc.econ_pricing import (
    compute_liquidity_floor,
    discount_step_gold_for_action,
    effective_activity_cost,
    event_legal_relief_options,
    extract_town_event_modifiers,
    hero_can_upgrade_rank,
    hero_gear_upgrade_cost,
    hero_skill_upgrade_cost,
    nomad_trinket_buy_price,
    town_activity_name_zh,
    upgrade_tree_name_zh,
)
from dd1_calc.econ_solver import (
    build_economic_actions_from_snapshot,
    build_economic_problem_from_snapshot,
    solve_economy,
)
from dd1_calc.econ_valuation import (
    antiquarian_bonus_per_interaction,
    armour_upgrade_weekly_ev,
    compute_campaign_deadline_state,
    compute_endogenous_terminal_heirloom_values,
    compute_restock_wait_value,
    compute_tier_drop_weekly,
    darkness_bonus_draws,
    derive_role_class_sets,
    estimate_level_cliff,
    estimate_route_raw_inflow,
    estimate_route_repair_cost,
    evaluate_building_upgrade_ev,
    evaluate_trinket_marginal_wk,
    gear_tier_relevance_weight,
    hero_keep_net_value,
    nomad_option_value,
    quirk_lock_cliff_weekly,
    restock_wait_value,
    skill_upgrade_weekly_ev,
    trinket_sell_salvage,
    weapon_upgrade_weekly_ev,
)
from dd1_calc.facility_rules import (
    legal_stress_relief_options,
    relief_activity_name_zh,
    sanitarium_disease_cost,
    sanitarium_quirk_cost,
)
from dd1_calc.gamedata import GameData, load_gamedata
from dd1_calc.models import (
    BuildingSnapshot,
    HeroQuirk,
    HeroSnapshot,
    HypotheticalExchange,
    NomadTrinket,
    QuestRewards,
    QuestSnapshot,
    SaveSnapshot,
    ScenarioConstraints,
    StorageTrinket,
    TownEventRef,
    Wallet,
)
from dd1_calc.roster_rules import assess_hero_investment

CALC_GAMEDATA_PATH = Path(__file__).resolve().parents[2] / "data" / "gamedata_calc.json"
LAMBDA_GRID = (0.8, 1.0, 1.2)
AMORT_GRID = (9.6, 12.0, 14.4)
SOLVE_LIMIT_MS = 200.0
FORBIDDEN_JARGON = (
    "CP-SAT", "影子价", "影子价格", "折现", "帕累托", "McCormick",
    "Bellman", "对偶锥", "拉格朗日", "CVaR", "线性规划", "松弛",
)


@pytest.fixture(scope="module")
def real_gd() -> GameData:
    assert CALC_GAMEDATA_PATH.is_file(), f"Missing real gamedata_calc.json at {CALC_GAMEDATA_PATH}"
    gd, warns = load_gamedata(str(CALC_GAMEDATA_PATH))
    assert not warns, f"Unexpected load warnings: {warns}"
    return gd


def _snap_with_bldgs(
    gold: int = 10000,
    mode: str = "base",
    week: int = 5,
    bs_cost: int = 0,
    gld_cost: int = 0,
    san_cost: int = 0,
    nw_cost: int = 0,
) -> SaveSnapshot:
    return SaveSnapshot(
        game_mode=mode,
        week=week,
        wallet=Wallet(gold=gold),
        buildings=[
            BuildingSnapshot(id="stage_coach", unlocked=True),
            BuildingSnapshot(id="abbey", unlocked=True),
            BuildingSnapshot(id="tavern", unlocked=True),
            BuildingSnapshot(id="blacksmith", unlocked=True, upgrades={"cost": bs_cost, "weapon": 4, "armour": 4}),
            BuildingSnapshot(id="guild", unlocked=True, upgrades={"cost": gld_cost, "skill_levels": 4}),
            BuildingSnapshot(id="sanitarium", unlocked=True, upgrades={"cost": san_cost, "disease_quirk_cost": san_cost}),
            BuildingSnapshot(id="nomad_wagon", unlocked=True, upgrades={"cost": nw_cost}),
        ],
    )


def _default_caps() -> dict[str, int]:
    return {
        "sanitarium:treatment": 1, "sanitarium:disease_treatment": 1,
        "abbey:meditation": 1, "abbey:prayer": 1, "abbey:flagellation": 1,
        "tavern:bar": 1, "tavern:gambling": 1, "tavern:brothel": 1,
    }


def _ex_tuples(res: EconSolveResult, t: int) -> list[tuple[str, str, int]]:
    return [(e.from_type, e.to_type, e.count) for e in res.exchanges_by_t[t]]


def _build_week3_problem(gd: GameData) -> EconProblem:
    """Real Week 3 profile_0_50c8aee2 calibration snapshot (11,065g, 10/10/10/24 heirlooms)."""
    snap = SaveSnapshot(
        estate_name="profile_0",
        game_mode="base",
        week=3,
        total_quests_finished=2,
        wallet=Wallet(gold=11065, bust=10, portrait=10, deed=10, crest=24),
        buildings=[
            BuildingSnapshot(id="stage_coach", unlocked=True),
            BuildingSnapshot(id="abbey", unlocked=True),
            BuildingSnapshot(id="tavern", unlocked=True),
            BuildingSnapshot(id="nomad_wagon", unlocked=True),
            BuildingSnapshot(id="blacksmith", unlocked=False),
            BuildingSnapshot(id="guild", unlocked=False),
            BuildingSnapshot(id="sanitarium", unlocked=False),
        ],
    )
    living = [
        HeroSnapshot(guid=7, name="昆切尔布斯", hero_class="plague_doctor", resolve_level=1, stress=94.0, affliction_type_id="abusive"),
        HeroSnapshot(guid=1, name="Reynauld", hero_class="crusader", resolve_level=1, stress=84.0, quirks=[HeroQuirk(id="god_fearing"), HeroQuirk(id="kleptomaniac")]),
        HeroSnapshot(guid=8, name="莫尼特", hero_class="vestal", resolve_level=1, stress=91.0),
        HeroSnapshot(guid=2, name="Dismas", hero_class="highwayman", resolve_level=1, stress=42.0),
    ]
    routes = [
        RouteEconCandidate(route_id="route:4:fallback", title_zh="#4遗迹短本(零补给)", provision_gold=0, expected_raw_inflow=3600.0, expected_repair_cost=1800.0, expected_tail_loss=2400.0, party_guids=(2, 13, 14, 8), coach_recruit_guids=(13, 14), expected_heirloom_inflow={"deed": 3}),
        RouteEconCandidate(route_id="route:4:steady_with_monet", title_zh="#4遗迹短本(迪/帕/申/莫)", provision_gold=1950, expected_raw_inflow=6150.0, expected_repair_cost=950.0, expected_assets_value=1500.0, expected_tail_loss=550.0, party_guids=(2, 13, 14, 8), coach_recruit_guids=(13, 14), expected_heirloom_inflow={"deed": 3, "crest": 4}),
        RouteEconCandidate(route_id="route:4:steady_with_reynauld", title_zh="#4遗迹短本(带雷纳德)", provision_gold=1950, expected_raw_inflow=5650.0, expected_repair_cost=900.0, expected_assets_value=1500.0, expected_tail_loss=500.0, party_guids=(2, 13, 14, 1), coach_recruit_guids=(13, 14), expected_heirloom_inflow={"deed": 3, "crest": 4}),
        RouteEconCandidate(route_id="route:1:mid_cleanse", title_zh="#1遗迹中本", provision_gold=3200, expected_raw_inflow=8200.0, expected_repair_cost=1550.0, expected_assets_value=2200.0, expected_tail_loss=1450.0, party_guids=(2, 13, 14, 8), coach_recruit_guids=(13, 14), expected_heirloom_inflow={"bust": 2, "crest": 6}),
    ]
    actions: list[CandidateAction] = [
        CandidateAction(action_id="recruit:13", kind="recruit", title_zh="招帕米拉", allowed_weeks=(0,), ev_once_by_t={0: 1800.0}, hero_guid=13),
        CandidateAction(action_id="recruit:14", kind="recruit", title_zh="招帕申莱", allowed_weeks=(0,), ev_once_by_t={0: 1500.0}, hero_guid=14),
    ]
    b_defs = [
        ("stage_coach.numrecruits", "a", (0, 1, 2), 900.0, 260.0, (), 0),
        ("stage_coach.rostersize", "a", (0, 1, 2), 800.0, 210.0, (), 3),
        ("stage_coach.numrecruits", "b", (0, 1, 2), 400.0, 180.0, ("building_upgrade:stage_coach.numrecruits:a",), 0),
        ("blacksmith.cost", "a", (1, 2), 500.0, 340.0, (), 0),
        ("guild.cost", "a", (1, 2), 500.0, 320.0, (), 0),
        ("blacksmith.weapon", "a", (1, 2), 400.0, 200.0, (), 0),
        ("blacksmith.armour", "a", (1, 2), 400.0, 200.0, (), 0),
        ("sanitarium.cost", "a", (2,), 400.0, 220.0, (), 0),
        ("sanitarium.slots", "a", (2,), 400.0, 200.0, (), 0),
        ("abbey.meditation", "a", (0, 1, 2), 100.0, 45.0, (), 0),
        ("tavern.bar", "a", (0, 1, 2), 100.0, 45.0, (), 0),
        ("nomad_wagon.cost", "a", (0, 1, 2), 80.0, 40.0, (), 0),
    ]
    for tid, code, wks, ev0, evw, pre, cap_d in b_defs:
        tier = next(t for t in gd.building_upgrades[tid].tiers if t.code == code)
        actions.append(CandidateAction(
            action_id=f"building_upgrade:{tid}:{code}", kind="building_upgrade", title_zh=f"升{upgrade_tree_name_zh(tid, gd)}",
            allowed_weeks=wks, cost_gold_by_t={w: 0 for w in wks}, cost_resources=dict(tier.costs),
            ev_once_by_t={w: ev0 for w in wks}, ev_per_wk_by_t={w: evw for w in wks}, eff_weeks=12.0,
            prerequisites=pre, roster_cap_delta=cap_d,
        ))
    for h in living:
        if h.stress < 65.0 and not h.is_afflicted():
            continue
        opt = legal_stress_relief_options(h, snap, gd, unlocked_only=True)[0]
        ev0 = 2600.0 if h.is_afflicted() else (1700.0 if h.guid == 1 else 1550.0)
        actions.append(CandidateAction(
            action_id=f"stress_relief:{h.guid}:{opt.building_id}:{opt.activity_id}", kind="stress_relief",
            title_zh=f"#{h.guid}进{town_activity_name_zh(opt.activity_id, gd)}", allowed_weeks=(0, 1, 2),
            cost_gold_by_t={0: opt.cost, 1: opt.cost, 2: opt.cost}, ev_once_by_t={0: ev0, 1: ev0, 2: ev0},
            ev_per_wk_by_t={0: 300.0 if h.is_afflicted() else 200.0, 1: 200.0, 2: 200.0},
            eff_weeks=3.0, hero_guid=h.guid, facility_slot=f"{opt.building_id}:{opt.activity_id}",
        ))
        if h.guid == 8:
            actions.append(CandidateAction(
                action_id="stress_relief:8:tavern:bar", kind="stress_relief", title_zh="#8进吧台",
                allowed_weeks=(0, 1, 2), cost_gold_by_t={0: 1000, 1: 1000, 2: 1000},
                ev_once_by_t={0: 1550.0, 1: 1550.0, 2: 1550.0}, ev_per_wk_by_t={0: 200.0, 1: 200.0, 2: 200.0},
                eff_weeks=3.0, hero_guid=8, facility_slot="tavern:bar",
            ))
    for tid, evw in (("blight_amulet", 240.0), ("dazzling_charm", 180.0)):
        price = gd.trinkets[tid].price
        actions.append(CandidateAction(
            action_id=f"nomad_trinket:{tid}", kind="nomad_trinket", title_zh=f"购{tid}", allowed_weeks=(0,),
            cost_gold_by_t={0: price}, ev_per_wk_by_t={0: evw}, tail_per_wk_by_t={0: 40.0},
            eff_weeks=12.0, rare_option_val=nomad_option_value(tid, evw, price, 2, 12.0, gd),
        ))
    w_ev, w_tail = weapon_upgrade_weekly_ev("highwayman", 0, 1, gd)
    actions.append(CandidateAction(action_id="upgrade_weapon:2:1", kind="upgrade_weapon", title_zh="下周Dismas升Lv1武器", allowed_weeks=(1, 2), cost_gold_by_t={1: 750, 2: 750}, ev_per_wk_by_t={1: w_ev, 2: w_ev}, tail_per_wk_by_t={1: w_tail, 2: w_tail}, eff_weeks=12.0, hero_guid=2, prerequisites=("building_upgrade:blacksmith.weapon:a",)))
    actions.append(CandidateAction(action_id="unlock_skill:1:holy_lance", kind="unlock_skill", title_zh="下周Reynauld解锁圣枪", allowed_weeks=(1, 2), cost_gold_by_t={1: 1000, 2: 1000}, ev_per_wk_by_t={1: 240.0, 2: 240.0}, tail_per_wk_by_t={1: 60.0, 2: 60.0}, eff_weeks=12.0, hero_guid=1))
    return EconProblem(
        name="W3_REAL. 本机第3周实盘", gold_start=11065, heirlooms_start={"bust": 10, "portrait": 10, "deed": 10, "crest": 24},
        routes=routes, actions=actions, l_floor=compute_liquidity_floor(gd), facility_caps=_default_caps(),
        n_alive=4, roster_cap=9, future_prov_est={1: 2000, 2: 2200}, future_raw_inflow={1: 5500.0, 2: 6000.0},
        future_heirlooms={1: {"deed": 4, "crest": 6}, 2: {"bust": 4, "crest": 6}},
    )


def _build_20_scenarios(gd: GameData) -> list[tuple[str, EconProblem, Callable[[EconSolveResult], tuple[bool, str]]]]:
    l_floor = compute_liquidity_floor(gd)
    assert 1100 <= l_floor <= 1300
    snap0 = _snap_with_bldgs()
    snap_d1 = _snap_with_bldgs(bs_cost=1)
    snap_d2 = _snap_with_bldgs(bs_cost=2, nw_cost=2)
    caps = _default_caps()
    scenarios: list[tuple[str, EconProblem, Callable[[EconSolveResult], tuple[bool, str]]]] = []

    # 1. C0
    scenarios.append(("C0", EconProblem(
        name="C0. 0金破产边界", gold_start=0, l_floor=l_floor, facility_caps=caps,
        routes=[
            RouteEconCandidate(route_id="route:0:fallback", provision_gold=0, expected_raw_inflow=2600.0, expected_repair_cost=400.0, expected_tail_loss=500.0),
            RouteEconCandidate(route_id="route:0:steady", provision_gold=1400, expected_raw_inflow=4200.0, expected_repair_cost=200.0, expected_tail_loss=150.0),
        ],
        actions=[CandidateAction(action_id="sanitarium_quirk:1:slowdraw", kind="sanitarium_quirk", title_zh="洗普负", cost_gold_by_t={0: 1500, 1: 1500, 2: 1500}, ev_per_wk_by_t={0: 200.0, 1: 200.0, 2: 200.0}, tail_per_wk_by_t={0: 50.0, 1: 50.0, 2: 50.0}, eff_weeks=12.0, hero_guid=1, facility_slot="sanitarium:treatment")],
    ), lambda o: (o.status_name == "OPTIMAL" and o.g_pre[0] == 0 and not o.selected_actions_by_t[0] and o.fiscal_stage == "tight", f"g0={o.g_pre[0]}, stage={o.fiscal_stage}")))

    # 2. C1
    sk_c = hero_skill_upgrade_cost("crusader", "smite", 0, snap0, gd)
    neg_c = sanitarium_quirk_cost(1, False, snap0, gd)
    scenarios.append(("C1", EconProblem(
        name="C1. 穷鬼局防月光", gold_start=2200, l_floor=l_floor, facility_caps=caps,
        routes=[
            RouteEconCandidate(route_id="route:1:fallback", provision_gold=0, expected_raw_inflow=2200.0, expected_repair_cost=800.0, expected_tail_loss=1600.0),
            RouteEconCandidate(route_id="route:1:budget", provision_gold=950, expected_raw_inflow=4100.0, expected_repair_cost=350.0, expected_tail_loss=250.0),
            RouteEconCandidate(route_id="route:1:steady", provision_gold=1400, expected_raw_inflow=4400.0, expected_repair_cost=250.0, expected_tail_loss=150.0),
        ],
        actions=[
            CandidateAction(action_id="sanitarium_quirk:5:minor", kind="sanitarium_quirk", title_zh="非首发小癖", cost_gold_by_t={0: neg_c, 1: neg_c, 2: neg_c}, ev_per_wk_by_t={0: 70.0, 1: 70.0, 2: 70.0}, tail_per_wk_by_t={0: 20.0, 1: 20.0, 2: 20.0}, eff_weeks=12.0, immediate_benefit=False, hero_guid=5, facility_slot="sanitarium:treatment"),
            CandidateAction(action_id="stress_relief:6:abbey:meditation", kind="stress_relief", title_zh="白板减压", cost_gold_by_t={0: 1000, 1: 1000, 2: 1000}, ev_once_by_t={0: 550.0, 1: 550.0, 2: 550.0}, hero_guid=6, facility_slot="abbey:meditation"),
            CandidateAction(action_id="unlock_skill:1:holy_lance", kind="unlock_skill", title_zh="首发关键技", cost_gold_by_t={0: sk_c, 1: sk_c, 2: sk_c}, ev_once_by_t={0: 650.0, 1: 0.0, 2: 0.0}, ev_per_wk_by_t={0: 220.0, 1: 220.0, 2: 220.0}, tail_per_wk_by_t={0: 60.0, 1: 60.0, 2: 60.0}, eff_weeks=12.0, hero_guid=1),
        ],
    ), lambda o: (o.selected_route_id == "route:1:budget" and "unlock_skill:1:holy_lance" in o.selected_actions_by_t[0] and "sanitarium_quirk:5:minor" not in o.selected_actions_by_t[0] and "stress_relief:6:abbey:meditation" not in o.selected_actions_by_t[0] and o.g_pre[0] >= 250, f"r={o.selected_route_id}, t0={o.selected_actions_by_t[0]}, g0={o.g_pre[0]}")))

    # 3. C2
    lv2_c = hero_gear_upgrade_cost("crusader", "weapon", 2, snap_d2, gd)
    assert lv2_c == 1400
    c2_acts = []
    for idx, cls in enumerate(("crusader", "highwayman", "vestal", "plague_doctor"), 1):
        we, wt = weapon_upgrade_weekly_ev(cls, 1, 2, gd)
        ae, at = armour_upgrade_weekly_ev(cls, 1, 2, gd)
        c2_acts.append(CandidateAction(action_id=f"upgrade_weapon:{idx}:2", kind="upgrade_weapon", title_zh=f"#{idx}升Lv2武器", cost_gold_by_t={0: lv2_c, 1: lv2_c, 2: lv2_c}, ev_once_by_t={0: 500.0, 1: 0.0, 2: 0.0}, ev_per_wk_by_t={0: we, 1: we, 2: we}, tail_per_wk_by_t={0: wt, 1: wt, 2: wt}, eff_weeks=12.0, hero_guid=idx))
        c2_acts.append(CandidateAction(action_id=f"upgrade_armour:{idx}:2", kind="upgrade_armour", title_zh=f"#{idx}升Lv2护甲", cost_gold_by_t={0: lv2_c, 1: lv2_c, 2: lv2_c}, ev_once_by_t={0: 450.0, 1: 0.0, 2: 0.0}, ev_per_wk_by_t={0: ae, 1: ae, 2: ae}, tail_per_wk_by_t={0: at, 1: at, 2: at}, eff_weeks=12.0, hero_guid=idx))
    c2_acts.append(CandidateAction(action_id="stress_relief:9:abbey:meditation", kind="stress_relief", title_zh="折磨老兵解折磨", cost_gold_by_t={0: 1400, 1: 1400, 2: 1400}, ev_once_by_t={0: 3600.0, 1: 3100.0, 2: 2600.0}, hero_guid=9, facility_slot="abbey:meditation"))
    scenarios.append(("C2", EconProblem(
        name="C2. 富豪打Boss局", gold_start=26000, l_floor=l_floor, facility_caps=caps,
        routes=[
            RouteEconCandidate(route_id="route:2:fallback", provision_gold=0, expected_raw_inflow=2600.0, expected_repair_cost=1200.0, expected_tail_loss=4000.0, party_guids=(1, 2, 3, 4)),
            RouteEconCandidate(route_id="route:2:vet_boss", provision_gold=2400, expected_raw_inflow=9500.0, expected_repair_cost=900.0, expected_assets_value=4500.0, expected_tail_loss=800.0, party_guids=(1, 2, 3, 4)),
        ],
        actions=c2_acts, future_prov_est={1: 2000, 2: 2000}, future_raw_inflow={1: 7500.0, 2: 7500.0},
    ), lambda o: (sum(1 for a in o.selected_actions_by_t[0] if a.startswith(("upgrade_weapon:", "upgrade_armour:"))) >= 6 and "stress_relief:9:abbey:meditation" in o.selected_actions_by_t[0] and o.t0_spend >= 10000, f"t0={o.selected_actions_by_t[0]}, spend={o.t0_spend}")))

    # 4. C3
    c_lv2p, c_lv3p = sanitarium_quirk_cost(2, True, snap0, gd), sanitarium_quirk_cost(3, True, snap0, gd)
    assert (c_lv2p, c_lv3p) == (5000, 7000)
    scenarios.append(("C3", EconProblem(
        name="C3. 2->3级涨价悬崖抢跑", gold_start=9000, l_floor=l_floor, facility_caps=caps,
        routes=[
            RouteEconCandidate(route_id="route:3:fallback", provision_gold=0, expected_raw_inflow=2500.0, expected_tail_loss=1800.0),
            RouteEconCandidate(route_id="route:3:normal", provision_gold=1400, expected_raw_inflow=5200.0, expected_repair_cost=400.0, expected_tail_loss=300.0),
        ],
        actions=[
            CandidateAction(action_id="sanitarium_quirk:10:kleptomaniac", kind="sanitarium_quirk", title_zh="Lv2主力锁盗窃癖", cost_gold_by_t={0: c_lv2p, 1: c_lv3p, 2: c_lv3p}, ev_per_wk_by_t={0: 780.0, 1: 780.0, 2: 780.0}, tail_per_wk_by_t={0: 60.0, 1: 60.0, 2: 60.0}, eff_weeks=12.0, hero_guid=10, facility_slot="sanitarium:treatment"),
            CandidateAction(action_id="sanitarium_quirk:11:slowdraw", kind="sanitarium_quirk", title_zh="Lv1普负", cost_gold_by_t={0: neg_c, 1: neg_c, 2: neg_c}, ev_per_wk_by_t={0: 260.0, 1: 260.0, 2: 260.0}, tail_per_wk_by_t={0: 60.0, 1: 60.0, 2: 60.0}, eff_weeks=12.0, hero_guid=11, facility_slot="sanitarium:treatment"),
        ],
    ), lambda o: ("sanitarium_quirk:10:kleptomaniac" in o.selected_actions_by_t[0] and "sanitarium_quirk:11:slowdraw" in o.selected_actions_by_t[1], f"t0={o.selected_actions_by_t[0]}, t1={o.selected_actions_by_t[1]}")))

    # 5-6. C4A & C4B
    p_bleed = int(round(gd.trinkets["bleed_charm"].price * 0.8))
    p_dazzle = int(round(gd.trinkets["dazzling_charm"].price * 0.8))
    p_sun = int(round(gd.trinkets["sun_ring"].price * 0.8))
    c4_routes = [
        RouteEconCandidate(route_id="route:4:fallback", provision_gold=0, expected_raw_inflow=2500.0, expected_tail_loss=2000.0),
        RouteEconCandidate(route_id="route:4:mid", provision_gold=2000, expected_raw_inflow=6800.0, expected_repair_cost=500.0, expected_tail_loss=300.0),
    ]
    scenarios.append(("C4A", EconProblem(
        name="C4A. 商店高价垃圾拒买", gold_start=22000, l_floor=l_floor, facility_caps=caps, routes=c4_routes,
        actions=[
            CandidateAction(action_id="nomad_trinket:bleed_charm", kind="nomad_trinket", title_zh="流血挂坠", allowed_weeks=(0,), cost_gold_by_t={0: p_bleed}, ev_per_wk_by_t={0: 80.0}, tail_per_wk_by_t={0: 20.0}, eff_weeks=12.0),
            CandidateAction(action_id="nomad_trinket:dazzling_charm", kind="nomad_trinket", title_zh="冗余炫目挂坠", allowed_weeks=(0,), cost_gold_by_t={0: p_dazzle}, ev_per_wk_by_t={0: 0.0}, eff_weeks=12.0, metadata={"is_duplicate": True}),
        ],
    ), lambda o: (not o.selected_actions_by_t[0] and o.g_pre[0] == 20000 and not o.deferred_or_skipped, f"t0={o.selected_actions_by_t[0]}, g0={o.g_pre[0]}")))

    sun_opt = nomad_option_value("sun_ring", 1150.0, p_sun, 4, 12.0, gd)
    scenarios.append(("C4B", EconProblem(
        name="C4B. 急缺S级sun_ring果断买", gold_start=22000, l_floor=l_floor, facility_caps=caps, routes=c4_routes,
        actions=[CandidateAction(action_id="nomad_trinket:sun_ring", kind="nomad_trinket", title_zh="太阳戒指", allowed_weeks=(0,), cost_gold_by_t={0: p_sun}, ev_per_wk_by_t={0: 950.0}, tail_per_wk_by_t={0: 250.0}, eff_weeks=12.0, rare_option_val=sun_opt, is_notable=True)],
    ), lambda o: ("nomad_trinket:sun_ring" in o.selected_actions_by_t[0] and o.g_pre[0] >= 8000, f"t0={o.selected_actions_by_t[0]}, g0={o.g_pre[0]}")))

    # 7. C5
    lv4_d1, lv4_d2 = hero_gear_upgrade_cost("highwayman", "weapon", 4, snap_d1, gd), hero_gear_upgrade_cost("highwayman", "weapon", 4, snap_d2, gd)
    lv1_d1, lv1_d2 = hero_gear_upgrade_cost("crusader", "weapon", 1, snap_d1, gd), hero_gear_upgrade_cost("crusader", "weapon", 1, snap_d2, gd)
    bs_b = gd.building_upgrades["blacksmith.cost"].tiers[1].costs
    w4e, w4t = weapon_upgrade_weekly_ev("highwayman", 3, 4, gd)
    w1e, w1t = weapon_upgrade_weekly_ev("crusader", 0, 1, gd)
    scenarios.append(("C5", EconProblem(
        name="C5. 下周升折扣vs本周急用", gold_start=12000,
        heirlooms_start={"bust": 0, "portrait": 0, "deed": bs_b["deed"] - 3, "crest": bs_b["crest"]},
        l_floor=l_floor, facility_caps=caps, discount_tree_actions={"blacksmith.cost": ("building_upgrade:blacksmith.cost:b",)},
        routes=[
            RouteEconCandidate(route_id="route:5:fallback", provision_gold=0, expected_raw_inflow=2500.0, expected_tail_loss=1800.0),
            RouteEconCandidate(route_id="route:5:deeds", provision_gold=1400, expected_raw_inflow=5200.0, expected_repair_cost=400.0, expected_tail_loss=300.0, expected_heirloom_inflow={"deed": 3}),
        ],
        actions=[
            CandidateAction(action_id="building_upgrade:blacksmith.cost:b", kind="building_upgrade", title_zh="升煅炉Lv2", cost_resources=dict(bs_b), ev_per_wk_by_t={0: 420.0, 1: 420.0, 2: 420.0}, eff_weeks=12.0),
            CandidateAction(action_id="upgrade_weapon:2:4", kind="upgrade_weapon", title_zh="非首发Lv4武器", cost_gold_by_t={0: lv4_d1, 1: lv4_d1, 2: lv4_d1}, ev_per_wk_by_t={0: max(620.0, w4e), 1: max(620.0, w4e), 2: max(620.0, w4e)}, tail_per_wk_by_t={0: max(150.0, w4t), 1: max(150.0, w4t), 2: max(150.0, w4t)}, eff_weeks=12.0, immediate_benefit=False, hero_guid=2, discount_tree_id="blacksmith.cost", discount_step_gold_by_t={0: lv4_d1 - lv4_d2, 1: lv4_d1 - lv4_d2, 2: lv4_d1 - lv4_d2}, is_notable=True),
            CandidateAction(action_id="upgrade_weapon:1:1", kind="upgrade_weapon", title_zh="首发Lv1武器", cost_gold_by_t={0: lv1_d1, 1: lv1_d1, 2: lv1_d1}, ev_per_wk_by_t={0: w1e, 1: w1e, 2: w1e}, tail_per_wk_by_t={0: w1t, 1: w1t, 2: w1t}, eff_weeks=12.0, immediate_benefit=True, hero_guid=1, discount_tree_id="blacksmith.cost", discount_step_gold_by_t={0: lv1_d1 - lv1_d2, 1: lv1_d1 - lv1_d2, 2: lv1_d1 - lv1_d2}),
        ],
    ), lambda o: ("upgrade_weapon:1:1" in o.selected_actions_by_t[0] and "upgrade_weapon:2:4" in o.selected_actions_by_t[1] and "building_upgrade:blacksmith.cost:b" in o.selected_actions_by_t[1] and any(d.action_id == "upgrade_weapon:2:4" and d.decision == "defer_next_week" for d in o.deferred_or_skipped), f"t0={o.selected_actions_by_t[0]}, t1={o.selected_actions_by_t[1]}")))

    # 8. C6
    scenarios.append(("C6", EconProblem(
        name="C6. 预算吃紧办大事", gold_start=7800, l_floor=l_floor, facility_caps=caps,
        routes=[
            RouteEconCandidate(route_id="route:6:fallback", provision_gold=0, expected_raw_inflow=2500.0, expected_tail_loss=1800.0),
            RouteEconCandidate(route_id="route:6:short", provision_gold=1400, expected_raw_inflow=5200.0, expected_repair_cost=400.0, expected_tail_loss=200.0),
        ],
        actions=[
            CandidateAction(action_id="sanitarium_quirk:1:locked_klepto", kind="sanitarium_quirk", title_zh="核心锁恶癖", cost_gold_by_t={0: 5000, 1: 5000, 2: 5000}, ev_per_wk_by_t={0: 850.0, 1: 850.0, 2: 850.0}, tail_per_wk_by_t={0: 100.0, 1: 100.0, 2: 100.0}, eff_weeks=12.0, hero_guid=1, facility_slot="sanitarium:treatment"),
            *[CandidateAction(action_id=f"upgrade_skill:{i + 2}:minor_{i}:2", kind="upgrade_skill", title_zh=f"零散小技#{i + 1}", cost_gold_by_t={0: 1500, 1: 1500, 2: 1500}, ev_per_wk_by_t={0: 210.0, 1: 210.0, 2: 210.0}, tail_per_wk_by_t={0: 30.0, 1: 30.0, 2: 30.0}, eff_weeks=12.0, hero_guid=i + 2, is_notable=True) for i in range(3)],
        ],
    ), lambda o: ("sanitarium_quirk:1:locked_klepto" in o.selected_actions_by_t[0] and not any(a.startswith("upgrade_skill:") for a in o.selected_actions_by_t[0]) and any(a.startswith("upgrade_skill:") for a in o.selected_actions_by_t[1]), f"t0={o.selected_actions_by_t[0]}, t1={o.selected_actions_by_t[1]}")))

    # 9. C7
    c_num = gd.building_upgrades["stage_coach.numrecruits"].tiers[0].costs
    c_ros = gd.building_upgrades["stage_coach.rostersize"].tiers[0].costs
    c_gld = gd.building_upgrades["guild.cost"].tiers[0].costs
    scenarios.append(("C7", EconProblem(
        name="C7. 汇率兑换+同周多建筑", gold_start=8000, heirlooms_start={"bust": 6, "portrait": 1, "deed": 6, "crest": 14},
        l_floor=l_floor, facility_caps=caps,
        routes=[RouteEconCandidate(route_id="route:7:short", provision_gold=1400, expected_raw_inflow=4800.0, expected_repair_cost=300.0, expected_tail_loss=200.0)],
        actions=[
            CandidateAction(action_id="building_upgrade:stage_coach.numrecruits:a", kind="building_upgrade", title_zh="马车网络Lv1", cost_resources=dict(c_num), ev_once_by_t={0: 800.0, 1: 800.0, 2: 800.0}, ev_per_wk_by_t={0: 250.0, 1: 250.0, 2: 250.0}, eff_weeks=12.0),
            CandidateAction(action_id="building_upgrade:stage_coach.rostersize:a", kind="building_upgrade", title_zh="英雄兵舍Lv1", cost_resources=dict(c_ros), ev_once_by_t={0: 700.0, 1: 700.0, 2: 700.0}, ev_per_wk_by_t={0: 200.0, 1: 200.0, 2: 200.0}, eff_weeks=12.0, roster_cap_delta=3),
            CandidateAction(action_id="building_upgrade:guild.cost:a", kind="building_upgrade", title_zh="训练技法Lv1", cost_resources=dict(c_gld), ev_once_by_t={0: 600.0, 1: 600.0, 2: 600.0}, ev_per_wk_by_t={0: 280.0, 1: 280.0, 2: 280.0}, eff_weeks=12.0),
        ],
    ), lambda o: ({"building_upgrade:stage_coach.numrecruits:a", "building_upgrade:stage_coach.rostersize:a", "building_upgrade:guild.cost:a"}.issubset(set(o.selected_actions_by_t[0])) and ("bust", "portrait", 1) in _ex_tuples(o, 0) and any(e.to_type == "portrait" and len(e.dependent_upgrades) >= 1 and e.dependent_upgrades[0].building == "guild" for e in o.exchanges_by_t[0]), f"t0={o.selected_actions_by_t[0]}, ex={o.exchanges_by_t[0]}")))

    # 10. W3_REAL
    def _chk_w3(o: EconSolveResult) -> tuple[bool, str]:
        all_b = set(o.selected_actions_by_t[0]) | set(o.selected_actions_by_t[1]) | set(o.selected_actions_by_t[2])
        low_b = {"building_upgrade:nomad_wagon.cost:a", "building_upgrade:abbey.meditation:a", "building_upgrade:tavern.bar:a"}
        ex1 = sum(e.count for e in o.exchanges_by_t[1])
        ok = (
            {"building_upgrade:stage_coach.numrecruits:a", "building_upgrade:stage_coach.rostersize:a", "stress_relief:7:abbey:meditation", "stress_relief:1:abbey:prayer"}.issubset(set(o.selected_actions_by_t[0]))
            and not (all_b & low_b) and not any(a.startswith("nomad_trinket:") for a in o.selected_actions_by_t[0])
            and not o.party_facility_conflicts and not o.dup_relief_heroes and not o.negative_cost_actions
            and {"building_upgrade:blacksmith.cost:a", "building_upgrade:guild.cost:a"}.issubset(set(o.selected_actions_by_t[1]))
            and not o.exchanges_by_t[0] and not o.exchanges_by_t[2] and ex1 <= 3
            and o.h_end_t2.get("portrait", 0) >= 4 and o.h_end_t2.get("bust", 0) >= 6
        )
        return ok, f"r={o.selected_route_id}, t0={o.selected_actions_by_t[0]}, t1={o.selected_actions_by_t[1]}, ex0={o.exchanges_by_t[0]}, ex1={ex1}"

    scenarios.append(("W3_REAL", _build_week3_problem(gd), _chk_w3))

    # 11. A1_FREE_DISC
    bs_a = gd.building_upgrades["blacksmith.cost"].tiers[0].costs
    scenarios.append(("A1_FREE_DISC", EconProblem(
        name="A1. 免费券+折扣零负价", gold_start=1000, heirlooms_start={"bust": 0, "portrait": 0, "deed": bs_a["deed"], "crest": bs_a["crest"]},
        l_floor=l_floor, free_tags_t0={"weapon": 1}, discount_tree_actions={"blacksmith.cost": ("building_upgrade:blacksmith.cost:a",)},
        routes=[RouteEconCandidate(route_id="r:a1:0", provision_gold=0, expected_raw_inflow=3000.0)],
        actions=[
            CandidateAction(action_id="building_upgrade:blacksmith.cost:a", kind="building_upgrade", title_zh="升煅炉Lv1", cost_resources=dict(bs_a), ev_per_wk_by_t={0: 350.0, 1: 350.0, 2: 350.0}, eff_weeks=12.0),
            CandidateAction(action_id="upgrade_weapon:1:4", kind="upgrade_weapon", title_zh="免单Lv4武器", allowed_weeks=(0,), cost_gold_by_t={0: 6000}, ev_per_wk_by_t={0: 500.0}, eff_weeks=12.0, hero_guid=1, discount_tree_id="blacksmith.cost", discount_step_gold_by_t={0: 600}, free_tag="weapon"),
        ],
    ), lambda o: (o.status_name == "OPTIMAL" and "upgrade_weapon:1:4" in o.selected_actions_by_t[0] and not o.negative_cost_actions and o.g_pre[0] == 1000, f"g0={o.g_pre[0]}, neg={o.negative_cost_actions}")))

    # 12-13. A2a & A2b
    scenarios.append(("A2a_EXPAND_9_9", EconProblem(
        name="A2a. 满编9/9同周升兵舍+招首发", gold_start=6000, heirlooms_start={"bust": 0, "portrait": 0, "deed": c_ros["deed"], "crest": c_ros["crest"]},
        n_alive=9, roster_cap=9, l_floor=l_floor,
        routes=[RouteEconCandidate(route_id="r:a2:rec", provision_gold=1400, expected_raw_inflow=5500.0, party_guids=(1, 2, 3, 20), coach_recruit_guids=(20,))],
        actions=[
            CandidateAction(action_id="building_upgrade:stage_coach.rostersize:a", kind="building_upgrade", title_zh="升兵舍", cost_resources=dict(c_ros), ev_per_wk_by_t={0: 250.0, 1: 250.0, 2: 250.0}, eff_weeks=12.0, roster_cap_delta=3),
            CandidateAction(action_id="recruit:20", kind="recruit", title_zh="招马车新人#20", allowed_weeks=(0,), ev_once_by_t={0: 1500.0}, hero_guid=20),
        ],
    ), lambda o: (o.status_name == "OPTIMAL" and {"building_upgrade:stage_coach.rostersize:a", "recruit:20"}.issubset(set(o.selected_actions_by_t[0])), f"t0={o.selected_actions_by_t[0]}")))

    scenarios.append(("A2b_EMPTY_OVERCAP", EconProblem(
        name="A2b. 空路线+既有超编10/9", gold_start=0, n_alive=10, roster_cap=9, l_floor=l_floor, routes=[],
        actions=[CandidateAction(action_id="recruit:21", kind="recruit", title_zh="超编禁招", allowed_weeks=(0,), ev_once_by_t={0: 5000.0}, hero_guid=21)],
    ), lambda o: (o.status_name == "OPTIMAL" and o.selected_route_id == "IDLE" and "recruit:21" not in o.selected_actions_by_t[0] and any(w.code == "ROSTER_CAP_LOCK" for w in o.warnings), f"r={o.selected_route_id}, t0={o.selected_actions_by_t[0]}")))

    # 14. A3_HIGH_STOCK
    scenarios.append(("A3_HIGH_STOCK", EconProblem(
        name="A3. 600纹章大库存动态紧界", gold_start=45000, heirlooms_start={"bust": 550, "portrait": 550, "deed": 550, "crest": 600}, l_floor=l_floor,
        routes=[RouteEconCandidate(route_id="r:a3:champ", provision_gold=2400, expected_raw_inflow=11000.0, expected_heirloom_inflow={"crest": 12})],
        actions=[CandidateAction(action_id="building_upgrade:guild.cost:a", kind="building_upgrade", title_zh="升公会折扣", cost_resources=dict(c_gld), ev_per_wk_by_t={0: 300.0, 1: 300.0, 2: 300.0}, eff_weeks=12.0)],
    ), lambda o: (o.status_name == "OPTIMAL" and not any(o.exchanges_by_t.values()) and o.h_end_t2["crest"] >= 600, f"ex={o.exchanges_by_t}, h2={o.h_end_t2}")))

    # 15-16. A4a & A4b
    scenarios.append(("A4a_CONE_NO_ARB", EconProblem(
        name="A4a. 雕像建筑已满无虚空换汇套利", gold_start=20000, heirlooms_start={"bust": 30, "portrait": 2, "deed": 0, "crest": 2}, l_floor=l_floor,
        routes=[RouteEconCandidate(route_id="r:a4:0", provision_gold=1400, expected_raw_inflow=6000.0)], actions=[],
        unbuilt_hamlet_upgrades=[
            UnbuiltUpgradeSummary(upgrade_id="guild.cost:b", cost_resources={"portrait": 4, "crest": 10}, gross_value=6000.0),
            UnbuiltUpgradeSummary(upgrade_id="blacksmith.cost:b", cost_resources={"deed": 5, "crest": 12}, gross_value=6000.0),
        ],
    ), lambda o: (o.status_name == "OPTIMAL" and not any(o.exchanges_by_t.values()) and o.terminal_v["bust"] > 0.0, f"v={o.terminal_v}, ex={o.exchanges_by_t}")))

    scenarios.append(("A4b_MAXED_ZERO", EconProblem(
        name="A4b. 全建筑满级期末传家宝残值归零", gold_start=30000, heirlooms_start={"bust": 40, "portrait": 20, "deed": 30, "crest": 100},
        l_floor=l_floor, routes=[RouteEconCandidate(route_id="r:a4b:0", provision_gold=1400, expected_raw_inflow=6000.0)],
        actions=[], unbuilt_hamlet_upgrades=[],
    ), lambda o: (o.status_name == "OPTIMAL" and all(abs(v) < 1e-9 for v in o.terminal_v.values()), f"v={o.terminal_v}")))

    # 17. A5_BANK_5PCT
    scenarios.append(("A5_BANK_5PCT", EconProblem(
        name="A5. 第3波银行5%复利机会成本拦截微利项", gold_start=50000, l_floor=l_floor, bank_rate_bps=500, bank_flat_gold=0,
        routes=[RouteEconCandidate(route_id="r:a5:0", provision_gold=2000, expected_raw_inflow=6000.0)],
        actions=[CandidateAction(action_id="nomad_trinket:marginal_10k", kind="nomad_trinket", title_zh="微利10k货", allowed_weeks=(0,), cost_gold_by_t={0: 10000}, ev_once_by_t={0: 10050.0})],
    ), lambda o: (o.status_name == "OPTIMAL" and "nomad_trinket:marginal_10k" not in o.selected_actions_by_t[0] and o.g_end[0] > o.g_pre[0] + 6000, f"t0={o.selected_actions_by_t[0]}, g0={o.g_pre[0]}->{o.g_end[0]}")))

    # 18-19. A6a & A6b
    roster_cls = ["vestal", "crusader", "highwayman", "highwayman"]
    nk_vestal = restock_wait_value("vestal", roster_cls, 2, gd) - 2500.0
    nk_fodder = restock_wait_value("highwayman", roster_cls, 2, gd) - 5000.0
    assert nk_vestal > 0.0 and nk_fodder < 0.0
    a6_base = EconProblem(
        name="A6a. N_keep保唯一主奶+理性踢冗余白板", gold_start=7200, l_floor=l_floor, n_alive=4, roster_cap=9, facility_caps=caps,
        routes=[RouteEconCandidate(route_id="r:a6:0", provision_gold=1400, expected_raw_inflow=5000.0)],
        actions=[
            CandidateAction(action_id="dismiss:30", kind="dismiss", title_zh="解雇唯一主奶", allowed_weeks=(0,), ev_once_by_t={0: -nk_vestal}, hero_guid=30),
            CandidateAction(action_id="dismiss:31", kind="dismiss", title_zh="解雇冗余锁盗窃癖白板", allowed_weeks=(0,), ev_once_by_t={0: -nk_fodder}, hero_guid=31),
            CandidateAction(action_id="sanitarium_quirk:31:kleptomaniac", kind="sanitarium_quirk", title_zh="洗#31锁盗窃癖", cost_gold_by_t={0: 5000, 1: 5000, 2: 5000}, ev_per_wk_by_t={0: 750.0, 1: 750.0, 2: 750.0}, eff_weeks=12.0, hero_guid=31, facility_slot="sanitarium:treatment"),
            CandidateAction(action_id="upgrade_armour:2:1", kind="upgrade_armour", title_zh="升护甲", cost_gold_by_t={0: 1500, 1: 1500, 2: 1500}, ev_per_wk_by_t={0: 190.0, 1: 190.0, 2: 190.0}, eff_weeks=12.0, hero_guid=2),
        ],
    )
    scenarios.append(("A6a_RESTOCK_DISMISS", a6_base, lambda o: ("dismiss:30" not in o.selected_actions_by_t[0] and "dismiss:31" in o.selected_actions_by_t[0] and "upgrade_armour:2:1" in o.selected_actions_by_t[0], f"t0={o.selected_actions_by_t[0]}")))
    scenarios.append(("A6b_WHATIF_KEEP", a6_base.model_copy(update={"name": "A6b. What-if keep_heroes=[31]挤出护甲", "keep_heroes": (31,)}), lambda o: ("dismiss:31" not in o.selected_actions_by_t[0] and "sanitarium_quirk:31:kleptomaniac" in o.selected_actions_by_t[0] and "upgrade_armour:2:1" not in o.selected_actions_by_t[0], f"t0={o.selected_actions_by_t[0]}")))

    # 20. A7_LOCK_CLIFF
    cliff_wk = quirk_lock_cliff_weekly(1, snap0, gd)
    assert cliff_wk == pytest.approx(875.0)
    scenarios.append(("A7_LOCK_CLIFF", EconProblem(
        name="A7. 2周25%负癖锁死涨价悬崖抢洗", gold_start=5000, l_floor=l_floor, facility_caps=caps,
        routes=[RouteEconCandidate(route_id="r:a7:0", provision_gold=1400, expected_raw_inflow=5000.0)],
        actions=[CandidateAction(action_id="sanitarium_quirk:1:unlocked_klepto", kind="sanitarium_quirk", title_zh="未锁盗窃癖抢洗", cost_gold_by_t={0: 1500, 1: 1500, 2: 1500}, ev_once_by_t={0: cliff_wk, 1: 0.0, 2: 0.0}, ev_per_wk_by_t={0: 600.0, 1: 600.0, 2: 600.0}, eff_weeks=12.0, hero_guid=1, facility_slot="sanitarium:treatment")],
    ), lambda o: ("sanitarium_quirk:1:unlocked_klepto" in o.selected_actions_by_t[0], f"t0={o.selected_actions_by_t[0]}")))

    assert len(scenarios) == 20
    return scenarios


def test_all_20_scenarios_3x3_sensitivity_grid_180_solves(real_gd: GameData) -> None:
    """All 20 scenarios x 3x3 sensitivity grid (180 solves): 100% pass, 0 flips, every solve < 200ms."""
    scenarios = _build_20_scenarios(real_gd)
    total_solves = 0
    for sid, prob, checker in scenarios:
        for lam in LAMBDA_GRID:
            for wl in AMORT_GRID:
                res = solve_economy(prob, real_gd.heirloom_exchanges, lambda_risk=lam, amortization_weeks=wl)
                total_solves += 1
                ok, detail = checker(res)
                assert ok, f"[{sid}] failed at lam={lam}, W={wl}: {detail}"
                assert res.solve_ms < SOLVE_LIMIT_MS, f"[{sid}] slow solve {res.solve_ms}ms at lam={lam}, W={wl}"
                assert not res.negative_cost_actions, f"[{sid}] negative cost: {res.negative_cost_actions}"
                assert not res.party_facility_conflicts, f"[{sid}] party/facility conflict: {res.party_facility_conflicts}"
                assert not res.dup_relief_heroes, f"[{sid}] duplicate relief: {res.dup_relief_heroes}"
    assert total_solves == 180


def test_r1_10_hero_upgrades_off_by_one_pricing_exact_against_real_gamedata(real_gd: GameData) -> None:
    """R1-10: weapon/armour 4-tier tiers[rank-1] vs combat skill 5-tier tiers[lv] across all modes."""
    for mode, expected_gear in (
        ("base", (750, 1750, 3000, 6000)),
        ("radiant", (750, 1500, 2500, 4000)),
        ("new_game_plus", (750, 2000, 4000, 8000)),
        ("stygian", (750, 2000, 4000, 8000)),
        ("bloodmoon", (750, 2000, 4000, 8000)),
    ):
        snap = _snap_with_bldgs(mode=mode, bs_cost=0, gld_cost=0)
        for cls in ("crusader", "highwayman", "vestal", "plague_doctor"):
            assert tuple(hero_gear_upgrade_cost(cls, "weapon", r, snap, real_gd) for r in (1, 2, 3, 4)) == expected_gear
            assert tuple(hero_gear_upgrade_cost(cls, "armour", r, snap, real_gd) for r in (1, 2, 3, 4)) == expected_gear
            sk_id = next(iter(real_gd.heroes[cls].combat_skills))
            assert tuple(hero_skill_upgrade_cost(cls, sk_id, lv, snap, real_gd) for lv in (0, 1, 2, 3, 4)) == (1000, 250, 750, 1250, 2500)
        with pytest.raises(ValueError):
            hero_gear_upgrade_cost("crusader", "weapon", 0, snap, real_gd)
        with pytest.raises(ValueError):
            hero_gear_upgrade_cost("crusader", "weapon", 5, snap, real_gd)
        with pytest.raises(ValueError):
            hero_skill_upgrade_cost("crusader", "smite", 5, snap, real_gd)

    # Discount check & resolve_level rank cap check
    snap_half = _snap_with_bldgs(mode="base", bs_cost=5, gld_cost=5)
    assert hero_gear_upgrade_cost("crusader", "weapon", 4, snap_half, real_gd) == 3000
    assert hero_skill_upgrade_cost("crusader", "smite", 0, snap_half, real_gd) == 500
    assert not hero_can_upgrade_rank(resolve_level=1, target_rank=2, t=0, expect_level_up=False)
    assert hero_can_upgrade_rank(resolve_level=1, target_rank=2, t=1, expect_level_up=True)


def test_5b_dual_cone_never_suppresses_core_upgrades_and_tier_weight_guards_apprentice(real_gd: GameData) -> None:
    """5B guards: (1) Bellman-Ford terminal_v < core building returns; (2) apprentice Lv3-4 gear damped."""
    c_num = real_gd.building_upgrades["stage_coach.numrecruits"].tiers[0].costs
    c_ros = real_gd.building_upgrades["stage_coach.rostersize"].tiers[0].costs
    c_bs = real_gd.building_upgrades["blacksmith.cost"].tiers[0].costs
    unbuilt = [
        UnbuiltUpgradeSummary(upgrade_id="stage_coach.numrecruits:a", cost_resources=dict(c_num), gross_value=4020.0),
        UnbuiltUpgradeSummary(upgrade_id="stage_coach.rostersize:a", cost_resources=dict(c_ros), gross_value=3320.0),
        UnbuiltUpgradeSummary(upgrade_id="blacksmith.cost:a", cost_resources=dict(c_bs), gross_value=4500.0),
    ]
    v = compute_endogenous_terminal_heirloom_values(unbuilt, real_gd.heirloom_exchanges, ["bust", "crest", "deed", "portrait"])
    # Terminal heirloom value of every core upgrade must be strictly below its gross value.
    for u in unbuilt:
        term_cost = sum(amt * v[h] for h, amt in u.cost_resources.items())
        assert term_cost < u.gross_value * 0.55, f"{u.upgrade_id} suppressed: term_cost={term_cost} vs gv={u.gross_value}"
    # Verify all 12 exchange edges satisfy arbitrage-free cone inequality from_amt * v[from] >= to_amt * v[to].
    for e in real_gd.heirloom_exchanges:
        assert e.from_amount * v[e.from_type] + 1e-6 >= e.to_amount * v[e.to_type]

    # 5B gear tier relevance guard: apprentice estate discounts Lv3-4 gear sharply vs veteran/champion.
    assert gear_tier_relevance_weight(3, max_quest_diff=1) < 0.5
    assert gear_tier_relevance_weight(4, max_quest_diff=1) < 0.4
    assert gear_tier_relevance_weight(2, max_quest_diff=1) == 1.0
    app_ev, _ = weapon_upgrade_weekly_ev("highwayman", 2, 3, real_gd, max_quest_diff=1)
    vet_ev, _ = weapon_upgrade_weekly_ev("highwayman", 2, 3, real_gd, max_quest_diff=5)
    assert app_ev < vet_ev * 0.5


def test_r6_08_multi_building_exchange_dependent_upgrades_and_plain_deferred_cap(real_gd: GameData) -> None:
    """R6-08 multi-building exchange conservation & deferred_or_skipped <= 3 with zero jargon."""
    c_num = real_gd.building_upgrades["stage_coach.numrecruits"].tiers[0].costs  # 3 deed, 4 crest
    c_ros = real_gd.building_upgrades["stage_coach.rostersize"].tiers[0].costs   # 3 deed, 4 crest
    prob = EconProblem(
        name="R6-08 双建筑共用换汇地契", gold_start=12000,
        heirlooms_start={"bust": 9, "portrait": 0, "deed": 2, "crest": 10},
        l_floor=1200,
        routes=[RouteEconCandidate(route_id="r:0", provision_gold=1400, expected_raw_inflow=5000.0)],
        actions=[
            CandidateAction(action_id="building_upgrade:stage_coach.numrecruits:a", kind="building_upgrade", title_zh="升马车网络", cost_resources=dict(c_num), ev_once_by_t={0: 900.0}, ev_per_wk_by_t={0: 280.0}, eff_weeks=12.0),
            CandidateAction(action_id="building_upgrade:stage_coach.rostersize:a", kind="building_upgrade", title_zh="升英雄兵舍", cost_resources=dict(c_ros), ev_once_by_t={0: 850.0}, ev_per_wk_by_t={0: 260.0}, eff_weeks=12.0, roster_cap_delta=3),
            *[CandidateAction(action_id=f"nomad_trinket:junk_{i}", kind="nomad_trinket", title_zh=f"高价饰品#{i}", allowed_weeks=(0,), cost_gold_by_t={0: 15000}, ev_per_wk_by_t={0: 100.0}, eff_weeks=12.0, is_notable=True) for i in range(6)],
        ],
    )
    res = solve_economy(prob, real_gd.heirloom_exchanges)
    deed_ex = [e for e in res.exchanges_by_t[0] if e.to_type == "deed"]
    assert deed_ex, f"Expected bust->deed exchange at t=0, got {res.exchanges_by_t[0]}"
    assert len(deed_ex[0].dependent_upgrades) == 2
    assert {d.tree for d in deed_ex[0].dependent_upgrades} == {"numrecruits", "rostersize"}
    assert deed_ex[0].target_to_amount == c_num["deed"] + c_ros["deed"]
    # Deferred cap <= 3 and strictly zero academic jargon
    assert len(res.deferred_or_skipped) <= 3
    for item in res.deferred_or_skipped:
        assert all(bad not in item.plain_reason_zh for bad in FORBIDDEN_JARGON), f"Jargon found: {item.plain_reason_zh}"
    for adv in res.nomad_trinket_advice:
        assert all(bad not in adv.plain_reason_zh for bad in FORBIDDEN_JARGON), f"Jargon found: {adv.plain_reason_zh}"


def test_official_labels_town_events_nomad_no_double_discount_and_whatif_conflict(real_gd: GameData) -> None:
    """Verify R2-10 tree suffixes, town_activity_name_*, 9 town_events, no nomad double-discount, and WhatIfConflictError."""
    # R2-10 official tree names + exact Rust display_labels.rs suffixes
    assert upgrade_tree_name_zh("blacksmith.cost", real_gd) == "煅炉（锻造折扣）"
    assert upgrade_tree_name_zh("guild.cost", real_gd) == "训练技法（技能折扣）"
    assert upgrade_tree_name_zh("sanitarium.cost", real_gd) == "医学藏书（特质折扣）"
    assert upgrade_tree_name_zh("sanitarium.disease_quirk_cost", real_gd) == "医疗设备（治病折扣）"
    assert upgrade_tree_name_zh("nomad_wagon.cost", real_gd) == "贸易网络（饰品折扣）"
    assert upgrade_tree_name_zh("camping_trainer.cost", real_gd) == "篝火（扎营折扣）"
    # Unified single-source room labels (R3-06 & R5-07: abbey branches match display_labels.rs & §2.5)
    for act, zh in (
        ("meditation", "回廊"), ("prayer", "布道厅"), ("flagellation", "忏悔室"),
        ("bar", "吧台"), ("gambling", "赌场"), ("brothel", "妓院"),
        ("treatment", "治疗室"), ("disease_treatment", "病房"),
    ):
        assert town_activity_name_zh(act, real_gd) == zh
    for bldg, act, zh in (("abbey", "meditation", "回廊"), ("abbey", "prayer", "布道厅"), ("abbey", "flagellation", "忏悔室")):
        assert relief_activity_name_zh(bldg, act, real_gd) == town_activity_name_zh(act, real_gd) == zh

    # Data-driven role sets (zero hardcoded tables)
    roles = derive_role_class_sets(real_gd)
    assert roles["main_healer"] == {"vestal", "occultist"}
    assert roles["pure_guard"] == {"man_at_arms", "houndmaster"}
    assert len(roles["back_stun"]) == 6
    assert antiquarian_bonus_per_interaction(real_gd) == pytest.approx(625.0)
    assert trinket_sell_salvage("sun_ring", real_gd) == pytest.approx(real_gd.trinkets["sun_ring"].price * 0.15)

    # Town events: free_abbey, lock_bar_discount_tavern, embark_party_buff, idle_buff, upgrade_tag_free
    snap_ev = _snap_with_bldgs().model_copy(update={
        "town_event": TownEventRef(id="lock_bar_discount_tavern"),
        "active_free_upgrade_tags": ["building"],
    })
    ev_m = extract_town_event_modifiers(snap_ev, real_gd)
    assert "bar" in ev_m.locked_activities and ev_m.activity_cost_delta["gambling"] == pytest.approx(-0.5)
    assert ev_m.free_upgrade_tags == {"building": 1}
    h0 = HeroSnapshot(guid=1, name="英雄", hero_class="crusader", resolve_level=0, stress=80.0)
    opts_t0 = event_legal_relief_options(h0, snap_ev, real_gd, ev_m, t=0)
    assert all(a != "bar" for _, a, _ in opts_t0)
    gambling_t0 = next(c for _, a, c in opts_t0 if a == "gambling")
    assert gambling_t0 == 625  # 1250 * 0.5 at t=0
    assert effective_activity_cost(1250, "gambling", 1, ev_m) == 1250  # t=1 unaffected

    # Nomad trinket price NEVER double-discounted
    nt = NomadTrinket(id="sun_ring", name_zh="太阳戒指", rarity="rare", price=7500)
    assert nomad_trinket_buy_price(nt) == 7500
    assert weekly_passive_income_params(snap_ev, real_gd) == (0, 0)

    # Discount step captures Lv2->Lv3 multiplier jump
    steps = discount_step_gold_for_action(
        "sanitarium_quirk", _snap_with_bldgs(), real_gd,
        resolve_levels_by_t={0: 2, 1: 3, 2: 3}, is_locked=True,
    )
    assert steps[0] == 500 and steps[1] == 700  # 500*1.0 vs 500*1.4

    # What-if conflict attribution raises WhatIfConflictError with clear Chinese reason
    tight_prob = EconProblem(
        name="冲突测试", gold_start=500, l_floor=1200,
        routes=[RouteEconCandidate(route_id="r:0", provision_gold=0, expected_raw_inflow=2000.0)],
        actions=[CandidateAction(action_id="nomad_trinket:sun_ring", kind="nomad_trinket", title_zh="太阳戒指", allowed_weeks=(0,), cost_gold_by_t={0: 12000})],
    )
    with pytest.raises(WhatIfConflictError) as exc_info:
        solve_economy(tight_prob, real_gd.heirloom_exchanges, constraints=ScenarioConstraints(pin_actions=["nomad_trinket:sun_ring"]))
    assert "超出当前可用" in exc_info.value.message and exc_info.value.conflicts


def test_snapshot_builder_deadline_level_cliff_and_route_unlock_linkage(real_gd: GameData) -> None:
    """Verify build_economic_problem_from_snapshot, Stygian deadline kappa, level cliff, and y_r <= x_unlock."""
    lv2_crusader = HeroSnapshot(guid=1, name="雷纳德", hero_class="crusader", resolve_level=2, resolve_xp=12, xp_to_next=2, stress=20.0, selected_combat_skills=["smite"], unlocked_combat_skills=["smite"])
    fodder = HeroSnapshot(guid=2, name="炮灰", hero_class="highwayman", resolve_level=0, stress=95.0, affliction_type_id="abusive", quirks=[HeroQuirk(id="kleptomaniac", is_locked=True)])
    dead_heroes = [HeroSnapshot(guid=100 + i, name=f"阵亡{i}", hero_class="leper", status="dead") for i in range(9)]
    quest = QuestSnapshot(index=0, id="q_crypts_1", dungeon="crypts", difficulty=1, length=1, resolve_xp=3, rewards=QuestRewards(gold=3500))
    snap = _snap_with_bldgs(gold=6000, mode="stygian", week=78).model_copy(update={
        "wallet": Wallet(gold=6000, bust=4, portrait=4, deed=4, crest=10),
        "roster": [lv2_crusader, fodder, *dead_heroes],
        "quests": [quest],
        "town_event": TownEventRef(id="embark_party_buff_crypts_buff"),
    })
    w_rem, d_rem, kappa, dl_warns = compute_campaign_deadline_state(snap, real_gd)
    assert w_rem == 8.0 and d_rem == 3 and kappa == pytest.approx(1.0 + 2.0 / 3.0)
    assert any(w.code == "DEADLINE_RISK" and w.severity == "danger" for w in dl_warns)

    cliff_c, cliff_w = estimate_level_cliff(quest, [lv2_crusader], snap, real_gd)
    assert cliff_c > 0.0 and cliff_w is not None and cliff_w.code == "LEVEL_CLIFF_RISK"

    # Repair cost: fodder = 0 unless in keep_heroes!
    rep_fodder = estimate_route_repair_cost([fodder], {2: 95.0}, {2: 0.9}, {2: 0.1}, set(), snap, real_gd)
    rep_kept = estimate_route_repair_cost([fodder], {2: 95.0}, {2: 0.9}, {2: 0.1}, {2}, snap, real_gd)
    assert rep_fodder == 0.0 and rep_kept > 500.0
    inflow_base = estimate_route_raw_inflow(quest, [lv2_crusader], 85.0, 0.0, real_gd)
    inflow_dim = estimate_route_raw_inflow(quest, [lv2_crusader], 35.0, 0.0, real_gd)
    antiq = HeroSnapshot(guid=3, name="古董商", hero_class="antiquarian", resolve_level=1)
    inflow_antiq = estimate_route_raw_inflow(quest, [lv2_crusader, antiq], 85.0, 0.0, real_gd)
    klepto_hero = HeroSnapshot(guid=4, name="贪财", hero_class="crusader", resolve_level=1, quirks=[HeroQuirk(id="kleptomaniac")])
    inflow_klepto = estimate_route_raw_inflow(quest, [klepto_hero], 85.0, 0.0, real_gd)
    assert inflow_base > quest.rewards.gold
    assert inflow_dim > inflow_base
    assert inflow_antiq > inflow_base + 3000.0
    assert inflow_klepto < inflow_base
    assert hero_keep_net_value(fodder, snap, real_gd) < 0.0

    # Snapshot problem builder + required_unlock_action_ids linkage y_r <= x_{unlock,0}
    routes = [
        RouteEconCandidate(route_id="r:unlock", quest_index=0, provision_gold=1000, expected_raw_inflow=7000.0, party_guids=(1,), required_unlock_action_ids=("unlock_skill:1:holy_lance",)),
        RouteEconCandidate(route_id="r:basic", quest_index=1, provision_gold=1000, expected_raw_inflow=3000.0, party_guids=(1,)),
    ]
    prob = build_economic_problem_from_snapshot(snap, real_gd, routes)
    res = solve_economy(prob, real_gd.heirloom_exchanges)
    assert res.selected_route_id == "r:unlock"
    assert "unlock_skill:1:holy_lance" in res.selected_actions_by_t[0]
    assert any(w.code == "DEADLINE_RISK" for w in res.warnings)

    # Free building voucher waives heirloom cost at t=0 (0 heirlooms -> building still succeeds!)
    c_num = real_gd.building_upgrades["stage_coach.numrecruits"].tiers[0].costs
    free_bldg_prob = EconProblem(
        name="免费建筑券测试", gold_start=5000, heirlooms_start={"bust": 0, "portrait": 0, "deed": 0, "crest": 0},
        l_floor=1200, free_tags_t0={"building": 1},
        routes=[RouteEconCandidate(route_id="r:0", provision_gold=1000, expected_raw_inflow=4000.0)],
        actions=[CandidateAction(action_id="building_upgrade:stage_coach.numrecruits:a", kind="building_upgrade", title_zh="免单马车网络", allowed_weeks=(0,), cost_resources=dict(c_num), ev_once_by_t={0: 900.0}, ev_per_wk_by_t={0: 260.0}, eff_weeks=12.0, free_tag="building")],
    )
    free_res = solve_economy(free_bldg_prob, real_gd.heirloom_exchanges)
    assert "building_upgrade:stage_coach.numrecruits:a" in free_res.selected_actions_by_t[0]

    # When required unlock action is unavailable at t=0, route is blocked (never selected without unlock)
    blocked_prob = EconProblem(
        name="未解锁技能路线阻塞测试", gold_start=5000, l_floor=1200,
        routes=[
            RouteEconCandidate(route_id="r:needs_locked", provision_gold=1000, expected_raw_inflow=9000.0, required_unlock_action_ids=("unlock_skill:1:holy_lance",)),
            RouteEconCandidate(route_id="r:safe", provision_gold=1000, expected_raw_inflow=4000.0),
        ],
        actions=[],
    )
    blocked_res = solve_economy(blocked_prob, real_gd.heirloom_exchanges)
    assert blocked_res.selected_route_id == "r:safe"


def test_2hop_heirloom_rounding_merged_hypo_and_free_building_voucher_closure(real_gd: GameData) -> None:
    """R1-01/R2-01/R4-03/R1-06/R2-07(3): lossless 2-hop rounding, merged hypo, conflict attribution, free voucher."""
    # Case 1: 1 portrait -> 3 crest -> 1 deed (building consumes ONLY deeds, zero crests!)
    p_port = EconProblem(
        name="2hop_portrait_only_deed", gold_start=8000,
        heirlooms_start={"bust": 0, "portrait": 1, "deed": 0, "crest": 0},
        l_floor=1200,
        routes=[RouteEconCandidate(route_id="r:0", provision_gold=1000, expected_raw_inflow=5000.0)],
        actions=[CandidateAction(
            action_id="building_upgrade:stage_coach.rostersize:a", kind="building_upgrade",
            title_zh="升兵舍(仅地契)", allowed_weeks=(0,), cost_resources={"deed": 1},
            ev_once_by_t={0: 1500.0}, ev_per_wk_by_t={0: 300.0}, eff_weeks=12.0,
            metadata={"building": "stage_coach", "tree": "rostersize", "min_level": 1},
        )],
    )
    res_p = solve_economy(p_port, real_gd.heirloom_exchanges)
    assert "building_upgrade:stage_coach.rostersize:a" in res_p.selected_actions_by_t[0]
    assert res_p.solve_ms < 20.0
    assert {("portrait", "crest", 1), ("crest", "deed", 1)} <= set(_ex_tuples(res_p, 0))
    # Relay hop (portrait -> crest) inherits downstream building upgrade so green tick never regresses!
    hop1 = next(e for e in res_p.exchanges_by_t[0] if e.from_type == "portrait" and e.to_type == "crest")
    assert len(hop1.dependent_upgrades) == 1
    assert hop1.dependent_upgrades[0].building == "stage_coach" and hop1.dependent_upgrades[0].tree == "rostersize"
    assert hop1.target_to_amount == 3

    # Case 2: 2 bust -> 3 crest -> 1 deed + What-if pin_actions succeeds (no false INFEASIBLE)
    p_bust = p_port.model_copy(update={"heirlooms_start": {"bust": 2, "portrait": 0, "deed": 0, "crest": 0}})
    res_b = solve_economy(
        p_bust, real_gd.heirloom_exchanges,
        constraints=ScenarioConstraints(pin_actions=["building_upgrade:stage_coach.rostersize:a"]),
    )
    assert "building_upgrade:stage_coach.rostersize:a" in res_b.selected_actions_by_t[0]
    assert {("bust", "crest", 1), ("crest", "deed", 1)} <= set(_ex_tuples(res_b, 0))

    # Case 3: Duplicate hypothetical_exchanges (from_type, to_type) are SUMMED (not overwritten)
    p_hypo = EconProblem(
        name="merged_hypo", gold_start=8000,
        heirlooms_start={"bust": 6, "portrait": 0, "deed": 0, "crest": 0}, l_floor=1200,
        routes=[RouteEconCandidate(route_id="r:0", provision_gold=1000, expected_raw_inflow=5000.0)],
        hypothetical_exchanges=(("bust", "deed", 1), ("bust", "deed", 1)),
    )
    res_h = solve_economy(p_hypo, real_gd.heirloom_exchanges)
    assert ("bust", "deed", 2) in _ex_tuples(res_h, 0)

    # Case 4: Over-inventory hypothetical_exchanges raises clear Chinese conflict attribution
    with pytest.raises(WhatIfConflictError) as exc_hypo:
        solve_economy(
            p_hypo.model_copy(update={"heirlooms_start": {"bust": 2, "portrait": 0, "deed": 0, "crest": 0}, "hypothetical_exchanges": ()}),
            real_gd.heirloom_exchanges,
            constraints=ScenarioConstraints(hypothetical_exchanges=[
                HypotheticalExchange(from_type="bust", to_type="deed", count=2),
                HypotheticalExchange(from_type="bust", to_type="deed", count=1),
            ]),
        )
    assert "传家宝" in exc_hypo.value.message and "库存" in exc_hypo.value.message

    # Case 5: Free building voucher excluded from ExchangeHeirloom.dependent_upgrades & reported in t0_free_actions
    p_free = EconProblem(
        name="free_voucher_excl", gold_start=10000,
        heirlooms_start={"bust": 3, "portrait": 0, "deed": 2, "crest": 10},
        l_floor=1200, free_tags_t0={"building": 1},
        routes=[RouteEconCandidate(route_id="r:0", provision_gold=1000, expected_raw_inflow=5000.0)],
        actions=[
            CandidateAction(
                action_id="building_upgrade:blacksmith.weapon:a", kind="building_upgrade", title_zh="免单武器锻造",
                allowed_weeks=(0,), cost_resources={"deed": 6, "crest": 8}, ev_once_by_t={0: 2000.0},
                ev_per_wk_by_t={0: 400.0}, eff_weeks=12.0, free_tag="building",
                metadata={"building": "blacksmith", "tree": "weapon", "min_level": 1},
            ),
            CandidateAction(
                action_id="building_upgrade:stage_coach.rostersize:a", kind="building_upgrade", title_zh="付费升兵舍",
                allowed_weeks=(0,), cost_resources={"deed": 4, "crest": 4}, ev_once_by_t={0: 1400.0},
                ev_per_wk_by_t={0: 300.0}, eff_weeks=12.0, free_tag="building",
                metadata={"building": "stage_coach", "tree": "rostersize", "min_level": 1},
            ),
        ],
    )
    res_f = solve_economy(p_free, real_gd.heirloom_exchanges)
    assert res_f.t0_free_actions == ["building_upgrade:blacksmith.weapon:a"]
    deed_ex = next(e for e in res_f.exchanges_by_t[0] if e.to_type == "deed")
    assert [(d.building, d.tree) for d in deed_ex.dependent_upgrades] == [("stage_coach", "rostersize")]
    assert deed_ex.target_to_amount == 4


def test_relief_full_beds_no_paralysis_no_klepto_tavern_hijack_and_whatif_ban_semantics(real_gd: GameData) -> None:
    """R1-02/R3-01/R6-05/R6-07: full cheap beds never paralyze, sanitarium beats tavern for klepto, bans work."""
    # Case 1: meditation & bar are full (staffed), 3 afflicted keepers must still all get t=0 relief!
    snap_full = _snap_with_bldgs(gold=20000).model_copy(update={
        "roster": [
            HeroSnapshot(guid=1, name="占回廊", hero_class="leper", resolve_level=2, status="staffed", building_name="abbey", activity_id="meditation"),
            HeroSnapshot(guid=2, name="占吧台", hero_class="leper", resolve_level=2, status="staffed", building_name="tavern", activity_id="bar"),
            HeroSnapshot(guid=11, name="折磨主力甲", hero_class="crusader", resolve_level=3, stress=115.0, affliction_type_id="abusive"),
            HeroSnapshot(guid=12, name="折磨主力乙", hero_class="highwayman", resolve_level=3, stress=110.0, affliction_type_id="fearful"),
            HeroSnapshot(guid=13, name="折磨主力丙", hero_class="vestal", resolve_level=3, stress=120.0, affliction_type_id="paranoid"),
            HeroSnapshot(guid=21, name="健康1", hero_class="hellion", resolve_level=2, stress=0.0),
            HeroSnapshot(guid=22, name="健康2", hero_class="man_at_arms", resolve_level=2, stress=0.0),
            HeroSnapshot(guid=23, name="健康3", hero_class="plague_doctor", resolve_level=2, stress=0.0),
            HeroSnapshot(guid=24, name="健康4", hero_class="occultist", resolve_level=2, stress=0.0),
        ],
        "quests": [QuestSnapshot(index=0, id="q1", dungeon="crypts", difficulty=1, length=1, rewards=QuestRewards(gold=3500))],
    })
    prob_full = build_economic_problem_from_snapshot(
        snap_full, real_gd, [RouteEconCandidate(route_id="r:0", party_guids=(21, 22, 23, 24), provision_gold=1200, expected_raw_inflow=5000.0)]
    )
    res_full = solve_economy(prob_full, real_gd.heirloom_exchanges)
    rel_t0 = [a for a in res_full.selected_actions_by_t[0] if a.startswith("stress_relief:")]
    assert {int(a.split(":")[1]) for a in rel_t0} == {11, 12, 13}
    assert all(not a.endswith((":meditation", ":bar")) for a in rel_t0)

    # Case 2: R6-05 klepto + stress=68 with sanitarium unlocked -> sanitarium t=0 (NOT tavern!)
    snap_klep = _snap_with_bldgs(gold=14000).model_copy(update={
        "roster": [
            HeroSnapshot(
                guid=1, name="雷纳德", hero_class="crusader", resolve_level=1, stress=68.0,
                quirks=[HeroQuirk(id="warrior_of_light", is_positive=True), HeroQuirk(id="kleptomaniac", is_positive=False, is_locked=False)],
            ),
            HeroSnapshot(guid=2, name="迪斯马", hero_class="highwayman", resolve_level=1, stress=10.0),
            HeroSnapshot(guid=3, name="修女", hero_class="vestal", resolve_level=1, stress=10.0),
            HeroSnapshot(guid=4, name="瘟疫", hero_class="plague_doctor", resolve_level=1, stress=10.0),
            HeroSnapshot(guid=5, name="恶女", hero_class="hellion", resolve_level=1, stress=10.0),
        ],
        "quests": [QuestSnapshot(index=0, id="q1", dungeon="crypts", difficulty=1, length=1, rewards=QuestRewards(gold=3500))],
    })
    prob_klep = build_economic_problem_from_snapshot(
        snap_klep, real_gd, [RouteEconCandidate(route_id="r:0", party_guids=(2, 3, 4, 5), provision_gold=1200, expected_raw_inflow=5000.0)]
    )
    res_klep = solve_economy(prob_klep, real_gd.heirloom_exchanges)
    assert "sanitarium_quirk:1:kleptomaniac" in res_klep.selected_actions_by_t[0]
    assert not any(a.startswith("stress_relief:1:") for a in res_klep.selected_actions_by_t[0])

    # Case 3: R6-07 banning one stress_relief room prevents room-hopping for same hero, unless pinned elsewhere
    first_rel = next(a for a in rel_t0 if a.startswith("stress_relief:11:"))
    res_ban = solve_economy(
        prob_full, real_gd.heirloom_exchanges,
        constraints=ScenarioConstraints(ban_actions=[first_rel, "equip_trinket:21:sun_ring", "nonexistent_act:999"]),
    )
    assert not any(a.startswith("stress_relief:11:") for a in res_ban.selected_actions_by_t[0])
    warn_codes = {w.code for w in res_ban.warnings}
    assert {"UNSUPPORTED_BAN_ACTION", "UNKNOWN_BAN_ACTION"} <= warn_codes

    # Exchange ban blocks t=0 exchange
    p_ex = EconProblem(
        name="ban_ex", gold_start=8000, heirlooms_start={"bust": 3, "portrait": 0, "deed": 0, "crest": 0}, l_floor=1200,
        routes=[RouteEconCandidate(route_id="r:0", provision_gold=1000, expected_raw_inflow=5000.0)],
        actions=[CandidateAction(
            action_id="building_upgrade:stage_coach.rostersize:a", kind="building_upgrade", title_zh="升兵舍",
            allowed_weeks=(0,), cost_resources={"deed": 2}, ev_once_by_t={0: 2000.0}, eff_weeks=12.0,
        )],
    )
    res_ex_ban = solve_economy(p_ex, real_gd.heirloom_exchanges, constraints=ScenarioConstraints(ban_actions=["exchange_heirloom:bust:deed"]))
    assert ("bust", "deed", 1) not in _ex_tuples(res_ex_ban, 0)


def test_late_game_lv5_scaling_darkness_single_tier_fodder_dismiss_and_nkeep_parity(real_gd: GameData) -> None:
    """R6-02/R2-03/R1-03/R2-06/R3-02: DD1 Lv5 gear+skills, darkness single-tier, fodder dismiss, N_keep single source."""
    # R2-03: darkness_bonuses mutually-exclusive single-tier lookup (no reversal, no multi-tier sum)
    assert darkness_bonus_draws(real_gd, "battle", 85.0) == pytest.approx(0.0)
    assert darkness_bonus_draws(real_gd, "battle", 60.0) == pytest.approx(0.25)
    assert darkness_bonus_draws(real_gd, "battle", 35.0) == pytest.approx(0.50)
    assert darkness_bonus_draws(real_gd, "battle", 10.0) == pytest.approx(0.75)
    assert darkness_bonus_draws(real_gd, "battle", 0.0) == pytest.approx(1.50)
    q_crypt = QuestSnapshot(index=0, id="q1", dungeon="crypts", difficulty=1, length=2, rewards=QuestRewards(gold=4500))
    party1 = [HeroSnapshot(guid=1, name="十字军", hero_class="crusader", resolve_level=1)]
    in_rad = estimate_route_raw_inflow(q_crypt, party1, 85.0, 0.0, real_gd)
    in_dim = estimate_route_raw_inflow(q_crypt, party1, 35.0, 0.0, real_gd)
    in_dark = estimate_route_raw_inflow(q_crypt, party1, 0.0, 0.0, real_gd)
    assert in_rad < in_dim < in_dark
    assert (in_dark - in_rad) < 2500.0  # No 2x inflated multi-tier sum

    # R6-02: DPS weapon EV strictly exceeds support (vestal/plague_doctor); Week 45 55k DD1 upgrades Lv5 armour & skills
    w_hel = sum(weapon_upgrade_weekly_ev("hellion", 3, 4, real_gd, max_quest_diff=6, hero_reset_val=18000.0))
    w_lep = sum(weapon_upgrade_weekly_ev("leper", 3, 4, real_gd, max_quest_diff=6, hero_reset_val=18000.0))
    w_cru = sum(weapon_upgrade_weekly_ev("crusader", 3, 4, real_gd, max_quest_diff=6, hero_reset_val=18000.0))
    w_pd = sum(weapon_upgrade_weekly_ev("plague_doctor", 3, 4, real_gd, max_quest_diff=6, hero_reset_val=18000.0))
    w_ves = sum(weapon_upgrade_weekly_ev("vestal", 3, 4, real_gd, max_quest_diff=6, hero_reset_val=18000.0))
    assert min(w_hel, w_lep, w_cru) > w_pd > w_ves
    assert sum(skill_upgrade_weekly_ev("vestal", "divine_grace", 3, 4, real_gd, max_quest_diff=6, hero_reset_val=18000.0)) * 12.0 > 2500.0

    bldgs_max = [
        BuildingSnapshot(id="stage_coach", unlocked=True, upgrades={"numrecruits": 4, "rostersize": 5}),
        BuildingSnapshot(id="abbey", unlocked=True, upgrades={"meditation": 3, "prayer": 3, "flagellation": 3}),
        BuildingSnapshot(id="tavern", unlocked=True, upgrades={"bar": 3, "gambling": 3, "brothel": 3}),
        BuildingSnapshot(id="blacksmith", unlocked=True, upgrades={"cost": 5, "weapon": 4, "armour": 4}),
        BuildingSnapshot(id="guild", unlocked=True, upgrades={"cost": 5, "skill_levels": 4}),
        BuildingSnapshot(id="sanitarium", unlocked=True, upgrades={"cost": 3, "slots": 4, "disease_quirk_cost": 3}),
        BuildingSnapshot(id="camping_trainer", unlocked=True, upgrades={"cost": 3}),
        BuildingSnapshot(id="nomad_wagon", unlocked=True, upgrades={"cost": 3, "numitems": 3}),
    ]
    dd_roster = [
        HeroSnapshot(
            guid=1, name="恶女", hero_class="hellion", resolve_level=6, weapon_rank=3, armour_rank=3,
            unlocked_combat_skills=["wicked_hack", "iron_swan", "if_it_bleeds", "adrenaline_rush"],
            selected_combat_skills=["wicked_hack", "iron_swan", "if_it_bleeds", "adrenaline_rush"],
            combat_skill_levels={"wicked_hack": 3, "iron_swan": 3, "if_it_bleeds": 3, "adrenaline_rush": 3},
        ),
        HeroSnapshot(
            guid=2, name="十字军", hero_class="crusader", resolve_level=6, weapon_rank=3, armour_rank=3,
            unlocked_combat_skills=["smite", "holy_lance", "stunning_blow", "inspiring_cry"],
            selected_combat_skills=["smite", "holy_lance", "stunning_blow", "inspiring_cry"],
            combat_skill_levels={"smite": 3, "holy_lance": 3, "stunning_blow": 3, "inspiring_cry": 3},
        ),
        HeroSnapshot(
            guid=3, name="修女", hero_class="vestal", resolve_level=6, weapon_rank=3, armour_rank=3,
            unlocked_combat_skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"],
            selected_combat_skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"],
            combat_skill_levels={"divine_grace": 3, "gods_comfort": 3, "dazzling_light": 3, "judgement": 3},
        ),
        HeroSnapshot(
            guid=4, name="瘟疫", hero_class="plague_doctor", resolve_level=6, weapon_rank=3, armour_rank=3,
            unlocked_combat_skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"],
            selected_combat_skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"],
            combat_skill_levels={"blinding_gas": 3, "plague_grenade": 3, "noxious_blast": 3, "battlefield_medicine": 3},
        ),
    ]
    snap_dd = SaveSnapshot(
        week=45, game_mode="base", wallet=Wallet(gold=55000, bust=40, portrait=40, deed=40, crest=100),
        buildings=bldgs_max, roster=dd_roster,
        quests=[QuestSnapshot(index=0, id="plot_darkest_dungeon_1", dungeon="darkestdungeon", difficulty=6, length=2, rewards=QuestRewards(gold=15000))],
    )
    prob_dd = build_economic_problem_from_snapshot(
        snap_dd, real_gd, [RouteEconCandidate(route_id="r:dd1", party_guids=(1, 2, 3, 4), provision_gold=3500, expected_raw_inflow=18000.0)]
    )
    res_dd = solve_economy(prob_dd, real_gd.heirloom_exchanges)
    t0_dd = set(res_dd.selected_actions_by_t[0])
    assert sum(1 for a in t0_dd if a.startswith("upgrade_armour:")) == 4
    assert sum(1 for a in t0_dd if a.startswith("upgrade_skill:")) >= 12
    assert {"upgrade_weapon:1:4", "upgrade_weapon:2:4"} <= t0_dd
    assert "upgrade_weapon:3:4" not in t0_dd  # Vestal Lv5 weapon not forced over DPS
    # R6-09: anti-ambush camping unlock capped to 1 per primary party (no duplicate unlocks)
    assert sum(1 for a in t0_dd if a.startswith("unlock_camp_skill:")) <= 1

    # R1-03: Dismissible garbage Lv1 hero gets NO upgrade actions & is cleanly dismissed
    fodder_lv1 = HeroSnapshot(
        guid=9, name="垃圾一级", hero_class="highwayman", resolve_level=1, stress=110.0, affliction_type_id="abusive",
        unlocked_combat_skills=["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"],
        selected_combat_skills=["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"],
        quirks=[HeroQuirk(id="kleptomaniac", is_positive=False, is_locked=True), HeroQuirk(id="tapeworm", is_disease=True)],
    )
    snap_fod = _snap_with_bldgs(gold=15000).model_copy(update={
        "roster": [
            fodder_lv1,
            HeroSnapshot(guid=1, name="主1", hero_class="crusader", resolve_level=2),
            HeroSnapshot(guid=2, name="主2", hero_class="highwayman", resolve_level=2),
            HeroSnapshot(guid=3, name="主3", hero_class="vestal", resolve_level=2),
            HeroSnapshot(guid=4, name="主4", hero_class="plague_doctor", resolve_level=2),
            HeroSnapshot(guid=5, name="主5", hero_class="hellion", resolve_level=2),
            HeroSnapshot(guid=6, name="主6", hero_class="man_at_arms", resolve_level=2),
        ],
        "quests": [QuestSnapshot(index=0, id="q1", dungeon="crypts", difficulty=1, length=1, rewards=QuestRewards(gold=3500))],
    })
    prob_fod = build_economic_problem_from_snapshot(
        snap_fod, real_gd, [RouteEconCandidate(route_id="r:0", party_guids=(1, 2, 3, 4), provision_gold=1200, expected_raw_inflow=5000.0)]
    )
    assert not [a for a in prob_fod.actions if a.hero_guid == 9 and a.kind.startswith(("upgrade_", "unlock_camp"))]
    res_fod = solve_economy(prob_fod, real_gd.heirloom_exchanges)
    assert "dismiss:9" in res_fod.selected_actions_by_t[0]

    # R2-06 & R3-02: Single-source N_keep / V_restock_wait exact parity (free_sanitarium + dud_hitter + dynamic tier_drop + living n_min)
    h_dud = HeroSnapshot(guid=50, name="哑弹", hero_class="crusader", resolve_level=1, stress=10.0, quirks=[HeroQuirk(id="dud_hitter", is_positive=False)])
    snap_norm = snap_fod.model_copy(update={"roster": [*snap_fod.roster, h_dud]})
    snap_free_san = snap_norm.model_copy(update={"town_event": TownEventRef(id="free_sanitarium")})
    assert hero_keep_net_value(h_dud, snap_norm, real_gd) == pytest.approx(assess_hero_investment(h_dud, snap_norm, real_gd).n_keep)
    assert hero_keep_net_value(h_dud, snap_free_san, real_gd) == pytest.approx(assess_hero_investment(h_dud, snap_free_san, real_gd).n_keep)
    assert assess_hero_investment(h_dud, snap_free_san, real_gd).total_fix_cost == 0
    assert assess_hero_investment(h_dud, snap_norm, real_gd).total_fix_cost == 1500
    # n_min anchored to living count (10 living + 4 coach must stay n_min=1, not n_min=2!)
    ten_living = [HeroSnapshot(guid=i, name=f"H{i}", hero_class="crusader", resolve_level=1) for i in range(1, 10)] + [
        HeroSnapshot(guid=10, name="唯一修女", hero_class="vestal", resolve_level=1),
        HeroSnapshot(guid=11, name="替补神秘", hero_class="occultist", resolve_level=1),
    ]
    four_coach = [HeroSnapshot(guid=20 + i, name=f"C{i}", hero_class="highwayman", resolve_level=0) for i in range(4)]
    snap_11 = snap_fod.model_copy(update={"roster": ten_living, "stage_coach_recruits": four_coach})
    assert compute_restock_wait_value(ten_living[-2], snap_11, real_gd) == 0.0
    # Dynamic tier_drop reflects quest reward spread and stays clamped in [400, 1200]
    td_wide = compute_tier_drop_weekly(
        snap_fod.model_copy(update={"quests": [
            QuestSnapshot(index=0, id="q_low", dungeon="crypts", difficulty=1, length=1, rewards=QuestRewards(gold=2000)),
            QuestSnapshot(index=1, id="q_hi", dungeon="crypts", difficulty=5, length=3, rewards=QuestRewards(gold=12000)),
        ]}),
        real_gd,
    )
    td_narrow = compute_tier_drop_weekly(
        snap_fod.model_copy(update={"quests": [
            QuestSnapshot(index=0, id="q1", dungeon="crypts", difficulty=1, length=1, rewards=QuestRewards(gold=3000)),
            QuestSnapshot(index=1, id="q2", dungeon="crypts", difficulty=1, length=1, rewards=QuestRewards(gold=3200)),
        ]}),
        real_gd,
    )
    assert 400.0 <= td_narrow < td_wide <= 1200.0


def test_deferred_filtering_starter_isolation_determinism_model_invalid_and_instance_cache(real_gd: GameData) -> None:
    """R5-06/R6-09/R4-07/R1-12: clean deferred_or_skipped, roster cap EV, determinism, MODEL_INVALID, 28-hero speed."""
    # R5-06: Week 3 locked sanitarium & expensive ordinary Nomad trinkets silently filtered out of deferred_or_skipped
    snap_w3 = SaveSnapshot(
        week=3, total_quests_finished=2, wallet=Wallet(gold=11065, bust=10, portrait=10, deed=10, crest=24),
        buildings=[
            BuildingSnapshot(id="stage_coach", unlocked=True), BuildingSnapshot(id="abbey", unlocked=True),
            BuildingSnapshot(id="tavern", unlocked=True), BuildingSnapshot(id="nomad_wagon", unlocked=True),
            BuildingSnapshot(id="blacksmith", unlocked=False), BuildingSnapshot(id="guild", unlocked=False),
            BuildingSnapshot(id="sanitarium", unlocked=False),
        ],
        roster=[
            HeroSnapshot(guid=1, name="Reynauld", hero_class="crusader", resolve_level=1, stress=84.0,
                         quirks=[HeroQuirk(id="warrior_of_light", is_positive=True), HeroQuirk(id="god_fearing"), HeroQuirk(id="kleptomaniac")]),
            HeroSnapshot(guid=2, name="Dismas", hero_class="highwayman", resolve_level=1, stress=42.0),
            HeroSnapshot(guid=7, name="昆切尔布斯", hero_class="plague_doctor", resolve_level=1, stress=94.0, affliction_type_id="abusive"),
            HeroSnapshot(guid=8, name="莫尼特", hero_class="vestal", resolve_level=1, stress=91.0),
        ],
        trinket_storage=[StorageTrinket(id="blight_charm", count=1)],
        nomad_wagon_trinkets=[NomadTrinket(id="blight_amulet", price=10000), NomadTrinket(id="youth_chalice", price=10000)],
        quests=[QuestSnapshot(index=1, id="q1", dungeon="crypts", difficulty=1, length=1, rewards=QuestRewards(gold=3000))],
    )
    prob_w3 = build_economic_problem_from_snapshot(
        snap_w3, real_gd, [RouteEconCandidate(route_id="r:1", party_guids=(2, 8), provision_gold=1400, expected_raw_inflow=5200.0)]
    )
    res_w3 = solve_economy(prob_w3, real_gd.heirloom_exchanges)
    assert not any(d.action_id.startswith("sanitarium_quirk:") for d in res_w3.deferred_or_skipped)
    assert not any(d.action_id in ("nomad_trinket:blight_amulet", "nomad_trinket:youth_chalice") for d in res_w3.deferred_or_skipped)
    assert not any(a.decision == "skip_budget_focus" for a in res_w3.nomad_trinket_advice)
    assert "stress_relief:1:abbey:prayer" in res_w3.selected_actions_by_t[0]
    assert "stress_relief:7:abbey:meditation" in res_w3.selected_actions_by_t[0]

    # R6-09: Duplicate trash Nomad items stay in nomad_trinket_advice only and NEVER crowd out deferred_or_skipped
    p_dup = EconProblem(
        name="dup_nomad_priority", gold_start=12000, heirlooms_start={"bust": 0, "portrait": 0, "deed": 1, "crest": 10},
        l_floor=1200, discount_tree_actions={"blacksmith.cost": ("building_upgrade:blacksmith.cost:b",)},
        routes=[RouteEconCandidate(route_id="r:0", provision_gold=1400, expected_raw_inflow=5200.0, expected_heirloom_inflow={"deed": 4})],
        actions=[
            *[CandidateAction(
                action_id=f"nomad_trinket:dup_{i}", kind="nomad_trinket", title_zh=f"重复装#{i}",
                allowed_weeks=(0,), cost_gold_by_t={0: 8000}, ev_per_wk_by_t={0: 0.0}, eff_weeks=12.0,
                is_notable=False, metadata={"trinket_id": f"dup_{i}", "is_duplicate": True},
            ) for i in range(4)],
            CandidateAction(
                action_id="building_upgrade:blacksmith.cost:b", kind="building_upgrade", title_zh="升煅炉",
                cost_resources={"deed": 5, "crest": 8}, ev_per_wk_by_t={0: 420.0, 1: 420.0, 2: 420.0}, eff_weeks=12.0,
            ),
            CandidateAction(
                action_id="upgrade_weapon:2:4", kind="upgrade_weapon", title_zh="板凳升Lv5武器",
                cost_gold_by_t={0: 5400, 1: 5400, 2: 5400}, ev_per_wk_by_t={0: 680.0, 1: 680.0, 2: 680.0},
                eff_weeks=12.0, immediate_benefit=False, hero_guid=2, discount_tree_id="blacksmith.cost",
                discount_step_gold_by_t={0: 600, 1: 600, 2: 600}, is_notable=True,
            ),
        ],
    )
    res_dup = solve_economy(p_dup, real_gd.heirloom_exchanges)
    assert len(res_dup.nomad_trinket_advice) == 4
    assert any(d.action_id == "upgrade_weapon:2:4" and d.decision == "defer_next_week" for d in res_dup.deferred_or_skipped)
    assert not any(d.action_id.startswith("nomad_trinket:dup_") for d in res_dup.deferred_or_skipped)

    # R6-09: stage_coach.rostersize EV increases near cap, and bench/high-stress heroes have immediate_benefit=False
    snap_cap_low = _snap_with_bldgs().model_copy(update={"roster": [HeroSnapshot(guid=i, name=f"H{i}", hero_class="crusader") for i in range(3)]})
    snap_cap_near = _snap_with_bldgs().model_copy(update={"roster": [HeroSnapshot(guid=i, name=f"H{i}", hero_class="crusader") for i in range(8)]})
    assert evaluate_building_upgrade_ev("stage_coach.rostersize", 1, snap_cap_near, 12.0, real_gd)[1] > evaluate_building_upgrade_ev("stage_coach.rostersize", 1, snap_cap_low, 12.0, real_gd)[1]
    acts_iso, _ = build_economic_actions_from_snapshot(
        _snap_with_bldgs(gold=20000).model_copy(update={
            "roster": [
                HeroSnapshot(guid=1, name="首发1", hero_class="crusader", resolve_level=2, stress=10.0),
                HeroSnapshot(guid=2, name="酒馆坐班", hero_class="highwayman", resolve_level=2, stress=85.0),
                HeroSnapshot(guid=3, name="次优队板凳", hero_class="hellion", resolve_level=2, stress=10.0),
            ],
            "quests": [QuestSnapshot(index=0, id="q1", dungeon="crypts", difficulty=1, length=1)],
        }),
        real_gd,
        [
            RouteEconCandidate(route_id="r:best", party_guids=(1,), provision_gold=1000, expected_raw_inflow=7000.0),
            RouteEconCandidate(route_id="r:alt", party_guids=(2, 3), provision_gold=1000, expected_raw_inflow=4000.0),
        ],
    )
    act_by_id = {a.action_id: a for a in acts_iso}
    assert act_by_id["upgrade_weapon:1:1"].immediate_benefit is True
    assert act_by_id["upgrade_weapon:2:1"].immediate_benefit is False
    assert act_by_id["upgrade_weapon:3:1"].immediate_benefit is False

    # R4-07: Determinism + MODEL_INVALID raises RuntimeError (NOT WhatIfConflictError) + gold_reserve_floor bound
    r_det1 = solve_economy(p_dup, real_gd.heirloom_exchanges, seed=42)
    r_det2 = solve_economy(p_dup, real_gd.heirloom_exchanges, seed=42)
    assert r_det1.selected_actions_by_t == r_det2.selected_actions_by_t and r_det1.objective_gold == r_det2.objective_gold
    with pytest.raises(WhatIfConflictError):
        solve_economy(p_dup, real_gd.heirloom_exchanges, constraints=ScenarioConstraints(gold_reserve_floor=10**15))
    overflow_prob = EconProblem(
        name="model_invalid_overflow", gold_start=10**18, bank_rate_bps=500, l_floor=1200,
        routes=[RouteEconCandidate(route_id="r:0", provision_gold=0, expected_raw_inflow=1000.0)],
    )
    with pytest.raises(RuntimeError, match="MODEL_INVALID"):
        solve_economy(overflow_prob, real_gd.heirloom_exchanges)

    # R1-12/R3-04/R4-05: GameData.model_copy() isolates runtime cache + 28-hero bank 5% solves < 200ms
    gd_copy = real_gd.model_copy()
    roles_a = derive_role_class_sets(real_gd)
    roles_a["main_healer"].add("fake_mutated_class")
    assert "fake_mutated_class" not in derive_role_class_sets(real_gd)["main_healer"]
    assert derive_role_class_sets(gd_copy)["main_healer"] == {"vestal", "occultist"}

    roster_28 = [
        HeroSnapshot(
            guid=i + 1, name=f"老兵{i + 1}", hero_class=("crusader", "highwayman", "vestal", "plague_doctor", "hellion", "man_at_arms", "houndmaster")[i % 7],
            resolve_level=4 if i < 16 else 2, weapon_rank=2 if i < 16 else 1, armour_rank=2 if i < 16 else 1,
            stress=82.0 if i in (10, 11, 12) else 15.0,
            unlocked_combat_skills=list(real_gd.heroes[("crusader", "highwayman", "vestal", "plague_doctor", "hellion", "man_at_arms", "houndmaster")[i % 7]].combat_skills)[:4],
            selected_combat_skills=list(real_gd.heroes[("crusader", "highwayman", "vestal", "plague_doctor", "hellion", "man_at_arms", "houndmaster")[i % 7]].combat_skills)[:4],
        )
        for i in range(28)
    ]
    snap_28 = _snap_with_bldgs(gold=65000, bs_cost=3, gld_cost=3, san_cost=2).model_copy(update={
        "wallet": Wallet(gold=65000, bust=40, portrait=40, deed=40, crest=150),
        "roster": roster_28,
        "quests": [QuestSnapshot(index=0, id="q_vet", dungeon="crypts", difficulty=3, length=2, rewards=QuestRewards(gold=8000))],
    })
    prob_28 = build_economic_problem_from_snapshot(
        snap_28, real_gd,
        [RouteEconCandidate(route_id="r:28", party_guids=(1, 2, 3, 4), provision_gold=2200, expected_raw_inflow=9500.0)],
        bank_override=(500, 0),
    )
    res_28 = solve_economy(prob_28, real_gd.heirloom_exchanges)
    assert res_28.status_name in ("OPTIMAL", "FEASIBLE") and res_28.solve_ms < SOLVE_LIMIT_MS

