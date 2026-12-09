"""Core DD1 battle rule tables, hit/damage/PROT math, and shared state value objects."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from dd1_calc.gamedata import GameData, RulesData

PROT_HARD_CAP = 0.80


def ranks_to_mask(ranks: tuple[int, ...] | list[int]) -> int:
    mask = 0
    for r in ranks:
        if 1 <= r <= 4:
            mask |= 1 << (r - 1)
    return mask


def size_rank_mask(rank: int, size: int) -> int:
    return (((1 << max(1, size)) - 1) << max(0, rank - 1)) & 15


@dataclass(frozen=True, slots=True)
class BattleOutcome:
    t1_suppression_ratio: float
    rounds_taken: int
    stall_recovery_used: bool
    stall_stress_triggered: bool
    heroes_alive: int
    dd_events: int
    zero_bleed_heals: int = 0


class HeroState:
    __slots__ = (
        "tpl", "rank", "rank_mask", "hp", "max_hp", "min_hp", "stress", "stress_jump", "spd",
        "alive", "afflicted", "virtued", "diseased", "dd_hits", "dd_recovery",
        "stunned", "stun_buf", "dots", "marked", "st_dmg", "st_crit", "rip_rem",
        "guarded_by", "guarding", "guard_rem", "guard_prot", "guard_dodge",
        "mode", "miss_streak", "controlled", "pbuf", "used", "zero_bleed_heals",
        "aff_u", "db_u",
    )
    size = 1

    def __init__(self, tpl: Any, rank: int, hp: float, max_hp: float, stress: float, *, afflicted: bool = False) -> None:
        self.tpl, self.rank, self.rank_mask = tpl, rank, 1 << (rank - 1)
        self.hp, self.max_hp, self.min_hp, self.stress, self.stress_jump = hp, max_hp, hp, stress, 0.0
        self.alive, self.afflicted, self.virtued, self.diseased = True, afflicted, False, False
        self.dd_hits, self.dd_recovery, self.zero_bleed_heals = 0, False, 0
        self.aff_u, self.db_u = -1.0, -1.0
        self.dots, self.pbuf, self.used = [0, 0, 0, 0, 0, 0], [0.0, 0.0, 0.0, 0.0], {}
        self.reset_for_battle()

    def reset_for_battle(self) -> None:
        self.rank, self.rank_mask = self.tpl.position, 1 << (self.tpl.position - 1)
        self.min_hp, self.spd, self.stress_jump = self.hp, self.tpl.defense[0], 0.0
        self.stunned = self.marked = self.controlled = False
        self.stun_buf = self.st_dmg = self.st_crit = self.guard_prot = self.guard_dodge = 0.0
        self.rip_rem = self.miss_streak = self.guard_rem = 0
        self.guarded_by = self.guarding = None
        self.mode = "human"
        d, p = self.dots, self.pbuf
        d[0] = d[1] = d[2] = d[3] = d[4] = d[5] = 0
        p[0] = p[1] = p[2] = p[3] = 0.0
        if self.used:
            self.used.clear()


class MonsterState:
    __slots__ = (
        "tpl", "rank", "rank_mask", "size", "hp", "max_hp", "spd", "base_class", "is_stress", "pri",
        "alive", "acted_r1", "stunned", "stun_buf", "dots", "marked", "stealth_rem",
        "rip_rem", "guarded_by", "guarding", "guard_rem", "is_empty_captor", "cooldowns",
    )

    def __init__(self, tpl: Any, rank: int) -> None:
        self.dots = [0, 0, 0, 0]
        self.cooldowns: dict[str, int] = {}
        self.reset(tpl, rank)

    def reset(self, tpl: Any, rank: int) -> None:
        self.tpl, self.rank, self.size = tpl, rank, tpl.size
        self.rank_mask = (((1 << tpl.size) - 1) << (rank - 1)) & 15
        self.hp = self.max_hp = float(tpl.hp)
        self.spd, self.base_class, self.is_stress = tpl.spd, tpl.base_class, tpl.max_stress_skill >= 10.0
        self.pri = (100 if self.is_stress else 0) + rank
        self.alive, self.acted_r1, self.stunned, self.marked, self.stun_buf = True, False, False, False, 0.0
        d = self.dots
        d[0] = d[1] = d[2] = d[3] = 0
        self.stealth_rem, self.rip_rem = tpl.spawn_stealth_turns, (2 if tpl.spawn_riposte else 0)
        self.guarded_by, self.guarding, self.guard_rem, self.is_empty_captor = None, None, 0, tpl.is_captor
        if self.cooldowns:
            self.cooldowns.clear()


def clear_unit_guards(idx: int, units: list[Any]) -> None:
    u = units[idx]
    if u.guarding is not None:
        w = u.guarding
        if 0 <= w < len(units) and units[w].guarded_by == idx:
            units[w].guarded_by = None
        u.guarding, u.guard_rem = None, 0
    if u.guarded_by is not None:
        g = u.guarded_by
        if 0 <= g < len(units) and units[g].guarding == idx:
            units[g].guarding, units[g].guard_rem = None, 0
        u.guarded_by = None


def _living_sorted(units: list[Any]) -> list[Any]:
    living, prev_r, ordered = [], -1, True
    for u in units:
        if u.alive:
            if u.rank < prev_r:
                ordered = False
            prev_r = u.rank
            living.append(u)
    if not ordered and len(living) > 1:
        for i in range(1, len(living)):
            cur, j = living[i], i - 1
            while j >= 0 and living[j].rank > cur.rank:
                living[j + 1] = living[j]
                j -= 1
            living[j + 1] = cur
    return living


def compact_heroes(heroes: list[HeroState]) -> None:
    for nr, o in enumerate(_living_sorted(heroes), start=1):
        o.rank, o.rank_mask = nr, 1 << (nr - 1)


def compact_monsters(monsters: list[MonsterState]) -> None:
    prev_r = -1
    for m in monsters:
        if m.alive:
            if m.rank < prev_r:
                rk = 1
                for o in _living_sorted(monsters):
                    o.rank = rk if rk <= 4 else 4
                    o.rank_mask = (((1 << o.size) - 1) << (o.rank - 1)) & 15
                    o.pri = (100 if o.is_stress else 0) + o.rank
                    rk += o.size
                return
            prev_r = m.rank
    rk = 1
    for m in monsters:
        if m.alive:
            m.rank = rk if rk <= 4 else 4
            m.rank_mask = (((1 << m.size) - 1) << (m.rank - 1)) & 15
            m.pri = (100 if m.is_stress else 0) + m.rank
            rk += m.size


def _shift_unit(unit: Any, delta: int, units: list[Any], is_hero: bool) -> None:
    if delta == 0 or not unit.alive:
        return
    living = _living_sorted(units)
    if unit not in living:
        return
    idx = living.index(unit)
    dst = max(0, min(len(living) - 1, idx + delta))
    if dst == idx:
        return
    living.insert(dst, living.pop(idx))
    if is_hero:
        for nr, o in enumerate(living, start=1):
            o.rank, o.rank_mask = nr, 1 << (nr - 1)
    else:
        rk = 1
        for o in living:
            o.rank = rk if rk <= 4 else 4
            o.rank_mask = (((1 << o.size) - 1) << (o.rank - 1)) & 15
            o.pri = (100 if o.is_stress else 0) + o.rank
            rk += o.size


def shift_hero_rank(hero: HeroState, delta: int, heroes: list[HeroState]) -> None:
    _shift_unit(hero, delta, heroes, True)


def shift_monster_rank(m: MonsterState, delta: int, monsters: list[MonsterState]) -> None:
    _shift_unit(m, delta, monsters, False)


def shuffle_ranks(units: list[Any], rng: Any) -> None:
    living = [u for u in units if u.alive]
    rks = [u.rank for u in living]
    rng.shuffle(rks)
    for u, r in zip(living, rks):
        u.rank, u.rank_mask = r, (((1 << u.size) - 1) << (r - 1)) & 15
        if hasattr(u, "pri"):
            u.pri = (100 if u.is_stress else 0) + r


def build_m_pri(
    monsters: list[MonsterState], out_buf: list[tuple[int, MonsterState]] | None = None
) -> tuple[int, int, list[tuple[int, MonsterState]]]:
    """Return (alive_count, alive_rank_bits, living monsters sorted by descending base priority)."""
    cnt = bits = 0
    alive = out_buf if out_buf is not None else []
    alive.clear()
    for i, m in enumerate(monsters):
        if m.alive:
            cnt, bits = cnt + 1, bits | m.rank_mask
            alive.append((i, m))
    if cnt > 1:
        for i in range(1, cnt):
            cur = alive[i]
            cp, j = cur[1].pri, i - 1
            while j >= 0 and alive[j][1].pri < cp:
                alive[j + 1] = alive[j]
                j -= 1
            alive[j + 1] = cur
    return cnt, bits, alive


@dataclass(frozen=True, slots=True)
class BattleRules:
    hit_cfg: tuple[float, float, int, float, float, float]
    crit_cfg: tuple[float, float, float, float, float, float, float, float]
    heal_cfg: tuple[float, float, float, float, float]
    stress_cfg: tuple[float, float, float, float, float, float]
    dd_cfg: tuple[float, float, float, float, float]
    stall_cfg: tuple[int, int, int, int, int, int, float, int]
    torch_cfg: tuple[float, float, float, float, float, float]
    surprise_cfg: tuple[float, float, float, float, float, float, float, float] = (
        0.15, 0.25, 0.0, 0.10, 0.10, 0.25, 0.65, 0.65,
    )


def _resolve_torch_mods(r: RulesData, rp: dict[str, Any], torch_level: float) -> dict[str, Any]:
    dark = rp.get("darkness")
    dtbl = dark.get("range_table") if isinstance(dark, dict) else None
    if dtbl:
        for row in dtbl:
            rng = row.get("range", {})
            lo, hi = float(rng.get("lower", -999)), float(rng.get("upper", 999))
            if (lo < torch_level <= hi) or (torch_level == 0.0 and hi == 0.0):
                return row.get("value") or {}
    for tb in r.torch_brackets:
        if tb.min_torch <= torch_level <= tb.max_torch:
            return tb.modifiers
    return {}


def build_battle_rules(gd: GameData, game_mode: str = "base", torch_level: float = 85.0) -> BattleRules:
    """Compile BattleRules from gamedata.rules + mode_overrides + torch bracket."""
    ck = ("battle_rules", game_mode.lower().strip() or "base", round(float(torch_level), 1), len(gd.effects))

    def _build() -> BattleRules:
        r: RulesData = gd.rules
        rr, ec = r.raw_rules, r.engine_constants
        ov = gd.mode_override(game_mode)
        rp = ov.rules_patch if ov else {}
        mc = rp.get("monster_crit") or rr.get("monster_crit") or {}
        pc = rr.get("player_crit") or {}
        se = gd.effects.get(str(rr.get("stall_stress_effect_name", "stall_stress")))
        tm = _resolve_torch_mods(r, rp, torch_level)
        d_sc = 15.0 if torch_level >= 76.0 else (7.5 if torch_level >= 51.0 else 0.0)
        d_ms = 25.0 if torch_level >= 76.0 else (10.0 if torch_level >= 26.0 else 0.0)
        d_ps = 40.0 if torch_level <= 0.0 else (15.0 if torch_level <= 50.0 else 0.0)
        hit_cfg = (
            float(r.cutoff_always_hit),
            float(r.cutoff_always_miss),
            max(1, int(r.initiative_base)),
            float(r.player_crit_multiplier),
            float(r.monster_crit_multiplier),
            float(rr.get("consecutive_miss_reduction_acc_buff", 0.04)),
        )
        crit_cfg = (
            float(mc.get("stress_damage", 10.0)),
            float(mc.get("companion_stress_damage", 5.0)),
            float(mc.get("companion_stress_chance", 0.50)),
            float(pc.get("stress_relief", 3.0)),
            float(pc.get("companion_stress_relief", 3.0)),
            float(pc.get("companion_relief_chance", 0.25)),
            float(rr.get("killing_blow_stress_relief", 3.0)),
            float(rr.get("effect_crit_roll_mod", -0.20)),
        )
        heal_cfg = (
            float(ec.single_heal_crit_chance),
            float(ec.aoe_heal_crit_chance),
            float(ec.heal_crit_multiplier),
            float(rr.get("heal_buff_percent_min", 0.0)),
            float(rr.get("heal_buff_percent_max", 2.0)),
        )
        stress_cfg = (
            float(rr.get("stress_dmg_buff_min", 0.20)),
            float(rr.get("affliction_base_onset_chance", 0.75)),
            float(rr.get("stress_affliction_resisted", 45.0)),
            float(ec.heart_attack_stress_threshold),
            float(ec.heart_attack_post_stress),
            float(ec.death_blow_resist_cap),
        )
        dd_cfg = (
            float(rp.get("deaths_door_self_stress_dmg", rr.get("deaths_door_self_stress_dmg", 8.0))),
            float(rp.get("deaths_door_companion_stress_dmg", rr.get("deaths_door_companion_stress_dmg", 4.0))),
            float(rp.get("deaths_door_companion_stress_chance", rr.get("deaths_door_companion_stress_chance", 0.25))),
            float(rp.get("death_party_stress_damage", rr.get("death_party_stress_damage", 12.0))),
            float(rp.get("death_party_stress_chance", rr.get("death_party_stress_chance", 0.50))),
        )
        stall_cfg = (
            int(rr.get("stall_party_size_threshold", 3)),
            int(rr.get("stall_enemy_size_threshold", 2)),
            int(rr.get("stall_extra_round_size_threshold", 2)),
            int(rr.get("stall_extra_round_size_amount", 1)),
            int(rr.get("stall_round_stress_effect_threshold", 3)),
            int(rr.get("stall_round_summon_effect_threshold", 4)),
            float(se.stress_amount if se and se.stress_amount else 5.0),
            int(rr.get("stall_number_of_invalidating_skills_threshold", 2)),
        )
        torch_cfg = (
            float(tm.get("monster_attack_increase", 0.0)) / 100.0,
            float(tm.get("monster_damage_increase", 0.0)) / 100.0,
            float(tm.get("monster_crit_increase", 0.0)) / 100.0,
            float(tm.get("player_crit_increase", 0.0)) / 100.0,
            float(tm.get("player_def_increase", 0.0)) / 100.0,
            1.0 + float(tm.get("stress_damage_increase", 0.0)) / 100.0,
        )
        surprise_cfg = (
            float(tm.get("player_scouting_increase", d_sc)) / 100.0,
            float(tm.get("monsters_surprised_increase", d_ms)) / 100.0,
            float(tm.get("heroes_surprised_increase", d_ps)) / 100.0,
            float(rr.get("surprise_room_monsters_base_chance", 0.10)),
            float(rr.get("surprise_room_party_base_chance", 0.10)),
            float(rr.get("surprise_known_room_monsters_base_chance", 0.25)),
            float(rr.get("surprise_max_monsters_surprised_chance", 0.65)),
            float(rr.get("surprise_max_party_surprised_chance", 0.65)),
        )
        return BattleRules(hit_cfg, crit_cfg, heal_cfg, stress_cfg, dd_cfg, stall_cfg, torch_cfg, surprise_cfg)

    return gd.cached(ck, _build)


def apply_dmg_and_prot(
    base_roll: float, skill_dmg_mod: float, prot: float, buff_dmg_mod: float = 0.0, dmg_received_mod: float = 0.0
) -> int:
    """Apply multiplicative Base*(1+skill_mod)*(1+buff_dmg), PROT cap 80%, and dmg_received."""
    sk_s, bf_s, rv_s = 1.0 + skill_dmg_mod, 1.0 + buff_dmg_mod, 1.0 + dmg_received_mod
    if sk_s <= 0.0 or bf_s <= 0.0 or rv_s <= 0.0 or base_roll <= 0.0:
        return 0
    raw = math.ceil(base_roll * sk_s * bf_s - 1e-12)
    if raw <= 0:
        return 0
    p = PROT_HARD_CAP if prot > PROT_HARD_CAP else (0.0 if prot < 0.0 else prot)
    out = math.ceil((raw - math.floor(raw * p + 1e-12)) * rv_s - 1e-12)
    return out if out > 1 else 1


def exact_hit_prob(acc: float, dodge: float, cutoff_always_hit: float = 0.95, cutoff_always_miss: float = 0.0) -> float:
    """Exact DD1 hit probability including hidden +5% (displayed 95% = 100%, floor 5%)."""
    bonus = 1.0 - cutoff_always_hit if cutoff_always_hit < 1.0 else 0.0
    raw = acc - dodge
    if raw >= cutoff_always_hit - 1e-12:
        return 1.0
    if raw <= cutoff_always_miss + 1e-12:
        return bonus if bonus > 0.0 else 0.05
    p = raw + bonus
    return 1.0 if p > 1.0 else (0.05 if p < 0.05 else p)
