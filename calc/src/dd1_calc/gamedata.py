"""Tolerant loader, root GameData model, and query helpers for normalized gamedata.json."""

from __future__ import annotations

import functools
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

from pydantic import Field, PrivateAttr

from dd1_calc.gamedata_combat import (
    BuffDef as BuffDef,
    CombatSkillLevel as CombatSkillLevel,
    EffectDef as EffectDef,
    HeroArmourRank as HeroArmourRank,
    HeroClassDef as HeroClassDef,
    HeroWeaponRank as HeroWeaponRank,
    MonsterBrainDef as MonsterBrainDef,
    MonsterSkillDef as MonsterSkillDef,
    MonsterVariantDef as MonsterVariantDef,
    QuirkDef as QuirkDef,
    Resistances as Resistances,
    TrinketDef as TrinketDef,
    TrinketRarityDef as TrinketRarityDef,
)
from dd1_calc.gamedata_world import (
    BuildingDef as BuildingDef,
    CampingEffectDef as CampingEffectDef,
    CampingSkillDef as CampingSkillDef,
    CurioDef as CurioDef,
    CurioItemInteraction as CurioItemInteraction,
    CurioOutcome as CurioOutcome,
    CurioRecommendation as CurioRecommendation,
    CurioResultEntry as CurioResultEntry,
    DarknessBonusDef as DarknessBonusDef,
    HeirloomExchangeRate as HeirloomExchangeRate,
    ItemAmount as ItemAmount,
    LootEntryDef as LootEntryDef,
    LootTableDef as LootTableDef,
    ProgressionData as ProgressionData,
    ProvisionRulesData as ProvisionRulesData,
    SupplyItemDef as SupplyItemDef,
    TownEventDef as TownEventDef,
    UpgradePrerequisite as UpgradePrerequisite,
    UpgradeTierDef as UpgradeTierDef,
    UpgradeTreeDef as UpgradeTreeDef,
    _GDModel as _GDModel,
)


class DlcInfo(_GDModel):
    id: str = ""
    dir_name: str = ""
    installed: bool = False


class EngineConstants(_GDModel):
    single_heal_crit_chance: float = 0.12
    aoe_heal_crit_chance: float = 0.05
    heal_crit_multiplier: float = 2.0
    death_blow_resist_cap: float = 0.87
    heart_attack_stress_threshold: float = 200.0
    heart_attack_post_stress: float = 170.0


class TorchBracket(_GDModel):
    id: str = ""
    min_torch: int = 0
    max_torch: int = 0
    modifiers: dict[str, Any] = Field(default_factory=dict)


class RulesData(_GDModel):
    cutoff_always_miss: float = 0.0
    cutoff_always_hit: float = 0.95
    initiative_base: int = 8
    player_crit_multiplier: float = 1.5
    monster_crit_multiplier: float = 1.5
    quirk_negative_locked_after_turn_count: int = 2
    quirk_chance_to_lock_negative: float = 0.25
    torch_brackets: list[TorchBracket] = Field(default_factory=list)
    engine_constants: EngineConstants = Field(default_factory=EngineConstants)
    raw_rules: dict[str, Any] = Field(default_factory=dict)


class ModeOverrideData(_GDModel):
    mode_id: str = ""
    rules_patch: dict[str, Any] = Field(default_factory=dict)
    quest_restriction_patch: list[int] | None = None
    roster_sizes: list[int] = Field(default_factory=list)
    building_upgrades_patch: dict[str, UpgradeTreeDef] = Field(default_factory=dict)
    hero_upgrades_patch: dict[str, UpgradeTreeDef] = Field(default_factory=dict)
    extra: dict[str, Any] = Field(default_factory=dict)


NGP_MODE_ALIASES: frozenset[str] = frozenset({"new_game_plus", "bloodmoon", "stygian", "ngp"})
T = TypeVar("T")


