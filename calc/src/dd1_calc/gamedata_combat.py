"""Combat entity, skill, effect, buff, trinket, and quirk models for gamedata.json."""

from __future__ import annotations

from typing import Any

from pydantic import ConfigDict, Field

from dd1_calc.gamedata_world import _GDModel


class Resistances(_GDModel):
    stun: float = 0.30
    poison: float = 0.30
    bleed: float = 0.30
    disease: float = 0.30
    move_resist: float = 0.30
    debuff: float = 0.30
    death_blow: float = 0.67
    trap: float = 0.20


class HeroWeaponRank(_GDModel):
    rank: int = 0
    name: str = ""
    atk: float = 0.0
    dmg_min: int = 5
    dmg_max: int = 10
    crit: float = 0.03
    spd: int = 3


class HeroArmourRank(_GDModel):
    rank: int = 0
    name: str = ""
    def_: float = Field(default=0.05, alias="def")
    prot: float = 0.0
    hp: int = 24
    spd: int = 0

    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class CombatSkillLevel(_GDModel):
    id: str = ""
    level: int = 0
    skill_type: str = "melee"
    atk: float = 0.85
    dmg_mod: float = 0.0
    crit_mod: float = 0.0
    heal_min: int | None = None
    heal_max: int | None = None
    launch_ranks: list[int] = Field(default_factory=lambda: [1, 2])
    target_spec: str = "12"
    move_back: int = 0
    move_forward: int = 0
    is_crit_valid: bool = True
    is_stall_invalidating: bool | None = None
    per_battle_limit: int | None = None
    valid_modes: list[str] = Field(default_factory=list)
    ignore_protection: bool = False
    ignore_guard: bool = False
    ignore_stealth: bool = False
    self_target_valid: bool = False
    is_continue_turn: bool = False
    effects: list[str] = Field(default_factory=list)


class HeroClassDef(_GDModel):
    id: str = ""
    id_index: int = 0
    resistances: Resistances = Field(default_factory=Resistances)
    crit_effects: list[str] = Field(default_factory=list)
    weapons: list[HeroWeaponRank] = Field(default_factory=list)
    armours: list[HeroArmourRank] = Field(default_factory=list)
    combat_skills: dict[str, list[CombatSkillLevel]] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)
    extra_stack_limit: int | None = None
    extra_battle_loot: str | None = None
    extra_curio_loot: str | None = None


class MonsterSkillDef(_GDModel):
    id: str = ""
    skill_type: str = "melee"
    atk: float = 0.80
    dmg_min: int = 3
    dmg_max: int = 6
    crit: float = 0.05
    launch_ranks: list[int] = Field(default_factory=list)
    target_spec: str = ""
    effects: list[str] = Field(default_factory=list)


class MonsterVariantDef(_GDModel):
    id: str = ""
    base_class: str = ""
    size: int = 1
    enemy_types: list[str] = Field(default_factory=list)
    hp: int = 15
    def_: float = Field(default=0.10, alias="def")
    prot: float = 0.0
    spd: int = 5
    resistances: Resistances = Field(default_factory=Resistances)
    turns_per_round: int = 1
    monster_brain_id: str = ""
    skills: list[MonsterSkillDef] = Field(default_factory=list)
    spawn_effects: list[str] = Field(default_factory=list)
    loot_code: str = ""
    loot_count: int = 0

    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class MonsterBrainDef(_GDModel):
    id: str = ""
    skill_cooldowns: dict[str, int] = Field(default_factory=dict)
    skill_selection_desires: list[Any] = Field(default_factory=list)
    target_selection_desires: list[Any] = Field(default_factory=list)


class EffectDef(_GDModel):
    name: str = ""
    target: str = ""
    chance: float = 1.0
    duration: int | None = None
    stress_amount: float | None = None
    stress_heal: float | None = None
    dot_poison: int | None = None
    dot_bleed: int | None = None
    stun: bool | None = None
    heal: int | None = None
    push: int | None = None
    pull: int | None = None
    cure: bool = False
    cure_bleed: bool = False
    cure_poison: bool = False
    guard: bool = False
    swap_source_and_target: bool = False
    clearguarded: bool = False
    riposte: bool = False
    stealth: bool = False
    unstealth: bool = False
    tag: bool = False
    torch_delta: int | None = None
    on_hit: bool | None = None
    on_miss: bool | None = None
    buff_ids: list[str] = Field(default_factory=list)
    # Promoted combat keys (EXTRACTOR_FORMAT_VERSION = 3, WAVE2_DESIGN.md §4.3).
    key_status: str | None = None
    monster_type: str | None = None
    damage_low_multiply: float | None = None
    damage_high_multiply: float | None = None
    untag: bool = False
    unstun: bool = False
    clear_debuff: bool = False
    clear_guarding: bool = False
    shuffle_target: bool = False
    shuffle_party: bool = False
    dot_stress: int | None = None
    clear_dot_stress: bool = False
    buff_type: str | None = None
    buff_amount: float | None = None
    buff_duration_type: str | None = None
    set_mode: str | None = None
    performer_rank_target: bool = False
    capture: bool = False
    control: int | None = None
    kill_enemy_types: str | None = None
    combat_stat_buff: bool = False
    curio_result_type: str | None = None
    disease: str | None = None
    summon_monsters: list[str] = Field(default_factory=list)
    stat_deltas: dict[str, float] = Field(default_factory=dict)
    raw_fields: dict[str, Any] = Field(default_factory=dict)


class BuffDef(_GDModel):
    id: str = ""
    stat_type: str = ""
    stat_sub_type: str = ""
    amount: float = 0.0
    rule_type: str = "always"
    is_false_rule: bool = False
    rule_float: float = 0.0
    rule_string: str = ""


class TrinketDef(_GDModel):
    id: str = ""
    rarity: str = "common"
    price: int = 0
    limit: int = 0
    origin_dungeon: str = ""
    hero_class_requirements: list[str] = Field(default_factory=list)
    buffs: list[str] = Field(default_factory=list)
    # Wave 3 extension slot for trinket pair set identifier.
    set_id: str | None = None


class TrinketRarityDef(_GDModel):
    id: str = ""
    award_category: str = ""


class QuirkDef(_GDModel):
    id: str = ""
    is_positive: bool = False
    is_disease: bool = False
    classification: str = ""
    curio_tag: str = ""
    curio_tag_chance: float = 0.0
    keep_loot: bool = False
    buffs: list[str] = Field(default_factory=list)
    incompatible_quirks: list[str] = Field(default_factory=list)
