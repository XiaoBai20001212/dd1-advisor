"""Stage 2.1-3 contract, skip_town_spending, R2-11 excess exchange, and 28-hero/40-trinket perf tests."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import time

import pytest

from dd1_calc import daemon as dd1_daemon
from dd1_calc.econ_models import CandidateAction, EconProblem, RouteEconCandidate
from dd1_calc.econ_solver import solve_economy
from dd1_calc.engine import run_calculation
from dd1_calc.gamedata import GameData, load_gamedata
from dd1_calc.models import (
    BuildingSnapshot,
    CalcRequest,
    HeroQuirk,
    HeroSnapshot,
    HypotheticalExchange,
    NomadTrinket,
    QuestRewards,
    QuestSnapshot,
    SaveSnapshot,
    ScenarioConstraints,
    StorageTrinket,
    Wallet,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CALC_GD_PATH = REPO_ROOT / "data" / "gamedata_calc.json"


@pytest.fixture(scope="module")
def real_calc_gd() -> GameData:
    if not CALC_GD_PATH.is_file():
        pytest.skip("Missing real data/gamedata_calc.json")
    gd, warnings = load_gamedata(str(CALC_GD_PATH))
    assert not warnings
    return gd


def _pick_real_skills(gd: GameData, hero_class: str) -> tuple[list[str], list[str]]:
    hdef = gd.heroes[hero_class]
    combat = sorted(hdef.combat_skills.keys())
    selected = combat[:4] if len(combat) >= 4 else combat
    camps = sorted(
        cid
        for cid, cdef in gd.camping_skills.items()
        if (not cdef.hero_classes) or (hero_class in cdef.hero_classes)
    )
    return selected, camps[:3]


def _pick_real_trinkets(gd: GameData, count: int) -> list[str]:
    """Dynamically pick real non-DD trinket IDs from gamedata_calc.json (zero fabricated IDs)."""
    eligible = sorted(
        tid
        for tid, tdef in gd.trinkets.items()
        if tid != "dd_trinket" and tdef.price > 0 and tdef.buffs
    )
    assert len(eligible) >= count, f"Expected >= {count} real trinkets, got {len(eligible)}"
    return eligible[:count]


def _build_lategame_28x40_snapshot(gd: GameData, *, gold: int = 38000) -> SaveSnapshot:
    """Construct a valid late-game snapshot: 28 heroes + 40 real trinkets + 7 quests (0 mock IDs)."""
    classes = sorted(c for c in gd.heroes.keys() if len(gd.heroes[c].combat_skills) >= 4)
    assert len(classes) >= 10
    pos_quirks = sorted(qid for qid, q in gd.quirks.items() if q.is_positive and not q.is_disease)
    neg_quirks = sorted(qid for qid, q in gd.quirks.items() if (not q.is_positive) and not q.is_disease)
    trinkets_40 = _pick_real_trinkets(gd, 40)

    roster: list[HeroSnapshot] = []
    for idx in range(28):
        cls = classes[idx % len(classes)]
        hdef = gd.heroes[cls]
        combat_sel, camp_sel = _pick_real_skills(gd, cls)
        # Mix of Lv1-Lv5 heroes so every quest difficulty (1 / 3 / 5) has rich candidate pools.
        tier = idx % 3
        lv = (1, 3, 5)[tier]
        gear_rk = (0, 2, 4)[tier]
        armour = hdef.armours[min(gear_rk, len(hdef.armours) - 1)] if hdef.armours else None
        base_hp = float(armour.hp if armour and armour.hp > 0 else 28.0)
        stress = float((idx * 11) % 72)
        if idx in (25, 26):
            stress = 85.0
        quirks = [
            HeroQuirk(id=pos_quirks[idx % len(pos_quirks)], is_positive=True),
            HeroQuirk(id=neg_quirks[idx % len(neg_quirks)], is_positive=False),
        ]
        roster.append(
            HeroSnapshot(
                guid=100 + idx,
                name=f"远征老将{idx + 1}",
                hero_class=cls,
                resolve_level=lv,
                resolve_xp=lv * 4,
                xp_to_next=4,
                status="available",
                hp=base_hp,
                max_hp=base_hp,
                base_max_hp=base_hp,
                stress=stress,
                weapon_rank=gear_rk,
                armour_rank=gear_rk,
                unlocked_combat_skills=list(combat_sel),
                selected_combat_skills=list(combat_sel),
                combat_skill_levels={sid: gear_rk for sid in combat_sel},
                unlocked_camping_skills=list(camp_sel),
                selected_camping_skills=list(camp_sel),
                quirks=quirks,
                trinkets=[],
            )
        )

    # 2 stage coach recruits (real classes & skills).
    coach: list[HeroSnapshot] = []
    for idx in range(2):
        cls = classes[idx]
        combat_sel, camp_sel = _pick_real_skills(gd, cls)
        coach.append(
            HeroSnapshot(
                guid=500 + idx,
                name=f"马车新人{idx + 1}",
                hero_class=cls,
                resolve_level=0,
                status="available",
                hp=24.0,
                max_hp=24.0,
                base_max_hp=24.0,
                stress=0.0,
                unlocked_combat_skills=list(combat_sel),
                selected_combat_skills=list(combat_sel),
                unlocked_camping_skills=list(camp_sel),
                selected_camping_skills=list(camp_sel),
            )
        )

    buildings = [
        BuildingSnapshot(id="stage_coach", unlocked=True, upgrades={"numrecruits": 3, "rostersize": 6}),
        BuildingSnapshot(id="abbey", unlocked=True, upgrades={"meditation": 2, "prayer": 2, "flagellation": 1}),
        BuildingSnapshot(id="tavern", unlocked=True, upgrades={"bar": 2, "gambling": 1, "brothel": 1}),
        BuildingSnapshot(id="guild", unlocked=True, upgrades={"cost": 2, "skill_levels": 4}),
        BuildingSnapshot(id="blacksmith", unlocked=True, upgrades={"cost": 2, "weapon": 4, "armour": 4}),
        BuildingSnapshot(id="sanitarium", unlocked=True, upgrades={"cost": 2, "disease_quirk_cost": 1, "slots": 2}),
        BuildingSnapshot(id="camping_trainer", unlocked=True, upgrades={"cost": 1}),
        BuildingSnapshot(id="nomad_wagon", unlocked=True, upgrades={"cost": 1, "numitems": 2}),
    ]

    quests = [
        QuestSnapshot(index=0, id="q_crypts_1", dungeon="crypts", difficulty=1, length=1, quest_type="cleanse", resolve_xp=2, rewards=QuestRewards(gold=3500, heirlooms={"deed": 3}, trinkets=[trinkets_40[0]])),
        QuestSnapshot(index=1, id="q_weald_1", dungeon="weald", difficulty=1, length=2, quest_type="explore", resolve_xp=3, rewards=QuestRewards(gold=5000, heirlooms={"portrait": 3}, trinkets=[trinkets_40[1]])),
        QuestSnapshot(index=2, id="q_warrens_3", dungeon="warrens", difficulty=3, length=2, quest_type="cleanse", resolve_xp=6, rewards=QuestRewards(gold=6500, heirlooms={"bust": 5}, trinkets=[trinkets_40[2]])),
        QuestSnapshot(index=3, id="q_cove_3", dungeon="cove", difficulty=3, length=2, quest_type="explore", resolve_xp=6, rewards=QuestRewards(gold=7000, heirlooms={"crest": 12}, trinkets=[trinkets_40[3]])),
        QuestSnapshot(index=4, id="q_crypts_5", dungeon="crypts", difficulty=5, length=2, quest_type="cleanse", resolve_xp=8, rewards=QuestRewards(gold=9000, heirlooms={"deed": 6}, trinkets=[trinkets_40[4]])),
        QuestSnapshot(index=5, id="q_weald_5", dungeon="weald", difficulty=5, length=3, quest_type="explore", resolve_xp=12, rewards=QuestRewards(gold=11500, heirlooms={"portrait": 5}, trinkets=[trinkets_40[5]])),
        QuestSnapshot(index=6, id="q_cove_5", dungeon="cove", difficulty=5, length=1, quest_type="cleanse", resolve_xp=8, rewards=QuestRewards(gold=7500, heirlooms={"crest": 14}, trinkets=[trinkets_40[6]])),
    ]

    return SaveSnapshot(
        week=34,
        estate_name="LateGame28x40",
        game_mode="base",
        total_quests_finished=30,
        wallet=Wallet(gold=gold, bust=18, portrait=14, deed=16, crest=48),
        buildings=buildings,
        roster=roster,
        stage_coach_recruits=coach,
        trinket_storage=[StorageTrinket(id=tid, count=1) for tid in trinkets_40],
        nomad_wagon_trinkets=[NomadTrinket(id=trinkets_40[-1], price=int(gd.trinkets[trinkets_40[-1]].price))],
        quests=quests,
        dungeon_levels={"crypts": 5, "weald": 5, "warrens": 4, "cove": 5},
    )


def _assert_snapshot_ids_all_real(snap: SaveSnapshot, gd: GameData) -> None:
    for h in (*snap.roster, *snap.stage_coach_recruits):
        assert h.hero_class in gd.heroes
        hdef = gd.heroes[h.hero_class]
        for sid in (*h.unlocked_combat_skills, *h.selected_combat_skills):
            assert sid in hdef.combat_skills
        for cid in (*h.unlocked_camping_skills, *h.selected_camping_skills):
            assert cid in gd.camping_skills
        for q in h.quirks:
            assert q.id in gd.quirks
    for st in snap.trinket_storage:
        assert st.id in gd.trinkets
    for nt in snap.nomad_wagon_trinkets:
        assert nt.id in gd.trinkets


def test_recommended_provision_tier_alignment_across_gold_regimes(real_calc_gd: GameData) -> None:
    """R6-12: Rank #1 tier matches Step-3 provisions 100%, and Rank #2/#3 honor live liquidity."""
    gd = real_calc_gd
    snap_ample = _build_lategame_28x40_snapshot(gd, gold=38000)
    _assert_snapshot_ids_all_real(snap_ample, gd)
    resp_ample = run_calculation(
        CalcRequest(gamedata_path=str(CALC_GD_PATH), snapshot=snap_ample, risk_mode="balanced", seed=7),
        gamedata=gd,
    )
    assert len(resp_ample.quest_recommendations) == 3
    r1 = resp_ample.quest_recommendations[0]
    assert r1.recommended_provision_tier == "steady"
    assert r1.physics_metrics.expected_provision_cost == resp_ample.budget_summary.breakdown.provisions
    assert r1.provisions.steady_plan.total_cost == resp_ample.budget_summary.breakdown.provisions
    for rec in resp_ample.quest_recommendations:
        assert rec.recommended_provision_tier in ("steady", "budget", "fallback")

    # Tight budget (strictly between budget_plan and steady_plan) -> auto-switches to budget tier cleanly.
    resp_q0_base = run_calculation(
        CalcRequest(
            gamedata_path=str(CALC_GD_PATH),
            snapshot=snap_ample,
            risk_mode="balanced",
            seed=7,
            constraints=ScenarioConstraints(pin_quest_index=0, skip_town_spending=True),
        ),
        gamedata=gd,
    )
    q0_provs = resp_q0_base.quest_recommendations[0].provisions
    tight_gold = (q0_provs.budget_plan.total_cost + q0_provs.steady_plan.total_cost) // 2
    assert q0_provs.budget_plan.total_cost <= tight_gold < q0_provs.steady_plan.total_cost
    snap_tight = _build_lategame_28x40_snapshot(gd, gold=tight_gold)
    resp_tight = run_calculation(
        CalcRequest(
            gamedata_path=str(CALC_GD_PATH),
            snapshot=snap_tight,
            risk_mode="balanced",
            seed=7,
            constraints=ScenarioConstraints(pin_quest_index=0, skip_town_spending=True),
        ),
        gamedata=gd,
    )
    r1_t = resp_tight.quest_recommendations[0]
    assert r1_t.recommended_provision_tier == "budget"
    assert r1_t.physics_metrics.expected_provision_cost == resp_tight.budget_summary.breakdown.provisions
    assert r1_t.provisions.budget_plan.total_cost == resp_tight.budget_summary.breakdown.provisions
    assert r1_t.provisions.steady_plan.total_cost > r1_t.provisions.budget_plan.total_cost

    # Bankrupt (0g) -> Rank #1-#3 all report fallback with 0 provision cost AND preserved reference lists.
    snap_zero = _build_lategame_28x40_snapshot(gd, gold=0)
    resp_zero = run_calculation(
        CalcRequest(gamedata_path=str(CALC_GD_PATH), snapshot=snap_zero, risk_mode="balanced", seed=7),
        gamedata=gd,
    )
    assert resp_zero.quest_recommendations
    assert resp_zero.quest_recommendations[0].recommended_provision_tier == "fallback"
    assert resp_zero.budget_summary.breakdown.provisions == 0
    for rec in resp_zero.quest_recommendations:
        assert rec.recommended_provision_tier == "fallback"
        assert rec.physics_metrics.expected_provision_cost == 0
        assert rec.provisions.steady_plan.items and rec.provisions.budget_plan.items
        assert rec.provisions.steady_plan.total_cost > 0 and rec.provisions.budget_plan.total_cost > 0


