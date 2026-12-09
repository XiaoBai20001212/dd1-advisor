"""Data-driven dungeon threat profiles and compatibility re-exports for hero compilation."""

from __future__ import annotations

from dataclasses import dataclass

from dd1_calc.combat_encounters import (
    CompiledMonster,
    build_encounter_pool,
    difficulty_suffix,
    expand_monster_id,
)
from dd1_calc.combat_hero import (
    CompiledHero as CompiledHero,
    CompiledHeroSkill as CompiledHeroSkill,
    _apply_buffs as _apply_buffs,
    _compile_hero_skill as _compile_hero_skill,
    compile_hero as compile_hero,
)
from dd1_calc.gamedata import GameData, MonsterVariantDef


@dataclass(frozen=True)
class DungeonThreatProfile:
    dungeon: str
    difficulty: int
    backline_name_zh: str
    backline_hp: int
    backline_dodge: float
    backline_prot: float
    backline_spd: int
    backline_stun_res: float
    backline_bleed_res: float
    backline_blight_res: float
    backline_stress_dmg: float
    frontline_hp: int
    frontline_dodge: float
    frontline_prot: float
    frontline_dmg_min: int
    frontline_dmg_max: int
    frontline_atk: float
    frontline_spd: int
    primary_enemy_type: str
    bleed_threat: float
    blight_threat: float
    stress_threat: float
    prot_threat: float
    dodge_threat: float


@dataclass(frozen=True)
class HeroCombatMetrics:
    guid: int
    position: int
    hp: float
    max_hp: float
    stress: float
    spd: int
    dodge: float
    prot: float
    bleed_res: float
    blight_res: float
    backline_acc: float
    backline_dmg_min: int
    backline_dmg_max: int
    backline_dmg_mod: float
    backline_crit: float
    backline_stun_chance: float
    backline_bleed_dot: int
    backline_blight_dot: int
    backline_dot_chance: float
    can_hit_backline: bool
    front_acc: float
    front_dmg_min: int
    front_dmg_max: int
    front_dmg_mod: float
    front_crit: float
    heal_min: int
    heal_max: int
    is_aoe_heal: bool
    stress_heal: float
    clears_bleed: bool
    clears_blight: bool
    buff_dmg_mod: float = 0.0
    dmg_recv_mod: float = 0.0
    stress_recv_mod: float = 0.0
    heal_done_mod: float = 0.0
    backline_is_crit_valid: bool = True
    backline_is_aoe: bool = False
    front_is_crit_valid: bool = True
    self_heal: int = 0
    self_stress_heal: float = 0.0
    backline_ctrl_acc: float = 0.0
    backline_ctrl_stun: float = 0.0
    backline_ctrl_aoe: bool = False
    backline_ctrl_dmg_mod: float = -1.0
    backline_ctrl_is_crit_valid: bool = False
    is_afflicted: bool = False
    can_hit_front: bool = True
    bleed_chance_mod: float = 0.0
    blight_chance_mod: float = 0.0
    single_heal_min: int = 0
    single_heal_max: int = 0
    aoe_heal_min: int = 0
    aoe_heal_max: int = 0


@dataclass(frozen=True)
class EncounterMetrics:
    backline_displayed_hit: float
    backline_effective_hit: float
    first_strike_prob: float
    t1_neutralize_prob: float
    t2_kill_prob: float
    expected_t1_dmg: float
    t1_dmg_std: float
    mean_tail_loss: float
    cvar_5_loss: float
    regional_robustness: float
    target_name_zh: str


DUNGEON_BACKLINE_MONSTERS: dict[str, tuple[str, ...]] = {
    "crypts": ("skeleton_courtier", "cultist_witch"),
    "weald": ("crone", "fungal_artillery", "virago_hateful"),
    "warrens": ("swine_drummer", "swine_wretch"),
    "cove": ("fishman_shaman", "jellyfish"),
    "darkestdungeon": ("cultist_shrouded_D", "cultist_harpy_D", "cell_white_D", "totem_attack_D"),
    "town_invasion": ("brigand_hunter_D", "brigand_sapper_D"),
    "town": ("brigand_hunter_D", "brigand_sapper_D"),
}
DUNGEON_FRONTLINE_MONSTERS: dict[str, tuple[str, ...]] = {
    "crypts": ("skeleton_militia", "skeleton_defender", "skeleton_common"),
    "weald": ("fungal_bloat", "brigand_blood"),
    "warrens": ("swine_reaver", "swine_slasher"),
    "cove": ("fishman_harpoon", "octotank"),
    "darkestdungeon": ("cultist_warlord_D", "cultist_orgiastic_D"),
    "town_invasion": ("brigand_raider_D",),
    "town": ("brigand_raider_D",),
}


def dungeon_monster_pool_ids(dungeon: str, difficulty: int) -> tuple[str, ...]:
    """Return full difficulty-suffixed monster variant IDs for a dungeon's threat pool."""
    key = dungeon.lower().strip()
    suf = difficulty_suffix(key, difficulty)
    bases = (*DUNGEON_BACKLINE_MONSTERS.get(key, ()), *DUNGEON_FRONTLINE_MONSTERS.get(key, ()))
    return tuple(expand_monster_id(b, suf) for b in bases)


