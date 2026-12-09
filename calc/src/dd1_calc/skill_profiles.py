"""Hero skill capability extraction and camping anti-ambush checks."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from dd1_calc.gamedata import CombatSkillLevel, EffectDef, GameData, TargetSpec, parse_target_spec
from dd1_calc.models import HeroSnapshot


def build_hero_combat_metrics(*args: Any, **kwargs: Any) -> Any:
    """Lazy re-export breaking circular imports between boss_rules, skill_profiles, and combat_threats."""
    from dd1_calc.skill_metrics import build_hero_combat_metrics as _impl

    return _impl(*args, **kwargs)


@dataclass(frozen=True)
class SkillCapability:
    skill_id: str
    name_zh: str
    launch_ranks: tuple[int, ...]
    target_ranks: tuple[int, ...]
    is_friendly: bool
    is_self: bool
    is_aoe: bool
    atk: float
    dmg_mod: float
    crit_mod: float
    heal_min: int
    heal_max: int
    stress_heal: float
    stun_chance: float
    bleed_dot: int
    blight_dot: int
    dot_chance: float
    clears_bleed: bool
    clears_blight: bool
    adds_torch: bool
    is_guard: bool
    can_hit_backline: bool
    move_back: int = 0
    move_forward: int = 0
    is_crit_valid: bool = True
    is_riposte: bool = False
    is_guarded_by_ally: bool = False
    self_heal: int = 0
    self_stress_heal: float = 0.0
    is_party_stress_heal: bool = False
    clears_ally_bleed: bool = False
    clears_ally_blight: bool = False
    target_spec: str = ""
    is_random: bool = False
    effects: tuple[str, ...] = ()
    clears_mark: bool = False
    marks_target: bool = False
    bonus_vs_marked: bool = False


def is_substantive_backline_skill(sk: SkillCapability) -> bool:
    """Whether a skill applies real backline damage, DOT, or stun pressure (not -75% filler)."""
    return sk.can_hit_backline and (
        sk.dmg_mod >= -0.35 or sk.stun_chance > 0.0 or sk.bleed_dot > 0 or sk.blight_dot > 0
    )


def is_substantive_attack_skill(sk: SkillCapability) -> bool:
    """Whether a skill is a real offensive or control action (not low-dmg filler)."""
    return (not sk.is_friendly) and (not sk.is_self) and (
        sk.dmg_mod >= -0.35 or sk.stun_chance > 0.0 or sk.bleed_dot > 0 or sk.blight_dot > 0
    )


def is_active_combat_skill(sk: SkillCapability) -> bool:
    """Whether a skill actively attacks, controls, heals, guards, or supports (not pure self-buff)."""
    if sk.is_self:
        return False
    if sk.is_friendly:
        return (
            sk.heal_max > 0 or sk.stress_heal > 0 or sk.is_guard
            or sk.is_guarded_by_ally or sk.clears_ally_bleed or sk.clears_ally_blight
        )
    return (
        sk.dmg_mod > -1.0 + 1e-9 or sk.stun_chance > 0.0 or sk.bleed_dot > 0
        or sk.blight_dot > 0 or sk.marks_target or sk.clears_mark or sk.is_riposte
    )


def has_anti_ambush_camping(hero: HeroSnapshot, gamedata: GameData) -> bool:
    """Check whether hero owns a camping skill preventing nighttime ambush."""
    skills = set(hero.unlocked_camping_skills) | set(hero.selected_camping_skills)
    for sid in skills:
        cdef = gamedata.camping_skills.get(sid)
        if cdef and cdef.prevents_ambush:
            return True
    return False


def _apply_effect_def(
    eff: EffectDef, spec: TargetSpec, is_offensive: bool, res: dict[str, float | int | bool]
) -> None:
    eff_tgt = eff.target.lower()
    is_performer_eff = (eff_tgt == "performer") or spec.is_self

    if is_offensive and eff_tgt != "performer":
        if eff.stun:
            res["stun"] = max(float(res["stun"]), eff.chance or 1.0)
        if eff.dot_bleed and eff.dot_bleed > 0:
            res["bleed"] = max(int(res["bleed"]), eff.dot_bleed)
            res["dot_ch"] = max(float(res["dot_ch"]), eff.chance or 1.0)
        if eff.dot_poison and eff.dot_poison > 0:
            res["blight"] = max(int(res["blight"]), eff.dot_poison)
            res["dot_ch"] = max(float(res["dot_ch"]), eff.chance or 1.0)
        if eff.tag and eff_tgt == "target":
            res["marks_target"] = True
    if is_offensive and (eff.key_status or "").lower() == "tagged":
        res["bonus_vs_marked"] = True

    if eff.heal and eff.heal > 0 and is_performer_eff:
        res["self_heal"] = max(int(res["self_heal"]), int(eff.heal))
    if eff.stress_heal and eff.stress_heal > 0:
        if is_performer_eff:
            res["self_stress_heal"] = max(float(res["self_stress_heal"]), float(eff.stress_heal))
        elif spec.is_friendly:
            res["stress_heal"] = max(float(res["stress_heal"]), float(eff.stress_heal))
            if spec.is_aoe or eff_tgt in ("performer_group", "performer_group_other", "target_group"):
                res["party_stress_heal"] = True

    if eff.cure or eff.cure_bleed:
        res["cure_bleed"] = True
    if eff.cure or eff.cure_poison:
        res["cure_blight"] = True
    if eff.untag:
        res["clears_mark"] = True

    if eff.guard and eff.swap_source_and_target:
        res["guarded_by_ally"] = True
    elif eff.guard:
        res["guard"] = True
    if eff.riposte:
        res["riposte"] = True
    if eff.torch_delta is not None and eff.torch_delta > 0:
        res["torch"] = True


def _extract_effect_flags(
    sk: CombatSkillLevel, spec: TargetSpec, gamedata: GameData
) -> dict[str, float | int | bool]:
    is_offensive = (not spec.is_friendly) and (not spec.is_self)
    res: dict[str, float | int | bool] = {
        "stun": 0.0, "bleed": 0, "blight": 0, "dot_ch": 0.0,
        "stress_heal": 0.0, "self_stress_heal": 0.0, "party_stress_heal": False,
        "self_heal": 0, "cure_bleed": False, "cure_blight": False, "clears_mark": False,
        "marks_target": False, "bonus_vs_marked": False,
        "torch": False, "guard": False, "guarded_by_ally": False, "riposte": False,
    }
    for eff_id in sk.effects:
        eff = gamedata.effects.get(eff_id)
        if eff is not None:
            _apply_effect_def(eff, spec, is_offensive, res)
    return res


def _skill_from_level(hero_class: str, sk: CombatSkillLevel, gamedata: GameData) -> SkillCapability:
    spec = parse_target_spec(sk.target_spec)
    flags = _extract_effect_flags(sk, spec, gamedata)
    is_offensive = (not spec.is_friendly) and (not spec.is_self)
    launch = tuple(sorted(set(sk.launch_ranks))) if sk.launch_ranks else (1, 2, 3, 4)
    crit_valid = bool(sk.is_crit_valid) and is_offensive and (float(sk.dmg_mod) > -1.0 + 1e-9)
    cure_bleed, cure_blight = bool(flags["cure_bleed"]), bool(flags["cure_blight"])
    return SkillCapability(
        skill_id=sk.id, name_zh=gamedata.tr(f"combat_skill_name_{hero_class}_{sk.id}", sk.id),
        launch_ranks=launch, target_ranks=spec.ranks,
        is_friendly=spec.is_friendly, is_self=spec.is_self, is_aoe=spec.is_aoe,
        atk=float(sk.atk), dmg_mod=float(sk.dmg_mod), crit_mod=float(sk.crit_mod),
        heal_min=int(sk.heal_min or 0), heal_max=int(sk.heal_max or 0),
        stress_heal=float(flags["stress_heal"]), stun_chance=float(flags["stun"]),
        bleed_dot=int(flags["bleed"]), blight_dot=int(flags["blight"]), dot_chance=float(flags["dot_ch"]),
        clears_bleed=cure_bleed, clears_blight=cure_blight,
        adds_torch=bool(flags["torch"]), is_guard=bool(flags["guard"]),
        can_hit_backline=is_offensive and (3 in spec.ranks or 4 in spec.ranks),
        move_back=int(sk.move_back or 0), move_forward=int(sk.move_forward or 0),
        is_crit_valid=crit_valid, is_riposte=bool(flags["riposte"]),
        is_guarded_by_ally=bool(flags["guarded_by_ally"]),
        self_heal=int(flags["self_heal"]), self_stress_heal=float(flags["self_stress_heal"]),
        is_party_stress_heal=bool(flags["party_stress_heal"]),
        clears_ally_bleed=cure_bleed and (not spec.is_self),
        clears_ally_blight=cure_blight and (not spec.is_self),
        target_spec=sk.target_spec, is_random=spec.is_random,
        effects=tuple(sk.effects), clears_mark=bool(flags["clears_mark"]),
        marks_target=bool(flags["marks_target"]),
        bonus_vs_marked=bool(flags["bonus_vs_marked"]),
    )


def _missing_gamedata_skill(
    hero_class: str, sid: str, level: int, gamedata: GameData
) -> SkillCapability:
    """Minimal neutral placeholder used ONLY when gamedata.heroes has no entry for hero_class."""
    return SkillCapability(
        skill_id=sid, name_zh=gamedata.tr(f"combat_skill_name_{hero_class}_{sid}", sid),
        launch_ranks=(1, 2, 3, 4), target_ranks=(1, 2, 3, 4),
        is_friendly=False, is_self=False, is_aoe=False,
        atk=0.85 + 0.05 * min(4, max(0, int(level))), dmg_mod=0.0, crit_mod=0.02,
        heal_min=0, heal_max=0, stress_heal=0.0, stun_chance=0.0,
        bleed_dot=0, blight_dot=0, dot_chance=0.0,
        clears_bleed=False, clears_blight=False, adds_torch=False,
        is_guard=False, can_hit_backline=True, target_spec="1234",
    )


def resolve_skill_capability(
    gamedata: GameData, hero_class: str, skill_id: str, level: int = 0
) -> SkillCapability:
    """Resolve a single skill's structured capabilities from gamedata (single truth for solver & boss checks)."""
    hdef = gamedata.heroes.get(hero_class)
    if hdef and skill_id in hdef.combat_skills and hdef.combat_skills[skill_id]:
        levels = hdef.combat_skills[skill_id]
        sk_lv = min(len(levels) - 1, max(0, int(level)))
        ck = ("skill_cap", len(gamedata.heroes), len(gamedata.effects), hero_class, skill_id, sk_lv)
        return gamedata.cached(ck, lambda: _skill_from_level(hero_class, levels[sk_lv], gamedata))
    return _missing_gamedata_skill(hero_class, skill_id, level, gamedata)


def get_hero_skill_capabilities(hero: HeroSnapshot, gamedata: GameData) -> dict[str, SkillCapability]:
    """Return all known combat skills using each skill's real combat_skill_levels tier."""
    hdef = gamedata.heroes.get(hero.hero_class)
    if hdef and hdef.combat_skills:
        return {
            sid: resolve_skill_capability(
                gamedata,
                hero.hero_class,
                sid,
                int(hero.combat_skill_levels.get(sid, 0)),
            )
            for sid, levels in hdef.combat_skills.items()
            if levels
        }
    skill_ids = list(dict.fromkeys([*hero.unlocked_combat_skills, *hero.selected_combat_skills])) or ["basic_attack"]
    return {
        sid: _missing_gamedata_skill(hero.hero_class, sid, int(hero.combat_skill_levels.get(sid, 0)), gamedata)
        for sid in skill_ids
    }
