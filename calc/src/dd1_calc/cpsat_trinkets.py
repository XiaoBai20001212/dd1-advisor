"""Position-aware trinket pooling, lossless Top-8 pruning, and CP-SAT constraint/capacity helpers."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ortools.sat.python import cp_model

from dd1_calc.combat_threats import DungeonThreatProfile
from dd1_calc.cpsat_scoring import SCORE_SCALE, CandidateHero
from dd1_calc.gamedata import GameData, HeirloomExchangeRate, roster_size_tiers
from dd1_calc.models import HeroSnapshot, SaveSnapshot, ScenarioConstraints
from dd1_calc.scoring import derive_hero_context, score_trinket
from dd1_calc.skill_profiles import SkillCapability

# 4 heroes * 2 trinket slots == 8 max generic trinkets needed per hero for exact optimality.
_LOSSLESS_GENERIC_TOP_K: int = 8
_HEIRLOOM_EQ: dict[str, int] = {"crest": 1, "bust": 2, "deed": 2, "portrait": 3}


@dataclass(frozen=True)
class HeroTrinketPlan:
    """Pre-scored, lossless pruned trinket candidate weights for one hero in a quest."""

    generic_weights: tuple[tuple[str, int], ...]
    pos_weights: tuple[tuple[str, tuple[tuple[int, int], ...]], ...]


def trinket_pair_bonus(trinket_a: str, trinket_b: str, gamedata: GameData) -> float:
    """Wave 3 extension hook for trinket set pair bonuses (Wave 2 always returns 0.0)."""
    _ = (trinket_a, trinket_b, gamedata)
    return 0.0


def collect_trinket_pool(snapshot: SaveSnapshot) -> dict[str, int]:
    """Collect estate trinkets from storage + ALL living roster heroes (freely unequippable in town)."""
    pool: dict[str, int] = {}
    for item in snapshot.trinket_storage:
        if item.count > 0:
            pool[item.id] = pool.get(item.id, 0) + int(item.count)
    for hero in snapshot.roster:
        if hero.is_living():
            for tid in hero.trinkets:
                pool[tid] = pool.get(tid, 0) + 1
    return pool


def find_position_sensitive_trinkets(trinket_ids: list[str], gamedata: GameData) -> set[str]:
    """Dynamically scan trinket_pool for every trinket holding an `in_rank` buff rule."""
    ck = ("all_in_rank_trinkets", len(gamedata.trinkets), len(gamedata.buffs))

    def _scan_all() -> frozenset[str]:
        out: set[str] = set()
        for tid, tdef in gamedata.trinkets.items():
            for bid in tdef.buffs:
                bdef = gamedata.buffs.get(bid)
                if bdef is not None and (bdef.rule_type or "").lower() == "in_rank":
                    out.add(tid)
                    break
        return frozenset(out)

    all_pos = gamedata.cached(ck, _scan_all)
    return {tid for tid in trinket_ids if tid in all_pos}


def _scaled_trinket_weight(val: float) -> int:
    coeff = int(round(val * SCORE_SCALE))
    return min(-1, coeff) if val <= 0.0 else coeff


def precompute_hero_trinket_plan(
    hero: HeroSnapshot, skills: dict[str, SkillCapability], party_size: int,
    trinket_ids: list[str], pos_sensitive_ids: set[str], threat: DungeonThreatProfile,
    gamedata: GameData, boss_key: str, *, torch_level: float = 85.0,
    difficulty: int = 3, force_keep_dd: bool = False,
) -> HeroTrinketPlan:
    """Pre-score trinkets and keep lossless Top-8 positive generic + all positive in_rank + dd_trinket."""
    cap_flags = (
        any(sk.heal_max > 0 for sk in skills.values()),
        any(sk.stun_chance > 0 for sk in skills.values()),
        any(sk.blight_dot > 0 for sk in skills.values()),
        any(sk.bleed_dot > 0 for sk in skills.values()),
        any(sk.stress_heal > 0 for sk in skills.values()),
    )
    hero_ctx = derive_hero_context(
        hero.hero_class, gamedata, difficulty=difficulty,
        weapon_rank=hero.weapon_rank, armour_rank=hero.armour_rank, is_healer=cap_flags[0],
    )
    gen_pos: list[tuple[float, str]] = []
    pos_list: list[tuple[str, tuple[tuple[int, int], ...]]] = []
    dd_entry: tuple[str, int] | None = None

    for tid in trinket_ids:
        tdef = gamedata.trinkets.get(tid)
        if tdef and tdef.hero_class_requirements and hero.hero_class not in tdef.hero_class_requirements:
            continue
        if tid in pos_sensitive_ids:
            entries: list[tuple[int, int]] = []
            for p in range(1, party_size + 1):
                val, _ = score_trinket(
                    tid, gamedata, hero.hero_class, threat.dungeon, threat.primary_enemy_type,
                    position=p, capability_flags=cap_flags, hero_stress=hero.stress, boss_key=boss_key,
                    torch_level=torch_level, difficulty=difficulty, hero_context=hero_ctx,
                    weapon_rank=hero.weapon_rank, armour_rank=hero.armour_rank,
                )
                if val > 0.0:
                    entries.append((p, _scaled_trinket_weight(val)))
                elif tid == "dd_trinket" and force_keep_dd:
                    entries.append((p, 0))
            if entries:
                pos_list.append((tid, tuple(entries)))
            continue

        val, _ = score_trinket(
            tid, gamedata, hero.hero_class, threat.dungeon, threat.primary_enemy_type,
            position=None, capability_flags=cap_flags, hero_stress=hero.stress, boss_key=boss_key,
            torch_level=torch_level, difficulty=difficulty, hero_context=hero_ctx,
            weapon_rank=hero.weapon_rank, armour_rank=hero.armour_rank,
        )
        if val > 0.0:
            gen_pos.append((val, tid))
        elif tid == "dd_trinket" and force_keep_dd:
            dd_entry = (tid, 0)

    gen_pos.sort(key=lambda item: (-item[0], item[1]))
    top_gen = [(tid, _scaled_trinket_weight(val)) for val, tid in gen_pos[:_LOSSLESS_GENERIC_TOP_K]]
    cutoff = top_gen[-1][1] if len(top_gen) >= _LOSSLESS_GENERIC_TOP_K else 0
    if cutoff > 0:
        pruned_pos: list[tuple[str, tuple[tuple[int, int], ...]]] = []
        for tid, entries in pos_list:
            if tid == "dd_trinket" and force_keep_dd:
                pruned_pos.append((tid, entries))
                continue
            kept = tuple((p, w) for p, w in entries if w >= cutoff)
            if kept:
                pruned_pos.append((tid, kept))
        pos_list = pruned_pos
    if force_keep_dd and not any(tid == "dd_trinket" for tid, _ in top_gen):
        if dd_entry is not None:
            top_gen.append(dd_entry)
        else:
            for val, tid in gen_pos[_LOSSLESS_GENERIC_TOP_K:]:
                if tid == "dd_trinket":
                    top_gen.append((tid, _scaled_trinket_weight(val)))
                    break
    return HeroTrinketPlan(tuple(top_gen), tuple(pos_list))


def add_hero_trinket_model(
    model: cp_model.CpModel, hero_idx: int, plan: HeroTrinketPlan, yi: cp_model.IntVar,
    x: dict[tuple[int, int], cp_model.IntVar], t: dict[tuple[int, str], cp_model.IntVar],
    t_pos: dict[tuple[int, int, str], cp_model.IntVar], obj: list[cp_model.LinearExpr],
) -> None:
    """Create pruned trinket vars, exact in_rank linearization (0 t_pos if 1 valid rank), and objective."""
    t_vars: list[cp_model.IntVar] = []
    for tid, weight in plan.generic_weights:
        tv = model.NewBoolVar(f"t_{hero_idx}_{tid}")
        t[(hero_idx, tid)] = tv
        model.Add(tv <= yi)
        t_vars.append(tv)
        if weight != 0:
            obj.append(weight * tv)

    for tid, entries in plan.pos_weights:
        tv = model.NewBoolVar(f"t_{hero_idx}_{tid}")
        t[(hero_idx, tid)] = tv
        t_vars.append(tv)
        uniq_w = {w for _, w in entries}
        if len(uniq_w) == 1:
            w0 = entries[0][1]
            model.Add(tv <= sum(x[(hero_idx, p)] for p, _ in entries))
            if w0 != 0:
                obj.append(w0 * tv)
            continue
        model.Add(tv <= yi)
        tp_list: list[cp_model.IntVar] = []
        for p, wp in entries:
            tp = model.NewBoolVar(f"tp_{hero_idx}_{p}_{tid}")
            t_pos[(hero_idx, p, tid)] = tp
            model.Add(tp <= x[(hero_idx, p)])
            model.Add(tp <= tv)
            tp_list.append(tp)
            if wp != 0:
                obj.append(wp * tp)
        model.Add(sum(tp_list) == tv)

    if t_vars:
        model.Add(sum(t_vars) <= 2 * yi)


def _can_afford_heirlooms(
    stock: dict[str, int], need: dict[str, int], exchanges: Sequence[HeirloomExchangeRate]
) -> bool:
    if all(stock.get(k, 0) >= v for k, v in need.items()):
        return True
    pot_s = sum(stock.get(k, 0) * w for k, w in _HEIRLOOM_EQ.items())
    pot_n = sum(need.get(k, 0) * w for k, w in _HEIRLOOM_EQ.items())
    if not exchanges or pot_s < pot_n:
        return False
    m = cp_model.CpModel()
    z = [m.NewIntVar(0, (stock.get(e.from_type, 0) + pot_s) // max(1, e.from_amount), f"z{k}") for k, e in enumerate(exchanges)]
    for h in _HEIRLOOM_EQ:
        inflow = sum(e.to_amount * z[k] for k, e in enumerate(exchanges) if e.to_type == h)
        outflow = sum(e.from_amount * z[k] for k, e in enumerate(exchanges) if e.from_type == h)
        m.Add(stock.get(h, 0) + inflow - outflow >= need.get(h, 0))
    slv = cp_model.CpSolver()
    slv.parameters.random_seed = 0
    slv.parameters.num_search_workers = 1
    slv.parameters.max_deterministic_time = 0.5
    slv.parameters.max_time_in_seconds = 1.0
    return slv.Solve(m) in (cp_model.OPTIMAL, cp_model.FEASIBLE)


def detect_expandable_roster_delta(
    snapshot: SaveSnapshot, gamedata: GameData, ban_actions: set[str]
) -> int:
    """Detect extra roster slots obtainable this week via stage_coach.rostersize (+ exchanges)."""
    sc = next((b for b in snapshot.buildings if b.id == "stage_coach" and b.unlocked), None)
    utree = gamedata.effective_building_upgrade("stage_coach.rostersize", snapshot.game_mode) if sc else None
    tiers = roster_size_tiers(snapshot.game_mode, gamedata)
    cur_lv = max(0, int(sc.upgrades.get("rostersize", 0))) if sc else 0
    if sc is None or utree is None or cur_lv >= len(utree.tiers) or cur_lv + 1 >= len(tiers):
        return 0
    w = snapshot.wallet
    stock = {"bust": int(w.bust), "portrait": int(w.portrait), "deed": int(w.deed), "crest": int(w.crest)}
    free_bldg = sum(1 for tag in snapshot.active_free_upgrade_tags if tag.strip().lower() == "building")
    need: dict[str, int] = {}
    delta = 0
    for idx in range(cur_lv, min(cur_lv + 2, len(utree.tiers), len(tiers) - 1)):
        tier = utree.tiers[idx]
        if f"building_upgrade:stage_coach.rostersize:{tier.code}" in ban_actions:
            break
        if free_bldg > 0:
            free_bldg -= 1
        else:
            for k, v in tier.costs.items():
                if v > 0:
                    need[k] = need.get(k, 0) + int(v)
        if not _can_afford_heirlooms(stock, need, gamedata.heirloom_exchanges):
            break
        delta += max(0, int(tiers[idx + 1]) - int(tiers[idx]))
    return delta


def parse_party_constraints(
    cands: list[CandidateHero], constraints: ScenarioConstraints | None
) -> tuple[set[int], set[int], set[int], dict[int, set[str]], set[str], list[str]]:
    """Parse ScenarioConstraints into candidate index pins/bans, keep_heroes, and banned_unlocks."""
    pinned: set[int] = set()
    banned: set[int] = set()
    keep_heroes: set[int] = set()
    banned_unlocks: dict[int, set[str]] = {}
    ban_actions: set[str] = set()
    if constraints is None:
        return pinned, banned, keep_heroes, banned_unlocks, ban_actions, []
    constraints.validate_static()
    norm = constraints.normalized()
    by_guid = {c.hero.guid: i for i, c in enumerate(cands)}
    for g in norm.pin_heroes:
        if g not in by_guid:
            return pinned, banned, keep_heroes, banned_unlocks, ban_actions, [f"锁定英雄 #{g} 不在当前副本可用候选池中，无法组建合法队伍。"]
        pinned.add(by_guid[g])
    banned, keep_heroes, ban_actions = {by_guid[g] for g in norm.ban_heroes if g in by_guid}, set(norm.keep_heroes), set(norm.ban_actions)
    for act in ban_actions:
        parts = act.split(":", 2)
        if len(parts) >= 2 and parts[0] in ("recruit", "dismiss") and parts[1].isdigit():
            g = int(parts[1])
            if parts[0] == "dismiss":
                keep_heroes.add(g)
            elif g in by_guid and cands[by_guid[g]].is_from_coach:
                if by_guid[g] in pinned:
                    return pinned, banned, keep_heroes, banned_unlocks, ban_actions, [f"约束冲突：马车英雄 #{g} 同时被锁定出征与禁止招募（{act}）。"]
                banned.add(by_guid[g])
        elif len(parts) == 3 and parts[0] == "unlock_skill" and parts[1].isdigit() and parts[2]:
            banned_unlocks.setdefault(int(parts[1]), set()).add(parts[2])
    return pinned, banned, keep_heroes, banned_unlocks, ban_actions, []
