"""Human-readable Simplified Chinese labels and formatters for DD1 buff/rule effects."""

from __future__ import annotations

from dd1_calc.gamedata import BuffDef, GameData

_RULE_TYPE_ZH: dict[str, str] = {
    "actorstatus": "目标处于特定异常时",
    "afflicted": "折磨状态时",
    "at_deaths_door": "濒死之门状态时",
    "firstroundonly": "首回合时",
    "in_activity": "城镇休整期间",
    "in_camp": "扎营期间",
    "in_corridor": "走廊行进时",
    "in_dungeon": "处于特定区域时",
    "in_mode": "特定变身形态时",
    "in_rank": "处于特定站位时",
    "is_actor_status": "自身处于特定状态时",
    "is_guarded": "受到守护时",
    "lightabove": "高光照时",
    "lightbelow": "低光照时",
    "monstersize": "面对特定体型敌人时",
    "monster_type_count_min": "遭遇特定敌人数达标时",
    "skill": "使用特定技能时",
    "stress_above": "高压状态时",
    "virtued": "美德状态时",
    "walking_backwards": "向后退行时",
}

_STAT_TYPE_ZH: dict[str, str] = {
    "combat_stat_add": "战斗属性",
    "combat_stat_multiply": "属性倍率",
    "hp_heal_percent": "治疗量",
    "hp_heal_received_percent": "受治疗量",
    "stress_dmg_received_percent": "受到压力",
    "stress_heal_percent": "减压效果",
    "stress_heal_received_percent": "受减压效果",
    "stress_dmg_percent": "压力伤害",
    "stun_chance": "眩晕几率",
    "bleed_chance": "流血几率",
    "poison_chance": "腐蚀几率",
    "debuff_chance": "减益几率",
    "move_chance": "位移几率",
    "scouting_chance": "侦察几率",
    "monsters_surprise_chance": "惊吓敌人几率",
    "party_surprise_chance": "被敌惊吓几率",
    "food_consumption_percent": "食物消耗",
    "resolve_xp_bonus_percent": "决心经验获取",
    "damage_received_percent": "承受伤害",
    "crit_received_chance": "被暴击几率",
    "resolve_check_percent": "美德判定几率",
    "starving_damage_percent": "饥饿扣血",
    "ignore_stealth": "无视潜行",
    "remove_negative_quirk_chance": "清除负面怪癖几率",
    "upgrade_discount": "升级费用折扣",
    "activity_side_effect_chance": "城镇休整副作用几率",
    "disable_combat_skill_attribute": "禁用技能效果",
}

_STAT_SUB_ZH: dict[str, str] = {
    "attack_rating": "精准",
    "crit_chance": "暴击",
    "defense_rating": "闪避",
    "protection_rating": "防御",
    "speed_rating": "速度",
    "damage_low": "最低伤害",
    "damage_high": "最高伤害",
    "max_hp": "生命上限",
    "weapon": "武器",
    "armour": "护甲",
    "guard": "守护",
    "heal": "治疗",
    "add_currency": "额外获得金币",
    "remove_currency": "额外损失金币",
    "add_trinket": "额外获得饰品",
    "remove_trinket": "丢失饰品",
}

_RESISTANCE_FALLBACK_ZH: dict[str, str] = {
    "bleed": "流血",
    "poison": "腐蚀",
    "stun": "眩晕",
    "debuff": "减益",
    "move": "位移",
    "disease": "疾病",
    "death_blow": "致死",
    "trap": "陷阱",
}


def resistance_name_zh(sub_type: str, gamedata: GameData | None = None) -> str:
    """Resolve official Simplified Chinese label for all 8 DD1 resistance types."""
    key = sub_type.lower().strip()
    if key == "move_resist":
        key = "move"
    fallback = _RESISTANCE_FALLBACK_ZH.get(key, sub_type)
    if gamedata is not None:
        loc_key = f"resistance_name_{key}"
        found = gamedata.tr(loc_key, "")
        if found and found != loc_key:
            return found
    return fallback


def format_buff_zh(buff: BuffDef, gamedata: GameData | None = None) -> str:
    st = buff.stat_type.lower()
    sub = buff.stat_sub_type.lower()
    amt = float(buff.amount)
    if st == "resistance":
        res_zh = resistance_name_zh(sub, gamedata)
        return f"{res_zh}抗性 {amt:+.0%}"
    if st == "upgrade_discount":
        target = _STAT_SUB_ZH.get(sub, "装备")
        return f"{target}升级费用折扣 {amt:+.0%}"
    if st == "activity_side_effect_chance":
        sub_zh = _STAT_SUB_ZH.get(sub, "特殊事件")
        return f"城镇休整触发{sub_zh}几率 {amt:+.0%}"
    if st == "disable_combat_skill_attribute":
        sub_zh = _STAT_SUB_ZH.get(sub, "部分效果")
        return f"禁用技能{sub_zh}"
    if st == "ignore_stealth":
        return "攻击无视潜行"
    if st in ("combat_stat_add", "combat_stat_multiply") and sub in _STAT_SUB_ZH:
        label = _STAT_SUB_ZH[sub]
        return f"{label} {amt:+.0f}" if sub == "speed_rating" else f"{label} {amt:+.0%}"
    label = _STAT_TYPE_ZH.get(st, "特殊属性")
    if sub and sub in _STAT_SUB_ZH:
        label = f"{label}（{_STAT_SUB_ZH[sub]}）"
    return f"{label} {amt:+.0%}" if abs(amt) <= 2.5 else f"{label} {amt:+.1f}"


def format_unquantified_rule_zh(buff: BuffDef, gamedata: GameData | None = None) -> str:
    rt = (buff.rule_type or "").lower()
    cond_zh = _RULE_TYPE_ZH.get(rt, "特定条件触发时")
    if buff.is_false_rule:
        cond_zh = f"非{cond_zh}"
    return f"条件特效（{cond_zh}）：{format_buff_zh(buff, gamedata)}"
