"""Data-driven marginal evaluator for DD1 buffs, quirks, trinkets, and quest rewards."""

from __future__ import annotations

import copy

from dd1_calc.gamedata import GameData
from dd1_calc.models import HeroQuirk, QuestSnapshot, SaveSnapshot
from dd1_calc.scoring_buffs import (
    HeroScoringContext as HeroScoringContext,
    StatDelta as StatDelta,
    derive_hero_context as derive_hero_context,
    evaluate_buff_ids as evaluate_buff_ids,
    initiative_win_prob as initiative_win_prob,
)

_OFFICIAL_HEIRLOOM_ZH: dict[str, str] = {
    "bust": "雕像",
    "portrait": "画像",
    "deed": "地契",
    "crest": "纹章",
}

_DUNGEON_RESIST_WEIGHTS: dict[str, tuple[float, float, float]] = {
    "crypts": (0.20, 0.15, 0.30),
    "weald": (0.45, 0.85, 0.65),
    "warrens": (0.80, 0.35, 0.55),
    "cove": (0.75, 0.25, 0.70),
    "darkestdungeon": (0.90, 0.65, 0.75),
}

_EST_PROVISION_COST_BY_LENGTH = {1: 2200, 2: 3800, 3: 5200, 4: 6000}


def heirloom_name_zh(heirloom_type: str, gamedata: GameData | None = None) -> str:
    """Resolve official Simplified Chinese heirloom name from gamedata localization."""
    key = heirloom_type.lower().strip()
    fallback = _OFFICIAL_HEIRLOOM_ZH.get(key, heirloom_type)
    if gamedata is not None:
        loc_key = f"str_inventory_title_heirloom{key}"
        found = gamedata.tr(loc_key, "")
        if found and found != loc_key:
            return found
    return fallback


def _marginal_offense_value(delta: StatDelta, ctx: HeroScoringContext) -> float:
    score = 0.0
    if delta.acc != 0.0:
        b_raw = ctx.base_acc + 0.05 - ctx.dodge_ref
        n_raw = b_raw + delta.acc
        b_true = max(0.05, min(1.0, b_raw))
        n_true = max(0.05, min(1.0, n_raw))
        eff_d = (n_true - b_true) / max(0.20, b_true)
        ov_d = (max(0.0, n_raw - 1.0) - max(0.0, b_raw - 1.0)) * 0.15
        score += ctx.attack_share * (eff_d + ov_d) * 100.0
    if delta.dmg_mult != 0.0:
        score += ctx.attack_share * (delta.dmg_mult * 100.0) * (ctx.avg_dmg / max(1.0, ctx.tier_ref_dmg))
    if delta.spd != 0.0:
        d_win = initiative_win_prob(ctx.base_spd + delta.spd, ctx.enemy_spd) - initiative_win_prob(
            ctx.base_spd, ctx.enemy_spd
        )
        score += d_win * ctx.spd_sensitivity
    if delta.crit != 0.0:
        extra_mult = max(0.5, (1.5 * ctx.dmg_max / max(1.0, ctx.avg_dmg)) - 1.0)
        direct_term = extra_mult / (1.0 + max(0.0, ctx.base_crit) * extra_mult)
        score += ctx.attack_share * (delta.crit * 100.0) * (direct_term + 0.85)
    return score


def _marginal_survival_value(
    delta: StatDelta, ctx: HeroScoringContext, resist_weights: tuple[float, float, float]
) -> float:
    score = 0.0
    if delta.max_hp_mult != 0.0:
        score += 60.0 * max(-0.85, delta.max_hp_mult)
    if delta.prot != 0.0:
        b_p = max(0.0, min(0.80, ctx.base_prot))
        n_p = max(-0.50, min(0.80, ctx.base_prot + delta.prot))
        score += 60.0 * ((1.0 - b_p) / max(0.20, 1.0 - n_p) - 1.0)
    if delta.dodge != 0.0:
        eh_base = max(0.05, min(1.0, ctx.enemy_atk + 0.05 - ctx.base_dodge))
        eh_new = max(0.05, min(1.0, ctx.enemy_atk + 0.05 - (ctx.base_dodge + delta.dodge)))
        score += 60.0 * (eh_base / eh_new - 1.0)
    if delta.dmg_recv != 0.0:
        score += 60.0 * (1.0 / max(0.20, 1.0 + delta.dmg_recv) - 1.0)
    bleed_w, blight_w, debuff_w = resist_weights
    score += (
        delta.res_bleed * (14.0 * bleed_w)
        + delta.res_blight * (14.0 * blight_w)
        + delta.res_debuff * (10.0 * debuff_w)
        + (delta.res_stun + delta.res_death_blow) * 7.5
        + (delta.res_move + delta.res_disease + delta.res_trap) * 3.0
    )
    return score


