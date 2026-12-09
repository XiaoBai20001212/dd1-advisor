"""Battle state containers, rank/guard ops, healing, stress, and hero tactical helpers."""

from __future__ import annotations

from itertools import cycle
from typing import Any

from dd1_calc.combat_rng import SliceShuffleRng
from dd1_calc.combat_rules import (
    BattleOutcome as BattleOutcome,
    HeroState as HeroState,
    MonsterState as MonsterState,
    build_m_pri as build_m_pri,
    clear_unit_guards as clear_unit_guards,
    compact_heroes as compact_heroes,
    compact_monsters as compact_monsters,
    ranks_to_mask as ranks_to_mask,
    shift_hero_rank as shift_hero_rank,
    shift_monster_rank as shift_monster_rank,
    shuffle_ranks as shuffle_ranks,
    size_rank_mask as size_rank_mask,
)
from dd1_calc.monster_ai import AIContext


def _on_hero_death(idx: int, heroes: list[HeroState], rules: Any, rf: Any) -> None:
    clear_unit_guards(idx, heroes)
    compact_heroes(heroes)
    ha_s, dp_s, dp_p = rules.stress_cfg[3], rules.dd_cfg[3], rules.dd_cfg[4]
    for j, o in enumerate(heroes):
        if j != idx and o.alive and rf() >= (1.0 - dp_p):
            ns = o.stress + dp_s
            o.stress = ha_s if ns > ha_s else ns


def _apply_stress(idx: int, raw: float, heroes: list[HeroState], rules: Any, rnd: int, rf: Any) -> int:
    h = heroes[idx]
    if raw <= 0.0 or not h.alive:
        return 0
    t = h.tpl
    s_min, aff_b, virt_s, ha_s, ha_p, db_cap = rules.stress_cfg
    mb = 1.0 + t.defense[4] + (t.r1_mod[4] if rnd == 1 else t.r2_mod[4]) + h.pbuf[3]
    ns = h.stress + raw * (s_min if mb < s_min else mb) * t.overlevel[1] * rules.torch_cfg[5]
    h.stress = ha_s if ns > ha_s else ns
    dd = 0
    if h.stress >= 100.0 and not h.afflicted and not h.virtued:
        aff_p = min(0.99, max(0.05, aff_b + t.overlevel[2]))
        u_aff = h.aff_u if h.aff_u >= 0.0 else rf()
        if h.aff_u >= 0.0:
            h.aff_u = -1.0
        if u_aff >= (1.0 - aff_p):
            h.afflicted = True
            for o in heroes:
                if o.alive:
                    os_ = o.stress + 4.0
                    o.stress = ha_s if os_ > ha_s else os_
        else:
            h.stress_jump, h.virtued, h.stress = h.stress_jump + (virt_s - h.stress), True, virt_s
    if h.stress >= ha_s:
        h.stress_jump, h.stress = h.stress_jump + (ha_p - h.stress), ha_p
        if h.hp <= 0.0:
            u_db = h.db_u if h.db_u >= 0.0 else rf()
            if h.db_u >= 0.0:
                h.db_u = -1.0
            if u_db >= (db_cap if t.res[6] > db_cap else t.res[6]):
                h.alive = False
                _on_hero_death(idx, heroes, rules, rf)
        else:
            h.hp, h.min_hp, h.dd_hits, h.dd_recovery, dd = 0.0, 0.0, h.dd_hits + 1, True, 1
    return dd


def _damage_hero(idx: int, dmg: int, heroes: list[HeroState], rules: Any, rnd: int, rf: Any) -> int:
    h = heroes[idx]
    if dmg <= 0 or not h.alive:
        return 0
    if h.hp <= 0.0:
        db_cap = rules.stress_cfg[5]
        u_db = h.db_u if h.db_u >= 0.0 else rf()
        if h.db_u >= 0.0:
            h.db_u = -1.0
        if u_db >= (db_cap if h.tpl.res[6] > db_cap else h.tpl.res[6]):
            h.alive = False
            _on_hero_death(idx, heroes, rules, rf)
        return 0
    nhp = h.hp - dmg
    h.hp = 0.0 if nhp < 0.0 else nhp
    if h.hp < h.min_hp:
        h.min_hp = h.hp
    if h.hp > 0.0:
        return 0
    h.dd_hits, h.dd_recovery = h.dd_hits + 1, True
    _apply_stress(idx, rules.dd_cfg[0], heroes, rules, rnd, rf)
    dd_cs, dd_cp = rules.dd_cfg[1], rules.dd_cfg[2]
    for j, o in enumerate(heroes):
        if j != idx and o.alive and rf() >= (1.0 - dd_cp):
            _apply_stress(j, dd_cs, heroes, rules, rnd, rf)
    return 1