def test_skip_town_spending_native_constraint_and_pin_precedence(real_calc_gd: GameData) -> None:
    """R6-12: skip_town_spending zeroes non-provision town spend, hashes plan_id, allows 0g recruit & pin override."""
    gd = real_calc_gd
    c_skip = ScenarioConstraints(skip_town_spending=True)
    assert not c_skip.is_empty()
    assert ScenarioConstraints().is_empty()

    snap = _build_lategame_28x40_snapshot(gd, gold=38000)
    resp_base = run_calculation(
        CalcRequest(gamedata_path=str(CALC_GD_PATH), snapshot=snap, risk_mode="balanced", seed=11),
        gamedata=gd,
    )
    resp_skip = run_calculation(
        CalcRequest(
            gamedata_path=str(CALC_GD_PATH),
            snapshot=snap,
            risk_mode="balanced",
            seed=11,
            constraints=c_skip,
        ),
        gamedata=gd,
    )
    assert resp_skip.plan_id != resp_base.plan_id
    assert resp_skip.quest_recommendations
    bd = resp_skip.budget_summary.breakdown
    assert bd.skills_gear == 0 and bd.sanitarium_stress == 0 and bd.nomad_trinkets == 0
    assert resp_skip.budget_summary.planned_spend == bd.provisions
    assert resp_skip.quest_recommendations[0].physics_metrics.expected_provision_cost == bd.provisions
    paid_town_items = [c for c in resp_skip.checklist if c.cost_gold > 0 and c.matcher.kind != "embark_quest"]
    assert not paid_town_items
    assert not [c for c in resp_skip.checklist if c.matcher.kind in ("building_upgrade", "exchange_heirloom")]
    assert any(d.decision == "skip_town_spending" for d in resp_skip.budget_summary.deferred_or_skipped)

    # Needs 0-gold coach recruit to reach 4 heroes -> still recruits free coach hero cleanly.
    small_roster = [h for h in snap.roster if h.resolve_level <= 2][:3]
    snap_short = snap.model_copy(
        update={
            "roster": small_roster,
            "quests": [snap.quests[0]],
        }
    )
    resp_rec = run_calculation(
        CalcRequest(
            gamedata_path=str(CALC_GD_PATH),
            snapshot=snap_short,
            risk_mode="balanced",
            seed=11,
            constraints=ScenarioConstraints(skip_town_spending=True),
        ),
        gamedata=gd,
    )
    assert resp_rec.quest_recommendations
    assert len(resp_rec.quest_recommendations[0].party) == 4
    rec_items = [c for c in resp_rec.checklist if c.matcher.kind == "recruit_hero"]
    assert len(rec_items) == 1
    assert resp_rec.budget_summary.breakdown.skills_gear == 0
    assert resp_rec.budget_summary.breakdown.sanitarium_stress == 0
    assert resp_rec.budget_summary.breakdown.nomad_trinkets == 0

    # Explicit pin_actions overrides skip_town_spending while skipping all other town spend.
    target_hero = snap.roster[0]  # resolve_level=1, weapon_rank=0 -> upgrade_weapon:100:1 is legal
    pin_id = f"upgrade_weapon:{target_hero.guid}:1"
    resp_pin = run_calculation(
        CalcRequest(
            gamedata_path=str(CALC_GD_PATH),
            snapshot=snap,
            risk_mode="balanced",
            seed=11,
            constraints=ScenarioConstraints(skip_town_spending=True, pin_actions=[pin_id]),
        ),
        gamedata=gd,
    )
    assert any(c.action_id == pin_id for c in resp_pin.checklist)
    assert resp_pin.budget_summary.breakdown.skills_gear > 0
    assert resp_pin.budget_summary.breakdown.sanitarium_stress == 0
    assert resp_pin.budget_summary.breakdown.nomad_trinkets == 0
    assert not [c for c in resp_pin.checklist if c.matcher.kind == "building_upgrade"]


