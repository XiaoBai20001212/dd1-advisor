"""Pydantic v2 weekly plan, physics metrics, and 14-variant checklist matcher models."""

from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import Field, model_validator

from dd1_calc.models_snapshot import _ContractModel


class WarningItem(_ContractModel):
    severity: str = "info"
    code: str = ""
    message: str = ""


class QuirkHighlight(_ContractModel):
    quirk_id: str = ""
    name_zh: str = ""
    track: str = "positive"
    tier: str = "normal"
    is_locked: bool = False
    is_disease: bool = False


class BudgetBreakdown(_ContractModel):
    skills_gear: int = 0
    sanitarium_stress: int = 0
    nomad_trinkets: int = 0
    provisions: int = 0


class DeferredAction(_ContractModel):
    action_id: str = ""
    title_zh: str = ""
    decision: str = ""
    plain_reason_zh: str = ""


class BudgetSummary(_ContractModel):
    starting_gold: int = 0
    planned_spend: int = 0
    remaining_gold: int = 0
    fiscal_stage: str = "balanced"
    fiscal_stage_zh: str = "平衡"
    cash_buffer_target: int = 0
    projected_net_cashflow: int = 0
    breakdown: BudgetBreakdown = Field(default_factory=BudgetBreakdown)
    deferred_or_skipped: list[DeferredAction] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_budget_balance(self) -> BudgetSummary:
        if self.planned_spend < 0:
            raise ValueError("planned_spend must be non-negative")
        if self.starting_gold >= 0 and self.planned_spend > self.starting_gold:
            raise ValueError("planned_spend must not exceed starting_gold")
        if self.remaining_gold != self.starting_gold - self.planned_spend:
            raise ValueError("remaining_gold must equal starting_gold - planned_spend")
        return self


class RecruitHeroMatcher(_ContractModel):
    kind: Literal["recruit_hero"] = "recruit_hero"
    guid: int


class BuildingUpgradeMatcher(_ContractModel):
    kind: Literal["building_upgrade"] = "building_upgrade"
    building: str
    tree: str
    min_level: int


class StressReliefMatcher(_ContractModel):
    kind: Literal["stress_relief"] = "stress_relief"
    guid: int
    expected_activity: str | None = None


class SanitariumTreatmentMatcher(_ContractModel):
    kind: Literal["sanitarium_treatment"] = "sanitarium_treatment"
    guid: int
    expected_activity: str | None = None


class DismissHeroMatcher(_ContractModel):
    kind: Literal["dismiss_hero"] = "dismiss_hero"
    guid: int


class EquipTrinketMatcher(_ContractModel):
    kind: Literal["equip_trinket"] = "equip_trinket"
    guid: int
    trinket_id: str


class UnlockSkillMatcher(_ContractModel):
    kind: Literal["unlock_skill"] = "unlock_skill"
    guid: int
    skill_id: str


class EmbarkQuestMatcher(_ContractModel):
    kind: Literal["embark_quest"] = "embark_quest"
    quest_id: str


class UpgradeWeaponMatcher(_ContractModel):
    kind: Literal["upgrade_weapon"] = "upgrade_weapon"
    guid: int
    min_rank: int


class UpgradeArmourMatcher(_ContractModel):
    kind: Literal["upgrade_armour"] = "upgrade_armour"
    guid: int
    min_rank: int


class UpgradeSkillMatcher(_ContractModel):
    kind: Literal["upgrade_skill"] = "upgrade_skill"
    guid: int
    skill_id: str
    min_level: int


class BuyNomadTrinketMatcher(_ContractModel):
    kind: Literal["buy_nomad_trinket"] = "buy_nomad_trinket"
    trinket_id: str
    min_owned_total: int


class ExchangeDependentUpgrade(_ContractModel):
    building: str
    tree: str
    min_level: int
    cost_to_type: int


class ExchangeHeirloomMatcher(_ContractModel):
    kind: Literal["exchange_heirloom"] = "exchange_heirloom"
    from_type: str
    to_type: str
    target_to_amount: int
    target_building: str | None = None
    target_tree: str | None = None
    min_level: int | None = None
    dependent_upgrades: list[ExchangeDependentUpgrade] = Field(default_factory=list)


class LockQuirkMatcher(_ContractModel):
    kind: Literal["lock_quirk"] = "lock_quirk"
    guid: int
    quirk_id: str
    expected_activity: str | None = None


ChecklistMatcher = Annotated[
    Union[
        RecruitHeroMatcher,
        BuildingUpgradeMatcher,
        StressReliefMatcher,
        SanitariumTreatmentMatcher,
        DismissHeroMatcher,
        EquipTrinketMatcher,
        UnlockSkillMatcher,
        EmbarkQuestMatcher,
        UpgradeWeaponMatcher,
        UpgradeArmourMatcher,
        UpgradeSkillMatcher,
        BuyNomadTrinketMatcher,
        ExchangeHeirloomMatcher,
        LockQuirkMatcher,
    ],
    Field(discriminator="kind"),
]


class ChecklistItem(_ContractModel):
    id: str
    action_id: str | None = None
    category: str
    priority: int
    title: str
    reason: str
    cost_gold: int = 0
    cost_heirlooms: dict[str, int] = Field(default_factory=dict)
    matcher: ChecklistMatcher
    completed: bool = False


class SkillPlanItem(_ContractModel):
    id: str
    name_zh: str
    already_unlocked: bool = True
    unlock_cost: int = 0


