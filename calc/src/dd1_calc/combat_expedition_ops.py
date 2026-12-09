"""Expedition config, precompiled camping, hallway stress checks, and Pareto screening."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from dd1_calc.boss_rules import detect_boss_profile
from dd1_calc.combat_battle import BattleRules, build_battle_rules
from dd1_calc.combat_threats import CompiledHero
from dd1_calc.gamedata import NGP_MODE_ALIASES, GameData
from dd1_calc.models import HeroSnapshot, QuestSnapshot, RiskMode, RoutePhysicsMetrics
from dd1_calc.quest_geometry import geometry_for_length

TORCH_LEVEL_MAP: dict[str, float] = {"radiant": 85.0, "dim": 35.0, "torchless": 0.0}
LAMBDA_BY_RISK: dict[str, float] = {"steady": 1.35, "balanced": 1.00, "bold": 0.70}
STRATEGY_LABELS_ZH: dict[str, str] = {
    "steady_progress": "稳健推进",
    "cash_or_recovery": "印钞休整",
    "high_reward_push": "高回报搏杀",
    "cautious_transition": "高危过渡",
    "high_risk_recovery": "高压止损",
}

_REQ_MAP = {"afflicted": 1, "has_deaths_door_recovery_buffs": 2, "religious": 4, "not_religious": 8}
_EF_STRESS, _EF_HEAL, _EF_SCOUT = 1, 2, 3
_SEL_MAP = {"self": 0, "party_other": 1, "party": 2}


@dataclass(frozen=True, slots=True)
class ExpeditionSimResult:
    physics_metrics: RoutePhysicsMetrics
    t1_suppression_pct: float
    affliction_risk_pct: float
    deaths_door_risk_pct: float
    expected_deaths: float
    retreat_prob: float
    expected_end_stress_by_guid: dict[int, float]
    expected_aff_prob_by_guid: dict[int, float]
    expected_death_prob_by_guid: dict[int, float]
    expected_disease_prob_by_guid: dict[int, float]
    unquantified_notes: list[str]
    risk_level: str


@dataclass(frozen=True, slots=True)
class ParetoCandidateInput:
    route_id: str
    quest_index: int
    quest_id: str
    dungeon: str
    length: int
    difficulty: int
    is_boss: bool
    boss_checks_passed: bool
    sim: ExpeditionSimResult
    reward_value: float = 0.0
    heirloom_value: float = 0.0
    recovery_value: float = 0.0
    hero_guids: tuple[int, ...] = ()
    game_mode: str = "base"
    week: int = 1
    payload: Any = None
    has_afflicted: bool = False


@dataclass(frozen=True, slots=True)
class ParetoSelectedCandidate:
    candidate: ParetoCandidateInput
    strategy_role: str
    strategy_label_zh: str
    is_high_risk_boss_fail: bool = False
    utility_score: float = 0.0


@dataclass(frozen=True, slots=True)
class _CompiledCampSkill:
    id: str
    cost: int
    prevents_ambush: bool
    anti_req_mask: int
    effects: tuple[tuple[int, int, float, int], ...]


@dataclass(frozen=True, slots=True)
class _ExpCfg:
    q_seed: int
    geom_cfg: tuple[int, int, int, int]
    hw_cfg: tuple[float, float, float, float, float]
    explore_cfg: tuple[float, float, float, float, float, float, float, float]
    camp_after: frozenset[int]
    camp_sks: tuple[tuple[int, _CompiledCampSkill], ...]
    max_hp: tuple[float, ...]
    meals: tuple[float, float, float, float, int]
    rules: BattleRules
    amb_rules: BattleRules


def derive_risk_level_from_metrics(metrics: RoutePhysicsMetrics) -> str:
    if metrics.deaths_door_risk_pct >= 5.0 or metrics.affliction_risk_pct >= 25.0:
        return "high"
    return "medium" if metrics.affliction_risk_pct >= 10.0 else "low"


def is_high_risk_candidate(
    risk_level: str, aff_pct: float, dd_pct: float, has_afflicted: bool = False
) -> bool:
    """Strict R5-03 gate: high-risk routes may never wear steady_progress or cash_or_recovery."""
    return risk_level == "high" or aff_pct >= 35.0 or dd_pct >= 8.0 or has_afflicted


def _derive_seed(base_seed: int, tag: str) -> int:
    return int.from_bytes(hashlib.sha256(f"{base_seed}:{tag}".encode("utf-8")).digest()[:8], "little") & 0x7FFFFFFF


def detect_unquantified_notes(heroes: list[CompiledHero], quest: QuestSnapshot) -> list[str]:
    notes: list[str] = []
    has_fin = any(s.id == "heroic_end" or (s.mode_cfg[3] == 1 and s.combat[1] >= 0.5) for h in heroes for s in h.skills)
    has_xf = any(s.mode_cfg[1] for h in heroes for s in h.skills)
    movers = [h for h in heroes if any((s.move_cfg[0] > 0 or s.move_cfg[1] > 0) and not s.flags[0] for s in h.skills)]
    if has_fin and has_xf:
        notes.append("小丑终曲叠层与憎恶变形控压依赖临场节奏，仿真按稳健打法估算，手操上限更高")
    elif has_fin:
        notes.append("队内含终曲类多回合叠层爆发技，仿真按稳健节奏估算，手操抓时机爆发上限更高")
    elif has_xf:
        notes.append("队内含变形控压职业，仿真仅在低压高血战变形，临场节奏把控空间更大")
    if len(movers) >= 2 and any(s.move_cfg[0] >= 2 or s.move_cfg[1] >= 2 for h in movers for s in h.skills):
        notes.append("队内含 3 步以上复合换位舞步，仿真按首轮核心连招估算，实战顺位微调收益更高")
    if (boss := detect_boss_profile(quest)) and boss.key in ("prophet", "hag", "pounder", "siren", "swine", "crew", "dd2", "dd3", "dd4", "vvulf"):
        notes.append(f"【{boss.name_zh}】含特殊临场机制，请结合 Boss 检查项与战中节奏把控转火时机")
    return notes


def _req_mask(reqs: list[str]) -> int:
    m = 0
    for r in reqs:
        m |= _REQ_MAP.get(r, 0)
    return m


def _req_ok_mask(mask: int, is_rel: bool, aff: Any, dd_rec: Any) -> bool:
    if mask == 0:
        return True
    return not (((mask & 1) and not aff) or ((mask & 2) and not dd_rec) or ((mask & 4) and not is_rel) or ((mask & 8) and is_rel))


def _compile_camp_skill(cd: Any) -> _CompiledCampSkill:
    anti_m, effs = 0, []
    for e in cd.effects:
        rm = _req_mask(e.requirements)
        if e.effect_type == "reduce_ambush_chance":
            anti_m |= rm
            continue
        kind = (
            _EF_STRESS if e.effect_type == "stress_heal_amount"
            else (_EF_HEAL if e.effect_type == "health_heal_max_health_percent"
                  else (_EF_SCOUT if (e.effect_type == "buff" and e.sub_type == "campingScoutingBuff") else 0))
        )
        if kind > 0:
            effs.append((kind, _SEL_MAP.get(e.selection, 3), float(e.amount), rm))
    return _CompiledCampSkill(cd.id, int(cd.cost), bool(cd.prevents_ambush), anti_m, tuple(effs))


def _apply_one_camp_skill(
    i: int, cs: _CompiledCampSkill, al_idx: list[int], hp: list[float], max_hp: tuple[float, ...],
    st: list[float], aff: list[Any], dd_rec: list[Any], compiled: list[CompiledHero],
) -> tuple[bool, float]:
    applied, sc_b = False, 0.0
    for kind, sel, amt, rmask in cs.effects:
        if sel == 0:
            cands: tuple[int, ...] = (i,)
        elif sel == 1:
            cands = tuple(j for j in al_idx if j != i)
        elif sel == 2:
            cands = tuple(al_idx)
        else:
            best_j, best_v = -1, -1.0
            for j in al_idx:
                v = st[j] if kind == _EF_STRESS else (1.0 - hp[j] / max_hp[j])
                if v > best_v:
                    best_v, best_j = v, j
            cands = (best_j,) if best_j >= 0 else ()
        val = [j for j in cands if _req_ok_mask(rmask, compiled[j].is_religious, aff[j], dd_rec[j])]
        if not val:
            continue
        if kind == _EF_STRESS and any(st[j] >= 8.0 for j in val):
            for j in val:
                mul = 1.0 + compiled[j].explore[5]
                dec = amt * (0.2 if mul < 0.2 else mul)
                st[j] = 0.0 if st[j] < dec else (st[j] - dec)
            applied = True
        elif kind == _EF_HEAL and any(hp[j] < 0.90 * max_hp[j] for j in val):
            hd_i = compiled[i].explore[3]
            for j in val:
                mul = 1.0 + hd_i + compiled[j].explore[4]
                nh = hp[j] + max_hp[j] * amt * (0.2 if mul < 0.2 else mul)
                hp[j] = max_hp[j] if nh > max_hp[j] else nh
            applied = True
        elif kind == _EF_SCOUT:
            sc_b, applied = sc_b + amt, True
    return applied, sc_b


def _apply_camp_crn(
    hp: list[float], max_hp: tuple[float, ...], st: list[float], alive: list[Any],
    aff: list[Any], dd_rec: list[Any], compiled: list[CompiledHero], cfg: _ExpCfg,
) -> tuple[float, bool]:
    fh, fs, uh, us, pts = cfg.meals
    al_idx = [i for i in range(len(hp)) if alive[i]]
    if not al_idx:
        return 0.0, False
    mh, ms = (fh, fs) if any(hp[i] < 0.85 * max_hp[i] or st[i] >= 15.0 for i in al_idx) else (uh, us)
    for i in al_idx:
        nh, ns = hp[i] + max_hp[i] * mh, st[i] + ms
        hp[i], st[i] = (max_hp[i] if nh > max_hp[i] else nh), (0.0 if ns < 0.0 else ns)
    anti_amb, sc_b, used_anti = False, 0.0, -1
    for idx_k, (i, cs) in enumerate(cfg.camp_sks):
        if alive[i] and cs.prevents_ambush and cs.cost <= pts and _req_ok_mask(cs.anti_req_mask, compiled[i].is_religious, aff[i], dd_rec[i]):
            pts, anti_amb, used_anti = pts - cs.cost, True, idx_k
            sc_b += _apply_one_camp_skill(i, cs, al_idx, hp, max_hp, st, aff, dd_rec, compiled)[1]
            break
    for idx_k, (i, cs) in enumerate(cfg.camp_sks):
        if idx_k == used_anti or not alive[i] or cs.cost > pts or cs.prevents_ambush:
            continue
        applied, add_sc = _apply_one_camp_skill(i, cs, al_idx, hp, max_hp, st, aff, dd_rec, compiled)
        if applied:
            pts, sc_b = pts - cs.cost, sc_b + add_sc
    return sc_b, anti_amb


def check_hallway_stress_flat(
    j: int, h_hp: list[float], h_st: list[float], h_al: list[int], h_af: list[int],
    h_vt: list[int], h_ddr: list[int], ov_aff: tuple[float, ...], db_lim: tuple[float, ...],
    rules: BattleRules, u_aff: float, u_db: float,
) -> bool:
    """Resolve 100-stress affliction/virtue and 200-stress heart attack outside battle (R1-09)."""
    if not h_al[j]:
        return False
    _, _, virt_s, ha_s, ha_p, _ = rules.stress_cfg
    had_dd = False
    if h_st[j] >= 100.0 and not h_af[j] and not h_vt[j]:
        if u_aff >= (1.0 - ov_aff[j]):
            h_af[j] = 1
            for k in range(len(h_al)):
                if h_al[k]:
                    os_ = h_st[k] + 4.0
                    h_st[k] = ha_s if os_ > ha_s else os_
        else:
            h_vt[j], h_st[j] = 1, virt_s
    if h_st[j] >= ha_s:
        h_st[j], h_ddr[j], had_dd = ha_p, 1, True
        if h_hp[j] <= 0.0:
            if u_db >= db_lim[j]:
                h_al[j] = 0
        else:
            h_hp[j] = 0.0
    return had_dd


def _estimate_gross_loot(quest: QuestSnapshot, heroes: list[HeroSnapshot], gd: GameData, torch_str: str, retreat_p: float) -> int:
    geom, antiq = geometry_for_length(quest.length), sum(1 for h in heroes if h.hero_class == "antiquarian")
    has_k = any((gd.quirks.get(q.id) is not None and gd.quirks[q.id].keep_loot) for h in heroes for q in h.quirks)
    tl = TORCH_LEVEL_MAP.get(torch_str, 85.0)
    db_m = 1.0 + (0.50 if tl <= 50.0 else 0.0) + (0.35 if tl == 0.0 else 0.0)
    tg = 240.0 + 70.0 * max(0, quest.difficulty - 1)
    raw = (geom.battles * tg * 1.15 + geom.curios * tg * 1.10) * db_m + antiq * (geom.battles + geom.curios) * 625.0
    return int(round((1.0 - retreat_p) * quest.rewards.gold + min((1750 + 750 * antiq) * 7.0, raw * (0.85 if has_k else 1.0))))


def _prepare_exp_cfg(
    quest: QuestSnapshot, heroes: list[HeroSnapshot], compiled: list[CompiledHero],
    gd: GameData, game_mode: str, t_lvl: float, provision_cost: int, seed: int,
) -> _ExpCfg:
    geom = geometry_for_length(quest.length)
    rr, rp = gd.rules.raw_rules, (ov.rules_patch if (ov := gd.mode_override(game_mode)) else {})
    hw = rp.get("hallway_stress") or rr.get("hallway_stress") or {}
    t_tbl = rp.get("difficulty_trap_base") or rr.get("difficulty_trap_base") or [0.0]
    fw_l = gd.provisions.starting_by_length[min(quest.length, len(gd.provisions.starting_by_length) - 1)] if gd.provisions.starting_by_length else []
    n_camps = sum(int(x.amount) for x in fw_l if x.id == "firewood")
    camp_after = frozenset(max(1, int(round((k + 1) * geom.battles / (n_camps + 1)))) - 1 for k in range(n_camps))
    camp_sks = tuple(sorted(
        ((i, _compile_camp_skill(cd)) for i, h in enumerate(heroes)
         for sid in dict.fromkeys([*h.selected_camping_skills, *h.unlocked_camping_skills])
         if (cd := gd.camping_skills.get(sid)) is not None),
        key=lambda x: x[1].cost,
    ))
    meals_m = {m["type"]: m for m in rr.get("meals_table", []) if isinstance(m, dict)}
    mf, mu = meals_m.get("feast", {"healing": 0.25, "stress": -10}), meals_m.get("full", {"healing": 0.10, "stress": 0})
    rules, amb_rules = build_battle_rules(gd, game_mode, t_lvl), build_battle_rules(gd, game_mode, 0.0)
    sc_torch, ps_torch = rules.surprise_cfg[0], rules.surprise_cfg[2]
    p, q = float(hw.get("hallway_per_tile_stress_damage_chance_fwd", 0.30)), 1.0 - float(hw.get("hallway_per_tile_stress_damage_chance_fwd", 0.30))
    c0, c1 = q * q * q * q, q * q * q * q + 4.0 * p * q * q * q
    bp, nb = detect_boss_profile(quest), max(1, geom.battles)
    return _ExpCfg(
        _derive_seed(seed, f"{quest.dungeon}:{quest.difficulty}:{bp.key if bp else 'std'}"),
        (geom.battles, geom.corridors // nb, geom.corridors % nb, (2 + quest.length * 2) if provision_cost > 0 else 0),
        (c0, c1, c1 + 6.0 * p * p * q * q, 1.0 - p * p * p * p, float(hw.get("hallway_per_tile_stress_damage_fwd", 2.0)) * rules.torch_cfg[5]),
        (
            float(t_tbl[min(quest.difficulty, len(t_tbl) - 1)]), float(rr.get("trap_scout_disarm_bonus", 0.40)),
            max(c.res[7] for c in compiled), float(rr.get("scouting_chance_base", 0.25)) + sc_torch + sum(c.explore[0] for c in compiled),
            sum(c.explore[2] for c in compiled) + ps_torch, float(rp.get("combat_retreat_stress", rr.get("combat_retreat_stress", 20.0))),
            float(rr.get("ambush_camping_base_chance", 0.33)), float(rr.get("provision_hp_heal", 0.05)),
        ),
        camp_after, camp_sks, tuple(c.vitals[0] for c in compiled),
        (float(mf.get("healing", 0.25)), float(mf.get("stress", -10.0)), float(mu.get("healing", 0.10)), float(mu.get("stress", 0.0)), int(rr.get("camp_start_camping_points", 12))),
        rules, amb_rules,
    )


def select_pareto_candidates(
    candidates: list[ParetoCandidateInput], risk_mode: RiskMode = "balanced", max_keep: int = 12
) -> list[ParetoSelectedCandidate]:
    """Filter strictly dominated candidates and pick 6-12 Pareto solutions with strict risk-role gating."""
    if not candidates:
        return []
    lam = LAMBDA_BY_RISK.get(risk_mode, 1.00)
    passed = [c for c in candidates if (not c.is_boss) or c.boss_checks_passed]
    failed = [c for c in candidates if c.is_boss and not c.boss_checks_passed]
    clean_passed = [c for c in passed if not c.has_afflicted] or passed
    objs = [
        (
            c.sim.physics_metrics.t1_suppression_pct,
            -c.sim.physics_metrics.affliction_risk_pct,
            -c.sim.physics_metrics.deaths_door_risk_pct,
            c.sim.physics_metrics.expected_net_cashflow + c.reward_value + c.heirloom_value,
            c.sim.physics_metrics.expected_net_cashflow + c.recovery_value,
        )
        for c in clean_passed
    ]
    front = [
        clean_passed[i] for i, a in enumerate(objs)
        if not any(
            j != i and all(b[k] >= a[k] - 1e-6 for k in range(5)) and any(b[k] > a[k] + 1e-6 for k in range(5))
            for j, b in enumerate(objs)
        )
    ] or clean_passed

    def _u_steady(c: ParetoCandidateInput) -> float:
        m = c.sim.physics_metrics
        return (
            m.expected_net_cashflow + c.reward_value + c.heirloom_value
            - lam * (m.affliction_risk_pct * 32.0 + m.deaths_door_risk_pct * 110.0 + m.expected_deaths * 3500.0)
        )

    def _u_cash(c: ParetoCandidateInput) -> float:
        m = c.sim.physics_metrics
        is_ngp = c.game_mode.lower().strip() in NGP_MODE_ALIASES
        ngp_p = ((max(1, c.week) / 86.0) * 1800.0 if is_ngp else 0.0) + (
            99999.0 if is_ngp and m.deaths_door_risk_pct >= 12.0 else 0.0
        )
        return m.expected_net_cashflow + c.recovery_value - ngp_p - 0.85 * lam * (
            m.deaths_door_risk_pct * 95.0 + m.expected_deaths * 3200.0
        )

    def _u_push(c: ParetoCandidateInput) -> float:
        m = c.sim.physics_metrics
        boss_b = 1400.0 if c.is_boss else 0.0
        risk_p = 0.65 * lam * (m.deaths_door_risk_pct * 80.0 + m.expected_deaths * 2800.0)
        return c.reward_value * 1.45 + c.heirloom_value * 1.25 + boss_b + m.expected_net_cashflow * 0.6 - risk_p

    safe_front = [
        c for c in front
        if not is_high_risk_candidate(
            c.sim.risk_level, c.sim.physics_metrics.affliction_risk_pct, c.sim.physics_metrics.deaths_door_risk_pct, c.has_afflicted
        )
    ]
    if safe_front:
        r_lists = [
            ("steady_progress", sorted(safe_front, key=lambda c: (-_u_steady(c), c.route_id)), _u_steady),
            ("cash_or_recovery", sorted(safe_front, key=lambda c: (-_u_cash(c), c.route_id)), _u_cash),
            ("high_reward_push", sorted(front, key=lambda c: (-_u_push(c), c.route_id)), _u_push),
        ]
    else:
        has_short = any(not (c.is_boss or c.length >= 2) for c in front)
        r_lists = [
            ("cautious_transition", sorted(front, key=lambda c: (c.is_boss or c.length >= 2, -_u_steady(c), c.route_id)), _u_steady),
            ("high_reward_push", sorted(front, key=lambda c: (not (c.is_boss or c.length >= 2), -_u_push(c), c.route_id)), _u_push),
            ("high_risk_recovery", sorted(front, key=lambda c: (-_u_cash(c), c.route_id)), _u_cash),
        ]
        if not has_short:
            r_lists[0], r_lists[1] = r_lists[1], r_lists[0]
    out, seen, ptrs, lim = [], set(), [0, 0, 0], max(1, int(max_keep))
    while len(out) < lim and any(ptrs[r] < len(r_lists[r][1]) for r in range(3)):
        for r in range(3):
            role, lst, fn = r_lists[r]
            while ptrs[r] < len(lst) and lst[ptrs[r]].route_id in seen:
                ptrs[r] += 1
            if ptrs[r] < len(lst) and len(out) < lim:
                cand = lst[ptrs[r]]
                ptrs[r] += 1
                seen.add(cand.route_id)
                out.append(ParetoSelectedCandidate(cand, role, STRATEGY_LABELS_ZH[role], False, round(fn(cand), 2)))
    if not out and failed:
        ranked_fail = sorted(failed, key=lambda c: (-_u_push(c), c.route_id))[:lim]
        lbl = STRATEGY_LABELS_ZH["high_reward_push"]
        return [ParetoSelectedCandidate(c, "high_reward_push", lbl, True, round(_u_push(c), 2)) for c in ranked_fail]
    return out
