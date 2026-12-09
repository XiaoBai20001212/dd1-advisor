"""Direct battle-by-battle continuous CRN expedition engine with LHS macro channels."""

from __future__ import annotations

import random
from collections.abc import Callable
from typing import Any

from dd1_calc.boss_rules import detect_boss_profile
from dd1_calc.combat_battle import HeroState, MonsterState, run_single_battle
from dd1_calc.combat_encounters import EncounterPool, build_encounter_pool
from dd1_calc.combat_expedition_ops import (
    LAMBDA_BY_RISK as LAMBDA_BY_RISK,
    STRATEGY_LABELS_ZH as STRATEGY_LABELS_ZH,
    TORCH_LEVEL_MAP as TORCH_LEVEL_MAP,
    ExpeditionSimResult as ExpeditionSimResult,
    ParetoCandidateInput as ParetoCandidateInput,
    ParetoSelectedCandidate as ParetoSelectedCandidate,
    _apply_camp_crn as _apply_camp_crn,
    _derive_seed as _derive_seed,
    _estimate_gross_loot,
    _ExpCfg,
    _prepare_exp_cfg as _prepare_exp_cfg,
    check_hallway_stress_flat,
    derive_risk_level_from_metrics as derive_risk_level_from_metrics,
    detect_unquantified_notes as detect_unquantified_notes,
    is_high_risk_candidate as is_high_risk_candidate,
    select_pareto_candidates as select_pareto_candidates,
)
from dd1_calc.combat_rng import (
    CH_AFFLICT,
    CH_DEATHBLOW,
    CH_HALL_HERO,
    CH_TRAP_HERO,
    SliceShuffleRng,
    build_battle_draw_table,
    build_expedition_channels,
    hash_u32,
    hash_unit,
)
from dd1_calc.combat_threats import CompiledHero, compile_hero as compile_hero
from dd1_calc.gamedata import GameData
from dd1_calc.models import HeroSnapshot, QuestSnapshot, RoutePhysicsMetrics
from dd1_calc.monster_ai import AIContext


def _run_battle_sync(
    hs: list[HeroState], h_hp: list[float], h_st: list[float], h_al: list[int], h_af: list[int],
    h_vt: list[int], h_dis: list[int], h_ddr: list[int], h_au: list[float], h_du: list[float],
    grp: tuple[Any, ...], rules: Any, fb_rng: random.Random, p_s: bool, m_s: bool, is_swine: bool, has_mk: bool,
    mbuf: list[MonsterState], ctx: AIContext, ho: tuple[int, ...], r_draws: Any, s_rng: SliceShuffleRng,
) -> tuple[float, int]:
    for i, h in enumerate(hs):
        h.hp, h.min_hp, h.stress = h_hp[i], h_hp[i], h_st[i]
        h.alive, h.afflicted, h.virtued = bool(h_al[i]), bool(h_af[i]), bool(h_vt[i])
        h.diseased, h.dd_recovery, h.dd_hits = bool(h_dis[i]), bool(h_ddr[i]), 0
        h.aff_u, h.db_u = h_au[i], h_du[i]
    out = run_single_battle(
        hs, grp, rules, fb_rng, party_surprised=p_s, monsters_surprised=m_s, is_swine=is_swine,
        monster_buf=mbuf, ctx_buf=ctx, h_order=ho, round_draws=r_draws, has_mark_payoff=has_mk, slot_rng_buf=s_rng,
    )
    for i, h in enumerate(hs):
        h_hp[i], h_st[i] = h.hp, h.stress
        h_al[i], h_af[i], h_vt[i] = int(h.alive), int(h.afflicted), int(h.virtued)
        h_dis[i], h_ddr[i], h_au[i], h_du[i] = int(h.diseased), int(h.dd_recovery), h.aff_u, h.db_u
    return out.t1_suppression_ratio, out.dd_events


def _take_hero_u(buf: list[float], idx: int, seed: int, channel: int, tr: int, step: int) -> float:
    u = buf[idx]
    if u >= 0.0:
        buf[idx] = -1.0
        return u
    return _antithetic_u(seed, channel, tr, step)


