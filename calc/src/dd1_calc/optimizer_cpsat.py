"""OR-Tools CP-SAT Top-K solver for joint position, 4-skill, synergy, and unique 2-trinket plans."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from ortools.sat.python import cp_model

from dd1_calc.boss_rules import BossProfile, detect_boss_profile
from dd1_calc.combat_threats import DungeonThreatProfile, resolve_dungeon_threat
from dd1_calc.cpsat_scoring import (
    SCORE_SCALE, CandidateHero as CandidateHero, add_hero_skill_constraints,
    add_hero_skill_objective, add_role_coverage_objectives,
    hero_position_base_score, is_locked_skill, prepare_candidates,
)
from dd1_calc.cpsat_synergy import SynergyHandles, add_party_synergies
from dd1_calc.cpsat_trinkets import (
    HeroTrinketPlan, add_hero_trinket_model, collect_trinket_pool,
    detect_expandable_roster_delta, find_position_sensitive_trinkets,
    parse_party_constraints, precompute_hero_trinket_plan,
)
from dd1_calc.gamedata import GameData
from dd1_calc.models import (
    BuildingSnapshot, HeroSnapshot, QuestSnapshot, RiskMode, SaveSnapshot,
    ScenarioConstraints, Wallet, torch_level_for,
)
from dd1_calc.provisions import estimate_quest_provision_reserve
from dd1_calc.roster_rules import (
    active_roster_count, guild_unlock_cost as guild_unlock_cost,
    is_dismissible_hero, roster_capacity as roster_capacity,
)
from dd1_calc.skill_profiles import SkillCapability


def class_party_cap(hero_class: str, enabled_dlcs: Sequence[str] = ()) -> int | None:
    """Wave 3 extension hook for per-class party limits (e.g. Flagellant=1); Wave 2 returns None."""
    _ = (hero_class, enabled_dlcs)
    return None


@dataclass(frozen=True)
class PartySelection:
    """One feasible 4-hero party candidate produced by the CP-SAT Top-K solver."""

    assignments: tuple[tuple[int, CandidateHero, tuple[SkillCapability, ...], tuple[str, ...]], ...]
    slot_tag: str = "primary"
    objective_score: float = 0.0
    unlock_cost_total: int = 0
    has_dance_synergy: bool = False
    has_mark_synergy: bool = False
    has_guard_riposte_synergy: bool = False
    has_antiquarian: bool = False
    afflicted_count: int = 0
    max_stress: float = 0.0


@dataclass
class _SolverContext:
    model: cp_model.CpModel
    candidates: list[CandidateHero]
    trinket_ids: list[str]
    trinket_pool: dict[str, int]
    trinket_plans: list[HeroTrinketPlan]
    guild_unlocked: bool
    unlock_unit_cost: int
    skill_budget: int
    boss: BossProfile | None
    base_free_slots: int
    eff_free_slots: int
    roster_cap_delta: int
    dismissible_cand_idxs: set[int]
    non_cand_dismissible: int
    x: dict[tuple[int, int], cp_model.IntVar]
    y: list[cp_model.IntVar]
    s: dict[tuple[int, str], cp_model.IntVar]
    u: dict[tuple[int, str], cp_model.IntVar]
    t: dict[tuple[int, str], cp_model.IntVar]
    t_pos: dict[tuple[int, int, str], cp_model.IntVar]
    synergy: SynergyHandles | None = None


def _add_global_constraints(ctx: _SolverContext, enabled_dlcs: tuple[str, ...]) -> None:
    n = len(ctx.candidates)
    ctx.model.Add(sum(ctx.y) == 4)
    for p in range(1, 5):
        ctx.model.Add(sum(ctx.x[(i, p)] for i in range(n)) == 1)
    if ctx.t:
        ctx.model.Add(sum(ctx.t.values()) <= 8)
    for tid in ctx.trinket_ids:
        if t_tid := [ctx.t[(i, tid)] for i in range(n) if (i, tid) in ctx.t]:
            ctx.model.Add(sum(t_tid) <= ctx.trinket_pool[tid])
    locked_vars = [ctx.s[(i, sid)] for i, c in enumerate(ctx.candidates) for sid in sorted(c.skills) if (i, sid) in ctx.s and is_locked_skill(c, sid)]
    max_unlocks = (ctx.skill_budget // ctx.unlock_unit_cost) if ctx.unlock_unit_cost > 0 else len(locked_vars)
    if locked_vars and max_unlocks < min(len(locked_vars), 12):
        ctx.model.Add(sum(locked_vars) <= max_unlocks)
    if coach_vars := [ctx.y[i] for i, c in enumerate(ctx.candidates) if c.is_from_coach]:
        ctx.model.Add(sum(coach_vars) <= ctx.eff_free_slots + ctx.non_cand_dismissible + sum(1 - ctx.y[i] for i in ctx.dismissible_cand_idxs))
    if ctx.boss and ctx.boss.require_dd_trinkets and "dd_trinket" in ctx.trinket_pool:
        dd_vars = [ctx.t[(i, "dd_trinket")] for i in range(n) if (i, "dd_trinket") in ctx.t]
        if (avail_dd := min(3, ctx.trinket_pool["dd_trinket"], 4, len(dd_vars))) > 0:
            ctx.model.Add(sum(dd_vars) == avail_dd)
    by_cls: dict[str, list[cp_model.IntVar]] = {}
    for i, c in enumerate(ctx.candidates):
        by_cls.setdefault(c.hero.hero_class, []).append(ctx.y[i])
    for cls, vars_cls in by_cls.items():
        if (cap := class_party_cap(cls, enabled_dlcs)) is not None:
            ctx.model.Add(sum(vars_cls) <= cap)


def _compile_model(
    candidates: list[CandidateHero], quest: QuestSnapshot, threat: DungeonThreatProfile,
    snapshot: SaveSnapshot, gamedata: GameData, risk_mode: RiskMode, torch_level: float,
    pinned: set[int], banned: set[int], keep_heroes: set[int],
    banned_unlocks: dict[int, set[str]], roster_cap_delta: int,
    *, force_zero_unlock: bool = False, extra_stress_penalty: bool = False,
    trinket_plans: list[HeroTrinketPlan] | None = None,
) -> tuple[_SolverContext | None, list[str]]:
    base_cap, living = roster_capacity(snapshot, gamedata), active_roster_count(snapshot)
    base_free, eff_free = max(0, base_cap - living), max(0, base_cap + max(0, roster_cap_delta) - living)
    dismissible_guids = {h.guid for h in snapshot.roster if is_dismissible_hero(h, snapshot, gamedata, keep_heroes=keep_heroes)}
    cand_roster_guids = {c.hero.guid for c in candidates if not c.is_from_coach}
    dismissible_cand_idxs = {i for i, c in enumerate(candidates) if (not c.is_from_coach) and (c.hero.guid in dismissible_guids) and (i not in pinned)}
    non_cand_dismissible = len(dismissible_guids - cand_roster_guids)
    roster_cands = sum(1 for i, c in enumerate(candidates) if (not c.is_from_coach) and (i not in banned))
    coach_cands = sum(1 for i, c in enumerate(candidates) if c.is_from_coach and (i not in banned))
    max_extra = min(coach_cands, eff_free + non_cand_dismissible)
    if roster_cands + max_extra < 4:
        return None, [
            f"副本 #{quest.index}（{quest.id}）可用英雄不足 4 人"
            f"（名册可出战 {roster_cands} 人 + 空位/可解雇腾位招募 {max_extra} 人 = {roster_cands + max_extra}/4），"
            "已禁止 1-3 人残队非法站位出征或按 4 人买补给；建议先腾空位从马车招新人、安排高压英雄减压休整，或改选其他可准入副本。"
        ]
    guild_unlocked = (not force_zero_unlock) and any(b.id == "guild" and b.unlocked for b in snapshot.buildings)
    unit_cost = guild_unlock_cost(snapshot, gamedata) if guild_unlocked else 0
    prov_reserve = estimate_quest_provision_reserve(quest, gamedata, snapshot.wallet.gold, [c.hero for c in candidates]) if guild_unlocked else 0
    skill_budget = max(0, int(snapshot.wallet.gold) - prov_reserve) if guild_unlocked else 0
    trinket_pool = collect_trinket_pool(snapshot)
    trinket_ids = sorted(trinket_pool.keys())
    pos_sens, boss = find_position_sensitive_trinkets(trinket_ids, gamedata), detect_boss_profile(quest)
    boss_key, force_dd = (boss.key if boss else ""), bool(boss and boss.require_dd_trinkets and "dd_trinket" in trinket_pool)
    plans = trinket_plans if trinket_plans is not None else [
        precompute_hero_trinket_plan(c.hero, c.skills, 4, trinket_ids, pos_sens, threat, gamedata, boss_key, torch_level=torch_level, difficulty=quest.difficulty, force_keep_dd=force_dd)
        for c in candidates
    ]
    ctx = _SolverContext(
        cp_model.CpModel(), candidates, trinket_ids, trinket_pool, plans, guild_unlocked, unit_cost, skill_budget,
        boss, base_free, eff_free, max(0, roster_cap_delta), dismissible_cand_idxs, non_cand_dismissible, {}, [], {}, {}, {}, {},
    )
    can_unlock = ctx.guild_unlocked and (ctx.skill_budget >= ctx.unlock_unit_cost)
    max_afford = (ctx.skill_budget // ctx.unlock_unit_cost) if (can_unlock and ctx.unlock_unit_cost > 0) else (12 if can_unlock else 0)
    obj: list[cp_model.LinearExpr] = []
    role_vars: dict[str, list[cp_model.LinearExpr]] = {"bk": [], "hl": [], "st": [], "gd": [], "amb": []}
    unlock_pen = 95 if risk_mode != "bold" else 60
    for i, cand in enumerate(ctx.candidates):
        yi = ctx.model.NewBoolVar(f"y_{i}")
        ctx.y.append(yi)
        if i in pinned:
            ctx.model.Add(yi == 1)
        elif i in banned:
            ctx.model.Add(yi == 0)
        pos_vars = [ctx.model.NewBoolVar(f"x_{i}_{p}") for p in range(1, 5)]
        for p, v in enumerate(pos_vars, start=1):
            ctx.x[(i, p)] = v
        ctx.model.Add(sum(pos_vars) == yi)
        ban_u = banned_unlocks.get(cand.hero.guid)
        add_hero_skill_constraints(ctx.model, i, cand, 4, yi, ctx.x, ctx.s, ctx.boss, gamedata, can_unlock, max_afford, ban_u)
        add_hero_trinket_model(ctx.model, i, plans[i], yi, ctx.x, ctx.t, ctx.t_pos, obj)
        for p in range(1, 5):
            base_s = hero_position_base_score(cand, p, quest, risk_mode, ctx.boss, can_unlock, ban_u)
            if extra_stress_penalty and (cand.hero.is_afflicted() or cand.hero.stress >= 80.0):
                base_s -= 1400
            obj.append(base_s * ctx.x[(i, p)])
        add_hero_skill_objective(ctx.model, i, cand, 4, yi, ctx.x, ctx.s, ctx.u, ctx.t, ctx.trinket_ids, threat, ctx.boss, gamedata, unlock_pen, obj, role_vars)
    _add_global_constraints(ctx, tuple(snapshot.enabled_dlcs))
    ctx.synergy = add_party_synergies(ctx.model, ctx.candidates, 4, ctx.x, ctx.y, ctx.s, ctx.u, ctx.boss, gamedata, can_unlock, obj)
    add_role_coverage_objectives(ctx.model, quest, ctx.boss, risk_mode, role_vars, obj)
    ctx.model.Maximize(cp_model.LinearExpr.Sum(obj))
    return ctx, []


def _extract_selection(ctx: _SolverContext, solver: cp_model.CpSolver, slot_tag: str) -> PartySelection:
    rows, unlock_total = [], 0
    for p in range(1, 5):
        for i, cand in enumerate(ctx.candidates):
            if solver.Value(ctx.x[(i, p)]) == 1:
                sks = tuple(cand.skills[sid] for sid in sorted(cand.skills.keys()) if (i, sid) in ctx.s and solver.Value(ctx.s[(i, sid)]) == 1)
                trks = tuple(tid for tid in ctx.trinket_ids if (i, tid) in ctx.t and solver.Value(ctx.t[(i, tid)]) == 1)
                unlock_total += sum(ctx.unlock_unit_cost for sk in sks if is_locked_skill(cand, sk.skill_id))
                rows.append((p, cand, sks, trks))
                break
    rows.sort(key=lambda r: r[0], reverse=True)
    syn = ctx.synergy
    return PartySelection(
        assignments=tuple(rows), slot_tag=slot_tag,
        objective_score=round(solver.ObjectiveValue() / float(SCORE_SCALE), 2),
        unlock_cost_total=unlock_total,
        has_dance_synergy=bool(syn and any(solver.Value(v) == 1 for v in syn.dance_vars)),
        has_mark_synergy=bool(syn and any(solver.Value(v) == 1 for v in syn.mark_vars)),
        has_guard_riposte_synergy=bool(syn and any(solver.Value(v) == 1 for v in syn.guard_riposte_vars)),
        has_antiquarian=any(r[1].hero.hero_class == "antiquarian" for r in rows),
        afflicted_count=sum(1 for r in rows if r[1].hero.is_afflicted()),
        max_stress=max((float(r[1].hero.stress) for r in rows), default=0.0),
    )


def _new_solver(seed: int, max_sec: float = 5.0, rel_gap: float = 0.0, max_det_time: float = 2.0) -> cp_model.CpSolver:
    solver = cp_model.CpSolver()
    solver.parameters.random_seed = int(seed & 0x7FFFFFFF)
    solver.parameters.num_search_workers = 1
    solver.parameters.linearization_level = 2
    solver.parameters.cut_level = 0
    solver.parameters.max_presolve_iterations = 1
    solver.parameters.relative_gap_limit = rel_gap
    solver.parameters.max_deterministic_time = max_det_time
    solver.parameters.max_time_in_seconds = max_sec
    return solver


def _selection_key(sel: PartySelection) -> tuple[tuple[tuple[int, int], ...], bool]:
    return (tuple((p, c.hero.guid) for p, c, _, _ in sel.assignments), sel.unlock_cost_total == 0)


def _solve_guaranteed_slots(
    base_results: list[PartySelection], base_ctx: _SolverContext, clean_model: cp_model.CpModel,
    quest: QuestSnapshot, threat: DungeonThreatProfile, snapshot: SaveSnapshot, gamedata: GameData,
    risk_mode: RiskMode, torch_level: float, pinned: set[int], banned: set[int],
    keep_heroes: set[int], banned_unlocks: dict[int, set[str]], seed: int,
) -> list[PartySelection]:
    cands = base_ctx.candidates
    guarantees: list[PartySelection] = []
    seen = {_selection_key(r) for r in base_results}

    def _record(ctx_use: _SolverContext, slv: cp_model.CpSolver, tag: str) -> bool:
        sel = _extract_selection(ctx_use, slv, tag)
        if (key := _selection_key(sel)) not in seen:
            seen.add(key)
            guarantees.append(sel)
        return True

    def _run_clone(tag: str, seed_off: int, mutator: Callable[[cp_model.CpModel], object]) -> bool:
        m = clean_model.Clone()
        mutator(m)
        slv = _new_solver(seed + seed_off, max_sec=3.0, rel_gap=0.01, max_det_time=1.0)
        return _record(base_ctx, slv, tag) if slv.Solve(m) in (cp_model.OPTIMAL, cp_model.FEASIBLE) else False

    coach_idxs = [i for i, c in enumerate(cands) if c.is_from_coach]
    needs_slot_fb = any(
        sum(1 for _, c, _, _ in r.assignments if c.is_from_coach) > base_ctx.base_free_slots
        for r in base_results
    )
    if coach_idxs and needs_slot_fb and not any(all(not c.is_from_coach for _, c, _, _ in r.assignments) for r in base_results):
        roster_ok = sum(1 for i, c in enumerate(cands) if (not c.is_from_coach) and (i not in banned)) >= 4
        if roster_ok and not any(i in pinned for i in coach_idxs):
            _run_clone("roster_only", 5, lambda m: [m.Add(base_ctx.y[i] == 0) for i in coach_idxs])
        elif base_ctx.roster_cap_delta > 0:
            _run_clone("no_expand", 7, lambda m: m.Add(sum(base_ctx.y[i] for i in coach_idxs) <= base_ctx.base_free_slots + base_ctx.non_cand_dismissible + sum(1 - base_ctx.y[i] for i in base_ctx.dismissible_cand_idxs)))

    safe_pool = sum(1 for i, c in enumerate(cands) if i not in banned and (i in pinned or ((not c.hero.is_afflicted()) and c.hero.stress < 80.0))) >= 4
    if not any(r.unlock_cost_total == 0 and ((not safe_pool) or (r.afflicted_count == 0 and r.max_stress < 80.0)) for r in base_results):
        hi_idxs = [i for i, c in enumerate(cands) if i not in pinned and (c.hero.is_afflicted() or c.hero.stress >= 80.0)]
        lock_vars = [base_ctx.s[(i, sid)] for i, c in enumerate(cands) for sid in sorted(c.skills) if (i, sid) in base_ctx.s and is_locked_skill(c, sid)]
        if not _run_clone("zero_unlock_safe", 11, lambda m: ([m.Add(base_ctx.y[i] == 0) for i in hi_idxs], [m.Add(v == 0) for v in lock_vars])):
            s_ctx, _ = _compile_model(cands, quest, threat, snapshot, gamedata, risk_mode, torch_level, pinned, banned, keep_heroes, banned_unlocks, base_ctx.roster_cap_delta, force_zero_unlock=True, extra_stress_penalty=True, trinket_plans=base_ctx.trinket_plans)
            if s_ctx is not None:
                slv = _new_solver(seed + 13, max_sec=3.0, rel_gap=0.01, max_det_time=1.0)
                if slv.Solve(s_ctx.model) in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                    _record(s_ctx, slv, "zero_unlock_safe")

    if (not any(r.has_dance_synergy for r in base_results)) and base_ctx.synergy and base_ctx.synergy.dance_vars:
        _run_clone("dance", 23, lambda m: m.Add(sum(base_ctx.synergy.dance_vars) >= 1))
    antiq_idxs = [i for i, c in enumerate(cands) if i not in banned and c.hero.hero_class == "antiquarian"]
    if (not any(r.has_antiquarian for r in base_results)) and base_ctx.boss is None and antiq_idxs:
        _run_clone("antiquarian", 37, lambda m: m.Add(sum(base_ctx.y[i] for i in antiq_idxs) >= 1))
    return guarantees


def _solve_topk_internal(
    heroes: Sequence[CandidateHero | HeroSnapshot], quest: QuestSnapshot, gamedata: GameData,
    snapshot: SaveSnapshot | None, threat: DungeonThreatProfile | None, risk_mode: RiskMode,
    seed: int, k: int, constraints: ScenarioConstraints | None, torch_level: float | None,
    *, roster_cap_delta: int | None = None,
) -> tuple[list[PartySelection], list[str]]:
    eff_torch = float(torch_level) if torch_level is not None else torch_level_for(constraints.torch_strategy if constraints else None)
    eff_threat = threat or resolve_dungeon_threat(gamedata, quest.dungeon, quest.difficulty)
    cands = prepare_candidates(list(heroes), quest, eff_threat, gamedata, torch_level=eff_torch, recompute_quirks=(eff_torch != 85.0))
    eff_snap = snapshot or SaveSnapshot(
        wallet=Wallet(gold=20000),
        buildings=[BuildingSnapshot(id="stage_coach", unlocked=True, upgrades={"rostersize": 5}), BuildingSnapshot(id="guild", unlocked=True)],
        roster=[c.hero for c in cands if not c.is_from_coach],
        stage_coach_recruits=[c.hero for c in cands if c.is_from_coach], quests=[quest],
    )
    pinned, banned, keep_heroes, banned_unlocks, ban_actions, c_warns = parse_party_constraints(cands, constraints)
    if c_warns:
        return [], c_warns
    cap_delta = max(0, int(roster_cap_delta)) if roster_cap_delta is not None else detect_expandable_roster_delta(eff_snap, gamedata, ban_actions)
    ctx, early_warns = _compile_model(cands, quest, eff_threat, eff_snap, gamedata, risk_mode, eff_torch, pinned, banned, keep_heroes, banned_unlocks, cap_delta)
    if ctx is None:
        return [], early_warns

    target_k = max(1, int(k))
    clean_model = ctx.model.Clone() if target_k > 1 else None
    solver = _new_solver(seed, max_sec=5.0, max_det_time=2.5 if target_k <= 1 else 2.0)
    use_member_cut = (len(pinned) < 4) and ((len(cands) - len(banned)) > 4)
    secondary_gap = 0.0 if len(cands) <= 12 else 0.01
    results: list[PartySelection] = []
    for round_idx in range(target_k):
        solver.parameters.relative_gap_limit = 0.0 if round_idx == 0 else secondary_gap
        if solver.Solve(ctx.model) not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            break
        results.append(_extract_selection(ctx, solver, "primary"))
        if len(results) >= target_k:
            break
        chosen = [i for i in range(len(cands)) if solver.Value(ctx.y[i]) == 1]
        if use_member_cut:
            ctx.model.Add(sum(ctx.y[i] for i in chosen) <= 3)
        else:
            xp = [(i, p) for i in chosen for p in range(1, 5) if solver.Value(ctx.x[(i, p)]) == 1]
            ctx.model.Add(sum(ctx.x[pair] for pair in xp) <= 2)
    if not results:
        return [], [f"副本 #{quest.index}（{quest.id}）在当前站位、技能解锁预算与名册容量约束下无法组成合法 4 人队伍，建议先调整人手或技能后再挑战。"]
    if target_k > 1 and clean_model is not None:
        guarantees = _solve_guaranteed_slots(results, ctx, clean_model, quest, eff_threat, eff_snap, gamedata, risk_mode, eff_torch, pinned, banned, keep_heroes, banned_unlocks, seed)
        if guarantees:
            return [results[0], *guarantees, *results[1:]][:max(target_k, 1 + len(guarantees))], []
    return results, []


def solve_topk_parties_for_quest(
    heroes: Sequence[CandidateHero | HeroSnapshot], quest: QuestSnapshot, gamedata: GameData, *,
    snapshot: SaveSnapshot | None = None, threat: DungeonThreatProfile | None = None,
    risk_mode: RiskMode = "balanced", seed: int = 0, k: int = 5,
    constraints: ScenarioConstraints | None = None, torch_level: float | None = None,
    roster_cap_delta: int | None = None,
) -> list[PartySelection]:
    """Generate up to K structurally distinct parties via No-Good Cuts plus guaranteed slots."""
    return _solve_topk_internal(heroes, quest, gamedata, snapshot, threat, risk_mode, seed, k, constraints, torch_level, roster_cap_delta=roster_cap_delta)[0]


def solve_party_for_quest(
    heroes: Sequence[CandidateHero | HeroSnapshot], quest: QuestSnapshot, gamedata: GameData, *,
    snapshot: SaveSnapshot | None = None, threat: DungeonThreatProfile | None = None,
    risk_mode: RiskMode = "balanced", seed: int = 0,
    constraints: ScenarioConstraints | None = None, torch_level: float | None = None,
    roster_cap_delta: int | None = None,
) -> PartySelection | None:
    """Backward-compatible single-party facade returning Top-1 PartySelection."""
    res = solve_topk_parties_for_quest(heroes, quest, gamedata, snapshot=snapshot, threat=threat, risk_mode=risk_mode, seed=seed, k=1, constraints=constraints, torch_level=torch_level, roster_cap_delta=roster_cap_delta)
    return res[0] if res else None


def solve_party_cpsat(
    candidates: list[CandidateHero], quest: QuestSnapshot, threat: DungeonThreatProfile,
    snapshot: SaveSnapshot, gamedata: GameData, risk_mode: RiskMode, seed: int,
    constraints: ScenarioConstraints | None = None, torch_level: float | None = None,
) -> tuple[list[tuple[int, CandidateHero, list[SkillCapability], list[str]]], list[str]]:
    """Legacy Top-1 tuple facade preserving 100% compatibility with optimizer.py and existing tests."""
    res, warns = _solve_topk_internal(candidates, quest, gamedata, snapshot, threat, risk_mode, seed, 1, constraints, torch_level)
    return ([(p, c, list(sks), list(trks)) for p, c, sks, trks in res[0].assignments], []) if res else ([], warns)
