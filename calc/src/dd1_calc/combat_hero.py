"""Compiled hero skill & hero stat templates from real GameData (incl. R1/R2 & skill rules)."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from dd1_calc.combat_battle_ops import ranks_to_mask
from dd1_calc.gamedata import CombatSkillLevel, GameData, parse_target_spec
from dd1_calc.models_snapshot import HeroSnapshot, QuestSnapshot


@dataclass(frozen=True, slots=True)
class CompiledHeroSkill:
    id: str
    launch_ranks: tuple[int, ...]
    masks: tuple[int, int]
    flags: tuple[bool, bool, bool, bool]
    combat: tuple[float, float, float]
    heal_cfg: tuple[int, int, float, int, int]
    stress_cfg: tuple[float, bool, int, float]
    dot_cfg: tuple[float, int, int, float, int]
    tact_cfg: tuple[bool, bool, bool, bool, float, float, bool]
    pbuf_cfg: tuple[int, float, float, float]
    mode_cfg: tuple[bool, tuple[str, ...], tuple[str, ...], int, float]
    is_stall_invalidating: bool | None
    misc_flags: tuple[bool, bool, bool, bool, float]
    move_cfg: tuple[int, int]
    cure_flags: tuple[bool, bool] = (False, False)
    simple_ok: bool = True
    dur_cfg: tuple[int, int, float, float] = (3, 2, 0.0, 0.0)


@dataclass(frozen=True, slots=True)
class CompiledHero:
    guid: int
    name: str
    hero_class: str
    position: int
    vitals: tuple[float, float, float, bool]
    offense: tuple[int, int, float, float, float, float]
    defense: tuple[int, float, float, float, float, float, float]
    proc_mods: tuple[float, float, float]
    r1_mod: tuple[int, float, float, float, float, float]
    r2_mod: tuple[int, float, float, float, float, float]
    res: tuple[float, float, float, float, float, float, float, float]
    explore: tuple[float, float, float, float, float, float]
    overlevel: tuple[float, float, float]
    is_religious: bool
    skills: tuple[CompiledHeroSkill, ...]
    has_riposte_skill: bool
    buckets: tuple[Any, ...]
    skill_mit: dict[str, tuple[float, float]]
    has_mark_payoff: bool = False
    atk_by_rank: tuple[tuple[Any, ...], ...] = ()
    tact_mask: int = 7


def _scan_skill_effects(
    sk: CombatSkillLevel, is_fr: bool, is_self: bool, is_aoe: bool, gd: GameData
) -> dict[str, Any]:
    is_off = (not is_fr) and (not is_self)
    st: dict[str, Any] = {
        k: 0.0
        for k in (
            "stc", "dotc", "hbc", "sdmg", "scr", "pacc", "pdg", "psr",
            "tdmg", "xstr", "ash", "ssh", "gprot", "gdodge",
        )
    }
    st.update({k: 0 for k in ("bl", "po", "hba", "shl", "pspd")})
    st.update({"ddur": 3, "hbd": 3, "rdur": 3, "gdur": 2, "smodes": []})
    st.update({k: False for k in ("ig", "isg", "irip", "ist", "ips", "tge", "cbl", "cpo")})
    for eid in sk.effects:
        if (e := gd.effects.get(eid)) is None:
            continue
        tgt, ch = e.target.lower(), float(e.chance or 1.0)
        if is_off and tgt != "performer":
            if e.stun:
                st["stc"] = max(st["stc"], ch)
            if e.dot_bleed and e.dot_bleed > 0:
                st["bl"] = max(st["bl"], int(e.dot_bleed))
                st["dotc"] = max(st["dotc"], ch)
                st["ddur"] = max(st["ddur"], int(e.duration or 3))
            if e.dot_poison and e.dot_poison > 0:
                st["po"] = max(st["po"], int(e.dot_poison))
                st["dotc"] = max(st["dotc"], ch)
                st["ddur"] = max(st["ddur"], int(e.duration or 3))
            st["tge"] = st["tge"] or bool(e.tag)
        if is_fr and tgt == "target" and e.dot_bleed and e.dot_bleed > 0:
            st["hbc"], st["hba"] = max(st["hbc"], ch), max(st["hba"], int(e.dot_bleed))
            st["hbd"] = int(e.duration or 3)
        if e.heal and e.heal > 0 and (tgt == "performer" or is_self):
            st["shl"] = max(st["shl"], int(e.heal))
        if e.stress_heal and e.stress_heal > 0:
            if tgt == "performer" or is_self:
                st["ssh"] = max(st["ssh"], float(e.stress_heal))
            elif is_fr:
                st["ash"] = max(st["ash"], float(e.stress_heal))
                party_t = tgt in ("performer_group", "performer_group_other", "target_group")
                st["ips"] = st["ips"] or is_aoe or party_t
        st["cbl"] = st["cbl"] or e.cure or e.cure_bleed
        st["cpo"] = st["cpo"] or e.cure or e.cure_poison
        if e.guard:
            st["gdur"] = max(1, int(e.duration or 2))
            st["isg"] = st["isg"] or e.swap_source_and_target
            st["ig"] = st["ig"] or (not e.swap_source_and_target)
        if e.riposte:
            st["irip"], st["rdur"] = True, max(1, int(e.duration or 3))
        st["ist"] = st["ist"] or bool(e.stealth)
        if e.set_mode:
            st["smodes"].append(e.set_mode)
        if e.stress_amount and tgt == "performer_group_other":
            st["xstr"] = max(st["xstr"], float(e.stress_amount))
        if e.key_status and e.key_status.lower() == "tagged":
            st["tdmg"] = max(st["tdmg"], float(e.damage_high_multiply or e.damage_low_multiply or 0.0))
        if tgt == "performer":
            st["gprot"] += float(e.stat_deltas.get("protection_rating_add", 0.0))
            st["gdodge"] += float(e.stat_deltas.get("defense_rating_add", 0.0))
            if (
                e.damage_high_multiply and e.damage_high_multiply > 0
                and not e.key_status and not getattr(e, "monster_type", None)
            ):
                st["sdmg"] = max(st["sdmg"], float(e.damage_high_multiply))
                st["scr"] = max(st["scr"], float(e.stat_deltas.get("crit_chance_add", 0.0)))
        if is_fr and is_aoe:
            st["pspd"] += int(round(e.stat_deltas.get("speed_rating_add", 0.0) + e.stat_deltas.get("speed_rating", 0.0)))
            st["pacc"] += float(e.stat_deltas.get("attack_rating_add", 0.0))
            st["pdg"] += float(e.stat_deltas.get("defense_rating_add", 0.0))
            for bid in e.buff_ids:
                if (b := gd.buffs.get(bid)) is not None:
                    if b.stat_type == "stress_dmg_received_percent":
                        st["psr"] += float(b.amount)
                    elif b.stat_type == "combat_stat_add" and b.stat_sub_type == "defense_rating":
                        st["pdg"] += float(b.amount)
    return st


def _compile_hero_skill(sk: CombatSkillLevel, gd: GameData) -> CompiledHeroSkill:
    spec = parse_target_spec(sk.target_spec)
    launch = tuple(sorted(set(sk.launch_ranks))) if sk.launch_ranks else (1, 2, 3, 4)
    is_off = (not spec.is_friendly) and (not spec.is_self)
    st = _scan_skill_effects(sk, spec.is_friendly, spec.is_self, spec.is_aoe, gd)
    has_pbuf = (
        spec.is_friendly and spec.is_aoe
        and (st["pspd"] > 0 or st["pacc"] > 0 or st["pdg"] > 0 or st["psr"] < 0)
    )
    crit_ok = bool(sk.is_crit_valid) and is_off and float(sk.dmg_mod) > -1.0 + 1e-9
    return CompiledHeroSkill(
        sk.id, launch, (ranks_to_mask(launch), ranks_to_mask(spec.ranks) if spec.ranks else 15),
        (spec.is_friendly, spec.is_self, spec.is_aoe, crit_ok),
        (float(sk.atk), float(sk.dmg_mod), float(sk.crit_mod)),
        (int(sk.heal_min or 0), int(sk.heal_max or 0), st["hbc"], st["hba"], st["hbd"]),
        (st["ash"], st["ips"], st["shl"], st["ssh"]),
        (st["stc"], st["bl"], st["po"], st["dotc"], st["ddur"]),
        (st["ig"], st["isg"], st["irip"], st["ist"], st["sdmg"], st["scr"], has_pbuf),
        (st["pspd"], st["pacc"], st["pdg"], st["psr"]),
        (bool(sk.is_continue_turn), tuple(st["smodes"]), tuple(sk.valid_modes), int(sk.per_battle_limit or 0), st["xstr"]),
        sk.is_stall_invalidating,
        (bool(sk.ignore_protection), bool(sk.ignore_guard), bool(sk.ignore_stealth), st["tge"], st["tdmg"]),
        (int(sk.move_forward or 0), int(sk.move_back or 0)),
        (st["cbl"], st["cpo"]),
        (not sk.valid_modes) and (int(sk.per_battle_limit or 0) <= 0),
        (st["rdur"], st["gdur"], st["gprot"], st["gdodge"]),
    )


def _apply_buffs(
    bids: list[str], gd: GameData, dungeon: str, pos: int, torch: float
) -> tuple[dict[str, float], dict[str, tuple[float, float]]]:
    acc: dict[str, float] = defaultdict(float)
    sk_dmg: dict[str, float] = defaultdict(float)
    sk_str: dict[str, float] = defaultdict(float)
    camp_map = {
        "hp_heal_percent": "c_hd", "hp_heal_received_percent": "c_hr",
        "stress_heal_received_percent": "c_sr", "stress_heal_percent": "c_sr",
    }
    d_low = dungeon.lower()
    for bid in bids:
        if (b := gd.buffs.get(bid)) is None:
            continue
        rt, rs = (b.rule_type or "always").lower(), (b.rule_string or "").lower()
        rf, neg = float(b.rule_float), bool(b.is_false_rule)
        st, sub, val = b.stat_type.lower(), b.stat_sub_type.lower(), float(b.amount)
        if rt == "skill" and rs and not neg:
            if st == "damage_received_percent":
                sk_dmg[rs] += val
            elif st == "stress_dmg_received_percent":
                sk_str[rs] += val
            continue
        if rt == "in_camp" and not neg:
            if (k := camp_map.get(st)):
                acc[k] += val
            continue
        bkt = "r2" if (rt == "firstroundonly" and neg) else ("r1" if rt == "firstroundonly" else "all")
        if bkt == "all" and rt not in ("", "always"):
            if rt == "in_dungeon":
                ok: bool | None = rs == d_low
            elif rt == "lightabove":
                ok = torch >= rf
            elif rt == "lightbelow":
                ok = torch <= rf
            elif rt == "in_rank":
                ok = (pos - 1) == int(round(rf))
            else:
                ok = None
            if ok is None or not (not ok if neg else ok):
                continue
        if bkt in ("r1", "r2"):
            if st == "combat_stat_add" and sub in ("speed_rating", "attack_rating", "crit_chance", "defense_rating"):
                acc[f"{bkt}_{sub}"] += val
            elif st == "combat_stat_multiply" and sub in ("damage_low", "damage_high"):
                acc[f"{bkt}_dmg_m"] += val * 0.5
            elif st == "stress_dmg_received_percent" and not sub:
                acc[f"{bkt}_sr"] += val
        elif st == "combat_stat_add":
            acc[sub] += val
        elif st == "combat_stat_multiply" and sub in ("damage_low", "damage_high", "max_hp"):
            acc["dmg_m" if sub != "max_hp" else "hp_m"] += val * (0.5 if sub != "max_hp" else 1.0)
        elif st == "resistance":
            acc[f"r_{sub}"] += val
        elif not sub:
            acc[st] += val
    mit = {k: (sk_dmg.get(k, 0.0), sk_str.get(k, 0.0)) for k in set(sk_dmg) | set(sk_str)}
    return acc, mit


def _build_atk_entry(
    sk: CompiledHeroSkill, avg_d: float, dmg_m: float, r1_d: float, r2_d: float
) -> tuple[Any, ...]:
    is_aoe, sk_dm, tag_b = sk.flags[2], sk.combat[1], sk.misc_flags[4]
    if sk_dm > -1.0:
        sk_s = 1.0 + sk_dm
        e1 = avg_d * max(0.0, 1.0 + dmg_m + r1_d) * sk_s
        e2 = avg_d * max(0.0, 1.0 + dmg_m + r2_d) * sk_s
        t1 = avg_d * max(0.0, 1.0 + dmg_m + r1_d + tag_b) * sk_s
        t2 = avg_d * max(0.0, 1.0 + dmg_m + r2_d + tag_b) * sk_s
    else:
        e1 = e2 = t1 = t2 = 0.0
    dot_b = (sk.dot_cfg[1] + sk.dot_cfg[2]) * (3.2 if is_aoe else 2.2)
    return (
        sk, is_aoe, sk.masks[1], sk.misc_flags[2] or is_aoe,
        e1, e2, t1, t2, dot_b, sk.dot_cfg[0] * 13.0,
        sk.tact_cfg[2], sk.misc_flags[3], sk.simple_ok, sk_dm, tag_b,
    )


def build_atk_by_rank(
    off_sks: tuple[CompiledHeroSkill, ...], avg_d: float, dmg_m: float, r1_d: float, r2_d: float
) -> tuple[tuple[Any, ...], ...]:
    """Precompile rank-indexed offensive skill evaluation entries for fast attack selection."""
    entries = [_build_atk_entry(s, avg_d, dmg_m, r1_d, r2_d) for s in off_sks]
    return tuple(tuple(e for e in entries if (e[0].masks[0] & (1 << r))) for r in range(4))


def fallback_atk_pool(
    t: CompiledHero, rank_mask: int, rnd: int, st_dmg: float
) -> tuple[Any, ...]:
    """Fallback offensive skill pool for manually constructed CompiledHero without atk_by_rank."""
    rmt = t.r1_mod if rnd == 1 else t.r2_mod
    avg_d = (t.offense[0] + t.offense[1]) * 0.5
    bm = 1.0 + t.offense[4] + rmt[5] + st_dmg
    return tuple(
        _build_atk_entry(s, avg_d, bm - 1.0, 0.0, 0.0)
        for s in t.buckets[9] if rank_mask & s.masks[0]
    )


def compile_hero(
    hero: HeroSnapshot, position: int, skill_ids: list[str], trinket_ids: list[str],
    quest: QuestSnapshot, gd: GameData, *, game_mode: str = "base", torch_level: float = 85.0,
    dungeon_dmg_bonus: float = 0.0,
) -> CompiledHero:
    """Compile hero stats, R1/R2 buffs, skill-rule mitigations, overlevel penalty, and buckets."""
    bids = [b for tid in trinket_ids if tid in gd.trinkets for b in gd.trinkets[tid].buffs]
    bids.extend(b for q in hero.quirks if q.id in gd.quirks for b in gd.quirks[q.id].buffs)
    acc, skill_mit = _apply_buffs(bids, gd, quest.dungeon, position, torch_level)
    hdef = gd.heroes.get(hero.hero_class)
    if hdef and hdef.weapons and hdef.armours:
        w = hdef.weapons[min(hero.weapon_rank, len(hdef.weapons) - 1)]
        a = hdef.armours[min(hero.armour_rank, len(hdef.armours) - 1)]
        dmin, dmax, bcrit, bspd = w.dmg_min, w.dmg_max, w.crit, w.spd + a.spd
        bdodge, bprot, bhp, res = a.def_, a.prot, float(a.hp), hdef.resistances
        is_rel = "religious" in hdef.tags
    else:
        dmin, dmax, bcrit, bspd = 5, 9, 0.04, 4
        bdodge, bprot, bhp, res, is_rel = 0.05, 0.0, float(hero.max_hp or 24), None, False
    eff_hp = max(10.0, (float(hero.base_max_hp) if hero.base_max_hp > 0 else bhp) * (1.0 + acc["hp_m"]))
    rr = gd.rules.raw_rules
    rp = ov.rules_patch if (ov := gd.mode_override(game_mode)) else {}
    gap = max(0, int(quest.difficulty) - int(hero.resolve_level)) if quest.difficulty >= 3 else 0
    s_t = rp.get("effectiveDifficultyDungeonStartingStress") or rr.get("effectiveDifficultyDungeonStartingStress") or [0.0]
    m_t = rr.get("effectiveDifficultyStressDmgModifiers") or [0.0]
    a_t = rr.get("effectiveDifficultyAfflictionOnsetModifiers") or [0.0]
    chosen = skill_ids or (list(hdef.combat_skills)[:4] if hdef else [])
    c_sk_list = []
    if hdef:
        for sid in chosen:
            if (lvs := hdef.combat_skills.get(sid)):
                lv = min(len(lvs) - 1, max(0, int(hero.combat_skill_levels.get(sid, 0))))
                c_sk_list.append(_compile_hero_skill(lvs[lv], gd))
    c_sk = tuple(c_sk_list)
    off_sks = tuple(s for s in c_sk if not s.flags[0] and not s.flags[1])
    buckets = (
        tuple(sorted((s for s in c_sk if not s.flags[2] and (s.heal_cfg[0] + s.heal_cfg[1]) >= 6), key=lambda s: -(s.heal_cfg[0] + s.heal_cfg[1]))),
        tuple(sorted((s for s in c_sk if s.flags[2] and (s.heal_cfg[0] + s.heal_cfg[1]) >= 3), key=lambda s: -(s.heal_cfg[0] + s.heal_cfg[1]))),
        tuple(s for s in c_sk if s.heal_cfg[1] > 0 or s.cure_flags[0] or s.cure_flags[1]),
        tuple(sorted((s for s in c_sk if s.stress_cfg[0] > 0.0), key=lambda s: -s.stress_cfg[0])),
        tuple(sorted((s for s in c_sk if s.stress_cfg[2] > 0 or s.stress_cfg[3] > 0.0), key=lambda s: -(s.stress_cfg[2] + s.stress_cfg[3]))),
        tuple(s for s in c_sk if s.tact_cfg[6]), tuple(s for s in c_sk if s.tact_cfg[1]),
        tuple(s for s in c_sk if s.tact_cfg[3] and s.tact_cfg[4] > 0.0),
        next((s for s in c_sk if s.mode_cfg[0] and s.mode_cfg[1]), None),
        off_sks, tuple(s for s in c_sk if s.tact_cfg[0]),
    )
    dmg_m = acc["dmg_m"] + float(dungeon_dmg_bonus)
    avg_d = (dmin + dmax) * 0.5
    atk_by_rank = build_atk_by_rank(off_sks, avg_d, dmg_m, acc["r1_dmg_m"], acc["r2_dmg_m"])
    tact_mask = (
        (1 if (buckets[0] or buckets[1] or buckets[2]) else 0)
        | (2 if (buckets[5] or buckets[6] or buckets[7] or buckets[10]) else 0)
        | (4 if buckets[8] is not None else 0)
        | (8 if buckets[3] else 0)
    )
    res_t = (
        (res.stun if res else 0.3) + acc["r_stun"],
        (res.bleed if res else 0.3) + acc["r_bleed"],
        (res.poison if res else 0.3) + acc["r_poison"],
        (res.debuff if res else 0.3) + acc["r_debuff"],
        (res.move_resist if res else 0.3) + acc["r_move"],
        (res.disease if res else 0.3) + acc["r_disease"],
        min(gd.rules.engine_constants.death_blow_resist_cap, (res.death_blow if res else 0.67) + acc["r_death_blow"]),
        (res.trap if res else 0.2) + acc["r_trap"],
    )
    return CompiledHero(
        hero.guid, hero.name, hero.hero_class, position,
        (eff_hp, min(eff_hp, hero.hp if hero.hp > 0 else eff_hp), float(hero.stress), hero.is_afflicted()),
        (dmin, dmax, bcrit, acc["attack_rating"], dmg_m, acc["crit_chance"]),
        (
            int(round(bspd + acc["speed_rating"])), max(0.0, bdodge + acc["defense_rating"]),
            min(0.80, max(0.0, bprot + acc["protection_rating"])), acc["damage_received_percent"],
            acc["stress_dmg_received_percent"], acc["hp_heal_percent"], acc["hp_heal_received_percent"],
        ),
        (acc["stun_chance"], acc["bleed_chance"], acc["poison_chance"]),
        (int(round(acc["r1_speed_rating"])), acc["r1_attack_rating"], acc["r1_crit_chance"], acc["r1_defense_rating"], acc["r1_sr"], acc["r1_dmg_m"]),
        (int(round(acc["r2_speed_rating"])), acc["r2_attack_rating"], acc["r2_crit_chance"], acc["r2_defense_rating"], acc["r2_sr"], acc["r2_dmg_m"]),
        res_t,
        (acc["scouting_chance"], acc["monsters_surprise_chance"], acc["party_surprise_chance"], acc["c_hd"], acc["c_hr"], acc["c_sr"]),
        (float(s_t[min(gap, len(s_t) - 1)]), 1.0 + float(m_t[min(gap, len(m_t) - 1)]), float(a_t[min(gap, len(a_t) - 1)])),
        is_rel, c_sk, any(s.tact_cfg[2] for s in c_sk), buckets, skill_mit,
        any(s.misc_flags[4] > 0.0 for s in c_sk), atk_by_rank, tact_mask,
    )