def delta_to_combat_value(
    delta: StatDelta,
    is_healer: bool = False,
    has_stun: bool = True,
    has_blight: bool = True,
    has_bleed: bool = True,
    has_stress_heal: bool = True,
    heal_weight: float | None = None,
    resist_weights: tuple[float, float, float] | None = None,
    camp_heal_weight: float | None = None,
    hero_context: HeroScoringContext | None = None,
) -> float:
    """Convert StatDelta into physical marginal utility (`1.0 ~= 1%` offense/survival gain)."""
    ctx = hero_context or HeroScoringContext(
        is_healer=is_healer,
        attack_share=0.25 if is_healer else 0.95,
        spd_sensitivity=14.4 if is_healer else 36.0,
        combat_heal_weight=55.0 if is_healer else 0.0,
        camp_heal_weight=18.0 if is_healer else 4.0,
        has_stun=has_stun, has_blight=has_blight, has_bleed=has_bleed,
        has_stress_heal=has_stress_heal,
    )
    res_w = resist_weights if resist_weights is not None else (0.50, 0.50, 0.50)
    eff_heal_w = heal_weight if heal_weight is not None else ctx.combat_heal_weight
    eff_camp_w = camp_heal_weight if camp_heal_weight is not None else ctx.camp_heal_weight
    use_stun = has_stun if hero_context is None else (ctx.has_stun and has_stun)
    use_blight = has_blight if hero_context is None else (ctx.has_blight and has_blight)
    use_bleed = has_bleed if hero_context is None else (ctx.has_bleed and has_bleed)
    use_sh = has_stress_heal if hero_context is None else (ctx.has_stress_heal and has_stress_heal)

    offense = _marginal_offense_value(delta, ctx)
    survival = _marginal_survival_value(delta, ctx, res_w)
    utility = (
        delta.stun_chance * (48.0 if use_stun else 0.0)
        + delta.blight_chance * (24.0 if use_blight else 0.0)
        + delta.bleed_chance * (24.0 if use_bleed else 0.0)
        + delta.scouting * 28.0 + delta.surprise_monsters * 12.0 - delta.surprise_party * 12.0
        - delta.stress_recv * 38.0
        + delta.stress_heal_done * (26.0 if use_sh else 0.0)
        + delta.stress_heal_recv * 25.0
        + delta.heal_done * eff_heal_w + delta.heal_recv * 12.0
        + delta.camp_heal_done * eff_camp_w + delta.camp_heal_recv * 5.0
        + delta.camp_stress_heal_done * 8.0 + delta.camp_stress_heal_recv * 10.0
        + delta.camp_other_value
        - delta.food_mod * 6.0 + delta.resolve_xp * 8.0
    )
    return float(offense + survival + utility)


def _copy_stat_delta(delta: StatDelta) -> StatDelta:
    dc = copy.copy(delta)
    dc.unquantified = list(delta.unquantified)
    return dc


def _stress_sensitive_trinkets(gamedata: GameData) -> frozenset[str]:
    ck = ("trinket_stress_sensitive", len(gamedata.trinkets), len(gamedata.buffs))

    def _build() -> frozenset[str]:
        out: set[str] = set()
        for tid, tdef in gamedata.trinkets.items():
            for bid in tdef.buffs:
                bdef = gamedata.buffs.get(bid)
                if bdef is not None and "stress" in (bdef.rule_type or "").lower():
                    out.add(tid)
                    break
        return frozenset(out)

    return gamedata.cached(ck, _build)


