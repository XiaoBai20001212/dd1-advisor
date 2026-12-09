"""Stage 2.1-2C3 regression tests against REAL data/gamedata_calc.json for provisions & curios."""

from __future__ import annotations

from pathlib import Path

import pytest

from dd1_calc.curio_cheatsheet import build_curio_cheatsheet, expected_loot_table_gold
from dd1_calc.gamedata import GameData, LootEntryDef, LootTableDef, load_gamedata
from dd1_calc.models import (
    HeroQuirk,
    HeroSnapshot,
    QuestSnapshot,
    SaveSnapshot,
    TownEventRef,
)
from dd1_calc.provisions import (
    build_provisions,
    corridor_hunger_prob,
    count_backpack_slots,
    hunger_check_quantile,
    region_special_rules,
    resolve_provision_event_modifiers,
    zero_cost_provision_plan,
)
from dd1_calc.skill_profiles import get_hero_skill_capabilities

REPO_ROOT = Path(__file__).resolve().parents[2]
REAL_CALC_GAMEDATA = REPO_ROOT / "data" / "gamedata_calc.json"
CALC_SRC = REPO_ROOT / "calc" / "src" / "dd1_calc"


@pytest.fixture(scope="module")
def real_calc_gd() -> GameData:
    if not REAL_CALC_GAMEDATA.is_file():
        pytest.skip(f"Missing real gamedata_calc.json at {REAL_CALC_GAMEDATA}")
    gd, warns = load_gamedata(str(REAL_CALC_GAMEDATA))
    assert not warns, f"Unexpected load warnings: {warns}"
    return gd


def _hero(
    guid: int,
    name: str,
    cls: str,
    lv: int = 2,
    stress: float = 10.0,
    skills: list[str] | None = None,
    quirks: list[HeroQuirk] | None = None,
    trinkets: list[str] | None = None,
) -> HeroSnapshot:
    return HeroSnapshot(
        guid=guid,
        name=name,
        hero_class=cls,
        resolve_level=lv,
        stress=stress,
        unlocked_combat_skills=skills or [],
        quirks=quirks or [],
        trinkets=trinkets or [],
    )


def _qty_map(plan) -> dict[str, int]:
    return {item.item_id: item.qty for item in plan.items}


def _free_totals(prov) -> dict[str, int]:
    totals: dict[str, int] = {}
    for item in prov.free_from_heroes:
        totals[item.item_id] = totals.get(item.item_id, 0) + item.qty
    return totals


def test_section14_dead_fallbacks_removed_and_file_line_budgets() -> None:
    """Verify §1.4 dead fallback dicts & hardcoded tapeworm are gone and line limits hold."""
    prov_src = (CALC_SRC / "provisions.py").read_text(encoding="utf-8")
    trim_src = (CALC_SRC / "provisions_trim.py").read_text(encoding="utf-8")
    curio_src = (CALC_SRC / "curio_cheatsheet.py").read_text(encoding="utf-8")

    for forbidden in (
        "_FALLBACK_SUPPLY_PRICES",
        "_FALLBACK_STORE_LIMITS",
        "_DUNGEON_SUPPLY_BASE",
        "_HUNGER_CHECKS_STEADY",
        "_HUNGER_CHECKS_BUDGET",
        "tapeworm",
    ):
        assert forbidden not in prov_src, f"Dead fallback {forbidden!r} still in provisions.py"

    for forbidden in ("DEFAULT_STACK_LIMITS", "DEFAULT_FIREWOOD_BY_LENGTH", "_DUNGEON_TO_CURIO_REGION"):
        assert forbidden not in trim_src, f"Dead fallback {forbidden!r} still in provisions_trim.py"

    for forbidden in ("_FALLBACK_CURIOS", "_extract_fallback_advice", "_CURIO_NAME_FALLBACK_ZH"):
        assert forbidden not in curio_src, f"Dead fallback {forbidden!r} still in curio_cheatsheet.py"

    assert len(prov_src.splitlines()) <= 340
    assert len(trim_src.splitlines()) <= 240
    assert len(curio_src.splitlines()) <= 260


