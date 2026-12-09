"""Verified DD1 encounter pools, Boss compositions, pre-compiled monsters, and battle rules."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from dd1_calc.boss_rules import detect_boss_profile
from dd1_calc.combat_battle_ops import (
    HeroState as HeroState,
    MonsterState as MonsterState,
    clear_unit_guards as clear_unit_guards,
    compact_heroes as compact_heroes,
    compact_monsters as compact_monsters,
    shift_hero_rank as shift_hero_rank,
    shuffle_ranks as shuffle_ranks,
)
from dd1_calc.combat_rules import (
    PROT_HARD_CAP as PROT_HARD_CAP,
    BattleOutcome as BattleOutcome,
    BattleRules as BattleRules,
    apply_dmg_and_prot as apply_dmg_and_prot,
    build_battle_rules as build_battle_rules,
    exact_hit_prob as exact_hit_prob,
    ranks_to_mask as ranks_to_mask,
    size_rank_mask as size_rank_mask,
)
from dd1_calc.gamedata import GameData, MonsterSkillDef, MonsterVariantDef, parse_target_spec
from dd1_calc.models import QuestSnapshot
from dd1_calc.monster_ai import CompiledBrain, get_compiled_brains

REGION_ENCOUNTERS: dict[str, tuple[tuple[str, ...], ...]] = {
    "crypts": (
        ("skeleton_common", "skeleton_militia", "skeleton_courtier", "skeleton_arbalist"),
        ("skeleton_defender", "skeleton_spear", "skeleton_courtier", "cultist_witch"),
        ("skeleton_captain", "skeleton_militia", "skeleton_courtier"),
        ("cultist_brawler", "skeleton_militia", "cultist_witch", "madman"),
    ),
    "warrens": (
        ("swine_reaver", "swine_slasher", "swine_drummer", "swine_wretch"),
        ("swinetaur", "swine_drummer", "swine_wretch"),
        ("carrion_eater_big", "swine_slasher", "swine_wretch"),
        ("brigand_cutthroat", "swine_reaver", "swine_drummer", "cultist_witch"),
    ),
    "weald": (
        ("fungal_bloat", "fungal_bloat", "fungal_artillery", "crone"),
        ("unclean_giant", "crone", "fungal_artillery"),
        ("brigand_blood", "brigand_fusilier", "crone"),
        ("rabid_dog", "ectoplasm", "crone", "fungal_artillery"),
    ),
    "cove": (
        ("fishman_harpoon", "octotank", "fishman_shaman", "jellyfish"),
        ("fishman_crabby", "fishman_shaman", "fishman_harpoon"),
        ("bloated_corpse", "fishman_harpoon", "fishman_shaman", "cultist_witch"),
        ("ghoul", "fishman_shaman", "jellyfish"),
    ),
}
CHAMPION_REPLACEMENTS = {
    "crypts": (2, 1, "skeleton_bearer"), "warrens": (2, 1, "swine_skiver"),
    "weald": (2, 2, "virago_hateful"), "cove": (1, 2, "drowned_pirate"),
}
DD_ENCOUNTERS: dict[str, tuple[tuple[str, ...], ...]] = {
    "dd1": (("cultist_warlord_D", "cultist_orgiastic_D", "cultist_shrouded_D", "cultist_harpy_D"), ("errant_flesh_dog_D", "errant_flesh_dog_D", "errant_flesh_bat_D", "cultist_shrouded_D")),
    "dd2": (("cultist_warlord_D", "cultist_orgiastic_D", "cultist_shrouded_D", "cultist_harpy_D"), ("templar_melee_mb_D", "templar_ranged_mb_D")),
    "dd3": (("cyst_D", "cell_white_D"), ("cultist_warlord_D", "cultist_orgiastic_D", "cultist_shrouded_D", "cultist_harpy_D")),
    "dd4": (("ancestor_heart_D",),),
}
TOWN_INVASION_ENCOUNTERS = (
    ("brigand_raider_D", "brigand_raider_D", "brigand_hunter_D", "brigand_hunter_D"),
    ("brigand_raider_D", "brigand_sapper_D", "brigand_barrel_D", "brigand_hunter_D"),
)
BOSS_COMPOSITIONS: dict[str, tuple[str, ...]] = {
    "necromancer": ("skeleton_common", "skeleton_militia", "skeleton_courtier", "necromancer"),
    "prophet": ("pew_small", "pew_medium", "pew_large", "prophet"),
    "hag": ("cauldron_empty", "hag"),
    "pounder": ("brigand_cutthroat", "brigand_cannon", "brigand_fuseman", "brigand_fusilier"),
    "swine": ("swine_prince", "swine_piglet"),
    "flesh": ("formless_melee", "formless_ranged", "formless_guard", "formless_weak"),
    "siren": ("fishman_harpoon", "fishman_shaman", "siren"),
    "crew": ("drowned_anchored", "drowned_captain"),
    "shrieker": ("crow", "nest"),
    "dd1": ("shuffler_D", "cultist_shrouded_D"),
    "dd2": ("templar_melee_mb_D", "templar_ranged_mb_D"),
    "dd3": ("cyst_D", "cell_white_D"),
    "dd4": ("ancestor_heart_D",),
    "vvulf": ("brigand_raider_D", "brigand_sapper_D", "brigand_barrel_D", "brigand_hunter_D"),
}
_BOSS_PFX = (
    "necromancer", "prophet", "pew_", "hag", "cauldron", "brigand_cannon", "brigand_fuseman",
    "swine_prince", "swine_piglet", "formless_", "siren", "drowned_captain", "drowned_anchored",
    "crow", "nest", "shuffler", "templar_", "cyst", "ancestor_", "collector", "shambler",
    "brigand_sapper", "brigand_barrel", "corpse",
)


@dataclass(frozen=True, slots=True)
class CompiledMonsterSkill:
    id: str
    launch_ranks: tuple[int, ...]
    launch_mask: int
    target_mask: int
    is_friendly: bool
    is_self: bool
    is_aoe: bool
    atk: float
    dmg_min: int
    dmg_max: int
    crit: float
    stress: tuple[float, float, int, int, float]
    dots: tuple[int, float, int, float, int]
    ctrl: tuple[float, int, float, float, float]
    flags: tuple[bool, bool, bool, bool, bool]
    key_statuses: tuple[str, ...]
    ignore_guard: bool = False
    is_heal: bool = False
    is_stun: bool = False
    is_capture: bool = False
    guard_dur: int = 2


@dataclass(frozen=True, slots=True)
class CompiledMonster:
    id: str
    base_class: str
    size: int
    hp: int
    dodge: float
    prot: float
    spd: int
    turns_per_round: int
    res: tuple[float, float, float, float, float]
    enemy_types: tuple[str, ...]
    brain: CompiledBrain
    skills: tuple[CompiledMonsterSkill, ...]
    spawn_stealth_turns: int
    spawn_riposte: bool
    max_stress_skill: float
    max_avg_dmg: float
    is_captor: bool
    has_darkest_eye: bool = False
    has_friendly_skill: bool = False
    static_sk_cache: dict[tuple[int, int], Any] = field(default_factory=dict, hash=False, compare=False)


@dataclass(frozen=True, slots=True)
class EncounterPool:
    dungeon: str
    difficulty: int
    suffix: str
    groups: tuple[tuple[CompiledMonster, ...], ...]
    boss_group: tuple[CompiledMonster, ...] | None = None
    is_unknown_region: bool = False


def difficulty_suffix(dungeon: str, difficulty: int) -> str:
    key = dungeon.lower().strip()
    return "_D" if key in ("darkestdungeon", "town_invasion", "town") else ("_A" if difficulty <= 1 else ("_B" if difficulty <= 3 else "_C"))


def expand_monster_id(base_id: str, suffix: str) -> str:
    return base_id if base_id.endswith(("_A", "_B", "_C", "_D")) else f"{base_id}{suffix}"


def _compile_monster_skill(sk: MonsterSkillDef, gd: GameData, crit_add: float) -> CompiledMonsterSkill:
    spec = parse_target_spec(sk.target_spec)
    launch = tuple(sorted(set(sk.launch_ranks))) if sk.launch_ranks else (1, 2, 3, 4)
    sd = sc = dsc = bc = pc = stc = tc = dc = tm = 0.0
    ds = dsd = bl = po = heal = 0
    ddur, gdur, gf, sp, cap, ctrl, rt, ks_list = 3, 2, False, False, False, False, False, []
    for eid in sk.effects:
        if (e := gd.effects.get(eid)) is None:
            continue
        ch = float(e.chance or 1.0)
        if e.stress_amount and e.stress_amount > 0:
            sd, sc = sd + float(e.stress_amount), max(sc, ch)
        if e.dot_stress and e.dot_stress > 0:
            ds, dsd, dsc = max(ds, int(e.dot_stress)), max(dsd, int(e.duration or 3)), max(dsc, ch)
        if e.dot_bleed and e.dot_bleed > 0:
            bl, bc, ddur = max(bl, int(e.dot_bleed)), max(bc, ch), max(ddur, int(e.duration or 3))
        if e.dot_poison and e.dot_poison > 0:
            po, pc, ddur = max(po, int(e.dot_poison)), max(pc, ch), max(ddur, int(e.duration or 3))
        stc, tc, dc = (max(stc, ch) if e.stun else stc), (max(tc, ch) if e.tag else tc), (max(dc, ch) if e.disease else dc)
        heal = max(heal, int(e.heal)) if (e.heal and e.heal > 0) else heal
        if e.guard:
            gf, gdur = True, max(1, int(e.duration or 2))
        sp, cap = sp or bool(e.shuffle_party), cap or bool(e.capture)
        ctrl, rt = ctrl or bool(e.control and e.control > 0), rt or bool(e.performer_rank_target)
        if e.key_status:
            ks = e.key_status.lower()
            if ks not in ks_list:
                ks_list.append(ks)
            if ks == "tagged":
                tm = max(tm, float(e.damage_high_multiply or e.damage_low_multiply or 0.0))
    return CompiledMonsterSkill(
        sk.id, launch, ranks_to_mask(launch), ranks_to_mask(spec.ranks) if spec.ranks else 15,
        spec.is_friendly, spec.is_self, spec.is_aoe, float(sk.atk), int(sk.dmg_min), int(sk.dmg_max),
        max(0.0, float(sk.crit) + (crit_add if sk.dmg_max > 0 else 0.0)), (sd, sc, ds, dsd, dsc),
        (bl, bc, po, pc, ddur), (stc, heal, tc, dc, tm), (gf, sp, cap, ctrl, rt), tuple(ks_list),
        False, heal > 0, stc > 0.0, cap, gdur,
    )


def _compile_monster(mv: MonsterVariantDef, gd: GameData, brains: dict[str, CompiledBrain], hp_m: float, crit_a: float) -> CompiledMonster:
    st_t, rip, prot_a = 0, False, 0.0
    for eid in mv.spawn_effects:
        if (eff := gd.effects.get(eid)) is None:
            continue
        st_t, rip = (max(st_t, int(eff.duration or 2)) if eff.stealth else st_t), rip or bool(eff.riposte)
        for bid in eff.buff_ids:
            if (b := gd.buffs.get(bid)) and b.stat_type == "combat_stat_add" and b.stat_sub_type == "protection_rating":
                prot_a += float(b.amount)
    fb = CompiledBrain("default", {}, (), (), {}, 1.0, (), (1, "", 0.0, 1.0))
    brain = brains.get(mv.monster_brain_id) or brains.get("default") or fb
    c_sk = tuple(_compile_monster_skill(s, gd, crit_a) for s in mv.skills)
    r = mv.resistances
    return CompiledMonster(
        mv.id, mv.base_class or mv.id.rsplit("_", 1)[0], max(1, int(mv.size)),
        max(1, int(math.ceil(mv.hp * (1.0 + hp_m) - 1e-9))), float(mv.def_), min(0.80, float(mv.prot) + prot_a),
        int(mv.spd), max(0, int(mv.turns_per_round)),
        (float(r.stun), float(r.bleed), float(r.poison), float(r.debuff), float(r.move_resist)),
        tuple(mv.enemy_types), brain, c_sk, st_t, rip,
        max((s.stress[0] + s.stress[2] * s.stress[3] for s in c_sk), default=0.0),
        max(((s.dmg_min + s.dmg_max) * 0.5 for s in c_sk), default=0.0),
        mv.base_class.startswith("cauldron"),
        any(s.id == "darkest_eye" for s in c_sk), any(s.is_friendly for s in c_sk),
    )


def get_compiled_monsters(gamedata: GameData, game_mode: str = "base") -> dict[str, CompiledMonster]:
    """Return a shallow copy of the instance-cached compiled monster catalog with mode overrides."""
    mode_k = game_mode.lower().strip() or "base"
    ck = ("compiled_monsters", mode_k, len(gamedata.monsters), len(gamedata.effects))

    def _build() -> dict[str, CompiledMonster]:
        rp = ov.rules_patch if (ov := gamedata.mode_override(mode_k)) else {}
        hp_m, crit_a = float(rp.get("new_game_plus_monster_max_hp_modifier", 0.0)), float(rp.get("new_game_plus_monster_crit_modifier", 0.0))
        brains = get_compiled_brains(gamedata)
        return {mid: _compile_monster(mv, gamedata, brains, hp_m, crit_a) for mid, mv in gamedata.monsters.items()}

    return dict(gamedata.cached(ck, _build))


def _build_neutral_groups(catalog: dict[str, CompiledMonster], suffix: str) -> tuple[tuple[CompiledMonster, ...], ...]:
    pool = sorted(
        (m for mid, m in catalog.items() if mid.endswith(suffix) and m.turns_per_round >= 1 and m.skills and not any(m.base_class.startswith(p) for p in _BOSS_PFX)),
        key=lambda m: (m.size, m.id),
    )
    sz1 = [m for m in pool if m.size == 1] or [m for m in catalog.values() if m.size == 1 and m.skills][:8]
    sz2 = [m for m in pool if m.size == 2]
    if not sz1:
        return ()
    fr, bk = sorted(sz1, key=lambda m: (-m.hp, m.id)), sorted(sz1, key=lambda m: (-m.max_stress_skill, -m.spd, m.id))
    return tuple(
        (sz2[k % len(sz2)], bk[k % len(bk)], bk[(k + 1) % len(bk)]) if (k == 2 and sz2)
        else (fr[k % len(fr)], fr[(k + 1) % len(fr)], bk[k % len(bk)], bk[(k + 1) % len(bk)])
        for k in range(4)
    )


def _resolve_group(ids: tuple[str, ...], suffix: str, catalog: dict[str, CompiledMonster]) -> tuple[CompiledMonster, ...] | None:
    res = [catalog.get(expand_monster_id(mid, suffix)) for mid in ids]
    if any(m is None for m in res):
        return None
    grp = tuple(m for m in res if m is not None)
    return grp if sum(m.size for m in grp) == 4 else None


def build_encounter_pool(gamedata: GameData, dungeon: str, difficulty: int, game_mode: str = "base", quest: QuestSnapshot | None = None) -> EncounterPool:
    """Build verified size-4 EncounterPool from real gamedata monsters with boss & mode overrides."""
    key, mode_k = dungeon.lower().strip(), game_mode.lower().strip() or "base"
    boss_key = prof.key if (quest is not None and (prof := detect_boss_profile(quest))) else ""
    ck = ("encounter_pool", key, int(difficulty), mode_k, boss_key, len(gamedata.monsters))

    def _build() -> EncounterPool:
        suffix, catalog = difficulty_suffix(dungeon, difficulty), get_compiled_monsters(gamedata, mode_k)
        raw_groups, is_unknown = [], False
        if key in REGION_ENCOUNTERS:
            raw_groups = [tuple(g) for g in REGION_ENCOUNTERS[key]]
            if suffix == "_C" and key in CHAMPION_REPLACEMENTS:
                gi, si, cid = CHAMPION_REPLACEMENTS[key]
                patched = list(raw_groups[gi])
                patched[si] = cid
                raw_groups[gi] = tuple(patched)
        elif key == "darkestdungeon":
            raw_groups = list(DD_ENCOUNTERS[boss_key if boss_key in DD_ENCOUNTERS else "dd1"])
        elif key in ("town_invasion", "town"):
            raw_groups = list(TOWN_INVASION_ENCOUNTERS)
        else:
            is_unknown = True
        groups = tuple(g for rg in raw_groups if (g := _resolve_group(rg, suffix, catalog)) is not None)
        if not groups:
            groups = _build_neutral_groups(catalog, suffix)
            is_unknown = is_unknown or key not in (*REGION_ENCOUNTERS, "darkestdungeon", "town_invasion", "town")
        boss_grp = _resolve_group(BOSS_COMPOSITIONS[boss_key], suffix, catalog) if boss_key in BOSS_COMPOSITIONS else None
        return EncounterPool(key, difficulty, suffix, groups, boss_grp, is_unknown)

    return gamedata.cached(ck, _build)
