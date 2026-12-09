"""Unit tests for data-driven buff/quirk/trinket scoring and boss tactical rules."""

from __future__ import annotations

from dd1_calc.boss_rules import evaluate_boss_checks
from dd1_calc.gamedata import BuffDef, GameData, QuirkDef
from dd1_calc.models import HeroQuirk, PartyMemberPlan, QuestSnapshot, SkillPlanItem
from dd1_calc.scoring import evaluate_buff_ids, score_quirk, score_trinket


def test_dynamic_buff_scoring_and_unquantified_notes(sample_gamedata: GameData) -> None:
    # Dynamic trinket scoring from gamedata.buffs (not hardcoded)
    val_spd, d_spd = score_trinket("speed_stone", sample_gamedata, hero_class="highwayman")
    val_acc, d_acc = score_trinket("focus_ring", sample_gamedata, hero_class="highwayman")
    assert val_spd > 0.0 and d_spd.spd == 1.0
    assert val_acc > val_spd and d_acc.acc == 0.10

    # Class restriction enforced dynamically (real ID: blasphemous_vial)
    wrong_cls, _ = score_trinket("blasphemous_vial", sample_gamedata, hero_class="crusader")
    right_cls, _ = score_trinket("blasphemous_vial", sample_gamedata, hero_class="plague_doctor")
    assert wrong_cls < -500.0 and right_cls > 5.0

    # Regional resistance weighting: blight_charm (+20% blight res, -2% dodge) is negative in Ruins, positive in Weald
    bc_ruins, _ = score_trinket("blight_charm", sample_gamedata, hero_class="highwayman", dungeon="crypts")
    bc_weald, _ = score_trinket("blight_charm", sample_gamedata, hero_class="highwayman", dungeon="weald")
    assert bc_ruins < 0.0 < bc_weald

    # DD2 Talisman of the Flame (dd_trinket) scores strongly in DD2 and generically, not 0.00
    dd_val_dd2, _ = score_trinket("dd_trinket", sample_gamedata, dungeon="darkestdungeon", boss_key="dd2")
    dd_val_gen, _ = score_trinket("dd_trinket", sample_gamedata)
    dd_val_ruins, _ = score_trinket("dd_trinket", sample_gamedata, dungeon="crypts")
    assert dd_val_dd2 > 50.0 and dd_val_gen > 20.0 and dd_val_ruins == 0.0

    # Unquantified exotic buffs & conditional rules MUST be preserved explicitly
    _, exotic_delta = score_trinket("exotic_charm", sample_gamedata, hero_class="highwayman")
    assert len(exotic_delta.unquantified) >= 2
    assert any("异界护符" in note for note in exotic_delta.unquantified)

    # Conditional dungeon/enemy quirk activates strictly in matching context
    q_ruins = HeroQuirk(id="ruins_phobe", name_zh="遗迹恐惧", is_positive=False)
    s_crypts, _, _ = score_quirk(q_ruins, sample_gamedata, dungeon="crypts")
    s_cove, _, _ = score_quirk(q_ruins, sample_gamedata, dungeon="cove")
    assert s_crypts < s_cove

    # Behavioral quirk (kleptomaniac) keeps original Chinese description in unquantified_notes
    q_klep = HeroQuirk(id="kleptomaniac", name_zh="盗窃癖", is_positive=False)
    s_klep, d_klep, note = score_quirk(q_klep, sample_gamedata, dungeon="crypts")
    assert s_klep < -10.0
    assert note is not None and "盗窃癖" in note and "偷走" in note
    assert any("盗窃癖" in u for u in d_klep.unquantified)


