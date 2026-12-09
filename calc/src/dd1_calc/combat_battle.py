"""Single-encounter DD1 physics engine, 4 tactical primitives, DD2 guard/talisman, and stall machine."""

from __future__ import annotations

from itertools import cycle
from typing import Any

from dd1_calc.combat_battle_ops import (
    _apply_stress as _apply_stress,
    _cast_heal as _cast_heal,
    _damage_hero as _damage_hero,
    _try_emergency,
    _try_tactical,
    build_m_pri,
    setup_battle,
    tick_hero_preturn,
    try_transform,
)
from dd1_calc.combat_encounters import (
    PROT_HARD_CAP as PROT_HARD_CAP,
    BattleOutcome as BattleOutcome,
    BattleRules as BattleRules,
    CompiledMonster,
    HeroState as HeroState,
    MonsterState as MonsterState,
    apply_dmg_and_prot as apply_dmg_and_prot,
    build_battle_rules as build_battle_rules,
    clear_unit_guards,
    compact_monsters,
    exact_hit_prob as exact_hit_prob,
    shift_hero_rank,
)
from dd1_calc.combat_hero import fallback_atk_pool
from dd1_calc.combat_monster_ops import run_monster_turn
from dd1_calc.combat_threats import CompiledHero as CompiledHero, CompiledHeroSkill as CompiledHeroSkill
from dd1_calc.monster_ai import AIContext, step_toward_launch_rank

MAX_BATTLE_ROUNDS = 6


def _select_hero_attack(
    h: HeroState, monsters: list[MonsterState], m_bits: int, m_pri: list[tuple[int, MonsterState]],
    rnd: int, is_swine: bool, has_mark_payoff: bool,
) -> tuple[CompiledHeroSkill | None, int, list[int] | None]:
    t = h.tpl
    has_fast = bool(t.atk_by_rank) and 1 <= h.rank <= 4
    pool = t.atk_by_rank[h.rank - 1] if has_fast else fallback_atk_pool(t, h.rank_mask, rnd, h.st_dmg)
    st_extra = has_fast and h.st_dmg > 0.0
    if st_extra:
        avg_d = (t.offense[0] + t.offense[1]) * 0.5
        bm_st = 1.0 + t.offense[4] + (t.r1_mod[5] if rnd == 1 else t.r2_mod[5]) + h.st_dmg
    best_sc, best_sk, best_ti, best_aoe = -1e9, None, -1, None
    is_r1, no_rip = rnd == 1, h.rip_rem <= 0
    for ent in pool:
        tm = ent[2]
        if not (m_bits & tm):
            continue
        sk, is_aoe, _, ign_st, e1, e2, t1, t2, dot_b, stun_b, is_rip, mk_tgt, simp, sk_dm, tag_b = ent
        if not simp and (
            (sk.mode_cfg[2] and h.mode not in sk.mode_cfg[2])
            or (sk.mode_cfg[3] > 0 and h.used.get(sk.id, 0) >= sk.mode_cfg[3])
        ):
            continue
        ed_base = (avg_d * bm_st * (1.0 + sk_dm) if sk_dm > -1.0 else 0.0) if st_extra else (e1 if is_r1 else e2)
        rip_b = 18.0 if (is_rip and not is_swine and no_rip) else 0.0
        if not is_aoe:
            has_tag = tag_b > 0.0
            if not has_tag and not is_swine:
                ti = -1
                for i, m in m_pri:
                    if (m.rank_mask & tm) and (ign_st or m.stealth_rem == 0):
                        ti = i
                        break
            else:
                ti, ppr, fi, fpr = -1, -99, -1, -99
                for i, m in m_pri:
                    if not (m.rank_mask & tm) or (not ign_st and m.stealth_rem > 0):
                        continue
                    pr = m.pri + (20 if (has_tag and m.marked) else 0)
                    if is_swine and m.base_class == "swine_piglet":
                        if pr > fpr:
                            fi, fpr = i, pr
                    elif pr > ppr:
                        ti, ppr = i, pr
                if ti < 0:
                    ti = fi
            if ti < 0:
                continue
            mt = monsters[ti]
            if has_tag and mt.marked and sk_dm > -1.0:
                edmg = avg_d * (bm_st + tag_b if bm_st + tag_b > 0.0 else 0.0) * (1.0 + sk_dm) if st_extra else (t1 if is_r1 else t2)
            else:
                edmg = ed_base
            sc = (
                rip_b + edmg + dot_b
                + (15.0 if (has_mark_payoff and mk_tgt and not mt.marked and mt.hp >= 12.0) else 0.0)
                + (20.0 if edmg >= mt.hp > 0.0 else 0.0)
                + (0.0 if mt.stunned else stun_b) + (6.0 if mt.is_stress else 0.0)
            )
            if sc > best_sc:
                best_sc, best_sk, best_ti, best_aoe = sc, sk, ti, None
        else:
            cs, kills, unstun, has_st = [], 0, 0, 0
            for i, m in m_pri:
                if m.rank_mask & tm:
                    cs.append(i)
                    if ed_base >= m.hp > 0.0:
                        kills += 1
                    if not m.stunned:
                        unstun += 1
                    if m.is_stress:
                        has_st = 1
            if cs:
                sc = rip_b + kills * 20.0 + ed_base * 1.45 + dot_b + unstun * stun_b + has_st * 6.0
                if sc > best_sc:
                    best_sc, best_sk, best_ti, best_aoe = sc, sk, -1, cs
    return best_sk, best_ti, best_aoe


