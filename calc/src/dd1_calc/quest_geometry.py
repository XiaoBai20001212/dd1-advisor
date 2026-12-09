"""Shared read-only quest geometry constants and dungeon-to-curio region mapping."""

from __future__ import annotations

from dataclasses import dataclass

__all__ = [
    "DUNGEON_TO_CURIO_REGION",
    "QUEST_GEOMETRY_BY_LENGTH",
    "QuestGeometry",
    "curio_region_for_dungeon",
    "geometry_for_length",
]


@dataclass(frozen=True, slots=True)
class QuestGeometry:
    """Expected encounter, curio, and corridor counts for a quest length tier."""

    battles: int
    curios: int
    corridors: int


QUEST_GEOMETRY_BY_LENGTH: dict[int, QuestGeometry] = {
    1: QuestGeometry(battles=4, curios=4, corridors=7),
    2: QuestGeometry(battles=6, curios=7, corridors=12),
    3: QuestGeometry(battles=8, curios=10, corridors=16),
    4: QuestGeometry(battles=10, curios=4, corridors=10),
}

DUNGEON_TO_CURIO_REGION: dict[str, str] = {
    "crypts": "Ruins",
    "warrens": "Warrens",
    "weald": "Weald",
    "cove": "Cove",
    "darkestdungeon": "DarkestDungeon",
}


def geometry_for_length(length: int) -> QuestGeometry:
    """Return the shared quest geometry clamped to DD1 length range 1-4."""
    clamped = max(1, min(4, int(length)))
    return QUEST_GEOMETRY_BY_LENGTH[clamped]


def curio_region_for_dungeon(dungeon: str) -> str:
    """Map internal dungeon ID to curio region name without falling back to Ruins."""
    cleaned = dungeon.strip()
    mapped = DUNGEON_TO_CURIO_REGION.get(cleaned.lower())
    if mapped is not None:
        return mapped
    return cleaned.title()