def test_hunger_dp_cooldown_darkness_and_length_benchmarks(real_calc_gd: GameData) -> None:
    """Verify 2-corridor cooldown hunger DP, ac_hunger darkness scaling, and 4-hero food benchmarks."""
    p_rad = corridor_hunger_prob(85.0, real_calc_gd, "base")
    p_dim = corridor_hunger_prob(35.0, real_calc_gd, "base")
    p_dark = corridor_hunger_prob(0.0, real_calc_gd, "base")
    assert 0.20 < p_rad < p_dim < p_dark < 0.50

    for corr in (7, 12, 16, 10):
        k80 = hunger_check_quantile(corr, 0.80, p_rad)
        k90 = hunger_check_quantile(corr, 0.90, p_rad)
        k95 = hunger_check_quantile(corr, 0.95, p_rad)
        assert k80 <= k90 <= k95 <= (corr + 2) // 3

    # 4 plain heroes (no food quirks/trinkets, no freebie overlap with food)
    party = [_hero(i, f"强盗{i}", "highwayman", lv=3) for i in range(1, 5)]
    caps = [[] for _ in party]

    q1 = QuestSnapshot(index=1, id="q_l1", dungeon="crypts", difficulty=1, length=1)
    q2 = QuestSnapshot(index=2, id="q_l2", dungeon="weald", difficulty=3, length=2)
    q3 = QuestSnapshot(index=3, id="q_l3", dungeon="cove", difficulty=5, length=3)
    q4 = QuestSnapshot(index=4, id="plot_dd3", dungeon="darkestdungeon", difficulty=6, length=4)

    p1 = build_provisions(q1, party, caps, real_calc_gd, risk_mode="balanced")
    p2 = build_provisions(q2, party, caps, real_calc_gd, risk_mode="balanced")
    p3 = build_provisions(q3, party, caps, real_calc_gd, risk_mode="balanced")
    p4 = build_provisions(q4, party, caps, real_calc_gd, risk_mode="balanced")

    assert _qty_map(p1.steady_plan)["provision"] == 12
    assert _qty_map(p1.budget_plan)["provision"] == 8
    assert 20 <= _qty_map(p2.steady_plan)["provision"] <= 24
    assert _qty_map(p2.budget_plan)["provision"] == 16
    assert 32 <= _qty_map(p3.steady_plan)["provision"] <= 36
    assert 22 <= _qty_map(p3.budget_plan)["provision"] <= 24
    assert 36 <= _qty_map(p4.steady_plan)["provision"] <= 42
    assert _qty_map(p4.steady_plan)["provision"] >= 40
    assert _qty_map(p4.budget_plan)["provision"] == 36

    # Real food_consumption_percent buffs (data-driven, zero hardcoded quirk IDs)
    hungry_party = [
        _hero(1, "乌鸦胃", "highwayman", quirks=[HeroQuirk(id="corvids_appetite", is_positive=False)]),
        *party[1:],
    ]
    seal_party = [_hero(1, "绝食", "highwayman", trinkets=["fasting_seal"]), *party[1:]]
    f_base = _qty_map(p2.steady_plan)["provision"]
    f_hungry = _qty_map(build_provisions(q2, hungry_party, caps, real_calc_gd).steady_plan)["provision"]
    f_seal = _qty_map(build_provisions(q2, seal_party, caps, real_calc_gd).steady_plan)["provision"]
    assert f_hungry > f_base > f_seal