def _apply_hero_hits(
    hi: int, sk: CompiledHeroSkill, single_ti: int, aoe_tgts: list[int] | None,
    heroes: list[HeroState], monsters: list[MonsterState], n_m: int, rules: BattleRules, rnd: int, rf: Any,
) -> int:
    h, t = heroes[hi], heroes[hi].tpl
    ch, cm, _, pcm, _, ma = rules.hit_cfg
    bon_h = (1.0 - ch) if ch < 1.0 else 0.0
    stc, bld, pod, dotc, ddur = sk.dot_cfg
    rmt = t.r1_mod if rnd == 1 else t.r2_mod
    dmin, dmax, bcr, accm, dmgm, crm = t.offense
    acc = sk.combat[0] + accm + rmt[1] + h.pbuf[1] + h.miss_streak * ma
    critb = sk.combat[2] + bcr + crm + rmt[2] + rules.torch_cfg[3] + h.st_crit
    span = dmax - dmin + 1
    if span < 1:
        span = 1
    ign_prot, ign_guard, _, marks_tgt, tag_dmg = sk.misc_flags
    crit_valid, sk_dm = sk.flags[3], sk.combat[1]
    sk_s, bf_base = 1.0 + sk_dm, 1.0 + dmgm + rmt[5] + h.st_dmg
    c3, c4, c5, c6, c7 = rules.crit_cfg[3], rules.crit_cfg[4], rules.crit_cfg[5], rules.crit_cfg[6], rules.crit_cfg[7]
    has_proc = bld > 0 or pod > 0 or stc > 0.0
    stm, blm, pom = t.proc_mods if has_proc else (0.0, 0.0, 0.0)
    tgts: Any = (single_ti,) if aoe_tgts is None else aoe_tgts
    hit_any, kills, hit_mask = False, 0, 0
    for mi in tgts:
        tmi = mi
        if not ign_guard and (g := monsters[mi].guarded_by) is not None and 0 <= g < n_m and monsters[g].alive:
            tmi = g
        if aoe_tgts is not None:
            bit = 1 << tmi
            if hit_mask & bit:
                continue
            hit_mask |= bit
        m = monsters[tmi]
        if not m.alive:
            continue
        mtpl = m.tpl
        raw_h = acc - mtpl.dodge
        if raw_h >= ch - 1e-12:
            hp_p = 1.0
        elif raw_h <= cm + 1e-12:
            hp_p = bon_h if bon_h > 0.0 else 0.05
        else:
            hp_p = raw_h + bon_h
            hp_p = 1.0 if hp_p > 1.0 else (0.05 if hp_p < 0.05 else hp_p)
        if rf() >= hp_p:
            continue
        hit_any = True
        ic = crit_valid and critb > 0.0 and rf() < critb
        roll = dmax * pcm if ic else float(dmax - int(rf() * span))
        bf_s = bf_base + (tag_dmg if m.marked else 0.0)
        if sk_s > 0.0 and bf_s > 0.0 and roll > 0.0:
            v = roll * sk_s * bf_s
            iv = int(v)
            raw_d = iv if (v - iv) <= 1e-12 else (iv + 1)
            if raw_d > 0:
                mp = mtpl.prot
                p = 0.0 if ign_prot else (PROT_HARD_CAP if mp > PROT_HARD_CAP else (mp if mp > 0.0 else 0.0))
                dmg = raw_d - int(raw_d * p + 1e-12)
                m.hp -= dmg if dmg > 1 else 1
        if has_proc:
            rm = c7 if ic else 0.0
            if bld > 0 and rf() < (dotc + blm - (mtpl.res[1] + rm)):
                m.dots[0], m.dots[1] = m.dots[0] + bld, (ddur if ddur > m.dots[1] else m.dots[1])
            if pod > 0 and rf() < (dotc + pom - (mtpl.res[2] + rm)):
                m.dots[2], m.dots[3] = m.dots[2] + pod, (ddur if ddur > m.dots[3] else m.dots[3])
            if stc > 0.0 and not m.stunned and rf() < (stc + stm - (mtpl.res[0] + m.stun_buf + rm)):
                m.stunned = True
        if marks_tgt:
            m.marked = True
        if ic:
            h.stress = 0.0 if h.stress < c3 else (h.stress - c3)
            for j, o in enumerate(heroes):
                if j != hi and o.alive and rf() < c5:
                    o.stress = 0.0 if o.stress < c4 else (o.stress - c4)
        if m.hp <= 0.0:
            m.alive, kills = False, kills + 1
            clear_unit_guards(tmi, monsters)
            h.stress = 0.0 if h.stress < c6 else (h.stress - c6)
    h.miss_streak = 0 if hit_any else (h.miss_streak + 1)
    if h.st_dmg > 0.0 and sk_dm > -1.0 + 1e-9:
        h.st_dmg = h.st_crit = 0.0
    if kills > 0:
        compact_monsters(monsters)
    return kills


