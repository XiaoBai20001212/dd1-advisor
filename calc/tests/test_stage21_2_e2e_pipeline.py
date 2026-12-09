"""Stage 2.1-2 end-to-end pipeline verification suite against real gamedata.json & gamedata_calc.json.

Covers all 5 Wave 2.1-2M closing gates:
1. Real Week 3 save calibration (Pareto Top-3, Rank #1 binding, Stage Coach upgrades, zero t=0 exchange,
   #7 afflicted cure, #1 Reynauld Abbey Prayer relief, #13/#14 recruit zero conflicts, reject Nomad trash).
2. Field-by-field 0-diff parity between full `data/gamedata.json` and trimmed `data/gamedata_calc.json`
   under fixed `DD1_CALC_TIMESTAMP` across 5 scenarios (Week 3 / Swine Prince / DD2 / Terror / Abomination).
3. Real `--daemon` subprocess serial benchmark (3 warmups + 20 runs, unified 80 trials:
   pin_quest_index p95 <= 250ms, full p95 <= 450ms, plus pin_quest_index structural short-circuit).
4. Integrated WAVE2_DESIGN.md §3.4 all 6 combat/provision assertions + What-if hard constraint conflict
   attribution (`WhatIfConflictError` with Chinese reason & `--daemon` `ok: false` recovery).
5. §1.4 subtraction cleanliness (no `v2_adapter.py`, no `_classify_warning`, no dead §1.4 fallbacks).
"""

from __future__ import annotations

import ast
import json
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from dd1_calc.boss_rules import _triggers_wilbur_retaliation, detect_boss_profile
from dd1_calc.combat_expedition import simulate_expedition_crn
from dd1_calc.curio_cheatsheet import build_curio_cheatsheet
from dd1_calc.econ_models import WhatIfConflictError
from dd1_calc.engine import run_calculation
from dd1_calc.gamedata import GameData, load_gamedata
from dd1_calc.models import (
    BuildingSnapshot,
    CalcRequest,
    HeroQuirk,
    HeroSnapshot,
    NomadTrinket,
    QuestRewards,
    QuestSnapshot,
    SaveSnapshot,
    ScenarioConstraints,
    StorageTrinket,
    TownEventRef,
    Wallet,
)
from dd1_calc.optimizer_cpsat import solve_topk_parties_for_quest
from dd1_calc.provisions import SUPPLY_NAME_ZH, build_provisions, count_backpack_slots, supply_name_zh
from dd1_calc.scoring import StatDelta, delta_to_combat_value, derive_hero_context, score_quirk, score_trinket
from dd1_calc.skill_profiles import resolve_skill_capability

REPO_ROOT = Path(__file__).resolve().parents[2]
FULL_GD_PATH = REPO_ROOT / "data" / "gamedata.json"
CALC_GD_PATH = REPO_ROOT / "data" / "gamedata_calc.json"
CALC_SRC_DIR = REPO_ROOT / "calc" / "src" / "dd1_calc"


@pytest.fixture(scope="module")
def dual_gamedata() -> tuple[GameData, GameData]:
    if not FULL_GD_PATH.is_file() or not CALC_GD_PATH.is_file():
        pytest.skip("Missing real data/gamedata.json or data/gamedata_calc.json")
    gd_full, w_full = load_gamedata(str(FULL_GD_PATH))
    gd_calc, w_calc = load_gamedata(str(CALC_GD_PATH))
    assert not w_full and not w_calc
    assert gd_full.game_fingerprint == gd_calc.game_fingerprint
    expected_town_acts = {
        "town_activity_name_bar",
        "town_activity_name_brothel",
        "town_activity_name_disease_treatment",
        "town_activity_name_flagellation",
        "town_activity_name_gambling",
        "town_activity_name_meditation",
        "town_activity_name_prayer",
        "town_activity_name_treatment",
    }
    assert expected_town_acts <= set(gd_calc.localization_zh.keys()), "Missing town_activity_name_* keys in gamedata_calc.json"
    return gd_full, gd_calc


def _assert_all_fixture_skills_real(heroes: list[HeroSnapshot], gd: GameData) -> None:
    """Self-check guard (R1-10): every test hero combat & camping skill ID must exist in real GameData."""
    for h in heroes:
        hdef = gd.heroes.get(h.hero_class)
        assert hdef is not None, f"Unknown hero class: {h.hero_class}"
        for sid in (*h.selected_combat_skills, *h.unlocked_combat_skills):
            assert sid in hdef.combat_skills, f"Fabricated combat skill ID: {h.hero_class}.{sid}"
        for cid in (*h.selected_camping_skills, *h.unlocked_camping_skills):
            assert cid in gd.camping_skills, f"Fabricated camping skill ID: {cid}"


def _q(qid: str, pos: bool, locked: bool = False) -> HeroQuirk:
    return HeroQuirk(id=qid, is_positive=pos, is_locked=locked)


def _h(
    guid: int, name: str, cls: str, lv: int = 1, hp: float = 24.0, stress: float = 0.0,
    skills: list[str] | None = None, camp: list[str] | None = None,
    quirks: list[HeroQuirk] | None = None, affliction: str | None = None,
    weapon_rank: int = 0, armour_rank: int = 0, xp: int = 0,
    base_hp: float | None = None, trinkets: list[str] | None = None,
) -> HeroSnapshot:
    sk = skills or []
    cp = camp or []
    return HeroSnapshot(
        guid=guid, name=name, hero_class=cls, resolve_level=lv, resolve_xp=xp, status="available",
        hp=hp, max_hp=hp, base_max_hp=base_hp if base_hp is not None else hp, stress=stress,
        weapon_rank=weapon_rank, armour_rank=armour_rank, affliction_type_id=affliction,
        unlocked_combat_skills=sk, selected_combat_skills=sk,
        unlocked_camping_skills=cp, selected_camping_skills=cp,
        quirks=quirks or [], trinkets=trinkets or [],
    )


def _week3_real_snapshot() -> SaveSnapshot:
    """Exact Week 3 estate snapshot mirroring real profile_0 (zero hardcoded local paths)."""
    bldgs = [
        BuildingSnapshot(id="abbey", unlocked=True, upgrades={"flagellation": 0, "meditation": 0, "prayer": 0}),
        BuildingSnapshot(id="blacksmith", unlocked=False, upgrades={"armour": 0, "cost": 0, "weapon": 0}),
        BuildingSnapshot(id="camping_trainer", unlocked=False, upgrades={"cost": 0}),
        BuildingSnapshot(id="graveyard", unlocked=True, upgrades={}),
        BuildingSnapshot(id="guild", unlocked=False, upgrades={"cost": 0, "skill_levels": 0}),
        BuildingSnapshot(id="nomad_wagon", unlocked=True, upgrades={"cost": 0, "numitems": 0}),
        BuildingSnapshot(id="sanitarium", unlocked=False, upgrades={"cost": 0, "disease_quirk_cost": 0, "slots": 0}),
        BuildingSnapshot(id="stage_coach", unlocked=True, upgrades={"numrecruits": 0, "rostersize": 0, "upgraded_recruits": 0}),
        BuildingSnapshot(id="tavern", unlocked=True, upgrades={"bar": 0, "brothel": 0, "gambling": 0}),
    ]
    roster = [
        _h(2, "Dismas", "highwayman", 1, 23.0, 42.0, ["opened_vein", "take_aim", "grape_shot_blast", "pistol_shot"],
           ["first_aid", "bandits_sense", "clean_guns"],
           [_q("anemic", False), _q("hard_noggin", True), _q("known_cheat", False), _q("quick_reflexes", True), _q("weapons_haggler", True)], xp=4),
        _h(1, "Reynauld", "crusader", 1, 33.0, 84.0, ["smite", "bulwark_of_faith", "zealous_accusation", "stunning_blow"],
           ["stand_tall", "encourage", "zealous_speech"],
           [_q("god_fearing", False), _q("kleptomaniac", False), _q("slowdraw", False), _q("warrior_of_light", True)], xp=4),
        _h(8, "莫尼特", "vestal", 1, 26.4, 91.0, ["divine_grace", "mace_bash", "dazzling_light", "gods_illumination"],
           ["pep_talk", "bless", "chant"],
           [_q("last_gasp", True), _q("ruins_phobe", False), _q("warren_scrounger", True), _q("fear_of_unholy", False), _q("tough", True)], xp=2, base_hp=24.0),
        _h(7, "昆切尔布斯", "plague_doctor", 1, 19.8, 94.0, ["noxious_blast", "blinding_gas", "plague_grenade", "incision"],
           ["first_aid", "preventative_medicine", "self_medicate"],
           [_q("automatonophobia", False), _q("on_guard", True), _q("thin_blooded", False, True), _q("resolution", False), _q("stress_faster", True)],
           affliction="abusive", xp=2, base_hp=22.0),
    ]
    recruits = [
        _h(13, "帕米拉", "highwayman", 0, 23.0, 0.0, ["wicked_slice", "opened_vein", "point_blank_shot", "pistol_shot"],
           ["gallows_humor", "encourage", "bandits_sense"],
           [_q("improved_balance", True), _q("natural_swing", True), _q("weald_phobe", False)]),
        _h(14, "帕申莱", "vestal", 0, 24.0, 0.0, ["gods_hand", "divine_grace", "gods_comfort", "gods_illumination"],
           ["encourage", "pray", "sanctuary"],
           [_q("eagle_eye", True), _q("warren_scrounger", True), _q("dipsomania", False), _q("clumsy", False)]),
    ]
    quests = [
        QuestSnapshot(index=0, id="plot_darkest_dungeon_1", dungeon="darkestdungeon", difficulty=6, length=2, quest_type="kill_boss", resolve_xp=16,
                      rewards=QuestRewards(gold=15000, heirlooms={"crest": 18}, trinkets=["dd_trinket", "dd_trinket", "dd_trinket", "blasphemous_vial"])),
        QuestSnapshot(index=1, id="generated_0", dungeon="crypts", difficulty=1, length=2, quest_type="cleanse", resolve_xp=3,
                      rewards=QuestRewards(gold=4500, heirlooms={"bust": 2}, trinkets=["medics_boots"])),
        QuestSnapshot(index=2, id="generated_1", dungeon="crypts", difficulty=1, length=2, quest_type="explore", resolve_xp=3,
                      rewards=QuestRewards(gold=4500, heirlooms={"crest": 5}, trinkets=["campers_helmet"])),
        QuestSnapshot(index=3, id="generated_2", dungeon="crypts", difficulty=1, length=1, quest_type="explore", resolve_xp=2,
                      rewards=QuestRewards(gold=3000, heirlooms={"crest": 3}, trinkets=["warriors_cap"])),
        QuestSnapshot(index=4, id="generated_3", dungeon="crypts", difficulty=1, length=1, quest_type="cleanse", resolve_xp=2,
                      rewards=QuestRewards(gold=3000, heirlooms={"deed": 3}, trinkets=["speed_stone"])),
    ]
    return SaveSnapshot(
        week=3, estate_name="Week3E2E", game_mode="base", total_quests_finished=2,
        wallet=Wallet(gold=11065, bust=10, portrait=10, deed=10, crest=24),
        buildings=bldgs, roster=roster, stage_coach_recruits=recruits, quests=quests,
        trinket_storage=[StorageTrinket(id="blight_charm", count=1)],
        nomad_wagon_trinkets=[
            NomadTrinket(id="blight_amulet", price=10000),
            NomadTrinket(id="youth_chalice", price=10000),
        ],
        dungeon_levels={"crypts": 1, "weald": 0, "warrens": 0, "cove": 0},
        town_event=TownEventRef(id="arena_first", name_zh="马戏团开张"),
    )