def test_torch_strategies_ngp_scaling_and_warrens_scroll_purge(real_calc_gd: GameData) -> None:
    """Verify radiant/dim/torchless, NGP tile_light_loss(7.0 vs 6.0), and Warrens scroll torches."""
    party_clean = [_hero(i, f"强盗{i}", "highwayman", lv=3) for i in range(1, 5)]
    party_neg = [
        _hero(1, "负癖强盗", "highwayman", lv=3, quirks=[HeroQuirk(id="ruins_phobe", is_positive=False)]),
        *party_clean[1:],
    ]
    caps = [[] for _ in party_clean]

    q_ruins = QuestSnapshot(index=1, id="q_ruins_l3", dungeon="crypts", difficulty=5, length=3)
    q_warrens = QuestSnapshot(index=2, id="q_warrens_l2", dungeon="warrens", difficulty=3, length=2)

    p_rad_base = build_provisions(q_ruins, party_clean, caps, real_calc_gd, torch_strategy="radiant", game_mode="base")
    p_rad_ngp = build_provisions(q_ruins, party_clean, caps, real_calc_gd, torch_strategy="radiant", game_mode="stygian")
    p_dim = build_provisions(q_ruins, party_clean, caps, real_calc_gd, torch_strategy="dim", game_mode="base")
    p_dark_ruins = build_provisions(q_ruins, party_neg, caps, real_calc_gd, torch_strategy="torchless", game_mode="base")

    t_base = _qty_map(p_rad_base.steady_plan)["torch"]
    t_ngp = _qty_map(p_rad_ngp.steady_plan)["torch"]
    t_dim = _qty_map(p_dim.steady_plan)["torch"]
    assert t_ngp > t_base, f"NGP radiant torches ({t_ngp}) must exceed Base ({t_base})"
    assert 0 < t_dim < t_base, f"dim torches ({t_dim}) must sit between 0 and radiant ({t_base})"
    assert _qty_map(p_dark_ruins.steady_plan).get("torch", 0) == 0
    assert _qty_map(p_dark_ruins.budget_plan).get("torch", 0) == 0

    # Warrens torchless: 0 torches if no unlocked negative quirk; 1-2 Layer 2 purge torches if party has unlocked negative quirk
    p_dark_warrens_clean = build_provisions(q_warrens, party_clean, caps, real_calc_gd, torch_strategy="torchless")
    p_dark_warrens_neg = build_provisions(q_warrens, party_neg, caps, real_calc_gd, torch_strategy="torchless")
    assert _qty_map(p_dark_warrens_clean.steady_plan).get("torch", 0) == 0
    assert 1 <= _qty_map(p_dark_warrens_neg.steady_plan).get("torch", 0) <= 2


def test_town_events_cost_and_amount_modifiers(real_calc_gd: GameData) -> None:
    """Verify provision_item_type_cost_change & provision_item_type_amount_change town events."""
    party = [_hero(i, f"强盗{i}", "highwayman", lv=3) for i in range(1, 5)]
    caps = [[] for _ in party]
    q_dd4 = QuestSnapshot(index=1, id="plot_dd3", dungeon="darkestdungeon", difficulty=6, length=4)
    q_l1 = QuestSnapshot(index=2, id="q_l1", dungeon="crypts", difficulty=1, length=1)

    p_norm = build_provisions(q_l1, party, caps, real_calc_gd)
    p_disc = build_provisions(q_l1, party, caps, real_calc_gd, town_event_id="provision_supply_discount")
    snap_free = SaveSnapshot(game_mode="base", town_event=TownEventRef(id="provision_supply_free"))
    p_free = build_provisions(q_l1, party, caps, real_calc_gd, snapshot=snap_free)

    assert p_free.steady_plan.total_cost == 0
    assert p_free.budget_plan.total_cost == 0
    assert len(p_free.steady_plan.items) >= 3
    assert 0 < p_disc.steady_plan.total_cost < p_norm.steady_plan.total_cost
    assert abs(p_disc.steady_plan.total_cost - p_norm.steady_plan.total_cost * 0.5) <= 200

    # provision_reduced_amounts halves all store_limits (DD4 food limit 42 -> 21, L1 shovel limit 4 -> 2)
    ev_mod = resolve_provision_event_modifiers("provision_reduced_amounts", real_calc_gd)
    assert ev_mod.amount_mult("provision") == pytest.approx(0.5)
    assert ev_mod.amount_mult("supply") == pytest.approx(0.5)
    p_red_dd4 = build_provisions(q_dd4, party, caps, real_calc_gd, town_event_id="provision_reduced_amounts")
    p_red_l1 = build_provisions(q_l1, party, caps, real_calc_gd, town_event_id="provision_reduced_amounts")
    assert _qty_map(p_red_dd4.steady_plan)["provision"] <= 21
    assert _qty_map(p_red_l1.steady_plan)["provision"] <= 9
    assert _qty_map(p_red_l1.steady_plan).get("shovel", 0) <= 2