def _pick_ok(sks: tuple[Any, ...], h: HeroState) -> Any | None:
    if not sks:
        return None
    rm = h.rank_mask
    for s in sks:
        if rm & s.masks[0]:
            if s.simple_ok or ((not s.mode_cfg[2] or h.mode in s.mode_cfg[2]) and (s.mode_cfg[3] <= 0 or h.used.get(s.id, 0) < s.mode_cfg[3])):
                return s
    return None


def _cast_heal(h: HeroState, sk: Any, heroes: list[HeroState], rules: Any, rf: Any, ti: int) -> None:
    (sc, ac, hm, hlo, hhi), (hmin, hmax, bch, bamt, bdur) = rules.heal_cfg, sk.heal_cfg
    is_aoe, cp, span = sk.flags[2], (ac if sk.flags[2] else sc), max(1, hmax - hmin + 1)
    hd_mod, (c_bl, c_po) = h.tpl.defense[5], sk.cure_flags
    for i, t in enumerate(heroes):
        if not t.alive or (not is_aoe and i != ti) or (t.afflicted and rf() >= 0.80):
            continue
        roll = hmax - int(rf() * span)
        m = 1.0 + hd_mod + t.tpl.defense[6]
        m = hhi if m > hhi else (hlo if m < hlo else m)
        ic = roll > 0 and rf() < cp
        nhp = t.hp + roll * m * (hm if ic else 1.0)
        t.hp = t.max_hp if nhp > t.max_hp else nhp
        if ic:
            t.stress = 0.0 if t.stress < 4.0 else (t.stress - 4.0)
        if c_bl:
            t.dots[0] = t.dots[1] = 0
        if c_po:
            t.dots[2] = t.dots[3] = 0
        if bch > 0.0 and rf() >= (1.0 - (bch - t.tpl.res[1])):
            t.dots[0], t.dots[1] = t.dots[0] + bamt, max(t.dots[1], bdur)
            if roll == 0:
                h.zero_bleed_heals += 1


def _do_stress_heal(sk: Any, heroes: list[HeroState], max_si: int) -> None:
    amt, is_p = sk.stress_cfg[0], sk.stress_cfg[1]
    for i, x in enumerate(heroes):
        if x.alive and (is_p or i == max_si):
            x.stress = 0.0 if x.stress < amt else (x.stress - amt)


def _bind_guard(guardian_i: int, ward_i: int, sk: Any, heroes: list[HeroState]) -> None:
    clear_unit_guards(guardian_i, heroes)
    clear_unit_guards(ward_i, heroes)
    g = heroes[guardian_i]
    heroes[ward_i].guarded_by, g.guarding = guardian_i, ward_i
    g.guard_rem, g.guard_prot, g.guard_dodge = sk.dur_cfg[1], sk.dur_cfg[2], sk.dur_cfg[3]


def _try_emergency(hi: int, heroes: list[HeroState], rules: Any, rf: Any) -> tuple[bool, float, int, float, int]:
    h, b = heroes[hi], heroes[hi].tpl.buckets
    min_r, min_i, hurt2, max_s, max_si, dd_i, dot_i = 2.0, -1, 0, -1.0, -1, -1, -1
    for i, x in enumerate(heroes):
        if not x.alive:
            continue
        r = x.hp / x.max_hp
        if r < min_r:
            min_r, min_i = r, i
        if r < 0.75:
            hurt2 += 1
        if x.hp <= 0.0 and dd_i < 0:
            dd_i = i
        if dot_i < 0 and (x.dots[0] >= 3 or x.dots[2] >= 3):
            dot_i = i
        if x.stress > max_s:
            max_s, max_si = x.stress, i
    heal_sk = None
    if dd_i >= 0:
        heal_sk = _pick_ok(b[0], h) or _pick_ok(b[1], h) or _pick_ok(b[2], h)
    elif min_r < 0.55:
        heal_sk = _pick_ok(b[0], h) or _pick_ok(b[1], h)
    elif hurt2 >= 2:
        heal_sk = _pick_ok(b[1], h)
    if heal_sk is not None:
        _cast_heal(h, heal_sk, heroes, rules, rf, dd_i if dd_i >= 0 else min_i)
        return True, min_r, min_i, max_s, max_si
    if dot_i >= 0 and b[2]:
        d0, d2 = heroes[dot_i].dots[0], heroes[dot_i].dots[2]
        for s in b[2]:
            if (h.rank_mask & s.masks[0]) and ((d0 >= 3 and s.cure_flags[0]) or (d2 >= 3 and s.cure_flags[1])):
                _cast_heal(h, s, heroes, rules, rf, dot_i)
                return True, min_r, min_i, max_s, max_si
    return False, min_r, min_i, max_s, max_si