def _midgame_buildings() -> list[BuildingSnapshot]:
    return [
        BuildingSnapshot(id="stage_coach", unlocked=True, upgrades={"numrecruits": 2, "rostersize": 4}),
        BuildingSnapshot(id="abbey", unlocked=True, upgrades={"meditation": 1, "prayer": 1}),
        BuildingSnapshot(id="tavern", unlocked=True, upgrades={"bar": 1}),
        BuildingSnapshot(id="guild", unlocked=True, upgrades={"cost": 2, "skill_levels": 4}),
        BuildingSnapshot(id="blacksmith", unlocked=True, upgrades={"cost": 2, "weapon": 4, "armour": 4}),
        BuildingSnapshot(id="sanitarium", unlocked=True, upgrades={"cost": 1, "slots": 1}),
        BuildingSnapshot(id="camping_trainer", unlocked=True, upgrades={"cost": 1}),
        BuildingSnapshot(id="nomad_wagon", unlocked=True, upgrades={"cost": 1, "numitems": 1}),
    ]


def _parity_scenarios() -> list[tuple[str, SaveSnapshot]]:
    """5 real-gamedata scenarios for full vs trimmed 0-diff parity verification."""
    swine = SaveSnapshot(
        week=18, estate_name="SwineParity", game_mode="base", total_quests_finished=15,
        wallet=Wallet(gold=18000, bust=12, portrait=12, deed=12, crest=40),
        buildings=_midgame_buildings(),
        roster=[
            _h(1, "弩手", "arbalest", 3, 35.0, 10.0, ["sniper_shot", "sniper_mark", "battlefield_bandage", "flare"], ["marching_plan", "restring_crossbow"], weapon_rank=2, armour_rank=2),
            _h(2, "修女", "vestal", 3, 34.0, 12.0, ["divine_grace", "gods_comfort", "dazzling_light", "judgement"], ["sanctuary", "pray"], weapon_rank=2, armour_rank=2),
            _h(3, "赏金", "bounty_hunter", 3, 36.0, 8.0, ["collect_bounty", "target_tag", "finish_him", "uppercut"], ["planned_takedown"], weapon_rank=2, armour_rank=2),
            _h(4, "老兵", "man_at_arms", 3, 44.0, 5.0, ["crush", "rampart", "defender", "retribution"], ["tactics", "weapons_practice"], weapon_rank=2, armour_rank=2),
            _h(5, "强盗", "highwayman", 3, 33.0, 15.0, ["wicked_slice", "pistol_shot", "duelist_advance", "point_blank_shot"], ["bandits_sense"], weapon_rank=2, armour_rank=2),
        ],
        quests=[QuestSnapshot(index=0, id="kill_boss_swine_king", dungeon="warrens", difficulty=3, length=2, quest_type="kill_boss", goal_ids=["kill_swine_king"], resolve_xp=6, rewards=QuestRewards(gold=7500, heirlooms={"portrait": 6}))],
    )
    dd2 = SaveSnapshot(
        week=48, estate_name="DD2Parity", game_mode="base", total_quests_finished=44,
        wallet=Wallet(gold=45000, bust=20, portrait=20, deed=20, crest=80),
        buildings=_midgame_buildings(),
        roster=[
            _h(1, "修女", "vestal", 6, 44.0, 0.0, ["divine_grace", "gods_comfort", "dazzling_light", "judgement"], ["sanctuary"], weapon_rank=4, armour_rank=4),
            _h(2, "训犬", "houndmaster", 6, 41.0, 0.0, ["hounds_rush", "whistle", "guard_dog", "howl"], ["hounds_watch"], weapon_rank=4, armour_rank=4),
            _h(3, "老兵", "man_at_arms", 6, 56.0, 0.0, ["crush", "rampart", "defender", "bolster"], ["tactics"], weapon_rank=4, armour_rank=4),
            _h(4, "恶女", "hellion", 6, 46.0, 0.0, ["wicked_hack", "iron_swan", "if_it_bleeds", "adrenaline_rush"], ["sharpen_spear"], weapon_rank=4, armour_rank=4),
        ],
        trinket_storage=[StorageTrinket(id="dd_trinket", count=3)],
        quests=[QuestSnapshot(index=0, id="plot_darkest_dungeon_2", dungeon="darkestdungeon", difficulty=6, length=3, quest_type="activate", resolve_xp=16, rewards=QuestRewards(gold=20000, heirlooms={"crest": 20}))],
    )
    terror = SaveSnapshot(
        week=22, estate_name="TerrorParity", game_mode="base", total_quests_finished=18,
        wallet=Wallet(gold=16000, bust=10, portrait=10, deed=10, crest=30),
        buildings=_midgame_buildings(),
        roster=[
            _h(1, "小丑", "jester", 3, 30.0, 15.0, ["dirk_stab", "harvest", "battle_ballad", "inspiring_tune"], ["every_rose"], weapon_rank=2, armour_rank=2),
            _h(2, "修女", "vestal", 3, 34.0, 18.0, ["divine_grace", "gods_comfort", "dazzling_light", "judgement"], ["sanctuary"], weapon_rank=2, armour_rank=2),
            _h(3, "瘟疫", "plague_doctor", 3, 31.0, 12.0, ["noxious_blast", "blinding_gas", "plague_grenade", "battlefield_medicine"], ["leeches"], weapon_rank=2, armour_rank=2),
            _h(4, "十字军", "crusader", 3, 45.0, 20.0, ["smite", "stunning_blow", "inspiring_cry", "holy_lance"], ["zealous_speech"], weapon_rank=2, armour_rank=2),
        ],
        quests=[QuestSnapshot(index=0, id="cove_terror_vet", dungeon="cove", difficulty=3, length=2, quest_type="explore", resolve_xp=6, rewards=QuestRewards(gold=6500, heirlooms={"crest": 8}))],
    )
    abom = SaveSnapshot(
        week=14, estate_name="AbomParity", game_mode="base", total_quests_finished=10,
        wallet=Wallet(gold=14000, bust=8, portrait=8, deed=8, crest=24),
        buildings=_midgame_buildings(),
        roster=[
            _h(1, "瘟疫", "plague_doctor", 2, 26.0, 10.0, ["noxious_blast", "blinding_gas", "plague_grenade", "battlefield_medicine"], ["leeches"], weapon_rank=1, armour_rank=1),
            _h(2, "神秘", "occultist", 2, 25.0, 8.0, ["wyrd_reconstruction", "abyssal_artillery", "hands_from_abyss", "weakening_curse"], ["unspeakable_commune"], weapon_rank=1, armour_rank=1),
            _h(3, "憎恶", "abomination", 2, 34.0, 12.0, ["transform", "manacles", "vomit", "absolution", "rake", "rage", "slam"], ["anger_management"], weapon_rank=1, armour_rank=1),
            _h(4, "恶女", "hellion", 2, 33.0, 6.0, ["wicked_hack", "iron_swan", "barbaric_yawp", "adrenaline_rush"], ["sharpen_spear"], weapon_rank=1, armour_rank=1),
        ],
        quests=[QuestSnapshot(index=0, id="warrens_abom_run", dungeon="warrens", difficulty=1, length=2, quest_type="cleanse", resolve_xp=4, rewards=QuestRewards(gold=5000, heirlooms={"portrait": 4}))],
    )
    return [("week3", _week3_real_snapshot()), ("swine", swine), ("dd2", dd2), ("terror", terror), ("abom", abom)]


