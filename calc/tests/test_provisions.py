"""Unit tests for roster-aware provisions, free item deductions, and curio cheatsheet."""

from __future__ import annotations

from dd1_calc.gamedata import (
    CombatSkillLevel,
    CurioDef,
    CurioItemInteraction,
    CurioOutcome,
    CurioRecommendation,
    CurioResultEntry,
    EffectDef,
    GameData,
    HeroClassDef,
)
from dd1_calc.models import HeroQuirk, HeroSnapshot, QuestSnapshot
from dd1_calc.provisions import build_provisions
from dd1_calc.skill_profiles import get_hero_skill_capabilities


def _qty_map(plan) -> dict[str, int]:
    return {item.item_id: item.qty for item in plan.items}


def test_hero_free_items_deducted_automatically(sample_gamedata: GameData) -> None:
    quest = QuestSnapshot(index=1, id="q_cove", dungeon="cove", difficulty=1, length=2)

    # Party WITH Crusader (holy_water), Plague Doctor (antivenom), Grave Robber (shovel)
    freebie_party = [
        HeroSnapshot(guid=1, name="十字军", hero_class="crusader", unlocked_combat_skills=["smite"]),
        HeroSnapshot(guid=2, name="瘟疫", hero_class="plague_doctor", unlocked_combat_skills=["blinding_gas", "plague_grenade"]),
        HeroSnapshot(guid=3, name="盗墓", hero_class="grave_robber", unlocked_combat_skills=["thrown_dagger"]),
        HeroSnapshot(guid=4, name="老兵", hero_class="man_at_arms", unlocked_combat_skills=["crush"]),
    ]
    # Baseline party with NO freebie items (and no torch/cure skills)
    plain_party = [
        HeroSnapshot(guid=10, name="强盗1", hero_class="highwayman", unlocked_combat_skills=["wicked_slice", "pistol_shot"]),
        HeroSnapshot(guid=11, name="强盗2", hero_class="highwayman", unlocked_combat_skills=["wicked_slice", "pistol_shot"]),
        HeroSnapshot(guid=12, name="老兵1", hero_class="man_at_arms", unlocked_combat_skills=["crush"]),
        HeroSnapshot(guid=13, name="老兵2", hero_class="man_at_arms", unlocked_combat_skills=["crush"]),
    ]

    free_caps = [list(get_hero_skill_capabilities(h, sample_gamedata).values())[:2] for h in freebie_party]
    plain_caps = [list(get_hero_skill_capabilities(h, sample_gamedata).values())[:2] for h in plain_party]
    # Remove battlefield_medicine from free_caps so we isolate free-item deduction cleanly
    free_caps = [[s for s in sks if not s.clears_bleed and not s.clears_blight] for sks in free_caps]

    res_free = build_provisions(quest, freebie_party, free_caps, sample_gamedata)
    res_plain = build_provisions(quest, plain_party, plain_caps, sample_gamedata)

    free_ids = {f.item_id for f in res_free.free_from_heroes}
    assert {"holy_water", "antivenom", "shovel"} <= free_ids

    q_free = _qty_map(res_free.steady_plan)
    q_plain = _qty_map(res_plain.steady_plan)
    assert q_free.get("shovel", 0) == q_plain.get("shovel", 0) - 1
    assert q_free.get("holy_water", 0) == max(0, q_plain.get("holy_water", 0) - 1)
    assert q_free.get("antivenom", 0) == max(0, q_plain.get("antivenom", 0) - 1)
    assert res_free.budget_plan.total_cost <= res_free.steady_plan.total_cost


