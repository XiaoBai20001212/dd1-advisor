"""Monster turn execution: pre-turn tick, 165-brain selection, skill hits, and guard/riposte."""

from __future__ import annotations

from typing import Any

from dd1_calc.combat_battle_ops import (
    HeroState,
    MonsterState,
    _apply_stress,
    _damage_hero,
    clear_unit_guards,
    compact_monsters,
    shift_monster_rank,
    shuffle_ranks,
)
from dd1_calc.combat_encounters import (
    BattleRules,
    CompiledMonster,
    CompiledMonsterSkill,
    apply_dmg_and_prot,
    exact_hit_prob,
)
from dd1_calc.monster_ai import (
    AIContext,
    choose_monster_skill,
    choose_monster_targets,
    record_skill_cooldown,
    step_toward_launch_rank,
    tick_cooldowns,
)


def tick_monster_preturn(mi: int, monsters: list[MonsterState], is_first: bool) -> bool:
    m = monsters[mi]
    if is_first:
        if m.cooldowns:
            tick_cooldowns(m.cooldowns)
        if m.stealth_rem > 0:
            m.stealth_rem -= 1
        if m.rip_rem > 0:
            m.rip_rem -= 1
        if m.guard_rem > 0:
            m.guard_rem -= 1
            if m.guard_rem == 0 and m.guarding is not None:
                clear_unit_guards(mi, monsters)
    md = m.dots
    if md[1] or md[3]:
        for k in (0, 2):
            if m.hp > 0.0 and md[k + 1] > 0:
                m.hp, md[k + 1] = m.hp - md[k], md[k + 1] - 1
                if md[k + 1] == 0:
                    md[k] = 0
        if m.hp <= 0.0:
            m.alive = False
            clear_unit_guards(mi, monsters)
            compact_monsters(monsters)
            return False
    if m.stunned:
        m.stunned, m.stun_buf = False, m.stun_buf + 0.50
        if m.guarding is not None:
            clear_unit_guards(mi, monsters)
        return False
    if m.stun_buf > 0.0:
        sb = m.stun_buf - 0.50
        m.stun_buf = sb if sb > 0.0 else 0.0
    return True


def _pick_static_skill(tpl: CompiledMonster, rm: int, h_bits: int, rf: Any) -> CompiledMonsterSkill | None:
    sk_tab = tpl.static_sk_cache.get((rm, h_bits))
    if sk_tab is None:
        brain = tpl.brain
        vsk = [s for s in tpl.skills if (rm & s.launch_mask) and (s.is_self or (h_bits & s.target_mask))]
        if not vsk:
            sk_tab = ()
        elif len(vsk) == 1:
            sk_tab = ((vsk[0], 1.0),)
        else:
            ws = [w if (w := brain.static_sk_all + brain.static_sk_w.get(s.id, 0.0)) > 0.0 else 0.0 for s in vsk]
            tot = sum(ws)
            if tot <= 0.0:
                ws, tot = [1.0] * len(vsk), float(len(vsk))
            acc, pairs = 0.0, []
            for s, w in zip(vsk, ws):
                acc += w / tot
                pairs.append((s, acc))
            sk_tab = tuple(pairs)
        tpl.static_sk_cache[(rm, h_bits)] = sk_tab
    if not sk_tab:
        return None
    if len(sk_tab) == 1:
        return sk_tab[0][0]
    r = rf()
    for cand_sk, cum in sk_tab:
        if r <= cum:
            return cand_sk
    return sk_tab[-1][0]