def test_gate1_week3_real_save_end_to_end_calibration(dual_gamedata: tuple[GameData, GameData]) -> None:
    """Gate 1: Real Week 3 save hits exact WAVE2_DESIGN.md §2.5 calibration via pure general physics."""
    _, gd = dual_gamedata
    snap = _week3_real_snapshot()
    resp = run_calculation(CalcRequest(gamedata_path=str(CALC_GD_PATH), snapshot=snap, risk_mode="balanced"), gamedata=gd)

    # Top-3 differentiated Pareto routes (3 distinct quests + 3 distinct strategic roles)
    assert len(resp.quest_recommendations) == 3
    assert len({r.quest_index for r in resp.quest_recommendations}) == 3
    assert len({r.strategy_role for r in resp.quest_recommendations}) == 3

    # Rank #1 100% bound to checklist embark item, steady provisions, and BudgetSummary
    r1 = resp.quest_recommendations[0]
    embarks = [c for c in resp.checklist if c.matcher.kind == "embark_quest"]
    assert len(embarks) == 1 and embarks[0].matcher.quest_id == r1.quest_id
    assert embarks[0].action_id is None
    assert r1.physics_metrics.expected_provision_cost == r1.provisions.steady_plan.total_cost
    assert r1.physics_metrics.expected_provision_cost > r1.provisions.budget_plan.total_cost
    assert resp.budget_summary.breakdown.provisions == embarks[0].cost_gold == r1.physics_metrics.expected_provision_cost
    assert resp.budget_summary.projected_net_cashflow == int(round(r1.physics_metrics.expected_net_cashflow))
    assert resp.budget_summary.planned_spend == sum(c.cost_gold for c in resp.checklist)
    assert resp.budget_summary.remaining_gold == snap.wallet.gold - resp.budget_summary.planned_spend

    # Building priorities must not push rejected low-priority Abbey/Tavern/Nomad ahead of Stage Coach (R5-06)
    bp_ids = [bp.building_id for bp in resp.hamlet_advice.building_priorities]
    assert bp_ids and bp_ids[0] == "stage_coach"
    assert not any(bp.building_id in {"abbey", "tavern", "nomad_wagon"} and bp.affordable_now for bp in resp.hamlet_advice.building_priorities)

    # No high-risk route mislabeled steady_progress / cash_or_recovery; no afflicted #7 in Rank #1-#3 (R5-03)
    for rec in resp.quest_recommendations:
        party_guids = {m.hero_guid for m in rec.party}
        assert 7 not in party_guids
        pm = rec.physics_metrics
        if rec.risk_level == "high" or pm.affliction_risk_pct >= 35.0 or pm.deaths_door_risk_pct >= 8.0:
            assert rec.strategy_role not in {"steady_progress", "cash_or_recovery"}

    # Same-week Stage Coach upgrades (numrecruits + rostersize) and ZERO t=0 heirloom exchange
    bldg_ups = {(c.matcher.building, c.matcher.tree, c.matcher.min_level) for c in resp.checklist if c.matcher.kind == "building_upgrade"}
    assert ("stage_coach", "numrecruits", 1) in bldg_ups
    assert ("stage_coach", "rostersize", 1) in bldg_ups
    assert not [c for c in resp.checklist if c.matcher.kind == "exchange_heirloom"]

    # #7 (afflicted [abusive], st=94) -> Abbey Meditation (1000g); #1 Reynauld (st=84, god_fearing + klepto) -> Abbey Prayer (1250g)
    relief_map = {c.matcher.guid: (c.action_id, c.cost_gold, c.title) for c in resp.checklist if c.matcher.kind == "stress_relief"}
    assert relief_map.get(7)[:2] == ("stress_relief:7:abbey:meditation", 1000) and "回廊" in relief_map[7][2]
    assert relief_map.get(1)[:2] == ("stress_relief:1:abbey:prayer", 1250) and "布道厅" in relief_map[1][2]

    # Recruit #13 & #14 into Rank #1 party with ZERO party/facility conflicts
    recruited = {c.matcher.guid for c in resp.checklist if c.matcher.kind == "recruit_hero"}
    r1_guids = {m.hero_guid for m in r1.party}
    assert {13, 14} <= recruited
    assert {13, 14} <= r1_guids
    assert r1_guids.isdisjoint(set(relief_map.keys()))

    # Reject expensive ordinary Nomad Wagon trinkets (blight_amulet / youth_chalice @ 10,000g)
    assert not [c for c in resp.checklist if c.matcher.kind == "buy_nomad_trinket"]
    assert resp.budget_summary.breakdown.nomad_trinkets == 0