def test_plague_doctor_cure_reduces_bandages_and_quirk_adjusts_food(sample_gamedata: GameData) -> None:
    quest = QuestSnapshot(index=1, id="q_cove_med", dungeon="cove", difficulty=1, length=2)
    pd = HeroSnapshot(guid=1, name="瘟疫", hero_class="plague_doctor",
                      unlocked_combat_skills=["blinding_gas", "battlefield_medicine"])
    maa = HeroSnapshot(guid=2, name="老兵", hero_class="man_at_arms", unlocked_combat_skills=["crush"])
    hwm = HeroSnapshot(guid=3, name="强盗", hero_class="highwayman", unlocked_combat_skills=["pistol_shot"])
    vestal_hungry = HeroSnapshot(
        guid=4, name="绦虫修女", hero_class="vestal",
        unlocked_combat_skills=["divine_grace", "dazzling_light"],
        quirks=[HeroQuirk(id="tapeworm", name_zh="绦虫", is_disease=True)],
    )
    vestal_normal = HeroSnapshot(
        guid=5, name="普通修女", hero_class="vestal",
        unlocked_combat_skills=["divine_grace"],
    )

    pd_caps = [
        [get_hero_skill_capabilities(pd, sample_gamedata)["battlefield_medicine"]],
        [get_hero_skill_capabilities(maa, sample_gamedata)["crush"]],
        [get_hero_skill_capabilities(hwm, sample_gamedata)["pistol_shot"]],
        [get_hero_skill_capabilities(vestal_normal, sample_gamedata)["divine_grace"]],
    ]
    no_cure_caps = [
        [get_hero_skill_capabilities(pd, sample_gamedata)["blinding_gas"]],
        [get_hero_skill_capabilities(maa, sample_gamedata)["crush"]],
        [get_hero_skill_capabilities(hwm, sample_gamedata)["pistol_shot"]],
        [get_hero_skill_capabilities(vestal_hungry, sample_gamedata)["dazzling_light"]],
    ]

    plan_with_cure = build_provisions(quest, [pd, maa, hwm, vestal_normal], pd_caps, sample_gamedata)
    plan_no_cure_hungry = build_provisions(quest, [pd, maa, hwm, vestal_hungry], no_cure_caps, sample_gamedata)

    # Plague Doctor battlefield_medicine cuts bandages
    assert _qty_map(plan_with_cure.steady_plan).get("bandage", 0) < _qty_map(plan_no_cure_hungry.steady_plan).get("bandage", 0)
    # Tapeworm increases food; Dazzling Light reduces torches
    assert _qty_map(plan_no_cure_hungry.steady_plan)["provision"] > _qty_map(plan_with_cure.steady_plan)["provision"]
    assert _qty_map(plan_no_cure_hungry.steady_plan)["torch"] < _qty_map(plan_with_cure.steady_plan)["torch"]
    # Medium quest reserves secret room key
    key_item = next(i for i in plan_with_cure.steady_plan.items if i.item_id == "skeleton_key")
    assert "隐藏房" in key_item.reason


def test_curio_cheatsheet_generated_from_gamedata(sample_gamedata: GameData) -> None:
    quest = QuestSnapshot(index=1, id="q_ruins", dungeon="crypts", difficulty=1, length=1)
    res = build_provisions(quest, [], [], sample_gamedata)
    cs = res.curio_cheatsheet
    assert any(tip.curio_zh == "炼金台" and tip.item_zh == "药草" for tip in cs.must_use_item)
    assert any(tip.curio_zh == "盔甲架" for tip in cs.safe_barehand)
    assert any(tip.curio_zh == "书堆" for tip in cs.avoid)


def test_blight_and_spotlight_skills_never_trigger_adds_torch(sample_gamedata: GameData) -> None:
    gd = sample_gamedata.model_copy(deep=True)
    gd.effects["PD Single Blight 1"] = EffectDef(name="PD Single Blight 1", dot_poison=4)
    gd.effects["Jester Spotlight 1"] = EffectDef(name="Jester Spotlight 1", raw_fields={})
    gd.heroes["jester"] = HeroClassDef(
        id="jester",
        combat_skills={
            "solo": [CombatSkillLevel(id="solo", launch_ranks=[3, 4], target_spec="1234", effects=["Jester Spotlight 1"])],
        },
    )

    pd = HeroSnapshot(guid=7, name="瘟疫", hero_class="plague_doctor")
    pd_caps = get_hero_skill_capabilities(pd, gd)
    assert pd_caps["noxious_blast"].adds_torch is False
    assert pd_caps["plague_grenade"].adds_torch is False

    jester = HeroSnapshot(guid=8, name="小丑", hero_class="jester")
    assert get_hero_skill_capabilities(jester, gd)["solo"].adds_torch is False

    vestal = HeroSnapshot(guid=9, name="修女", hero_class="vestal")
    v_caps = get_hero_skill_capabilities(vestal, gd)
    assert v_caps["dazzling_light"].adds_torch is True

    # Short quest with 1 Vestal + 1 PD: only 1 torch hero (-2 torches -> 6 torches steady, NOT 4!)
    quest = QuestSnapshot(index=1, id="q_short", dungeon="crypts", difficulty=1, length=1)
    prov = build_provisions(
        quest,
        [pd, vestal],
        [[pd_caps["noxious_blast"], pd_caps["plague_grenade"]], [v_caps["dazzling_light"]]],
        gd,
    )
    torch_item = next(i for i in prov.steady_plan.items if i.item_id == "torch")
    assert torch_item.qty == 6
    assert "1 人有加光技能" in torch_item.reason


