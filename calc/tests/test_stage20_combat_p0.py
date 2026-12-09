"""Stage 2.0 Combat P0 regression suite (B1-B5) validated against real data/gamedata.json."""

from __future__ import annotations

from pathlib import Path

import pytest

from dd1_calc import combat_threats, scoring
from dd1_calc.boss_rules import _triggers_wilbur_retaliation, evaluate_boss_checks
from dd1_calc.combat_threats import (
    DUNGEON_BACKLINE_MONSTERS,
    dungeon_monster_pool_ids,
    monster_stress_damage,
    resolve_dungeon_threat,
)
from dd1_calc.cpsat_trinkets import find_position_sensitive_trinkets
from dd1_calc.gamedata import BuffDef, GameData, TrinketDef, load_gamedata, parse_target_spec
from dd1_calc.models import (
    BuildingSnapshot,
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
from dd1_calc.scoring import (
    evaluate_buff_ids,
    heirloom_name_zh,
    score_quest_rewards,
    score_quirk,
    score_trinket,
)
from dd1_calc.scoring_labels import format_buff_zh, resistance_name_zh
from dd1_calc.skill_profiles import (
    build_hero_combat_metrics,
    get_hero_skill_capabilities,
    resolve_skill_capability,
)

REAL_GAMEDATA_PATH = Path(__file__).resolve().parents[2] / "data" / "gamedata.json"


@pytest.fixture(scope="module")
def real_gd() -> GameData:
    if not REAL_GAMEDATA_PATH.is_file():
        pytest.skip(f"Real gamedata.json not found at {REAL_GAMEDATA_PATH}")
    gd, warns = load_gamedata(str(REAL_GAMEDATA_PATH))
    assert not warns, f"Unexpected gamedata load warnings: {warns}"
    assert len(gd.heroes) == 16 and len(gd.monsters) >= 200
    return gd


def _make_hero(
    guid: int,
    name: str,
    cls: str,
    lv: int = 2,
    stress: float = 0.0,
    skills: list[str] | None = None,
    trinkets: list[str] | None = None,
    quirks: list[HeroQuirk] | None = None,
) -> HeroSnapshot:
    return HeroSnapshot(
        guid=guid, name=name, hero_class=cls, resolve_level=lv, status="available",
        hp=30.0, base_max_hp=30.0, max_hp=30.0, stress=stress,
        unlocked_combat_skills=skills or [], selected_combat_skills=skills or [],
        trinkets=trinkets or [], quirks=quirks or [],
    )


def test_b1_real_monster_pools_and_exact_stress_no_fake_override(real_gd: GameData) -> None:
    assert not hasattr(combat_threats, "_DEFAULT_PROFILES")

    # 1. Invalid monster IDs removed; Darkest Dungeon uses real _D variants.
    assert "pelagic_shaman" not in DUNGEON_BACKLINE_MONSTERS["cove"]
    assert "cultist_priest" not in DUNGEON_BACKLINE_MONSTERS["darkestdungeon"]
    assert "polyp" not in DUNGEON_BACKLINE_MONSTERS["darkestdungeon"]
    for dd_id in ("cultist_shrouded_D", "cultist_harpy_D", "cell_white_D", "totem_attack_D"):
        assert dd_id in DUNGEON_BACKLINE_MONSTERS["darkestdungeon"]

    # 2. 100% of monster pool IDs across all 5 regions + town_invasion exist in real gamedata.json.
    region_diffs = [
        ("crypts", (1, 3, 5)),
        ("weald", (1, 3, 5)),
        ("warrens", (1, 3, 5)),
        ("cove", (1, 3, 5)),
        ("darkestdungeon", (6,)),
        ("town_invasion", (6,)),
    ]
    for dungeon, diffs in region_diffs:
        for diff in diffs:
            pool_ids = dungeon_monster_pool_ids(dungeon, diff)
            assert pool_ids, f"Empty pool for {dungeon} diff={diff}"
            for mid in pool_ids:
                assert mid in real_gd.monsters, f"Missing monster ID in real gamedata: {mid}"

    # 3. Stress reads exact effects[*].stress_amount (never overridden upward by fake fallback).
    expected_stress = {
        ("crypts", 1): 15.0, ("crypts", 3): 15.0, ("crypts", 5): 15.0,
        ("weald", 1): 10.0, ("weald", 3): 10.0, ("weald", 5): 10.0,
        ("warrens", 1): 5.0, ("warrens", 3): 5.0, ("warrens", 5): 5.0,
        ("cove", 1): 15.0, ("cove", 3): 15.0, ("cove", 5): 15.0,
        ("darkestdungeon", 6): 15.0,
    }
    for (dungeon, diff), exp_s in expected_stress.items():
        prof = resolve_dungeon_threat(real_gd, dungeon, diff)
        assert prof.backline_stress_dmg == pytest.approx(exp_s), (
            f"{dungeon} diff={diff}: got {prof.backline_stress_dmg}, expected {exp_s}"
        )

    # Monsters without stress effects report strictly 0.0.
    assert monster_stress_damage(real_gd.monsters["cell_white_D"], real_gd) == 0.0
    assert monster_stress_damage(real_gd.monsters["totem_attack_D"], real_gd) == 0.0

    # Frontline stats come directly from real monsters (not fake hardcoded table).
    crypts_t = resolve_dungeon_threat(real_gd, "crypts", 1)
    assert crypts_t.frontline_hp == real_gd.monsters["skeleton_militia_A"].hp
    weald_t = resolve_dungeon_threat(real_gd, "weald", 1)
    assert weald_t.frontline_prot == pytest.approx(real_gd.monsters["fungal_bloat_A"].prot)
    dd_t = resolve_dungeon_threat(real_gd, "darkestdungeon", 6)
    assert dd_t.frontline_hp == real_gd.monsters["cultist_warlord_D"].hp


def test_b2_wilbur_retaliation_exact_10_skills_and_flare_counter_bonus(real_gd: GameData) -> None:
    triggered_raw: set[tuple[str, str]] = set()
    triggered_cap: set[tuple[str, str]] = set()
    safe_single_rank4: list[tuple[str, str]] = []

    for hcls, hdef in sorted(real_gd.heroes.items()):
        for sid, levels in sorted(hdef.combat_skills.items()):
            if not levels:
                continue
            sk = levels[0]
            cap = resolve_skill_capability(real_gd, hcls, sid, 0)
            hit_raw = _triggers_wilbur_retaliation(sk, real_gd)
            hit_cap = _triggers_wilbur_retaliation(cap, real_gd)
            assert hit_raw == hit_cap, f"Mismatch between CombatSkillLevel and SkillCapability for {hcls}.{sid}"
            if hit_raw:
                triggered_raw.add((hcls, sid))
                triggered_cap.add((hcls, sid))
            else:
                spec = parse_target_spec(sk.target_spec)
                if (
                    not spec.is_friendly
                    and not spec.is_self
                    and 4 in spec.ranks
                    and not (spec.is_aoe or spec.is_random or tuple(spec.ranks) == (4,))
                ):
                    safe_single_rank4.append((hcls, sid))

    expected_10 = {
        ("arbalest", "blindfire"),
        ("arbalest", "suppressing_fire"),
        ("hellion", "iron_swan"),
        ("houndmaster", "hounds_harry"),
        ("man_at_arms", "bellow"),
        ("musketeer", "sidearm"),
        ("musketeer", "smokescreen"),
        ("occultist", "abyssal_artillery"),
        ("plague_doctor", "blinding_gas"),
        ("plague_doctor", "plague_grenade"),
    }
    assert triggered_raw == expected_10 and len(triggered_raw) == 10
    assert triggered_cap == expected_10
    assert len(safe_single_rank4) == 25

    # Must explicitly allow arbalest.flare, musketeer.skeet_shot, jester.solo.
    for hcls, sid in (("arbalest", "flare"), ("musketeer", "skeet_shot"), ("jester", "solo")):
        assert _triggers_wilbur_retaliation(real_gd.heroes[hcls].combat_skills[sid][0], real_gd) is False
        assert _triggers_wilbur_retaliation(resolve_skill_capability(real_gd, hcls, sid), real_gd) is False

    # clears_mark detected strictly from eff.untag.
    assert resolve_skill_capability(real_gd, "arbalest", "flare").clears_mark is True
    assert resolve_skill_capability(real_gd, "musketeer", "skeet_shot").clears_mark is True
    assert resolve_skill_capability(real_gd, "arbalest", "sniper_shot").clears_mark is False

    # End-to-end Swine Prince CP-SAT: equips flare / skeet_shot (+260 bonus) and passes boss checks.
    swine_q = QuestSnapshot(index=1, id="plot_kill_swine_prince_1", dungeon="warrens", quest_type="kill_boss", difficulty=1, length=2)
    snap = SaveSnapshot(
        game_mode="base", week=10, wallet=Wallet(gold=20000),
        buildings=[BuildingSnapshot(id="stage_coach", unlocked=True), BuildingSnapshot(id="guild", unlocked=True)],
        roster=[
            _make_hero(1, "十字军", "crusader", 2, skills=["smite", "stunning_blow", "battle_heal", "inspiring_cry"]),
            _make_hero(2, "弩手", "arbalest", 2, skills=["sniper_shot", "sniper_mark", "battlefield_bandage", "flare", "blindfire", "suppressing_fire"]),
            _make_hero(3, "火枪手", "musketeer", 2, skills=["aimed_shot", "call_the_shot", "patch_up", "skeet_shot", "sidearm", "smokescreen"]),
            _make_hero(4, "老兵", "man_at_arms", 2, skills=["crush", "rampart", "defender", "bolster", "bellow", "retribution"]),
        ],
        quests=[swine_q],
    )
    recs, _ = optimize_quests(snap, real_gd, "balanced", seed=321)
    assert len(recs) == 1
    assert all(c.passed for c in recs[0].boss_checks)
    skills_by_cls = {m.hero_class: {s.id for s in m.recommended_skills} for m in recs[0].party}
    assert "flare" in skills_by_cls["arbalest"]
    assert "blindfire" not in skills_by_cls["arbalest"] and "suppressing_fire" not in skills_by_cls["arbalest"]
    assert "skeet_shot" in skills_by_cls["musketeer"]
    assert "sidearm" not in skills_by_cls["musketeer"] and "smokescreen" not in skills_by_cls["musketeer"]
    assert "bellow" not in skills_by_cls["man_at_arms"] and "retribution" not in skills_by_cls["man_at_arms"]

    # Boss check explicitly catches blindfire & iron_swan while passing flare.
    bad_party = [
        PartyMemberPlan(position=1, hero_guid=1, name="恶女", hero_class="hellion", class_name_zh="恶女",
                        recommended_skills=[SkillPlanItem(id="iron_swan", name_zh="铁天鹅")]),
        PartyMemberPlan(position=4, hero_guid=2, name="弩手", hero_class="arbalest", class_name_zh="弩手",
                        recommended_skills=[SkillPlanItem(id="blindfire", name_zh="盲射")]),
    ]
    bad_checks = evaluate_boss_checks(swine_q, bad_party, real_gd)
    assert not bad_checks[0].passed and "恶女" in bad_checks[0].detail and "弩手" in bad_checks[0].detail


def test_b3_in_rank_trinket_dynamic_scan_and_cpsat_position_binding(real_gd: GameData) -> None:
    # 1. Dynamic scan finds all 8 non-KS in_rank trinkets plus Kickstarter ones without hardcoding.
    all_pos_ids = find_position_sensitive_trinkets(sorted(real_gd.trinkets.keys()), real_gd)
    expected_non_ks = {
        "boss_prophet", "brawlers_gloves", "guardians_shield", "profane_scroll",
        "selfish_armlet", "snipers_ring", "wrathful_bandana", "wrathful_hat",
    }
    assert expected_non_ks <= all_pos_ids
    assert len(all_pos_ids) > len(expected_non_ks)  # Includes KS in_rank trinkets dynamically.

    # 2. Position-sensitive scoring checks (0-based rule_float -> 1-based position p).
    sniper_r4, _ = score_trinket("snipers_ring", real_gd, hero_class="arbalest", dungeon="crypts", position=4)
    sniper_r1, _ = score_trinket("snipers_ring", real_gd, hero_class="arbalest", dungeon="crypts", position=1)
    assert sniper_r4 > 5.0 and sniper_r1 < 0.0

    prophet_r1, _ = score_trinket("boss_prophet", real_gd, hero_class="crusader", dungeon="crypts", position=1)
    prophet_r4, _ = score_trinket("boss_prophet", real_gd, hero_class="arbalest", dungeon="crypts", position=4)
    assert prophet_r1 <= 0.0 and prophet_r4 > 20.0

    guard_r1, _ = score_trinket("guardians_shield", real_gd, hero_class="man_at_arms", dungeon="crypts", position=1)
    guard_r4, _ = score_trinket("guardians_shield", real_gd, hero_class="man_at_arms", dungeon="crypts", position=4)
    assert guard_r1 <= 0.0 and guard_r4 > 10.0

    # 3. CP-SAT equips snipers_ring on Rank 4 Arbalest (no longer sealed negative!).
    quest = QuestSnapshot(index=1, id="q_ruins", dungeon="crypts", difficulty=1, length=1)
    snap_sniper = SaveSnapshot(
        game_mode="base", week=8, wallet=Wallet(gold=10000),
        buildings=[BuildingSnapshot(id="stage_coach", unlocked=True), BuildingSnapshot(id="guild", unlocked=False)],
        roster=[
            _make_hero(1, "十字军", "crusader", 1, skills=["smite", "stunning_blow", "zealous_accusation", "bulwark_of_faith"]),
            _make_hero(2, "老兵", "man_at_arms", 1, skills=["crush", "rampart", "defender", "bolster"]),
            _make_hero(3, "修女", "vestal", 1, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
            _make_hero(4, "弩手", "arbalest", 1, skills=["sniper_shot", "sniper_mark", "battlefield_bandage", "bola"]),
        ],
        trinket_storage=[
            StorageTrinket(id="snipers_ring", name_zh="狙击戒指", count=1),
            StorageTrinket(id="guardians_shield", name_zh="守卫者之盾", count=1),
        ],
        quests=[quest],
    )
    recs_sniper, _ = optimize_quests(snap_sniper, real_gd, "balanced", seed=101)
    by_cls = {m.hero_class: m for m in recs_sniper[0].party}
    assert by_cls["arbalest"].position == 4
    assert "snipers_ring" in {t.id for t in by_cls["arbalest"].recommended_trinkets}
    assert by_cls["man_at_arms"].position in (1, 2)
    assert "guardians_shield" not in {t.id for t in by_cls["man_at_arms"].recommended_trinkets}

    # 4. When Rank 4 is already full with 2 better trinkets, Rank 1 Crusader MUST NOT equip boss_prophet!
    snap_prophet = snap_sniper.model_copy(deep=True)
    snap_prophet.trinket_storage = [
        StorageTrinket(id="boss_prophet", name_zh="先知之眼", count=2),
        StorageTrinket(id="guardians_shield", name_zh="守卫者之盾", count=1),
    ]
    recs_p, _ = optimize_quests(snap_prophet, real_gd, "balanced", seed=202)
    for m in recs_p[0].party:
        tids = {t.id for t in m.recommended_trinkets}
        if m.position in (1, 2, 3):
            assert "boss_prophet" not in tids, f"Rank {m.position} {m.hero_class} wrongly equipped boss_prophet!"
            assert "guardians_shield" not in tids, f"Rank {m.position} {m.hero_class} wrongly equipped guardians_shield!"


def test_b4_no_phantom_front_attack_independent_dots_and_dual_heal_slots(real_gd: GameData) -> None:
    threat = resolve_dungeon_threat(real_gd, "crypts", 1)

    # 1. No legal frontline attack -> can_hit_front=False, front_acc=0.0 (no 0.85 phantom attack!).
    vestal = _make_hero(1, "纯奶修女", "vestal", 1, skills=["divine_grace", "gods_comfort"])
    v_caps = get_hero_skill_capabilities(vestal, real_gd)
    v_metrics, _ = build_hero_combat_metrics(
        vestal, 4, [v_caps["divine_grace"], v_caps["gods_comfort"]], [], threat, real_gd
    )
    assert v_metrics.can_hit_front is False
    assert v_metrics.front_acc == 0.0
    assert v_metrics.front_dmg_max == 0
    assert v_metrics.front_is_crit_valid is False

    # Dual-slot healing preserved independently (no best_heal * 2.2 compression wiping single_heal!).
    assert v_metrics.single_heal_min == 4 and v_metrics.single_heal_max == 5
    assert v_metrics.aoe_heal_min == 1 and v_metrics.aoe_heal_max == 3

    # Backline-only attacker (blinding_gas + plague_grenade target 3-4 only) also cannot hit front!
    pd = _make_hero(2, "纯后排瘟疫", "plague_doctor", 1, skills=["blinding_gas", "plague_grenade"])
    pd_caps = get_hero_skill_capabilities(pd, real_gd)
    pd_metrics_no_front, _ = build_hero_combat_metrics(
        pd, 4, [pd_caps["blinding_gas"], pd_caps["plague_grenade"]], [], threat, real_gd
    )
    assert pd_metrics_no_front.can_hit_front is False and pd_metrics_no_front.front_acc == 0.0

    # Frontline attacker (Crusader smite) honestly has can_hit_front=True and positive front_acc.
    cru = _make_hero(3, "十字军", "crusader", 1, skills=["smite"])
    c_caps = get_hero_skill_capabilities(cru, real_gd)
    c_metrics, _ = build_hero_combat_metrics(cru, 1, [c_caps["smite"]], [], threat, real_gd)
    assert c_metrics.can_hit_front is True and c_metrics.front_acc == pytest.approx(0.85)

    # 2. Bleed & blight chance modifiers stay strictly independent and preserve negative signs!
    gd_mod = real_gd.model_copy(deep=True)
    gd_mod.buffs["TEST_BLEED_PLUS"] = BuffDef(id="TEST_BLEED_PLUS", stat_type="bleed_chance", amount=0.35, rule_type="always")
    gd_mod.buffs["TEST_BLIGHT_MINUS"] = BuffDef(id="TEST_BLIGHT_MINUS", stat_type="poison_chance", amount=-0.20, rule_type="always")
    gd_mod.trinkets["test_split_dot"] = TrinketDef(id="test_split_dot", buffs=["TEST_BLEED_PLUS", "TEST_BLIGHT_MINUS"])
    pd_m, _ = build_hero_combat_metrics(
        pd, 4, [pd_caps["plague_grenade"]], ["test_split_dot"], threat, gd_mod
    )
    assert pd_m.bleed_chance_mod == pytest.approx(0.35)
    assert pd_m.blight_chance_mod == pytest.approx(-0.20)
    # plague_grenade is a blight skill (base 1.0): MUST apply -0.20 blight mod, NOT +0.35 bleed mod!
    assert pd_m.backline_dot_chance == pytest.approx(pd_caps["plague_grenade"].dot_chance - 0.20)


def test_b5_all_8_resistances_official_heirlooms_healer_quirks_and_isolation(real_gd: GameData) -> None:
    # 1. All 8 resistance types render official Chinese names with ZERO "特殊属性".
    expected_res = {
        "bleed": "流血", "poison": "腐蚀", "stun": "眩晕", "debuff": "减益",
        "move": "位移", "disease": "疾病", "death_blow": "致死", "trap": "陷阱",
    }
    for sub, zh in expected_res.items():
        assert resistance_name_zh(sub, real_gd) == zh
        rendered = format_buff_zh(
            BuffDef(id=f"R_{sub}", stat_type="resistance", stat_sub_type=sub, amount=0.20),
            real_gd,
        )
        assert f"{zh}抗性" in rendered and "特殊属性" not in rendered

    # 2. Mistranslated HEIRLOOM_ZH deleted; official Chinese names used everywhere.
    assert not hasattr(scoring, "HEIRLOOM_ZH")
    for key, zh in (("bust", "雕像"), ("portrait", "画像"), ("deed", "地契"), ("crest", "纹章")):
        assert heirloom_name_zh(key, real_gd) == zh
    q_rew = QuestSnapshot(
        index=1, id="q_h", dungeon="crypts", difficulty=1, length=1,
        rewards=QuestRewards(gold=3000, heirlooms={"bust": 2, "portrait": 3, "deed": 4, "crest": 5}),
    )
    _, detail = score_quest_rewards(q_rew, SaveSnapshot(), real_gd)
    for official in ("雕像", "画像", "地契", "纹章"):
        assert official in detail
    for mistranslated in ("半身像", "肖像", "徽章"):
        assert mistranslated not in detail

    # 3. gift_of_the_healer > 0, higher for healers, and in_camp buff NEVER pollutes combat heal_done!
    q_gift = HeroQuirk(id="gift_of_the_healer", is_positive=True)
    s_healer, d_healer, _ = score_quirk(q_gift, real_gd, is_healer=True, hero_class="vestal")
    s_non_healer, d_non, _ = score_quirk(q_gift, real_gd, is_healer=False, hero_class="leper")
    s_default, _, _ = score_quirk(q_gift, real_gd)
    assert s_healer > 0.0 and s_default > 0.0 and s_healer > s_non_healer
    assert d_healer.heal_done == 0.0 and d_non.heal_done == 0.0
    assert d_healer.camp_heal_done == pytest.approx(0.20)

    # 4. stress_heal_received_percent isolated from outgoing stress_heal (resilient > 0 > ruminator).
    q_res = HeroQuirk(id="resilient", is_positive=True)
    q_rum = HeroQuirk(id="ruminator", is_positive=False)
    s_res, d_res, _ = score_quirk(q_res, real_gd, hero_class="highwayman")
    s_rum, d_rum, _ = score_quirk(q_rum, real_gd, hero_class="highwayman")
    assert d_res.stress_heal == 0.0 and d_res.stress_heal_recv == pytest.approx(0.10)
    assert d_rum.stress_heal == 0.0 and d_rum.stress_heal_recv == pytest.approx(-0.10)
    assert s_res > 0.0 > s_rum

    # in_camp trinket (campers_helmet) also does not pollute combat stress_heal or stress_heal_recv.
    d_camp = evaluate_buff_ids(real_gd.trinkets["campers_helmet"].buffs, real_gd, "营寨头盔")
    assert d_camp.stress_heal == 0.0 and d_camp.stress_heal_recv == 0.0
    assert d_camp.camp_stress_heal_recv == pytest.approx(0.20)