def test_gate2_full_vs_trimmed_gamedata_zero_diff_5_scenarios(
    dual_gamedata: tuple[GameData, GameData], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Gate 2: Fixed DD1_CALC_TIMESTAMP yields field-by-field 0-diff between gamedata.json & gamedata_calc.json."""
    gd_full, gd_calc = dual_gamedata
    monkeypatch.setenv("DD1_CALC_TIMESTAMP", "2026-12-09T00:00:00Z")
    for name, snap in _parity_scenarios():
        _assert_all_fixture_skills_real([*snap.roster, *snap.stage_coach_recruits], gd_calc)
        req_f = CalcRequest(seed=42, gamedata_path=str(FULL_GD_PATH), snapshot=snap, risk_mode="balanced")
        req_c = CalcRequest(seed=42, gamedata_path=str(CALC_GD_PATH), snapshot=snap, risk_mode="balanced")
        resp_f = run_calculation(req_f, gamedata=gd_full)
        resp_c = run_calculation(req_c, gamedata=gd_calc)
        assert resp_f.model_dump(mode="json") == resp_c.model_dump(mode="json"), f"Parity mismatch in scenario '{name}'"
        # Ample-gold scenarios (Week 3 / Swine 18k / DD2 45k) must pick :steady, not :budget (R5-01 / R6-01)
        if name in {"week3", "swine", "dd2"}:
            top1 = resp_c.quest_recommendations[0]
            assert top1.physics_metrics.expected_provision_cost == top1.provisions.steady_plan.total_cost
            assert resp_c.budget_summary.breakdown.provisions == top1.physics_metrics.expected_provision_cost
            assert resp_c.budget_summary.projected_net_cashflow == int(round(top1.physics_metrics.expected_net_cashflow))


def _start_daemon() -> subprocess.Popen[str]:
    proc = subprocess.Popen(
        [sys.executable, "-m", "dd1_calc", "--daemon", "--gamedata", str(CALC_GD_PATH)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", bufsize=1,
    )
    assert proc.stdout is not None and proc.stdin is not None
    ready = json.loads(proc.stdout.readline())
    assert ready.get("type") == "ready" and ready.get("schema_version") == 2
    return proc


def _daemon_call(proc: subprocess.Popen[str], req_id: str, snap_dict: dict[str, Any], constraints: dict[str, Any] | None) -> tuple[float, dict[str, Any]]:
    assert proc.stdin is not None and proc.stdout is not None
    frame = {
        "id": req_id, "op": "calc",
        "request": {
            "schema_version": 2, "gamedata_path": str(CALC_GD_PATH),
            "snapshot": snap_dict, "risk_mode": "balanced", "constraints": constraints,
        },
    }
    t0 = time.perf_counter()
    proc.stdin.write(json.dumps(frame, ensure_ascii=False) + "\n")
    proc.stdin.flush()
    reply = json.loads(proc.stdout.readline())
    return (time.perf_counter() - t0) * 1000.0, reply


def test_gate3_and_gate4_daemon_benchmark_and_whatif_conflict_recovery(dual_gamedata: tuple[GameData, GameData]) -> None:
    """Gate 3 + Gate 4b: Real --daemon serial benchmark (80 trials: p95 <= 250ms / <= 450ms) + What-if conflict."""
    _, gd = dual_gamedata
    snap = _week3_real_snapshot()
    snap_dict = snap.model_dump(mode="json")

    # Direct WhatIfConflictError attribution checks (missing quest + pin hero vs pin facility conflict)
    with pytest.raises(WhatIfConflictError) as exc_q:
        run_calculation(CalcRequest(gamedata_path=str(CALC_GD_PATH), snapshot=snap, constraints=ScenarioConstraints(pin_quest_index=99)), gamedata=gd)
    assert "99" in str(exc_q.value) and any("\u4e00" <= ch <= "\u9fff" for ch in str(exc_q.value))

    with pytest.raises(WhatIfConflictError) as exc_mut:
        run_calculation(
            CalcRequest(
                gamedata_path=str(CALC_GD_PATH), snapshot=snap,
                constraints=ScenarioConstraints(pin_heroes=[1], pin_actions=["stress_relief:1:abbey:prayer"]),
            ),
            gamedata=gd,
        )
    assert any("\u4e00" <= ch <= "\u9fff" for ch in str(exc_mut.value))

    proc = _start_daemon()
    try:
        # 3 warmups
        for i in range(3):
            _, rep = _daemon_call(proc, f"w{i}", snap_dict, None)
            assert rep["ok"] is True

        # 20 serial runs each for pin_quest_index=0, pin_quest_index=1 (medium!), pin_quest_index=4 (short), and full plan
        stats: dict[str, tuple[float, float]] = {}
        for label, cons, q_expect in (
            ("pin0", {"pin_quest_index": 0}, 0),
            ("pin1", {"pin_quest_index": 1}, 1),
            ("pin4", {"pin_quest_index": 4}, 4),
            ("full", None, None),
        ):
            times: list[float] = []
            for i in range(20):
                dt, rep = _daemon_call(proc, f"{label}_{i}", snap_dict, cons)
                assert rep["ok"] is True
                if q_expect is not None:
                    recs = rep["response"]["quest_recommendations"]
                    assert len(recs) == 1 and recs[0]["quest_index"] == q_expect
                times.append(dt)
            sw = sorted(times)
            stats[label] = (statistics.median(sw), sw[int(round(0.95 * (len(sw) - 1)))])

        assert stats["pin0"][1] <= 250.0, f"pin_quest_index=0 p95={stats['pin0'][1]:.2f}ms > 250ms"
        assert stats["pin1"][1] <= 250.0, f"pin_quest_index=1 (medium) p95={stats['pin1'][1]:.2f}ms > 250ms"
        assert stats["pin4"][1] <= 250.0, f"pin_quest_index=4 (short) p95={stats['pin4'][1]:.2f}ms > 250ms"
        assert stats["full"][1] <= 450.0, f"full p95={stats['full'][1]:.2f}ms > 450ms"
        assert stats["pin4"][0] < stats["full"][0] * 0.65, "pin_quest_index structural short-circuit not active"

        # Conflicting What-if via --daemon returns ok:false with Chinese reason and keeps daemon healthy
        _, bad = _daemon_call(proc, "bad_whatif", snap_dict, {"pin_heroes": [1], "pin_actions": ["stress_relief:1:abbey:prayer"]})
        assert bad["ok"] is False and any("\u4e00" <= ch <= "\u9fff" for ch in str(bad.get("error", "")))
        _, after = _daemon_call(proc, "recover_ok", snap_dict, {"pin_quest_index": 4})
        assert after["ok"] is True and after["response"]["quest_recommendations"][0]["quest_index"] == 4

        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write(json.dumps({"id": "bye", "op": "shutdown"}) + "\n")
        proc.stdin.flush()
        assert json.loads(proc.stdout.readline())["ok"] is True
        proc.wait(timeout=5)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=3)


def test_gate4_section34_all_6_combat_and_provision_assertions(dual_gamedata: tuple[GameData, GameData]) -> None:
    """Gate 4a: Integrated WAVE2_DESIGN.md §3.4 all 6 combat & provision hard assertions."""
    _, gd = dual_gamedata

    # #1 In-rank trinkets: R4 arbalest snipers_ring > +5.0; R1 crusader boss_prophet <= 0.0
    sniper_r4, _ = score_trinket("snipers_ring", gd, "arbalest", "crypts", position=4, difficulty=3)
    prophet_r1, _ = score_trinket("boss_prophet", gd, "crusader", "crypts", position=1, difficulty=3)
    assert sniper_r4 > 5.0 and prophet_r1 <= 0.0

    # #2 Swine Prince bans 10 backline/Wilbur skills and allows REAL flare/skeet_shot/solo (R1-10)
    for cls, sid in (("plague_doctor", "blinding_gas"), ("man_at_arms", "bellow"), ("houndmaster", "hounds_harry"), ("arbalest", "blindfire"), ("hellion", "iron_swan")):
        assert sid in gd.heroes[cls].combat_skills
        assert _triggers_wilbur_retaliation(resolve_skill_capability(gd, cls, sid, 2), gd)
    for cls, sid in (("arbalest", "flare"), ("musketeer", "skeet_shot"), ("jester", "solo")):
        assert sid in gd.heroes[cls].combat_skills, f"Expected real skill ID {cls}.{sid}"
        cap = resolve_skill_capability(gd, cls, sid, 2)
        assert not _triggers_wilbur_retaliation(cap, gd)
    assert detect_boss_profile(QuestSnapshot(index=0, id="kill_swine_king", dungeon="warrens", difficulty=3, length=2, quest_type="kill_boss")) is not None

    # #3 Dance synergy (1 HWM PBS + 2 HWM/MAA) & No-Good Cut Top-K >= 4 distinct parties < 200ms
    q_vet = QuestSnapshot(index=0, id="q_dance", dungeon="crypts", difficulty=3, length=2)
    pool_d = [
        _h(1, "强盗1", "highwayman", 3, 33.0, 0.0, ["point_blank_shot", "duelist_advance", "pistol_shot", "wicked_slice"], weapon_rank=2, armour_rank=2),
        _h(2, "老兵", "man_at_arms", 3, 44.0, 0.0, ["crush", "rampart", "defender", "bolster"], weapon_rank=2, armour_rank=2),
        _h(3, "盗墓", "grave_robber", 3, 30.0, 0.0, ["lunge", "thrown_dagger", "shadow_fade", "pick"], weapon_rank=2, armour_rank=2),
        _h(4, "修女", "vestal", 3, 34.0, 0.0, ["divine_grace", "gods_comfort", "dazzling_light", "judgement"], weapon_rank=2, armour_rank=2),
        _h(5, "十字军", "crusader", 3, 45.0, 0.0, ["smite", "stunning_blow", "holy_lance", "inspiring_cry"], weapon_rank=2, armour_rank=2),
        _h(6, "瘟疫", "plague_doctor", 3, 31.0, 0.0, ["noxious_blast", "blinding_gas", "plague_grenade", "battlefield_medicine"], weapon_rank=2, armour_rank=2),
    ]
    _assert_all_fixture_skills_real(pool_d, gd)
    t0 = time.perf_counter()
    sels = solve_topk_parties_for_quest(pool_d, q_vet, gd, seed=7, k=5)
    assert (time.perf_counter() - t0) * 1000.0 < 200.0
    assert len(sels) >= 4 and any(s.has_dance_synergy for s in sels)

    # #4 CRN sustain (Vestal+Jester) << no-sustain affliction risk & overlevel stress penalty
    sustain = [
        _h(1, "修女", "vestal", 3, 34.0, 20.0, ["divine_grace", "gods_comfort", "dazzling_light", "judgement"], ["sanctuary"], weapon_rank=2, armour_rank=2),
        _h(2, "小丑", "jester", 3, 30.0, 20.0, ["dirk_stab", "harvest", "battle_ballad", "inspiring_tune"], ["every_rose"], weapon_rank=2, armour_rank=2),
        _h(3, "强盗", "highwayman", 3, 33.0, 20.0, ["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"], ["bandits_sense"], weapon_rank=2, armour_rank=2),
        _h(4, "老兵", "man_at_arms", 3, 44.0, 20.0, ["crush", "rampart", "defender", "bolster"], ["tactics"], weapon_rank=2, armour_rank=2),
    ]
    nosus = [
        _h(11, "弩手", "arbalest", 3, 35.0, 20.0, ["sniper_shot", "bola", "blindfire", "sniper_mark"], [], weapon_rank=2, armour_rank=2),
        _h(12, "盗墓", "grave_robber", 3, 30.0, 20.0, ["thrown_dagger", "flashing_daggers", "poison_dart", "pick"], [], weapon_rank=2, armour_rank=2),
        _h(13, "强盗", "highwayman", 3, 33.0, 20.0, ["wicked_slice", "pistol_shot", "grape_shot_blast", "opened_vein"], [], weapon_rank=2, armour_rank=2),
        _h(14, "麻风", "leper", 3, 48.0, 20.0, ["chop", "hew", "intimidate", "revenge"], [], weapon_rank=2, armour_rank=2),
    ]
    _assert_all_fixture_skills_real([*sustain, *nosus], gd)
    r_sus = simulate_expedition_crn(q_vet, sustain, [4, 3, 2, 1], [h.selected_combat_skills for h in sustain], {}, gd, provision_cost=2000, seed=11)
    r_no = simulate_expedition_crn(q_vet, nosus, [4, 3, 2, 1], [h.selected_combat_skills for h in nosus], {}, gd, provision_cost=2000, seed=11)
    assert r_sus.affliction_risk_pct < r_no.affliction_risk_pct
    under_lv = [h.model_copy(update={"resolve_level": 0}) for h in sustain]
    r_ov = simulate_expedition_crn(q_vet, under_lv, [4, 3, 2, 1], [h.selected_combat_skills for h in under_lv], {}, gd, provision_cost=2000, seed=11)
    assert sum(r_ov.expected_end_stress_by_guid.values()) > sum(r_sus.expected_end_stress_by_guid.values())

    # #5 Veteran DPS +10% DMG / +10% ACC > +1 SPD; gift_of_the_healer / resilient > 0
    for cls in ("hellion", "leper"):
        ctx = derive_hero_context(cls, gd, difficulty=3)
        v_dmg = delta_to_combat_value(StatDelta(dmg_mult=0.10), hero_context=ctx)
        v_acc = delta_to_combat_value(StatDelta(acc=0.10), hero_context=ctx)
        v_spd = delta_to_combat_value(StatDelta(spd=1.0), hero_context=ctx)
        assert v_dmg > v_spd and v_acc > v_spd
    assert score_quirk(_q("gift_of_the_healer", True), gd, "crypts", hero_class="vestal", is_healer=True)[0] > 0.0
    assert score_quirk(_q("resilient", True), gd, "crypts", hero_class="crusader")[0] > 0.0

    # #6 L=4 DD food >= 36 & slots <= 16; L=3 Cove activate herbs>=1, key>=1, slots<=16; Top-8 4 god curios
    dd4_q = QuestSnapshot(index=0, id="dd4_long", dungeon="darkestdungeon", difficulty=6, length=4, quest_type="explore")
    dd4_p = build_provisions(dd4_q, sustain, [[] for _ in sustain], gd, risk_mode="steady")
    dd4_qty = {it.item_id: it.qty for it in dd4_p.steady_plan.items}
    dd4_free = {f.item_id: f.qty for f in dd4_p.free_from_heroes}
    assert dd4_qty.get("provision", 0) >= 36 and dd4_qty.get("shovel", 0) == 0
    assert count_backpack_slots(dd4_qty, dd4_free, dd4_q, gd) <= 16

    cove3_q = QuestSnapshot(index=1, id="cove_l3_act", dungeon="cove", difficulty=3, length=3, quest_type="activate")
    cove3_p = build_provisions(cove3_q, sustain, [[] for _ in sustain], gd, risk_mode="steady")
    cove3_qty = {it.item_id: it.qty for it in cove3_p.steady_plan.items}
    cove3_free = {f.item_id: f.qty for f in cove3_p.free_from_heroes}
    assert (cove3_qty.get("medicinal_herbs", 0) + cove3_free.get("medicinal_herbs", 0)) >= 1
    assert cove3_qty.get("skeleton_key", 0) >= 1
    assert count_backpack_slots(cove3_qty, cove3_free, cove3_q, gd) <= 16

    names = {iid: supply_name_zh(iid, gd) for iid in SUPPLY_NAME_ZH}
    ruins_tips = {t.curio_zh for t in build_curio_cheatsheet("crypts", gd, names, difficulty=3).must_use_item}
    cove_tips = {t.curio_zh for t in build_curio_cheatsheet("cove", gd, names, difficulty=3).must_use_item}
    assert {"旧神祭坛", "锁上的陈列柜", "铁处女"} <= ruins_tips
    assert "怪诞的珊瑚" in cove_tips


def test_gate5_section14_subtraction_cleanliness_and_line_budget() -> None:
    """Gate 5: WAVE2_DESIGN.md §1.4 zero dead fallbacks & all calc/src/dd1_calc/*.py strictly <= 400 lines."""
    assert not (CALC_SRC_DIR / "v2_adapter.py").exists(), "Legacy v2_adapter.py must remain deleted"

    global_forbidden = (
        "_classify_warning",
        "_FALLBACK_CLASS_PROFILES",
        "_synthesize_fallback_skill",
        "_DEFAULT_PROFILES",
        "_FALLBACK_UPGRADE_COSTS",
        "tapeworm",
        "_FALLBACK_CURIOS",
        "_extract_fallback_advice",
        "_CURIO_NAME_FALLBACK_ZH",
        "DUNGEON_ZH_FALLBACK",
    )
    for py_file in sorted(CALC_SRC_DIR.rglob("*.py")):
        text = py_file.read_text(encoding="utf-8")
        lines = text.splitlines()
        assert len(lines) <= 400, f"{py_file.name} has {len(lines)} lines (> 400)"
        for lno, line in enumerate(lines, start=1):
            code_part = line.split("#", 1)[0]
            assert "id(gamedata)" not in code_part and "id(gd)" not in code_part, f"Global id(gamedata) cache found in {py_file.name}:{lno}"
            assert len(line) < 300, f"{py_file.name}:{lno} has {len(line)} chars (>= 300)"
        for tok in global_forbidden:
            assert tok not in text, f"Forbidden §1.4 remnant '{tok}' found in {py_file.name}"

    assert "def resolve_level_thresholds" not in (CALC_SRC_DIR / "gamedata.py").read_text(encoding="utf-8")
    for prov_name in ("provisions.py", "provisions_trim.py"):
        assert not re.search(r"\bDEFAULT_[A-Z0-9_]+\b", (CALC_SRC_DIR / prov_name).read_text(encoding="utf-8"))
    assert not re.search(r"\bHEIRLOOM_ZH\b", (CALC_SRC_DIR / "scoring.py").read_text(encoding="utf-8"))


def test_week3_10_seed_stability_and_provision_tiers_budget_fallback(dual_gamedata: tuple[GameData, GameData]) -> None:
    """R2-04/R5-01/R6-01/R5-03/R5-04: 10-seed Week 3 stability + :steady / :budget / :fallback accounting parity."""
    _, gd = dual_gamedata
    snap = _week3_real_snapshot()
    _assert_all_fixture_skills_real([*snap.roster, *snap.stage_coach_recruits], gd)

    # 1) Cross-10-seed Week 3 stability
    for s in range(10):
        resp = run_calculation(CalcRequest(gamedata_path=str(CALC_GD_PATH), snapshot=snap, risk_mode="balanced", seed=s), gamedata=gd)
        r1 = resp.quest_recommendations[0]
        rel = {c.matcher.guid: (c.action_id, c.cost_gold, c.title) for c in resp.checklist if c.matcher.kind == "stress_relief"}
        bldg = {(c.matcher.building, c.matcher.tree, c.matcher.min_level) for c in resp.checklist if c.matcher.kind == "building_upgrade"}
        assert rel.get(7)[:2] == ("stress_relief:7:abbey:meditation", 1000) and "回廊" in rel[7][2], f"seed={s}"
        assert rel.get(1)[:2] == ("stress_relief:1:abbey:prayer", 1250) and "布道厅" in rel[1][2], f"seed={s}"
        assert ("stage_coach", "numrecruits", 1) in bldg and ("stage_coach", "rostersize", 1) in bldg, f"seed={s}"
        assert not [c for c in resp.checklist if c.matcher.kind == "exchange_heirloom"], f"seed={s}"
        assert not [c for c in resp.checklist if c.matcher.kind == "buy_nomad_trinket"], f"seed={s}"
        p13 = next((m.position for m in r1.party if m.hero_guid == 13), None)
        assert p13 in (1, 2, 3), f"seed={s}: #13 paralyzed in pos {p13}"
        assert r1.physics_metrics.expected_provision_cost == resp.budget_summary.breakdown.provisions == r1.provisions.steady_plan.total_cost
        assert resp.budget_summary.projected_net_cashflow == int(round(r1.physics_metrics.expected_net_cashflow))
        for rec in resp.quest_recommendations:
            assert 7 not in {m.hero_guid for m in rec.party}
            if rec.risk_level == "high" or rec.physics_metrics.affliction_risk_pct >= 35.0 or rec.physics_metrics.deaths_door_risk_pct >= 8.0:
                assert rec.strategy_role not in {"steady_progress", "cash_or_recovery"}

    # 2) Tight-gold (~1,500g) auto-switches to :budget while preserving real steady_plan reference
    resp_ample = run_calculation(CalcRequest(gamedata_path=str(CALC_GD_PATH), snapshot=snap, risk_mode="balanced", seed=0), gamedata=gd)
    snap_tight = snap.model_copy(update={"wallet": snap.wallet.model_copy(update={"gold": 1500})})
    resp_tight = run_calculation(CalcRequest(gamedata_path=str(CALC_GD_PATH), snapshot=snap_tight, risk_mode="balanced", seed=0), gamedata=gd)
    r1_t = resp_tight.quest_recommendations[0]
    emb_t = next(c for c in resp_tight.checklist if c.matcher.kind == "embark_quest")
    assert r1_t.recommended_provision_tier == "budget"
    assert r1_t.physics_metrics.expected_provision_cost == r1_t.provisions.budget_plan.total_cost
    assert r1_t.provisions.steady_plan.total_cost > r1_t.provisions.budget_plan.total_cost
    assert r1_t.physics_metrics.expected_provision_cost == resp_tight.budget_summary.breakdown.provisions == emb_t.cost_gold
    assert resp_tight.budget_summary.projected_net_cashflow == int(round(r1_t.physics_metrics.expected_net_cashflow))

    # 3) C0 bankrupt (0g) chooses :fallback with strictly worse net cashflow & higher risk,
    #    while preserving real steady_plan & budget_plan reference shopping lists.
    snap_zero = snap.model_copy(update={"wallet": snap.wallet.model_copy(update={"gold": 0})})
    resp_zero = run_calculation(
        CalcRequest(gamedata_path=str(CALC_GD_PATH), snapshot=snap_zero, risk_mode="balanced", seed=0, constraints=ScenarioConstraints(pin_quest_index=4)),
        gamedata=gd,
    )
    resp_q4 = run_calculation(
        CalcRequest(gamedata_path=str(CALC_GD_PATH), snapshot=snap, risk_mode="balanced", seed=0, constraints=ScenarioConstraints(pin_quest_index=4)),
        gamedata=gd,
    )
    r1_z = resp_zero.quest_recommendations[0]
    pm_z, pm_s = r1_z.physics_metrics, resp_q4.quest_recommendations[0].physics_metrics
    assert r1_z.recommended_provision_tier == "fallback"
    assert r1_z.provisions.steady_plan.items and r1_z.provisions.budget_plan.items
    assert r1_z.provisions.steady_plan.total_cost > 0 and r1_z.provisions.budget_plan.total_cost > 0
    assert pm_z.expected_provision_cost == 0 and resp_zero.budget_summary.breakdown.provisions == 0
    assert pm_z.expected_net_cashflow < pm_s.expected_net_cashflow
    assert pm_z.expected_repair_cost > pm_s.expected_repair_cost
    assert pm_z.deaths_door_risk_pct > pm_s.deaths_door_risk_pct
    assert resp_zero.budget_summary.projected_net_cashflow == int(round(pm_z.expected_net_cashflow))


def test_full_roster_9_expand_keep_heroes_and_dd1_55k_lategame(dual_gamedata: tuple[GameData, GameData]) -> None:
    """R1-04/R2-02/R6-04 + R5-01: 9/9 full roster barracks expansion + keep_heroes safety + 55k DD1 Lv5 upgrades."""
    _, gd = dual_gamedata
    bldgs = [
        BuildingSnapshot(id="stage_coach", unlocked=True, upgrades={"numrecruits": 1, "rostersize": 0}),
        BuildingSnapshot(id="abbey", unlocked=True, upgrades={"meditation": 1, "prayer": 1}),
        BuildingSnapshot(id="tavern", unlocked=True, upgrades={"bar": 1}),
    ]
    q_s = QuestSnapshot(index=0, id="q_full_s", dungeon="crypts", difficulty=1, length=1, quest_type="cleanse", rewards=QuestRewards(gold=3500))
    # 1) 9/9 full roster with only 3 available + 6 staffed, enough deeds/crests to expand stage_coach.rostersize -> recruits smoothly
    roster_exp = [
        _h(1, "修女1", "vestal", 1, 24.0, 0.0, ["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
        _h(2, "瘟疫1", "plague_doctor", 1, 22.0, 0.0, ["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"]),
        _h(3, "十字1", "crusader", 1, 33.0, 0.0, ["smite", "stunning_blow", "zealous_accusation", "bulwark_of_faith"]),
        *[
            HeroSnapshot(guid=10 + i, name=f"休整{i}", hero_class="leper", resolve_level=1, status="staffed", hp=35.0, max_hp=35.0, base_max_hp=35.0,
                         selected_combat_skills=["chop", "hew", "focus", "intimidate"], unlocked_combat_skills=["chop", "hew", "focus", "intimidate"])
            for i in range(6)
        ],
    ]
    coach = [_h(20, "强盗新", "highwayman", 0, 23.0, 0.0, ["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"])]
    snap_exp = SaveSnapshot(week=5, game_mode="base", wallet=Wallet(gold=8000, deed=10, crest=20), buildings=bldgs, roster=roster_exp, stage_coach_recruits=coach, quests=[q_s])
    resp_exp = run_calculation(CalcRequest(gamedata_path=str(CALC_GD_PATH), snapshot=snap_exp, seed=0), gamedata=gd)
    assert len(resp_exp.quest_recommendations) == 1 and 20 in {m.hero_guid for m in resp_exp.quest_recommendations[0].party}
    assert any(c.matcher.kind == "building_upgrade" and c.matcher.building == "stage_coach" and c.matcher.tree == "rostersize" for c in resp_exp.checklist)

    # 2) 9/9 full roster, ZERO deeds to expand, 1 dismissible hero #90 protected by keep_heroes=[90] -> no crash!
    roster_keep = [
        *roster_exp[:3],
        _h(4, "强盗2", "highwayman", 1, 23.0, 10.0, ["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"]),
        _h(90, "菜鸟", "leper", 0, 35.0, 95.0, ["chop", "hew", "focus", "intimidate"], quirks=[_q("kleptomaniac", False, True)]),
        *roster_exp[5:9],
    ]
    snap_keep = SaveSnapshot(week=5, game_mode="base", wallet=Wallet(gold=6000, deed=0, crest=0), buildings=bldgs, roster=roster_keep, stage_coach_recruits=coach, quests=[q_s])
    resp_keep = run_calculation(
        CalcRequest(gamedata_path=str(CALC_GD_PATH), snapshot=snap_keep, seed=0, constraints=ScenarioConstraints(keep_heroes=[90])),
        gamedata=gd,
    )
    assert len(resp_keep.quest_recommendations) == 1
    assert not any(c.matcher.kind == "dismiss_hero" and c.matcher.guid == 90 for c in resp_keep.checklist)
    assert not any(c.matcher.kind == "recruit_hero" for c in resp_keep.checklist)

    # 3) 55,000g DD1 late-game selects :steady provisions AND upgrades Lv5 armour & core Lv5 skills
    dd1_roster = [
        _h(1, "修女", "vestal", 6, 40.0, 0.0, ["divine_grace", "gods_comfort", "dazzling_light", "judgement"], ["sanctuary"], weapon_rank=3, armour_rank=3),
        _h(2, "小丑", "jester", 6, 35.0, 0.0, ["dirk_stab", "harvest", "battle_ballad", "inspiring_tune"], ["every_rose"], weapon_rank=3, armour_rank=3),
        _h(3, "强盗", "highwayman", 6, 38.0, 0.0, ["wicked_slice", "pistol_shot", "duelist_advance", "point_blank_shot"], ["bandits_sense"], weapon_rank=3, armour_rank=3),
        _h(4, "十字军", "crusader", 6, 52.0, 0.0, ["smite", "stunning_blow", "holy_lance", "inspiring_cry"], ["zealous_speech"], weapon_rank=3, armour_rank=3),
    ]
    for h in dd1_roster:
        h.combat_skill_levels = {sid: 3 for sid in h.selected_combat_skills}
    _assert_all_fixture_skills_real([*roster_exp, *coach, *roster_keep, *dd1_roster], gd)
    snap_dd1 = SaveSnapshot(
        week=45, estate_name="DD1_55K", game_mode="base", total_quests_finished=42,
        wallet=Wallet(gold=55000, bust=20, portrait=20, deed=20, crest=80),
        buildings=_midgame_buildings(), roster=dd1_roster,
        quests=[QuestSnapshot(index=0, id="plot_darkest_dungeon_1", dungeon="darkestdungeon", difficulty=6, length=2, quest_type="kill_boss", resolve_xp=16, rewards=QuestRewards(gold=15000, heirlooms={"crest": 18}))],
    )
    resp_dd1 = run_calculation(CalcRequest(gamedata_path=str(CALC_GD_PATH), snapshot=snap_dd1, seed=0), gamedata=gd)
    r1_dd1 = resp_dd1.quest_recommendations[0]
    assert r1_dd1.physics_metrics.expected_provision_cost == r1_dd1.provisions.steady_plan.total_cost
    assert any(c.matcher.kind == "upgrade_armour" and c.matcher.min_rank == 4 for c in resp_dd1.checklist)
    assert any(c.matcher.kind == "upgrade_skill" and c.matcher.min_level == 4 for c in resp_dd1.checklist)


def test_downstream_closures_dmg_bonus_disease_lock_free_voucher_and_topk_cache(dual_gamedata: tuple[GameData, GameData]) -> None:
    """R1-06/R2-07/R4-04/R6-07: dungeon_dmg_bonus, sanitarium_disease/lock_quirk, free building voucher, pin_actions & activate cache."""
    _, gd = dual_gamedata
    base_snap = _week3_real_snapshot()

    # 1) R2-07①: embark_party_buff_crypts_buff (+15% DMG in Crypts) is consumed by combat simulation
    snap_ev = base_snap.model_copy(update={"town_event": TownEventRef(id="embark_party_buff_crypts_buff", name_zh="遗迹增伤")})
    r_base = run_calculation(CalcRequest(gamedata_path=str(CALC_GD_PATH), snapshot=base_snap, seed=0, constraints=ScenarioConstraints(pin_quest_index=4)), gamedata=gd)
    r_buff = run_calculation(CalcRequest(gamedata_path=str(CALC_GD_PATH), snapshot=snap_ev, seed=0, constraints=ScenarioConstraints(pin_quest_index=4)), gamedata=gd)
    assert r_base.quest_recommendations[0].physics_metrics != r_buff.quest_recommendations[0].physics_metrics

    # 2) R1-06 + R2-07③: Free building voucher clears cost_heirlooms and states free voucher in checklist reason
    snap_free = base_snap.model_copy(update={
        "wallet": Wallet(gold=11065, bust=0, portrait=0, deed=0, crest=0),
        "town_event": TownEventRef(id="upgrade_tag_free_building_upgrade", name_zh="免费建筑升级"),
        "active_free_upgrade_tags": ["building"],
    })
    resp_free = run_calculation(CalcRequest(gamedata_path=str(CALC_GD_PATH), snapshot=snap_free, seed=0), gamedata=gd)
    free_items = [c for c in resp_free.checklist if c.matcher.kind == "building_upgrade"]
    assert len(free_items) == 1 and free_items[0].cost_heirlooms == {} and "免费升级券" in free_items[0].reason

    # 3) R2-07②: hamlet_diagnose outputs sanitarium_disease for diseased hero & lock_quirk for 4+ positive keeper
    san_bldgs = [BuildingSnapshot(id="sanitarium", unlocked=True, upgrades={"cost": 2, "slots": 1}), BuildingSnapshot(id="stage_coach", unlocked=True)]
    h_dis = _h(1, "染病老兵", "man_at_arms", 3, 44.0, 10.0, ["crush", "rampart", "defender", "bolster"],
               quirks=[HeroQuirk(id="crimson_curse" if "crimson_curse" in gd.quirks else next(k for k, q in gd.quirks.items() if q.is_disease), is_positive=False, is_disease=True)], weapon_rank=2, armour_rank=2)
    h_lock = _h(2, "满正癖神兵", "highwayman", 3, 33.0, 10.0, ["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"],
                quirks=[_q("quick_reflexes", True), _q("natural_swing", True), _q("warrior_of_light", True), _q("tough", True)], weapon_rank=2, armour_rank=2)
    snap_san = SaveSnapshot(
        week=18, game_mode="base", wallet=Wallet(gold=25000), buildings=san_bldgs,
        roster=[
            h_dis, h_lock,
            _h(3, "修女", "vestal", 3, 34.0, 0.0, ["divine_grace", "gods_comfort", "dazzling_light", "judgement"], weapon_rank=2, armour_rank=2),
            _h(4, "瘟疫", "plague_doctor", 3, 31.0, 0.0, ["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"], weapon_rank=2, armour_rank=2),
            _h(5, "十字军", "crusader", 3, 45.0, 0.0, ["smite", "stunning_blow", "zealous_accusation", "inspiring_cry"], weapon_rank=2, armour_rank=2),
            _h(6, "恶女", "hellion", 3, 39.0, 0.0, ["wicked_hack", "iron_swan", "if_it_bleeds", "adrenaline_rush"], weapon_rank=2, armour_rank=2),
        ],
        quests=[QuestSnapshot(index=0, id="q_san_run", dungeon="crypts", difficulty=3, length=1, rewards=QuestRewards(gold=5000))],
    )
    resp_san = run_calculation(
        CalcRequest(
            gamedata_path=str(CALC_GD_PATH), snapshot=snap_san, seed=0,
            constraints=ScenarioConstraints(pin_actions=[f"sanitarium_disease:1:{h_dis.quirks[0].id}", "lock_quirk:2:warrior_of_light"]),
        ),
        gamedata=gd,
    )
    mgmt_san = {m.guid: m.action for m in resp_san.hamlet_advice.hero_management}
    assert mgmt_san.get(1) == "sanitarium_disease"
    assert mgmt_san.get(2) == "lock_quirk"
    assert {1, 2}.isdisjoint({m.hero_guid for m in resp_san.quest_recommendations[0].party})

    # 4) R4-04: explore vs activate in same dungeon/difficulty/length produce 100% identical full vs pin_quest_index party
    q_exp = QuestSnapshot(index=0, id="q_cove_exp", dungeon="cove", difficulty=1, length=2, quest_type="explore", goal_ids=["explore_90"], rewards=QuestRewards(gold=4500))
    q_act = QuestSnapshot(index=1, id="q_cove_act", dungeon="cove", difficulty=1, length=2, quest_type="activate", goal_ids=["activate_relics"], rewards=QuestRewards(gold=4500))
    snap_act = base_snap.model_copy(update={"wallet": base_snap.wallet.model_copy(update={"gold": 3600}), "quests": [q_exp, q_act]})
    r_full = run_calculation(CalcRequest(gamedata_path=str(CALC_GD_PATH), snapshot=snap_act, seed=0), gamedata=gd)
    r_pin1 = run_calculation(CalcRequest(gamedata_path=str(CALC_GD_PATH), snapshot=snap_act, seed=0, constraints=ScenarioConstraints(pin_quest_index=1)), gamedata=gd)
    rec_full_q1 = next(r for r in r_full.quest_recommendations if r.quest_index == 1)
    assert [(m.position, m.hero_guid, [s.id for s in m.recommended_skills]) for m in rec_full_q1.party] == [
        (m.position, m.hero_guid, [s.id for s in m.recommended_skills]) for m in r_pin1.quest_recommendations[0].party
    ]


def _ast_str(node: ast.AST | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _ast_str_seq(node: ast.AST | None) -> list[str]:
    if not isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return []
    return [e.value for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]


def _ast_call_name(node: ast.Call) -> str | None:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def _collect_fixture_id_refs(path: Path, gd: GameData) -> list[tuple[int, str | None, str, str]]:
    """Collect (lineno, hero_class, kind[combat|camp|trinket], item_id) literals from one test AST."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    helper_params = {
        n.name: [a.arg for a in n.args.args]
        for n in ast.walk(tree)
        if isinstance(n, ast.FunctionDef) and n.name in {"_mk_hero", "_hero", "_h"}
    }
    refs: list[tuple[int, str | None, str, str]] = []
    attr_kinds = {
        "selected_combat_skills": "combat",
        "unlocked_combat_skills": "combat",
        "selected_camping_skills": "camp",
        "unlocked_camping_skills": "camp",
        "trinkets": "trinket",
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Attribute) and tgt.attr in attr_kinds:
                    for item_id in _ast_str_seq(node.value):
                        refs.append((node.lineno, None, attr_kinds[tgt.attr], item_id))
        elif isinstance(node, ast.Tuple) and len(node.elts) == 2:
            cls = _ast_str(node.elts[0])
            if cls in gd.heroes:
                for sid in _ast_str_seq(node.elts[1]):
                    refs.append((node.lineno, cls, "combat", sid))
        elif isinstance(node, ast.Call):
            fn = _ast_call_name(node)
            kw = {k.arg: k.value for k in node.keywords if k.arg}
            if fn == "HeroSnapshot":
                cls = _ast_str(kw.get("hero_class"))
                for key, kind in attr_kinds.items():
                    for item_id in _ast_str_seq(kw.get(key)):
                        refs.append((node.lineno, cls, kind, item_id))
            elif fn in helper_params:
                bound = {p: a for p, a in zip(helper_params[fn], node.args)}
                bound.update(kw)
                cls = _ast_str(bound.get("cls"))
                for key, kind in (("skills", "combat"), ("camp", "camp"), ("trinkets", "trinket")):
                    for item_id in _ast_str_seq(bound.get(key)):
                        refs.append((node.lineno, cls, kind, item_id))
            elif fn in {"StorageTrinket", "NomadTrinket"}:
                tid = _ast_str(kw.get("id") if "id" in kw else (node.args[0] if node.args else None))
                if tid is not None:
                    refs.append((node.lineno, None, "trinket", tid))
            elif fn == "QuestRewards":
                for tid in _ast_str_seq(kw.get("trinkets")):
                    refs.append((node.lineno, None, "trinket", tid))
            elif fn == "compile_hero":
                trk_arg = kw.get("trinkets") if "trinkets" in kw else (node.args[3] if len(node.args) > 3 else None)
                for tid in _ast_str_seq(trk_arg):
                    refs.append((node.lineno, None, "trinket", tid))
    return refs


def test_all_stage21_2_test_fixtures_use_real_gamedata_ids(dual_gamedata: tuple[GameData, GameData]) -> None:
    """Permanent AST audit: every hardcoded skill/trinket fixture in test_stage21_2_*.py must exist in gamedata_calc."""
    _, gd = dual_gamedata
    test_files = sorted(Path(__file__).resolve().parent.glob("test_stage21_2_*.py"))
    assert len(test_files) >= 5, f"Expected >= 5 stage21_2 test files, found {[p.name for p in test_files]}"

    all_combat_ids = {sid for hdef in gd.heroes.values() for sid in hdef.combat_skills}
    counts = {"combat": 0, "camp": 0, "trinket": 0}
    violations: list[str] = []

    for path in test_files:
        for lineno, cls, kind, item_id in _collect_fixture_id_refs(path, gd):
            counts[kind] += 1
            if kind == "combat":
                if cls is None:
                    if item_id not in all_combat_ids:
                        violations.append(f"{path.name}:{lineno} unknown combat skill '{item_id}'")
                elif cls not in gd.heroes or item_id not in gd.heroes[cls].combat_skills:
                    violations.append(f"{path.name}:{lineno} invalid combat skill {cls}.{item_id}")
            elif kind == "camp":
                cdef = gd.camping_skills.get(item_id)
                if cdef is None:
                    violations.append(f"{path.name}:{lineno} unknown camping skill '{item_id}'")
                elif cdef.hero_classes and cls is not None and cls not in cdef.hero_classes:
                    violations.append(f"{path.name}:{lineno} camping skill '{item_id}' not owned by {cls}")
            elif kind == "trinket":
                tdef = gd.trinkets.get(item_id)
                if tdef is None:
                    violations.append(f"{path.name}:{lineno} unknown trinket '{item_id}'")
                elif tdef.hero_class_requirements and cls is not None and cls not in tdef.hero_class_requirements:
                    violations.append(f"{path.name}:{lineno} trinket '{item_id}' restricted from {cls}")

    assert not violations, "Fabricated or mismatched fixture IDs detected:\n" + "\n".join(violations)
    assert counts["combat"] >= 500 and counts["camp"] >= 40 and counts["trinket"] >= 10, f"AST audit too shallow: {counts}"


def _build_veteran_lv3_zero_stress_party(gd: GameData) -> list[HeroSnapshot]:
    """Standard Lv3 0-stress veteran party (Lv2 gear, real skills, zero Wilbur-retaliation triggers)."""
    party = [
        _h(1, "修女", "vestal", 3, float(gd.heroes["vestal"].armours[2].hp), 0.0,
           ["divine_grace", "gods_comfort", "dazzling_light", "judgement"], ["sanctuary", "pray"],
           weapon_rank=2, armour_rank=2),
        _h(2, "小丑", "jester", 3, float(gd.heroes["jester"].armours[2].hp), 0.0,
           ["dirk_stab", "harvest", "battle_ballad", "inspiring_tune"], ["every_rose", "turn_back_time"],
           weapon_rank=2, armour_rank=2),
        _h(3, "强盗", "highwayman", 3, float(gd.heroes["highwayman"].armours[2].hp), 0.0,
           ["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"], ["bandits_sense"],
           weapon_rank=2, armour_rank=2),
        _h(4, "老兵", "man_at_arms", 3, float(gd.heroes["man_at_arms"].armours[2].hp), 0.0,
           ["crush", "rampart", "defender", "bolster"], ["tactics", "weapons_practice"],
           weapon_rank=2, armour_rank=2),
    ]
    for hero in party:
        hero.combat_skill_levels = {sid: 2 for sid in hero.selected_combat_skills}
    _assert_all_fixture_skills_real(party, gd)
    return party


def test_production_pipeline_10_seed_low_variance(dual_gamedata: tuple[GameData, GameData]) -> None:
    """Production run_calculation (default 80 trials) keeps aff_sd <= 4.5 and dd_sd <= 6.5 across seeds 0..9."""
    _, gd = dual_gamedata
    w3_snap = _week3_real_snapshot()
    vet_party = _build_veteran_lv3_zero_stress_party(gd)
    vet_ruins = SaveSnapshot(
        week=18, estate_name="VetRuinsMed", game_mode="base", total_quests_finished=15,
        wallet=Wallet(gold=20000, bust=12, portrait=12, deed=12, crest=40),
        buildings=_midgame_buildings(), roster=vet_party,
        quests=[QuestSnapshot(
            index=0, id="vet_crypts_med", dungeon="crypts", difficulty=3, length=2,
            quest_type="explore", resolve_xp=6, rewards=QuestRewards(gold=6500, heirlooms={"crest": 8}),
        )],
    )
    vet_swine = SaveSnapshot(
        week=18, estate_name="VetSwineMed", game_mode="base", total_quests_finished=15,
        wallet=Wallet(gold=20000, bust=12, portrait=12, deed=12, crest=40),
        buildings=_midgame_buildings(), roster=vet_party,
        quests=[QuestSnapshot(
            index=0, id="kill_boss_swine_king", dungeon="warrens", difficulty=3, length=2,
            quest_type="kill_boss", goal_ids=["kill_swine_king"], resolve_xp=6,
            rewards=QuestRewards(gold=7500, heirlooms={"portrait": 6}),
        )],
    )
    scenarios = (
        ("week3_pin4_crypts_short_cleanse", w3_snap, ScenarioConstraints(pin_quest_index=4)),
        ("week3_pin2_crypts_med_explore", w3_snap, ScenarioConstraints(pin_quest_index=2)),
        ("vet_lv3_crypts_med", vet_ruins, ScenarioConstraints(pin_quest_index=0)),
        ("vet_lv3_swine_prince_med", vet_swine, ScenarioConstraints(pin_quest_index=0)),
    )
    for label, snap, cons in scenarios:
        affs: list[float] = []
        dds: list[float] = []
        for s in range(10):
            resp = run_calculation(
                CalcRequest(gamedata_path=str(CALC_GD_PATH), snapshot=snap, risk_mode="balanced", seed=s, constraints=cons),
                gamedata=gd,
            )
            pm = resp.quest_recommendations[0].physics_metrics
            affs.append(pm.affliction_risk_pct)
            dds.append(pm.deaths_door_risk_pct)
        aff_sd = statistics.pstdev(affs)
        dd_sd = statistics.pstdev(dds)
        assert aff_sd <= 4.5, f"{label}: aff_sd={aff_sd:.3f} > 4.5 (affs={affs})"
        assert dd_sd <= 6.5, f"{label}: dd_sd={dd_sd:.3f} > 6.5 (dds={dds})"


def test_all_high_risk_pool_objective_roles_both_ends_and_safe_three_roles(
    dual_gamedata: tuple[GameData, GameData],
) -> None:
    """Two-sided role verification: short high-risk transition vs Boss/medium push + safe 3-role parity."""
    from dd1_calc.combat_expedition import ParetoCandidateInput, select_pareto_candidates

    _, gd = dual_gamedata
    w3_snap = _week3_real_snapshot()

    # 1) End A (ordinary short high-risk transition): Week 3 across seeds 0..9 has ZERO role jitter
    r1_roles: set[str] = set()
    for s in range(10):
        resp = run_calculation(
            CalcRequest(gamedata_path=str(CALC_GD_PATH), snapshot=w3_snap, risk_mode="balanced", seed=s),
            gamedata=gd,
        )
        recs = resp.quest_recommendations
        assert len(recs) == 3
        assert len({r.quest_index for r in recs}) == 3
        assert len({r.strategy_role for r in recs}) == 3
        r1 = recs[0]
        r1_roles.add(r1.strategy_role)
        assert r1.strategy_role == "cautious_transition", f"seed={s}: got {r1.strategy_role}"
        assert r1.strategy_label_zh == "高危过渡"
        if r1.length == 1 and r1.quest_type != "kill_boss":
            assert r1.strategy_role != "high_reward_push"
        q2_rec = next((r for r in recs if r.quest_index == 2), None)
        assert q2_rec is not None, f"seed={s}: medium quest #2 missing from Top 3"
        assert q2_rec.strategy_role == "high_reward_push" and q2_rec.strategy_label_zh == "高回报搏杀"
        for rec in recs:
            assert 7 not in {m.hero_guid for m in rec.party}, f"seed={s}: afflicted hero #7 drafted"
            assert rec.strategy_role not in {"steady_progress", "cash_or_recovery"}
    assert len(r1_roles) == 1

    # 1b) All-short high-risk pool: balanced -> cautious_transition; bold -> high_reward_push
    short_only = w3_snap.model_copy(update={"quests": [q for q in w3_snap.quests if q.length == 1]})
    r_short_bal = run_calculation(
        CalcRequest(gamedata_path=str(CALC_GD_PATH), snapshot=short_only, risk_mode="balanced", seed=0), gamedata=gd
    )
    r_short_bold = run_calculation(
        CalcRequest(gamedata_path=str(CALC_GD_PATH), snapshot=short_only, risk_mode="bold", seed=0), gamedata=gd
    )
    assert r_short_bal.quest_recommendations[0].strategy_role == "cautious_transition"
    assert r_short_bold.quest_recommendations[0].strategy_role == "high_reward_push"

    # 2) End B (high-risk Boss / medium-long push MUST NOT be flattened to cautious_transition)
    r_pin2 = run_calculation(
        CalcRequest(
            gamedata_path=str(CALC_GD_PATH), snapshot=w3_snap, risk_mode="balanced", seed=0,
            constraints=ScenarioConstraints(pin_quest_index=2),
        ),
        gamedata=gd,
    ).quest_recommendations[0]
    assert r_pin2.risk_level == "high"
    assert r_pin2.strategy_role == "high_reward_push" and r_pin2.strategy_label_zh == "高回报搏杀"

    r_pin0 = run_calculation(
        CalcRequest(
            gamedata_path=str(CALC_GD_PATH), snapshot=w3_snap, risk_mode="balanced", seed=0,
            constraints=ScenarioConstraints(pin_quest_index=0),
        ),
        gamedata=gd,
    ).quest_recommendations[0]
    assert r_pin0.risk_level == "high"
    assert r_pin0.strategy_role == "high_reward_push" and r_pin0.strategy_label_zh == "高回报搏杀"

    shrieker_q = QuestSnapshot(
        index=0, id="kill_shrieker_3", dungeon="weald", difficulty=5, length=1, quest_type="kill_boss",
        resolve_xp=8, rewards=QuestRewards(gold=10000, heirlooms={"crest": 10}),
    )
    snap_shrieker = w3_snap.model_copy(update={"quests": [shrieker_q, w3_snap.quests[3], w3_snap.quests[4]]})
    r_sh = run_calculation(
        CalcRequest(
            gamedata_path=str(CALC_GD_PATH), snapshot=snap_shrieker, risk_mode="balanced", seed=0,
            constraints=ScenarioConstraints(pin_quest_index=0),
        ),
        gamedata=gd,
    ).quest_recommendations[0]
    assert r_sh.length == 1 and r_sh.risk_level == "high"
    assert r_sh.strategy_role == "high_reward_push" and r_sh.strategy_label_zh == "高回报搏杀"

    # Upstream select_pareto_candidates all-high-risk check: short -> cautious_transition, medium/boss -> high_reward_push
    hr_sim = simulate_expedition_crn(
        w3_snap.quests[4], w3_snap.roster[:4], [4, 3, 2, 1],
        [h.selected_combat_skills for h in w3_snap.roster[:4]], {}, gd, seed=0, n_trials=40,
    )
    hr_sim_hi = type(hr_sim)(
        hr_sim.physics_metrics.model_copy(update={"affliction_risk_pct": 75.0, "deaths_door_risk_pct": 30.0, "expected_net_cashflow": 800}),
        hr_sim.t1_suppression_pct, 75.0, 30.0, 0.2, 0.0,
        hr_sim.expected_end_stress_by_guid, hr_sim.expected_aff_prob_by_guid,
        hr_sim.expected_death_prob_by_guid, hr_sim.expected_disease_prob_by_guid, [], "high",
    )
    hr_sim_med = type(hr_sim)(
        hr_sim.physics_metrics.model_copy(update={"affliction_risk_pct": 62.0, "deaths_door_risk_pct": 28.0, "expected_net_cashflow": 1500}),
        hr_sim.t1_suppression_pct, 62.0, 28.0, 0.15, 0.0,
        hr_sim.expected_end_stress_by_guid, hr_sim.expected_aff_prob_by_guid,
        hr_sim.expected_death_prob_by_guid, hr_sim.expected_disease_prob_by_guid, [], "high",
    )
    picked_hr = select_pareto_candidates([
        ParetoCandidateInput("r_short", 4, "q_s", "crypts", 1, 1, False, True, hr_sim_hi, reward_value=3700.0, heirloom_value=720.0),
        ParetoCandidateInput("r_med", 2, "q_m", "crypts", 2, 1, False, True, hr_sim_med, reward_value=2100.0, heirloom_value=600.0),
    ], risk_mode="balanced", max_keep=6)
    by_id = {p.candidate.route_id: p.strategy_role for p in picked_hr}
    assert by_id["r_short"] == "cautious_transition"
    assert by_id["r_med"] == "high_reward_push"

    # 3) Safe 3-role preservation: low-risk Apprentice quests retain steady_progress / cash_or_recovery / high_reward_push
    lv2_party = [
        _h(1, "修女", "vestal", 2, float(gd.heroes["vestal"].armours[2].hp), 0.0,
           ["divine_grace", "gods_comfort", "dazzling_light", "judgement"], ["sanctuary", "pray"], weapon_rank=2, armour_rank=2),
        _h(2, "小丑", "jester", 2, float(gd.heroes["jester"].armours[2].hp), 0.0,
           ["dirk_stab", "harvest", "battle_ballad", "inspiring_tune"], ["every_rose", "turn_back_time"], weapon_rank=2, armour_rank=2),
        _h(3, "强盗", "highwayman", 2, float(gd.heroes["highwayman"].armours[2].hp), 0.0,
           ["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"], ["bandits_sense"], weapon_rank=2, armour_rank=2),
        _h(4, "十字军", "crusader", 2, float(gd.heroes["crusader"].armours[2].hp), 0.0,
           ["smite", "stunning_blow", "zealous_accusation", "inspiring_cry"], ["zealous_speech"], weapon_rank=2, armour_rank=2),
    ]
    for hero in lv2_party:
        hero.combat_skill_levels = {sid: 2 for sid in hero.selected_combat_skills}
    _assert_all_fixture_skills_real(lv2_party, gd)
    safe_snap = SaveSnapshot(
        week=12, estate_name="Safe3Roles", game_mode="base", total_quests_finished=10,
        wallet=Wallet(gold=20000, bust=12, portrait=12, deed=12, crest=40),
        buildings=_midgame_buildings(), roster=lv2_party,
        quests=[
            QuestSnapshot(index=0, id="q_safe_s1", dungeon="crypts", difficulty=1, length=1, quest_type="cleanse", resolve_xp=2, rewards=QuestRewards(gold=3500, heirlooms={"deed": 3})),
            QuestSnapshot(index=1, id="q_safe_s2", dungeon="crypts", difficulty=1, length=1, quest_type="explore", resolve_xp=2, rewards=QuestRewards(gold=4500, heirlooms={"crest": 4})),
            QuestSnapshot(index=2, id="q_safe_m3", dungeon="crypts", difficulty=1, length=2, quest_type="explore", resolve_xp=3, rewards=QuestRewards(gold=5500, heirlooms={"portrait": 4}, trinkets=["focus_ring"])),
        ],
    )
    safe_bal = run_calculation(
        CalcRequest(gamedata_path=str(CALC_GD_PATH), snapshot=safe_snap, risk_mode="balanced", seed=0), gamedata=gd
    ).quest_recommendations
    assert len(safe_bal) == 3 and all(r.risk_level != "high" for r in safe_bal)
    assert {r.strategy_role for r in safe_bal} == {"steady_progress", "cash_or_recovery", "high_reward_push"}
    safe_bold = run_calculation(
        CalcRequest(gamedata_path=str(CALC_GD_PATH), snapshot=safe_snap, risk_mode="bold", seed=0), gamedata=gd
    ).quest_recommendations
    assert safe_bold[0].strategy_role == "high_reward_push"
    assert {r.strategy_role for r in safe_bold} == {"steady_progress", "cash_or_recovery", "high_reward_push"}