def monster_stress_damage(monster: MonsterVariantDef, gamedata: GameData) -> float:
    """Read exact max direct stress_amount from monster skills' effects (0.0 if none)."""
    vals = (
        float(e.stress_amount)
        for sk in monster.skills
        for eid in sk.effects
        if (e := gamedata.effects.get(eid)) and e.stress_amount
    )
    return max(vals, default=0.0)


def _pick_rep(
    gd: GameData, pref: tuple[str, ...], suf: str, flat: list[CompiledMonster], back: bool
) -> MonsterVariantDef | None:
    for bid in pref:
        if (cand := gd.monsters.get(expand_monster_id(bid, suf))) is not None:
            return cand
    if not flat:
        return None
    rep = max(flat, key=lambda m: (m.max_stress_skill, m.spd) if back else (m.hp, m.prot))
    return gd.monsters.get(rep.id)


def resolve_dungeon_threat(gamedata: GameData, dungeon: str, difficulty: int) -> DungeonThreatProfile:
    """Derive dungeon threat profile strictly from EncounterPool + gamedata.monsters."""
    key = dungeon.lower().strip()
    ck = ("dungeon_threat", key, int(difficulty), len(gamedata.monsters))

    def _build() -> DungeonThreatProfile:
        tier = max(0, min(3, (difficulty - 1) // 2))
        pool = build_encounter_pool(gamedata, key, difficulty)
        flat = list({m.id: m for g in pool.groups for m in g}.values())
        back = _pick_rep(gamedata, DUNGEON_BACKLINE_MONSTERS.get(key, ()), pool.suffix, flat, True)
        front = _pick_rep(gamedata, DUNGEON_FRONTLINE_MONSTERS.get(key, ()), pool.suffix, flat, False)
        wsk = [m for m in flat if m.skills]
        n = max(1, len(wsk))
        f_sk = (
            max((s for s in front.skills if s.dmg_max > 0), key=lambda s: s.dmg_min + s.dmg_max, default=None)
            if front
            else None
        )
        rf = 0.20 + 0.15 * tier
        bl_t = min(1.0, (sum(1 for m in wsk if any(s.dots[0] > 0 for s in m.skills)) / n) * 2.5) if wsk else 0.35
        po_t = min(1.0, (sum(1 for m in wsk if any(s.dots[2] > 0 for s in m.skills)) / n) * 2.5) if wsk else 0.35
        return DungeonThreatProfile(
            key, difficulty, gamedata.tr(f"str_monstername_{back.id}", back.id) if back else "后排敌怪",
            max(1, back.hp) if back else 12 + 4 * tier,
            float(back.def_) if back else 0.10 + 0.08 * tier,
            float(back.prot) if back else 0.0,
            int(back.spd) if back else 6 + tier,
            float(back.resistances.stun) if back else rf,
            float(back.resistances.bleed) if back else rf,
            float(back.resistances.poison) if back else rf,
            monster_stress_damage(back, gamedata) if back else 0.0,
            max(1, front.hp) if front else 16 + 6 * tier,
            float(front.def_) if front else 0.05 + 0.08 * tier,
            float(front.prot) if front else 0.10,
            int(f_sk.dmg_min) if f_sk else 4 + 2 * tier,
            int(f_sk.dmg_max) if f_sk else 8 + 3 * tier,
            float(f_sk.atk) if f_sk else 0.80 + 0.08 * tier,
            int(front.spd) if front else 3 + tier,
            back.enemy_types[0] if back and back.enemy_types else "unholy",
            bl_t, po_t,
            min(1.0, max((m.max_stress_skill for m in wsk), default=0.0) / 20.0) if wsk else 0.65,
            min(1.0, max((m.prot for m in wsk), default=0.0) / 0.50) if wsk else 0.35,
            min(1.0, max((m.dodge for m in wsk), default=0.0) / 0.40) if wsk else 0.35,
        )

    return gamedata.cached(ck, _build)


def compute_regional_robustness(heroes: list[HeroCombatMetrics], threat: DungeonThreatProfile) -> float:
    """Evaluate 0..20 regional matchup score against dungeon threats."""
    if not heroes:
        return 0.0
    avg_bl = sum(h.bleed_res for h in heroes) / len(heroes)
    avg_po = sum(h.blight_res for h in heroes) / len(heroes)
    bl_d = sum(1 for h in heroes if h.backline_bleed_dot > 0 and h.backline_blight_dot == 0)
    po_d = sum(1 for h in heroes if h.backline_blight_dot > 0)
    sc = 12.0 + (2.0 if any(h.heal_max > 0 for h in heroes) else -4.0)
    if threat.backline_bleed_res >= 1.5:
        sc -= 2.5 * bl_d
    elif threat.backline_bleed_res <= 0.35:
        sc += 2.0 * min(2, bl_d)
    if threat.backline_blight_res <= 0.35 and po_d > 0:
        sc += 2.2 * min(2, po_d)
    sc += threat.bleed_threat * (2.5 if any(h.clears_bleed for h in heroes) else (avg_bl - 0.30) * 4.0)
    sc += threat.blight_threat * (2.5 if any(h.clears_blight for h in heroes) else (avg_po - 0.30) * 4.0)
    sc += threat.stress_threat * (2.0 if any(h.stress_heal > 0.0 for h in heroes) else -1.0)
    if threat.prot_threat >= 0.65 and po_d > 0:
        sc += 1.8
    return float(min(20.0, max(0.0, sc)))
