"""Hero combat metrics assembly with dual-slot healing and independent DOT chance modifiers."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dd1_calc.combat_threats import DungeonThreatProfile, HeroCombatMetrics
from dd1_calc.gamedata import GameData
from dd1_calc.models import HeroSnapshot
from dd1_calc.scoring import score_quirk, score_trinket

if TYPE_CHECKING:
    from dd1_calc.skill_profiles import SkillCapability


def _aggregate_stat_deltas(
    hero: HeroSnapshot,
    position: int,
    trinket_ids: list[str],
    threat: DungeonThreatProfile,
    gamedata: GameData,
    is_healer: bool,
    boss_key: str = "",
) -> tuple[dict[str, float], list[str]]:
    acc: dict[str, float] = {
        "acc": 0.0, "dmg": 0.0, "crit": 0.0, "spd": 0.0, "dodge": 0.0, "prot": 0.0,
        "dmg_recv": 0.0, "stress_recv": 0.0, "heal_done": 0.0,
        "stun": 0.0, "bleed": 0.0, "blight": 0.0, "hp_m": 0.0, "r_bleed": 0.0, "r_blight": 0.0,
    }
    notes: list[str] = []
    deltas = [
        score_trinket(
            tid, gamedata, hero.hero_class, threat.dungeon, threat.primary_enemy_type,
            position, hero_stress=hero.stress, boss_key=boss_key,
        )[1]
        for tid in trinket_ids
    ] + [
        score_quirk(
            q, gamedata, threat.dungeon, threat.primary_enemy_type, position,
            hero_stress=hero.stress, is_healer=is_healer, hero_class=hero.hero_class,
        )[1]
        for q in hero.quirks
    ]
    for d in deltas:
        acc["acc"] += d.acc
        acc["dmg"] += d.dmg_mult
        acc["crit"] += d.crit
        acc["spd"] += d.spd
        acc["dodge"] += d.dodge
        acc["prot"] += d.prot
        acc["dmg_recv"] += d.dmg_recv
        acc["stress_recv"] += d.stress_recv
        acc["heal_done"] += d.heal_done
        acc["stun"] += d.stun_chance
        acc["bleed"] += d.bleed_chance
        acc["blight"] += d.blight_chance
        acc["hp_m"] += d.max_hp_mult
        acc["r_bleed"] += d.res_bleed
        acc["r_blight"] += d.res_blight
        notes.extend(d.unquantified)
    return acc, notes


def _base_hero_stats(
    hero: HeroSnapshot, gamedata: GameData
) -> tuple[int, int, float, int, float, float, float, float, float, bool]:
    hdef = gamedata.heroes.get(hero.hero_class)
    if hdef is not None and hdef.weapons and hdef.armours:
        w = hdef.weapons[min(hero.weapon_rank, len(hdef.weapons) - 1)]
        a = hdef.armours[min(hero.armour_rank, len(hdef.armours) - 1)]
        return (
            w.dmg_min, w.dmg_max, w.crit, w.spd + a.spd, a.def_, a.prot,
            float(a.hp), hdef.resistances.bleed, hdef.resistances.poison, True,
        )
    return 5, 9, 0.04, 4, 0.05, 0.0, float(hero.max_hp or 24), 0.30, 0.30, False


def _is_legal_front_attack(sk: SkillCapability) -> bool:
    if sk.is_friendly or sk.is_self:
        return False
    if (1 not in sk.target_ranks) and (2 not in sk.target_ranks):
        return False
    return (1.0 + sk.dmg_mod) > 1e-9 or sk.bleed_dot > 0 or sk.blight_dot > 0


def _pick_representative_skills(
    usable: list[SkillCapability],
) -> tuple[
    SkillCapability | None,
    SkillCapability | None,
    SkillCapability | None,
    SkillCapability | None,
    SkillCapability | None,
]:
    best_back = max(
        (s for s in usable if s.can_hit_backline),
        key=lambda s: max(0.0, 1.0 + s.dmg_mod) * (15.0 if s.is_aoe else 10.0)
        + (s.blight_dot + s.bleed_dot) * (3.5 if s.is_aoe else 2.5)
        + s.stun_chance * (4.0 if s.is_aoe else 2.0),
        default=None,
    )
    best_ctrl = max(
        (s for s in usable if s.can_hit_backline and s.stun_chance > 0.0),
        key=lambda s: s.stun_chance * (1.8 if s.is_aoe else 1.0),
        default=None,
    )
    best_front = max(
        (s for s in usable if _is_legal_front_attack(s)),
        key=lambda s: max(0.0, 1.0 + s.dmg_mod) * 10.0 + (s.blight_dot + s.bleed_dot) * 2.0,
        default=None,
    )
    single_heal = max(
        (s for s in usable if s.heal_max > 0 and not s.is_aoe),
        key=lambda s: (s.heal_min + s.heal_max) * 0.5,
        default=None,
    )
    aoe_heal = max(
        (s for s in usable if s.heal_max > 0 and s.is_aoe),
        key=lambda s: (s.heal_min + s.heal_max) * 0.5,
        default=None,
    )
    return best_back, best_ctrl, best_front, single_heal, aoe_heal


def _backline_dot_chance(
    best_back: SkillCapability | None, bleed_mod: float, blight_mod: float
) -> float:
    if not best_back or best_back.dot_chance <= 0.0:
        return 0.0
    if best_back.blight_dot > 0 and best_back.bleed_dot == 0:
        return best_back.dot_chance + blight_mod
    if best_back.bleed_dot > 0 and best_back.blight_dot == 0:
        return best_back.dot_chance + bleed_mod
    return best_back.dot_chance + bleed_mod + blight_mod


def _effective_max_hp(hero: HeroSnapshot, b_hp: float, has_armour_def: bool, hp_mod: float) -> float:
    if hero.base_max_hp > 0.0:
        return max(10.0, float(hero.base_max_hp) * (1.0 + hp_mod))
    if has_armour_def:
        return max(10.0, b_hp * (1.0 + hp_mod))
    return max(10.0, float(hero.max_hp or b_hp))


def _assemble_metrics(
    hero: HeroSnapshot,
    position: int,
    usable: list[SkillCapability],
    base_stats: tuple[int, int, float, int, float, float, float, float, float, bool],
    d: dict[str, float],
) -> HeroCombatMetrics:
    dmg_min, dmg_max, b_crit, b_spd, b_dodge, b_prot, b_hp, bleed_r, blight_r, has_armour = base_stats
    best_back, best_ctrl, best_front, single_heal, aoe_heal = _pick_representative_skills(usable)
    compat_heal = single_heal if single_heal is not None else aoe_heal
    eff_max_hp = _effective_max_hp(hero, b_hp, has_armour, d["hp_m"])
    return HeroCombatMetrics(
        guid=hero.guid, position=position, hp=min(eff_max_hp, hero.hp if hero.hp > 0 else eff_max_hp),
        max_hp=eff_max_hp, stress=float(hero.stress), spd=int(round(b_spd + d["spd"])),
        dodge=max(0.0, b_dodge + d["dodge"]), prot=min(0.80, max(0.0, b_prot + d["prot"])),
        bleed_res=max(0.0, bleed_r + d["r_bleed"]), blight_res=max(0.0, blight_r + d["r_blight"]),
        backline_acc=(best_back.atk + d["acc"]) if best_back else 0.0,
        backline_dmg_min=dmg_min, backline_dmg_max=dmg_max,
        backline_dmg_mod=best_back.dmg_mod if best_back else 0.0,
        backline_crit=max(0.0, best_back.crit_mod + b_crit + d["crit"]) if (best_back and best_back.is_crit_valid) else 0.0,
        backline_stun_chance=(best_back.stun_chance + d["stun"]) if (best_back and best_back.stun_chance > 0) else 0.0,
        backline_bleed_dot=best_back.bleed_dot if best_back else 0,
        backline_blight_dot=best_back.blight_dot if best_back else 0,
        backline_dot_chance=_backline_dot_chance(best_back, d["bleed"], d["blight"]),
        can_hit_backline=best_back is not None,
        front_acc=(best_front.atk + d["acc"]) if best_front else 0.0,
        front_dmg_min=dmg_min if best_front else 0, front_dmg_max=dmg_max if best_front else 0,
        front_dmg_mod=best_front.dmg_mod if best_front else -1.0,
        front_crit=max(0.0, best_front.crit_mod + b_crit + d["crit"]) if (best_front and best_front.is_crit_valid) else 0.0,
        heal_min=compat_heal.heal_min if compat_heal else 0, heal_max=compat_heal.heal_max if compat_heal else 0,
        is_aoe_heal=compat_heal.is_aoe if compat_heal else False,
        stress_heal=max((s.stress_heal for s in usable), default=0.0),
        clears_bleed=any(s.clears_ally_bleed or s.clears_bleed for s in usable),
        clears_blight=any(s.clears_ally_blight or s.clears_blight for s in usable),
        buff_dmg_mod=d["dmg"], dmg_recv_mod=d["dmg_recv"], stress_recv_mod=d["stress_recv"], heal_done_mod=d["heal_done"],
        backline_is_crit_valid=best_back.is_crit_valid if best_back else False,
        backline_is_aoe=best_back.is_aoe if best_back else False,
        front_is_crit_valid=best_front.is_crit_valid if best_front else False,
        self_heal=max((s.self_heal for s in usable), default=0),
        self_stress_heal=max((s.self_stress_heal for s in usable), default=0.0),
        backline_ctrl_acc=(best_ctrl.atk + d["acc"]) if best_ctrl else 0.0,
        backline_ctrl_stun=(best_ctrl.stun_chance + d["stun"]) if best_ctrl else 0.0,
        backline_ctrl_aoe=best_ctrl.is_aoe if best_ctrl else False,
        backline_ctrl_dmg_mod=best_ctrl.dmg_mod if best_ctrl else -1.0,
        backline_ctrl_is_crit_valid=best_ctrl.is_crit_valid if best_ctrl else False,
        is_afflicted=hero.is_afflicted(), can_hit_front=best_front is not None,
        bleed_chance_mod=float(d["bleed"]), blight_chance_mod=float(d["blight"]),
        single_heal_min=single_heal.heal_min if single_heal else 0, single_heal_max=single_heal.heal_max if single_heal else 0,
        aoe_heal_min=aoe_heal.heal_min if aoe_heal else 0, aoe_heal_max=aoe_heal.heal_max if aoe_heal else 0,
    )


def build_hero_combat_metrics(
    hero: HeroSnapshot,
    position: int,
    equipped_skills: list[SkillCapability],
    trinket_ids: list[str],
    threat: DungeonThreatProfile,
    gamedata: GameData,
    boss_key: str = "",
) -> tuple[HeroCombatMetrics, list[str]]:
    """Combine base class stats, buffs from quirks/trinkets, and equipped skills without HP double-counting."""
    base_stats = _base_hero_stats(hero, gamedata)
    usable = [s for s in equipped_skills if position in s.launch_ranks]
    d, notes = _aggregate_stat_deltas(
        hero, position, trinket_ids, threat, gamedata,
        is_healer=any(s.heal_max > 0 for s in equipped_skills), boss_key=boss_key,
    )
    return _assemble_metrics(hero, position, usable, base_stats, d), notes