def _hero_turn(
    hi: int, heroes: list[HeroState], monsters: list[MonsterState], n_m: int, m_bits: int,
    m_pri: list[tuple[int, MonsterState]], rules: BattleRules, rnd: int, in_stall: bool,
    is_swine: bool, has_mark_payoff: bool, has_rev: bool, need_emg: bool, rf: Any,
) -> tuple[bool, int, int]:
    h, dd = heroes[hi], 0
    if not h.alive:
        return False, 0, 0
    d = h.dots
    if h.rip_rem or h.guard_rem or d[1] or d[3] or d[5] or h.stunned or h.controlled or h.stun_buf or h.afflicted:
        can_act, dd = tick_hero_preturn(hi, heroes, rules, rnd, rf)
        if not can_act:
            return False, dd, 0
    tmask = h.tpl.tact_mask
    if (tmask & 4) and not in_stall:
        dd += try_transform(hi, heroes, m_pri, rules, rnd, rf)
    if need_emg and (tmask & 1):
        done, min_r, min_i, max_s, max_si = _try_emergency(hi, heroes, rules, rf)
        if done:
            return False, dd, 0
    else:
        min_r, min_i, max_s, max_si = 2.0, -1, -1.0, -1
    if (in_stall or (tmask & 10)) and _try_tactical(
        hi, heroes, monsters, rules, rnd, in_stall, rf, min_r, min_i, max_s, max_si, has_rev
    ):
        return False, dd, 0
    sk, single_ti, aoe_tgts = _select_hero_attack(h, monsters, m_bits, m_pri, rnd, is_swine, has_mark_payoff)
    if sk is None:
        nxt = step_toward_launch_rank(h.rank, h.tpl.skills)
        shift_hero_rank(h, 1 if nxt > h.rank else (-1 if nxt < h.rank else 0), heroes)
        return False, dd, 0
    if sk.mode_cfg[3] > 0:
        h.used[sk.id] = h.used.get(sk.id, 0) + 1
    if sk.tact_cfg[2]:
        h.rip_rem = sk.dur_cfg[0]
    kills = _apply_hero_hits(hi, sk, single_ti, aoe_tgts, heroes, monsters, n_m, rules, rnd, rf)
    if (mv := sk.move_cfg[1] - sk.move_cfg[0]) != 0:
        shift_hero_rank(h, mv, heroes)
    return (sk.is_stall_invalidating is not False), dd, kills