def _pick_single_hero_fast(
    brain: Any, sk: CompiledMonsterSkill, tm: int, heroes: list[HeroState], rf: Any
) -> int:
    c0 = c1 = c2 = c3 = -1
    cnt = 0
    for i, h in enumerate(heroes):
        if h.alive and (h.rank_mask & tm):
            if cnt == 0:
                c0 = i
            elif cnt == 1:
                c1 = i
            elif cnt == 2:
                c2 = i
            else:
                c3 = i
            cnt += 1
    if cnt == 0:
        return -1
    if cnt == 1:
        sel = c0
    else:
        fm, fsk, ew, bw = brain.fast_tg
        cands = (c0, c1) if cnt == 2 else ((c0, c1, c2) if cnt == 3 else (c0, c1, c2, c3))
        if fm == 1 or (fsk and fsk != sk.id):
            sel = cands[int(rf() * cnt)]
        elif fm == 2:
            mk_n = 0
            for i in cands:
                if heroes[i].marked:
                    mk_n += 1
            pick, acc, sel = rf() * (bw * cnt + ew * mk_n), 0.0, cands[-1]
            for i in cands:
                acc += bw + (ew if heroes[i].marked else 0.0)
                if pick <= acc:
                    sel = i
                    break
        else:
            top_s = -1.0
            for i in cands:
                if heroes[i].stress > top_s:
                    top_s = heroes[i].stress
            top_n = 0
            for i in cands:
                if abs(heroes[i].stress - top_s) <= 1e-6:
                    top_n += 1
            pick, acc, sel = rf() * (bw * cnt + ew * top_n), 0.0, cands[-1]
            for i in cands:
                acc += bw + (ew if abs(heroes[i].stress - top_s) <= 1e-6 else 0.0)
                if pick <= acc:
                    sel = i
                    break
    if not sk.ignore_guard and (g := heroes[sel].guarded_by) is not None and heroes[g].alive:
        return g
    return sel


def _resolve_monster_targets(
    mi: int, brain: Any, sk: CompiledMonsterSkill, ctx: AIContext, rng: Any, rf: Any
) -> tuple[int, list[int] | None]:
    if sk.is_self:
        return mi, None
    heroes = ctx.heroes
    if not sk.is_friendly and not sk.is_aoe and brain.fast_tg[0] > 0:
        return _pick_single_hero_fast(brain, sk, sk.target_mask, heroes, rf), None
    actors = ctx.monsters if sk.is_friendly else heroes
    tm = sk.target_mask
    vc = [i for i, a in enumerate(actors) if a.alive and (a.rank_mask & tm)]
    if not vc:
        return -1, None
    tg = choose_monster_targets(brain, sk, vc, ctx, rng)
    if not tg:
        return -1, None
    return (tg[0], None) if len(tg) == 1 else (-1, tg)