def test_hard_assertion_6_dd4_cove_l3_activate_unknown_region_and_zero_cost(real_calc_gd: GameData) -> None:
    """Verify §3.4 assertion #6: DD4, Cove L3 activate, Siren, unknown region, & C0 zero-cost helper."""
    # 1) DD4 with Houndmaster (4 firewood + 1 dog_treats slot = 5 fixed/free slots)
    dd4_q = QuestSnapshot(index=1, id="plot_darkest_dungeon_3", dungeon="darkestdungeon", quest_type="plot_quest", difficulty=6, length=4)
    dd_party = [
        _hero(1, "老兵", "man_at_arms", lv=6, skills=["crush", "rampart", "defender", "bolster"]),
        _hero(2, "驯犬", "houndmaster", lv=6, skills=["hounds_rush", "hounds_harry", "whistle", "guard_dog"]),
        _hero(3, "瘟疫", "plague_doctor", lv=6, skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"]),
        _hero(4, "修女", "vestal", lv=6, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
    ]
    dd_caps = [[get_hero_skill_capabilities(h, real_calc_gd)[sid] for sid in h.unlocked_combat_skills] for h in dd_party]
    dd_prov = build_provisions(dd4_q, dd_party, dd_caps, real_calc_gd, risk_mode="steady")
    dd_free = _free_totals(dd_prov)
    for plan in (dd_prov.steady_plan, dd_prov.budget_plan):
        qmap = _qty_map(plan)
        assert qmap.get("shovel", 0) == 0
        assert count_backpack_slots(qmap, dd_free, dd4_q, real_calc_gd) <= 16
    assert _qty_map(dd_prov.steady_plan)["provision"] >= 36
    assert _qty_map(dd_prov.budget_plan)["provision"] >= 32
    assert region_special_rules("darkestdungeon", real_calc_gd).zero_shovels is True
    assert region_special_rules("cove", real_calc_gd).zero_shovels is False

    # 2) Cove L=3 inventory_activate (2 firewood + 3 quest items = 5 fixed slots) with both plain & freebie-heavy parties
    cove_q = QuestSnapshot(index=2, id="cove_act_3", dungeon="cove", quest_type="inventory_activate", difficulty=5, length=3, goal_ids=["activate_three_curios"])
    freebie_party = [
        _hero(1, "十字军", "crusader", lv=5, skills=["smite", "stunning_blow", "zealous_accusation", "inspiring_cry"]),
        _hero(2, "瘟疫", "plague_doctor", lv=5, skills=["blinding_gas", "plague_grenade", "noxious_blast", "incision"]),
        _hero(3, "盗墓", "grave_robber", lv=5, skills=["thrown_dagger", "pick", "lunge", "flashing_daggers"]),
        _hero(4, "驯犬", "houndmaster", lv=5, skills=["hounds_rush", "hounds_harry", "whistle", "guard_dog"]),
    ]
    for party in (dd_party, freebie_party):
        caps = [[get_hero_skill_capabilities(h, real_calc_gd)[sid] for sid in h.unlocked_combat_skills] for h in party]
        prov = build_provisions(cove_q, party, caps, real_calc_gd, risk_mode="steady")
        ft = _free_totals(prov)
        assert prov.budget_plan.total_cost <= prov.steady_plan.total_cost
        for plan in (prov.steady_plan, prov.budget_plan):
            qm = _qty_map(plan)
            assert count_backpack_slots(qm, ft, cove_q, real_calc_gd) <= 16
            assert qm.get("medicinal_herbs", 0) + ft.get("medicinal_herbs", 0) >= 1
            assert qm.get("skeleton_key", 0) + ft.get("skeleton_key", 0) >= 1

    # 3) Siren guarantees >= 3 holy water; unknown Wave-3 dungeon uses neutral safe defaults (not crypts)
    siren_q = QuestSnapshot(index=3, id="kill_siren_3", dungeon="cove", quest_type="kill_boss", difficulty=5, length=3)
    siren_prov = build_provisions(siren_q, freebie_party, [[] for _ in freebie_party], real_calc_gd)
    assert _qty_map(siren_prov.steady_plan).get("holy_water", 0) + _free_totals(siren_prov).get("holy_water", 0) >= 3

    unk_q = QuestSnapshot(index=4, id="q_future_dlc", dungeon="courtyard_unknown", difficulty=3, length=2)
    unk_prov = build_provisions(unk_q, [_hero(i, f"兵{i}", "highwayman") for i in range(1, 5)], [[] for _ in range(4)], real_calc_gd)
    unk_map = _qty_map(unk_prov.steady_plan)
    assert unk_map.get("bandage", 0) >= 1 and unk_map.get("antivenom", 0) >= 1

    # 4) C0 bankruptcy helper
    zero_set = zero_cost_provision_plan(cove_q, freebie_party, real_calc_gd)
    assert zero_set.steady_plan.total_cost == 0 and zero_set.steady_plan.items == []
    assert zero_set.budget_plan.total_cost == 0 and zero_set.budget_plan.items == []
    assert len(zero_set.free_from_heroes) >= 3
    assert len(zero_set.curio_cheatsheet.must_use_item) > 0


def test_curio_recursive_loot_ev_dedup_and_top8_god_curios(real_calc_gd: GameData) -> None:
    """Verify recursive loot_tables EV (with cycle guard), zero duplicate curio rows, and Top-8 god curios."""
    # Recursive loot table evaluation: COLLECTOR -> gem + table(T_COLLECTOR); P -> type=="provision"
    assert expected_loot_table_gold("COLLECTOR", real_calc_gd, difficulty=1) > 2000.0
    assert expected_loot_table_gold("A", real_calc_gd, difficulty=1, dungeon="crypts") > 100.0
    assert expected_loot_table_gold("P", real_calc_gd, difficulty=1) > 50.0

    # Cycle guard: self-referential loot table must return 0.0 without RecursionError
    cyc_gd = real_calc_gd.model_copy(deep=False)
    cyc_gd.loot_tables = [
        LootTableDef(id="CYCLE_A", difficulty=0, entries=[LootEntryDef(entry_type="table", chances=1.0, data={"table": "CYCLE_B"})]),
        LootTableDef(id="CYCLE_B", difficulty=0, entries=[LootEntryDef(entry_type="table", chances=1.0, data={"table": "CYCLE_A"})]),
    ]
    assert expected_loot_table_gold("CYCLE_A", cyc_gd) == 0.0

    # Top-8 regional verification across Apprentice / Veteran / Champion difficulties
    for diff in (1, 3, 5):
        ruins_cs = build_curio_cheatsheet("crypts", real_calc_gd, difficulty=diff)
        cove_cs = build_curio_cheatsheet("cove", real_calc_gd, difficulty=diff)
        for cs in (ruins_cs, cove_cs):
            assert len(cs.must_use_item) <= 8
            assert len(cs.avoid) <= 8
            # Strict deduplication: 1 row per curio in must_use_item and avoid
            assert len({t.curio_zh for t in cs.must_use_item}) == len(cs.must_use_item)
            assert len({t.curio_zh for t in cs.avoid}) == len(cs.avoid)

        ruins_names = [t.curio_zh for t in ruins_cs.must_use_item]
        cove_names = [t.curio_zh for t in cove_cs.must_use_item]
        assert "旧神祭坛" in ruins_names, f"diff={diff} Ruins Top-8 missing 旧神祭坛: {ruins_names}"
        assert "锁上的陈列柜" in ruins_names, f"diff={diff} Ruins Top-8 missing 锁上的陈列柜: {ruins_names}"
        assert "铁处女" in ruins_names, f"diff={diff} Ruins Top-8 missing 铁处女: {ruins_names}"
        assert "怪诞的珊瑚" in cove_names, f"diff={diff} Cove Top-8 missing 怪诞的珊瑚: {cove_names}"
        assert "旧神祭坛" in cove_names, f"diff={diff} Cove Top-8 missing 旧神祭坛: {cove_names}"

        # Locked display cabinet merges primary (万能钥匙) & secondary (铁铲) into a single row
        cab = next(t for t in ruins_cs.must_use_item if t.curio_zh == "锁上的陈列柜")
        assert "万能钥匙" in cab.item_zh and "铁铲" in cab.item_zh

    # Avoid priority: D1 summon/stress (跛行者祭坛, 书堆) strictly precedes D2/D3
    avoid_names = [t.curio_zh for t in ruins_cs.avoid]
    assert any("跛行者" in n for n in avoid_names[:3])
    assert "书堆" in avoid_names[:4]

    # All 5 dungeons build cleanly without duplicate curio rows
    for dng in ("crypts", "weald", "warrens", "cove", "darkestdungeon"):
        cs = build_curio_cheatsheet(dng, real_calc_gd, difficulty=3)
        assert len({t.curio_zh for t in cs.must_use_item}) == len(cs.must_use_item)
        assert len({t.curio_zh for t in cs.avoid}) == len(cs.avoid)


def test_risk_mode_monotonicity_and_budget_anchor_stability(real_calc_gd: GameData) -> None:
    """Verify steady_plan scales monotonically with risk_mode while budget_plan stays anchored."""
    party = [_hero(i, f"强盗{i}", "highwayman", lv=3) for i in range(1, 5)]
    caps = [[] for _ in party]
    q3 = QuestSnapshot(index=1, id="q_weald_l3", dungeon="weald", difficulty=5, length=3)

    p_bold = build_provisions(q3, party, caps, real_calc_gd, risk_mode="bold")
    p_bal = build_provisions(q3, party, caps, real_calc_gd, risk_mode="balanced")
    p_std = build_provisions(q3, party, caps, real_calc_gd, risk_mode="steady")

    assert p_bold.steady_plan.total_cost <= p_bal.steady_plan.total_cost <= p_std.steady_plan.total_cost
    assert _qty_map(p_bold.steady_plan)["provision"] <= _qty_map(p_bal.steady_plan)["provision"] <= _qty_map(p_std.steady_plan)["provision"]
    assert _qty_map(p_bold.steady_plan)["torch"] <= _qty_map(p_bal.steady_plan)["torch"] <= _qty_map(p_std.steady_plan)["torch"]
    # Budget plan stays anchored to the fixed P80 survival floor across all risk modes
    assert p_bold.budget_plan.total_cost == p_bal.budget_plan.total_cost == p_std.budget_plan.total_cost
    for p in (p_bold, p_bal, p_std):
        assert p.budget_plan.total_cost <= p.steady_plan.total_cost


def test_r112_cycle_loot_table_no_memo_pollution_and_zero_id_gamedata_caches(real_calc_gd: GameData) -> None:
    """R1-12 + R3-04 + R4-05: Cycle loot tables never poison memo; cheatsheet copy-isolated; 0 id(gd) caches."""
    # 1) Mutual cycle CYC_A <-> CYC_B: querying CYC_A first MUST NOT poison CYC_B's memoized EV
    cyc_gd = real_calc_gd.model_copy(deep=False)
    cyc_gd.loot_tables = [
        LootTableDef(
            id="CYC_A", difficulty=0,
            entries=[
                LootEntryDef(entry_type="item", chances=1.0, data={"type": "gold", "amount": 100}),
                LootEntryDef(entry_type="table", chances=1.0, data={"table": "CYC_B"}),
            ],
        ),
        LootTableDef(
            id="CYC_B", difficulty=0,
            entries=[
                LootEntryDef(entry_type="item", chances=1.0, data={"type": "gold", "amount": 200}),
                LootEntryDef(entry_type="table", chances=1.0, data={"table": "CYC_A"}),
            ],
        ),
    ]
    ev_a = expected_loot_table_gold("CYC_A", cyc_gd)
    ev_b = expected_loot_table_gold("CYC_B", cyc_gd)
    assert ev_a == pytest.approx(100.0)
    assert ev_b == pytest.approx(125.0), f"CYC_B memo was poisoned by CYC_A cycle truncation: got {ev_b}"

    # 2) Mutating returned CurioCheatsheet does NOT corrupt subsequent cached calls
    cs1 = build_curio_cheatsheet("crypts", real_calc_gd, difficulty=1)
    orig_len = len(cs1.must_use_item)
    cs1.must_use_item.clear()
    cs2 = build_curio_cheatsheet("crypts", real_calc_gd, difficulty=1)
    assert len(cs2.must_use_item) == orig_len and orig_len > 0

    # 3) Zero id(gamedata) / module-level _CACHE dicts and <= 380 lines across all slice source modules
    slice_files = (
        "scoring.py", "scoring_buffs.py", "scoring_labels.py",
        "cpsat_scoring.py", "cpsat_synergy.py", "cpsat_trinkets.py", "optimizer_cpsat.py",
        "provisions.py", "provisions_trim.py", "curio_cheatsheet.py",
        "quest_geometry.py", "skill_profiles.py", "boss_rules.py",
    )
    for fname in slice_files:
        text = (CALC_SRC / fname).read_text(encoding="utf-8")
        assert "id(gamedata)" not in text and "id(gd)" not in text, f"Found id(gamedata) cache in {fname}"
        assert "_CACHE" not in text, f"Found module-level _CACHE in {fname}"
        assert len(text.splitlines()) <= 380, f"{fname} exceeded 380-line budget: {len(text.splitlines())}"