def test_boss_rules_swine_pounder_siren_vvulf_dd2(sample_gamedata: GameData) -> None:
    # Swine Prince: catches Riposte (real ID duelist_advance) and rank-4 AoE
    swine_q = QuestSnapshot(index=1, id="kill_swine_prince", dungeon="warrens", quest_type="kill_boss", difficulty=1, length=2)
    bad_party = [
        PartyMemberPlan(position=4, hero_guid=1, name="瘟疫", hero_class="plague_doctor", class_name_zh="瘟疫医生",
                        recommended_skills=[SkillPlanItem(id="blinding_gas", name_zh="致盲毒气")]),
        PartyMemberPlan(position=2, hero_guid=2, name="强盗", hero_class="highwayman", class_name_zh="强盗",
                        recommended_skills=[SkillPlanItem(id="duelist_advance", name_zh="决斗者进击")]),
    ]
    swine_checks = evaluate_boss_checks(swine_q, bad_party, sample_gamedata)
    assert len(swine_checks) == 2
    assert all(not c.passed for c in swine_checks)

    # Vvulf & DD2 require TRUE guard-ally skill (Antiquarian protect_me MUST NOT pass!)
    vvulf_q = QuestSnapshot(index=2, id="plot_quest_town_invasion_0", dungeon="town", quest_type="kill_boss", difficulty=6, length=3)
    dd2_q = QuestSnapshot(index=3, id="plot_darkest_dungeon_2", dungeon="darkestdungeon", quest_type="plot_quest", difficulty=6, length=3)
    protect_me_party = [
        *bad_party,
        PartyMemberPlan(position=3, hero_guid=9, name="古董商", hero_class="antiquarian", class_name_zh="古董商",
                        recommended_skills=[SkillPlanItem(id="protect_me", name_zh="保护我！")]),
    ]
    no_guard_checks = evaluate_boss_checks(vvulf_q, protect_me_party, sample_gamedata)
    assert any("守护" in c.name and not c.passed and "保护我" in c.detail for c in no_guard_checks)

    guard_party = [
        *bad_party,
        PartyMemberPlan(position=1, hero_guid=3, name="老兵", hero_class="man_at_arms", class_name_zh="老兵",
                        recommended_skills=[SkillPlanItem(id="defender", name_zh="守护")]),
    ]
    dd2_checks = evaluate_boss_checks(dd2_q, guard_party, sample_gamedata)
    assert any("守护" in c.name and c.passed for c in dd2_checks)
    assert any("火焰护符" in c.name and not c.passed for c in dd2_checks)

    # Siren Holy Water & debuff bait check
    siren_q = QuestSnapshot(index=4, id="kill_siren_1", dungeon="cove", quest_type="kill_boss", difficulty=1, length=2)
    siren_checks = evaluate_boss_checks(siren_q, guard_party, sample_gamedata)
    assert any("圣水" in c.name for c in siren_checks)

    # Pounder backline reach check (no class whitelist; uses actual skills)
    pounder_q = QuestSnapshot(index=5, id="kill_brigand_pounder", dungeon="weald", quest_type="kill_boss", difficulty=1, length=2)
    pounder_checks = evaluate_boss_checks(pounder_q, bad_party, sample_gamedata)
    assert any("3-4 号位" in c.name and not c.passed for c in pounder_checks)


def test_in_rank_buff_zero_based_to_one_based_mapping(sample_gamedata: GameData) -> None:
    gd = sample_gamedata.model_copy(deep=True)
    gd.buffs["RANK1_DMG"] = BuffDef(
        id="RANK1_DMG", stat_type="combat_stat_multiply", stat_sub_type="damage_high",
        amount=0.20, rule_type="in_rank", rule_float=0.0,
    )
    gd.buffs["RANK4_ACC"] = BuffDef(
        id="RANK4_ACC", stat_type="combat_stat_add", stat_sub_type="attack_rating",
        amount=0.10, rule_type="in_rank", rule_float=3.0,
    )
    gd.buffs["NOT_RANK1_SPD"] = BuffDef(
        id="NOT_RANK1_SPD", stat_type="combat_stat_add", stat_sub_type="speed_rating",
        amount=2.0, rule_type="in_rank", rule_float=0.0, is_false_rule=True,
    )

    # rule_float=0.0 activates ONLY at 1-based position 1
    assert evaluate_buff_ids(["RANK1_DMG"], gd, "测试", position=1).dmg_mult > 0.0
    for pos in (2, 3, 4):
        assert evaluate_buff_ids(["RANK1_DMG"], gd, "测试", position=pos).dmg_mult == 0.0

    # rule_float=3.0 activates ONLY at 1-based position 4
    assert evaluate_buff_ids(["RANK4_ACC"], gd, "测试", position=4).acc == 0.10
    for pos in (1, 2, 3):
        assert evaluate_buff_ids(["RANK4_ACC"], gd, "测试", position=pos).acc == 0.0

    # is_false_rule=True with rule_float=0.0 disables at position 1 and enables at 2..4
    assert evaluate_buff_ids(["NOT_RANK1_SPD"], gd, "测试", position=1).spd == 0.0
    assert evaluate_buff_ids(["NOT_RANK1_SPD"], gd, "测试", position=2).spd == 2.0


def test_unquantified_notes_render_clean_chinese_without_raw_keys(sample_gamedata: GameData) -> None:
    gd = sample_gamedata.model_copy(deep=True)
    gd.buffs["Q_MONSTER_CNT"] = BuffDef(
        id="Q_MONSTER_CNT", stat_type="stress_dmg_received_percent", amount=0.20,
        rule_type="monster_type_count_min",
    )
    gd.buffs["Q_STRESS_FOOD"] = BuffDef(
        id="Q_STRESS_FOOD", stat_type="food_consumption_percent", amount=-1.0,
        rule_type="stress_above",
    )
    gd.buffs["Q_WEAPON_DISC"] = BuffDef(
        id="Q_WEAPON_DISC", stat_type="upgrade_discount", stat_sub_type="weapon",
        amount=0.20, rule_type="always",
    )
    gd.quirks["q_test_unq"] = QuirkDef(
        id="q_test_unq", is_positive=False, buffs=["Q_MONSTER_CNT", "Q_STRESS_FOOD", "Q_WEAPON_DISC"],
    )
    _, delta, _ = score_quirk(HeroQuirk(id="q_test_unq", name_zh="测试怪癖"), gd)
    joined = " | ".join(delta.unquantified)
    assert "受到压力" in joined and "食物消耗" in joined and "武器升级费用折扣" in joined
    for banned in ("monster_type_count_min", "stress_above", "upgrade_discount", "stress_dmg_received_percent", "food_consumption_percent"):
        assert banned not in joined
