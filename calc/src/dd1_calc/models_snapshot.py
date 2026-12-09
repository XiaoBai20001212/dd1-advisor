"""Pydantic v2 save-snapshot and request contract models (`SCHEMA_VERSION = 2`)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from dd1_calc.models_constraints import ScenarioConstraints

SCHEMA_VERSION: int = 2
RiskMode = Literal["steady", "balanced", "bold"]


class _ContractModel(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Wallet(_ContractModel):
    gold: int = 0
    bust: int = 0
    portrait: int = 0
    deed: int = 0
    crest: int = 0
    # Wave 3 extension slot for DLC currencies (e.g. shards, blueprints).
    extra_currencies: dict[str, int] = Field(default_factory=dict)


class BuildingSnapshot(_ContractModel):
    id: str
    name_zh: str = ""
    unlocked: bool = False
    unlock_hint: str = ""
    upgrades: dict[str, int] = Field(default_factory=dict)


class HeroQuirk(_ContractModel):
    id: str
    name_zh: str = ""
    is_positive: bool = False
    is_disease: bool = False
    is_locked: bool = False
    is_new: bool = False


class HeroSnapshot(_ContractModel):
    guid: int
    name: str
    hero_class: str
    class_name_zh: str = ""
    resolve_level: int = 0
    resolve_xp: int = 0
    xp_to_next: int = 0
    status: str = "available"
    building_name: str = ""
    activity_id: str = ""
    hp: float = 20.0
    base_max_hp: float = 0.0
    max_hp: float = 20.0
    stress: float = 0.0
    weapon_rank: int = 0
    armour_rank: int = 0
    dd_quests_completed: int = 0
    affliction_type_id: str | None = None
    virtue_type_id: str | None = None
    unlocked_combat_skills: list[str] = Field(default_factory=list)
    combat_skill_levels: dict[str, int] = Field(default_factory=dict)
    selected_combat_skills: list[str] = Field(default_factory=list)
    unlocked_camping_skills: list[str] = Field(default_factory=list)
    selected_camping_skills: list[str] = Field(default_factory=list)
    trinkets: list[str] = Field(default_factory=list)
    quirks: list[HeroQuirk] = Field(default_factory=list)

    def is_living(self) -> bool:
        """Whether hero is alive and active in roster (excludes dead/missing/gone/inactive)."""
        return self.status.lower() not in ("dead", "missing", "gone", "inactive")

    def is_afflicted(self) -> bool:
        """Whether hero currently carries an active affliction (persists below 100 stress until cured)."""
        aff = (self.affliction_type_id or "").strip().lower()
        return bool(aff) and aff != "nothing"


class StorageTrinket(_ContractModel):
    id: str
    name_zh: str = ""
    rarity: str = ""
    count: int = 1


class NomadTrinket(_ContractModel):
    id: str
    name_zh: str = ""
    rarity: str = ""
    price: int = 0


class QuestRewards(_ContractModel):
    gold: int = 0
    heirlooms: dict[str, int] = Field(default_factory=dict)
    trinkets: list[str] = Field(default_factory=list)


class QuestSnapshot(_ContractModel):
    index: int
    id: str
    is_plot_quest: bool = False
    dungeon: str
    dungeon_name_zh: str = ""
    quest_type: str = "cleanse"
    difficulty: int = 1
    length: int = 1
    goal_ids: list[str] = Field(default_factory=list)
    resolve_xp: int = 0
    rewards: QuestRewards = Field(default_factory=QuestRewards)


class TownEventRef(_ContractModel):
    id: str
    name_zh: str = ""


class UnknownFieldNote(_ContractModel):
    source_file: str = ""
    path: str = ""
    detail: str = ""


class SaveSnapshot(_ContractModel):
    estate_name: str = ""
    game_mode: str = "base"
    week: int = 1
    in_raid: bool = False
    total_quests_finished: int = 0
    enabled_dlcs: list[str] = Field(default_factory=list)
    installed_dlcs: list[str] = Field(default_factory=list)
    wallet: Wallet = Field(default_factory=Wallet)
    dungeon_levels: dict[str, int] = Field(default_factory=dict)
    buildings: list[BuildingSnapshot] = Field(default_factory=list)
    roster: list[HeroSnapshot] = Field(default_factory=list)
    stage_coach_recruits: list[HeroSnapshot] = Field(default_factory=list)
    trinket_storage: list[StorageTrinket] = Field(default_factory=list)
    nomad_wagon_trinkets: list[NomadTrinket] = Field(default_factory=list)
    quests: list[QuestSnapshot] = Field(default_factory=list)
    town_event: TownEventRef | None = None
    active_free_upgrade_tags: list[str] = Field(default_factory=list)
    # Wave 3 extension slots (optional defaults, lossless with v1/v2 snapshots).
    estate_items: dict[str, int] = Field(default_factory=dict)
    raid_live: Any | None = None
    unknown_fields: list[UnknownFieldNote] = Field(default_factory=list)


class HistoryPoint(_ContractModel):
    week: int
    gold: int = 0
    heirlooms: dict[str, int] = Field(default_factory=dict)
    roster_count: int = 0
    avg_stress: float = 0.0
    deaths: int = 0


class CalcRequest(_ContractModel):
    schema_version: Literal[2] = 2
    seed: int = 0
    risk_mode: RiskMode = "balanced"
    gamedata_path: str = ""
    snapshot: SaveSnapshot
    history: list[HistoryPoint] = Field(default_factory=list)
    constraints: ScenarioConstraints | None = None