def _pick_guard_target(hi: int, heroes: list[HeroState], has_revelation: bool) -> int:
    if has_revelation:
        best_u, best_hp = -1, 1e9
        for j, o in enumerate(heroes):
            if j != hi and o.alive and o.guarded_by is None and "darkest_eye" not in o.tpl.skill_mit and o.hp < best_hp:
                best_u, best_hp = j, o.hp
        if best_u >= 0:
            return best_u
    best_i, best_r = -1, 1.0
    for j, o in enumerate(heroes):
        if j != hi and o.alive and o.guarded_by is None:
            r = o.hp / o.max_hp
            if (r < 0.45 or (o.marked and r < 0.70)) and r < best_r:
                best_i, best_r = j, r
    return best_i


def _try_tactical(
    hi: int, heroes: list[HeroState], monsters: list[MonsterState], rules: Any,
    rnd: int, in_stall: bool, rf: Any, min_r: float, min_i: int, max_s: float, max_si: int,
    has_revelation: bool,
) -> bool:
    h, b, tmask = heroes[hi], heroes[hi].tpl.buckets, heroes[hi].tpl.tact_mask
    if in_stall:
        if max_si < 0 and (b[0] or b[1] or b[3]):
            for i, x in enumerate(heroes):
                if x.alive:
                    if x.stress > max_s:
                        max_s, max_si = x.stress, i
                    if (r_x := x.hp / x.max_hp) < min_r:
                        min_r, min_i = r_x, i
        if (str_sk := _pick_ok(b[3], h)) and max_s >= 15.0:
            _do_stress_heal(str_sk, heroes, max_si)
            return True
        if (hl := _pick_ok(b[0], h) or _pick_ok(b[1], h)) and min_r < 0.85:
            _cast_heal(h, hl, heroes, rules, rf, min_i)
            return True
        if (sf := _pick_ok(b[4], h)) and (h.hp < 0.85 * h.max_hp or h.stress >= 20.0):
            h.hp, h.stress = min(h.max_hp, h.hp + sf.stress_cfg[2]), max(0.0, h.stress - sf.stress_cfg[3])
            return True
        return False
    if tmask & 2:
        if len(b) > 10 and b[10] and (h.guarding is None or h.guard_rem <= 0 or not heroes[h.guarding].alive):
            if (gd_sk := _pick_ok(b[10], h)) is not None and (tgt := _pick_guard_target(hi, heroes, has_revelation)) >= 0:
                _bind_guard(hi, tgt, gd_sk, heroes)
                return True
        if rnd == 1 and b[5] and (pb := _pick_ok(b[5], h)) and h.used.get(pb.id, 0) == 0:
            h.used[pb.id] = 1
            p0, p1, p2, p3 = pb.pbuf_cfg
            for o in heroes:
                if o.alive:
                    o.pbuf[0], o.pbuf[1], o.pbuf[2], o.pbuf[3] = o.pbuf[0] + p0, o.pbuf[1] + p1, o.pbuf[2] + p2, o.pbuf[3] + p3
            return True
        if b[6] and h.guarded_by is None and (sg := _pick_ok(b[6], h)):
            for ri, o in enumerate(heroes):
                if ri != hi and o.alive and (o.rip_rem > 0 or o.tpl.has_riposte_skill):
                    h.used[sg.id] = h.used.get(sg.id, 0) + 1
                    _bind_guard(ri, hi, sg, heroes)
                    return True
        if rnd == 1 and b[7] and h.st_dmg <= 0.0 and (st := _pick_ok(b[7], h)):
            m_hp_sum = 0.0
            for m in monsters:
                if m.alive:
                    m_hp_sum += m.hp
            if m_hp_sum >= 24.0:
                h.st_dmg, h.st_crit = st.tact_cfg[4], st.tact_cfg[5]
                shift_hero_rank(h, st.move_cfg[1] - st.move_cfg[0], heroes)
                return True
    if tmask & 8:
        if max_si < 0:
            for i, x in enumerate(heroes):
                if x.alive and x.stress > max_s:
                    max_s, max_si = x.stress, i
        if max_s >= 60.0 and (str_sk := _pick_ok(b[3], h)):
            _do_stress_heal(str_sk, heroes, max_si)
            return True
    return False