def _apply_one_monster_hit(
    mi: int, m: MonsterState, sk: CompiledMonsterSkill, hi: int, heroes: list[HeroState],
    monsters: list[MonsterState], rules: BattleRules, rnd: int, ctrl_eff: bool, rf: Any,
    m_atk: float, m_crit_thr: float, ch: float, cm: float, bon_h: float, mcm: float, span: int,
    t_dmg: float, t_def: float, has_eff: bool,
) -> int:
    h = heroes[hi]
    if not h.alive:
        return 0
    htpl = h.tpl
    rmh = htpl.r1_mod if rnd == 1 else htpl.r2_mod
    raw_h = m_atk - (htpl.defense[1] + rmh[3] + h.pbuf[2] + t_def + h.guard_dodge)
    if raw_h >= ch - 1e-12:
        hp_p = 1.0
    elif raw_h <= cm + 1e-12:
        hp_p = bon_h if bon_h > 0.0 else 0.05
    else:
        hp_p = raw_h + bon_h
        hp_p = 1.0 if hp_p > 1.0 else (0.05 if hp_p < 0.05 else hp_p)
    if rf() < (1.0 - hp_p):
        return 0
    dd = 0
    sk_mit = htpl.skill_mit.get(sk.id) if htpl.skill_mit else None
    dm_mit, st_mit = (sk_mit[0], sk_mit[1]) if sk_mit is not None else (0.0, 0.0)
    ic = sk.dmg_max > 0 and rf() >= m_crit_thr
    if sk.dmg_max > 0:
        roll = sk.dmg_max * mcm if ic else float(sk.dmg_min + int(rf() * span))
        bf_s = 1.0 + t_dmg + (sk.ctrl[4] if h.marked else 0.0)
        rv_s = 1.0 + htpl.defense[3] + dm_mit
        if bf_s > 0.0 and rv_s > 0.0 and roll > 0.0:
            v1 = roll * bf_s
            iv1 = int(v1)
            raw_d = iv1 if (v1 - iv1) <= 1e-12 else (iv1 + 1)
            if raw_d > 0:
                pr = htpl.defense[2] + h.guard_prot
                pr = 0.80 if pr > 0.80 else (0.0 if pr < 0.0 else pr)
                v2 = (raw_d - int(raw_d * pr + 1e-12)) * rv_s
                iv2 = int(v2)
                out_d = iv2 if (v2 - iv2) <= 1e-12 else (iv2 + 1)
                dd += _damage_hero(hi, out_d if out_d > 1 else 1, heroes, rules, rnd, rf)
    sd, sc, ds, dsd, dsc = sk.stress
    if sd > 0.0 and st_mit > -1.0 + 1e-6 and rf() >= (1.0 - sc):
        s_mul = 1.0 + st_mit
        dd += _apply_stress(hi, sd * (s_mul if s_mul > 0.0 else 0.0), heroes, rules, rnd, rf)
    if ic and st_mit > -1.0 + 1e-6:
        c0, c1, c2 = rules.crit_cfg[0], rules.crit_cfg[1], rules.crit_cfg[2]
        dd += _apply_stress(hi, c0, heroes, rules, rnd, rf)
        for j, o in enumerate(heroes):
            if j != hi and o.alive and rf() >= (1.0 - c2):
                dd += _apply_stress(j, c1, heroes, rules, rnd, rf)
    if has_eff:
        hd = h.dots
        bl, bc, po, pc, ddur = sk.dots
        stc, _, tc, dc, _ = sk.ctrl
        if ds > 0 and rf() >= (1.0 - dsc):
            hd[4], hd[5] = hd[4] + ds, (dsd if dsd > hd[5] else hd[5])
        if bl > 0 and rf() >= (1.0 - (bc - htpl.res[1])):
            hd[0], hd[1] = hd[0] + bl, (ddur if ddur > hd[1] else hd[1])
        if po > 0 and rf() >= (1.0 - (pc - htpl.res[2])):
            hd[2], hd[3] = hd[2] + po, (ddur if ddur > hd[3] else hd[3])
        if stc > 0.0 and not h.stunned and rf() >= (1.0 - (stc - (htpl.res[0] + h.stun_buf))):
            h.stunned = True
        if tc > 0.0 and rf() >= (1.0 - tc):
            h.marked = True
        if dc > 0.0 and rf() >= (1.0 - (dc - htpl.res[5])):
            h.diseased = True
        if ctrl_eff and rf() >= (1.0 - (0.70 - htpl.res[3])):
            h.controlled = True
    if h.rip_rem > 0 and h.alive and m.alive and rf() < exact_hit_prob(0.85 + htpl.offense[3], m.tpl.dodge, ch, cm):
        rspan = htpl.offense[1] - htpl.offense[0] + 1
        rroll = float(htpl.offense[1] - int(rf() * (rspan if rspan > 1 else 1)))
        m.hp -= apply_dmg_and_prot(rroll, -0.35, m.tpl.prot, htpl.offense[4])
        if m.hp <= 0.0:
            m.alive = False
            clear_unit_guards(mi, monsters)
            compact_monsters(monsters)
    return dd