def _antithetic_u(seed: int, channel: int, tr: int, step: int) -> float:
    u = hash_unit(seed, channel, tr >> 1, step)
    if tr & 1:
        comp = 1.0 - u
        return 0.999999999 if comp >= 1.0 else comp
    return u


def _run_expedition_trials(
    cfg: _ExpCfg, compiled: list[CompiledHero], pool: EncounterPool,
    is_swine: bool, t_lvl: float, trials: int,
) -> tuple[float, float, float, float, float, list[float], list[float], list[float], list[float]]:
    n_h, n_grps, mhp, ha_s = len(compiled), len(pool.groups), cfg.max_hp, cfg.rules.stress_cfg[3]
    battles, cor_base, cor_rem, bites0 = cfg.geom_cfg
    c0, c1, c2, c3, hw_d = cfg.hw_cfg
    tb, tsb, _, scout_p0, psurp_b, ret_s, amb_p, food_h = cfg.explore_cfg
    _, ms_torch, _, ms_base, ps_base, ms_known, ms_max, ps_max = cfg.rules.surprise_cfg
    hero_msurp = sum(c.explore[1] for c in compiled)
    psurp_lim = min(ps_max, max(0.0, ps_base + psurp_b))
    msurp_sc = min(ms_max, max(0.0, ms_known + ms_torch + hero_msurp))
    msurp_unsc = 0.0 if t_lvl <= 0.0 else min(ms_max, max(0.0, ms_base + ms_torch + hero_msurp))
    ov_m = tuple(c.overlevel[1] for c in compiled)
    ov_aff = tuple(min(0.99, max(0.05, cfg.rules.stress_cfg[1] + c.overlevel[2])) for c in compiled)
    db_lim = tuple(min(cfg.rules.stress_cfg[5], c.res[6]) for c in compiled)
    trap_res = tuple(c.res[7] for c in compiled)
    init_hp = [c.vitals[1] for c in compiled]
    init_st = [min(199.0, c.vitals[2] + c.overlevel[0]) for c in compiled]
    init_af = [1 if c.vitals[3] else 0 for c in compiled]

    q_seed, has_camp, camp_after = cfg.q_seed, bool(cfg.camp_after), cfg.camp_after
    n_pairs, tot_cor = (trials + 1) // 2, battles * cor_base + cor_rem
    n_slots = battles + (len(camp_after) if has_camp else 0)
    ev_draws, od_draws = build_battle_draw_table(q_seed, n_pairs, n_slots)
    (
        scout_ch, grp_pairs, ps_ch, ms_ch, amb_ch, amb_grp,
        hall_ch, tr_trig_ch, tr_roll_ch, hall_h, trap_h, aff_ch, db_ch,
    ) = build_expedition_channels(q_seed, battles, tot_cor, n_grps, trials, has_camp)

    ho = tuple(sorted(range(n_h), key=lambda k: compiled[k].guid))
    has_mk = any(c.has_mark_payoff for c in compiled)
    hs = [HeroState(c, c.position, init_hp[i], mhp[i], init_st[i], afflicted=bool(init_af[i])) for i, c in enumerate(compiled)]
    mbuf = [MonsterState(pool.groups[0][0], 1) for _ in range(4)]
    ctx = AIContext(1, True, 0, hs, mbuf)
    fb_rng = random.Random(q_seed)
    s_rng = SliceShuffleRng(fb_rng.random, fb_rng)
    t1_sum = aff_tr = dd_tr = ret_cnt = dth_tot = 0.0
    end_s, aff_h, dth_h, dis_h = [0.0] * n_h, [0.0] * n_h, [0.0] * n_h, [0.0] * n_h

    for tr in range(trials):
        pair_k = tr >> 1
        b_draws = od_draws[pair_k] if (tr & 1) else ev_draws[pair_k]
        hh_tr, th_tr = hall_h[pair_k], trap_h[pair_k]
        h_hp, h_st, h_al = init_hp.copy(), init_st.copy(), [1] * n_h
        h_af, h_vt, h_dis, h_ddr = init_af.copy(), [0] * n_h, [0] * n_h, [0] * n_h
        h_au = [aff_ch[i & 3][tr] for i in range(n_h)]
        h_du = [db_ch[i & 3][tr] for i in range(n_h)]
        c_sc, had_dd, ret, bt1, bran, bites, cor_idx, amb_slot = 0.0, False, False, 0.0, 0, bites0, 0, battles
        for bi in range(battles):
            al = [i for i in range(n_h) if h_al[i]]
            if not al:
                break
            al_len = len(al)
            sp_lim = scout_p0 + c_sc
            p_sc = 0.95 if sp_lim > 0.95 else (0.0 if sp_lim < 0.0 else sp_lim)
            u_sc = scout_ch[bi][tr]
            sc = u_sc < p_sc
            cor_cnt = cor_base + (1 if bi < cor_rem else 0)
            for _ in range(cor_cnt):
                u = hall_ch[cor_idx][tr]
                ticks = 0 if u < c0 else (1 if u < c1 else (2 if u < c2 else (3 if u < c3 else 4)))
                c_off = cor_idx * 4
                for tk in range(ticks):
                    if not al_len:
                        break
                    slot_i = hh_tr[c_off + tk] if al_len == 4 else (hash_u32(q_seed, CH_HALL_HERO, pair_k, c_off + tk) % al_len)
                    j = al[slot_i]
                    ns = h_st[j] + hw_d * ov_m[j]
                    h_st[j] = ha_s if ns > ha_s else ns
                    if h_st[j] >= 100.0:
                        if check_hallway_stress_flat(
                            j, h_hp, h_st, h_al, h_af, h_vt, h_ddr, ov_aff, db_lim, cfg.rules,
                            _take_hero_u(h_au, j, q_seed, CH_AFFLICT, tr, cor_idx * 16 + tk),
                            _take_hero_u(h_du, j, q_seed, CH_DEATHBLOW, tr, cor_idx * 16 + tk),
                        ):
                            had_dd = True
                        if not h_al[j]:
                            al = [idx_a for idx_a in al if h_al[idx_a]]
                            al_len = len(al)
                if al_len and (u_tr := tr_trig_ch[cor_idx][tr]) >= 0.75:
                    # Exact conditional U(0,1) given trap triggered (eliminates trig x roll intersection noise).
                    u_troll = (u_tr - 0.75) * 4.0
                    if sc:
                        best_i, best_r = al[0], trap_res[al[0]]
                        for idx_a in al[1:]:
                            if trap_res[idx_a] > best_r:
                                best_i, best_r = idx_a, trap_res[idx_a]
                        tp = best_r + tsb - tb
                        trap_p = 0.95 if tp > 0.95 else (0.05 if tp < 0.05 else tp)
                        if u_troll < trap_p:
                            h_st[best_i] = 0.0 if h_st[best_i] < 8.0 else (h_st[best_i] - 8.0)
                        else:
                            nh, ns = h_hp[best_i] - mhp[best_i] * 0.14, h_st[best_i] + 12.0 * ov_m[best_i]
                            h_hp[best_i], h_st[best_i] = (1.0 if nh < 1.0 else nh), (ha_s if ns > ha_s else ns)
                            if h_st[best_i] >= 100.0:
                                if check_hallway_stress_flat(
                                    best_i, h_hp, h_st, h_al, h_af, h_vt, h_ddr, ov_aff, db_lim, cfg.rules,
                                    _take_hero_u(h_au, best_i, q_seed, CH_AFFLICT, tr, cor_idx * 16 + 9),
                                    _take_hero_u(h_du, best_i, q_seed, CH_DEATHBLOW, tr, cor_idx * 16 + 9),
                                ):
                                    had_dd = True
                                if not h_al[best_i]:
                                    al = [idx_a for idx_a in al if h_al[idx_a]]
                                    al_len = len(al)
                    else:
                        t_slot = th_tr[cor_idx] if al_len == 4 else (hash_u32(q_seed, CH_TRAP_HERO, pair_k, cor_idx) % al_len)
                        vj = al[t_slot]
                        tp = trap_res[vj] - tb
                        trap_p = 0.95 if tp > 0.95 else (0.05 if tp < 0.05 else tp)
                        if u_troll >= trap_p:
                            nh, ns = h_hp[vj] - mhp[vj] * 0.14, h_st[vj] + 12.0 * ov_m[vj]
                            h_hp[vj], h_st[vj] = (1.0 if nh < 1.0 else nh), (ha_s if ns > ha_s else ns)
                            if h_st[vj] >= 100.0:
                                if check_hallway_stress_flat(
                                    vj, h_hp, h_st, h_al, h_af, h_vt, h_ddr, ov_aff, db_lim, cfg.rules,
                                    _take_hero_u(h_au, vj, q_seed, CH_AFFLICT, tr, cor_idx * 16 + 10),
                                    _take_hero_u(h_du, vj, q_seed, CH_DEATHBLOW, tr, cor_idx * 16 + 10),
                                ):
                                    had_dd = True
                                if not h_al[vj]:
                                    al = [idx_a for idx_a in al if h_al[idx_a]]
                                    al_len = len(al)
                cor_idx += 1
            if not al_len:
                break
            # Exact 1D conditional partition of (scout, party_surprised, monster_surprised) on scout_ch.
            if sc:
                p_s = False
                m_s = (u_sc / p_sc) < msurp_sc if p_sc > 0.0 else False
            else:
                u_nsc = (u_sc - p_sc) / (1.0 - p_sc) if p_sc < 1.0 else 0.0
                p_s = u_nsc >= (1.0 - psurp_lim)
                m_s = (not p_s) and (u_nsc < (1.0 - psurp_lim) * msurp_unsc)
            is_boss_b = bool(pool.boss_group and bi == battles - 1)
            grp = pool.boss_group if is_boss_b else pool.groups[grp_pairs[bi][pair_k]]
            t1_r, dd_ev = _run_battle_sync(
                hs, h_hp, h_st, h_al, h_af, h_vt, h_dis, h_ddr, h_au, h_du, grp, cfg.rules,
                fb_rng, p_s, m_s, is_swine, has_mk, mbuf, ctx, ho, b_draws[bi], s_rng,
            )
            bt1, bran = bt1 + t1_r, bran + 1
            if dd_ev > 0:
                had_dd = True
            al_n = aff_n = 0
            for i in range(n_h):
                if h_al[i]:
                    al_n += 1
                    aff_n += h_af[i]
            if al_n <= 2 or (al_n < n_h and aff_n >= 2):
                ret = True
                for i in range(n_h):
                    if h_al[i]:
                        ns = h_st[i] + ret_s
                        h_st[i] = ha_s if ns > ha_s else ns
                break
            if bites > 0:
                for i in range(n_h):
                    while bites > 0 and h_al[i] and h_hp[i] < 0.65 * mhp[i]:
                        nh = h_hp[i] + mhp[i] * food_h
                        h_hp[i] = mhp[i] if nh > mhp[i] else nh
                        bites -= 1
            if has_camp and bi in camp_after:
                cs, anti_a = _apply_camp_crn(h_hp, mhp, h_st, h_al, h_af, h_ddr, compiled, cfg)
                if cs > c_sc:
                    c_sc = cs
                if not anti_a and amb_ch and amb_ch[tr] >= (1.0 - amb_p):
                    ag_i = amb_grp[pair_k]
                    a_dr = b_draws[amb_slot if amb_slot < len(b_draws) else len(b_draws) - 1]
                    _, a_dd = _run_battle_sync(
                        hs, h_hp, h_st, h_al, h_af, h_vt, h_dis, h_ddr, h_au, h_du, pool.groups[ag_i], cfg.amb_rules,
                        fb_rng, True, False, is_swine, has_mk, mbuf, ctx, ho, a_dr, s_rng,
                    )
                    amb_slot += 1
                    if a_dd > 0:
                        had_dd = True
        t1_sum += bt1 / (bran if bran > 0 else 1)
        if ret:
            ret_cnt += 1.0
        tr_aff = tr_dead = False
        for i in range(n_h):
            end_s[i] += h_st[i]
            if h_af[i] or h_st[i] >= 100.0:
                aff_h[i] += 1.0
                tr_aff = True
            if not h_al[i]:
                dth_h[i] += 1.0
                dth_tot += 1.0
                tr_dead = True
            if h_dis[i]:
                dis_h[i] += 1.0
        if tr_aff:
            aff_tr += 1.0
        if had_dd or tr_dead:
            dd_tr += 1.0
    return t1_sum, aff_tr, dd_tr, ret_cnt, dth_tot, end_s, aff_h, dth_h, dis_h


