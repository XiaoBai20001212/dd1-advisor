"""Deterministic parser and runtime evaluator for all 165 DD1 monster_brains."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from dd1_calc.gamedata import GameData, MonsterBrainDef

_DEF_BOUNDS = (0, 99, 0, 99, 0, 99, 0, 99, 99, 0, 0, 0, 0, 0, 99)
_RES_IDX = {"stun": 0, "bleed": 1, "poison": 2, "blight": 2, "debuff": 3, "move": 4, "disease": 5}


@dataclass(frozen=True, slots=True)
class SkillDesire:
    dtype: str
    base_chance: float
    skill_id: str
    ally_class: str
    key_status: str
    hp_thresh: float
    turn_cfg: tuple[int, int, float, bool]
    has_gate: bool
    has_bounds_gate: bool
    bounds: tuple[int, ...]
    cap_cfg: tuple[bool, bool, bool | None]


@dataclass(frozen=True, slots=True)
class TargetDesire:
    dtype: str
    base_chance: float
    skill_id: str
    modes: tuple[bool, bool, bool, bool]
    ally_class: str
    res_idx: int
    flags: tuple[bool, bool, bool, bool, bool, bool]
    guard_req: tuple[bool | None, bool | None]


@dataclass(frozen=True, slots=True)
class CompiledBrain:
    brain_id: str
    cooldowns: dict[str, int]
    skill_desires: tuple[SkillDesire, ...]
    target_desires: tuple[TargetDesire, ...]
    static_sk_w: dict[str, float]
    static_sk_all: float
    dyn_sk_desires: tuple[SkillDesire, ...]
    fast_tg: tuple[int, str, float, float]
    needs_acted_heroes: bool = False


@dataclass(slots=True)
class AIContext:
    round_num: int
    is_first_initiative: bool
    actor_idx: int
    heroes: list[Any]
    monsters: list[Any]
    marked_ranks: set[int] = field(default_factory=set)
    acted_hero_indices: set[int] = field(default_factory=set)
    corpses_enabled: bool = True


def _compile_sk(raw: dict[str, Any]) -> SkillDesire:
    d = raw.get("data") or {}
    b = (
        int(d.get("monsters_min", 0)), int(d.get("monsters_max", 99)),
        int(d.get("monsters_size_min", 0)), int(d.get("monsters_size_max", 99)),
        int(d.get("guarded_monsters_min", 0)), int(d.get("guarded_monsters_max", 99)),
        int(d.get("marked_heroes_min", 0)), int(d.get("marked_heroes_max", 99)),
        int(d.get("virtued_heroes_max", 99)), int(d.get("non_stunned_heroes_min", 0)),
        int(d.get("non_marked_heroes_min", 0)), int(d.get("heroes_min", 0)),
        int(d.get("non_deaths_door_heroes_min", 0)),
        int(d.get("control_count_min", 0)), int(d.get("control_count_max", 99)),
    )
    fo = bool(d.get("first_initiative_only", False))
    tm = int(d.get("performing_turn_min", 0))
    cr = d.get("is_valid_when_corpse_enabled")
    has_b = b != _DEF_BOUNDS
    return SkillDesire(
        str(raw.get("type", "")), float(d.get("base_chance", 1.0)), str(d.get("combat_skill_id", "")),
        str(d.get("ally_base_class_id", "")), str(d.get("effect_key_status", "")),
        float(d.get("hp_ratio_threshold", 1.0)),
        (int(d.get("performing_turn", 0)), tm, float(d.get("per_round_chance", 0.0)), fo),
        fo or tm > 0 or (cr is not None) or has_b, has_b, b,
        (bool(d.get("can_target_deaths_door", True)), bool(d.get("can_target_last_hero", True)), cr),
    )


def _compile_tg(raw: dict[str, Any]) -> TargetDesire:
    d = raw.get("data") or {}
    flags = (
        bool(d.get("can_target_deaths_door", True)), bool(d.get("can_target_last_hero", True)),
        bool(d.get("can_target_stunned", True)), bool(d.get("can_target_afflicted", True)),
        bool(d.get("can_target_virtued", True)), bool(d.get("can_target_not_overstressed", True)),
    )
    modes = (
        bool(d.get("is_enemy_target_desire", True)), bool(d.get("is_friendly_target_desire", False)),
        bool(d.get("is_exclusive_desire", False)), bool(d.get("is_greater_comparison", True)),
    )
    return TargetDesire(
        str(raw.get("type", "")), float(d.get("base_chance", 1.0)),
        str(d.get("specific_combat_skill_id", "")), modes, str(d.get("ally_base_class_id", "")),
        _RES_IDX.get(str(d.get("resistance_type_id", "")).lower(), -1),
        flags, (d.get("is_guarded"), d.get("is_guarding")),
    )


def _detect_fast_tg(tgs: tuple[TargetDesire, ...]) -> tuple[int, str, float, float]:
    if not tgs:
        return (1, "", 0.0, 1.0)
    if any(d.modes[2] or not d.modes[0] or not all(d.flags) or d.guard_req != (None, None) for d in tgs):
        return (0, "", 0.0, 0.0)
    rands = [d for d in tgs if d.dtype == "random_target" and not d.skill_id and d.base_chance > 0.0]
    others = [d for d in tgs if d not in rands]
    bw = sum(d.base_chance for d in rands)
    if not others and bw > 0.0:
        return (1, "", 0.0, bw)
    if len(others) == 1 and bw > 0.0:
        o = others[0]
        if o.dtype == "marked_target" and o.base_chance >= 0.0:
            return (2, o.skill_id, o.base_chance, bw)
        if o.dtype == "stress_target" and o.modes[3] and o.base_chance > 0.0:
            return (3, o.skill_id, o.base_chance, bw)
    return (0, "", 0.0, 0.0)


def compile_monster_brain(brain: MonsterBrainDef) -> CompiledBrain:
    """Compile one MonsterBrainDef with lossless static skill weights and target fast-paths."""
    sk_d = tuple(_compile_sk(r) for r in brain.skill_selection_desires if isinstance(r, dict))
    tg_d = tuple(_compile_tg(r) for r in brain.target_selection_desires if isinstance(r, dict))
    cds = {str(k): int(v) for k, v in brain.skill_cooldowns.items() if int(v) > 0}
    s_w: dict[str, float] = {}
    s_all, dyn = 0.0, []
    for d in sk_d:
        if not d.has_gate and d.turn_cfg[2] == 0.0 and d.hp_thresh >= 1.0:
            if d.dtype in ("random_skill", "preferred_skill"):
                s_all += d.base_chance
                continue
            if d.dtype == "specific_skill" and d.skill_id:
                s_w[d.skill_id] = s_w.get(d.skill_id, 0.0) + d.base_chance
                continue
        dyn.append(d)
    needs_acted = any(d.dtype == "next_initiative_target" for d in tg_d)
    return CompiledBrain(brain.id, cds, sk_d, tg_d, s_w, s_all, tuple(dyn), _detect_fast_tg(tg_d), needs_acted)


def get_compiled_brains(gamedata: GameData) -> dict[str, CompiledBrain]:
    """Return a shallow copy of the instance-cached compiled monster_brains catalog."""
    key = ("monster_brains", len(gamedata.monster_brains))
    cached = gamedata.cached(
        key, lambda: {bid: compile_monster_brain(b) for bid, b in gamedata.monster_brains.items()}
    )
    return dict(cached)


def tick_cooldowns(cooldowns: dict[str, int]) -> None:
    for sid in list(cooldowns):
        rem = cooldowns[sid] - 1
        if rem <= 0:
            del cooldowns[sid]
        else:
            cooldowns[sid] = rem


def record_skill_cooldown(cooldowns: dict[str, int], brain: CompiledBrain, skill_id: str) -> None:
    cd = brain.cooldowns.get(skill_id, 0)
    if cd > 0:
        cooldowns[skill_id] = cd


def _collect_gate_stats(ctx: AIContext) -> tuple[int, int, int, int, int, int, int, int, int]:
    mc = ms = gc = hc = mk = ns = vc = nd = cc = 0
    for m in ctx.monsters:
        if m.alive:
            mc, ms, gc = mc + 1, ms + m.size, gc + (1 if m.guarded_by is not None else 0)
    for h in ctx.heroes:
        if h.alive:
            hc, mk, ns = hc + 1, mk + int(h.marked), ns + int(not h.stunned)
            vc, nd, cc = vc + int(h.virtued), nd + int(h.hp > 0.0), cc + int(h.controlled)
    return (mc, ms, gc, hc, mk, ns, vc, nd, cc)


def _gate_ok(d: SkillDesire, ctx: AIContext, stats: tuple[int, int, int, int, int, int, int, int, int]) -> bool:
    tcfg, ccfg = d.turn_cfg, d.cap_cfg
    if (tcfg[3] and not ctx.is_first_initiative) or (tcfg[1] > 0 and ctx.round_num < tcfg[1]):
        return False
    if ccfg[2] is not None and bool(ccfg[2]) != ctx.corpses_enabled:
        return False
    b = d.bounds
    mc, ms, gc, hc, mk, ns, vc, nd, cc = stats
    return (
        b[0] <= mc <= b[1] and b[2] <= ms <= b[3] and b[4] <= gc <= b[5]
        and b[6] <= mk <= b[7] and vc <= b[8] and ns >= b[9]
        and (hc - mk) >= b[10] and hc >= b[11] and nd >= b[12] and b[13] <= cc <= b[14]
    )


def _sk_match(d: SkillDesire, sk: Any, ctx: AIContext) -> bool:
    dt = d.dtype
    if dt in ("random_skill", "preferred_skill"):
        return True
    if d.skill_id and sk.id != d.skill_id:
        return False
    if dt == "specific_skill":
        actor = ctx.monsters[ctx.actor_idx]
        return d.hp_thresh >= 1.0 or (actor.hp <= actor.max_hp * d.hp_thresh)
    if dt == "performing_turn_skill":
        return ctx.round_num == d.turn_cfg[0]
    if dt == "stun_skill":
        return bool(sk.is_stun or d.skill_id == sk.id)
    if dt == "ally_alive_skill":
        return any(m.alive and m.base_class == d.ally_class for m in ctx.monsters)
    if dt == "ally_dead_skill":
        return not any(m.alive and m.base_class == d.ally_class for m in ctx.monsters)
    if dt == "heal_skill":
        return bool((sk.is_heal or d.skill_id) and any(m.alive and m.hp <= m.max_hp * d.hp_thresh for m in ctx.monsters))
    if dt == "effect_key_status_skill":
        has_k = (not d.key_status) or (d.key_status in sk.key_statuses) or bool(d.skill_id)
        return has_k and any(h.alive and (d.key_status != "tagged" or h.marked) for h in ctx.heroes)
    if dt == "fill_ally_captor_empty_skill":
        ah = [h for h in ctx.heroes if h.alive]
        has_cap = any(m.alive and m.is_empty_captor for m in ctx.monsters)
        return bool(sk.is_capture and has_cap and (d.cap_cfg[1] or len(ah) > 1) and any(d.cap_cfg[0] or h.hp > 0.0 for h in ah))
    return False


def choose_monster_skill(brain: CompiledBrain, valid: list[Any], ctx: AIContext, rng: Any) -> Any | None:
    """Evaluate all 10 skill_selection_desires and sample one valid skill."""
    n = len(valid)
    if n <= 1:
        return valid[0] if n == 1 else None
    rf, s_all, s_w = rng.random, brain.static_sk_all, brain.static_sk_w
    ws = [s_all + s_w.get(sk.id, 0.0) for sk in valid]
    g_stats: tuple[int, int, int, int, int, int, int, int, int] | None = None
    for d in brain.dyn_sk_desires:
        if d.has_gate:
            tcfg, ccfg = d.turn_cfg, d.cap_cfg
            if (tcfg[3] and not ctx.is_first_initiative) or (tcfg[1] > 0 and ctx.round_num < tcfg[1]):
                continue
            if ccfg[2] is not None and bool(ccfg[2]) != ctx.corpses_enabled:
                continue
            if d.has_bounds_gate:
                if g_stats is None:
                    g_stats = _collect_gate_stats(ctx)
                if not _gate_ok(d, ctx, g_stats):
                    continue
        bon = d.base_chance + d.turn_cfg[2] * (ctx.round_num - 1)
        for i, sk in enumerate(valid):
            if _sk_match(d, sk, ctx):
                ws[i] += bon
    tot = sum(w for w in ws if w > 0.0)
    if tot <= 0.0:
        return valid[int(rf() * n)]
    pick, acc = rf() * tot, 0.0
    for sk, w in zip(valid, ws):
        if w > 0.0:
            acc += w
            if pick <= acc:
                return sk
    return valid[-1]


def _tg_match(d: TargetDesire, i: int, actors: list[Any], ac: int, is_fr: bool, ctx: AIContext) -> bool:
    a = actors[i]
    if not is_fr:
        f = d.flags
        if (
            (not f[1] and ac <= 1) or (not f[0] and a.hp <= 0.0) or (not f[2] and a.stunned)
            or (not f[3] and a.afflicted) or (not f[4] and a.virtued)
            or (not f[5] and not a.afflicted and not a.virtued)
        ):
            return False
    if (d.guard_req[0] is not None and (a.guarded_by is not None) != d.guard_req[0]) or (
        d.guard_req[1] is not None and (a.guarding is not None) != d.guard_req[1]
    ):
        return False
    dt = d.dtype
    if dt == "random_target":
        return True
    if dt == "marked_target":
        return bool(a.marked)
    if dt == "stunned_target":
        return bool(a.stunned)
    if dt == "ally_class_target":
        return is_fr and a.base_class == d.ally_class
    if dt == "rank_target":
        return a.rank in ctx.marked_ranks
    if dt == "next_initiative_target":
        return (not is_fr) and (i not in ctx.acted_hero_indices)
    if dt == "health_target":
        return (not d.ally_class) or (is_fr and a.base_class == d.ally_class)
    return (not is_fr) and dt in ("fill_ally_captor_empty_target", "stress_target", "resistance_target")


def _rank_sub(d: TargetDesire, cands: list[int], actors: list[Any]) -> list[int]:
    dt = d.dtype
    if dt == "health_target":
        vs = [(i, actors[i].hp / max(1.0, actors[i].max_hp)) for i in cands]
    elif dt == "stress_target":
        vs = [(i, float(actors[i].stress)) for i in cands]
    elif dt == "resistance_target":
        vs = [(i, float(actors[i].tpl.res[d.res_idx]) if d.res_idx >= 0 and hasattr(actors[i], "tpl") else 0.30) for i in cands]
    elif dt == "next_initiative_target":
        vs = [(i, float(actors[i].spd)) for i in cands]
    else:
        return cands
    best = max(v for _, v in vs) if d.modes[3] else min(v for _, v in vs)
    return [i for i, v in vs if abs(v - best) <= 1e-6]


def _redir(idx: int, actors: list[Any], ign: bool) -> int:
    if not ign and (g := actors[idx].guarded_by) is not None and 0 <= g < len(actors) and actors[g].alive:
        return g
    return idx


def choose_monster_targets(brain: CompiledBrain, sk: Any, cands: list[int], ctx: AIContext, rng: Any) -> list[int]:
    """Evaluate all 10 target_selection_desires (exclusive & additive) and redirect guards."""
    if sk.is_self:
        return [ctx.actor_idx]
    if not cands:
        return []
    is_fr, rf = bool(sk.is_friendly), rng.random
    actors = ctx.monsters if is_fr else ctx.heroes
    cands = [i for i in cands if 0 <= i < len(actors)]
    if not cands:
        return []
    if sk.is_aoe:
        return list(cands) if is_fr else list(dict.fromkeys(_redir(i, actors, sk.ignore_guard) for i in cands))
    if len(cands) == 1:
        return cands if is_fr else [_redir(cands[0], actors, sk.ignore_guard)]
    fm, fsk, ew, bw = brain.fast_tg
    if not is_fr and fm > 0:
        if fm == 1 or (fsk and fsk != sk.id):
            return [_redir(cands[int(rf() * len(cands))], actors, sk.ignore_guard)]
        top_s = max(actors[k].stress for k in cands) if fm == 3 else 0.0
        ws = [bw + (ew if (actors[i].marked if fm == 2 else abs(actors[i].stress - top_s) <= 1e-6) else 0.0) for i in cands]
        pick, acc = rf() * sum(ws), 0.0
        for i, w in zip(cands, ws):
            acc += w
            if pick <= acc:
                return [_redir(i, actors, sk.ignore_guard)]
        return [_redir(cands[-1], actors, sk.ignore_guard)]
    ac, excl, add_w = sum(1 for a in actors if a.alive), {}, {i: 0.0 for i in cands}
    for d in brain.target_desires:
        if (d.skill_id and d.skill_id != sk.id) or (is_fr and not d.modes[1]) or ((not is_fr) and not d.modes[0]):
            continue
        if (matched := [i for i in cands if _tg_match(d, i, actors, ac, is_fr, ctx)]):
            for i in _rank_sub(d, matched, actors):
                if d.modes[2]:
                    excl[i] = excl.get(i, 0.0) + max(0.0, d.base_chance)
                else:
                    add_w[i] += d.base_chance
    pool = excl if excl else add_w
    ids, tot = list(pool), sum(w for w in pool.values() if w > 0.0)
    picked = ids[int(rf() * len(ids))]
    if tot > 0.0:
        r, acc = rf() * tot, 0.0
        for i in ids:
            if pool[i] > 0.0:
                acc += pool[i]
                if r <= acc:
                    picked = i
                    break
    return [picked] if is_fr else [_redir(picked, actors, sk.ignore_guard)]


def step_toward_launch_rank(current_rank: int, skills: tuple[Any, ...]) -> int:
    valid = {r for sk in skills for r in sk.launch_ranks}
    if not valid or current_rank in valid:
        return current_rank
    nearest = min(valid, key=lambda r: (abs(r - current_rank), r))
    return current_rank + (1 if nearest > current_rank else -1)