def test_curio_cheatsheet_maps_region_filters_specials_and_reuses_rust_advice(sample_gamedata: GameData) -> None:
    gd = sample_gamedata.model_copy(deep=True)
    gd.curios = {
        "alchemy_table": CurioDef(
            id="alchemy_table", display_name="Alchemy Table", name_zh="炼金桌", region="Ruins",
            barehand_risk="high", barehand_summary="徒手高危（负面概率 50%）",
            recommended_interactions=[CurioRecommendation(item_id="medicinal_herbs", item_name_zh="药草", effect_summary="稳定战利品（B×2）")],
            warnings=["徒手高危（负面概率 50%）"],
        ),
        "decorative_urn": CurioDef(
            id="decorative_urn", display_name="Decorative Urn", name_zh="装饰瓮", region="Ruins",
            barehand_risk="mixed", barehand_summary="徒手喜忧参半",
            recommended_interactions=[CurioRecommendation(item_id="holy_water", item_name_zh="圣水", effect_summary="稳定战利品（GT×2）")],
            warnings=["避坑警告：使用铁铲会强制染上负面怪癖【内疚】！"],
        ),
        "suit_of_armor": CurioDef(
            id="suit_of_armor", display_name="Suit of Armor", name_zh="一套盔甲", region="Ruins",
            barehand_risk="safe", barehand_summary="徒手安全（正面收益概率 100%）",
            barehand_outcomes=[CurioOutcome(result_type="Effect", chance=0.75, results=[CurioResultEntry(value="Armor Buff", weight_or_draws=1.0)])],
        ),
        "tutorial_food": CurioDef(
            id="tutorial_food", display_name="Tutorial Food", name_zh="Tutorial Food", region="Ruins",
            barehand_risk="safe", barehand_summary="徒手安全",
        ),
        "incursion_knapsack": CurioDef(
            id="incursion_knapsack", display_name="Incursion Knapsack", name_zh="抢来的背包", region="ALL",
            barehand_risk="safe", barehand_summary="徒手安全",
        ),
        "crate": CurioDef(
            id="crate", display_name="Crate", name_zh="Crate", region="ALL",
            barehand_risk="safe", barehand_summary="徒手安全（正面收益概率 75%）",
        ),
        "locked_strongbox": CurioDef(
            id="locked_strongbox", display_name="Locked Strongbox", name_zh="锁上的保险箱", region="ALL",
            barehand_risk="high", barehand_summary="徒手高危",
            item_interactions=[CurioItemInteraction(item_id="shovel", result_type="Loot", tracker_id="nothing")],
            recommended_interactions=[CurioRecommendation(item_id="skeleton_key", item_name_zh="万能钥匙", effect_summary="稳定战利品（A×3）")],
            warnings=["注意：使用铁铲存在损毁战利品/空手风险，优先使用更稳妥道具。"],
        ),
        "shamblers_altar": CurioDef(
            id="shamblers_altar", display_name="Shambler's Altar", name_zh="“跛行者”祭坛", region="ALL",
            barehand_risk="none", barehand_summary="徒手无任何效果",
            item_interactions=[CurioItemInteraction(item_id="torch", result_type="Summon", tracker_id="summon")],
            warnings=["高危警告：严禁随意使用火把，会直接召唤蹒跚者 Boss！"],
        ),
    }

    quest = QuestSnapshot(index=1, id="q_crypts", dungeon="crypts", difficulty=1, length=1)
    cs = build_provisions(quest, [], [], gd).curio_cheatsheet

    assert any(t.curio_zh == "炼金桌" and t.item_zh == "药草" for t in cs.must_use_item)
    assert any(t.curio_zh == "装饰瓮" and t.item_zh == "圣水" for t in cs.must_use_item)
    assert not any(t.curio_zh == "锁上的保险箱" and ("铲" in t.item_zh) for t in cs.must_use_item)
    assert any(t.curio_zh == "一套盔甲" for t in cs.safe_barehand)
    assert not any(t.curio_zh == "一套盔甲" for t in cs.avoid)
    assert all("Tutorial" not in t.curio_zh and "抢来的背包" not in t.curio_zh for t in cs.safe_barehand)
    assert all(t.curio_zh != "Crate" for t in cs.safe_barehand)
    assert any("跛行者" in t.curio_zh and "召唤" in t.warning for t in cs.avoid)
    assert any(t.curio_zh == "装饰瓮" and "内疚" in t.warning for t in cs.avoid)
    assert any(t.curio_zh == "锁上的保险箱" and "损毁" in t.warning for t in cs.avoid)