def simulate_expedition_crn(
    quest: QuestSnapshot, heroes: list[HeroSnapshot], positions: list[int],
    equipped_skills: list[list[str]], trinkets_by_guid: dict[int, list[str]], gamedata: GameData,
    *, game_mode: str = "base", torch_strategy: str = "radiant", provision_cost: int = 0,
    seed: int = 0, n_trials: int = 80,
    repair_cost_fn: Callable[[dict[int, float], dict[int, float], dict[int, float]], int] | None = None,
    gross_loot_override: int | None = None,
    pool_override: EncounterPool | None = None,
    dungeon_dmg_bonus: float = 0.0,
) -> ExpeditionSimResult:
    """Run direct continuous battle-by-battle CRN expedition simulation backed by real 165-AI."""
    t_str = torch_strategy if torch_strategy in TORCH_LEVEL_MAP else "radiant"
    t_lvl = TORCH_LEVEL_MAP[t_str]
    pool = pool_override or build_encounter_pool(gamedata, quest.dungeon, quest.difficulty, game_mode, quest)
    is_swine = bool((bp := detect_boss_profile(quest)) and bp.key == "swine")
    compiled = [
        compile_hero(
            h, p, s, trinkets_by_guid.get(h.guid, []), quest, gamedata,
            game_mode=game_mode, torch_level=t_lvl, dungeon_dmg_bonus=dungeon_dmg_bonus,
        )
        for h, p, s in zip(heroes, positions, equipped_skills)
    ]
    notes = detect_unquantified_notes(compiled, quest)
    if not compiled or not pool.groups:
        pm = RoutePhysicsMetrics(torch_strategy=t_str, expected_provision_cost=provision_cost)
        return ExpeditionSimResult(pm, 0.0, 0.0, 0.0, 0.0, 0.0, {}, {}, {}, {}, notes, "low")

    trials = max(1, int(n_trials))
    cfg = _prepare_exp_cfg(quest, heroes, compiled, gamedata, game_mode, t_lvl, provision_cost, seed)
    t1_sum, aff_tr, dd_tr, ret_cnt, dth_tot, end_s, aff_h, dth_h, dis_h = _run_expedition_trials(
        cfg, compiled, pool, is_swine, t_lvl, trials
    )

    t1_p = round(min(100.0, max(0.0, t1_sum / trials * 100.0)), 1)
    aff_p = round(min(100.0, max(0.0, aff_tr / trials * 100.0)), 1)
    dd_p = round(min(100.0, max(0.0, dd_tr / trials * 100.0)), 1)
    s_g = {c.guid: round(end_s[i] / trials, 1) for i, c in enumerate(compiled)}
    a_g = {c.guid: round(aff_h[i] / trials, 4) for i, c in enumerate(compiled)}
    d_g = {c.guid: round(dth_h[i] / trials, 4) for i, c in enumerate(compiled)}
    i_g = {c.guid: round(dis_h[i] / trials, 4) for i, c in enumerate(compiled)}
    gross = gross_loot_override if gross_loot_override is not None else _estimate_gross_loot(quest, heroes, gamedata, t_str, ret_cnt / trials)
    if repair_cost_fn:
        rep = int(repair_cost_fn(s_g, a_g, i_g))
    else:
        rep = int(round(sum(
            gamedata.activity_cost_multiplier(h.resolve_level, game_mode)
            * (a_g[h.guid] * 1150.0 + max(0.0, s_g[h.guid] - 45.0) * 10.0 + i_g[h.guid] * 750.0)
            for h in heroes
        )))
    pm = RoutePhysicsMetrics(
        t1_suppression_pct=t1_p, affliction_risk_pct=aff_p, deaths_door_risk_pct=dd_p,
        expected_net_cashflow=int(gross - provision_cost - rep), torch_strategy=t_str,
        expected_gross_loot=int(gross), expected_provision_cost=int(provision_cost),
        expected_repair_cost=int(rep), expected_deaths=round(dth_tot / trials, 3),
    )
    return ExpeditionSimResult(
        pm, t1_p, aff_p, dd_p, pm.expected_deaths, round(ret_cnt / trials, 4),
        s_g, a_g, d_g, i_g, notes, derive_risk_level_from_metrics(pm),
    )