def test_r2_11_excess_hypothetical_exchange_target_amount(real_calc_gd: GameData) -> None:
    """R2-11: What-if excess exchange over existing stock raises target_to_amount above dep cost."""
    prob = EconProblem(
        name="R2-11 excess exchange",
        gold_start=10000,
        heirlooms_start={"bust": 6, "portrait": 5, "deed": 0, "crest": 10},
        l_floor=1200,
        routes=[RouteEconCandidate(route_id="r:0", provision_gold=1000, expected_raw_inflow=4500.0)],
        actions=[
            CandidateAction(
                action_id="building_upgrade:guild.cost:a",
                kind="building_upgrade",
                title_zh="升公会训练成本",
                allowed_weeks=(0,),
                cost_resources={"portrait": 2, "crest": 4},
                ev_once_by_t={0: 1200.0},
                ev_per_wk_by_t={0: 250.0},
                eff_weeks=12.0,
                metadata={"building": "guild", "tree": "cost", "min_level": 1},
            )
        ],
    )
    res = solve_economy(
        prob,
        real_calc_gd.heirloom_exchanges,
        constraints=ScenarioConstraints(
            pin_actions=["building_upgrade:guild.cost:a"],
            hypothetical_exchanges=[HypotheticalExchange(from_type="bust", to_type="portrait", count=1)],
        ),
    )
    ex = next(e for e in res.exchanges_by_t[0] if e.from_type == "bust" and e.to_type == "portrait")
    assert ex.dependent_upgrades and ex.dependent_upgrades[0].cost_to_type == 2
    assert ex.target_to_amount == 5 + ex.count * ex.to_amount
    assert ex.target_to_amount > 5


