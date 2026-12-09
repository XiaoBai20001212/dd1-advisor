"""Single-source dual-track hero quirk highlight ranker (replaces legacy Rust quirk_rank.rs)."""

from __future__ import annotations

from dd1_calc.gamedata import GameData
from dd1_calc.models import HeroQuirk, HeroSnapshot, QuirkHighlight, SaveSnapshot
from dd1_calc.scoring import score_quirk


def _rank_positive_quirk(
    quirk: HeroQuirk, hero: HeroSnapshot, gamedata: GameData
) -> tuple[float, QuirkHighlight]:
    qs, _, _ = score_quirk(
        quirk, gamedata, hero_stress=hero.stress, is_healer=None, hero_class=hero.hero_class
    )
    rank_val = qs + (1.5 if quirk.is_locked else 0.0)
    tier = "core" if qs >= 5.0 else ("useful" if qs >= 2.5 else "normal")
    name_zh = quirk.name_zh or gamedata.tr(f"str_quirk_name_{quirk.id}", quirk.id)
    return rank_val, QuirkHighlight(
        quirk_id=quirk.id,
        name_zh=name_zh,
        track="positive",
        tier=tier,
        is_locked=quirk.is_locked,
        is_disease=False,
    )


def _rank_negative_quirk(
    quirk: HeroQuirk, hero: HeroSnapshot, gamedata: GameData
) -> tuple[float, QuirkHighlight]:
    qs, _, _ = score_quirk(
        quirk, gamedata, hero_stress=hero.stress, is_healer=None, hero_class=hero.hero_class
    )
    qdef = gamedata.quirks.get(quirk.id)
    town_only = bool(
        qdef and not qdef.buffs and not qdef.keep_loot and not qdef.curio_tag and not quirk.is_disease
    )
    danger = 1.0 if (town_only and not quirk.is_locked) else max(0.0, -qs)
    if qdef and qdef.keep_loot:
        danger += 25.0
    elif qdef and qdef.curio_tag:
        danger += 12.0
    if quirk.is_disease:
        danger += 8.0
    if quirk.is_locked:
        danger += 5.0
    is_critical = (
        bool(qdef and (qdef.keep_loot or qdef.curio_tag))
        or quirk.is_disease
        or quirk.is_locked
        or (-qs >= 5.0 and not town_only)
    )
    tier = "critical" if is_critical else ("high" if (not town_only and -qs >= 2.0) else "normal")
    name_zh = quirk.name_zh or gamedata.tr(f"str_quirk_name_{quirk.id}", quirk.id)
    return danger, QuirkHighlight(
        quirk_id=quirk.id,
        name_zh=name_zh,
        track="negative",
        tier=tier,
        is_locked=quirk.is_locked,
        is_disease=quirk.is_disease,
    )


def _select_dual_track_highlights(
    hero: HeroSnapshot, gamedata: GameData
) -> list[QuirkHighlight]:
    pos_ranked = sorted(
        (
            _rank_positive_quirk(q, hero, gamedata)
            for q in hero.quirks
            if (not q.is_disease) and q.is_positive
        ),
        key=lambda pair: (-pair[0], pair[1].quirk_id),
    )
    neg_ranked = sorted(
        (
            _rank_negative_quirk(q, hero, gamedata)
            for q in hero.quirks
            if q.is_disease or (not q.is_positive)
        ),
        key=lambda pair: (-pair[0], pair[1].quirk_id),
    )
    if pos_ranked and neg_ranked:
        return [pos_ranked[0][1], neg_ranked[0][1]]
    if pos_ranked:
        return [pair[1] for pair in pos_ranked[:2]]
    if neg_ranked:
        return [pair[1] for pair in neg_ranked[:2]]
    return []


def build_hero_quirk_highlights(
    snapshot: SaveSnapshot, gamedata: GameData
) -> dict[int, list[QuirkHighlight]]:
    """Build single-source dual-track quirk highlights (<= 2 per hero)."""
    heroes_by_guid: dict[int, HeroSnapshot] = {}
    for hero in (*snapshot.roster, *snapshot.stage_coach_recruits):
        heroes_by_guid.setdefault(hero.guid, hero)
    return {
        guid: _select_dual_track_highlights(heroes_by_guid[guid], gamedata)
        for guid in sorted(heroes_by_guid)
    }