class TrinketRef(_ContractModel):
    id: str
    name_zh: str


class PartyMemberPlan(_ContractModel):
    position: int = Field(ge=1, le=4)
    hero_guid: int
    name: str
    hero_class: str
    class_name_zh: str
    is_recruit_from_coach: bool = False
    recommended_skills: list[SkillPlanItem] = Field(default_factory=list)
    recommended_trinkets: list[TrinketRef] = Field(default_factory=list)
    role_note: str = ""


class FreeHeroItem(_ContractModel):
    item_id: str
    name_zh: str
    qty: int
    source: str


class ProvisionItem(_ContractModel):
    item_id: str
    name_zh: str
    qty: int
    unit_price: int
    reason: str


class ProvisionPlan(_ContractModel):
    total_cost: int = 0
    items: list[ProvisionItem] = Field(default_factory=list)


class CurioItemTip(_ContractModel):
    curio_zh: str
    item_zh: str
    effect: str


class CurioBarehandTip(_ContractModel):
    curio_zh: str
    effect: str


class CurioAvoidTip(_ContractModel):
    curio_zh: str
    warning: str


class CurioCheatsheet(_ContractModel):
    must_use_item: list[CurioItemTip] = Field(default_factory=list)
    safe_barehand: list[CurioBarehandTip] = Field(default_factory=list)
    avoid: list[CurioAvoidTip] = Field(default_factory=list)


class ProvisionPlanSet(_ContractModel):
    free_from_heroes: list[FreeHeroItem] = Field(default_factory=list)
    steady_plan: ProvisionPlan = Field(default_factory=ProvisionPlan)
    budget_plan: ProvisionPlan = Field(default_factory=ProvisionPlan)
    curio_cheatsheet: CurioCheatsheet = Field(default_factory=CurioCheatsheet)


class BossCheckItem(_ContractModel):
    name: str
    passed: bool
    detail: str


class RoutePhysicsMetrics(_ContractModel):
    t1_suppression_pct: float = 0.0
    affliction_risk_pct: float = 0.0
    deaths_door_risk_pct: float = 0.0
    expected_net_cashflow: int = 0
    torch_strategy: str = "radiant"
    expected_gross_loot: int = 0
    expected_provision_cost: int = 0
    expected_repair_cost: int = 0
    expected_deaths: float = 0.0


class QuestRecommendation(_ContractModel):
    rank: int
    strategy_role: str = "steady_progress"
    strategy_label_zh: str = "稳健推进"
    quest_index: int
    quest_id: str
    dungeon: str
    dungeon_name_zh: str
    difficulty: int
    length: int
    quest_type: str
    risk_level: str
    summary: str
    recommended_provision_tier: Literal["steady", "budget", "fallback"] = "steady"
    physics_metrics: RoutePhysicsMetrics = Field(default_factory=RoutePhysicsMetrics)
    party: list[PartyMemberPlan] = Field(default_factory=list)
    provisions: ProvisionPlanSet = Field(default_factory=ProvisionPlanSet)
    boss_checks: list[BossCheckItem] = Field(default_factory=list)
    unquantified_notes: list[str] = Field(default_factory=list)


class NomadTrinketAdvice(_ContractModel):
    trinket_id: str = ""
    action_id: str = ""
    decision: str = ""
    plain_reason_zh: str = ""


class RecruitAdvice(_ContractModel):
    guid: int
    name: str
    class_name_zh: str
    score: float
    verdict: str
    verdict_tone: str = "neutral"
    reasons: list[str] = Field(default_factory=list)


class HeroManagementAdvice(_ContractModel):
    guid: int
    name: str
    action: str
    reason: str
    estimated_cost: int = 0


class BuildingPriorityAdvice(_ContractModel):
    building_id: str
    tree: str
    name_zh: str
    cost_heirlooms: dict[str, int] = Field(default_factory=dict)
    affordable_now: bool = False
    reason: str = ""


class HorizonWarning(_ContractModel):
    horizon: str
    severity: str
    title: str
    detail: str


class RoleGap(_ContractModel):
    role: str
    current: int
    target: int
    note: str


class EndgameRosterTracker(_ContractModel):
    target_lv6_count: int = 16
    current_lv5_plus: int = 0
    never_again_enforced: bool = True
    recommended_core_count: int = 16
    role_gaps: list[RoleGap] = Field(default_factory=list)


class HamletAdvice(_ContractModel):
    recruits: list[RecruitAdvice] = Field(default_factory=list)
    hero_management: list[HeroManagementAdvice] = Field(default_factory=list)
    building_priorities: list[BuildingPriorityAdvice] = Field(default_factory=list)
    nomad_trinket_advice: list[NomadTrinketAdvice] = Field(default_factory=list)
    horizon_warnings: list[HorizonWarning] = Field(default_factory=list)
    endgame_roster_tracker: EndgameRosterTracker = Field(
        default_factory=EndgameRosterTracker
    )
    past_trend_summary: str = ""


class CalcResponse(_ContractModel):
    schema_version: Literal[2] = 2
    week: int
    plan_id: str
    generated_at: str
    budget_summary: BudgetSummary
    checklist: list[ChecklistItem] = Field(default_factory=list)
    quest_recommendations: list[QuestRecommendation] = Field(default_factory=list)
    hamlet_advice: HamletAdvice = Field(default_factory=HamletAdvice)
    hero_quirk_highlights: dict[int, list[QuirkHighlight]] = Field(default_factory=dict)
    warnings: list[WarningItem] = Field(default_factory=list)