def run_monster_turn(
    mi: int, is_first: bool, ctx: AIContext, rules: BattleRules, rnd: int, rng: Any, rf: Any,
    *, h_bits: int = -1,
) -> int:
    heroes, monsters = ctx.heroes, ctx.monsters
    m = monsters[mi]
    if not m.alive:
        return 0
    md = m.dots
    if m.cooldowns or m.stealth_rem or m.rip_rem or m.guard_rem or md[1] or md[3] or m.stunned or m.stun_buf:
        if not tick_monster_preturn(mi, monsters, is_first):
            return 0
    rm, cds, tpl = m.rank_mask, m.cooldowns, m.tpl
    brain = tpl.brain
    if h_bits < 0:
        h_bits = 0
        for h in heroes:
            if h.alive:
                h_bits |= h.rank_mask
    if not brain.dyn_sk_desires and not cds and not tpl.has_friendly_skill:
        sk = _pick_static_skill(tpl, rm, h_bits, rf)
    else:
        m_bits, valid = -1, []
        for c_sk in tpl.skills:
            if (rm & c_sk.launch_mask) and (not cds or c_sk.id not in cds):
                if c_sk.is_self:
                    valid.append(c_sk)
                elif c_sk.is_friendly:
                    if m_bits < 0:
                        m_bits = 0
                        for o in monsters:
                            if o.alive:
                                m_bits |= o.rank_mask
                    if m_bits & c_sk.target_mask:
                        valid.append(c_sk)
                elif h_bits & c_sk.target_mask:
                    valid.append(c_sk)
        if not valid:
            sk = None
        else:
            ctx.round_num, ctx.is_first_initiative, ctx.actor_idx = rnd, is_first, mi
            sk = valid[0] if len(valid) == 1 else choose_monster_skill(brain, valid, ctx, rng)
    if sk is None:
        tgt = step_toward_launch_rank(m.rank, tpl.skills)
        shift_monster_rank(m, 1 if tgt > m.rank else (-1 if tgt < m.rank else 0), monsters)
        return 0
    if rnd == 1:
        m.acted_r1 = True
    if brain.cooldowns:
        record_skill_cooldown(cds, brain, sk.id)
    s_ti, m_tgts = _resolve_monster_targets(mi, brain, sk, ctx, rng, rf)
    if m_tgts is None and s_ti < 0:
        return 0
    gf, shuf_p, cap_f, ctrl_f, r_tgt = sk.flags
    if r_tgt:
        for ti in ((s_ti,) if m_tgts is None else m_tgts):
            if 0 <= ti < len(heroes):
                ctx.marked_ranks.add(heroes[ti].rank)
    if sk.is_friendly or sk.is_self:
        for ti in ((s_ti,) if m_tgts is None else m_tgts):
            if sk.ctrl[1] > 0:
                nh = monsters[ti].hp + sk.ctrl[1]
                monsters[ti].hp = monsters[ti].max_hp if nh > monsters[ti].max_hp else nh
            if gf and ti != mi:
                clear_unit_guards(mi, monsters)
                clear_unit_guards(ti, monsters)
                monsters[ti].guarded_by, m.guarding, m.guard_rem = mi, ti, sk.guard_dur
        return 0
    ch, cm, _, _, mcm, _ = rules.hit_cfg
    bon_h = (1.0 - ch) if ch < 1.0 else 0.0
    t_atk, t_dmg, t_crit, _, t_def, _ = rules.torch_cfg
    span = sk.dmg_max - sk.dmg_min + 1
    if span < 1:
        span = 1
    m_atk, m_crit_thr = sk.atk + t_atk, 1.0 - (sk.crit + t_crit)
    ctrl_eff = cap_f or ctrl_f
    has_eff = sk.stress[2] > 0 or sk.dots[0] > 0 or sk.dots[2] > 0 or sk.ctrl[0] > 0.0 or sk.ctrl[2] > 0.0 or sk.ctrl[3] > 0.0 or ctrl_eff
    if m_tgts is None:
        dd = _apply_one_monster_hit(
            mi, m, sk, s_ti, heroes, monsters, rules, rnd, ctrl_eff, rf,
            m_atk, m_crit_thr, ch, cm, bon_h, mcm, span, t_dmg, t_def, has_eff,
        )
    else:
        dd = 0
        for hi in m_tgts:
            dd += _apply_one_monster_hit(
                mi, m, sk, hi, heroes, monsters, rules, rnd, ctrl_eff, rf,
                m_atk, m_crit_thr, ch, cm, bon_h, mcm, span, t_dmg, t_def, has_eff,
            )
    if shuf_p:
        shuffle_ranks(heroes, rng)
    return dd