def try_transform(
    hi: int, heroes: list[HeroState], m_pri: list[tuple[int, MonsterState]], rules: Any, rnd: int, rf: Any
) -> int:
    """Apply Abomination human->beast transform when enemy HP high and party stress < 55."""
    h, xf = heroes[hi], heroes[hi].tpl.buckets[8]
    if h.mode != "human" or xf is None or not (h.rank_mask & xf.masks[0]):
        return 0
    if xf.mode_cfg[3] > 0 and h.used.get(xf.id, 0) >= xf.mode_cfg[3]:
        return 0
    m_hp = 0.0
    for _, m in m_pri:
        m_hp += m.hp
    if m_hp < 42.0:
        return 0
    for x in heroes:
        if x.alive and x.stress >= 55.0:
            return 0
    h.mode = "beast"
    nh = h.hp + xf.stress_cfg[2]
    h.hp = h.max_hp if nh > h.max_hp else nh
    h.used[xf.id] = h.used.get(xf.id, 0) + 1
    dd = 0
    if xf.mode_cfg[4] > 0.0:
        for j, o in enumerate(heroes):
            if j != hi and o.alive:
                dd += _apply_stress(j, xf.mode_cfg[4], heroes, rules, rnd, rf)
    return dd


def tick_hero_preturn(hi: int, heroes: list[HeroState], rules: Any, rnd: int, rf: Any) -> tuple[bool, int]:
    """Tick riposte/guard decay, DOTs, stun/control, and afflicted act-out before hero action."""
    h, dd = heroes[hi], 0
    if not h.alive:
        return False, 0
    if h.rip_rem > 0:
        h.rip_rem -= 1
    if h.guard_rem > 0:
        h.guard_rem -= 1
        if h.guard_rem == 0:
            clear_unit_guards(hi, heroes)
            h.guard_prot = h.guard_dodge = 0.0
    d = h.dots
    if d[1] or d[3] or d[5]:
        for k in (0, 2):
            if h.alive and d[k + 1] > 0:
                dd, d[k + 1] = dd + _damage_hero(hi, d[k], heroes, rules, rnd, rf), d[k + 1] - 1
                if d[k + 1] == 0:
                    d[k] = 0
        if h.alive and d[5] > 0:
            dd, d[5] = dd + _apply_stress(hi, float(d[4]), heroes, rules, rnd, rf), d[5] - 1
            if d[5] == 0:
                d[4] = 0
    if not h.alive or h.controlled or h.stunned:
        if h.stunned:
            h.stun_buf += 0.50
            if h.guarding is not None:
                clear_unit_guards(hi, heroes)
                h.guard_prot = h.guard_dodge = 0.0
        h.controlled = h.stunned = False
        return False, dd
    if h.stun_buf > 0.0:
        h.stun_buf = max(0.0, h.stun_buf - 0.50)
    if h.afflicted and rf() >= 0.80:
        for j, o in enumerate(heroes):
            if j != hi and o.alive:
                dd += _apply_stress(j, 4.0, heroes, rules, rnd, rf)
        return False, dd
    return True, dd


def setup_battle(
    heroes: list[HeroState], group: tuple[Any, ...], monster_buf: list[MonsterState] | None,
    ctx_buf: AIContext | None, party_surprised: bool, monsters_surprised: bool, rng: Any, round_draws: Any,
    slot_rng_buf: SliceShuffleRng | None = None,
) -> tuple[list[MonsterState], AIContext, int, int, SliceShuffleRng | None]:
    for h in heroes:
        h.reset_for_battle()
    if monster_buf is not None and len(monster_buf) >= len(group):
        monsters, rk = monster_buf[: len(group)], 1
        for m_st, tpl in zip(monsters, group):
            m_st.reset(tpl, rk if rk <= 4 else 4)
            rk += tpl.size
    else:
        monsters, rk = [], 1
        for tpl in group:
            monsters.append(MonsterState(tpl, rk if rk <= 4 else 4))
            rk += tpl.size
    slot_rng = slot_rng_buf if (slot_rng_buf is not None and round_draws) else (
        SliceShuffleRng(rng.random, rng) if round_draws else None
    )
    if party_surprised or monsters_surprised:
        s_rng: Any = slot_rng if (slot_rng is not None and round_draws) else rng
        if slot_rng is not None and round_draws:
            slot_rng.random = cycle(round_draws[0]).__next__
        if party_surprised:
            shuffle_ranks(heroes, s_rng)
        elif all(m.size == 1 for m in monsters):
            shuffle_ranks(monsters, s_rng)
    st_mask = bk_mask = 0
    for j, m in enumerate(monsters):
        if m.is_stress:
            st_mask |= 1 << j
        if m.rank >= 3:
            bk_mask |= 1 << j
    back_mask = st_mask if st_mask else bk_mask
    if ctx_buf is not None:
        ctx = ctx_buf
        ctx.round_num, ctx.is_first_initiative, ctx.actor_idx = 1, True, 0
        ctx.heroes, ctx.monsters = heroes, monsters
        ctx.marked_ranks.clear()
        ctx.acted_hero_indices.clear()
    else:
        ctx = AIContext(1, True, 0, heroes, monsters)
    return monsters, ctx, back_mask, back_mask.bit_count(), slot_rng