def run_single_battle(
    heroes: list[HeroState], group: tuple[CompiledMonster, ...], rules: BattleRules, rng: Any,
    *, party_surprised: bool = False, monsters_surprised: bool = False, is_swine: bool = False,
    max_rounds: int = MAX_BATTLE_ROUNDS, monster_buf: list[MonsterState] | None = None,
    ctx_buf: AIContext | None = None, h_order: tuple[int, ...] | None = None, round_draws: Any = None,
    has_mark_payoff: bool | None = None, slot_rng_buf: Any = None,
) -> BattleOutcome:
    """Run one complete DD1 encounter (max 6 rounds) with real 165-AI and T3-T4 stall recovery."""
    monsters, ctx, back_mask, back_cnt, slot_rng = setup_battle(
        heroes, group, monster_buf, ctx_buf, party_surprised, monsters_surprised, rng, round_draws, slot_rng_buf
    )
    p_min, e_sz, ex_sz, ex_r, st_r, _, st_dmg, inv_req = rules.stall_cfg
    init_b, n_m, rng_rf = rules.hit_cfg[2], len(monsters), rng.random
    ho = h_order if h_order is not None else tuple(sorted(range(len(heroes)), key=lambda k: heroes[k].tpl.guid))
    track_acted = any(m.tpl.brain.needs_acted_heroes for m in monsters)
    mk_pay = has_mark_payoff if has_mark_payoff is not None else any(h.tpl.has_mark_payoff for h in heroes if h.alive)
    stall_cnt = dd_tot = rounds = 0
    t1_ratio, stall_used, stall_stress = 1.0, False, False
    order: list[int] = []
    m_pri_buf: list[tuple[int, MonsterState]] = []
    m_cnt, m_bits, m_pri = build_m_pri(monsters, m_pri_buf)
    for rnd in range(1, max_rounds + 1):
        if round_draws is not None and rnd < len(round_draws):
            rf = cycle(round_draws[rnd]).__next__
            slot_rng.random = rf  # type: ignore[union-attr]
            r_rng: Any = slot_rng
        else:
            rf, r_rng = rng_rf, rng
        order.clear()
        h_cnt = h_bits = m_sz = m_single_sz = 0
        has_danger = has_rev = need_rec = has_dd_h = need_emg = False
        is_r1 = rnd == 1
        for i in ho:
            h = heroes[i]
            if h.alive:
                h_cnt += 1
                h_bits |= h.rank_mask
                ht = h.tpl
                h.spd = ht.defense[0] + (ht.r1_mod[0] if is_r1 else ht.r2_mod[0]) + int(h.pbuf[0])
                init_v = 0 if (is_r1 and party_surprised) else (h.spd + (init_b - 1 - int(rf() * init_b)) + 128)
                order.append((init_v << 10) | 512 | ((4 - h.rank) << 6) | i)
                hhp = h.hp
                if hhp <= 0.0:
                    has_dd_h = need_emg = need_rec = True
                elif hhp < 0.75 * h.max_hp:
                    need_emg = need_rec = True
                elif h.stress >= 30.0:
                    need_rec = True
                if not need_emg and (h.dots[0] >= 3 or h.dots[2] >= 3):
                    need_emg = True
        for j, m in enumerate(monsters):
            if m.alive:
                m_sz, m_single_sz = m_sz + m.size, m.size
                mt = m.tpl
                has_rev = has_rev or mt.has_darkest_eye
                if m.is_stress or (mt.max_avg_dmg > 8.0 and not m.stunned):
                    has_danger = True
                tpr = mt.turns_per_round
                if tpr == 1:
                    init_v = 0 if (is_r1 and monsters_surprised) else (m.spd + int(rf() * init_b) + 128)
                    order.append((init_v << 10) | ((4 - m.rank) << 6) | j)
                else:
                    for _ in range(tpr):
                        init_v = 0 if (is_r1 and monsters_surprised) else (m.spd + int(rf() * init_b) + 128)
                        order.append((init_v << 10) | ((4 - m.rank) << 6) | j)
        if m_cnt == 0 or h_cnt == 0:
            break
        rounds, s_th = rnd, st_r + (ex_r if (m_cnt == 1 and m_single_sz >= ex_sz) else 0)
        in_stall = (not is_r1) and h_cnt >= p_min and m_sz <= e_sz and stall_cnt < s_th - 1 and (not has_danger) and need_rec
        stall_used, inv_cnt, monster_acted_mask = stall_used or in_stall, 0, 0
        if track_acted and ctx.acted_hero_indices:
            ctx.acted_hero_indices.clear()
        order.sort(reverse=True)
        for code in order:
            idx = code & 0x3F
            if code & 512:
                if m_cnt <= 0:
                    break
                if track_acted:
                    ctx.acted_hero_indices.add(idx)
                prev_hrk = heroes[idx].rank
                inv, d_ev, kills = _hero_turn(
                    idx, heroes, monsters, n_m, m_bits, m_pri, rules, rnd, in_stall, is_swine, mk_pay, has_rev, need_emg, rf
                )
                inv_cnt, dd_tot = inv_cnt + int(inv), dd_tot + d_ev
                if kills > 0:
                    m_cnt, m_bits, m_pri = build_m_pri(monsters, m_pri_buf)
                if heroes[idx].rank != prev_hrk:
                    h_bits = 0
                    for h in heroes:
                        if h.alive:
                            h_bits |= h.rank_mask
            else:
                if h_cnt <= 0:
                    break
                bit = 1 << idx
                is_first = not (monster_acted_mask & bit)
                monster_acted_mask |= bit
                m_act = monsters[idx]
                prev_al, prev_rk = m_act.alive, m_act.rank
                d_ev = run_monster_turn(idx, is_first, ctx, rules, rnd, r_rng, rf, h_bits=h_bits)
                dd_tot += d_ev
                need_emg = True
                if (prev_al and not m_act.alive) or m_act.rank != prev_rk:
                    m_cnt, m_bits, m_pri = build_m_pri(monsters, m_pri_buf)
            if d_ev > 0 or has_dd_h:
                h_cnt = h_bits = 0
                has_dd_h = False
                for h in heroes:
                    if h.alive:
                        h_cnt += 1
                        h_bits |= h.rank_mask
                        has_dd_h = has_dd_h or (h.hp <= 0.0)
        if rnd == 1 and back_cnt > 0:
            not_acted = 0
            for j, m in enumerate(monsters):
                if (back_mask & (1 << j)) and not m.acted_r1:
                    not_acted += 1
            t1_ratio = not_acted / back_cnt
        if m_cnt == 0 or h_cnt == 0:
            break
        em_sz = 0
        for _, m in m_pri:
            em_sz += m.size
        if 0 < em_sz <= e_sz and h_cnt >= p_min:
            if inv_cnt >= inv_req:
                stall_cnt = 0
            else:
                stall_cnt += 1
                if stall_cnt >= s_th:
                    stall_stress = True
                    for i, h in enumerate(heroes):
                        if h.alive:
                            dd_tot += _apply_stress(i, st_dmg, heroes, rules, rnd, rf)
    zbh = 0
    for h in heroes:
        zbh += h.zero_bleed_heals
    return BattleOutcome(t1_ratio, rounds, stall_used, stall_stress, h_cnt, dd_tot, zbh)
