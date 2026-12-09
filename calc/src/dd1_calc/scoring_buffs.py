"""Buff rule evaluation, StatDelta isolation (combat vs camp), and hero combat baseline."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from dd1_calc.gamedata import BuffDef, GameData, parse_target_spec
from dd1_calc.scoring_labels import format_buff_zh, format_unquantified_rule_zh

# Tier reference enemy stats: (dodge_ref, enemy_spd, enemy_atk, tier_ref_dmg, gear_rank)
_TIER_ENEMY_REF: tuple[tuple[float, float, float, float, int], ...] = (
    (0.06, 4.5, 0.78, 7.5, 0),    # _A Apprentice (difficulty <= 1)
    (0.15, 6.0, 0.88, 10.5, 2),   # _B Veteran    (difficulty <= 3)
    (0.275, 7.5, 0.98, 13.5, 4),  # _C Champion   (difficulty <= 5)
    (0.27, 8.0, 1.02, 14.0, 4),   # _D Darkest    (difficulty >= 6)
)


@dataclass
class StatDelta:
    acc: float = 0.0
    dmg_mult: float = 0.0
    crit: float = 0.0
    spd: float = 0.0
    dodge: float = 0.0
    prot: float = 0.0
    dmg_recv: float = 0.0
    max_hp_mult: float = 0.0
    heal_done: float = 0.0
    heal_recv: float = 0.0
    stress_recv: float = 0.0
    stress_heal: float = 0.0
    stress_heal_recv: float = 0.0
    camp_heal_done: float = 0.0
    camp_heal_recv: float = 0.0
    camp_stress_heal_done: float = 0.0
    camp_stress_heal_recv: float = 0.0
    camp_other_value: float = 0.0
    stun_chance: float = 0.0
    bleed_chance: float = 0.0
    blight_chance: float = 0.0
    debuff_chance: float = 0.0
    move_chance: float = 0.0
    scouting: float = 0.0
    surprise_monsters: float = 0.0
    surprise_party: float = 0.0
    food_mod: float = 0.0
    res_stun: float = 0.0
    res_bleed: float = 0.0
    res_blight: float = 0.0
    res_debuff: float = 0.0
    res_move: float = 0.0
    res_death_blow: float = 0.0
    res_disease: float = 0.0
    res_trap: float = 0.0
    resolve_xp: float = 0.0
    unquantified: list[str] = field(default_factory=list)

    @property
    def stress_heal_done(self) -> float:
        return self.stress_heal

    @stress_heal_done.setter
    def stress_heal_done(self, value: float) -> None:
        self.stress_heal = value


@dataclass(frozen=True)
class HeroScoringContext:
    """Physical combat baseline used to convert StatDelta into 1.0 ~= 1% marginal value."""

    hero_class: str = ""
    base_acc: float = 0.95
    avg_dmg: float = 10.5
    dmg_max: float = 14.0
    base_crit: float = 0.05
    base_spd: float = 5.0
    base_dodge: float = 0.15
    base_prot: float = 0.0
    dodge_ref: float = 0.15
    enemy_spd: float = 6.0
    enemy_atk: float = 0.88
    tier_ref_dmg: float = 10.5
    attack_share: float = 0.95
    spd_sensitivity: float = 36.0
    is_healer: bool = False
    combat_heal_weight: float = 0.0
    camp_heal_weight: float = 4.0
    has_stun: bool = True
    has_blight: bool = True
    has_bleed: bool = True
    has_stress_heal: bool = True


_DIRECT_STAT_MAP: dict[str, tuple[str, float]] = {
    "hp_heal_percent": ("heal_done", 1.0),
    "hp_heal_received_percent": ("heal_recv", 1.0),
    "stress_dmg_received_percent": ("stress_recv", 1.0),
    "stress_heal_percent": ("stress_heal", 1.0),
    "stress_heal_received_percent": ("stress_heal_recv", 1.0),
    "stun_chance": ("stun_chance", 1.0),
    "bleed_chance": ("bleed_chance", 1.0),
    "poison_chance": ("blight_chance", 1.0),
    "debuff_chance": ("debuff_chance", 1.0),
    "move_chance": ("move_chance", 1.0),
    "scouting_chance": ("scouting", 1.0),
    "monsters_surprise_chance": ("surprise_monsters", 1.0),
    "party_surprise_chance": ("surprise_party", 1.0),
    "food_consumption_percent": ("food_mod", 1.0),
    "resolve_xp_bonus_percent": ("resolve_xp", 1.0),
    "damage_received_percent": ("dmg_recv", 1.0),
    "crit_received_chance": ("dodge", -0.5),
}
_ADD_SUB_MAP: dict[str, str] = {
    "attack_rating": "acc", "crit_chance": "crit",
    "defense_rating": "dodge", "protection_rating": "prot", "speed_rating": "spd",
}
_RES_SUB_MAP: dict[str, str] = {
    "stun": "res_stun", "bleed": "res_bleed", "poison": "res_blight", "debuff": "res_debuff",
    "move": "res_move", "death_blow": "res_death_blow", "disease": "res_disease", "trap": "res_trap",
}


def _win_prob_int(spd_diff: int) -> float:
    return sum(1 for r1 in range(1, 9) for r2 in range(1, 9) if (spd_diff + r1) >= r2) / 64.0


def initiative_win_prob(hero_spd: float, enemy_spd: float) -> float:
    """Exact 1d8 + SPD initiative win probability with linear interpolation for fractional SPD."""
    diff = hero_spd - enemy_spd
    lo = math.floor(diff)
    frac = diff - lo
    return _win_prob_int(lo) if frac <= 1e-9 else _win_prob_int(lo) * (1.0 - frac) + _win_prob_int(lo + 1) * frac


def _tier_ref(difficulty: int) -> tuple[float, float, float, float, int]:
    return _TIER_ENEMY_REF[0 if difficulty <= 1 else (1 if difficulty <= 3 else (2 if difficulty <= 5 else 3))]


def _scan_class_roles(
    hero_class: str, skill_rank: int, gamedata: GameData
) -> tuple[float, bool, bool, bool, bool, bool, bool, bool, bool]:
    hdef = gamedata.heroes.get(hero_class)
    if hdef is None or not hdef.combat_skills:
        return 0.95, False, False, False, True, True, True, True, False
    primary_atks, all_atks = [], []
    is_main_h = is_aoe_h = is_off_h = has_stun = has_blight = has_bleed = has_sh = has_bstun = False
    for levels in hdef.combat_skills.values():
        if not levels:
            continue
        sk0, sk = levels[0], levels[min(len(levels) - 1, max(0, skill_rank))]
        spec = parse_target_spec(sk0.target_spec)
        hmin, hmax = int(sk0.heal_min or 0), int(sk0.heal_max or 0)
        if spec.is_friendly and (not spec.is_self) and hmax > 0:
            is_off_h = True
            is_main_h = is_main_h or ((hmin + hmax) * 0.5 >= 4.0)
            is_aoe_h = is_aoe_h or spec.is_aoe
        if (not spec.is_friendly) and (not spec.is_self) and sk.atk > 0.0:
            all_atks.append(float(sk.atk))
            if (not spec.is_random) and float(sk.dmg_mod) >= -0.35:
                primary_atks.append(float(sk.atk))
        for eid in sk0.effects:
            eff = gamedata.effects.get(eid)
            if eff is None:
                continue
            if (not spec.is_friendly) and (not spec.is_self) and eff.target.lower() != "performer":
                if eff.stun:
                    has_stun = True
                    has_bstun = has_bstun or (3 in spec.ranks or 4 in spec.ranks)
                has_blight = has_blight or bool(eff.dot_poison and eff.dot_poison > 0)
                has_bleed = has_bleed or bool(eff.dot_bleed and eff.dot_bleed > 0)
            if spec.is_friendly and (not spec.is_self) and eff.stress_heal and eff.stress_heal > 0:
                has_sh = True
    base_acc = (sum(primary_atks) / len(primary_atks)) if primary_atks else (sum(all_atks) / len(all_atks) if all_atks else 0.95)
    return base_acc, is_main_h, is_aoe_h, is_off_h, has_stun, has_blight, has_bleed, has_sh, has_bstun


def derive_hero_context(
    hero_class: str, gamedata: GameData, difficulty: int = 3,
    weapon_rank: int | None = None, armour_rank: int | None = None, is_healer: bool | None = None,
) -> HeroScoringContext:
    """Build physical HeroScoringContext strictly from gamedata.heroes + difficulty tier."""
    cls = hero_class.lower().strip()
    ck = ("hero_ctx", len(gamedata.heroes), len(gamedata.effects), cls, difficulty, weapon_rank, armour_rank, is_healer)

    def _build() -> HeroScoringContext:
        dodge_ref, enemy_spd, enemy_atk, tier_ref_dmg, def_rank = _tier_ref(difficulty)
        hdef = gamedata.heroes.get(cls) if cls else None
        if hdef is None:
            return HeroScoringContext(
                hero_class=cls, dodge_ref=dodge_ref, enemy_spd=enemy_spd, enemy_atk=enemy_atk,
                tier_ref_dmg=tier_ref_dmg, avg_dmg=tier_ref_dmg, dmg_max=tier_ref_dmg * 1.33,
                attack_share=0.25 if is_healer is True else 0.85,
                spd_sensitivity=14.4 if is_healer is True else 32.0,
                is_healer=bool(is_healer), combat_heal_weight=55.0 if is_healer is True else (0.0 if is_healer is False else 22.0),
                camp_heal_weight=18.0 if is_healer is True else (4.0 if is_healer is False else 10.0),
            )
        w_idx = def_rank if weapon_rank is None else max(0, int(weapon_rank))
        a_idx = def_rank if armour_rank is None else max(0, int(armour_rank))
        w_def = hdef.weapons[min(w_idx, len(hdef.weapons) - 1)] if hdef.weapons else None
        a_def = hdef.armours[min(a_idx, len(hdef.armours) - 1)] if hdef.armours else None
        avg_dmg = ((w_def.dmg_min + w_def.dmg_max) * 0.5) if w_def else tier_ref_dmg
        dmg_max = float(w_def.dmg_max) if w_def else tier_ref_dmg * 1.33
        base_spd = float((w_def.spd if w_def else 4) + (a_def.spd if a_def else 0))
        base_acc, is_main_h, is_aoe_h, is_off_h, h_st, h_bl, h_bd, h_sh, h_bs = _scan_class_roles(cls, w_idx, gamedata)
        eff_healer = (is_main_h or is_off_h) if is_healer is None else bool(is_healer)
        if eff_healer and is_main_h and is_aoe_h:
            atk_share, heal_w, camp_w, spd_sens = 0.25, 55.0, 20.0, 14.4
        elif eff_healer and is_main_h:
            atk_share, heal_w, camp_w, spd_sens = 0.65, 42.0, 16.0, 32.0
        else:
            atk_share = 0.95
            heal_w, camp_w = (22.0, 12.0) if eff_healer else (0.0, 4.0)
            spd_sens = 22.5 if (base_spd <= 3.0 and not (h_sh or h_bs)) else 36.0
        return HeroScoringContext(
            hero_class=cls, base_acc=base_acc, avg_dmg=avg_dmg, dmg_max=dmg_max,
            base_crit=float(w_def.crit) if w_def else 0.05, base_spd=base_spd,
            base_dodge=float(a_def.def_) if a_def else 0.10, base_prot=float(a_def.prot) if a_def else 0.0,
            dodge_ref=dodge_ref, enemy_spd=enemy_spd, enemy_atk=enemy_atk, tier_ref_dmg=tier_ref_dmg,
            attack_share=atk_share, spd_sensitivity=spd_sens, is_healer=eff_healer,
            combat_heal_weight=heal_w, camp_heal_weight=camp_w,
            has_stun=h_st, has_blight=h_bl, has_bleed=h_bd, has_stress_heal=h_sh,
        )

    return gamedata.cached(ck, _build)


def _eval_context_rule(
    rt: str, rs: str, rf: float, neg: bool, dungeon: str, enemy_type: str,
    position: int | None, torch_level: float, hero_stress: float | None, boss_key: str,
) -> tuple[float, bool] | None:
    if rt == "in_dungeon":
        if not dungeon:
            return (0.60 if neg else 0.40), False
        match = rs == dungeon.lower()
        return ((0.0 if match else 1.0) if neg else (1.0 if match else 0.0)), False
    if rt in ("monstertype", "attacking_monster_type"):
        if not enemy_type:
            return (0.65 if neg else 0.35), False
        match = rs == enemy_type.lower()
        return ((0.2 if match else 0.8) if neg else (1.0 if match else 0.15)), False
    if rt in ("lightabove", "lightbelow"):
        cond = (torch_level >= rf) if rt == "lightabove" else (torch_level <= rf)
        return ((0.0 if cond else 1.0) if neg else (1.0 if cond else 0.0)), False
    if rt == "in_rank":
        if position is None:
            return (0.60 if neg else 0.40), False
        match = (position - 1) == int(round(rf))
        return ((0.0 if match else 1.0) if neg else (1.0 if match else 0.0)), False
    if rt == "stress_above":
        if hero_stress is None:
            return 0.0, True
        cond = hero_stress >= rf
        return ((0.0 if cond else 1.0) if neg else (1.0 if cond else 0.0)), False
    if rt == "skill" and rs == "darkest_eye":
        w = 1.0 if boss_key == "dd2" else (0.50 if not dungeon else 0.0)
        return ((1.0 - w) if (neg and boss_key != "dd2" and dungeon) else (0.0 if neg else w)), False
    return None


def _rule_weight(
    buff: BuffDef, dungeon: str, enemy_type: str, position: int | None,
    torch_level: float = 85.0, hero_stress: float | None = None, boss_key: str = "",
) -> tuple[float, bool]:
    rt, rs = (buff.rule_type or "always").lower(), (buff.rule_string or "").lower()
    rf, neg = float(buff.rule_float), bool(buff.is_false_rule)
    if rt in ("", "always"):
        return (0.0 if neg else 1.0), False
    ctx_res = _eval_context_rule(rt, rs, rf, neg, dungeon, enemy_type, position, torch_level, hero_stress, boss_key)
    if ctx_res is not None:
        return ctx_res
    if rt == "firstroundonly":
        return (0.45 if neg else 0.55), False
    if rt in ("meleeonly", "rangedonly"):
        return (0.35 if neg else 0.65), False
    if rt == "hpabove":
        base_w = 0.70 if rf <= 0.75 else 0.35
        return (1.0 - base_w if neg else base_w), False
    if rt == "hpbelow":
        base_w = 0.25 if rf <= 0.50 else 0.55
        return (1.0 - base_w if neg else base_w), False
    if rt == "in_corridor":
        return (0.65 if neg else 0.35), False
    if rt == "in_camp":
        return (1.0 if neg else 0.0), False
    return 0.0, True


def _apply_camp_buff(delta: StatDelta, buff: BuffDef, source_label: str, gamedata: GameData) -> None:
    st, amt = buff.stat_type.lower(), float(buff.amount)
    if st == "hp_heal_percent":
        delta.camp_heal_done += amt
    elif st == "hp_heal_received_percent":
        delta.camp_heal_recv += amt
    elif st == "stress_heal_percent":
        delta.camp_stress_heal_done += amt
    elif st == "stress_heal_received_percent":
        delta.camp_stress_heal_recv += amt
    elif st == "stress_dmg_received_percent":
        delta.camp_other_value -= amt * 4.0
    elif st == "starving_damage_percent":
        delta.camp_other_value -= amt * 1.5
    else:
        delta.unquantified.append(f"{source_label}：{format_unquantified_rule_zh(buff, gamedata)}")


def _apply_single_buff(
    delta: StatDelta, buff: BuffDef, weight: float, source_label: str, gamedata: GameData
) -> None:
    if weight <= 0.0:
        return
    st, sub, val = buff.stat_type.lower(), buff.stat_sub_type.lower(), float(buff.amount) * weight
    if st == "combat_stat_add" and sub in _ADD_SUB_MAP:
        setattr(delta, _ADD_SUB_MAP[sub], getattr(delta, _ADD_SUB_MAP[sub]) + val)
    elif st == "combat_stat_multiply":
        if sub in ("damage_low", "damage_high"):
            delta.dmg_mult += val * 0.5
        elif sub == "max_hp":
            delta.max_hp_mult += val
        elif sub == "defense_rating":
            delta.dodge += val * 0.15
        else:
            delta.unquantified.append(f"{source_label}：未量化特效：{format_buff_zh(buff, gamedata)}")
    elif st == "resistance" and sub in _RES_SUB_MAP:
        setattr(delta, _RES_SUB_MAP[sub], getattr(delta, _RES_SUB_MAP[sub]) + val)
    elif st == "stress_dmg_received_percent" and sub:
        if sub in ("hunger", "camping_eat"):
            delta.stress_recv += val * 0.05
        elif sub == "mode":
            delta.stress_recv += val * 0.25
        else:
            delta.unquantified.append(f"{source_label}：未量化特效：{format_buff_zh(buff, gamedata)}")
    elif st in _DIRECT_STAT_MAP:
        attr, factor = _DIRECT_STAT_MAP[st]
        setattr(delta, attr, getattr(delta, attr) + val * factor)
    else:
        delta.unquantified.append(f"{source_label}：未量化特效：{format_buff_zh(buff, gamedata)}")


def evaluate_buff_ids(
    buff_ids: list[str], gamedata: GameData, source_label: str, dungeon: str = "",
    enemy_type: str = "", position: int | None = None, torch_level: float = 85.0,
    hero_stress: float | None = None, boss_key: str = "",
) -> StatDelta:
    """Evaluate a list of buff IDs strictly from gamedata.buffs."""
    delta = StatDelta()
    for bid in buff_ids:
        bdef = gamedata.buffs.get(bid)
        if bdef is None:
            delta.unquantified.append(f"{source_label}：静态库缺少 Buff 定义 `{bid}`")
            continue
        if (bdef.rule_type or "").lower() == "in_camp" and not bdef.is_false_rule:
            _apply_camp_buff(delta, bdef, source_label, gamedata)
            continue
        weight, is_unq = _rule_weight(bdef, dungeon, enemy_type, position, torch_level, hero_stress, boss_key)
        if is_unq:
            delta.unquantified.append(f"{source_label}：{format_unquantified_rule_zh(bdef, gamedata)}")
            continue
        _apply_single_buff(delta, bdef, weight, source_label, gamedata)
    return delta
