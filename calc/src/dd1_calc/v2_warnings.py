"""Structured v2 warning aggregation, deduplication, and campaign-level risk checks."""

from __future__ import annotations

from dd1_calc.econ_valuation import compute_campaign_deadline_state
from dd1_calc.gamedata import GameData
from dd1_calc.models import QuestRecommendation, SaveSnapshot, WarningItem
from dd1_calc.roster_rules import affliction_name_zh

_SEVERITY_ORDER: dict[str, int] = {"danger": 0, "warn": 1, "info": 2}
_RELIEF_BUILDINGS: frozenset[str] = frozenset({"abbey", "tavern"})


def _untreated_afflicted_warnings(
    snapshot: SaveSnapshot,
    recommendations: list[QuestRecommendation],
    gamedata: GameData,
) -> list[WarningItem]:
    if snapshot.in_raid:
        return []
    starter_guids = {m.hero_guid for m in recommendations[0].party} if recommendations else set()
    untreated = [
        h
        for h in sorted(snapshot.roster, key=lambda hero: hero.guid)
        if h.is_living()
        and h.is_afflicted()
        and h.guid not in starter_guids
        and not (
            h.status.lower() == "staffed"
            and h.building_name.strip().lower() in _RELIEF_BUILDINGS
        )
    ]
    if not untreated:
        return []
    aff_desc = "、".join(
        f"{h.name}({affliction_name_zh(h.affliction_type_id, gamedata)}，压{h.stress:.0f})"
        for h in untreated
    )
    return [
        WarningItem(
            severity="danger",
            code="HERO_AFFLICTED",
            message=(
                f"折磨英雄待休整警示：{aff_desc} 尚未送入教堂/酒馆休整，"
                "请尽快安排休整 1 周即可 100% 解除折磨（切勿带折磨出征）。"
            ),
        )
    ]


def _level_cliff_warnings(
    snapshot: SaveSnapshot,
    recommendations: list[QuestRecommendation],
    existing_codes: set[str],
) -> list[WarningItem]:
    if "LEVEL_CLIFF_RISK" in existing_codes or snapshot.game_mode.lower().strip() == "radiant" or not recommendations:
        return []
    top1 = recommendations[0]
    quest = next((q for q in snapshot.quests if q.index == top1.quest_index), None)
    if quest is None or quest.resolve_xp <= 0:
        return []
    living = [h for h in snapshot.roster if h.is_living()]
    low_lv = sum(1 for h in living if h.resolve_level <= 2)
    starters = {m.hero_guid for m in top1.party}
    crossing = [
        h.name
        for h in living
        if h.guid in starters and h.resolve_level == 2 and 0 < h.xp_to_next <= quest.resolve_xp
    ]
    if not crossing or low_lv > 5:
        return []
    return [
        WarningItem(
            severity="warn",
            code="LEVEL_CLIFF_RISK",
            message=(
                f"越级悬崖提示：本局完成后 {'、'.join(crossing)} 将升至 3 级（不再能进学徒本），"
                f"当前 2 级以下人手仅 {low_lv} 人。"
            ),
        )
    ]


def merge_structured_warnings(
    source_warnings: list[WarningItem],
    snapshot: SaveSnapshot,
    recommendations: list[QuestRecommendation],
    gamedata: GameData,
) -> list[WarningItem]:
    """Aggregate, enrich, deduplicate, and severity-sort structured v2 WarningItem entries."""
    items: list[WarningItem] = [
        WarningItem(
            severity="info",
            code="UNKNOWN_SAVE_FIELD",
            message=f"存档未知字段 [{u.source_file}] {u.path}：{u.detail}",
        )
        for u in snapshot.unknown_fields
    ]
    items.extend(source_warnings)
    existing_codes = {w.code for w in items}

    if "DEADLINE_RISK" not in existing_codes:
        _, _, _, dl_warns = compute_campaign_deadline_state(snapshot, gamedata)
        items.extend(dl_warns)
    items.extend(_untreated_afflicted_warnings(snapshot, recommendations, gamedata))
    items.extend(_level_cliff_warnings(snapshot, recommendations, existing_codes))

    deduped = list(dict.fromkeys((w.severity, w.code, w.message) for w in items))
    ordered = [WarningItem(severity=s, code=c, message=m) for s, c, m in deduped]
    ordered.sort(key=lambda w: _SEVERITY_ORDER.get(w.severity, 9))
    return ordered