def score_trinket(
    trinket_id: str, gamedata: GameData, hero_class: str = "", dungeon: str = "",
    enemy_type: str = "", position: int | None = None,
    capability_flags: tuple[bool, bool, bool, bool, bool] | None = None,
    hero_stress: float | None = None, boss_key: str = "", torch_level: float = 85.0,
    difficulty: int = 3, hero_context: HeroScoringContext | None = None,
    weapon_rank: int | None = None, armour_rank: int | None = None,
) -> tuple[float, StatDelta]:
    """Dynamically score any trinket from gamedata.trinkets + gamedata.buffs."""
    stress_key = (
        None
        if (hero_stress is None or trinket_id not in _stress_sensitive_trinkets(gamedata))
        else round(float(hero_stress), 2)
    )
    ck = (
        "trinket_score", len(gamedata.trinkets), len(gamedata.buffs), trinket_id,
        hero_class, dungeon, enemy_type, position, capability_flags, stress_key,
        boss_key, round(float(torch_level), 1), difficulty, hero_context, weapon_rank, armour_rank,
    )

    def _compute() -> tuple[float, StatDelta]:
        tdef = gamedata.trinkets.get(trinket_id)
        name_zh = gamedata.tr(f"str_inventory_title_trinket{trinket_id}", trinket_id)
        if tdef is None:
            return 2.0, StatDelta(unquantified=[f"饰品【{name_zh}】未在静态库中定义数值，已保留原始提示"])
        if tdef.hero_class_requirements and hero_class and hero_class not in tdef.hero_class_requirements:
            return -999.0, StatDelta()
        delta = evaluate_buff_ids(
            tdef.buffs, gamedata, f"饰品【{name_zh}】", dungeon, enemy_type, position,
            torch_level=torch_level, hero_stress=hero_stress, boss_key=boss_key,
        )
        eff_class = hero_class or (tdef.hero_class_requirements[0] if len(tdef.hero_class_requirements) == 1 else "")
        is_heal_flag = capability_flags[0] if capability_flags is not None else None
        ctx = hero_context or derive_hero_context(
            eff_class, gamedata, difficulty=difficulty,
            weapon_rank=weapon_rank, armour_rank=armour_rank, is_healer=is_heal_flag,
        )
        res_w = _DUNGEON_RESIST_WEIGHTS.get(dungeon.lower()) if dungeon else None
        if capability_flags is not None:
            is_heal, has_stun, has_blight, has_bleed, has_stress = capability_flags
            val = delta_to_combat_value(
                delta, is_heal, has_stun, has_blight, has_bleed, has_stress,
                resist_weights=res_w, hero_context=ctx,
            )
        else:
            val = delta_to_combat_value(delta, is_healer=ctx.is_healer, resist_weights=res_w, hero_context=ctx)
        return val, delta

    val, delta = gamedata.cached(ck, _compute)
    return val, _copy_stat_delta(delta)