def test_r4_10_lategame_28_heroes_40_trinkets_performance_gate(real_calc_gd: GameData) -> None:
    """R4-10: 28 heroes + 40 trinkets + 7 quests -> pin_quest_index <= 400ms, full <= 2500ms."""
    gd = real_calc_gd
    snap = _build_lategame_28x40_snapshot(gd, gold=38000)
    _assert_snapshot_ids_all_real(snap, gd)

    # Warmup gamedata caches once (simulating persistent daemon / warm worker).
    _ = run_calculation(
        CalcRequest(
            gamedata_path=str(CALC_GD_PATH),
            snapshot=snap,
            risk_mode="balanced",
            seed=0,
            constraints=ScenarioConstraints(pin_quest_index=0),
        ),
        gamedata=gd,
    )

    t0 = time.perf_counter()
    resp_pin = run_calculation(
        CalcRequest(
            gamedata_path=str(CALC_GD_PATH),
            snapshot=snap,
            risk_mode="balanced",
            seed=42,
            constraints=ScenarioConstraints(pin_quest_index=4),
        ),
        gamedata=gd,
    )
    pin_ms = (time.perf_counter() - t0) * 1000.0

    t1 = time.perf_counter()
    resp_full = run_calculation(
        CalcRequest(
            gamedata_path=str(CALC_GD_PATH),
            snapshot=snap,
            risk_mode="balanced",
            seed=42,
        ),
        gamedata=gd,
    )
    full_ms = (time.perf_counter() - t1) * 1000.0

    print(f"\n[R4-10 PERF] 28 heroes + 40 trinkets + 7 quests: pin_quest_index={pin_ms:.1f}ms, full={full_ms:.1f}ms")
    assert len(resp_pin.quest_recommendations) == 1
    assert resp_pin.quest_recommendations[0].quest_index == 4
    assert len(resp_full.quest_recommendations) == 3
    assert pin_ms <= 400.0, f"pin_quest_index latency {pin_ms:.1f}ms exceeded 400ms budget"
    assert full_ms <= 2500.0, f"full planning latency {full_ms:.1f}ms exceeded 2500ms budget"


