"""World, town, curio, loot, camping, and progression models for normalized gamedata.json."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class _GDModel(BaseModel):
    model_config = ConfigDict(extra="ignore")


class CurioResultEntry(_GDModel):
    value: str = ""
    weight_or_draws: float = 0.0


class CurioOutcome(_GDModel):
    result_type: str = ""
    weight: float = 0.0
    chance: float = 0.0
    results: list[CurioResultEntry] = Field(default_factory=list)


class CurioItemInteraction(_GDModel):
    item_id: str = ""
    result_type: str = ""
    results: list[CurioResultEntry] = Field(default_factory=list)
    tracker_id: str = ""
    description: str = ""
    notes: str = ""


class CurioRecommendation(_GDModel):
    item_id: str = ""
    item_name_zh: str = ""
    effect_summary: str = ""


class CurioDef(_GDModel):
    id: str = ""
    display_name: str = ""
    name_zh: str = ""
    region: str = ""
    tags: list[str] = Field(default_factory=list)
    barehand_outcomes: list[CurioOutcome] = Field(default_factory=list)
    item_interactions: list[CurioItemInteraction] = Field(default_factory=list)
    recommended_interactions: list[CurioRecommendation] = Field(default_factory=list)
    barehand_risk: str = ""
    barehand_summary: str = ""
    warnings: list[str] = Field(default_factory=list)


class DarknessBonusDef(_GDModel):
    darkness: int = 0
    chance: float = 0.0
    codes: list[str] = Field(default_factory=list)


class SupplyItemDef(_GDModel):
    id: str = ""
    item_type: str = "supply"
    base_stack_limit: int = 6
    purchase_gold_value: int = 0
    sell_gold_value: int = 0


class ItemAmount(_GDModel):
    item_type: str = "supply"
    id: str = ""
    amount: int = 0


class ProvisionRulesData(_GDModel):
    starting_by_length: list[list[ItemAmount]] = Field(default_factory=list)
    hero_class_starting_items: dict[str, list[ItemAmount]] = Field(default_factory=dict)
    store_limits_by_length: list[list[ItemAmount]] = Field(default_factory=list)
    minimum_food_by_length: list[int] = Field(default_factory=list)


class LootEntryDef(_GDModel):
    entry_type: str = ""
    chances: float = 0.0
    data: dict[str, Any] = Field(default_factory=dict)


class LootTableDef(_GDModel):
    id: str = ""
    difficulty: int = 0
    dungeon: str = ""
    entries: list[LootEntryDef] = Field(default_factory=list)


class BuildingDef(_GDModel):
    id: str = ""
    required_quests_finished: int = 0
    required_highest_dungeon_level: int = 0
    raw_data: Any = None


class UpgradePrerequisite(_GDModel):
    tree_id: str = ""
    requirement_code: str = ""


class UpgradeTierDef(_GDModel):
    code: str = ""
    costs: dict[str, int] = Field(default_factory=dict)
    prerequisites: list[UpgradePrerequisite] = Field(default_factory=list)


class UpgradeTreeDef(_GDModel):
    id: str = ""
    is_instanced: bool = False
    tags: list[str] = Field(default_factory=list)
    tiers: list[UpgradeTierDef] = Field(default_factory=list)


class HeirloomExchangeRate(_GDModel):
    from_type: str = ""
    from_amount: int = 0
    to_type: str = ""
    to_amount: int = 0


class CampingEffectDef(_GDModel):
    selection: str = ""
    effect_type: str = ""
    sub_type: str = ""
    amount: float = 0.0
    chance: float = 1.0
    requirements: list[str] = Field(default_factory=list)


class CampingSkillDef(_GDModel):
    id: str = ""
    cost: int = 2
    use_limit: int = 1
    prevents_ambush: bool = False
    hero_classes: list[str] = Field(default_factory=list)
    unlock_gold_cost: int = 1000
    effects: list[CampingEffectDef] = Field(default_factory=list)


class TownEventDef(_GDModel):
    id: str = ""
    tone: str = ""
    minimum_week: int = 0
    dead_heroes: int = 0
    hero_level_counts: list[Any] = Field(default_factory=list)
    data: list[Any] = Field(default_factory=list)


class ProgressionData(_GDModel):
    quest_completion_xp_table: list[int] = Field(default_factory=list)
    dungeon_level_threshold_table: list[int] = Field(default_factory=list)
    resolve_level_thresholds: list[int] = Field(default_factory=list)
    idle_hero_stress_heal: float = 5.0
    hero_activity_cost_multiplier_table: list[float] = Field(
        default_factory=lambda: [1.0, 1.0, 1.0, 1.4, 1.4, 1.8, 1.8]
    )
    quest_resolve_level_thresholds: list[int] = Field(
        default_factory=lambda: [2, 2, 3, 4, 5, 99, 99]
    )