class GameData(_GDModel):
    schema_version: int = 2
    game_fingerprint: str = ""
    extracted_at: str = ""
    installed_dlcs: list[DlcInfo] = Field(default_factory=list)
    rules: RulesData = Field(default_factory=RulesData)
    mode_overrides: dict[str, ModeOverrideData] = Field(default_factory=dict)
    heroes: dict[str, HeroClassDef] = Field(default_factory=dict)
    monsters: dict[str, MonsterVariantDef] = Field(default_factory=dict)
    monster_brains: dict[str, MonsterBrainDef] = Field(default_factory=dict)
    effects: dict[str, EffectDef] = Field(default_factory=dict)
    buffs: dict[str, BuffDef] = Field(default_factory=dict)
    trinkets: dict[str, TrinketDef] = Field(default_factory=dict)
    trinket_rarities: dict[str, TrinketRarityDef] = Field(default_factory=dict)
    quirks: dict[str, QuirkDef] = Field(default_factory=dict)
    curios: dict[str, CurioDef] = Field(default_factory=dict)
    supplies: dict[str, SupplyItemDef] = Field(default_factory=dict)
    provisions: ProvisionRulesData = Field(default_factory=ProvisionRulesData)
    loot_tables: list[LootTableDef] = Field(default_factory=list)
    darkness_bonuses: dict[str, list[DarknessBonusDef]] = Field(default_factory=dict)
    buildings: dict[str, BuildingDef] = Field(default_factory=dict)
    building_upgrades: dict[str, UpgradeTreeDef] = Field(default_factory=dict)
    hero_upgrades: dict[str, UpgradeTreeDef] = Field(default_factory=dict)
    heirloom_exchanges: list[HeirloomExchangeRate] = Field(default_factory=list)
    camping_skills: dict[str, CampingSkillDef] = Field(default_factory=dict)
    town_events: dict[str, TownEventDef] = Field(default_factory=dict)
    progression: ProgressionData = Field(default_factory=ProgressionData)
    localization_zh: dict[str, list[str]] = Field(default_factory=dict)
    _runtime_cache: dict[Any, Any] = PrivateAttr(default_factory=dict)

    def cached(self, key: Any, factory: Callable[[], T]) -> T:
        """Return an instance-scoped cached derived value, computing via factory on miss."""
        cache = self._runtime_cache
        if key in cache:
            return cache[key]
        value = factory()
        cache[key] = value
        return value

    def clear_runtime_cache(self) -> None:
        """Clear all instance-scoped derived caches held by this GameData."""
        self._runtime_cache.clear()

    def model_copy(
        self,
        *,
        update: Mapping[str, Any] | None = None,
        deep: bool = False,
    ) -> GameData:
        saved = self._runtime_cache
        self._runtime_cache = {}
        try:
            copied = super().model_copy(update=update, deep=deep)
        finally:
            self._runtime_cache = saved
        copied._runtime_cache = {}
        return copied

    def __copy__(self) -> GameData:
        copied = super().__copy__()
        copied._runtime_cache = {}
        return copied

    def __deepcopy__(self, memo: dict[int, Any] | None = None) -> GameData:
        saved = self._runtime_cache
        self._runtime_cache = {}
        try:
            copied = super().__deepcopy__(memo)
        finally:
            self._runtime_cache = saved
        copied._runtime_cache = {}
        return copied

    def tr(self, key: str, fallback: str = "") -> str:
        """Look up cleaned Simplified Chinese text from localization_zh."""
        entries = self.localization_zh.get(key)
        if entries:
            for item in entries:
                if item:
                    return item
        return fallback or key

    def mode_override(self, game_mode: str) -> ModeOverrideData | None:
        """Return ModeOverrideData for game_mode, aliasing bloodmoon/stygian/ngp to new_game_plus."""
        mode_key = game_mode.lower().strip()
        override = self.mode_overrides.get(mode_key)
        if override is None and mode_key in NGP_MODE_ALIASES:
            override = self.mode_overrides.get("new_game_plus")
        return override

    def effective_building_upgrade(
        self, tree_id: str, game_mode: str = "base"
    ) -> UpgradeTreeDef | None:
        """Return building upgrade tree honoring mode_overrides.building_upgrades_patch."""
        override = self.mode_override(game_mode)
        if override and tree_id in override.building_upgrades_patch:
            return override.building_upgrades_patch[tree_id]
        return self.building_upgrades.get(tree_id)

    def effective_hero_upgrade(
        self, tree_id: str, game_mode: str = "base"
    ) -> UpgradeTreeDef | None:
        """Return hero upgrade tree honoring mode_overrides.hero_upgrades_patch."""
        override = self.mode_override(game_mode)
        if override and tree_id in override.hero_upgrades_patch:
            return override.hero_upgrades_patch[tree_id]
        return self.hero_upgrades.get(tree_id)

    def resolve_level_cap(self, difficulty: int, game_mode: str) -> int:
        """Return max allowed hero resolve_level for a quest difficulty & mode."""
        table = self.progression.quest_resolve_level_thresholds or [2, 2, 3, 4, 5, 99, 99]
        mode_key = game_mode.lower().strip()
        override = self.mode_override(mode_key)
        if override and override.quest_restriction_patch:
            table = override.quest_restriction_patch
        elif mode_key == "radiant":
            table = [4, 4, 4, 6, 99, 99, 99]
        idx = max(0, min(difficulty, len(table) - 1))
        return int(table[idx])

    def activity_cost_multiplier(self, resolve_level: int, game_mode: str = "base") -> float:
        """Return Hamlet activity cost multiplier for hero's resolve level and game mode."""
        mode_key = game_mode.lower().strip()
        override = self.mode_override(mode_key)
        table: list[float] | None = None
        if override is not None:
            raw_tbl = override.extra.get("hero_activity_cost_multiplier_table")
            if isinstance(raw_tbl, list) and raw_tbl:
                table = [float(x) for x in raw_tbl]

        if not table:
            if mode_key == "radiant":
                table = [1.0, 1.0, 1.0, 1.375, 1.375, 1.75, 1.75]
            elif mode_key in NGP_MODE_ALIASES:
                table = [1.0, 1.0, 1.0, 1.5, 1.5, 2.0, 2.0]
            else:
                table = self.progression.hero_activity_cost_multiplier_table or [
                    1.0, 1.0, 1.0, 1.4, 1.4, 1.8, 1.8,
                ]
        idx = max(0, min(resolve_level, len(table) - 1))
        return float(table[idx])