def test_r1_01_and_r1_02_error_classification_daemon_and_oneshot(
    real_calc_gd: GameData, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R1-01/R1-02: daemon distinguishes conflict vs internal errors; oneshot emits no Traceback."""
    snap = _build_lategame_28x40_snapshot(real_calc_gd, gold=15000)
    cache = dd1_daemon._GamedataCache(str(CALC_GD_PATH))

    # 1) Daemon conflict (`pin_quest_index=999`) -> error_kind == "conflict"
    bad_quest_req = CalcRequest(
        gamedata_path=str(CALC_GD_PATH),
        snapshot=snap,
        constraints=ScenarioConstraints(pin_quest_index=999),
    )
    reply_conflict = dd1_daemon._handle_calc_frame(
        "r-conflict",
        {"id": "r-conflict", "op": "calc", "request": bad_quest_req.model_dump(mode="json")},
        cache,
    )
    assert reply_conflict["ok"] is False
    assert reply_conflict["error_kind"] == "conflict"
    assert "999" in reply_conflict["error"]

    # 2) Daemon internal exceptions (`KeyError` / `ZeroDivisionError`) -> error_kind == "internal" + class name
    ok_req = CalcRequest(
        gamedata_path=str(CALC_GD_PATH),
        snapshot=snap,
        constraints=ScenarioConstraints(pin_quest_index=0),
    )
    for exc_obj, cls_name in (
        (KeyError("missing_key"), "KeyError"),
        (ZeroDivisionError("division by zero"), "ZeroDivisionError"),
    ):
        def _boom(*_args: object, _e: Exception = exc_obj, **_kwargs: object) -> object:
            raise _e

        monkeypatch.setattr(dd1_daemon, "run_calculation", _boom)
        reply_internal = dd1_daemon._handle_calc_frame(
            f"r-{cls_name}",
            {"id": f"r-{cls_name}", "op": "calc", "request": ok_req.model_dump(mode="json")},
            cache,
        )
        assert reply_internal["ok"] is False
        assert reply_internal["error_kind"] == "internal"
        assert reply_internal["error"].startswith(f"{cls_name}:")

    # 3) Oneshot conflict (`pin_quest_index=999`) -> clean single-line WhatIfConflictError without Traceback/path
    proc = subprocess.run(
        [sys.executable, "-m", "dd1_calc"],
        input=bad_quest_req.model_dump_json(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert proc.returncode == 1
    assert "WhatIfConflictError:" in proc.stderr
    assert "999" in proc.stderr
    assert "Traceback" not in proc.stderr
    assert "__main__.py" not in proc.stderr