def score_quirk(
    quirk: HeroQuirk, gamedata: GameData, dungeon: str = "", enemy_type: str = "",
    position: int | None = None, hero_stress: float | None = None,
    is_healer: bool | None = None, hero_class: str = "", torch_level: float = 85.0,
    difficulty: int = 3, hero_context: HeroScoringContext | None = None,
    weapon_rank: int | None = None, armour_rank: int | None = None,
) -> tuple[float, StatDelta, str | None]:
    """Dynamically score a quirk/disease from gamedata.quirks + gamedata.buffs."""
    ck = (
        "quirk_score", len(gamedata.quirks), len(gamedata.buffs),
        quirk.id, quirk.name_zh, quirk.is_positive, quirk.is_disease, dungeon, enemy_type,
        position, None if hero_stress is None else round(float(hero_stress), 2),
        is_healer, hero_class, round(float(torch_level), 1), difficulty, hero_context, weapon_rank, armour_rank,
    )

    def _compute() -> tuple[float, StatDelta, str | None]:
        qdef = gamedata.quirks.get(quirk.id)
        name_zh = quirk.name_zh or gamedata.tr(f"str_quirk_name_{quirk.id}", quirk.id)
        desc_key = f"str_quirk_description_{quirk.id}"
        raw_desc = gamedata.tr(desc_key, "")
        desc_zh = "" if raw_desc == desc_key else raw_desc
        if qdef is None:
            base = 3.0 if quirk.is_positive else (-5.0 if quirk.is_disease else -3.5)
            note = f"怪癖【{name_zh}】{f'（{desc_zh}）' if desc_zh else '（静态库无数值条目）'}"
            return (base, StatDelta(unquantified=[note]), note)
        delta = evaluate_buff_ids(
            qdef.buffs, gamedata, f"怪癖【{name_zh}】", dungeon, enemy_type, position,
            torch_level=torch_level, hero_stress=hero_stress,
        )
        if delta.unquantified and desc_zh:
            delta.unquantified = [f"怪癖【{name_zh}】：{desc_zh}"]
        res_w = _DUNGEON_RESIST_WEIGHTS.get(dungeon.lower()) if dungeon else None
        ctx = hero_context or derive_hero_context(
            hero_class, gamedata, difficulty=difficulty,
            weapon_rank=weapon_rank, armour_rank=armour_rank, is_healer=is_healer,
        )
        score = delta_to_combat_value(delta, resist_weights=res_w, hero_context=ctx)
        extra_note: str | None = None
        if qdef.keep_loot:
            score -= 14.0
            extra_note = f"强迫症/偷窃怪癖【{name_zh}】：{desc_zh or '强行交互奇物并私吞战利品'}"
        elif qdef.curio_tag:
            score -= 6.5
            extra_note = f"奇物强迫怪癖【{name_zh}】：{desc_zh or f'强行交互 {qdef.curio_tag} 类奇物'}"
        elif not qdef.buffs:
            score += 2.0 if qdef.is_positive else (-4.5 if qdef.is_disease else -2.5)
            extra_note = f"特殊怪癖【{name_zh}】：{desc_zh or '非纯数值特效，请实战留意'}"
        if qdef.is_disease:
            score -= 5.0
        if extra_note:
            delta.unquantified.append(extra_note)
        return (float(score), delta, extra_note)

    val, delta, note = gamedata.cached(ck, _compute)
    return val, _copy_stat_delta(delta), note


def score_quest_rewards(
    quest: QuestSnapshot, snapshot: SaveSnapshot, gamedata: GameData, torch_level: float = 85.0
) -> tuple[float, str]:
    """Compute 0..30 reward value score (net of estimated provision spend) and Chinese detail."""
    w = snapshot.wallet
    weights = {
        "deed": 2.6 if w.deed < 16 else 1.8, "portrait": 2.4 if w.portrait < 14 else 1.6,
        "bust": 2.0 if w.bust < 12 else 1.4, "crest": 0.9 if w.crest < 24 else 0.6,
    }
    h_score, parts = 0.0, []
    for htype, qty in sorted(quest.rewards.heirlooms.items()):
        if qty > 0:
            h_score += qty * weights.get(htype, 1.0)
            parts.append(f"{qty}{heirloom_name_zh(htype, gamedata)}")

    owned_classes = {h.hero_class for h in (*snapshot.roster, *snapshot.stage_coach_recruits) if h.is_living()}
    t_score = 0.0
    for tid in quest.rewards.trinkets:
        val, _ = score_trinket(tid, gamedata, torch_level=torch_level, difficulty=quest.difficulty)
        tdef = gamedata.trinkets.get(tid)
        if tdef and tdef.hero_class_requirements:
            mult = 0.85 if any(c in owned_classes for c in tdef.hero_class_requirements) else 0.45
        else:
            mult = 1.15
        t_score += max(1.5, min(16.0, (4.0 + val * 0.72) * mult))
        parts.insert(0, gamedata.tr(f"str_inventory_title_trinket{tid}", tid))

    est_prov = _EST_PROVISION_COST_BY_LENGTH.get(max(1, min(4, quest.length)), 2200)
    net_gold = max(0, quest.rewards.gold - est_prov)
    g_score = min(7.0, net_gold / 1000.0 + quest.rewards.gold / 6000.0)
    if quest.rewards.gold > 0:
        parts.append(f"{quest.rewards.gold}金币")
    raw = min(30.0, 3.5 + min(15.0, t_score) + min(11.0, h_score) + g_score * 0.7)
    return round(raw, 1), (" + ".join(parts) if parts else "基础任务金币与经验奖励")