STANDARD_ROSTER_SIZE_BY_TIER: tuple[int, ...] = (9, 12, 16, 20, 24, 28)
RADIANT_ROSTER_SIZE_BY_TIER: tuple[int, ...] = (9, 12, 16, 21, 25, 30)


def roster_size_tiers(
    game_mode: str = "base", gamedata: GameData | None = None
) -> tuple[int, ...]:
    """Return Stage Coach roster capacity tiers for the given game mode."""
    mode_key = game_mode.lower().strip()
    if gamedata is not None:
        override = gamedata.mode_override(mode_key)
        if override and override.roster_sizes:
            return tuple(int(x) for x in override.roster_sizes)
    return (
        RADIANT_ROSTER_SIZE_BY_TIER
        if mode_key == "radiant"
        else STANDARD_ROSTER_SIZE_BY_TIER
    )


@dataclass(frozen=True)
class TargetSpec:
    is_friendly: bool
    is_self: bool
    is_aoe: bool
    ranks: tuple[int, ...]
    is_random: bool = False


@functools.lru_cache(maxsize=256)
def parse_target_spec(spec: str) -> TargetSpec:
    """Parse DD1 .target syntax (e.g. '12', '~12', '?1234', '@1234', '@~1234', '')."""
    clean = (spec or "").strip()
    if not clean:
        return TargetSpec(
            is_friendly=True, is_self=True, is_aoe=False, ranks=(), is_random=False
        )
    is_friendly = "@" in clean
    is_aoe = "~" in clean
    is_random = "?" in clean
    digits = tuple(sorted({int(ch) for ch in re.findall(r"[1-4]", clean)}))
    return TargetSpec(
        is_friendly=is_friendly,
        is_self=False,
        is_aoe=is_aoe,
        ranks=digits,
        is_random=is_random,
    )


def load_gamedata(path_str: str) -> tuple[GameData, list[str]]:
    """Load gamedata.json tolerantly, returning (GameData, warnings)."""
    warnings: list[str] = []
    if not path_str:
        warnings.append("未提供 gamedata_path，使用内置基础规则与默认值进行计算。")
        return GameData(), warnings
    path = Path(path_str)
    if not path.is_file():
        warnings.append(f"静态真值库文件不存在（{path_str}），已降级使用基础默认数据。")
        return GameData(), warnings
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return GameData.model_validate(raw), warnings
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"读取静态真值库失败（{exc}），已降级使用基础默认数据。")
        return GameData(), warnings
