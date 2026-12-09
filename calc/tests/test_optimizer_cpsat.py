"""Unit tests for OR-Tools CP-SAT constraints: admission, positions, unique trinkets, anti-ambush."""

from __future__ import annotations

from dd1_calc.gamedata import CombatSkillLevel, GameData
from dd1_calc.models import BuildingSnapshot, HeroSnapshot, QuestSnapshot, SaveSnapshot, StorageTrinket
from dd1_calc.optimizer import optimize_quests


def _make_base_heroes() -> list[HeroSnapshot]:
    return [
        HeroSnapshot(guid=1, name="老兵", hero_class="man_at_arms", resolve_level=1, status="available",
                     hp=31, base_max_hp=31, max_hp=31, stress=10, unlocked_combat_skills=["crush", "rampart", "defender", "bolster"]),
        HeroSnapshot(guid=2, name="强盗", hero_class="highwayman", resolve_level=1, status="available",
                     hp=23, base_max_hp=23, max_hp=23, stress=10, unlocked_combat_skills=["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"],
                     unlocked_camping_skills=["bandits_sense"]),
        HeroSnapshot(guid=3, name="瘟疫", hero_class="plague_doctor", resolve_level=1, status="available",
                     hp=22, base_max_hp=22, max_hp=22, stress=10, unlocked_combat_skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"]),
        HeroSnapshot(guid=4, name="修女", hero_class="vestal", resolve_level=1, status="available",
                     hp=24, base_max_hp=24, max_hp=24, stress=10, unlocked_combat_skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
    ]


def test_cpsat_position_legality_unique_trinkets_and_status_exclusion(sample_gamedata: GameData) -> None:
    heroes = _make_base_heroes()
    # Add ineligible heroes: staffed, dead, inactive, and overleveled (Lv3 in Apprentice base mode)
    heroes.extend([
        HeroSnapshot(guid=50, name="疗养中", hero_class="crusader", resolve_level=1, status="staffed", hp=33, max_hp=33),
        HeroSnapshot(guid=51, name="阵亡", hero_class="crusader", resolve_level=1, status="dead", hp=0, max_hp=33),
        HeroSnapshot(guid=53, name="非激活", hero_class="crusader", resolve_level=1, status="inactive", hp=33, max_hp=33),
        HeroSnapshot(guid=52, name="老兵高阶", hero_class="crusader", resolve_level=3, status="available", hp=45, max_hp=45,
                     unlocked_combat_skills=["smite", "stunning_blow", "zealous_accusation", "inspiring_cry"]),
    ])

    snap = SaveSnapshot(
        game_mode="base", week=4,
        buildings=[BuildingSnapshot(id="stage_coach", unlocked=True), BuildingSnapshot(id="guild", unlocked=True)],
        roster=heroes,
        # Only ONE copy of focus_ring, blight_amulet, and blasphemous_vial!
        trinket_storage=[
            StorageTrinket(id="focus_ring", name_zh="专注指环", count=1),
            StorageTrinket(id="blight_amulet", name_zh="枯萎护身符", count=1),
            StorageTrinket(id="blasphemous_vial", name_zh="亵渎魔药瓶", count=1),
            StorageTrinket(id="blight_charm", name_zh="枯萎护符", count=1),
        ],
        quests=[QuestSnapshot(index=1, id="q1", dungeon="crypts", difficulty=1, length=1)],
    )

    recs, _ = optimize_quests(snap, sample_gamedata, "balanced", seed=777)
    assert len(recs) == 1
    party = recs[0].party
    assert len(party) == 4
    guids = {m.hero_guid for m in party}
    assert guids == {1, 2, 3, 4}
    assert 50 not in guids and 51 not in guids and 52 not in guids and 53 not in guids

    # Positions must be distinct 1..4, and Plague Doctor / Vestal must be in back ranks (3 or 4)
    assert sorted(m.position for m in party) == [1, 2, 3, 4]
    pos_by_class = {m.hero_class: m.position for m in party}
    assert pos_by_class["plague_doctor"] in (3, 4)
    assert pos_by_class["vestal"] in (3, 4)
    assert pos_by_class["man_at_arms"] in (1, 2)

    # Global trinket uniqueness, class restriction, and no blight_charm equipped in Ruins!
    all_trinkets = [t.id for m in party for t in m.recommended_trinkets]
    assert all_trinkets.count("focus_ring") <= 1
    assert all_trinkets.count("blight_amulet") <= 1
    assert all_trinkets.count("blasphemous_vial") <= 1
    assert "blight_charm" not in all_trinkets
    for m in party:
        assert len(m.recommended_trinkets) <= 2
        if any(t.id == "blasphemous_vial" for t in m.recommended_trinkets):
            assert m.hero_class == "plague_doctor"
        if any(t.id == "blight_amulet" for t in m.recommended_trinkets):
            assert m.hero_class == "plague_doctor"


def test_radiant_mode_allows_lv3_in_apprentice_quest(sample_gamedata: GameData) -> None:
    snap = SaveSnapshot(
        game_mode="radiant", week=5,
        buildings=[BuildingSnapshot(id="stage_coach", unlocked=True)],
        roster=[
            HeroSnapshot(guid=10, name="3级十字军", hero_class="crusader", resolve_level=3, status="available",
                         hp=47, max_hp=47, stress=0, unlocked_combat_skills=["smite", "stunning_blow", "zealous_accusation", "inspiring_cry"]),
            *_make_base_heroes()[:3],
        ],
        quests=[QuestSnapshot(index=1, id="q1", dungeon="crypts", difficulty=1, length=1)],
    )
    recs, _ = optimize_quests(snap, sample_gamedata, "balanced", seed=100)
    assert len(recs) == 1
    assert 10 in {m.hero_guid for m in recs[0].party}


def test_medium_quest_prefers_anti_ambush_hero(sample_gamedata: GameData) -> None:
    # Two identical Highwaymen (matching base stress=10) except guid=20 has bandits_sense and guid=21 does not
    h_amb = HeroSnapshot(
        guid=20, name="警戒强盗", hero_class="highwayman", resolve_level=1, status="available",
        hp=23, max_hp=23, stress=10,
        unlocked_combat_skills=["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"],
        unlocked_camping_skills=["bandits_sense"],
    )
    h_no = HeroSnapshot(
        guid=21, name="普通强盗", hero_class="highwayman", resolve_level=1, status="available",
        hp=23, max_hp=23, stress=10,
        unlocked_combat_skills=["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"],
        unlocked_camping_skills=["encourage"],
    )
    base = [h for h in _make_base_heroes() if h.hero_class != "highwayman"]
    snap = SaveSnapshot(
        game_mode="base", week=6,
        buildings=[BuildingSnapshot(id="stage_coach", unlocked=True)],
        roster=[*base, h_no, h_amb],
        quests=[QuestSnapshot(index=1, id="q_med", dungeon="crypts", difficulty=1, length=2)],
    )
    recs, _ = optimize_quests(snap, sample_gamedata, "steady", seed=2026)
    guids = {m.hero_guid for m in recs[0].party}
    assert 20 in guids and 21 not in guids


def test_high_stress_roster_drafts_healthy_coach_recruits(sample_gamedata: GameData) -> None:
    stressed_roster = [
        HeroSnapshot(guid=1, name="高压十字军", hero_class="crusader", resolve_level=1, status="available",
                     hp=33, max_hp=33, stress=90, unlocked_combat_skills=["smite", "stunning_blow", "zealous_accusation", "inspiring_cry"]),
        HeroSnapshot(guid=2, name="高压强盗", hero_class="highwayman", resolve_level=1, status="available",
                     hp=23, max_hp=23, stress=88, unlocked_combat_skills=["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"]),
        HeroSnapshot(guid=3, name="健康瘟疫", hero_class="plague_doctor", resolve_level=0, status="available",
                     hp=22, max_hp=22, stress=5, unlocked_combat_skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"]),
        HeroSnapshot(guid=4, name="健康修女", hero_class="vestal", resolve_level=0, status="available",
                     hp=24, max_hp=24, stress=5, unlocked_combat_skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
    ]
    coach = [
        HeroSnapshot(guid=101, name="新鲜老兵", hero_class="man_at_arms", resolve_level=0, status="available",
                     hp=31, max_hp=31, stress=0, unlocked_combat_skills=["crush", "rampart", "defender", "bolster"]),
        HeroSnapshot(guid=102, name="新鲜强盗", hero_class="highwayman", resolve_level=0, status="available",
                     hp=23, max_hp=23, stress=0, unlocked_combat_skills=["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"]),
    ]
    snap = SaveSnapshot(
        game_mode="base", week=3,
        buildings=[BuildingSnapshot(id="stage_coach", unlocked=True)],
        roster=stressed_roster, stage_coach_recruits=coach,
        quests=[QuestSnapshot(index=1, id="q1", dungeon="crypts", difficulty=1, length=1)],
    )
    recs, _ = optimize_quests(snap, sample_gamedata, "balanced", seed=55)
    party = recs[0].party
    recruited = [m for m in party if m.is_recruit_from_coach]
    assert len(recruited) >= 2
    assert {m.hero_guid for m in recruited} == {101, 102}


def test_risk_mode_steady_vs_bold_changes_quest_preference(sample_gamedata: GameData) -> None:
    snap = SaveSnapshot(
        game_mode="base", week=4,
        buildings=[BuildingSnapshot(id="stage_coach", unlocked=True)],
        roster=_make_base_heroes(),
        quests=[
            QuestSnapshot(
                index=1, id="safe_short", dungeon="crypts", difficulty=1, length=1,
                rewards={"gold": 3000, "heirlooms": {"deed": 1}, "trinkets": []},
            ),
            QuestSnapshot(
                index=2, id="risky_long", dungeon="weald", difficulty=1, length=3,
                rewards={"gold": 7500, "heirlooms": {"deed": 3, "portrait": 2}, "trinkets": []},
            ),
        ],
    )
    steady_recs, _ = optimize_quests(snap, sample_gamedata, "steady", seed=999)
    bold_recs, _ = optimize_quests(snap, sample_gamedata, "bold", seed=999)
    assert steady_recs[0].quest_id == "safe_short"
    assert bold_recs[0].quest_id == "risky_long"


def test_suicidal_underleveled_quest_never_beats_winnable_quest_even_in_bold(sample_gamedata: GameData) -> None:
    """Zero-completion-rate wipe quests must not count full completion rewards or outrank winnable quests."""
    snap = SaveSnapshot(
        game_mode="base", week=4,
        buildings=[BuildingSnapshot(id="stage_coach", unlocked=True)],
        roster=_make_base_heroes(),
        quests=[
            QuestSnapshot(
                index=0, id="plot_darkest_dungeon_1", dungeon="darkestdungeon", difficulty=6, length=2,
                rewards={"gold": 15000, "heirlooms": {"crest": 18}, "trinkets": ["focus_ring"]},
            ),
            QuestSnapshot(
                index=1, id="safe_short", dungeon="crypts", difficulty=1, length=1,
                rewards={"gold": 3000, "heirlooms": {"deed": 1}, "trinkets": []},
            ),
        ],
    )
    for mode in ("steady", "balanced", "bold"):
        recs, _ = optimize_quests(snap, sample_gamedata, mode, seed=999)
        assert recs[0].quest_id == "safe_short", f"{mode} must reject suicidal DD1 for Lv1 squad"


def test_full_roster_with_overleveled_and_dead_heroes_blocks_understrength_party(sample_gamedata: GameData) -> None:
    # 9 living heroes (cap=9 -> free_slots=0), only 2 eligible Lv1 + 7 healthy Lv3 (non-dismissible),
    # plus 2 dead/missing heroes (must NOT consume slots) and 3 Stage Coach recruits.
    # Cannot recruit into full 9/9 roster with 0 dismissible heroes, and <4 eligible heroes MUST NOT embark!
    roster = [
        HeroSnapshot(guid=1, name="可用瘟疫", hero_class="plague_doctor", resolve_level=1, status="available",
                     hp=22, max_hp=22, stress=10, unlocked_combat_skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"]),
        HeroSnapshot(guid=2, name="可用修女", hero_class="vestal", resolve_level=1, status="available",
                     hp=24, max_hp=24, stress=10, unlocked_combat_skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
        *[
            HeroSnapshot(guid=10 + i, name=f"高阶老兵{i}", hero_class="man_at_arms", resolve_level=3, status="available",
                         hp=40, max_hp=40, stress=0, unlocked_combat_skills=["crush", "rampart", "defender", "bolster"])
            for i in range(7)
        ],
        HeroSnapshot(guid=98, name="阵亡英雄", hero_class="crusader", resolve_level=1, status="dead", hp=0, max_hp=33),
        HeroSnapshot(guid=99, name="失踪英雄", hero_class="crusader", resolve_level=1, status="missing", hp=33, max_hp=33),
    ]
    coach = [
        HeroSnapshot(guid=201, name="马车强盗1", hero_class="highwayman", resolve_level=0, status="available",
                     hp=23, max_hp=23, stress=0, unlocked_combat_skills=["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"]),
        HeroSnapshot(guid=202, name="马车老兵2", hero_class="man_at_arms", resolve_level=0, status="available",
                     hp=31, max_hp=31, stress=0, unlocked_combat_skills=["crush", "rampart", "defender", "bolster"]),
        HeroSnapshot(guid=203, name="马车强盗3", hero_class="highwayman", resolve_level=0, status="available",
                     hp=23, max_hp=23, stress=0, unlocked_combat_skills=["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"]),
    ]
    snap = SaveSnapshot(
        game_mode="base", week=5,
        buildings=[BuildingSnapshot(id="stage_coach", unlocked=True, upgrades={"rostersize": 0}),
                   BuildingSnapshot(id="guild", unlocked=False)],
        roster=roster, stage_coach_recruits=coach,
        quests=[QuestSnapshot(index=1, id="q_app", dungeon="crypts", difficulty=1, length=1)],
    )
    recs, warns = optimize_quests(snap, sample_gamedata, "balanced", seed=42)
    assert recs == []
    assert any("不足 4 人" in w.message for w in warns)


def test_vestal_keeps_rank3_main_heal_and_avoids_point_blank_pushback(sample_gamedata: GameData) -> None:
    gd = sample_gamedata.model_copy(deep=True)
    gd.heroes["vestal"].combat_skills["gods_hand"] = [
        CombatSkillLevel(id="gods_hand", level=0, atk=0.90, dmg_mod=-0.50, launch_ranks=[1, 2], target_spec="123")
    ]
    gd.heroes["vestal"].combat_skills["gods_illumination"] = [
        CombatSkillLevel(id="gods_illumination", level=0, atk=0.90, dmg_mod=-0.75, launch_ranks=[1, 2, 3], target_spec="1234")
    ]
    gd.heroes["highwayman"].combat_skills["point_blank_shot"] = [
        CombatSkillLevel(id="point_blank_shot", level=0, atk=0.95, dmg_mod=0.50, launch_ranks=[1], target_spec="1", move_back=1)
    ]

    snap = SaveSnapshot(
        game_mode="base", week=3,
        buildings=[BuildingSnapshot(id="stage_coach", unlocked=True), BuildingSnapshot(id="guild", unlocked=False)],
        roster=[
            HeroSnapshot(guid=7, name="瘟疫", hero_class="plague_doctor", resolve_level=1, status="available",
                         hp=22, max_hp=22, stress=20, unlocked_combat_skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"]),
            HeroSnapshot(guid=2, name="Dismas", hero_class="highwayman", resolve_level=1, status="available",
                         hp=23, max_hp=23, stress=20, unlocked_combat_skills=["grape_shot_blast", "opened_vein", "pistol_shot", "wicked_slice"]),
            HeroSnapshot(guid=13, name="帕米拉", hero_class="highwayman", resolve_level=0, status="available",
                         hp=23, max_hp=23, stress=0, unlocked_combat_skills=["opened_vein", "pistol_shot", "point_blank_shot", "wicked_slice"]),
            HeroSnapshot(guid=14, name="帕申莱", hero_class="vestal", resolve_level=0, status="available",
                         hp=24, max_hp=24, stress=0, unlocked_combat_skills=["divine_grace", "gods_comfort", "gods_hand", "gods_illumination"]),
        ],
        quests=[QuestSnapshot(index=4, id="q_ruins_short", dungeon="crypts", difficulty=1, length=1)],
    )
    recs, _ = optimize_quests(snap, gd, "balanced", seed=123)
    pos_by_guid = {m.hero_guid: m.position for m in recs[0].party}
    # Vestal MUST be in rank 3 or 4 so divine_grace is usable and rank-1 point_blank_shot never pushes her into rank 1
    assert pos_by_guid[14] in (3, 4), f"Vestal placed at rank {pos_by_guid[14]}"
    assert pos_by_guid[7] in (3, 4)
    assert pos_by_guid[2] in (1, 2) and pos_by_guid[13] in (1, 2)
